# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""用固定字节检查独立布局的读取、写入、身份和拒收位置。"""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

import pytest

from qaiji.core.waveform.layout import (
    ChannelLayout,
    LayoutError,
    LayoutRow,
    dump_layout,
    layout_digest,
    load_layout,
)

_GHZ = 1_000_000_000
_SINGLE = LayoutRow(0, 1, _GHZ, 0, 0, (0,))
_SHARED = LayoutRow(0, 1, _GHZ, 0, 1, (1, 0))
_ROWS = {
    "single": (_SINGLE,),
    "dual": (_SINGLE, LayoutRow(1, 1, _GHZ, 0, 0, (1,))),
    "shared": (_SHARED,),
    "split": (_SINGLE, LayoutRow(1, 1, _GHZ, 0, 1, (1, 2))),
    "limits": (
        LayoutRow(0, 1, 1, -(2**63), 0, (1,)),
        LayoutRow(1, 1, 2**64 - 1, 2**63 - 1, 0, (0,)),
    ),
}
_WIRE = json.loads(Path(__file__).with_name("fixtures").joinpath("wire.json").read_bytes())
_LAYOUTS = {key: value.encode() for key, value in _WIRE["layouts"].items()}
_LAYOUTS["split"] = b'["QL1",[[0,1,1000000000,0,0,[0]],[1,1,1000000000,0,1,[1,2]]]]'
_LAYOUTS["limits"] = (
    b'["QL1",[[0,1,1,-9223372036854775808,0,[1]],'
    b"[1,1,18446744073709551615,9223372036854775807,0,[0]]]]"
)

# 每次替换一处。末两列是错误行号和端口号。
_INVALID = {
    "version": ("single", b"QL1", b"QL2", None, None),
    "space": ("single", b"[[", b"[ [", None, None),
    "extra": ("single", b"[0]", b"[0],0", 0, None),
    "bool": ("single", b",1,", b",true,", 0, 0),
    "float": ("single", b",1,", b",1.0,", 0, 0),
    "channel": ("dual", b"[1,1,", b"[0,1,", 1, 1),
    "direction": ("dual", b"[1,1,", b"[1,0,", 1, 1),
    "hz_zero": ("single", b"1000000000", b"0", 0, 0),
    "hz_high": ("single", b"1000000000", b"18446744073709551616", 0, 0),
    "origin_low": ("single", b",0,0,", b",-9223372036854775809,0,", 0, 0),
    "origin_high": ("single", b",0,0,", b",9223372036854775808,0,", 0, 0),
    "channel_low": ("single", b"[0,", b"[-1,", 0, 0),
    "channel_high": ("single", b"[0,", b"[4294967296,", 0, 0),
    "port_low": ("single", b"[0]", b"[-1]", 0, -1),
    "port_high": ("single", b"[0]", b"[4294967296]", 0, 2**32),
    "repeat": ("shared", b"[1,0]", b"[1,0,0]", 0, 0),
    "cross": ("split", b"[1,2]", b"[1,2,0]", 1, 0),
    "gap": ("single", b"[0]", b"[1]", 0, 1),
    "empty": ("single", b"[0]", b"[]", 0, None),
    "undeclared": ("shared", b",1,[", b",0,[", 0, 1),
    "solo": ("single", b",0,[", b",1,[", 0, 0),
    "unknown": ("single", b",0,[", b",2,[", 0, 0),
    "bad_port": ("shared", b"[1,0]", b"[1,false]", 0, None),
    "bad_ports": ("single", b"[0]", b"0", 0, None),
    "bad_rows": ("single", _LAYOUTS["single"], b'["QL1",null]', None, None),
    "bad_json": ("single", b"QL1", b"\xff", None, None),
}


@pytest.mark.parametrize("case", [*_ROWS, *_INVALID, "digest"])
def test_wireq_01(case: str) -> None:
    """用手列的行和固定字节分别检查两个方向。拒收前先检查正控。"""
    if case == "digest":
        shared = _LAYOUTS["shared"]
        swapped = shared.replace(b"[1,0]", b"[0,1]")
        assert shared != swapped
        for raw in (shared, swapped):
            assert layout_digest(load_layout(raw)) == sha256(raw).digest()
        return
    key = case if case in _ROWS else _INVALID[case][0]
    raw = _LAYOUTS[key]
    expected = ChannelLayout(_ROWS[key])
    assert dump_layout(expected) == raw
    assert load_layout(raw) == expected
    if case in _ROWS:
        return

    _, old, new, row, port = _INVALID[case]
    assert raw.count(old) == 1 and old != new
    bad = raw.replace(old, new)
    with pytest.raises(LayoutError) as caught:
        load_layout(bad)
    error = caught.value
    assert error.diagnostics[0].code == "layout_invalid"
    assert (error.row, error.port) == (row, port)
    assert type(error.row) is type(row) and type(error.port) is type(port)
