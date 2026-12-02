# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""一致性检查比较 L1 经典段与 L2 调度的经典特性。

``RECORDS`` 为每个 L2 电路手写一份一致的 L1 经典段，检查接受这些程序。有可接受的程序时，
反例从它出发。有些反例还须同时改动对应的声明或操作数。验证矩阵列出违反多条规则的反例。
L2 没有经典特性时，检查不比较读取、变量与赋值，但仍比较谓词记录与追踪帧。
"""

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
    rebuild,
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
from qaiji.core.classical_expr import (
    Binary,
    BitType,
    ClassicalExpr,
    ClassicalType,
    Const,
    FixedType,
    FprocRegister,
    Not,
    TimeType,
    Var,
)
from qaiji.core.native import NativeInputError, NativeScheduleIR, lower_to_native
from qaiji.core.pulse import (
    Assign,
    ClassicalSection,
    Frame,
    PulseProgramIR,
    ReadFproc,
    ShiftPhase,
    check_pulse_program,
    native_schedule_ref,
)
from qaiji.core.pulse.model import PULSE_SCHEMA_CLASSICAL

Node = Measure | Conditional | ClassicalAssign
Op = ReadFproc | Assign

BIT = BitType()
WORD2 = FixedType(2, 0, signed=False)
WORD4 = FixedType(4, 0, signed=False)
WORD5 = FixedType(5, 0, signed=False)
PHASE = FixedType(16, 16, signed=False)
ZERO, ONE = Const(0, BIT), Const(1, BIT)

C = ClassicalRegister("c", 1)
D = ClassicalRegister("d", 2)
MEASURE = Measure(0, ClassicalBit(C, 0))
MEASURE_D = (Measure(0, ClassicalBit(D, 0)), Measure(1, ClassicalBit(D, 1)))
BODY = Gate(GateType.RX90, (1,), (0.7,))
Z = Gate(GateType.Z, (1,))
EQUAL = Conditional(C, 1, (BODY,))
# 净相位为 -2π，所以不追踪 d1 的 L1 程序也能构造。
TWO_Z = Conditional(C, 1, (Z, Z))
ASSIGN = ClassicalAssign("s", Const(1, BitType()))
PREDICATE = Conditional(None, None, (BODY,), predicate=Not(Var("c")))


def when(predicate: ClassicalExpr, *body: Gate) -> Conditional:
    return Conditional(None, None, body, predicate=predicate)


def xor(left: str, right: str) -> Binary:
    return Binary("XOR", Var(left), Var(right))


def same(name: str) -> Binary:
    """读取任意类型的变量，结果是比特。"""
    return Binary("EQ", Var(name), Var(name))


def schedule_of(
    nodes: tuple[Node, ...], variables: dict[str, ClassicalType], **options: Any
) -> NativeScheduleIR:
    built = Circuit(2)
    built.add_register(C)
    built.add_register(D)
    for name, kind in variables.items():
        built.add_classical_var(ClassicalVar(name, kind))
    for node in nodes:
        if isinstance(node, Measure):
            built.add_measure(node)
        elif isinstance(node, Conditional):
            built.add_conditional(node)
        else:
            built.add_classical_assign(node)
    return lower_to_native(built, config(), **options)


def lowered(*nodes: Node, variable: bool = False) -> NativeScheduleIR:
    """测量 q0、做一次等值条件 RX90，再依次加入 ``nodes``。``variable`` 声明比特变量 ``s``。"""
    return schedule_of((MEASURE, EQUAL, *nodes), {"s": BIT} if variable else {})


def read(at_ns: int, dest: str, key: str, source: int | None) -> ReadFproc:
    fproc = FprocRegister("measurement", key)
    return ReadFproc(at_ns=at_ns, dest=dest, fproc=fproc, source=source)


def extern(at_ns: int, dest: str, key: str) -> ReadFproc:
    return ReadFproc(at_ns=at_ns, dest=dest, fproc=FprocRegister("extern", key))


def write(at_ns: int, dest: str, expr: ClassicalExpr) -> Assign:
    return Assign(at_ns=at_ns, dest=dest, expr=expr)


def declare(*names: str, **others: ClassicalType) -> tuple[tuple[str, ClassicalType], ...]:
    """``names`` 是比特变量。结果按变量名排序。"""
    return tuple(sorted((dict.fromkeys(names, BIT) | others).items()))


def section(
    variables: tuple[tuple[str, ClassicalType], ...],
    *ops: Op,
    predicates: tuple[tuple[str, str], ...] = (),
    tracked: tuple[tuple[str, str], ...] = (),
) -> ClassicalSection:
    return ClassicalSection(vars=variables, ops=ops, tracked_frames=tracked, predicates=predicates)


def attach(built: PulseProgramIR, classical: ClassicalSection) -> PulseProgramIR:
    return replace(built, classical=classical, schema=PULSE_SCHEMA_CLASSICAL)


def with_second_drive_frame(built: PulseProgramIR) -> PulseProgramIR:
    """在端口 d1 上加第二个驱动帧 ``d1x``，并复制 d1 上的 ShiftPhase。"""
    extra = Frame(id="d1x", port="d1", frequency_hz=5_000_000_000, phase_rad=0.0)
    copies = [
        replace(item, frame="d1x")
        for item in built.instructions
        if isinstance(item, ShiftPhase) and item.frame == "d1"
    ]
    frames = tuple(sorted((*built.frames, extra), key=lambda frame: frame.id))
    return rebuild(built, [*built.instructions, *copies], frames=frames)


ACCUMULATE: tuple[Node, ...] = (
    ClassicalAssign("s", ZERO),
    MEASURE,
    ClassicalAssign("s", xor("s", "c")),
    MEASURE,
    ClassicalAssign("s", xor("s", "c")),
)
ACCUMULATE_OPS: tuple[Op, ...] = (
    write(0, "s", ZERO),
    read(1200, "m", "m0", 0),
    write(1200, "s", xor("s", "m")),
    read(2200, "m", "m1", 1),
    write(2200, "s", xor("s", "m")),
)
NOT_C: tuple[Op, ...] = (read(1200, "m", "m0", 0), write(1200, "n", Not(Var("m"))))

# 名字 -> (L2 节点, L2 变量)。
CIRCUITS: dict[str, tuple[tuple[Node, ...], dict[str, ClassicalType]]] = {
    "register_name": ((MEASURE, PREDICATE), {}),
    "register_bit": ((MEASURE, when(Not(Var("c[0]")), BODY)), {}),
    "temporary": ((MEASURE, PREDICATE), {}),
    "accumulate": (ACCUMULATE, {"s": BIT}),
    "parity": ((*ACCUMULATE, when(Var("s"), BODY)), {"s": BIT}),
    "repeated_bit": ((MEASURE, PREDICATE, MEASURE, PREDICATE), {}),
    "direct_read": (
        (MEASURE, ClassicalAssign("s", Var("c")), ClassicalAssign("s", xor("s", "c"))),
        {"s": BIT},
    ),
    "split": (
        (
            *MEASURE_D,
            ClassicalAssign("s", Binary("AND", Var("d[0]"), Not(Var("d[1]")))),
            when(Var("s"), BODY),
        ),
        {"s": BIT},
    ),
    "multi_bit_equality": (
        (
            *MEASURE_D,
            when(Not(Var("d[0]")), BODY),
            when(Binary("EQ", Var("d"), Const(2, WORD2)), BODY),
        ),
        {},
    ),
    "unassigned": ((MEASURE,), {"s": BIT, "w": FixedType(4, 2)}),
    "independent_order": (
        (
            MEASURE,
            ClassicalAssign("s", Var("c")),
            ClassicalAssign("r", Not(Var("c"))),
            ClassicalAssign("s", Not(Var("c"))),
        ),
        {"r": BIT, "s": BIT},
    ),
    "constant_after": ((ClassicalAssign("s", ZERO), MEASURE, ASSIGN), {"s": BIT}),
    "typed_constant": (
        (ClassicalAssign("s", Binary("LT", Const(1, WORD4), Const(2, WORD4))),),
        {"s": BIT},
    ),
    "extern": ((MEASURE, ClassicalAssign("s", Var("c")), when(Var("s"), BODY)), {"s": BIT}),
    "mixed": ((MEASURE, EQUAL, PREDICATE), {}),
    "same_time": (
        (MEASURE, ClassicalAssign("s", Var("c")), when(Var("s")), ClassicalAssign("s", ZERO)),
        {"s": BIT},
    ),
    "tracked": ((MEASURE, TWO_Z), {}),
    "two_frames": ((MEASURE, TWO_Z), {}),
    "phase_and_variable": ((MEASURE, TWO_Z), {"x": PHASE}),
}

# 与 ``CIRCUITS`` 同名的 L1 经典段。
RECORDS: dict[str, ClassicalSection] = {
    "register_name": section(declare("m", "n"), *NOT_C, predicates=(("c1", "n"),)),
    "register_bit": section(declare("m", "n"), *NOT_C, predicates=(("c1", "n"),)),
    "temporary": section(
        declare("copy", "m", "n"),
        read(1200, "m", "m0", 0),
        write(1200, "copy", Var("m")),
        write(1200, "n", Not(Var("copy"))),
        predicates=(("c1", "n"),),
    ),
    "accumulate": section(declare("m", "s"), *ACCUMULATE_OPS),
    "parity": section(declare("m", "s"), *ACCUMULATE_OPS, predicates=(("c5", "s"),)),
    "repeated_bit": section(
        declare("a", "b", "na", "nb"),
        read(1200, "a", "m0", 0),
        write(1200, "na", Not(Var("a"))),
        read(2440, "b", "m1", 2),
        write(2440, "nb", Not(Var("b"))),
        predicates=(("c1", "na"), ("c3", "nb")),
    ),
    "direct_read": section(
        declare("m", "s"),
        read(1200, "s", "m0", 0),
        read(1200, "m", "m0", 0),
        write(1200, "s", xor("s", "m")),
    ),
    "split": section(
        declare("a", "b", "nb", "s"),
        read(1200, "a", "m0", 0),
        read(2200, "b", "m1", 1),
        write(2200, "nb", Not(Var("b"))),
        write(2200, "s", Binary("AND", Var("a"), Var("nb"))),
        predicates=(("c3", "s"),),
    ),
    "multi_bit_equality": section(declare("m", "n"), *NOT_C, predicates=(("c2", "n"),)),
    # 程序不准有未引用的变量，所以临时变量 t 读取 s 与 w。
    "unassigned": section(
        declare("s", "t", w=FixedType(4, 2)), write(0, "t", same("s")), write(0, "t", same("w"))
    ),
    "independent_order": section(
        declare("m", "r", "s"),
        read(1230, "m", "m0", 0),
        write(1250, "r", Not(Var("m"))),
        write(1250, "s", Var("m")),
        write(1250, "s", Var("r")),
    ),
    "constant_after": section(
        declare("s", "t"), write(0, "t", ZERO), write(0, "s", ZERO), write(1000, "s", ONE)
    ),
    "typed_constant": section(
        declare("s"), write(0, "s", Binary("LT", Const(1, WORD4), Const(2, WORD4)))
    ),
    "extern": section(
        declare("e", "s"),
        extern(1200, "e", "m0"),
        read(1200, "s", "m0", 0),
        predicates=(("c2", "s"),),
    ),
    "mixed": section(
        declare("m", "n"),
        read(1200, "m", "m0", 0),
        write(1240, "n", Not(Var("m"))),
        write(1241, "n", ZERO),
        predicates=(("c2", "n"),),
    ),
    "same_time": section(
        declare("m", "p", "s"),
        read(1200, "m", "m0", 0),
        write(1200, "s", Var("m")),
        write(1200, "p", Var("s")),
        write(1200, "s", ZERO),
        predicates=(("c2", "p"),),
    ),
    "tracked": section(declare(ph=PHASE), tracked=(("d1", "ph"),)),
    "two_frames": section(declare(ph=PHASE, phx=PHASE), tracked=(("d1", "ph"), ("d1x", "phx"))),
    "phase_and_variable": section(
        declare("t", ph=PHASE, x=PHASE), write(0, "t", same("x")), tracked=(("d1", "ph"),)
    ),
}


def build(name: str, **changes: Any) -> tuple[NativeScheduleIR, PulseProgramIR]:
    """返回 ``name`` 的调度与 L1 程序。``changes`` 替换经典段的字段。"""
    schedule = schedule_of(*CIRCUITS[name], conditional_frame="tracked")
    built = lower_to_l1(schedule)
    if name == "two_frames":
        built = with_second_drive_frame(built)
    return schedule, attach(built, replace(RECORDS[name], **changes))


def plain(schedule: NativeScheduleIR) -> tuple[NativeScheduleIR, PulseProgramIR]:
    return schedule, lower_to_l1(schedule)


@pytest.mark.parametrize("name", [name for name in CIRCUITS if name != "same_time"])
def test_check_accepts_matching_classical_records(name: str) -> None:
    schedule, built = build(name)
    check_pulse_program(built, schedule)


def test_later_assignment_at_the_condition_start() -> None:
    """条件与其后的赋值同时刻时，谓词记录引用在该赋值之前写入的临时比特。"""
    schedule, built = build("same_time")
    (region,) = schedule.conditions
    before, after = schedule.assignments
    assert before.gate_index < region.gate_index < after.gate_index
    assert (before.at_ns, region.start_ns, region.end_ns, after.at_ns) == (1200,) * 4
    check_pulse_program(built, schedule)


def test_schedule_rejects_an_assignment_at_the_index_of_an_empty_condition() -> None:
    """没有操作的条件没有分组，它的序号仍不能与赋值的序号相同。"""
    schedule = schedule_of(*CIRCUITS["same_time"])
    (region,) = schedule.conditions
    before, after = schedule.assignments
    # 前提：条件没有操作，也没有分组，所以只有条件自己占用序号 2。
    assert region.op_start == region.op_stop
    assert (before.gate_index, region.gate_index, after.gate_index) == (1, 2, 3)
    assert [group.source.gate_index for group in schedule.groups] == [0]
    with pytest.raises(NativeInputError) as caught:
        replace(schedule, assignments=(before, replace(after, gate_index=2)))
    assert caught.value.code == "duplicate_source"
    assert caught.value.path == "$.assignments[1].gate_index"


def tracked_net_phase() -> tuple[NativeScheduleIR, PulseProgramIR]:
    """测量 q0 后在条件体中对 q1 做 Z。L1 追踪 d1，所以条件内的净相位 -π 合法。"""
    schedule = schedule_of((MEASURE, Conditional(C, 1, (Z,))), {}, conditional_frame="tracked")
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
        classical=RECORDS["tracked"],
        schema=PULSE_SCHEMA_CLASSICAL,
    )


def test_check_accepts_tracked_net_phase() -> None:
    """追踪帧上的条件净相位可以非零。"""
    schedule, built = tracked_net_phase()
    assert schedule.tracked_qubits == (1,)
    check_pulse_program(built, schedule)


@pytest.mark.parametrize(
    "nodes,variables,classical,path",
    [
        pytest.param(
            (
                *MEASURE_D,
                when(Not(Var("d[0]")), BODY),
                when(Not(Binary("EQ", Var("d"), Const(2, WORD2))), BODY),
            ),
            {},
            section(
                declare("a", "b", "n", "v"),
                read(1200, "a", "m0", 0),
                write(1200, "n", Not(Var("a"))),
                read(2200, "b", "m1", 1),
                write(2200, "v", Not(Binary("AND", Var("b"), Var("n")))),
                predicates=(("c2", "n"), ("c3", "v")),
            ),
            "$.conditions[1]",
            id="predicate",
        ),
        pytest.param(
            (*MEASURE_D, ClassicalAssign("s", Var("d[0]")), ClassicalAssign("w", Var("d"))),
            {"s": BIT, "w": WORD2},
            section(
                declare("a", "s", w=WORD2),
                read(1200, "a", "m0", 0),
                write(2000, "s", Var("a")),
                write(2200, "w", Const(0, WORD2)),
            ),
            "$.assignments[1]",
            id="assignment",
        ),
    ],
)
def test_check_rejects_multi_bit_register_values(
    nodes: tuple[Node, ...],
    variables: dict[str, ClassicalType],
    classical: ClassicalSection,
    path: str,
) -> None:
    """L1 不能把多个测量比特合成一个字。消息指出第二个条件或赋值，第一个只读取单个比特。"""
    schedule, built = plain(schedule_of(nodes, variables))
    diagnostic = rejects(
        "SCHEDULE_CLASSICAL",
        "/source_schedule_ref",
        check_pulse_program,
        attach(built, classical),
        schedule,
    )
    assert diagnostic.category == "SCHEDULE_MISMATCH"
    assert path in diagnostic.message


def swap(name: str, index: int, *ops: Op) -> tuple[Op, ...]:
    """把 ``name`` 的第 ``index`` 条经典操作换成 ``ops``。"""
    old = RECORDS[name].ops
    return (*old[:index], *ops, *old[index + 1 :])


def append(name: str, *ops: Op) -> tuple[Op, ...]:
    return (*RECORDS[name].ops, *ops)


# 「错误码小写-改动」-> (程序, 路径, 经典段的改动)。
Cases = dict[str, tuple[str, str, dict[str, Any]]]

DATA_CASES: Cases = {
    **{
        f"read_source-{case}": (
            "register_name",
            "/classical/ops/0/source",
            {"ops": swap("register_name", 0, read(1200, "m", "m0", source))},
        )
        # 操作 1 是 RX90。调度只有 2 个操作。
        for case, source in (("absent", None), ("not_measure", 1), ("out_of_range", 2))
    },
    # 操作 0 是 m0 的 MEASURE，操作 2 才是 m1 的。
    "read_source-other_event": (
        "repeated_bit",
        "/classical/ops/2/source",
        {"ops": swap("repeated_bit", 2, read(2440, "b", "m1", 0))},
    ),
    # 第二次测量在 2240 ns 结束，结果在 2440 ns 可用。
    "read_time-early": (
        "repeated_bit",
        "/classical/ops/2/at_ns",
        {"ops": swap("repeated_bit", 2, read(2439, "b", "m1", 2))},
    ),
    "classical_vars-missing": (
        "constant_after",
        "/classical/vars",
        {
            "vars": declare("t", "x"),
            "ops": (write(0, "t", ZERO), write(0, "x", ZERO), write(1000, "x", ONE)),
        },
    ),
    "classical_vars-assigned_type": (
        "constant_after",
        "/classical/vars",
        {
            "vars": declare("t", s=FixedType(1, 0, signed=False)),
            "ops": (
                write(0, "t", ZERO),
                write(0, "s", Const(0, FixedType(1, 0, signed=False))),
                write(1000, "s", Const(1, FixedType(1, 0, signed=False))),
            ),
        },
    ),
    # 以下两例的变量没有赋值。
    "classical_vars-kind": (
        "unassigned",
        "/classical/vars",
        {"vars": declare("t", s=FixedType(1, 0, signed=False), w=FixedType(4, 2))},
    ),
    "classical_vars-fraction": (
        "unassigned",
        "/classical/vars",
        {"vars": declare("s", "t", w=FixedType(4, 1))},
    ),
    **{
        f"assign_value-{case}": ("accumulate", "/classical/ops", {"ops": ops})
        for case, ops in {
            "constant": swap("accumulate", 0, write(0, "s", ONE)),
            "operator": swap("accumulate", 4, write(2200, "s", Binary("OR", Var("s"), Var("m")))),
            "operands": swap("accumulate", 4, write(2200, "s", xor("m", "s"))),
            "measurement": swap("accumulate", 3, read(2200, "m", "m0", 0)),
            "missing": swap("accumulate", 4),
            "additional": append("accumulate", write(2200, "s", Var("s"))),
        }.items()
    },
    "assign_value-unassigned": (
        "unassigned",
        "/classical/ops",
        {"ops": append("unassigned", write(0, "s", ZERO))},
    ),
    "assign_value-order": (
        "independent_order",
        "/classical/ops",
        {
            "ops": (
                *RECORDS["independent_order"].ops[:2],
                write(1250, "s", Var("r")),
                write(1250, "s", Var("m")),
            )
        },
    ),
    # 二元运算要求两侧类型相同，所以两个常数一起改变。
    "assign_value-constant_type": (
        "typed_constant",
        "/classical/ops",
        {"ops": (write(0, "s", Binary("LT", Const(1, WORD5), Const(2, WORD5))),)},
    ),
    # 经典操作 2 是 s 的第二次写入。
    "assign_time-early": (
        "constant_after",
        "/classical/ops/2/at_ns",
        {"ops": swap("constant_after", 2, write(999, "s", ONE))},
    ),
    # 调度只有操作 0。变量 s 也没有声明。
    "source-before_variables": (
        "constant_after",
        "/classical/ops/2/source",
        {
            "vars": declare("t", "x"),
            "ops": (
                write(0, "t", ZERO),
                write(0, "x", ZERO),
                replace(write(1000, "x", ONE), source=1),
            ),
        },
    ),
    # 调度有 4 个操作。经典操作 1 的来源超出范围，经典操作 2 读得太早。
    "read_time-before_sources": (
        "repeated_bit",
        "/classical/ops/2/at_ns",
        {
            "ops": (
                RECORDS["repeated_bit"].ops[0],
                replace(write(1200, "na", Not(Var("a"))), source=4),
                read(2439, "b", "m1", 2),
                RECORDS["repeated_bit"].ops[3],
            )
        },
    ),
}


def check_rejects(cases: Cases, case: str) -> None:
    name, path, changes = cases[case]
    schedule, built = build(name, **changes)
    code = case.split("-")[0].upper()
    diagnostic = rejects(code, path, check_pulse_program, built, schedule)
    assert diagnostic.category == "SCHEDULE_MISMATCH"


@pytest.mark.parametrize("case", DATA_CASES)
def test_check_rejects_mismatched_data(case: str) -> None:
    """测量读取、变量声明、来源与赋值各自不一致时，错误指出对应的记录。"""
    check_rejects(DATA_CASES, case)


@pytest.mark.parametrize(
    "name,index,count",
    [
        pytest.param("parity", 2, 3, id="assign"),
        pytest.param("extern", 0, 2, id="extern"),
        pytest.param("typed_constant", 0, 0, id="no_operations"),
    ],
)
def test_check_rejects_sources_outside_the_schedule(name: str, index: int, count: int) -> None:
    """来源等于操作的数量时，已超出 L2 操作的下标范围。"""
    schedule, built = build(name)
    check_pulse_program(built, schedule)
    assert len(schedule.operations) == count
    ops = swap(name, index, replace(RECORDS[name].ops[index], source=count))
    schedule, built = build(name, ops=ops)
    diagnostic = rejects(
        "SOURCE", f"/classical/ops/{index}/source", check_pulse_program, built, schedule
    )
    assert diagnostic.category == "SCHEDULE_MISMATCH"


def test_check_accepts_sources_in_the_schedule() -> None:
    """``Assign`` 可以没有来源。来源可以是第一个或最后一个操作，不检查归属。"""
    ops = RECORDS["parity"].ops
    sourced = (*ops[:2], replace(ops[2], source=0), ops[3], replace(ops[4], source=2))
    schedule, built = build("parity", ops=sourced)
    assert (len(schedule.operations), len(schedule.events)) == (3, 2)
    assert [op.source for op in sourced if isinstance(op, Assign)] == [None, 0, 2]
    check_pulse_program(built, schedule)


@pytest.mark.parametrize(
    "path,changes",
    [
        pytest.param(
            "/classical/ops/0/source",
            {"ops": (read(0, "m", "m0", 2),)},
            id="read",
        ),
        pytest.param(
            "/classical/ops/1/source",
            {"ops": (read(0, "m", "m0", None), replace(write(0, "m", ZERO), source=2))},
            id="assign",
        ),
        pytest.param(
            "/classical/ops/1/source",
            {
                "ops": (read(0, "m", "m0", None), replace(write(0, "m", ZERO), source=2)),
                "predicates": (("c1", "m"),),
            },
            id="before_predicates",
        ),
    ],
)
def test_check_rejects_sources_without_features(path: str, changes: dict[str, Any]) -> None:
    """L2 没有经典特性时，也检查来源的范围，并且先于谓词记录。"""
    schedule, built = without_features(**changes)
    assert len(schedule.operations) == 2
    diagnostic = rejects("SOURCE", path, check_pulse_program, built, schedule)
    assert diagnostic.category == "SCHEDULE_MISMATCH"


def test_check_accepts_sources_without_features() -> None:
    """L2 没有经典特性时，不检查测量读取的来源是否为被测操作。"""
    ops = (read(0, "m", "m0", 1), replace(write(0, "m", ZERO), source=0))
    schedule, built = without_features(ops=ops)
    assert (len(schedule.operations), schedule.events[0].operation_index) == (2, 0)
    check_pulse_program(built, schedule)


def tracks(*frames: tuple[str, str]) -> dict[str, Any]:
    """追踪 ``frames``，并为每个相位变量声明 ``PHASE`` 类型。"""
    return {"vars": declare(**{name: PHASE for _, name in frames}), "tracked_frames": frames}


CONTROL_CASES: Cases = {
    "predicates-missing": ("register_name", "/classical/predicates", {"predicates": ()}),
    # m 的值等于等值条件的值，但等值条件不准有记录。
    "predicates-equality": (
        "mixed",
        "/classical/predicates",
        {"predicates": (("c1", "m"), ("c2", "n"))},
    ),
    "predicates-moved": ("mixed", "/classical/predicates", {"predicates": (("c1", "n"),)}),
    "predicate_value-negated": (
        "register_name",
        "/classical/predicates/0/1",
        {"predicates": (("c1", "m"),)},
    ),
    "predicate_value-measurement": (
        "repeated_bit",
        "/classical/predicates/1/1",
        {"predicates": (("c1", "na"), ("c3", "na"))},
    ),
    "predicate_value-unwritten": (
        "register_name",
        "/classical/predicates/0/1",
        {"vars": declare("m", "n", "z"), "predicates": (("c1", "z"),)},
    ),
    "predicate_value-late": (
        "register_name",
        "/classical/predicates/0/1",
        {"ops": swap("register_name", 1, write(1201, "n", Not(Var("m"))))},
    ),
    # s 在条件开始的同一时刻变为 0。
    "predicate_value-overwritten": (
        "same_time",
        "/classical/predicates/0/1",
        {"predicates": (("c2", "s"),)},
    ),
    # e 与 s 的键都是 m0，但 e 不是测量结果。
    "predicate_value-extern": (
        "extern",
        "/classical/predicates/0/1",
        {"predicates": (("c2", "e"),)},
    ),
    "tracked_frames-partial": ("two_frames", "/classical/tracked_frames", tracks(("d1", "ph"))),
    "tracked_frames-readout": (
        "tracked",
        "/classical/tracked_frames",
        tracks(("d1", "ph"), ("r1", "phx")),
    ),
    "tracked_frames-other_qubit": (
        "tracked",
        "/classical/tracked_frames",
        tracks(("d0", "phx"), ("d1", "ph")),
    ),
    "tracked_frames-untracked": (
        "register_name",
        "/classical/tracked_frames",
        {"vars": declare("m", "n", ph=PHASE), "tracked_frames": (("d1", "ph"),)},
    ),
    **{
        f"tracked_var-{case}": (
            "tracked",
            "/classical/tracked_frames/0/1",
            {"vars": declare(ph=kind)},
        )
        for case, kind in {
            "signed": FixedType(16, 16),
            "fraction": FixedType(16, 15, signed=False),
            "bit": BIT,
            "time": TimeType(16),
        }.items()
    },
    "tracked_var-shared": (
        "two_frames",
        "/classical/tracked_frames/1/1",
        {"vars": declare(ph=PHASE), "tracked_frames": (("d1", "ph"), ("d1x", "ph"))},
    ),
    # 程序不准有未引用的变量，所以去掉 ph。
    "tracked_var-schedule_name": (
        "phase_and_variable",
        "/classical/tracked_frames/0/1",
        {"vars": declare("t", x=PHASE), "tracked_frames": (("d1", "x"),)},
    ),
    "tracked_var-assigned": (
        "tracked",
        "/classical/tracked_frames/0/1",
        {"ops": (write(0, "ph", Const(0, PHASE)),)},
    ),
    "tracked_var-read": (
        "tracked",
        "/classical/tracked_frames/0/1",
        {"ops": (extern(0, "ph", "x"),)},
    ),
}


@pytest.mark.parametrize("case", CONTROL_CASES)
def test_check_rejects_mismatched_control(case: str) -> None:
    """谓词记录与追踪帧各自不一致时，错误指出对应的记录。"""
    check_rejects(CONTROL_CASES, case)


def without_features(**changes: Any) -> tuple[NativeScheduleIR, PulseProgramIR]:
    """L2 没有经典特性。L1 的测量读取没有来源，也早于测量结果。"""
    schedule, built = plain(lowered())
    classical = section(declare("m"), read(0, "m", "m0", None))
    return schedule, attach(built, replace(classical, **changes))


def test_check_skips_reads_and_assignments_without_features() -> None:
    """L2 没有经典特性时，检查不比较 L1 变量的来源与取值。"""
    schedule, built = without_features()
    check_pulse_program(built, schedule)


@pytest.mark.parametrize(
    "code,path,changes",
    [
        pytest.param(
            "PREDICATES",
            "/classical/predicates",
            {"predicates": (("c1", "m"),)},
            id="predicate",
        ),
        pytest.param(
            "TRACKED_FRAMES",
            "/classical/tracked_frames",
            {"vars": declare("m", ph=PHASE), "tracked_frames": (("d1", "ph"),)},
            id="tracked_frame",
        ),
    ],
)
def test_check_rejects_records_without_features(
    code: str, path: str, changes: dict[str, Any]
) -> None:
    """L2 没有经典特性时，等值条件也不准有谓词记录，L1 也不准有追踪帧。"""
    schedule, built = without_features(**changes)
    diagnostic = rejects(code, path, check_pulse_program, built, schedule)
    assert diagnostic.category == "SCHEDULE_MISMATCH"


def missing_records(case: str) -> tuple[NativeScheduleIR, PulseProgramIR]:
    """含经典特性的调度与没有经典段的 L1 程序。"""
    if case == "tracked_qubits":
        return plain(schedule_of(*CIRCUITS["tracked"], conditional_frame="tracked"))
    nodes = {"classical_vars": (), "assignments": (ASSIGN,), "predicate": (PREDICATE,)}[case]
    return plain(lowered(*nodes, variable=case != "predicate"))


def features_of(schedule: NativeScheduleIR) -> tuple[str, ...]:
    present = {
        "classical_vars": bool(schedule.classical_vars),
        "assignments": bool(schedule.assignments),
        "predicate": any(region.predicate is not None for region in schedule.conditions),
        "tracked_qubits": bool(schedule.tracked_qubits),
    }
    return tuple(name for name, found in present.items() if found)


def test_check_accepts_unassigned_variable_without_section() -> None:
    """没有赋值的变量不影响执行，所以 L1 可以不声明它。"""
    schedule, built = missing_records("classical_vars")
    assert features_of(schedule) == ("classical_vars",)
    assert built.classical is None
    check_pulse_program(built, schedule)


@pytest.mark.parametrize(
    "case,features,code,path",
    [
        ("assignments", ("classical_vars", "assignments"), "CLASSICAL_VARS", "/classical/vars"),
        ("predicate", ("predicate",), "PREDICATES", "/classical/predicates"),
        ("tracked_qubits", ("tracked_qubits",), "TRACKED_FRAMES", "/classical/tracked_frames"),
    ],
)
def test_check_rejects_missing_records(
    case: str, features: tuple[str, ...], code: str, path: str
) -> None:
    """赋值必须有目标变量，其余特性单独出现。L1 没有经典段时，各字段视为空。"""
    schedule, built = missing_records(case)
    assert features_of(schedule) == features
    assert built.classical is None
    diagnostic = rejects(code, path, check_pulse_program, built, schedule)
    assert diagnostic.category == "SCHEDULE_MISMATCH"


@pytest.mark.parametrize(
    "name,kept,classical,code,path",
    [
        (
            "accumulate",
            slice(1, None),
            replace(RECORDS["accumulate"], ops=RECORDS["accumulate"].ops[1:]),
            "ASSIGN_VALUE",
            "/classical/ops",
        ),
        (
            "extern",
            slice(0),
            section(declare("s"), predicates=(("c2", "s"),)),
            "PREDICATE_VALUE",
            "/classical/predicates/0/1",
        ),
    ],
    ids=["assignment", "predicate"],
)
def test_check_rejects_reads_before_any_assignment(
    name: str, kept: slice, classical: ClassicalSection, code: str, path: str
) -> None:
    """L2 变量在赋值前没有值。它与 L1 变量的初始值不同。"""
    base = schedule_of(*CIRCUITS[name], conditional_frame="tracked")
    schedule = replace(base, assignments=base.assignments[kept])
    built = attach(lower_to_l1(schedule), classical)
    diagnostic = rejects(code, path, check_pulse_program, built, schedule)
    assert diagnostic.category == "SCHEDULE_MISMATCH"


def two_errors(case: str) -> tuple[tuple[NativeScheduleIR, PulseProgramIR], ...]:
    """返回含两个错误的调度与程序，以及只含第二个错误的调度与程序。"""
    records = RECORDS["register_name"]
    if case == "predicate-frame":
        # 条件内的净相位是 -2π，所以程序不追踪 d1 时，L1 构造函数也接受它。
        nodes = (MEASURE, when(Not(Var("c")), Z, Z))
        schedule = schedule_of(nodes, {}, conditional_frame="tracked")
        built = lower_to_l1(schedule)
        both = attach(built, replace(records, predicates=()))
        return (schedule, both), (schedule, attach(built, records))
    if case == "play-predicate":
        schedule, second = build("register_name", predicates=())
        (index,) = (i for i, op in enumerate(schedule.operations) if op.kind == "RX90")
        kept = tuple(i for i in second.instructions if getattr(i, "source", None) != index)
        assert len(kept) == len(second.instructions) - 1
        return (schedule, replace(second, instructions=kept)), (schedule, second)
    nodes = (*MEASURE_D, when(Not(Binary("EQ", Var("d"), Const(2, WORD2))), BODY))
    schedule, built = plain(schedule_of(nodes, {}))
    both = attach(built, replace(records, predicates=(("c2", "n"),)))
    # 按名读取 2 位寄存器的调度总会被拒收，所以第二个程序使用读取 1 位寄存器的调度。
    single, second = build("register_name")
    return (
        (schedule, replace(both, end_ns=both.end_ns + 1)),
        (single, replace(second, end_ns=second.end_ns + 1)),
    )


@pytest.mark.parametrize(
    "case,first,second",
    [
        (
            "predicate-frame",
            ("PREDICATES", "/classical/predicates"),
            ("TRACKED_FRAMES", "/classical/tracked_frames"),
        ),
        (
            "play-predicate",
            ("PLAY_MISSING", "/instructions"),
            ("PREDICATES", "/classical/predicates"),
        ),
        (
            "register-end",
            ("SCHEDULE_CLASSICAL", "/source_schedule_ref"),
            ("END", "/end_ns"),
        ),
    ],
    ids=["predicate-frame", "play-predicate", "register-end"],
)
def test_check_reports_the_first_of_two_errors(
    case: str, first: tuple[str, str], second: tuple[str, str]
) -> None:
    """检查顺序固定，所以含两个错误的程序总是报告同一个首个错误。"""
    for (schedule, built), (code, path) in zip(two_errors(case), (first, second), strict=True):
        diagnostic = rejects(code, path, check_pulse_program, built, schedule)
        assert diagnostic.category == "SCHEDULE_MISMATCH"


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
