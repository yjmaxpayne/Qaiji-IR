# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""检查 2.0 证书。用外部证据判定样例状态。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Set
from copy import deepcopy
from hashlib import sha256
from typing import Any

from qaiji.core.program.graph_codec import _canonical_bytes
from qaiji.core.trace._identity import _fields
from qaiji.core.trace.model import TraceInputError, _text

_FIELDS = (
    "schema",
    "quantity",
    "reference",
    "residual",
    "first_difference",
    "capabilities",
    "status",
    "reference_sha256",
)


def _capabilities(items: Any, required: Set[str], known: Set[str]) -> None:
    if type(items) is not list:
        raise TraceInputError("capabilities must be an array.")
    for item in items:
        _text("capabilities", item)
    declared = set(items)
    if len(declared) != len(items):
        raise TraceInputError("capabilities contains a duplicate.")
    if not declared <= known:
        raise TraceInputError("capabilities contains an unknown capability.")
    if declared != required:
        raise TraceInputError("capabilities differs from the required set.")


def read_certificate(
    record: dict[str, Any],
    digest: str,
    *,
    reference: dict[str, Any],
    required: Set[str],
    known: Set[str],
    expected_status: str,
) -> dict[str, Any]:
    """按外部参照、能力和判定检查记录。返回独立副本。"""
    _fields(record, "", _FIELDS)
    _capabilities(record["capabilities"], required, known)
    if record["schema"] != "qaiji.t.preservation_certificate/2.0":
        raise TraceInputError("schema must identify a 2.0 certificate.")
    _text("quantity", record["quantity"])
    value = record["residual"]
    if type(value) not in (int, float) or (type(value) is float and not math.isfinite(value)):
        raise TraceInputError("residual must be a finite number.")
    if record["first_difference"] is not None:
        _text("first_difference", record["first_difference"])
    if type(record["reference"]) is not dict or not record["reference"]:
        raise TraceInputError("reference must be a non-empty object.")
    raw = _canonical_bytes(record["reference"])
    if raw != _canonical_bytes(reference):
        raise TraceInputError("reference differs from the external reference.")
    if sha256(raw).hexdigest() != record["reference_sha256"]:
        raise TraceInputError("reference_sha256 differs from the reference digest.")
    status = record["status"]
    if status not in ("pass", "fail", "unsupported", "undetermined") or status != expected_status:
        raise TraceInputError("status must match a valid external verdict.")
    if sha256(_canonical_bytes(record)).hexdigest() != digest:
        raise TraceInputError("digest differs from the certificate digest.")
    return deepcopy(record)


def certificate_status(
    *,
    in_scope: bool,
    diagnostic: str | None,
    version: str,
    terminal_state: str,
    results: tuple[str, ...],
    parameters: Mapping[str, Any] | None,
    measurements: tuple[int, ...] | None,
    reference: str | None,
    expected_controls: Mapping[str, str],
    controls: Mapping[str, tuple[bool, str | None]],
) -> str:
    """优先报告承诺内的失败。缺输入的样例不能通过。"""
    if not in_scope:
        _text("diagnostic", diagnostic)
        return "unsupported"
    if "fail" in results or "unsupported" in results:
        return "fail"
    complete = bool(expected_controls)
    for name, expected in expected_controls.items():
        hit, actual = controls.get(name, (False, None))
        if hit is not True or not expected:
            complete = False
        elif actual != expected:
            return "fail"
    if not complete or version != "2.0":
        return "undetermined"
    if terminal_state not in ("returned", "observed_prefix"):
        return "undetermined"
    if parameters is None or measurements is None or not reference:
        return "undetermined"
    if not results or any(result != "pass" for result in results):
        return "undetermined"
    return "pass"
