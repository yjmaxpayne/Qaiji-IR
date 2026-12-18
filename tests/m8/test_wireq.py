# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""用固定字节检查独立布局的读取、写入、身份和拒收位置。"""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from qaiji.core.waveform.layout import (
    ChannelLayout,
    LayoutBinding,
    LayoutError,
    LayoutRow,
    PortGrid,
    dump_layout,
    layout_digest,
    load_layout,
)
from qaiji.core.waveform.replay import ReplayError, dump_replay, load_replay
from qaiji.core.waveform.wire import WireError, WireRecord, dump_wire, load_wire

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


_PORTS = b"p" * 32
_TRANSFORM = b"t" * 32
_G0 = PortGrid(0, _GHZ, 0)
_G1 = PortGrid(1, _GHZ, 0)
_SHARED_GRIDS = (_G0, _G1)
_FINE = _SHARED._replace(hz=2**53)
_FINE_GRIDS = (PortGrid(0, 2**53, 0), PortGrid(1, 2**53, 0))
_DECLARATIONS = {
    "late": (
        ChannelLayout((_SHARED._replace(origin_ps=2**53),)),
        (PortGrid(0, _GHZ, 2**53), PortGrid(1, _GHZ, 2**53)),
    ),
    "single": (ChannelLayout((_SINGLE,)), (_G0,)),
    "dual": (ChannelLayout(_ROWS["dual"]), _SHARED_GRIDS),
    "shared": (ChannelLayout((_SHARED,)), _SHARED_GRIDS),
    "fine": (ChannelLayout((_FINE,)), _FINE_GRIDS),
}
# 只换一个参数。网格声明由调用者提供。
_BIND_ERRORS = {
    "fine_origin": (
        "late",
        {"grids": (PortGrid(0, _GHZ, 2**53), PortGrid(1, _GHZ, 2**53 + 1))},
        0,
        1,
    ),
    "extra_grid": ("single", {"grids": _SHARED_GRIDS}, None, 1),
    "no_grid": ("single", {"grids": ()}, 0, 0),
    "short_grid": ("dual", {"grids": (_G0,)}, 1, 1),
    "grid_gap": ("dual", {"grids": (_G0, PortGrid(2, _GHZ, 0))}, 1, 1),
    "grid_repeat": ("dual", {"grids": (_G0, _G0)}, 1, 1),
    "grid_id": ("dual", {"grids": (_G0, PortGrid(True, _GHZ, 0))}, 1, 1),
    "grid_hz": ("shared", {"grids": (_G0, PortGrid(1, _GHZ // 2, 0))}, 0, 1),
    "grid_origin": ("shared", {"grids": (_G0, PortGrid(1, _GHZ, 1))}, 0, 1),
    "fine_grid": ("fine", {"grids": (_FINE_GRIDS[0], PortGrid(1, 2**53 + 1, 0))}, 0, 1),
    "float_grid": ("shared", {"grids": (_G0, PortGrid(1, float(_GHZ), 0))}, 0, 1),
    "bool_grid": ("shared", {"grids": (_G0, PortGrid(1, _GHZ, False))}, 0, 1),
    "table_size": ("single", {"port_table_sha256": _PORTS[:-1]}, None, None),
    "transform_size": ("single", {"transform_sha256": _TRANSFORM + b"x"}, None, None),
    "table_type": ("single", {"port_table_sha256": bytearray(_PORTS)}, None, None),
    "transform_type": ("single", {"transform_sha256": bytearray(_TRANSFORM)}, None, None),
    "grid_list": ("single", {"grids": [_G0]}, None, None),
    "not_grid": ("single", {"grids": (tuple(_G0),)}, 0, 0),
    "not_layout": ("single", {"layout": SimpleNamespace(rows=(_SINGLE,))}, None, None),
}
_A = (1.0, -1.0, 0.0)
_B = (-0.25, 0.5, 0.25)
_MAX = sys.float_info.max


class _Convertible:
    """可转为浮点数。构造器不接受数值参数。"""

    def __float__(self) -> float:
        return 0.0


_SAMPLE_ERRORS = {
    "short_stream": ("shared", (_B[:-1], _A), 0, 0),
    "long_stream": ("shared", (_B, _A[:-1]), 0, 0),
    "mixed_kind": ("shared", ((-0.25j, 0.5, 0.25), _A), 0, 0),
    "mixed_last": ("shared", ((-0.25, 0.5, 0.25j), _A), 0, 0),
    "wrong_kind": ("single", ((1, 2),), 0, 0),
    "foreign": ("single", ((_Convertible(),),), 0, 0),
    "missing_samples": ("dual", (_B,), 1, 1),
    "extra_samples": ("single", (_B, _A), None, 1),
    "nan": ("single", ((1.0, math.nan),), 0, 0),
    "inf": ("shared", ((1j, 2j), (complex(1.0, math.inf), 0j)), 0, 1),
    "overflow": ("shared", ((1.0, _MAX), (2.0, _MAX)), 0, 0),
    "sample_list": ("single", [_A], None, None),
    "stream_list": ("single", (list(_A),), 0, 0),
}
_MIX = ("shared_mix", "dual_mix", "ordered", "zeros", "identity", "empty_stream")


def _bind(name: str, **changes: object) -> LayoutBinding:
    layout, grids = _DECLARATIONS[name]
    fields = dict(layout=layout, grids=grids, port_table_sha256=_PORTS, transform_sha256=_TRANSFORM)
    return LayoutBinding(**(fields | changes))


def _check_rejection(case: str) -> None:
    if case in _BIND_ERRORS:
        name, changes, row, port = _BIND_ERRORS[case]
        good = _bind(name)
        assert (good.layout, good.grids) == _DECLARATIONS[name]
        assert all(repr(getattr(good, k)) != repr(v) for k, v in changes.items())
        with pytest.raises(LayoutError) as caught:
            _bind(name, **changes)
    else:
        name, samples, row, port = _SAMPLE_ERRORS[case]
        good = _bind(name)
        expected = {"dual": (_B, _B), "shared": ((-0.5, 1.0, 0.5),), "single": (_B,)}
        assert good.mix((_B,) * len(good.grids)) == expected[name]
        with pytest.raises(LayoutError) as caught:
            good.mix(samples)
    error = caught.value
    assert error.diagnostics[0].code == "layout_invalid"
    assert (error.row, error.port) == (row, port)
    assert type(error.row) is type(row) and type(error.port) is type(port)


def _check_mix(case: str) -> None:
    if case == "empty_stream":
        assert _bind("shared").mix(((), ())) == ((),)
    if case == "identity":
        raw = _LAYOUTS["shared"]
        for source, ports, transform in (
            (raw, _PORTS, _TRANSFORM),
            (raw.replace(b"[1,0]", b"[0,1]"), _PORTS, _TRANSFORM),
            (raw, b"a" * 32, _TRANSFORM),
            (raw, _PORTS, b"b" * 32),
        ):
            binding = LayoutBinding(load_layout(source), _SHARED_GRIDS, ports, transform)
            assert binding.identity == (sha256(source).digest(), ports, transform)
            assert all(type(x) is bytes for x in binding.identity)
    if case == "shared_mix":
        assert list(_A) == _WIRE["mix"]["inputs"]["1"]
        assert list(_B) == _WIRE["mix"]["inputs"]["0"]
        assert _bind("shared").mix((_B, _A)) == (tuple(_WIRE["mix"]["output"]),)
    if case == "dual_mix":
        layout = ChannelLayout((_SINGLE._replace(ports=(1,)), LayoutRow(1, 1, 3, -5, 0, (0,))))
        binding = LayoutBinding(layout, (PortGrid(0, 3, -5), _G1), _PORTS, _TRANSFORM)
        assert binding.mix((_A, _B)) == (_B, _A)
    if case == "zeros":
        _check_zeros()
    if case == "ordered":
        _check_order()


def _check_zeros() -> None:
    zeros = (-0.0, -0.0)
    for key, sign in (("shared", 0.0), ("single", -0.0)):
        bound = _bind(key)
        mixed = bound.mix((zeros,) * len(bound.grids))
        assert len(mixed) == 1
        (real,) = mixed
        (iq,) = bound.mix(((complex(-0.0, -0.0), 1j),) * len(bound.grids))
        assert type(real[0]) is float and type(iq[0]) is complex
        assert struct.pack("<ddd", real[0], iq[0].real, iq[0].imag) == struct.pack(
            "<ddd", sign, sign, sign
        )


def _check_order() -> None:
    layout = ChannelLayout((_SHARED._replace(ports=(2, 0, 1)),))
    bound = LayoutBinding(layout, (_G0, _G1, PortGrid(2, _GHZ, 0)), _PORTS, _TRANSFORM)
    for x in (1.0, 4.0):
        big = x * 2**53
        half = x * 2**-53
        assert (-big + x / 2) + big == 0.0 and x + half == x and half > 0
        values = ((-big, half), (x / 2, -x), (big, x))
        mixed = bound.mix(values)
        assert len(mixed) == 1
        (real,) = mixed
        (iq,) = bound.mix(tuple((complex(a, b), complex(b, -a)) for a, b in values))
        assert struct.pack("<dd", *real) == struct.pack("<dd", x / 2, 0.0)
        assert struct.pack("<dddd", iq[0].real, iq[0].imag, iq[1].real, iq[1].imag) == struct.pack(
            "<dddd", x / 2, 0.0, 0.0, -x / 2
        )


@pytest.mark.parametrize(
    "case", [*_ROWS, *_INVALID, "digest", *_BIND_ERRORS, *_SAMPLE_ERRORS, *_MIX]
)
def test_wireq_01(case: str) -> None:
    """用手列的行和固定字节分别检查两个方向。拒收前先检查正控。"""
    if case in _BIND_ERRORS or case in _SAMPLE_ERRORS:
        _check_rejection(case)
        return
    if case in _MIX:
        _check_mix(case)
        return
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


_DUAL = ChannelLayout(_ROWS["dual"])
_IQ = WireRecord(0, 0, 2, 0, 1, ((1.0, -0.5),))
_REAL = WireRecord(0, 0, 1, 0, 1, (0.5,))
_IDLE = WireRecord(0, 0, 0, 0, 1)
_LONG = (
    _IQ,
    WireRecord(1, 1, 1, 0, 4, (0.0, -0.0, 0.5, -1.0)),
    WireRecord(2, 0, 0, 2, 1),
)
_PERIOD = Fraction(1000)
# 每项先以记录原件编码，再只改一个字段。
_BAD_FIELDS = {
    "channel_low": (_IDLE, {"channel": -1}, 52),
    "count_low": (_IDLE, {"sample_count": -1}, 65),
    "kind_low": (_IDLE, {"kind": -1}, 56),
    "seq": (_IDLE, {"sequence": 1}, 44),
    "seq_big": (_IDLE, {"sequence": 2**64}, 44),
    "seq_type": (_IDLE, {"sequence": False}, 44),
    "channel": (_IDLE, {"channel": 2}, 52),
    "channel_big": (_IDLE, {"channel": 2**32}, 52),
    "channel_type": (_IDLE, {"channel": False}, 52),
    "kind": (_REAL, {"kind": 3}, 56),
    "kind_type": (_REAL, {"kind": True}, 56),
    "cycle": (_IDLE, {"cycle": -1}, 57),
    "cycle_big": (_IDLE, {"cycle": 2**64}, 57),
    "cycle_type": (_IDLE, {"cycle": True}, 57),
    "count": (_IDLE, {"sample_count": 0}, 65),
    "count_big": (_IDLE, {"sample_count": 2**32}, 65),
    "count_type": (_IDLE, {"sample_count": True}, 65),
    "idle_body": (_IDLE, {"samples": (0.0,)}, 69),
    "body": (_REAL, {"samples": [0.5]}, 69),
    "short_body": (_REAL, {"samples": ()}, 65),
    "long_body": (_REAL, {"samples": (0.5, 0.0)}, 65),
    "real_dim": (_REAL, {"samples": ((0.5,),)}, 69),
    "real_bool": (_REAL, {"samples": (False,)}, 69),
    "iq_flat": (_IQ, {"samples": (1.0,)}, 69),
    "iq_short": (_IQ, {"samples": ((1.0,),)}, 69),
    "iq_long": (_IQ, {"samples": ((1.0, -0.5, 0.0),)}, 69),
    "iq_list": (_IQ, {"samples": ([1.0, -0.5],)}, 69),
    "i_inf": (_IQ, {"samples": ((math.inf, -0.5),)}, 69),
    "q_nan": (_IQ, {"samples": ((1.0, math.nan),)}, 77),
    "real_nan": (
        _REAL._replace(sample_count=2, samples=(0.5, -1.0)),
        {"samples": (0.5, math.nan)},
        77,
    ),
}
_BAD_STREAMS = {
    "last_idle": ({"records": (*_LONG[:2], _LONG[2]._replace(cycle=0))}, 2, 155),
    "long_order": ({"records": (_IQ._replace(cycle=1), *_LONG[1:])}, 1, 98),
    "fractional": (
        {
            "records": (_IDLE, _IDLE._replace(sequence=1, cycle=1, channel=1)),
            "period_ps": Fraction(999),
        },
        1,
        82,
    ),
    "layout": ({"layout": None}, None, 8),
    "records": ({"records": [_IDLE]}, None, 40),
    "record": ({"records": (tuple(_IDLE),)}, 0, 44),
    "period": ({"period_ps": Fraction(0)}, None, 0),
    "period_type": ({"period_ps": 1000.0}, None, 0),
    "base_type": ({"base_cycle": True}, None, 0),
    "base_negative": ({"base_cycle": -1}, None, 0),
    "time_order": (
        {"records": (_IDLE._replace(cycle=1), _IDLE._replace(sequence=1, channel=1))},
        1,
        82,
    ),
    "channel_order": ({"records": (_IDLE._replace(channel=1), _IDLE._replace(sequence=1))}, 1, 82),
    "overlap": (
        {
            "records": (
                _REAL._replace(sample_count=2, samples=(0.5, 0.0)),
                _REAL._replace(sequence=1, cycle=1),
            )
        },
        1,
        98,
    ),
    "idle_overlap": (
        {"records": (_IDLE._replace(sample_count=2), _IQ._replace(sequence=1, cycle=1))},
        1,
        82,
    ),
    "grid": ({"records": (_IDLE._replace(cycle=1),), "period_ps": Fraction(1000, 3)}, 0, 57),
    "base": ({"period_ps": Fraction(1000, 3), "base_cycle": 2**64}, 0, 57),
    "origin": ({"layout": ChannelLayout((_SINGLE._replace(origin_ps=1),))}, 0, 57),
}


_RAW = bytes.fromhex(_WIRE["slices"]["long"])
_SHORT = bytes.fromhex(_WIRE["slices"]["short"])
_EDITS = {
    **_WIRE["wire_invalid"],
    "flags_first": (None, 4, 5, "01", True),
    "flags": (None, 7, 8, "80", True),
    "layout_last": (None, 39, 40, "00", True),
    "count_max": (None, 40, 44, "ffffffff", True),
    "seq_first": (0, 44, 45, "01", True),
    "seq_last": (2, 142, 143, "01", True),
    "channel_bad": (0, 52, 53, "02", True),
    "nan_q": (0, 77, 85, "000000000000f87f", True),
    "nan_real": (1, 134, 142, "000000000000f8ff", True),
}
_REJECT_WIRE = {
    **{name: tuple(row[:2]) for name, row in _EDITS.items()},
    "priority": (None, 3),
    "limit_count": (None, 40),
    "count_tail": (0, 65),
    "out_of_order": (1, 98),
    "off_grid": (2, 155),
    "same_channel": (2, 155),
    "cut_head": (None, 43),
    "cut_record": (2, 166),
    "cut_body": (1, 106),
    "bad_bytes": (None, 0),
    "bad_layout": (None, 8),
    "late_size": (2, 163),
    "late_i": (0, 85),
}
_READ = (
    "read_long",
    "read_short",
    "read_signed",
    "read_pair",
    "read_limits",
    "read_empty",
    "read_clock",
    "max_pair",
    "process",
)


def _seal(body: bytes) -> bytes:
    return body + sha256(body).digest()


def _broken(case: str) -> dict:
    if case in _EDITS:
        _, start, stop, replacement, seal = _EDITS[case]
        changed = _RAW[:start] + bytes.fromhex(replacement) + _RAW[stop:]
        assert len(changed) != len(_RAW) or changed != _RAW
        raw = _seal(changed[:-32]) if seal else changed
    elif case == "bad_layout":
        return {"layout": SimpleNamespace(rows=_DUAL.rows)}
    elif case == "bad_bytes":
        return {"data": bytearray(_RAW)}
    elif case == "same_channel":
        raw = _seal(_RAW[:150] + b"\x01" + _RAW[151:-32])
    elif case == "off_grid":
        return {"period_ps": Fraction(1000, 3)}
    elif case == "priority":
        raw = _seal(b"QW02" + _RAW[4:40] + b"\xff" * 4 + _RAW[44:-32])
    elif case == "limit_count":
        raw = _seal(_RAW[:40] + bytes.fromhex("02000000") + bytes(21) + bytes.fromhex("01000000"))
    elif case == "out_of_order":
        raw = _seal(_RAW[:57] + b"\x01" + _RAW[58:-32])
    elif case == "count_tail":
        raw = _seal(_SHORT[:65] + b"\x02" + _SHORT[66:-32])
    elif case == "late_size":
        raw = _seal(_RAW[:154] + b"\x01" + _RAW[155:-32])
    elif case == "late_i":
        raw = _seal(
            _SHORT[:65] + b"\x02" + _SHORT[66:-32] + bytes.fromhex("000000000000f87f") + bytes(8)
        )
    else:
        raw = _RAW[: {"cut_head": 43, "cut_record": 166, "cut_body": 141}[case]]
    return {"data": raw}


def _reject_wire(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from qaiji.core.waveform import wire

    args = dict(data=_RAW, layout=_DUAL, period_ps=_PERIOD)
    bad = _broken(case)
    with monkeypatch.context() as patch:
        if case in ("count_max", "limit_count", "count_tail", "overflow", "late_size", "cut_body"):
            patch.setattr(wire, "_read_samples", lambda *_: pytest.fail("读取样本过早"))
        with pytest.raises(WireError) as exc:
            load_wire(**(args | bad))
    error = exc.value
    expected = _REJECT_WIRE[case]
    assert error.diagnostics[0].code == "wire_invalid"
    assert (error.record, error.offset) == expected
    assert type(error.record) is type(expected[0]) and type(error.offset) is int
    assert load_wire(**args) == _LONG


def _check_wire_read(case: str) -> None:
    if case == "process":
        script = """
import sys
from fractions import Fraction

from qaiji.core.waveform.layout import load_layout
from qaiji.core.waveform.replay import ReplayError, dump_replay, load_replay
from qaiji.core.waveform.wire import dump_wire, load_wire

layout = load_layout(sys.argv[1].encode())
for raw in sys.argv[2:]:
    rows = load_wire(bytes.fromhex(raw), layout, period_ps=Fraction(1000))
    print(dump_wire(layout, rows, period_ps=Fraction(1000)).hex())
"""
        result = subprocess.run(
            [sys.executable, "-c", script, _WIRE["layouts"]["dual"], _RAW.hex(), _SHORT.hex()],
            capture_output=True,
            text=True,
            check=True,
        )
        assert result.stdout.splitlines() == [_RAW.hex(), _SHORT.hex()]
        return
    period, base = _PERIOD, 0
    if case in ("read_long", "read_short"):
        raw, expected = (_RAW, _LONG) if case == "read_long" else (_SHORT, (_IQ,))
    elif case == "read_empty":
        raw, expected = _seal(_RAW[:40] + bytes(4)), ()
    elif case == "read_limits":
        raw = _seal(_SHORT[:44] + bytes(13) + b"\xff" * 12)
        expected = (_IDLE._replace(cycle=2**64 - 1, sample_count=2**32 - 1),)
    elif case == "read_clock":
        base, period = 2**64 + 2, Fraction(1000, 3)
        raw = _seal(_SHORT[:44] + bytes(13) + b"\x03" + bytes(7) + b"\x01" + bytes(3))
        expected = (_IDLE._replace(cycle=3),)
    elif case == "read_pair":
        raw = _seal(
            _RAW[:40]
            + b"\x02"
            + bytes(3)
            + struct.pack("<QIBQId", 0, 0, 1, 0, 1, -1.0)
            + struct.pack("<QIBQId", 1, 1, 1, 0, 1, 0.5)
        )
        expected = (_REAL._replace(samples=(-1.0,)), _REAL._replace(sequence=1, channel=1))
    else:
        if case == "max_pair":
            pair = (sys.float_info.max, -math.ulp(0.0))
        else:
            assert case == "read_signed"
            pair = (float.fromhex("0x0.000000000f07fp-1022"), -0.0)
        raw = _seal(_SHORT[:65] + b"\x02" + _SHORT[66:-32] + struct.pack("<dd", *pair))
        expected = (_IQ._replace(sample_count=2, samples=(*_IQ.samples, pair)),)
    records = load_wire(raw, _DUAL, period_ps=period, base_cycle=base)
    assert type(records) is tuple and records == expected
    for row, want in zip(records, expected, strict=True):
        assert type(row) is WireRecord and all(type(v) is int for v in row[:5])
        assert type(row.samples) is tuple
        for sample, target in zip(row.samples, want.samples, strict=True):
            assert type(sample) is type(target)
            if row.kind == 2:
                assert all(type(v) is float for v in sample)
                assert struct.pack("<dd", *sample) == struct.pack("<dd", *target)
            else:
                assert struct.pack("<d", sample) == struct.pack("<d", target)
    assert dump_wire(_DUAL, records, period_ps=period, base_cycle=base) == raw


@pytest.mark.parametrize(
    "case",
    [
        "long",
        "short",
        "limits",
        "empty",
        "edges",
        "exchange",
        "aligned",
        "width",
        *_BAD_FIELDS,
        *_BAD_STREAMS,
        *_READ,
        *(f"reject_{name}" for name in _REJECT_WIRE),
    ],
)
def test_wireq_02(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """比较冻结字节。逐字段检查首个错误段和偏移。"""
    if case in _READ:
        _check_wire_read(case)
        return
    if case.startswith("reject_"):
        _reject_wire(case.removeprefix("reject_"), monkeypatch)
        return
    if case == "width":
        # 用读取长度的替身覆盖首个超宽值。避免分配数十亿个指针。
        from qaiji.core.waveform import wire

        empty = ()
        assert dump_wire(_DUAL, empty, period_ps=_PERIOD)[40:44] == bytes(4)
        monkeypatch.setattr(wire, "len", lambda x: 2**32 if x is empty else len(x), raising=False)
        with pytest.raises(WireError) as exc:
            dump_wire(_DUAL, empty, period_ps=_PERIOD)
        assert exc.value.diagnostics[0].code == "wire_invalid"
        assert exc.value.record is None and exc.value.offset == 40
        return
    if case in _BAD_FIELDS or case in _BAD_STREAMS:
        args = dict(layout=_DUAL, records=(_IDLE,), period_ps=_PERIOD)
        if case in _BAD_FIELDS:
            good, changes, offset = _BAD_FIELDS[case]
            args["records"] = (good,)
            delta, index = {"records": (good._replace(**changes),)}, 0
        else:
            delta, index, offset = _BAD_STREAMS[case]
        assert dump_wire(**args)[:4] == b"QW01"
        with pytest.raises(WireError) as exc:
            dump_wire(**(args | delta))
        assert exc.value.diagnostics[0].code == "wire_invalid"
        assert exc.value.record == index
        assert exc.value.offset == offset
        return

    if case in ("long", "short"):
        records = _LONG if case == "long" else (_IQ,)
        expected = bytes.fromhex(_WIRE["slices"][case])
        assert expected[69:85] == bytes.fromhex("000000000000f03f000000000000e0bf")
        assert dump_wire(_DUAL, records, period_ps=_PERIOD) == expected
    elif case == "empty":
        raw = dump_wire(_DUAL, (), period_ps=_PERIOD)
        assert len(raw) == 76 and raw[40:44] == bytes(4)
        assert raw[44:] == sha256(raw[:44]).digest()
    elif case == "limits":
        raw = dump_wire(
            _DUAL, (_IDLE._replace(cycle=2**64 - 1, sample_count=2**32 - 1),), period_ps=_PERIOD
        )
        assert len(raw) == 101 and raw[57:69] == b"\xff" * 12
    elif case == "exchange":
        raw = dump_wire(
            _DUAL,
            (_REAL, _REAL._replace(sequence=1, channel=1, samples=(-1.0,))),
            period_ps=_PERIOD,
        )
        assert raw[69:77] == bytes.fromhex("000000000000e03f")
        assert raw[102:110] == bytes.fromhex("000000000000f0bf")
    elif case == "edges":
        pair = (sys.float_info.max, -math.ulp(0.0))
        records = (
            _IQ._replace(samples=(pair,)),
            _REAL._replace(sequence=1, cycle=1, sample_count=2, samples=pair),
        )
        raw = dump_wire(_DUAL, records, period_ps=_PERIOD)
        expected = bytes.fromhex("ffffffffffffef7f0100000000000080")
        assert raw[69:85] == raw[110:126] == expected
    else:
        assert case == "aligned"
        records = (_IDLE, _IDLE._replace(sequence=1, cycle=3))
        raw = dump_wire(_DUAL, records, period_ps=Fraction(1000, 3), base_cycle=2**64 + 2)
        assert raw[82:90] == b"\x03" + bytes(7)


# 固定规范字节。独立预期的根来自包外，清单只保存引用。
_REPLAY = (
    r'{{"absolute_base_cycle":"18446744073709551616","adapter_version":"v2",'
    r'"binding":["{}","{}","{}"],"carrier":{{"phase":"8000000000000000"}},'
    r'"execution":"run5","external_root_sha256":"{}",'
    r'"ordered_transforms":["mix","resample"],"origins":[9,2,7],'
    r'"period_ps":[1000,3],"ports":[[0,0],[1,1]],"previous_sha256":"{}",'
    r'"program":"甲\"乙\\t\u000a","quantization":{{"bits":16}},'
    r'"resets":[0,2],"sample_sha256":"{}","sampling_transforms":["resample"],'
    r'"schema":"qaiji.replay/1","sequence_emission_bijection":[[0,"z"],[1,"b"],[2,"a"]],'
    r'"slice":2,"slice_sha256":"a656ab3072ea32736e5a764c2642478503336d5bc843d259a5acc5214c53312c",'
    r'"step_input_output_sha256":[["{}","{}"],["{}","{}"]],"target_word_sha256":"{}",'
    r'"terminal_state":{{"next":"B","slice":3}}}}'.format(*(c * 64 for c in "1234567889a"))
).encode()
_CONTRACT = json.loads(Path(__file__).with_name("contracts.json").read_bytes())["interfaces"][
    "IF-11"
]
_REPLAY_FIELDS = ["schema", *(s.split(":")[0] for s in _CONTRACT["replay"])]
_BAD_MANIFEST = {
    "P01-version": ("schema", "qaiji.replay/2"),
    "P01-extra": ("unused", 8),
    "P01-slice-type": ("slice", True),
    "P01-slice-low": ("slice", -1),
    "P01-period-type": ("period_ps", "1/2"),
    "P01-period-size": ("period_ps", [1000]),
    "P01-period-top": ("period_ps", [0, 3]),
    "P01-period-bottom": ("period_ps", [1000, 0]),
    "P01-period-bool": ("period_ps", [1000, True]),
    "P01-leaf": ("origins", [9, 2, 7.0]),
    "P05-float": ("absolute_base_cycle", float(2**64)),
    "P05-number": ("absolute_base_cycle", 7),
    "P05-empty": ("absolute_base_cycle", ""),
    "P05-negative": ("absolute_base_cycle", "-1"),
    "P05-leading": ("absolute_base_cycle", "01"),
    "P05-digits": ("absolute_base_cycle", "1３"),
}
_SPELLINGS = {
    "P01-tail": (b"3}}", b"3}} "),
    "P01-duplicate": (b'"bits":16', b'"bits":16,"bits":16'),
    "P01-order": (b'"next":"B","slice":3', b'"slice":3,"next":"B"'),
    "P01-space": (b'"run5"', b' "run5"'),
    "P01-escape": (rb"\u000a", rb"\n"),
    "P01-utf8": (b'"B"', b"\xff"),
    "P01-json": (b'"B"', b"?"),
}


def _bad_manifest(case: str) -> tuple[object, str]:
    if case == "P01-root":
        return [], ""
    doc = json.loads(_REPLAY)
    if case.startswith("P01-omit-"):
        field = case.removeprefix("P01-omit-")
        del doc[field]
    else:
        field, doc[field] = _BAD_MANIFEST[case]
    return doc, "origins/2" if case == "P01-leaf" else field


def _check_replay_fields(case: str) -> None:
    doc, field = _bad_manifest(case)
    raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    data = raw.replace(r"\n", r"\u000a").encode()
    for function, value in ((dump_replay, doc), (load_replay, data)):
        with pytest.raises(ReplayError) as caught:
            function(value)
        assert caught.value.diagnostics[0].code == "wire_invalid"
        assert caught.value.field == field


@pytest.mark.parametrize(
    "case",
    [
        "P01-write",
        "P01-read",
        "P01-type",
        "P01-key",
        "P01-root",
        "P05-base",
        "P05-relative",
        *_BAD_MANIFEST,
        *_SPELLINGS,
        *(f"P01-omit-{key}" for key in _REPLAY_FIELDS),
    ],
)
def test_wireq_03(case: str) -> None:
    """按固定字节和字段类型检查回放清单。"""
    doc = json.loads(_REPLAY)
    if case == "P01-write":
        assert set(doc) == set(_REPLAY_FIELDS)
        assert doc["schema"] == _CONTRACT["manifest"]
        data = dump_replay(dict(reversed(doc.items())))
        assert type(data) is bytes and data == _REPLAY
    elif case == "P01-read":
        result = load_replay(_REPLAY)
        assert json.dumps(result, sort_keys=True) == json.dumps(doc, sort_keys=True)
        assert result["program"] == '甲"乙\\t\n'
    elif case == "P01-type":
        with pytest.raises(ReplayError) as caught:
            load_replay(bytearray(_REPLAY))
        assert caught.value.field == ""
    elif case == "P01-key":
        doc["quantization"] = {8: 16}
        with pytest.raises(ReplayError) as caught:
            dump_replay(doc)
        assert caught.value.field == "quantization"
    elif case == "P05-base":
        for token in ("0", "18446744073709551616", "7" * 5000):
            data = _REPLAY.replace(b"18446744073709551616", token.encode())
            assert dump_replay({**doc, "absolute_base_cycle": token}) == data
            assert load_replay(data)["absolute_base_cycle"] == token
    elif case == "P05-relative":
        args = {"period_ps": _PERIOD, "base_cycle": int(doc["absolute_base_cycle"])}
        last = _IDLE._replace(cycle=2**64 - 1)
        assert dump_wire(_DUAL, (last,), **args)[57:65] == b"\xff" * 8
        with pytest.raises(WireError) as caught:
            dump_wire(_DUAL, (last._replace(cycle=2**64),), **args)
        assert (caught.value.offset, caught.value.record) == (57, 0)
    elif case in _SPELLINGS:
        before, after = _SPELLINGS[case]
        assert _REPLAY.count(before) == 1
        data = _REPLAY.replace(before, after)
        with pytest.raises(ReplayError) as caught:
            load_replay(data)
        assert caught.value.diagnostics[0].code == "wire_invalid"
        assert caught.value.offset == next(
            i for i, x in enumerate(data) if i == len(_REPLAY) or x != _REPLAY[i]
        )
    else:
        _check_replay_fields(case)
