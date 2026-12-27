# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按批次和后端读写 qaiji.trace/2 日志。"""

from __future__ import annotations

import math
from typing import Any

from qaiji.core._codec import _MAX_DEPTH
from qaiji.core.program.graph_codec import _canonical_bytes, _ObjectPairs, _read_json
from qaiji.core.trace._events import read_emissions, read_events
from qaiji.core.trace._identity import _fields, read_identity
from qaiji.core.trace.model import TraceInputError


def _tree(value: Any, depth: int = 0) -> Any:
    # 只限制容器深度。访问次数与绝对拍不受证书的整数范围约束。
    if type(value) in (list, dict, _ObjectPairs):
        if depth >= _MAX_DEPTH:
            raise TraceInputError("depth exceeds the JSON nesting limit.")
        if type(value) is list:
            return [_tree(item, depth + 1) for item in value]
        result: dict[str, Any] = {}
        for key, item in value.items() if type(value) is dict else value:
            if type(key) is not str:
                raise TraceInputError("document keys must be strings.")
            if key in result:
                raise TraceInputError(f"duplicate key {key!r}.")
            result[key] = _tree(item, depth + 1)
        return result
    if type(value) is float and not math.isfinite(value):
        raise TraceInputError("number must be finite.")
    return value


def _match(name: str, items: Any, count: int) -> None:
    if type(items) is not list or len(items) != count:
        raise TraceInputError(f"{name} must contain {count} entries.")


def _check(
    document: Any,
    identity_digest: str,
    event_digests: list[str],
    emission_digests: list[str],
    targets: list[list[dict[str, Any]]],
) -> dict[str, Any]:
    record: dict[str, Any] = _tree(document)
    _fields(record, "", ("schema", "identity", "events", "emissions"))
    if record["schema"] != "qaiji.trace/2":
        raise TraceInputError("schema must be qaiji.trace/2.")
    events = record["events"]
    if type(events) is not list:
        raise TraceInputError("events must be an array.")
    emissions = record["emissions"]
    if type(emissions) is not list:
        raise TraceInputError("emissions must be an array.")
    _match("event_digests", event_digests, len(events))
    _match("emission_digests", emission_digests, len(emissions))
    try:
        identity = read_identity(record["identity"], identity_digest)
        calls = []
        for event, digest in zip(events, event_digests, strict=True):
            visit = read_events(event, digest, identity.execution)
            if visit.call_key is not None:
                calls.append(visit)
        _match("emissions", emissions, len(calls))
        _match("targets", targets, len(calls))
        for row, digest, source, expected in zip(
            emissions, emission_digests, calls, targets, strict=True
        ):
            read_emissions(row, digest, source, expected)
    except TraceInputError:
        raise
    except UnicodeEncodeError:
        raise TraceInputError("unicode text must use valid UTF-8.") from None
    except ValueError:
        raise TraceInputError("document contains an invalid JSON value.") from None
    return record


def dump_trace_log_v2(
    record: dict[str, Any],
    *,
    identity_digest: str,
    event_digests: list[str],
    emission_digests: list[str],
    targets: list[list[dict[str, Any]]],
) -> bytes:
    """按外部摘要和每次返回的目标检查日志。返回规范 UTF-8 字节。

    Args:
        record: 日志字典。
        identity_digest: 预期的身份摘要。
        event_digests: 按访问顺序给出的记录摘要。
        emission_digests: 实发记录的预期摘要列表。
        targets: 每次返回影响的实发键列表。

    Returns:
        日志的规范 UTF-8 字节串。

    Raises:
        TraceInputError: 日志格式无效，或日志与外部依据不符。
    """
    checked = _check(record, identity_digest, event_digests, emission_digests, targets)
    return _canonical_bytes(checked)


def load_trace_log_v2(
    data: bytes,
    *,
    identity_digest: str,
    event_digests: list[str],
    emission_digests: list[str],
    targets: list[list[dict[str, Any]]],
) -> dict[str, Any]:
    """读取 UTF-8 字节。返回按外部摘要和每次返回的目标检查的日志。

    Args:
        data: 日志的 UTF-8 字节串。
        identity_digest: 预期的身份摘要。
        event_digests: 按访问顺序给出的记录摘要。
        emission_digests: 实发记录的预期摘要列表。
        targets: 每次返回影响的实发键列表。

    Returns:
        通过检查的日志字典。

    Raises:
        TraceInputError: 文档格式无效，或日志与外部依据不符。
    """
    if type(data) is not bytes:
        raise TraceInputError("document must contain bytes.")
    try:
        document = _read_json(data.decode())
    except ValueError:
        raise TraceInputError("document must contain valid UTF-8 JSON.") from None
    return _check(document, identity_digest, event_digests, emission_digests, targets)
