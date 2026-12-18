# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""用固定字节检查独立布局的读取、写入、身份和拒收位置。"""

from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import pytest

from qaiji.core.waveform import Channel, dump_waveform, load_waveform
from qaiji.core.waveform.errors import WaveformContractError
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
from qaiji.core.waveform.replay import (
    ReplayError,
    dump_replay,
    load_replay,
    load_stream,
    verify_replay,
)
from qaiji.core.waveform.wire import (
    MigratedSegment,
    WireError,
    WireRecord,
    dump_wire,
    load_wire,
    migrate_segment,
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
from dataclasses import replace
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


_LINKS = "sequence_emission_bijection"
_DIAGNOSES = {
    "P07-repeat": "Duplicate emission key.",
    "P07-stale": "The key refers to a different slice.",
    "P07-bool": "The key refers to a different slice.",
    **{
        f"P07-{name}": "Expected a sequence number and a key with five fields."
        for name in ("next", "sequence", "shape", "parts", "rows", "kind")
    },
    "P08-layout": "The layout or port digest differs.",
    "P08-table": "The layout or port digest differs.",
    "P08-digest": "The slice digest differs.",
    "P08-short": "Expected three digests.",
}
_STREAM_ERRORS = {
    "P02-reference": "/0/slice",
    "P02-parent": "/1/previous_sha256",
    "P08-nonlist": "/1/binding",
    "P08-short": "/1/binding",
    "P07-expect": f"/1/{_LINKS}/2",
    "P07-length": "/1/origins/3",
    "P07-target": "/1/origins",
    "P02-repeat": "/1/slice",
    "P02-gap": "/1/slice",
    "P02-index": "/2/slice",
    "P02-first": "/0/previous_sha256",
    "P02-previous": "/2/previous_sha256",
    "P02-tail": "/2/slice",
    "P02-extra": "/2/slice",
    "P02-empty": "/0/slice",
    "P03-program": "/0/program",
    "P03-run": "/1/execution",
    "P03-stop": "/2/terminal_state",
    "P03-source": "/1/origins/1",
    "P04-pad": "/2/slice_sha256",
    "P05-base-drift": "/1/absolute_base_cycle",
    "P06-period": "/0/period_ps",
    "P06-overlap": "/2/0",
    "P06-order": "/2/0",
    "P07-origin": "/1/origins/2",
    "P07-where": "/1/origins/1",
    "P07-container": f"/1/{_LINKS}",
    **{
        f"P07-{name}": f"/1/{_LINKS}/{index}"
        for name, index in (
            ("delete", 2),
            ("add", 3),
            ("repeat", 2),
            ("link", 2),
            ("next", 1),
            ("shape", 1),
            ("rows", 1),
            ("kind", 1),
            ("sequence", 1),
            ("parts", 1),
            ("stale", 1),
            ("bool", 1),
        )
    },
    "P08-layout": "/1/binding",
    "P08-table": "/1/binding",
    "P08-binding": "/1/binding",
    "P08-ports": "/1/ports",
    "P08-order": "/1/ordered_transforms",
    "P08-swap": "/1/ordered_transforms",
    "P08-digest": "/1/slice_sha256",
}
_STREAM_CASES = (
    "P02-prefix",
    "P04-edge",
    "P04-read",
    "P04-zero",
    "P05-large",
    "P06-grid",
    *_STREAM_ERRORS,
)


def _json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def _retime(raw: bytes, start: int, cycle: int, channel: int = 0) -> bytes:
    body = bytearray(raw[:-32])
    struct.pack_into("<I", body, start + 8, channel)
    struct.pack_into("<Q", body, start + 13, cycle)
    return bytes(body) + sha256(body).digest()


def _stream_docs(payloads: list[bytes], bases: list[str]) -> list[dict]:
    # 首片用 null。后片取前一规范清单原始字节的摘要。
    docs = []
    ports = [[0, _GHZ, 0], [1, _GHZ, 0]]
    binding = [
        sha256(_LAYOUTS["dual"]).hexdigest(),
        sha256(_json_bytes(ports)).hexdigest(),
        "3" * 64,
    ]
    for index, raw in enumerate(payloads):
        doc = json.loads(_REPLAY)
        count = int.from_bytes(raw[40:44], "little")
        keys = [[8, "门", 1, 4, index], [2, "读", 3, 6, index], [9, "门", 1, 4, index]]
        doc.update(
            program="程序甲",
            slice=index,
            execution="run5",
            previous_sha256=sha256(_json_bytes(docs[-1])).hexdigest() if docs else None,
            absolute_base_cycle=bases[index],
            period_ps=[1000, 3] if index == 0 else [1000, 1],
            slice_sha256=sha256(raw).hexdigest(),
            binding=binding.copy(),
            ports=ports,
            origins=[9, 2, 7][:count],
            terminal_state={"next": "B", "visit": 10 + index},
            sequence_emission_bijection=list(map(list, enumerate(keys[:count]))),
        )
        docs.append(doc)
    return docs


def _change_link(case: str, links: list) -> None:
    match case:
        case "P07-delete":
            links.pop()
        case "P07-add":
            links.append([3, [10, "门", 1, 4, 1]])
        case "P07-repeat":
            links[2][1] = links[0][1]
        case "P07-link":
            links[2][1][0] = 6
        case "P07-shape":
            links[1].pop()
        case "P07-rows":
            links[1] = "01"
        case "P07-kind":
            links[1][1] = "12345"
        case "P07-sequence":
            links[1][0] = True
        case "P07-next":
            links[1][0] = 2
        case "P07-parts":
            links[1][1].pop()
        case "P07-stale":
            links[1][1][-1] = 0
        case "P07-bool":
            links[1][1][-1] = True
        case _:
            raise AssertionError(case)


def _stream_input(case: str) -> tuple:
    # 手写网格与实发拍。基数故意超过解释器的十进制转换上限。
    if case in {"P02-reference", "P02-parent", "P02-prefix"}:
        body = _SHORT[:40] + bytes(4)
        empty = body + sha256(body).digest()
        doc = _stream_docs([empty], ["0"])[0]
        first = _json_bytes(doc)
        doc.update(slice=1, previous_sha256=sha256(first).hexdigest())
        second = _json_bytes(doc)
        packets = ((first, empty), (second, empty))
        if case == "P02-reference":
            return packets, (second, first)
        if case == "P02-parent":
            return packets, (first, _json_bytes({**doc, "previous_sha256": "f" * 64}))
        return packets, (first, second)
    payloads = [_retime(_SHORT, 44, 3), _RAW, _retime(_SHORT, 44, 3)]
    bases = ["0", "4", "1" + "0" * 4999]
    if case == "P06-grid":
        payloads[0] = _retime(_SHORT, 44, 2)
    if case == "P04-edge":
        payloads[2] = _retime(_SHORT, 44, 0, 1)
        bases[2] = "8"
    if case == "P06-overlap":
        payloads[2] = _retime(_SHORT, 44, 0, 1)
        bases[2] = "7"
    if case == "P06-order":
        payloads[1] = _retime(_RAW, 142, 6)
        payloads[2] = _retime(_SHORT, 44, 0, 1)
        bases[2] = "8"
    docs = _stream_docs(payloads, bases)
    expected = tuple(map(_json_bytes, docs))
    mid = docs[1]
    match case:
        case "P02-index":
            docs[2]["slice"] = 5
        case "P02-first":
            docs[0]["previous_sha256"] = "0" * 64
        case "P02-previous":
            docs[2]["previous_sha256"] = mid["slice_sha256"]
        case "P03-program":
            docs[0]["program"] = "程序乙"
        case "P03-run":
            mid["execution"] = "run6"
        case "P03-stop":
            docs[2]["terminal_state"]["next"] = "return"
        case "P03-source":
            mid["origins"][1] = 3
        case "P04-pad":
            payloads[2] = _RAW
            docs[2] = _stream_docs(payloads, bases)[2]
        case "P05-base-drift":
            mid["absolute_base_cycle"] = "5"
        case "P06-period":
            docs[0]["period_ps"] = [2000, 3]
        case "P07-origin":
            mid["origins"].pop()
        case "P07-where":
            mid["origins"][1:] = [7, 2]
        case "P07-container":
            mid[_LINKS] = ""
        case "P08-nonlist":
            mid["binding"] = 7
        case "P08-short":
            mid["binding"].pop()
        case "P07-expect" | "P07-length" | "P07-target":
            target = json.loads(expected[1])
            if case == "P07-expect":
                target[_LINKS].pop()
            elif case == "P07-length":
                target["origins"].append(1)
            else:
                target["origins"] = 7
            expected = (expected[0], _json_bytes(target), expected[2])
        case "P08-layout":
            mid["binding"][0] = "0" * 64
        case "P08-table":
            mid["binding"][1] = "0" * 64
        case "P08-binding":
            mid["binding"][2] = "0" * 64
        case "P08-ports":
            mid["ports"] = [[0, _GHZ, 0], [1, _GHZ, -3]]
        case "P08-order" | "P08-swap":
            mid["ordered_transforms"].reverse()
            if case == "P08-swap":
                mid["binding"][2] = sha256(_json_bytes(mid["ordered_transforms"])).hexdigest()
        case "P08-digest":
            mid["slice_sha256"] = "0" * 64
        case _ if case.startswith("P07-"):
            _change_link(case, mid[_LINKS])
    for i in (1, 2):
        if not (case == "P02-previous" and i == 2):
            docs[i]["previous_sha256"] = sha256(_json_bytes(docs[i - 1])).hexdigest()
    packets = tuple(zip(map(_json_bytes, docs), payloads, strict=True))
    if case == "P02-repeat":
        packets = packets[:1] + packets
    if case == "P02-gap":
        packets = packets[::2]
    if case == "P02-tail":
        packets = packets[:-1]
    if case == "P02-extra":
        expected = expected[:-1]
    if case == "P02-empty":
        packets = ()
    return packets, expected


def _check_stream_case(case: str) -> None:
    good, reference = _stream_input("P04-read")
    assert json.loads(good[0][0])["previous_sha256"] is None
    assert json.loads(good[2][0])["previous_sha256"] == sha256(good[1][0]).hexdigest()
    assert json.loads(good[1][0])[_LINKS][0][1][0] != json.loads(good[1][0])[_LINKS][2][1][0]
    result = load_stream(good, _DUAL, expected=reference)
    if case == "P04-read":
        assert tuple(map(len, result)) == (1, 3, 1)
        assert result[0] == (_IQ._replace(cycle=3),)
        assert result[1] == tuple(row._replace(cycle=row.cycle + 4) for row in _LONG)
        assert result[2][0].samples == ((1.0, -0.5),)
    elif case == "P04-zero":
        assert struct.pack("<4d", *result[1][1].samples) == _RAW[110:142]
        assert _RAW[125] == 128
    elif case == "P05-large":
        assert type(result[2][0].cycle) is int
        assert result[2][0].cycle == 10**4999 + 3
    else:
        packets, expected = _stream_input(case)
        if case == "P02-prefix":
            assert load_stream(packets, _DUAL, expected=expected) == ((), ())
            return
        if case == "P04-edge":
            records = load_stream(packets, _DUAL, expected=expected)
            assert records[2] == (_IQ._replace(channel=1, cycle=8),)
            return
        if case == "P06-grid":
            with pytest.raises(WireError) as caught:
                load_stream(packets, _DUAL, expected=expected)
            assert (caught.value.offset, caught.value.record) == (57, 0)
            return
        with pytest.raises(WaveformContractError) as raised:
            load_stream(packets, _DUAL, expected=expected)
        diag = raised.value.diagnostics[0]
        assert diag.code == ("stream_order" if case.startswith("P02-") else "wire_invalid")
        assert diag.path == _STREAM_ERRORS[case]
        # 外部预期也会拒收此类输入。须先定位包内错误。
        if case in _DIAGNOSES:
            assert diag.message == _DIAGNOSES[case]


_FORGERIES = ("P11-root", "P11-reorder", "P11-self", "P11-omit", "P11-replace", "P11-type")
_DELIVERY_ERRORS = {
    "P09-sampling": "/1/sampling_transforms",
    "P09-first": "/1/step_input_output_sha256/0/0",
    "P09-last": "/1/step_input_output_sha256/1/1",
    "P09-middle": "/1/step_input_output_sha256/1/0",
    "P09-intermediate": "/1/step_input_output_sha256/0/1",
    "P09-few": "/1/step_input_output_sha256",
    "P09-many": "/1/step_input_output_sha256",
    "P09-pair": "/1/step_input_output_sha256/0",
    "P09-pairs": "/1/step_input_output_sha256",
    "P09-digest": "/1/step_input_output_sha256/0/1",
    "P09-order": "/1/ordered_transforms",
    "P09-order-type": "/1/ordered_transforms",
    "P09-sample-type": "/1/sampling_transforms",
    "P09-binding": "/1/binding/2",
    "P10-missing": "/1/envelope",
    "P10-object": "/1/envelope",
    "P10-real": "/1/envelope/0",
    "P10-channel": "/1/envelope/1",
    "P10-empty": "/1/envelope",
    "P10-swap": "/1/envelope",
    "P10-wire": "/1/wire",
    "P10-pointer": "/1/wire",
    "P10-extra": "/0/envelope",
    "P11-version": "/1/adapter_version",
    "P11-quantization": "/1/quantization",
    "P11-carrier": "/1/carrier",
    "P11-reset": "/1/resets",
    "P11-samples": "/1/sample_sha256",
    "P11-expected-samples": "/1/sample_sha256",
    "P11-expected-target": "/1/target_word_sha256",
    "P11-digest": "/1/target_word_sha256",
    "P11-reference": "/1/ports",
    "P11-payload": "/1/sample_sha256",
    "P11-target": "/1/target_word_sha256",
    "P11-object": "/1/target_word_sha256",
    "P11-claim": "/1/external_root_sha256",
    "P11-ref": "/1/external_root_sha256",
    "P11-forged": "/1/slice_sha256",
}
_DELIVERY_ERRORS.update(dict.fromkeys(_FORGERIES, "/external_root_sha256"))

_DELIVERY_ERRORS.update(
    {
        "P09-unlinked": "/1/step_input_output_sha256",
        "P09-ref-count": "/1/step_input_output_sha256",
        "P09-ref-type": "/1/step_input_output_sha256",
        "P09-ref-input": "/1/step_input_output_sha256/0/0",
        "P09-ref-shape": "/1/step_input_output_sha256/0",
        "P10-json": "/1/wire",
        "P11-form": "/external_root_sha256",
        "P11-iq-type": "/external_root_sha256",
    }
)


def _delivery_wire(*channels: tuple[float, ...]) -> bytes:
    """按独立段头生成等长通道。每段包含一个样本。"""
    layout_id = sha256(_LAYOUTS["dual"]).digest()
    header = b"QW01" + bytes(4) + layout_id + len(channels).to_bytes(4, "little")
    for i, values in enumerate(channels):
        header += struct.pack("<QIBQI", i, i, len(values), 0, 1)
        header += struct.pack(f"<{len(values)}d", *values)
    return _seal(header)


def _evidence(case: str) -> tuple:
    """独立构造清单、外部根和实收包。"""
    physical = _delivery_wire((-0.0,), (0.5,))
    swapped = _delivery_wire((0.5,), (-0.0,))
    iq = _delivery_wire((1.0, -0.5), (-1.0, 0.0))
    other = _delivery_wire((1.0, -0.5), (-1.0, -0.0))
    assert physical[69:77] == bytes(7) + b"\x80"
    assert physical[69:77] == swapped[102:110] != physical[102:110] == swapped[69:77]
    assert other != iq and len(other) == len(iq)
    words = (b"\x00\x00\x00\x40", b"\x80\x01\x00\x40")
    raw = swapped if case == "P11-self" else physical
    iq = {
        "P10-empty": _delivery_wire(),
        "P10-real": physical,
        "P10-channel": _delivery_wire((1.0, -0.5), (0.0,)),
        "P11-replace": other,
    }.get(case, iq)
    ids = [None, None if case == "P11-omit" else sha256(iq).hexdigest()]
    passthrough = case in ("P09-empty", "P09-unlinked")
    if passthrough:
        ids[1] = None
        raw = _delivery_wire()
        words = (words[0], b"" if case == "P09-empty" else b"error")
    docs = _stream_docs([physical, raw], ["0", "9"])
    for i, d in enumerate(docs):
        d["previous_sha256"] = d["external_root_sha256"] = None
        source = sha256((physical, raw)[i][44:-32]).hexdigest()
        dest = sha256(words[i]).hexdigest()
        middle = sha256(bytes([i, 7])).hexdigest()
        d.update(
            ordered_transforms=["resample", "encode"],
            sample_sha256=source,
            target_word_sha256=dest,
            step_input_output_sha256=[[ids[i] or source, middle], [middle, dest]],
        )
        d["binding"][2] = sha256(
            _json_bytes(
                [
                    "v2",
                    {"bits": 16},
                    {"phase": "8000000000000000"},
                    [0, 2],
                    ["resample", "encode"],
                    ["resample"],
                ]
            )
        ).hexdigest()

    # 共同错误也要在独立检查下拒收。生成摘要后再注入仅实收侧的错误。
    item = docs[1]
    if passthrough:
        item.update(ordered_transforms=[], sampling_transforms=[], step_input_output_sha256=[])
        item["binding"][2] = sha256(
            _json_bytes(["v2", {"bits": 16}, {"phase": "8000000000000000"}, [0, 2], [], []])
        ).hexdigest()
    steps = item["step_input_output_sha256"]
    bad = "b" * 64
    if case == "P09-first":
        steps[0][0] = bad
    if case == "P09-last":
        steps[1][1] = bad
    if case == "P09-middle":
        steps[1][0] = bad
    if case == "P09-few":
        steps.pop()
    if case == "P09-many":
        steps.append(steps[0])
    if case == "P09-pair":
        steps[0].pop()
    if case == "P09-pairs":
        item["step_input_output_sha256"] = 8
    if case == "P09-digest":
        steps[0][1] = steps[1][0] = "x" * 64
    if case == "P09-order-type":
        item["ordered_transforms"] = "ab"
    if case == "P09-sample-type":
        item["sampling_transforms"] = ""
    if case == "P09-binding":
        item["binding"][2] = bad
    if case == "P11-payload":
        item["sample_sha256"] = bad
    received = json.loads(_json_bytes(item))
    if case == "P09-ref-count":
        steps.pop()
    if case == "P09-ref-type":
        item["step_input_output_sha256"] = 8
    if case == "P09-ref-input":
        steps[0][0] = bad
    if case == "P09-ref-shape":
        steps[0] = False
    if case == "P11-expected-samples":
        item["sample_sha256"] = bad
    if case == "P11-expected-target":
        item["target_word_sha256"] = bad
    if case == "P11-reference":
        item["ports"] = [[0, _GHZ, 9], [1, _GHZ, 0]]
    leaves = [
        [sha256(_json_bytes(doc)).hexdigest(), key] for doc, key in zip(docs, ids, strict=True)
    ]
    root = sha256(_json_bytes(leaves)).digest()
    for d in [*docs, received]:
        d["external_root_sha256"] = root.hex()
    head = _json_bytes(docs[0])
    item["previous_sha256"] = received["previous_sha256"] = sha256(head).hexdigest()

    if case == "P09-sampling":
        received["sampling_transforms"] = []
    if case == "P09-order":
        received["ordered_transforms"].reverse()
    if case == "P09-intermediate":
        chain = received["step_input_output_sha256"]
        chain[0][1] = chain[1][0] = bad
    if case == "P11-version":
        received["adapter_version"] = "v3"
    if case == "P11-quantization":
        received["quantization"]["bits"] = 15
    if case == "P11-carrier":
        received["carrier"]["phase"] = "0" * 16
    if case == "P11-reset":
        received["resets"][1] = 5
    if case == "P11-samples":
        received["sample_sha256"] = bad
    if case == "P11-digest":
        received["target_word_sha256"] = bad
    if case == "P11-claim":
        received["external_root_sha256"] = bad
    if case == "P11-ref":
        item["external_root_sha256"] = bad
    if case == "P11-forged":
        raw = swapped
        received["slice_sha256"] = sha256(raw).hexdigest()
        received["sample_sha256"] = sha256(raw[44:-32]).hexdigest()
    envelope = {
        "P10-missing": None,
        "P10-object": object(),
        "P10-swap": other,
        "P11-omit": None,
    }.get(case, iq)
    if passthrough:
        envelope = None
    sample = {"P10-wire": None, "P10-pointer": object()}.get(case, raw)
    target = {"P11-object": bytearray(words[1]), "P11-target": words[1][:-1] + b"A"}.get(
        case, words[1]
    )
    packets = (
        (head, physical, iq if case == "P10-extra" else None, words[0]),
        (_json_bytes(received), sample, envelope, target),
    )
    expected = ((head, ids[0]), (_json_bytes(item), ids[1]))
    if case == "P10-json":
        packets = (packets[0], packets[1][0])
    if case == "P11-form":
        expected = (expected[0], expected[1][0])
    if case == "P11-iq-type":
        expected = (expected[0], (expected[1][0], object()))
    return packets, expected[::-1] if case == "P11-reorder" else expected, root


_ENVELOPE_TIMES = {
    # First channel, first time in ns, sample count, missing middle envelope, idle, error path.
    "P10-touch": (0, 0, 9, False, False, None),
    "P10-touch-gap": (0, 0, 9, True, False, None),
    "P10-overlap": (0, 0, 10, False, False, "/1/envelope/0"),
    "P10-overlap-gap": (0, 0, 10, True, False, "/2/envelope/0"),
    "P10-reverse": (1, 10, 1, False, False, "/1/envelope/0"),
    "P10-parallel": (1, 9, 1, False, False, None),
    "P10-idle": (0, 0, 10, False, True, "/1/envelope/0"),
    "P10-second": (1, 0, 10, False, True, "/1/envelope/1"),
    "P10-offset": (0, 8, 2, False, False, "/1/envelope/0"),
}


def _check_envelope_times(case: str) -> None:
    """按独立的样本区间检查复包络。主片与复包络可并行。"""
    channel, start, count, gap, idle, path = _ENVELOPE_TIMES[case]
    assert tuple(row.hz for row in _DUAL.rows) == (_GHZ, _GHZ)
    bases = (0, 5, 9) if gap else (0, 9)
    first = _delivery_wire()[:40] + struct.pack("<IQIBQI", 1, 0, channel, 2, start * 3, count)
    first = _seal(first + struct.pack("<dd", -1.0, 0.25) * count)
    last = _delivery_wire((), (1.0, -0.5)) if idle else _delivery_wire((1.0, -0.5))
    assert struct.unpack_from("<QIBQI", first, 44) == (0, channel, 2, start * 3, count)
    assert struct.unpack_from("<QIBQI", last, 44) == (0, 0, 0 if idle else 2, 0, 1)
    if idle:
        assert struct.unpack_from("<QIBQI", last, 69) == (1, 1, 2, 0, 1)
    envelopes = (first, None, last) if gap else (first, last)
    (head, tail), _, _ = _evidence("P11-read")
    entries = (head, head, tail) if gap else (head, tail)
    docs = []
    leaves = []
    for i, ((data, raw, _, _), envelope) in enumerate(zip(entries, envelopes, strict=True)):
        doc = json.loads(data)
        doc.update(
            slice=i,
            previous_sha256=None,
            external_root_sha256=None,
            absolute_base_cycle=str(bases[i]),
            period_ps=[1000, 3 if i == 0 else 1],
        )
        for _, key in doc["sequence_emission_bijection"]:
            key[-1] = i
        digest = sha256(envelope).hexdigest() if envelope else None
        doc["step_input_output_sha256"][0][0] = digest or sha256(raw[44:-32]).hexdigest()
        leaves.append([sha256(_json_bytes(doc)).hexdigest(), digest])
        docs.append(doc)
    root = sha256(_json_bytes(leaves)).digest()
    previous = None
    packets = []
    expected = []
    for i, doc in enumerate(docs):
        doc.update(previous_sha256=previous, external_root_sha256=root.hex())
        data = _json_bytes(doc)
        previous = sha256(data).hexdigest()
        expected.append((data, leaves[i][1]))
        packets.append((data, entries[i][1], envelopes[i], entries[i][3]))
    if path is not None:
        with pytest.raises(WaveformContractError) as raised:
            verify_replay(tuple(packets), _DUAL, expected=tuple(expected), root_sha256=root)
        diag = raised.value.diagnostics[0]
        assert (diag.code, diag.path) == ("wire_invalid", path)
        return
    result = verify_replay(tuple(packets), _DUAL, expected=tuple(expected), root_sha256=root)
    assert result == tuple(
        (WireRecord(0, 0, 1, base, 1, (-0.0,)), WireRecord(1, 1, 1, base, 1, (0.5,)))
        for base in bases
    )
    assert all(struct.pack("<d", *rows[0].samples) == bytes(7) + b"\x80" for rows in result)


def _check_delivery(case: str) -> None:
    packets, expected, root = _evidence("P11-read")
    assert expected[0][1] is None and expected[1][1] == sha256(packets[1][2]).hexdigest()
    assert packets[0][3] != packets[1][3]
    result = verify_replay(packets, _DUAL, expected=expected, root_sha256=root)
    if case == "P11-read":
        assert tuple(map(len, result)) == (2, 2)
        assert result[0][1] == WireRecord(1, 1, 1, 0, 1, (0.5,))
        assert result[1][0].cycle == 9
        assert struct.pack("<d", *result[1][0].samples) == bytes(7) + b"\x80"
        return
    packets, expected, updated = _evidence(case)
    if case not in _FORGERIES:
        root = updated
    elif case in ("P11-self", "P11-omit", "P11-replace"):
        assert root != updated
    elif case == "P11-root":
        root = bytes(32)
    elif case == "P11-type":
        root = bytearray(root)
    if case == "P09-empty":
        assert verify_replay(packets, _DUAL, expected=expected, root_sha256=root) == (result[0], ())
        return
    with pytest.raises(WaveformContractError) as raised:
        verify_replay(packets, _DUAL, expected=expected, root_sha256=root)
    diag = raised.value.diagnostics[0]
    assert diag.code == "wire_invalid"
    assert diag.path == _DELIVERY_ERRORS[case]


@pytest.mark.parametrize(
    "case",
    [
        *_STREAM_CASES,
        *_ENVELOPE_TIMES,
        "P11-read",
        "P09-empty",
        *_DELIVERY_ERRORS,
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
    if case in _ENVELOPE_TIMES:
        _check_envelope_times(case)
    elif case in _DELIVERY_ERRORS or case in ("P11-read", "P09-empty"):
        _check_delivery(case)
    elif case in _STREAM_CASES:
        _check_stream_case(case)
    elif case == "P01-write":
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


@pytest.mark.parametrize(
    "case",
    [
        "M01",
        "M02",
        "M02-type",
        "M03",
        "M03-sparse",
        "M04-grid",
        "M04-basis",
        "M04-rate",
        "M05-port",
        "M05-time",
        "M04-mix",
        "M05-extra",
        "M05-segment",
        "M06",
    ],
)
def test_wireq_04(case: str) -> None:
    """迁移旧段时保留通道总和的原始字节。缺少依据时仍可读取旧文档。"""
    legacy = json.loads(Path(__file__).with_name("fixtures").joinpath("legacy.json").read_bytes())
    spec = legacy["migration"]
    raw = legacy["waveform"].encode()
    old = load_waveform(raw)
    assert dump_waveform(old) == raw

    if case == "M06":
        extra = raw.replace(b'"sample_rate_hz"', b'"required":["QL1"],"sample_rate_hz"')
        with pytest.raises(WaveformContractError) as caught:
            load_waveform(extra)
        assert [(d.code, d.path) for d in caught.value.diagnostics] == [("KEYS", "")]
        return

    origin = 3000 if case == "M05-time" else 0
    names = list(spec["ports"])
    expected_mix = (spec["channel"],)
    if case == "M05-extra":
        names.append("x0")
    if case == "M05-port":
        names[1] = "z1"
    if case == "M05-time":
        old = replace(old, segments=(replace(old.segments[0], time_origin_ns=3),))
    if case == "M03-sparse":
        names.append("d1")
        other = Channel(id="ch1", kind="dac_real", ports=("d1",))
        sample = ("ch1", bytes.fromhex("0000000000000080"))
        old = replace(
            old,
            channels=(*old.channels, other),
            segments=(replace(old.segments[0], samples=(sample,)),),
        )
    baseline = dump_waveform(old)
    ports: list[tuple[str, PortGrid | None]] = [
        (name, PortGrid(i, _GHZ, origin)) for i, name in enumerate(names)
    ]
    if case == "M04-grid":
        ports[1] = (names[1], None)
    if case == "M04-rate":
        ports[1] = (names[1], PortGrid(1, _GHZ // 2, 0))
    basis = frozenset() if case == "M04-basis" else frozenset(expected_mix)

    if case == "M04-mix":
        basis = basis | {"ch1"}
    segment_id = "s1" if case == "M05-segment" else "s0"

    def migrate() -> MigratedSegment:
        source = old
        if case == "M02-type":
            source = SimpleNamespace(
                channels=old.channels, segments=old.segments, sample_rate_hz=old.sample_rate_hz
            )
        return migrate_segment(source, segment_id, ports=tuple(ports), mixed_output=basis)

    missing = "legacy_binding_missing"
    failures = {
        "M02-type": ("TYPE", ""),
        "M04-grid": (missing, "/channels/0/ports/0"),
        "M04-basis": (missing, "/channels/0"),
        "M04-rate": ("layout_invalid", "/1/0"),
        "M04-mix": (missing, "/channels"),
        "M05-extra": (missing, "/channels"),
        "M05-segment": (missing, "/segments"),
        "M05-port": (missing, "/channels/0/ports/0"),
    }
    if case in failures:
        with pytest.raises(WaveformContractError) as caught:
            migrate()
        assert [(d.code, d.path) for d in caught.value.diagnostics] == [failures[case]]
        if case == "M04-rate":
            assert type(caught.value) is LayoutError
            assert (caught.value.row, caught.value.port) == (0, 1)
    else:
        result = migrate()
        assert type(result) is MigratedSegment
        if case == "M01":
            assert dump_layout(result.layout) == _LAYOUTS[spec["layout"]]
        elif case == "M02":
            assert type(result.data) is bytes
            assert result.data[69:101] == old.segments[0].samples[0][1]
            assert result.data == bytes.fromhex(_WIRE["slices"][spec["slice"]])
        elif case == "M03":
            assert spec["kind"] == "mixed_output"
            assert result.mixed_output == expected_mix
            assert len(load_wire(result.data, result.layout, period_ps=Fraction(1000))) == 1
        elif case == "M03-sparse":
            assert result.mixed_output == ()
            assert result.layout.rows == (_SHARED, LayoutRow(1, 1, _GHZ, 0, 0, (2,)))
            assert result.data[44:69] == struct.pack("<QIBQI", 0, 1, 1, 0, 1)
            assert result.data[69:-32] == sample[1]
        else:
            assert case == "M05-time"
            assert result.layout.rows == (LayoutRow(0, 1, _GHZ, 3000, 1, (1, 0)),)
            assert result.data[57:65] == bytes(8)
    assert dump_waveform(old) == baseline
    assert dump_waveform(load_waveform(baseline)) == baseline
