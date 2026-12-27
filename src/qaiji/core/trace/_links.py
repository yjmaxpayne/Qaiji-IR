# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按独立路径检查实发记录的双向引用。"""

from __future__ import annotations

from hashlib import sha256
from itertools import pairwise
from typing import Any

from qaiji.core.program.graph_codec import _canonical_bytes
from qaiji.core.trace._identity import _fields
from qaiji.core.trace.model import TraceInputError

_Record = dict[str, Any]


def _compare(field: str, actual: Any, expected: Any) -> None:
    # 规范字节区分 1、1.0 和 true。
    if _canonical_bytes(actual) != _canonical_bytes(expected):
        if field == "emission":
            _fields(actual, "emission.", tuple(expected))
            for name, value in expected.items():
                _compare(name, actual[name], value)
        if field in ("visit", "extern_return"):
            for name, item, value in zip(
                ("batch", "ordinal", "call_site"), actual, expected, strict=False
            ):
                _compare(name, item, value)
        code = (
            "wrong_visit"
            if field in ("batch", "ordinal", "backend", "incoming_edge")
            else "wrong_endpoint"
        )
        raise TraceInputError(f"{code} {field}: expected {expected!r}, got {actual!r}.")


def _pairs(path: _Record, direction: str) -> list[tuple[str, str]]:
    origin = "graph" if "graph" in path else "L5"
    if direction == "forward":
        pairs = list(
            pairwise((origin, "L4", "L3", "L2", "L1", "ISA", "L0", "emission", "cycle", "P"))
        )
        if "extern_return" in path:
            pairs.append(("extern_return", "emission"))
    else:
        pairs = list(pairwise(("emission", "L0", "ISA", "L1", "L2", "L3", "L4", origin)))
        if "extern_return" in path:
            pairs.append(("emission", "extern_return"))
    return pairs


def _references(row: _Record, path: _Record, direction: str) -> None:
    pairs = _pairs(path, direction)
    index: dict[tuple[str, str], Any] = {}
    for ref in row["links"]:
        _fields(ref, direction + ".", ("content", "sha256"))
        content = ref["content"]
        if sha256(_canonical_bytes(content)).hexdigest() != ref["sha256"]:
            raise TraceInputError(f"digest {direction} differs for {content!r}.")
        (a, start), (b, end) = content
        if (a, b) in index:
            raise TraceInputError(f"duplicate_link {direction} {a}-{b}.")
        if (a, b) not in pairs:
            for name in (a, b):
                if name not in path:
                    raise TraceInputError(f"wrong_type {name} in {direction}.")
            raise TraceInputError(f"extra_link {direction} {a}-{b}.")
        index[a, b] = start, end
    for pair in pairs:
        a, b = pair
        if pair not in index:
            raise TraceInputError(f"missing_link {a}-{b} in {direction}.")
        start, end = index[pair]
        _compare(a, start, path[a])
        _compare(b, end, path[b])
    if list(index) != pairs:
        raise TraceInputError(f"wrong_order {direction}: expected {pairs!r}, got {list(index)!r}.")


def _ordered_keys(keys: list[_Record], expected: list[_Record], direction: str) -> None:
    if len(keys) != len(expected):
        code = "missing_link" if len(keys) < len(expected) else "extra_link"
        raise TraceInputError(f"{code} {direction}: expected {expected!r}, got {keys!r}.")
    for key, target in zip(keys, expected, strict=True):
        if key != target and key in expected:
            raise TraceInputError(
                f"wrong_order slice in {direction}: expected {target!r}, got {key!r}."
            )
        _compare("emission", key, target)


def _check_table(rows: list[_Record], paths: list[_Record], backend: str, direction: str) -> None:
    _ordered_keys([row["key"] for row in rows], [path["emission"] for path in paths], direction)
    for row, path in zip(rows, paths, strict=True):
        _compare("backend", row["backend"], backend)
        try:
            _references(row, path, direction)
        except TraceInputError as exc:
            raise TraceInputError(f"{direction} {row['key']!r}: {exc}") from exc


def _check_log(log: _Record, paths: list[_Record]) -> None:
    execution = log["identity"]["execution"]
    visits: dict[tuple[str, int], _Record] = {}
    for event in log["events"]:
        visit = event["visit"]
        key = visit["batch"], visit["ordinal"]
        if key in visits:
            raise TraceInputError(f"duplicate_link visit {key!r}.")
        visits[key] = event

    calls: dict[tuple[str, int, str], list[_Record]] = {}
    for path in paths:
        batch, ordinal = path["emission"]["visit"]
        _compare("batch", execution["batch"], batch)
        if (batch, ordinal) not in visits:
            raise TraceInputError(f"missing_link visit {(batch, ordinal)!r}.")
        visit = visits[batch, ordinal]["visit"]
        _compare("incoming_edge", visit["incoming_edge"], path["L3"])
        if "extern_return" in path:
            calls.setdefault(tuple(path["extern_return"]), []).append(path)

    linked = set()
    for record in log["emissions"]:
        link = record["emission_link"]
        call = tuple(link["extern_return"]["content"])
        if not link["emissions"]:
            continue
        if call not in calls:
            raise TraceInputError(
                f"wrong_endpoint call_site: expected {list(calls)!r}, got {call!r}."
            )
        linked.add(call)
        group = calls[call]
        result = visits[call[:2]]["extern_return"]
        expected = [path["emission"] for path in group]
        _ordered_keys([ref["content"] for ref in link["emissions"]], expected, "emissions")
        _ordered_keys(
            [row["emission"]["content"] for row in record["physical"]], expected, "physical"
        )
        for row, path in zip(record["physical"], group, strict=True):
            if result["return_cycle"] > path["cycle"]:
                raise TraceInputError(
                    f"causality return_cycle {result['return_cycle']} exceeds cycle {path['cycle']} for {path['emission']!r}."
                )
            _compare("L0", row["L0"]["samples"], path["L0"])
            _compare("P", row["P"]["time_ns"], path["P"])
    if calls.keys() - linked:
        raise TraceInputError(f"missing_link extern_return {calls.keys() - linked!r}.")


def verify_links(
    log: _Record, *, anchors: list[_Record], forward: list[_Record], reverse: list[_Record]
) -> None:
    """按独立路径检查同一批次与后端的日志、正向表和反向表。

    日志须先通过 qaiji.trace/2 读者检查。每条路径对应一个实发键。
    正向表从原位置指向 P 层。反向表从实发键指向原位置。
    两张表分别提供带摘要的引用。返回可在实发前的访问发生。

    Args:
        log: 已检查的日志。
        anchors: 按实发键独立构造的路径。
        forward: 正向引用表。
        reverse: 反向引用表。

    Returns:
        检查通过时返回 None。

    Raises:
        TraceInputError: 引用、原边、返回时序或实发记录与路径不符。
    """
    try:
        backend = log["identity"]["execution"]["backend"]
        _check_table(forward, anchors, backend, "forward")
        _check_table(reverse, anchors, backend, "reverse")
        _check_log(log, anchors)
    except TraceInputError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise TraceInputError(f"Invalid link record: {exc}") from exc


_Segment = tuple[Any, ...]
_Run = tuple[_Record, list[tuple[_Record, bytes]], list[_Record]]
_Call = tuple[int, str]


def _observations(
    run: _Run,
) -> tuple[dict[_Call, _Record], dict[_Call, set[_Segment]], dict[_Segment, bytes]]:
    from qaiji.core.trace._events import _segment

    log, sent, skipped = run
    batch = log["identity"]["execution"]["batch"]
    samples = {}
    for key, data in sent:
        point = _segment(key, "sent", (batch, 0))
        if point in samples:
            raise TraceInputError(f"duplicate_emission {point!r} in {batch!r}.")
        if type(data) is not bytes:
            raise TraceInputError(f"sample_bytes for {point!r} in {batch!r} must be bytes.")
        samples[point] = data
    seen = set()
    for key in skipped:
        point = _segment(key, "skipped", (batch, 0))
        if point in samples:
            raise TraceInputError(f"skipped_emission {point!r} in {batch!r}.")
        if point in seen:
            raise TraceInputError(f"duplicate_skip {point!r} in {batch!r}.")
        seen.add(point)

    returns = {}
    links = {}
    results = (e["extern_return"] for e in log["events"] if e["extern_return"] is not None)
    for result, row in zip(results, log["emissions"], strict=True):
        call = result["visit"][1], result["call_site"]
        if call in returns:
            raise TraceInputError(f"duplicate_return {call!r} in {batch!r}.")
        returns[call] = result
        targets = {
            _segment(ref["content"], "linked", (batch, call[0]))
            for ref in row["emission_link"]["emissions"]
        }
        if targets - samples.keys():
            raise TraceInputError(f"missing_emission {targets - samples.keys()!r} in {batch!r}.")
        links[call] = targets
    return returns, links, samples


def verify_changes(before: _Run, after: _Run) -> set[_Segment]:
    """按共同访问号和静态点检查一次改值。仅换批次时返回空集。

    每次执行提供已读验的日志、独立实发清单和控制路径上跳过的段键。
    两次执行须使用同一后端和计划。输入摘要可以不同。
    每对调用的函数号和返回类型须相同。检查范围含返回值未变的调用。
    调用方按实际段类型与样本区间检查原始字节数。空闲段的段体为 ``b""``。
    调用方按控制路径独立列出全部跳过键。每个键只列一次。

    Args:
        before: 改值前的日志、实发清单和跳过键列表。
        after: 改值后按相同顺序提供的三项记录。

    Returns:
        存在性或样本字节变化的段键集合。

    Raises:
        TraceInputError: 执行或调用无法配对、清单无效、改值超过一次或实发变化与链接不符。
    """
    _compare(
        "backend",
        before[0]["identity"]["execution"]["backend"],
        after[0]["identity"]["execution"]["backend"],
    )
    _compare(
        "plan_sha256",
        after[0]["identity"]["execution"]["plan_sha256"],
        before[0]["identity"]["execution"]["plan_sha256"],
    )
    left, first, a = _observations(before)
    right, second, b = _observations(after)
    if left.keys() != right.keys():
        raise TraceInputError(f"wrong_visit calls differ: {left.keys() ^ right.keys()!r}.")
    changed = set()
    for call in sorted(left.keys() & right.keys()):
        for field in ("function_id", "result_type"):
            _compare(f"{field} for {call!r}", right[call][field], left[call][field])
        if left[call]["value"] != right[call]["value"]:
            changed.add(call)
    if len(changed) > 1:
        raise TraceInputError(f"multiple_returns {changed!r}.")
    expected: set[_Segment] = set()
    for call in changed:
        missing = (first[call] ^ second[call]) & a.keys() & b.keys()
        if missing:
            raise TraceInputError(f"missing_link {missing!r} for {call!r}.")
        expected.update(first[call] | second[call])
    if changed and not expected:
        raise TraceInputError(f"empty_link for {changed!r}.")
    actual = {point for point in a.keys() | b.keys() if a.get(point) != b.get(point)}
    if actual != expected:
        raise TraceInputError(
            f"wrong_change for {changed!r}: expected {expected!r}, got {actual!r}."
        )
    return actual
