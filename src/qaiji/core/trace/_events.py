# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按逻辑访问键检查外部返回与时钟修正。"""

from __future__ import annotations

import re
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
    """检查访问与调用引用。按绝对拍差检查各核记录。"""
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
