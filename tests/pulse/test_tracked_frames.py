# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""条件区间净帧相位只约束未追踪帧。

追踪帧绑定一个相位变量，条件 ShiftPhase 在条件成立时把增量加到该变量，所以净值可以非零。
未追踪帧上的非零净帧仍拒收。输入都是手写程序，每个输入只违反一条规则。
"""

from __future__ import annotations

import json
import math

import pytest

from _pulse_fixtures import GOLDEN, program, rejects, shift, without_dynamics
from qaiji.core.classical_expr import FixedType
from qaiji.core.pulse import ClassicalSection, ShiftPhase, load_pulse_program
from qaiji.core.pulse.model import PULSE_SCHEMA_CLASSICAL

TURNS = FixedType(16, 16, signed=False)
QUARTER = math.pi / 2


def _tracked(*frames: str) -> ClassicalSection:
    """把每个帧绑定到各自的相位变量，变量名与帧 id 不同。"""
    names = [f"ph{index or ''}" for index in range(len(frames))]
    return ClassicalSection(
        vars=tuple(sorted((name, TURNS) for name in names)),
        ops=(),
        tracked_frames=tuple(zip(frames, names, strict=True)),
        predicates=(),
    )


def _message(frame: str) -> str:
    return f"Net frame phase on {frame} is not a multiple of 2*pi."


def test_untracked_frame_net_phase_is_rejected() -> None:
    """追踪 d1，未追踪的 d0 上条件净值 π/2：拒收并指名 d0。"""
    diagnostic = rejects(
        "CONDITION_PHASE",
        "/conditions/0",
        lambda: program(
            [shift(frame="d0", delta_rad=QUARTER, condition_id="c0")],
            [("c0", 0, 10)],
            classical=_tracked("d1"),
            schema=PULSE_SCHEMA_CLASSICAL,
        ),
    )
    assert diagnostic.message == _message("d0")


@pytest.mark.parametrize("frames", [("d1",), ("d0", "d1")], ids=["one-tracked", "two-tracked"])
def test_tracked_frame_net_phase_is_accepted(frames: tuple[str, ...]) -> None:
    """追踪帧上两个条件区间各有净值 π/2：接受，增量原样保留。"""
    items = [
        shift(frame=frame, at_ns=at_ns, delta_rad=QUARTER, condition_id=cid)
        for at_ns, cid in ((0, "c0"), (20, "c1"))
        for frame in frames
    ]
    built = program(
        items,
        [("c0", 0, 10), ("c1", 20, 30)],
        classical=_tracked(*frames),
        schema=PULSE_SCHEMA_CLASSICAL,
    )
    shifts = [item for item in built.instructions if isinstance(item, ShiftPhase)]
    assert [(item.frame, item.delta_rad, item.condition_id) for item in shifts] == [
        (frame, QUARTER, cid) for cid in ("c0", "c1") for frame in frames
    ]
    assert all(type(item.delta_rad) is float for item in shifts)


def test_only_the_untracked_frame_is_reported() -> None:
    """同一条件内追踪帧 d0 与未追踪帧 d1 净值都为 π/2：诊断只指名 d1。"""
    diagnostic = rejects(
        "CONDITION_PHASE",
        "/conditions/0",
        lambda: program(
            [
                shift(frame="d0", delta_rad=QUARTER, condition_id="c0"),
                shift(frame="d1", delta_rad=QUARTER, condition_id="c0"),
            ],
            [("c0", 0, 10)],
            classical=_tracked("d0"),
            schema=PULSE_SCHEMA_CLASSICAL,
        ),
    )
    assert diagnostic.message == _message("d1")


def test_decoder_accepts_tracked_frame_net_phase() -> None:
    """手写 0.2 文档：追踪 d0，指令 0 改为条件 c1 内的净值 π/2，解码接受。"""
    tree = without_dynamics(json.loads(GOLDEN))
    tree["schema"] = PULSE_SCHEMA_CLASSICAL
    tree["instructions"][0]["condition_id"] = "c1"
    # π/2 的 IEEE 754 binary64 大端位型。
    tree["instructions"][0]["delta_rad"] = "3ff921fb54442d18"
    turns = {"kind": "fixed", "width": 16, "frac_bits": 16, "signed": False}
    tree["classical"] = dict(
        vars=[{"name": "ph", "type": turns}],
        ops=[],
        tracked_frames=[{"frame": "d0", "var": "ph"}],
        predicates=[],
    )
    decoded = load_pulse_program(json.dumps(tree).encode())
    first = decoded.instructions[0]
    assert (first.delta_rad, first.condition_id) == (QUARTER, "c1")
