# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""回放清单的规范字节和基础字段。包外的验证方负责提供可信根。"""

from __future__ import annotations

import json
import re

from qaiji.core._codec import canonical_json, json_pointer
from qaiji.core.waveform.wire import WireError

_FIELDS = frozenset(
    {
        "schema",
        "program",
        "execution",
        "slice",
        "previous_sha256",
        "absolute_base_cycle",
        "period_ps",
        "terminal_state",
        "slice_sha256",
        "binding",
        "ports",
        "sequence_emission_bijection",
        "origins",
        "adapter_version",
        "quantization",
        "carrier",
        "resets",
        "ordered_transforms",
        "sampling_transforms",
        "step_input_output_sha256",
        "sample_sha256",
        "target_word_sha256",
        "external_root_sha256",
    }
)
_ESCAPES = {
    r"\b": r"\u0008",
    r"\f": r"\u000c",
    r"\n": r"\u000a",
    r"\r": r"\u000d",
    r"\t": r"\u0009",
}


class ReplayError(WireError):
    """field 指出错误字段。根错误用空串。字节偏移从零开始。"""

    def __init__(self, message: str, field: str = "", offset: int = 0) -> None:
        self.field = field
        super().__init__(f"{message} Field=/{field}.", offset)


def _check_value(value: object, path: str) -> None:
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ReplayError("Expected a string key.", path[1:])
            _check_value(item, json_pointer(path, key))
    elif type(value) is list:
        for index, item in enumerate(value):
            _check_value(item, json_pointer(path, index))
    elif type(value) not in (int, str, bool, type(None)):
        raise ReplayError("Expected a JSON value without floating-point numbers.", path[1:])


def _check_manifest(doc: object) -> None:
    if type(doc) is not dict:
        raise ReplayError("Expected a manifest object.")
    _check_value(doc, "")
    if missing := _FIELDS - doc.keys():
        raise ReplayError("Missing a required field.", min(missing))
    if extra := doc.keys() - _FIELDS:
        raise ReplayError("Unexpected field.", min(extra))
    if doc["schema"] != "qaiji.replay/1":
        raise ReplayError("Unsupported manifest version.", "schema")
    index = doc["slice"]
    if type(index) is not int or index < 0:
        raise ReplayError("Expected a nonnegative slice number.", "slice")
    base = doc["absolute_base_cycle"]
    if type(base) is not str or not re.fullmatch(r"0|[1-9][0-9]*", base):
        raise ReplayError("Expected an unsigned decimal string.", "absolute_base_cycle")
    period = doc["period_ps"]
    if type(period) is not list or len(period) != 2:
        raise ReplayError("Expected a rational pair.", "period_ps")
    if any(type(x) is not int or x <= 0 for x in period):
        raise ReplayError("Expected two positive integers.", "period_ps")


def dump_replay(manifest: object) -> bytes:
    """将 qaiji.replay/1 字典写成规范 UTF-8 字节。

    absolute_base_cycle 使用任意精度十进制串。
    period_ps 依次给出皮秒数的分子和分母。
    字段集合、基础字段或 JSON 值无效时抛出 ReplayError。
    """
    try:
        _check_manifest(manifest)
        text = canonical_json(manifest).decode()
    except (RecursionError, ValueError) as exc:
        raise ReplayError("Invalid JSON value.") from exc
    # 一次匹配一个转义序列，保留字符串中的字面反斜线。
    return re.sub(r"\\.", lambda m: _ESCAPES.get(m[0], m[0]), text).encode()


def _first_difference(left: bytes, right: bytes) -> int:
    for index, (a, b) in enumerate(zip(left, right, strict=False)):
        if a != b:
            return index
    return min(len(left), len(right))


def load_replay(data: bytes) -> dict[str, object]:
    """从规范字节读取清单字典。格式或基础字段无效时抛出 ReplayError。"""
    if type(data) is not bytes:
        raise ReplayError("Expected manifest bytes.")
    try:
        text = data.decode()
        manifest: dict[str, object] = json.loads(text)
    except UnicodeDecodeError as exc:
        raise ReplayError("Expected UTF-8.", offset=exc.start) from exc
    except json.JSONDecodeError as exc:
        offset = len(text[: exc.pos].encode())
        raise ReplayError("Invalid JSON.", offset=offset) from exc
    except (RecursionError, ValueError) as exc:
        raise ReplayError("Invalid JSON value.") from exc
    # 规范编码中每个键只出现一次。逐字节比较也能发现重复键。
    canonical = dump_replay(manifest)
    if canonical != data:
        raise ReplayError("Expected canonical JSON.", offset=_first_difference(canonical, data))
    return manifest
