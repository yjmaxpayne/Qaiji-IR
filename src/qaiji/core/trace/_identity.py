# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""读取轨迹中的编译身份与执行身份。"""

from __future__ import annotations

import re
from collections.abc import Iterable
from hashlib import sha256
from typing import Any, NamedTuple

from qaiji.core.program.graph_codec import _canonical_bytes
from qaiji.core.trace.model import TraceInputError, _text


class Compilation(NamedTuple):
    """保留编译器提供的摘要和实际调用顺序。"""

    semantic: str
    origin: str
    device: str
    plugins: str
    compile: str
    steps: tuple[str, ...]
    plan: str


class Execution(NamedTuple):
    """记录单一后端的执行环境和终态。"""

    batch: str
    plan_sha256: str
    backend: str
    build_fingerprint: str
    input_sha256: str
    window: int
    terminal_state: str


class TraceIdentity(NamedTuple):
    """将编译记录与使用同一计划的执行记录配对。"""

    compilation: Compilation
    execution: Execution


def _fields(row: Any, path: str, fields: tuple[str, ...]) -> None:
    if type(row) is not dict:
        raise TraceInputError(f"{path} must be an object.")
    for name in fields:
        if name not in row:
            raise TraceInputError(f"{path}{name} is missing.")
    for name in row:
        if name not in fields:
            raise TraceInputError(f"{path}{name} is unknown.")


def _digest(path: str, value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
        raise TraceInputError(f"{path} must contain a SHA-256 digest.")
    return value


def _compilation(row: dict[str, Any]) -> Compilation:
    _fields(
        row,
        "compilation.",
        ("semantic", "origin", "device", "plugins", "compile", "PassTrace", "plan"),
    )
    trace = row["PassTrace"]
    _fields(trace, "compilation.PassTrace.", ("steps",))
    steps = trace["steps"]
    if type(steps) is not list:
        raise TraceInputError("compilation.PassTrace.steps must be an array.")
    return Compilation(
        _digest("compilation.semantic", row["semantic"]),
        _digest("compilation.origin", row["origin"]),
        _digest("compilation.device", row["device"]),
        _digest("compilation.plugins", row["plugins"]),
        _digest("compilation.compile", row["compile"]),
        tuple(_digest("compilation.PassTrace.steps", step) for step in steps),
        _digest("compilation.plan", row["plan"]),
    )


def _execution(row: dict[str, Any], plan: str) -> Execution:
    _fields(row, "execution.", Execution._fields)
    for field in ("batch", "backend", "build_fingerprint"):
        _text(f"execution.{field}", row[field])
    if row["plan_sha256"] != plan:
        raise TraceInputError("execution.plan_sha256 differs from the compilation plan digest.")
    _digest("execution.input_sha256", row["input_sha256"])
    if type(row["window"]) is not int or row["window"] < 1:
        raise TraceInputError("execution.window must be a positive integer.")
    if row["terminal_state"] not in ("returned", "observed_prefix", "missing_input"):
        raise TraceInputError("execution.terminal_state is unknown.")
    return Execution(**row)


def read_identity(record: dict[str, Any], digest: str) -> TraceIdentity:
    """检查身份记录的摘要。步骤来自实调记录。

    Args:
        record: 含编译与执行字段的身份字典。
        digest: 独立提供的身份记录摘要。

    Returns:
        共享计划摘要的编译记录与执行记录。

    Raises:
        TraceInputError: 身份字段、计划引用或摘要无效。
    """
    _fields(record, "", ("schema", "compilation", "execution"))
    if record["schema"] != "qaiji.trace/2":
        raise TraceInputError("schema must be qaiji.trace/2.")
    compilation = _compilation(record["compilation"])
    execution = _execution(record["execution"], compilation.plan)
    if sha256(_canonical_bytes(record)).hexdigest() != digest:
        raise TraceInputError("digest differs from the trace identity digest.")
    return TraceIdentity(compilation, execution)


def partition(records: Iterable[TraceIdentity]) -> dict[tuple[str, str], list[TraceIdentity]]:
    """按批次和后端分组。保留每组内的输入顺序。

    Args:
        records: 依次读取的身份记录。

    Returns:
        以批次和后端为键的身份列表。

    Raises:
        AttributeError: 输入项缺少执行记录或分组字段。
    """
    groups: dict[tuple[str, str], list[TraceIdentity]] = {}
    for record in records:
        run = record.execution
        groups.setdefault((run.batch, run.backend), []).append(record)
    return groups
