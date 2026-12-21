# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""检查 2.0 证书。用外部证据判定样例状态。"""

from __future__ import annotations

import math
from collections.abc import Mapping, Set
from copy import deepcopy
from hashlib import sha256
from typing import Any

from qaiji.core._codec import _MAX_DEPTH, json_pointer
from qaiji.core.program.graph_codec import _canonical_bytes, _ObjectPairs, _read_json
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
    """按外部参照、能力和判定检查记录。返回独立副本。

    Args:
        record: 2.0 证书字典。
        digest: 证书的预期摘要。
        reference: 独立提供的参照记录。
        required: 本次要求的能力集。
        known: 读者识别的能力集。
        expected_status: 独立判定的状态。

    Returns:
        通过检查的证书副本。

    Raises:
        TraceInputError: 字段、能力、参照、状态或摘要无效。
    """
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
    """优先报告承诺内的失败。缺输入的样例不能通过。

    Args:
        in_scope: 样例是否在承诺范围内。
        diagnostic: 范围外样例的诊断。
        version: 证书版本。
        terminal_state: 执行终态。
        results: 各项检查的状态。
        parameters: 参数表。缺失时传 None。
        measurements: 测量序列。缺失时传 None。
        reference: 参照标识。
        expected_controls: 每项对照预期的首差。
        controls: 每项对照是否命中及实际首差。

    Returns:
        pass、fail、unsupported 或 undetermined。

    Raises:
        TraceInputError: 范围外样例缺少有效诊断。
    """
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


def _certificate_tree(value: Any, path: str = "", depth: int = 0) -> Any:
    """在复制前限制容器深度。原始对象保留键对，直至检查重复键。"""
    if type(value) in (dict, list, _ObjectPairs):
        if depth >= _MAX_DEPTH:
            raise TraceInputError(f"depth exceeds the limit at {path}.")
        if type(value) is list:
            return [
                _certificate_tree(child, json_pointer(path, i), depth + 1)
                for i, child in enumerate(value)
            ]
        result: dict[str, Any] = {}
        for key, child in value.items() if type(value) is dict else value:
            if type(key) is not str:
                raise TraceInputError(f"{path} contains a non-string key.")
            _check_unicode(key, path)
            location = json_pointer(path, key)
            if key in result:
                raise TraceInputError(f"duplicate key at {location}.")
            result[key] = _certificate_tree(child, location, depth + 1)
        return result
    if type(value) is str:
        _check_unicode(value, path)
    elif type(value) is int:
        if not -(1 << 63) <= value < (1 << 63):
            raise TraceInputError(f"{path} must contain a signed 64-bit integer.")
    elif type(value) is float:
        if not math.isfinite(value):
            raise TraceInputError(f"{path} must contain a finite number.")
    elif value is not None and type(value) is not bool:
        raise TraceInputError(f"{path} contains an invalid JSON value.")
    return value


def _check_unicode(text: str, path: str) -> None:
    try:
        text.encode()
    except UnicodeEncodeError:
        raise TraceInputError(f"unicode error at {path}.") from None


def dump_certificate_v2(
    record: dict[str, Any],
    digest: str,
    *,
    reference: dict[str, Any],
    required: Set[str],
    known: Set[str],
    expected_status: str,
) -> bytes:
    """按外部依据检查证书 2.0。返回规范 UTF-8 字节。

    Args:
        record: 2.0 证书字典。
        digest: 证书的预期摘要。
        reference: 独立提供的参照记录。
        required: 本次要求的能力集。
        known: 读者识别的能力集。
        expected_status: 独立判定的状态。

    Returns:
        证书的规范 UTF-8 字节串。

    Raises:
        TraceInputError: 证书编码无效，或证书与外部依据不符。
    """
    checked = read_certificate(
        _certificate_tree(record),
        digest,
        reference=_certificate_tree(reference, "/reference", 1),
        required=required,
        known=known,
        expected_status=expected_status,
    )
    return _canonical_bytes(checked)


def load_certificate_v2(
    data: bytes,
    digest: str,
    *,
    reference: dict[str, Any],
    required: Set[str],
    known: Set[str],
    expected_status: str,
) -> dict[str, Any]:
    """读取 UTF-8 字节。返回按外部依据检查的证书 2.0。

    Args:
        data: 2.0 证书的 UTF-8 字节串。
        digest: 证书的预期摘要。
        reference: 独立提供的参照记录。
        required: 本次要求的能力集。
        known: 读者识别的能力集。
        expected_status: 独立判定的状态。

    Returns:
        通过检查的证书字典。

    Raises:
        TraceInputError: 文档编码无效，或证书与外部依据不符。
    """
    if type(data) is not bytes:
        raise TraceInputError("document must contain bytes.")
    try:
        # 图解析器用显式栈展开容器，不消耗 Python 递归深度。
        document = _read_json(data.decode())
    except ValueError:
        raise TraceInputError("document must contain valid UTF-8 JSON.") from None
    return read_certificate(
        _certificate_tree(document),
        digest,
        reference=_certificate_tree(reference, "/reference", 1),
        required=required,
        known=known,
        expected_status=expected_status,
    )
