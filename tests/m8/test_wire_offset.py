# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""用固定切片检查末段之后的首个错误字节。"""

from __future__ import annotations

import json
import struct
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

import pytest

from qaiji.core.waveform.layout import load_layout
from qaiji.core.waveform.wire import WireError, dump_wire, load_wire

_WIRE = json.loads((Path(__file__).parent / "fixtures" / "wire.json").read_text(encoding="utf-8"))
_LONG = bytes.fromhex(_WIRE["slices"]["long"])
_SHORT = bytes.fromhex(_WIRE["slices"]["short"])


def _insert(payload: bytes) -> bytes:
    """末段为空闲段。在段尾插入载荷后重新计算摘要。"""
    body = _LONG[:167] + payload
    return body + sha256(body).digest()


def _flip(data: bytes, *positions: int) -> bytes:
    edited = bytearray(data)
    for index in positions:
        edited[index] ^= 1
    return bytes(edited)


@pytest.mark.parametrize(
    ("valid", "data", "offset"),
    [
        pytest.param(_LONG, _insert(struct.pack("<d", 0.5)), 167, id="insert"),
        pytest.param(_LONG, _insert(_LONG[167:170] + b"\x00"), 170, id="prefix"),
        pytest.param(_LONG, _flip(_LONG, 167), 167, id="first"),
        pytest.param(_LONG, _flip(_LONG, 180, 196), 180, id="middle"),
        pytest.param(_SHORT, _flip(_SHORT, 116), 116, id="last"),
        pytest.param(_LONG, _LONG[:174], 174, id="cut"),
        pytest.param(_SHORT, _SHORT + b"\xff\x00", 117, id="extra"),
    ],
)
def test_wire_tail(valid: bytes, data: bytes, offset: int) -> None:
    """报告首个不同、缺失或多余的字节。片尾错误没有段号。"""
    layout = load_layout(_WIRE["layouts"]["dual"].encode())
    period = Fraction(1000)
    records = load_wire(valid, layout, period_ps=period)
    assert dump_wire(layout, records, period_ps=period) == valid
    assert data[:offset] == valid[:offset]
    assert data[offset : offset + 1] != valid[offset : offset + 1]
    if len(data) == 207:
        assert (
            sha256(data).hexdigest()
            == "6fb2d9ff3c61ba467ed0fd31872cc9b39803a9021fdd4ec15e9cd1ada51de8e0"
        )

    with pytest.raises(WireError) as exc:
        load_wire(data, layout, period_ps=period)
    error = exc.value
    assert error.diagnostics[0].code == "wire_invalid"
    assert error.record is None
    assert type(error.offset) is int
    assert error.offset == offset
    field = "length" if len(valid) != len(data) else "digest"
    assert f"The slice {field} is incorrect." in error.diagnostics[0].message
