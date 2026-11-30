# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""检查谓词条件与经典赋值的端到端降级、拒收、独立认证与程序身份。

源电路、时刻与读取都是手写的，期望值不由降级代码生成。RX90 为 40 ns，测量为 1000 ns，
Z 与 RZ 为 0 ns。q0、q1、q2 的测量结果分别在测量结束后 2000、200、0 ns 就绪。

赋值时刻是量子游标、所读结果的就绪时刻与前一个赋值时刻的最大值，赋值不推进游标。条件开始
时刻是量子游标、所读结果的就绪时刻与所引用变量最近一次在前赋值时刻的最大值。时刻相同时，
``gate_index`` 较小的节点先生效。
"""

import hashlib
import math
from dataclasses import replace
from typing import Any, NamedTuple

import pytest

from qaiji.core.circuit import Circuit, Gate, GateType
from qaiji.core.classical import (
    ClassicalAssign,
    ClassicalBit,
    ClassicalRegister,
    ClassicalVar,
    Conditional,
    Measure,
)
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, Not, Var
from qaiji.core.loop import (
    BoundedLoop,
    ClassicalAssignTemplate,
    LoopedCircuit,
    LoopIndex,
    MeasureTemplate,
    SourceSpan,
)
from qaiji.core.native import (
    NativeScheduleIR,
    NativeValidationError,
    OperationSpec,
    QubitResource,
    ScheduleConfig,
    lower_to_native,
    validate_native_schedule,
)
from qaiji.core.native.model import (
    ClassicalAssignment,
    ConditionRead,
    ConditionRegion,
    MeasurementEvent,
    NativeOperation,
    RegisterDecl,
    SourceGroup,
    SourceLocation,
)
from qaiji.core.program import compute_kernel_ref

PI = math.pi
DURATIONS = {"I": 0, "Z": 0, "RZ": 0, "RX90": 40, "MEASURE": 1000}
LATENCIES = (2000, 200, 0)
V0, V1 = "qaiji.native_schedule.v0", "qaiji.native_schedule.v1"
WORD = FixedType(2, 0, signed=False)
VARIABLES = {
    "s": ClassicalVar("s", BitType()),
    "t": ClassicalVar("t", BitType()),
    "k": ClassicalVar("k", WORD),
}
C, D = ClassicalRegister("c", 2), ClassicalRegister("d", 1)
C0, C1, D0 = ClassicalBit(C, 0), ClassicalBit(C, 1), ClassicalBit(D, 0)
ZERO, ONE = Const(0, BitType()), Const(1, BitType())
BODY = Gate(GateType.RX90, (2,), (0.7,))
AFTER = Gate(GateType.RX90, (1,), (0.3,))
CHECKS = ("source", "rules", "hp", "schedule")


class Times(NamedTuple):
    """一个手写调度的全部时刻与读取。读取写成（比特，事件 ID）。"""

    ops: tuple[int, ...]
    """每个原生操作的开始时刻。"""
    events: tuple[tuple[int, int], ...]
    """每个测量事件的（结束，就绪）时刻。"""
    at: tuple[int, ...]
    """每个赋值的时刻。"""
    regions: tuple[tuple[int, int], ...]
    """每个条件的（开始，结束）时刻。"""
    end: int
    ready: int
    """全部结果就绪的时刻。"""
    assignment_reads: tuple[Any, ...]
    condition_reads: tuple[Any, ...]


# 只含字面量，所以可以脱离 qaiji 读取并独立重算。
TIMES = {
    "two_bits": (
        (0, 1000, 3000), ((1000, 3000), (2000, 2200)), (), ((3000, 3040),), 3040, 3040,
        (), (((1, "m1"), (0, "m0")),),
    ),
    "two_bits_first_late": (
        (0, 1000, 3000), ((1000, 3000), (2000, 2200)), (), ((3000, 3040),), 3040, 3040,
        (), (((0, "m0"), (0, "m1")),),
    ),
    "whole_register": (
        (0, 1000, 3000), ((1000, 3000), (2000, 2200)), (), ((3000, 3040),), 3040, 3040,
        (), (((0, "m0"), (1, "m1")),),
    ),
    "late_assign": (
        (0, 1000, 3000), ((1000, 3000),), (3000,), ((3000, 3040),), 3040, 3040,
        (((0, "m0"),),), ((),),
    ),
    "own_variable": (
        (0, 1000), ((1000, 3000),), (0, 3000), ((1000, 1040),), 1040, 3000,
        ((), ((0, "m0"),)), ((),),
    ),
    "variable_after_bit": (
        (0, 1000, 3000), ((1000, 3000), (2000, 2200)), (3000,), ((3000, 3040),), 3040, 3040,
        (((0, "m0"),),), (((1, "m1"),),),
    ),
    "bit_after_variable": (
        (0, 3000), ((1000, 3000),), (0,), ((3000, 3040),), 3040, 3040,
        ((),), (((0, "m0"),),),
    ),
    "two_variables": (
        (0, 3000), ((1000, 3000),), (0, 3000), ((3000, 3040),), 3040, 3040,
        ((), ((0, "m0"),)), ((),),
    ),
    "two_variables_swapped": (
        (0, 3000), ((1000, 3000),), (0, 3000), ((3000, 3040),), 3040, 3040,
        ((), ((0, "m0"),)), ((),),
    ),
    "write_after_write": (
        (0, 3000), ((1000, 3000),), (3000, 3000), ((3000, 3040),), 3040, 3040,
        (((0, "m0"),), ()), ((),),
    ),
    "write_after_read": (
        (0, 3000), ((1000, 3000),), (0, 3000, 3000), ((3000, 3040),), 3040, 3040,
        ((), ((0, "m0"),), ()), ((),),
    ),
    "read_after_write": (
        (0, 1000), ((1000, 3000),), (3000, 3000), (), 1040, 3000,
        (((0, "m0"),), ()), (),
    ),
    "unrelated_write": (
        (0, 3000), ((1000, 3000),), (3000, 3000), ((3000, 3040),), 3040, 3040,
        (((0, "m0"),), ()), ((),),
    ),
    "write_after_condition": (
        (0, 1200, 1240), ((1000, 1200),), (1200, 1240), ((1200, 1240), (1240, 1280)), 1280, 1280,
        (((0, "m0"),), ()), ((), ()),
    ),
    "write_after_empty_condition": (
        (0, 1200), ((1000, 1200),), (1200, 1200), ((1200, 1200), (1200, 1240)), 1240, 1240,
        (((0, "m0"),), ()), ((), ()),
    ),
    "second_measurement": (
        (0, 1000, 3000), ((1000, 3000), (2000, 2200)), (3000, 3000), ((3000, 3040),), 3040, 3040,
        (((0, "m0"),), ((0, "m1"),)), (((0, "m1"),),),
    ),
    "loop": (
        (0, 1000, 3000), ((1000, 3000), (2000, 2200)), (0, 3000, 3000), ((3000, 3040),),
        3040, 3040, ((), ((0, "m0"),), ((0, "m1"),)), ((),),
    ),
    "unused": (
        (0, 1200, 1240), ((1000, 1200),), (), ((1200, 1240),), 1280, 1280,
        (), (((0, "m0"),),),
    ),
    "certified": (
        (0, 1000, 3000, 3040), ((1000, 3000), (2000, 2200)), (0, 3000, 3000, 3080),
        ((3000, 3040),), 3080, 3080,
        ((), ((0, "m0"),), ((0, "m1"),), ()), (((0, "m1"),),),
    ),
    "z_tracked": (
        (0, 1000, 2000, 2000), ((1000, 1200), (2000, 2000)), (1200,), ((2000, 2000),),
        2040, 2040, (((0, "m0"),),), (((1, "m1"),),),
    ),
    "z_physical": (
        (0, 1000, 2000, 2040, 2080, 2120, 2160), ((1000, 1200), (2000, 2000)), (1200,),
        ((2000, 2160),), 2200, 2200, (((0, "m0"),),), (((1, "m1"),),),
    ),
    "unbound_predicate": ((0,), (), (40,), ((0, 40),), 40, 40, ((),), ((),)),
    "bound_predicate": ((0,), (), (0, 40), ((0, 40),), 40, 40, ((), ()), ((),)),
    "unbound_assignment": ((), (), (0, 0), (), 0, 0, ((), ()), ()),
    "bound_assignment": ((), (), (0, 0, 0), (), 0, 0, ((), (), ()), ()),
    "unbound_self": ((), (), (0,), (), 0, 0, ((),), ()),
    "bound_self": ((), (), (0, 0), (), 0, 0, ((), ()), ()),
}  # fmt: skip


def config():
    """三比特合成配置。三个比特的测量结果延迟互不相同。"""
    specs = [
        OperationSpec(
            kind=kind,
            qubits=(q,),
            duration_ns=duration,
            resources=(f"q{q}",),
            result_latency_ns=LATENCIES[q] if kind == "MEASURE" else 0,
        )
        for q in range(3)
        for kind, duration in DURATIONS.items()
    ]
    specs.append(
        OperationSpec(
            kind="CZ", qubits=(1, 2), duration_ns=96, resources=("q1", "q2"), result_latency_ns=0
        )
    )
    return ScheduleConfig(
        qubit_resources=tuple(QubitResource(qubit=q, resource=f"q{q}") for q in range(3)),
        operation_specs=tuple(specs),
        cz_couplings=((1, 2),),
    )


def circuit(names, *nodes):
    """声明寄存器 c[2]、d[1] 与给定的变量，再经类型检查依次加入节点。"""
    built = Circuit(3)
    built.add_register(C)
    built.add_register(D)
    for name in names:
        built.add_classical_var(VARIABLES[name])
    add = {
        Measure: built.add_measure,
        ClassicalAssign: built.add_classical_assign,
        Conditional: built.add_conditional,
        Gate: built.add_gate,
    }
    for node in nodes:
        add[type(node)](node)
    return built


def xor(left, right):
    return Binary("XOR", Var(left), Var(right))


def when(predicate, *body):
    return Conditional(None, None, body, predicate=predicate)


def let(target, expr):
    return ClassicalAssign(target, expr)


def reads(pairs):
    return tuple(ConditionRead(bit_index=bit, event_id=event) for bit, event in pairs)


def hand(source, name, z_form=(0.0, (("Z", ()),)), tracked=()):
    """把源节点一对一写成调度对象。时刻与读取全部取自 ``TIMES`` 的字面量。

    源中只用到 RX90、测量与 Z。``z_form`` 是 Z 的（组相位，(种类, 参数) 槽）。
    """
    times = Times(*TIMES[name])
    starts, regions, at = iter(times.ops), iter(times.regions), iter(times.at)
    assignment_reads, condition_reads = iter(times.assignment_reads), iter(times.condition_reads)
    operations, groups, events, conditions, assignments = [], [], [], [], []

    def emit(node, location, condition_id=None):
        if isinstance(node, Measure):
            kind, qubits, phase, slots = "MEASURE", (node.qubit,), 0.0, (("MEASURE", ()),)
        elif node.gate_type is GateType.Z:
            kind, qubits, (phase, slots) = "Z", node.qubits, z_form
        else:
            kind, qubits, phase, slots = "RX90", node.qubits, 0.0, (("RX90", node.params),)
        first = len(operations)
        for ordinal, (slot, params) in enumerate(slots):
            operations.append(
                NativeOperation(
                    kind=slot,
                    qubits=qubits,
                    params=params,
                    source=location,
                    ordinal=ordinal,
                    start_ns=next(starts),
                    duration_ns=DURATIONS[slot],
                    resources=tuple(f"q{q}" for q in qubits),
                    condition_id=condition_id,
                )
            )
        groups.append(
            SourceGroup(
                source=location,
                rule_id=f"cz.v1.{kind}",
                op_start=first,
                op_stop=len(operations),
                phase_rad=phase,
            )
        )

    for gate_index, node in enumerate(source.gates):
        location = SourceLocation(gate_index=gate_index, body_offset=None)
        if isinstance(node, ClassicalAssign):
            assignments.append(
                ClassicalAssignment(
                    gate_index=gate_index,
                    target=node.target,
                    expr=node.expr,
                    reads=reads(next(assignment_reads)),
                    at_ns=next(at),
                )
            )
        elif isinstance(node, Conditional):
            first, (start_ns, end_ns) = len(operations), next(regions)
            for offset, gate in enumerate(node.body):
                inner = SourceLocation(gate_index=gate_index, body_offset=offset)
                emit(gate, inner, f"c{gate_index}")
            conditions.append(
                ConditionRegion(
                    condition_id=f"c{gate_index}",
                    gate_index=gate_index,
                    register_name=node.register and node.register.name,
                    width=node.register and node.register.size,
                    value=node.value,
                    bit_index=node.bit_index,
                    predicate=node.predicate,
                    reads=reads(next(condition_reads)),
                    op_start=first,
                    op_stop=len(operations),
                    start_ns=start_ns,
                    end_ns=end_ns,
                )
            )
        else:
            emit(node, location)
            if isinstance(node, Measure):
                end_ns, ready_ns = times.events[len(events)]
                events.append(
                    MeasurementEvent(
                        event_id=f"m{len(events)}",
                        source=location,
                        operation_index=len(operations) - 1,
                        qubit=node.qubit,
                        register_name=node.target.register.name,
                        bit_index=node.target.index,
                        end_ns=end_ns,
                        ready_ns=ready_ns,
                    )
                )
    # 字面量多于节点时，手写的期望值与源不一致。
    assert [*starts, *regions, *at, *assignment_reads, *condition_reads] == []
    assert len(events) == len(times.events)
    return NativeScheduleIR(
        schema_version=V1,
        source_kernel_ref=compute_kernel_ref(source),
        num_qubits=3,
        registers=tuple(RegisterDecl(name=r.name, size=r.size) for r in source.cregs),
        operations=tuple(operations),
        groups=tuple(groups),
        events=tuple(events),
        conditions=tuple(conditions),
        end_ns=times.end,
        classical_vars=tuple(source.cvars),
        assignments=tuple(assignments),
        tracked_qubits=tracked,
    )


def check(source, candidate):
    return validate_native_schedule(source, candidate, config())


def failed(report):
    return tuple(name for name in CHECKS if getattr(report, name).status == "fail")


def loop_circuit():
    """每次迭代测量 q_i，再把结果异或进循环外声明的累加变量。"""
    loop = BoundedLoop(
        "i",
        0,
        1,
        (ClassicalRegister("m", 1),),
        (
            MeasureTemplate(LoopIndex(), "m", 0),
            ClassicalAssignTemplate("acc", xor("acc", "m")),
        ),
        SourceSpan(1, 0, 1, 1),
    )
    operations = (let("acc", ZERO), loop, when(Var("acc"), BODY))
    variables = (ClassicalVar("acc", BitType()),)
    return LoopedCircuit(3, (C, D), operations, variables).expand().circuit


LATE = Measure(0, C0)
FROM_C0 = Var("c[0]")
CIRCUITS = {
    "two_bits": circuit("", Measure(0, D0), Measure(1, C1), when(xor("d", "c[1]"), BODY)),
    "two_bits_first_late": circuit("", LATE, Measure(1, D0), when(xor("c[0]", "d"), BODY)),
    "whole_register": circuit(
        "", LATE, Measure(1, C1), when(Binary("GT", Var("c"), Const(1, WORD)), BODY)
    ),
    "late_assign": circuit("s", LATE, let("s", Not(FROM_C0)), AFTER, when(Var("s"), BODY)),
    "own_variable": circuit("st", let("s", ONE), LATE, let("t", FROM_C0), when(Var("s"), BODY)),
    "variable_after_bit": circuit(
        "s", LATE, let("s", FROM_C0), Measure(1, C1), when(xor("s", "c[1]"), BODY)
    ),
    "bit_after_variable": circuit("s", let("s", ONE), LATE, when(xor("s", "c[0]"), BODY)),
    "two_variables": circuit(
        "st", let("s", ONE), LATE, let("t", FROM_C0), when(xor("s", "t"), BODY)
    ),
    "two_variables_swapped": circuit(
        "st", let("s", ONE), LATE, let("t", FROM_C0), when(xor("t", "s"), BODY)
    ),
    "write_after_write": circuit("s", LATE, let("s", FROM_C0), let("s", ONE), when(Var("s"), BODY)),
    "write_after_read": circuit(
        "st",
        let("s", ONE),
        LATE,
        let("t", xor("s", "c[0]")),
        let("s", ZERO),
        when(xor("s", "t"), BODY),
    ),
    "read_after_write": circuit("st", LATE, let("s", FROM_C0), let("t", Not(Var("s"))), AFTER),
    "unrelated_write": circuit("st", LATE, let("s", FROM_C0), let("t", ONE), when(Var("t"), BODY)),
    "write_after_condition": circuit(
        "s",
        Measure(1, C0),
        let("s", FROM_C0),
        when(Var("s"), BODY),
        let("s", ZERO),
        when(Not(Var("s")), BODY),
    ),
    "write_after_empty_condition": circuit(
        "s",
        Measure(1, C0),
        let("s", FROM_C0),
        when(Var("s")),
        let("s", ZERO),
        when(Not(Var("s")), BODY),
    ),
    "second_measurement": circuit(
        "st",
        LATE,
        let("s", FROM_C0),
        Measure(1, C0),
        let("t", FROM_C0),
        when(xor("s", "c[0]"), BODY),
    ),
    "loop": loop_circuit(),
    "unused": circuit("k", Measure(1, D0), Conditional(D, 1, (BODY,)), AFTER),
    "certified": circuit(
        "stk",
        let("t", ONE),
        LATE,
        let("s", xor("t", "c[0]")),
        Measure(1, C0),
        let("t", FROM_C0),
        when(xor("s", "c[0]"), BODY),
        AFTER,
        let("t", Not(Var("s"))),
    ),
}


@pytest.mark.parametrize("name", CIRCUITS)
def test_lowering_matches_the_hand_written_schedule(name):
    """每次读取都得到源序规定的值，所以时刻、绑定与节点都等于手写调度。"""
    expected = hand(CIRCUITS[name], name)
    lowered = lower_to_native(CIRCUITS[name], config())
    assert lowered.schema_version == V1
    assert lowered.classical_vars == expected.classical_vars
    assert lowered.assignments == expected.assignments
    assert lowered.conditions == expected.conditions
    assert lowered.to_json() == expected.to_json()


def test_unused_declaration_keeps_the_operations():
    """只声明变量会改变程序身份与格式版本，不改变排程。"""
    plain = CIRCUITS["unused"].copy()
    plain.cvars = []
    declared = lower_to_native(CIRCUITS["unused"], config())
    bare = lower_to_native(plain, config())
    assert (declared.schema_version, bare.schema_version) == (V1, V0)
    assert declared.classical_vars == (VARIABLES["k"],)
    assert declared.assignments == bare.classical_vars == ()
    for field in ("operations", "groups", "events", "conditions", "end_ns"):
        assert getattr(declared, field) == getattr(bare, field)


Z_FORMS = {
    "tracked": ((0.0, (("Z", ()),)), (0,)),
    "physical": (
        (-PI / 2, tuple(("RX90", (phase,)) for phase in (PI, PI, PI / 2, PI / 2))),
        (),
    ),
}


@pytest.mark.parametrize("mode", Z_FORMS)
def test_predicate_on_z_supports_both_frame_forms(mode):
    """谓词条件体的净帧须与等值条件一样处理：保留并追踪，或者用 4 个 RX90 补偿。"""
    source = circuit(
        "s",
        Measure(1, C0),
        let("s", FROM_C0),
        Measure(2, C1),
        when(xor("s", "c[1]"), Gate(GateType.Z, (0,))),
        Gate(GateType.RX90, (0,), (0.3,)),
    )
    z_form, tracked = Z_FORMS[mode]
    expected = hand(source, f"z_{mode}", z_form, tracked)
    lowered = lower_to_native(source, config(), conditional_frame=mode)
    assert lowered.tracked_qubits == tracked
    assert lowered.operations == expected.operations
    assert lowered.to_json() == expected.to_json()
    assert check(source, expected).valid


@pytest.mark.parametrize(
    ("name", "end_ns", "last_at_ns"),
    [("own_variable", 1040, 3000), ("read_after_write", 1040, 3000)],
)
def test_assignment_times_count_as_results_but_not_as_end(name, end_ns, last_at_ns):
    """赋值在最后一个量子操作之后才可用时，它不延长量子操作的结束时刻。"""
    lowered = lower_to_native(CIRCUITS[name], config())
    assert lowered.end_ns == end_ns
    assert max(assignment.at_ns for assignment in lowered.assignments) == last_at_ns
    assert check(CIRCUITS[name], lowered).all_results_ready_ns == last_at_ns


# 名称 → (变量, 源节点, 出错节点, 错误码, 路径)。每个输入只有一处引用没有在前的写入或测量。
UNBOUND = {
    "predicate_variable": (
        "s",
        (when(Var("s"), BODY), let("s", ONE)),
        0,
        "variable_binding",
        "$.conditions[0].predicate",
    ),
    "assignment_variable": (
        "st",
        (let("t", Var("s")), let("s", ONE)),
        0,
        "variable_binding",
        "$.assignments[0].expr",
    ),
    "self_reference": (
        "st",
        (let("t", ONE), let("s", xor("s", "t"))),
        1,
        "variable_binding",
        "$.assignments[1].expr",
    ),
    "predicate_bit": (
        "",
        (Measure(1, C0), when(xor("c[0]", "c[1]"), BODY), Measure(2, C1)),
        1,
        "condition_binding",
        "$.conditions[0].reads[1].event_id",
    ),
    "assignment_bit": (
        "t",
        (Measure(1, C0), let("t", xor("c[0]", "c[1]")), Measure(2, C1)),
        1,
        "condition_binding",
        "$.assignments[0].reads[1].event_id",
    ),
    # 唯一的例外：同一节点有两处未绑定的引用。先报比特，即使表达式先写变量。
    "bit_and_variable": (
        "s",
        (when(xor("s", "c[0]"), BODY), let("s", ONE), Measure(1, C0)),
        0,
        "condition_binding",
        "$.conditions[0].reads[0].event_id",
    ),
}


@pytest.mark.parametrize("name", UNBOUND)
def test_lowering_rejects_an_unbound_read(name):
    """寄存器与变量都没有约定的初值，在后的写入或测量也不能充当初值。"""
    names, nodes, gate_index, code, path = UNBOUND[name]
    with pytest.raises(NativeValidationError) as caught:
        lower_to_native(circuit(names, *nodes), config())
    (issue,) = caught.value.report.schedule.issues
    assert (issue.code, issue.path) == (code, path)
    assert issue.source == SourceLocation(gate_index=gate_index, body_offset=None)


@pytest.mark.parametrize("name", CIRCUITS)
def test_hand_written_schedule_is_certified(name):
    """认证器不依赖降级输出：它须接受正确的手写调度。"""
    report = check(CIRCUITS[name], hand(CIRCUITS[name], name))
    assert failed(report) == ()
    assert report.valid
    assert report.all_results_ready_ns == Times(*TIMES[name]).ready


def assignment(index, **changes):
    def mutate(base):
        changed = list(base.assignments)
        changed[index] = replace(changed[index], **changes)
        return replace(base, assignments=tuple(changed))

    return mutate


def condition(**changes):
    return lambda base: replace(base, conditions=(replace(base.conditions[0], **changes),))


def declarations(*variables):
    return lambda base: replace(base, classical_vars=variables)


def condition_before_variable(base):
    """条件只等 m1（2200），不等 s（3000）。之后的时刻都按这个错误起点推算。"""
    *measurements, body, after = base.operations
    moved = condition(start_ns=2200, end_ns=2240)(base)
    moved = assignment(3, at_ns=3000)(moved)
    operations = (*measurements, replace(body, start_ns=2200), replace(after, start_ns=2240))
    return replace(moved, operations=operations, end_ns=2280)


def extra_assignment(base):
    extra = ClassicalAssignment(gate_index=8, target="t", expr=ONE, reads=(), at_ns=3080)
    return replace(base, assignments=(*base.assignments, extra))


def slot(index):
    return "schedule", "assignment_slot", f"$.assignments[{index}].at_ns"


def mismatch(index, *fields):
    """赋值与源不同。有改动的字段时，路径可以指向整个赋值或该字段。"""
    item = f"$.assignments[{index}]"
    return "source", "source_assignments", (item, *(f"{item}.{field}" for field in fields))


S, T, K = VARIABLES["s"], VARIABLES["t"], VARIABLES["k"]
HEADER = ("source_header", "$.classical_vars")
# 名称 → (改动, 须失败的检查, 错误码, 路径)。路径为元组时可取其中任一项。
NEGATIVES = {
    "at_before_result": (assignment(1, at_ns=2999), *slot(1)),
    "at_before_cursor": (assignment(3, at_ns=3079), *slot(3)),
    "at_late": (assignment(3, at_ns=3081), *slot(3)),
    "at_late_constant": (assignment(0, at_ns=1), *slot(0)),
    "at_not_monotonic": (assignment(2, at_ns=2200), *slot(2)),
    "condition_before_variable": (
        condition_before_variable,
        "schedule",
        "result_not_ready",
        "$.conditions[0].start_ns",
    ),
    "condition_late": (
        condition(start_ns=3001),
        "schedule",
        "condition_slot",
        "$.conditions[0].start_ns",
    ),
    "assignment_reads_older": (
        assignment(2, reads=reads([(0, "m0")])),
        "schedule",
        "condition_binding",
        "$.assignments[2].reads[0].event_id",
    ),
    "assignment_reads_later": (
        assignment(1, reads=reads([(0, "m1")])),
        "schedule",
        "condition_binding",
        "$.assignments[1].reads[0].event_id",
    ),
    "condition_reads_older": (
        condition(reads=reads([(0, "m0")])),
        "schedule",
        "condition_binding",
        "$.conditions[0].reads[0].event_id",
    ),
    "missing_assignment": (
        lambda base: replace(base, assignments=base.assignments[:-1]),
        *mismatch(3),
    ),
    "extra_assignment": (extra_assignment, *mismatch(4)),
    "changed_gate_index": (assignment(3, gate_index=8), *mismatch(3, "gate_index")),
    "changed_target": (assignment(3, target="s"), *mismatch(3, "target")),
    "changed_expression": (
        assignment(1, expr=Binary("AND", Var("t"), FROM_C0)),
        *mismatch(1, "expr"),
    ),
    "changed_predicate": (
        condition(predicate=Binary("AND", Var("s"), FROM_C0)),
        "source",
        "source_conditions",
        "$.conditions[0].predicate",
    ),
    "predicate_to_equality": (
        condition(predicate=None, register_name="c", width=2, value=1, bit_index=0),
        "source",
        "source_conditions",
        "$.conditions[0].predicate",
    ),
    "variable_type": (
        declarations(S, T, ClassicalVar("k", FixedType(3, 0, signed=False))),
        "source",
        *HEADER,
    ),
    "variable_order": (declarations(T, S, K), "source", *HEADER),
    "variable_missing": (declarations(S, T), "source", *HEADER),
    "variable_extra": (
        declarations(S, T, K, ClassicalVar("z", BitType())),
        "source",
        *HEADER,
    ),
}


@pytest.mark.parametrize("name", NEGATIVES)
def test_certification_rejects_a_wrong_schedule(name):
    """从正确的手写调度出发，只改一处事实，指定的检查须失败。"""
    mutate, check_name, code, path = NEGATIVES[name]
    source = CIRCUITS["certified"]
    base = hand(source, "certified")
    candidate = mutate(base)
    assert candidate != base
    assert check(source, base).valid
    report = check(source, candidate)
    assert not report.valid
    assert failed(report) == (check_name,)
    (issue,) = getattr(report, check_name).issues
    assert issue.code == code
    assert issue.path in (path if isinstance(path, tuple) else (path,))


# 名称 → (变量, 源节点, 路径)。对照电路在最前面多一个 ``s = 0``。
UNBOUND_SCHEDULES = {
    "predicate": (
        "s",
        (when(Var("s"), BODY), let("s", ONE)),
        "$.conditions[0].predicate",
    ),
    "assignment": ("st", (let("t", Var("s")), let("s", ONE)), "$.assignments[0].expr"),
    "self": ("s", (let("s", Not(Var("s"))),), "$.assignments[0].expr"),
}


@pytest.mark.parametrize("name", UNBOUND_SCHEDULES)
def test_certification_rejects_an_unbound_variable(name):
    """时刻都符合排程规则时，认证器仍须独立检查每个变量有在前的赋值。"""
    names, nodes, path = UNBOUND_SCHEDULES[name]
    bound = circuit(names, let("s", ZERO), *nodes)
    assert check(bound, hand(bound, f"bound_{name}")).valid
    unbound = circuit(names, *nodes)
    report = check(unbound, hand(unbound, f"unbound_{name}"))
    assert not report.valid
    assert failed(report) == ("schedule",)
    assert [(i.code, i.path) for i in report.schedule.issues] == [("variable_binding", path)]


IDENTITY = {
    "plain": circuit("", Measure(1, C0), AFTER),
    "declaration": circuit("sk", Measure(1, C0), AFTER),
    "assignment": circuit("sk", Measure(1, C0), let("s", FROM_C0), AFTER),
    "predicate": circuit(
        "", Measure(1, C0), Measure(2, C1), when(xor("c[0]", "c[1]"), BODY), AFTER
    ),
}


@pytest.mark.parametrize("name", IDENTITY)
def test_lowered_reference_matches_the_circuit(name):
    """调度引用的程序身份须覆盖变量声明、赋值与谓词。"""
    lowered = lower_to_native(IDENTITY[name], config())
    assert lowered.source_kernel_ref == compute_kernel_ref(IDENTITY[name])


# 没有经典特性的电路。输出的 SHA-256 在加入经典特性的降级之前取得。
UNCHANGED = {
    "gates": circuit(
        "",
        Gate(GateType.U3, (0,), (0.4, -0.25, 0.9)),
        Gate(GateType.H, (1,)),
        Gate(GateType.CZ, (1, 2)),
        AFTER,
        Measure(2, D0),
    ),
    "feedback": circuit(
        "",
        LATE,
        Conditional(C, 1, (Gate(GateType.X, (1,)),), 0),
        Measure(1, C0),
        Measure(2, C1),
        Conditional(C, 2, ()),
        Conditional(C, 3, (Gate(GateType.Z, (2,)),)),
        Gate(GateType.RX90, (2,), (0.3,)),
    ),
}
DIGESTS = {
    ("gates", "physical"): "b9786e0043d634a4bb027262d80bf2ef2ed0170e430f7d26db6f85d6fc644c87",
    ("gates", "tracked"): "b9786e0043d634a4bb027262d80bf2ef2ed0170e430f7d26db6f85d6fc644c87",
    ("feedback", "physical"): "f87139d811795de13766326fe06813c2f8d483d9f70a9d6fafa2c39bd81434ca",
    ("feedback", "tracked"): "918819510eb0ebfa6795968505133de39384830fb0b94ddcff9fec2622e34380",
}


@pytest.mark.parametrize(("name", "mode"), DIGESTS)
def test_lowering_without_classical_features_is_unchanged(name, mode):
    """改动前的输出字节不得因为经典特性的降级而改变。"""
    lowered = lower_to_native(UNCHANGED[name], config(), conditional_frame=mode)
    digest = hashlib.sha256(lowered.to_json().encode()).hexdigest()
    assert digest == DIGESTS[name, mode]
