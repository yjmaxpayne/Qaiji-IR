# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按逻辑访问键检查外部返回与时钟修正。"""

from __future__ import annotations

import math
import re
import struct
from copy import deepcopy
from hashlib import sha256
from typing import Any, NamedTuple

from qaiji.core.program.graph_codec import _canonical_bytes
from qaiji.core.trace._identity import Execution, _fields
from qaiji.core.trace.model import TraceInputError, _text, _uint


class VisitEvents(NamedTuple):
    """每条记录保留原访问、可选的返回和各核的时钟修正。"""

    visit_key: tuple[str, int]
    call_key: tuple[str, int, str] | None
    record: dict[str, Any]


def _visit(row: dict[str, Any], execution: Execution) -> tuple[str, int]:
    _fields(
        row,
        "visit.",
        (
            "batch",
            "ordinal",
            "original_block",
            "incoming_edge",
            "round",
            "values",
            "frames",
            "slot_generation",
        ),
    )
    if row["batch"] != execution.batch:
        raise TraceInputError("visit.batch differs from the execution batch.")
    _uint("visit.ordinal", row["ordinal"])
    _uint("visit.round", row["round"])
    _text("visit.original_block", row["original_block"])
    if row["incoming_edge"] is not None:
        _text("visit.incoming_edge", row["incoming_edge"])
    for field in ("values", "frames"):
        data = row[field]
        if type(data) is not dict:
            raise TraceInputError(f"visit.{field} must be an object.")
        for name, word in data.items():
            _text(f"visit.{field}", name)
            if type(word) is not int:
                raise TraceInputError(f"visit.{field} must contain integers.")
    for word in row["frames"].values():
        if not 0 <= word < 131072:
            raise TraceInputError("visit.frames must contain 17-bit phase words.")
    if type(row["slot_generation"]) is not list:
        raise TraceInputError("visit.slot_generation must be an array.")
    for generation in row["slot_generation"]:
        _uint("visit.slot_generation", generation)
    return row["batch"], row["ordinal"]


def _result(kind: Any, value: Any) -> None:
    _text("extern_return.result_type", kind)
    low, high = 0, 1
    if kind != "bit":
        match = re.fullmatch(r"fixed\(([1-9][0-9]?),([0-9]|[1-9][0-9]),signed\)", kind)
        if not match:
            raise TraceInputError(
                "extern_return.result_type must specify a bit or signed fixed point."
            )
        width, frac = map(int, match.groups())
        if not frac < width <= 32:
            raise TraceInputError("extern_return.result_type has invalid widths.")
        half = 1 << (width - 1)
        low, high = -half, half - 1
    if type(value) is not int or not low <= value <= high:
        raise TraceInputError("extern_return.value must fit the declared result type.")


def _reference(path: str, actual: Any, expected: tuple[str, int] | tuple[str, int, str]) -> None:
    if actual != list(expected) or type(actual[1]) is not int:
        raise TraceInputError(f"{path} wrong_visit: expected {expected!r}.")


def _return(row: dict[str, Any], visit: tuple[str, int]) -> tuple[str, int, str]:
    _fields(
        row,
        "extern_return.",
        (
            "call_site",
            "visit",
            "function_id",
            "result_type",
            "value",
            "request_cycle",
            "return_cycle",
            "bound",
            "source",
        ),
    )
    _text("extern_return.call_site", row["call_site"])
    _text("extern_return.source", row["source"])
    _reference("extern_return.visit", row["visit"], visit)
    fid = row["function_id"]
    if type(fid) is not int or not 128 <= fid <= 254:
        raise TraceInputError("extern_return.function_id must be an integer from 128 to 254.")
    _result(row["result_type"], row["value"])
    for field in ("request_cycle", "return_cycle", "bound"):
        _uint(f"extern_return.{field}", row[field])
    if row["return_cycle"] < row["request_cycle"]:
        raise TraceInputError("extern_return.return_cycle precedes the request.")
    return *visit, row["call_site"]


def _shifts(rows: list[dict[str, Any]], call: tuple[str, int, str], result: dict[str, Any]) -> None:
    latency = result["return_cycle"] - result["request_cycle"]
    if latency >= 2**32:
        raise TraceInputError("extern_return.return_cycle spans a full qclk period.")
    shift = min(0, result["bound"] - latency)
    if shift < -(2**31):
        raise TraceInputError("clock_shift.shift_cycles must fit a signed 32-bit register.")
    if bool(rows) != bool(shift):
        raise TraceInputError(f"clock_shift requires events only for nonzero correction ({shift}).")
    seen = set()
    for row in rows:
        _fields(
            row,
            "clock_shift.",
            ("call", "core", "pc", "qclk", "latency_cycles", "shift_cycles", "sync_epoch"),
        )
        _reference("clock_shift.call", row["call"], call)
        for field in ("core", "pc", "qclk", "sync_epoch"):
            _uint(f"clock_shift.{field}", row[field])
        if row["core"] >= 14:
            raise TraceInputError("clock_shift.core exceeds core 13.")
        if row["core"] in seen:
            raise TraceInputError("clock_shift.core repeats a correction for the same call.")
        seen.add(row["core"])
        if row["pc"] >= 2048:
            raise TraceInputError("clock_shift.pc exceeds the instruction memory.")
        if row["qclk"] >= 2**32:
            raise TraceInputError("clock_shift.qclk must fit in 32 bits.")
        for field, expected in (("latency_cycles", latency), ("shift_cycles", shift)):
            value = row[field]
            if type(value) is not int or value != expected:
                raise TraceInputError(f"clock_shift.{field} expected {expected}, got {value!r}.")


def read_events(record: dict[str, Any], digest: str, execution: Execution) -> VisitEvents:
    """检查访问与调用引用。按绝对拍差检查各核记录。

    Args:
        record: 访问、返回和时钟修正字典。
        digest: 访问记录的预期摘要。
        execution: 这次访问所属的执行记录。

    Returns:
        访问键、可选调用键和记录副本。

    Raises:
        TraceInputError: 访问字段、调用引用、修正或摘要无效。
    """
    _fields(record, "", ("schema", "visit", "extern_return", "clock_shift"))
    if record["schema"] != "qaiji.trace/2":
        raise TraceInputError("schema must be qaiji.trace/2.")
    visit = _visit(record["visit"], execution)
    result = record["extern_return"]
    shifts = record["clock_shift"]
    if type(shifts) is not list:
        raise TraceInputError("clock_shift must be an array.")
    call = None
    if result is not None:
        call = _return(result, visit)
        _shifts(shifts, call, result)
    elif shifts:
        raise TraceInputError("clock_shift missing_link: the call has no return.")
    if sha256(_canonical_bytes(record)).hexdigest() != digest:
        raise TraceInputError("digest differs from the visit digest.")
    return VisitEvents(visit, call, deepcopy(record))


def _content(ref: Any, path: str) -> Any:
    _fields(ref, path + ".", ("content", "sha256"))
    value = ref["content"]
    if sha256(_canonical_bytes(value)).hexdigest() != ref["sha256"]:
        raise TraceInputError(f"{path}.sha256 differs from the content digest.")
    return value


def _segment(key: Any, path: str, visit: tuple[str, int]) -> tuple[Any, ...]:
    _fields(key, path + ".", ("visit", "operation", "core", "element", "slice"))
    target = key["visit"]
    if type(target) is not list or len(target) != 2:
        raise TraceInputError(f"{path}.visit must contain a batch and an ordinal.")
    _uint(f"{path}.visit.1", target[1])
    if target[0] != visit[0]:
        raise TraceInputError(f"{path}.visit.0 wrong_visit: expected batch {visit[0]!r}.")
    if target[1] < visit[1]:
        raise TraceInputError(f"{path}.visit wrong_visit: emission precedes the return.")
    _text(f"{path}.operation", key["operation"])
    _text(f"{path}.element", key["element"])
    for name in ("core", "slice"):
        _uint(f"{path}.{name}", key[name])
    if key["core"] >= 14:
        raise TraceInputError(f"{path}.core exceeds core 13.")
    return target[1], key["operation"], key["core"], key["element"], key["slice"]


def _time_ns(value: Any, path: str) -> int | float:
    if type(value) is int:
        _uint(path, value)
        return value
    if type(value) is not str or not re.fullmatch("[0-9a-f]{16}", value):
        raise TraceInputError(f"{path} requires an integer or a binary64 hex string.")
    ns = float(struct.unpack(">d", bytes.fromhex(value))[0])
    if not math.isfinite(ns) or ns < 0:
        raise TraceInputError(f"{path} requires a finite nonnegative time.")
    return ns


def _interval(row: Any, path: str, name: str) -> None:
    _fields(row, path + ".", (name,))
    path += "." + name
    interval = row[name]
    if type(interval) is not list or len(interval) != 2:
        raise TraceInputError(f"{path} requires two endpoints.")
    if name == "samples":
        for index, value in enumerate(interval):
            _uint(f"{path}.{index}", value)
        start, end = interval
    else:
        start, end = (_time_ns(value, f"{path}.{i}") for i, value in enumerate(interval))
    if start >= end:
        raise TraceInputError(f"{path} requires a nonempty half-open interval.")


def _physical(row: Any, path: str) -> None:
    _fields(
        row,
        path + ".",
        (
            "emission",
            "L0",
            "P",
            "readout_source",
            "latency",
            "cavity_assumptions",
            "JC_reference",
            "limitations",
        ),
    )
    _interval(row["L0"], path + ".L0", "samples")
    _interval(row["P"], path + ".P", "time_ns")
    _time_ns(row["latency"], path + ".latency")
    for field in ("readout_source", "cavity_assumptions", "limitations"):
        _text(f"{path}.{field}", row[field])
    _text(path + ".JC_reference.content", _content(row["JC_reference"], path + ".JC_reference"))


def _segments(rows: Any, path: str, visit: tuple[str, int]) -> set[tuple[Any, ...]]:
    if type(rows) is not list:
        raise TraceInputError(f"{path} must be an array.")
    result = set()
    for index, row in enumerate(rows):
        prefix = f"{path}.{index}"
        if path == "physical":
            _physical(row, prefix)
            row = row["emission"]
            prefix += ".emission"
        key = row if path == "targets" else _content(row, prefix)
        label = prefix if path == "targets" else prefix + ".content"
        segment = _segment(key, label, visit)
        if segment in result:
            raise TraceInputError(f"{prefix} repeats an emission.")
        result.add(segment)
    return result


def read_emissions(
    record: dict[str, Any], digest: str, source: VisitEvents, targets: list[dict[str, Any]]
) -> dict[str, Any]:
    """按已检查的返回与独立提供的受影响实发键检查记录。帧可在后访显现。

    Args:
        record: 实发链接和物理记录字典。
        digest: 实发记录的预期摘要。
        source: 含返回事件的访问记录。
        targets: 独立提供的受影响实发键列表。

    Returns:
        通过检查的实发记录副本。

    Raises:
        TraceInputError: 返回、实发键、物理记录、跳过原因或摘要无效。
    """
    _fields(record, "", ("schema", "emission_link", "physical"))
    if record["schema"] != "qaiji.trace/2":
        raise TraceInputError("schema must be qaiji.trace/2.")
    link = record["emission_link"]
    _fields(link, "emission_link.", ("extern_return", "emissions", "skip_reason"))
    if source.call_key is None:
        raise TraceInputError("emission_link.extern_return missing_link: no return event.")
    call = _content(link["extern_return"], "emission_link.extern_return")
    _reference("emission_link.extern_return.content", call, source.call_key)
    expected = _segments(targets, "targets", source.visit_key)
    for path, rows in (
        ("emission_link.emissions", link["emissions"]),
        ("physical", record["physical"]),
    ):
        actual = _segments(rows, path, source.visit_key)
        if expected != actual:
            missing, extra = expected - actual, actual - expected
            if any(a[1:] == b[1:] for a in missing for b in extra):
                raise TraceInputError(f"{path} wrong_visit: expected {missing!r}, got {extra!r}.")
            raise TraceInputError(f"{path} missing_link: expected {missing!r}, got {extra!r}.")
    if not expected:
        _text("emission_link.skip_reason", link["skip_reason"])
    elif link["skip_reason"] is not None:
        raise TraceInputError("emission_link.skip_reason must be null for emitted segments.")
    if sha256(_canonical_bytes(record)).hexdigest() != digest:
        raise TraceInputError("digest differs from the emission digest.")
    return deepcopy(record)
