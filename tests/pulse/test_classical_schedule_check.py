# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""一致性检查拒收含经典特性的 L2 调度。每个 L1 程序都通过其余全部检查。"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import pytest

from _pulse_fixtures import (
    FLAT,
    REF,
    acquire,
    config,
    lower_to_l1,
    play,
    program,
    rejects,
    shift,
)
from qaiji.core.circuit import Circuit, Gate, GateType
from qaiji.core.classical import (
    ClassicalAssign,
    ClassicalBit,
    ClassicalRegister,
    ClassicalVar,
    Conditional,
    Measure,
)
from qaiji.core.classical_expr import BitType, Const, FixedType, Not, Var
from qaiji.core.native import NativeInputError, NativeScheduleIR, lower_to_native
from qaiji.core.pulse import (
    ClassicalSection,
    PulseProgramIR,
    check_pulse_program,
    native_schedule_ref,
)
from qaiji.core.pulse.model import PULSE_SCHEMA_CLASSICAL

C = ClassicalRegister("c", 1)
BODY = Gate(GateType.RX90, (1,), (0.7,))
ASSIGN = ClassicalAssign("s", Const(1, BitType()))
PREDICATE = Conditional(None, None, (BODY,), predicate=Not(Var("c")))


def lowered(*nodes: Conditional | ClassicalAssign, variable: bool = False) -> NativeScheduleIR:
    """测量 q0、做一次等值条件 RX90，再依次加入 ``nodes``。``variable`` 声明比特变量 ``s``。"""
    built = Circuit(2)
    built.add_register(C)
    if variable:
        built.add_classical_var(ClassicalVar("s", BitType()))
    built.add_measure(Measure(0, ClassicalBit(C, 0)))
    built.add_conditional(Conditional(C, 1, (BODY,)))
    for node in nodes:
        if isinstance(node, Conditional):
            built.add_conditional(node)
        else:
            built.add_classical_assign(node)
    return lower_to_native(built, config())


def tracked() -> tuple[NativeScheduleIR, PulseProgramIR]:
    """测量 q0 后在条件体中对 q1 做 Z。L1 追踪 d1，所以条件内的净相位 π 合法。"""
    built = Circuit(2)
    built.add_register(C)
    built.add_measure(Measure(0, ClassicalBit(C, 0)))
    built.add_conditional(Conditional(C, 1, (Gate(GateType.Z, (1,)),)))
    schedule = lower_to_native(built, config(), conditional_frame="tracked")
    window: dict[str, Any] = dict(start_ns=0, duration_ns=1000, condition_id=None)
    return schedule, program(
        [
            acquire(port="a0", event_id="m0", **window),
            play(frame="r0", envelope=FLAT, source=0, **window),
            shift(frame="d1", at_ns=1200, delta_rad=-math.pi, condition_id="c1", source=1),
        ],
        [("c1", 1200, 1200)],
        end_ns=1200,
        source_schedule_ref=native_schedule_ref(schedule),
        classical=ClassicalSection(
            vars=(("ph", FixedType(16, 16, signed=False)),),
            ops=(),
            tracked_frames=(("d1", "ph"),),
            predicates=(),
        ),
        schema=PULSE_SCHEMA_CLASSICAL,
    )


def plain(schedule: NativeScheduleIR) -> tuple[NativeScheduleIR, PulseProgramIR]:
    return schedule, lower_to_l1(schedule)


@pytest.mark.parametrize(
    "case,features,path",
    [
        ("classical_vars", ("classical_vars",), "$.classical_vars"),
        ("assignments", ("classical_vars", "assignments"), "$.assignments"),
        ("predicate", ("predicate",), "$.conditions[1].predicate"),
        ("tracked_qubits", ("tracked_qubits",), "$.tracked_qubits"),
    ],
)
def test_check_rejects_each_classical_feature(
    case: str, features: tuple[str, ...], path: str
) -> None:
    """赋值必须有目标变量，其余特性单独出现。"""
    schedule, built = {
        "classical_vars": lambda: plain(lowered(variable=True)),
        "assignments": lambda: plain(lowered(ASSIGN, variable=True)),
        "predicate": lambda: plain(lowered(PREDICATE)),
        "tracked_qubits": tracked,
    }[case]()
    present = {
        "classical_vars": bool(schedule.classical_vars),
        "assignments": bool(schedule.assignments),
        "predicate": any(region.predicate is not None for region in schedule.conditions),
        "tracked_qubits": bool(schedule.tracked_qubits),
    }
    assert tuple(name for name, found in present.items() if found) == features
    diagnostic = rejects(
        "SCHEDULE_CLASSICAL", "/source_schedule_ref", check_pulse_program, built, schedule
    )
    assert diagnostic.category == "SCHEDULE_MISMATCH"
    assert path in diagnostic.message


def test_reference_errors_come_first() -> None:
    """引用计算会重新检查调度，所以引用错误先于经典特性的拒收。"""
    schedule, built = plain(lowered(variable=True))
    wrong = replace(built, source_schedule_ref=REF)
    rejects("SCHEDULE_REF", "/source_schedule_ref", check_pulse_program, wrong, schedule)
    object.__setattr__(schedule, "conditions", None)
    with pytest.raises(NativeInputError) as caught:
        check_pulse_program(built, schedule)
    assert caught.value.path == "$.conditions"


def test_check_accepts_schedules_without_classical_features() -> None:
    """去掉变量、赋值与谓词后，相同的构造方法给出通过检查的程序。"""
    schedule, built = plain(lowered(Conditional(C, 0, (BODY,))))
    assert len(schedule.conditions) == 2
    check_pulse_program(built, schedule)
