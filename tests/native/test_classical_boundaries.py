# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""经典特性的边界：表达式运算符、等值条件的来源快照、投影的拒收与公开导出。"""

from dataclasses import replace

import pytest

from _native_fixtures import make
from _pulse_fixtures import config
from qaiji.core.circuit import Circuit, Gate, GateType
from qaiji.core.classical import (
    ClassicalAssign,
    ClassicalBit,
    ClassicalRegister,
    ClassicalVar,
    Conditional,
    Measure,
)
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, Not, TimeType, Var
from qaiji.core.native import (
    ConditionRegion,
    NativeInputError,
    NativeScheduleIR,
    NativeValidationError,
    lower_to_native,
    qubic_mapping,
    validate_native_schedule,
)
from qaiji.core.native import model as native_model
from qaiji.core.native.source import _capture_source
from qaiji.core.program import compute_kernel_ref

ONE = Const(1, BitType())
BODY = Gate(GateType.RX90, (1,), (0.7,))
PHASE = Gate(GateType.Z, (1,))
C1, C2 = ClassicalRegister("c", 1), ClassicalRegister("c", 2)


class EqualToAll(str):
    def __eq__(self, other):
        return True

    __hash__ = str.__hash__


class StrSubclass(str):
    pass


class IntSubclass(int):
    pass


class RegisterSubclass(ClassicalRegister):
    pass


class RegisterEqualToAll(ClassicalRegister):
    def __eq__(self, other):
        return True

    __hash__ = ClassicalRegister.__hash__


def with_operator(op):
    """先合法构造，再绕过构造函数改运算符。"""
    expr = Binary("AND", ONE, ONE)
    object.__setattr__(expr, "op", op)
    return expr


def assignment(expr):
    return native_model.ClassicalAssignment(gate_index=0, target="s", expr=expr, reads=(), at_ns=0)


def predicate(expr):
    return make(
        ConditionRegion, register_name=None, width=None, value=None, reads=(), predicate=expr
    )


def nested(expr):
    return assignment(Binary("AND", ONE, Not(expr)))


def rejected(code, path, call, *args):
    with pytest.raises(NativeInputError) as caught:
        call(*args)
    assert (caught.value.code, caught.value.path) == (code, path)


@pytest.mark.parametrize(
    "build,path",
    [(assignment, "$.expr.op"), (predicate, "$.predicate.op"), (nested, "$.expr.rhs.operand.op")],
    ids=["assignment", "predicate", "nested"],
)
@pytest.mark.parametrize(
    "op",
    [EqualToAll("XOR"), StrSubclass("AND"), "NAND", object(), []],
    ids=["equal-to-all", "subclass", "unknown", "hashable", "unhashable"],
)
def test_operators_must_be_known_built_in_strings(build, path, op):
    """运算符必须是已知的内置字符串，否则拒收并给出字段路径。"""
    assert build(with_operator("AND"))
    rejected("classical_expr", path, build, with_operator(op))


def test_schedules_reject_operators_changed_after_construction():
    """与任何值相等的 XOR 使两个不同的表达式比较相等，重新检查时必须拒收。"""
    expr = with_operator("AND")
    schedule = make(
        NativeScheduleIR,
        schema_version="qaiji.native_schedule.v1",
        classical_vars=(ClassicalVar("s", BitType()),),
        assignments=(assignment(expr),),
    )
    assert schedule.to_json()
    object.__setattr__(expr, "op", EqualToAll("XOR"))
    assert expr == Binary("AND", ONE, ONE)
    rejected("classical_expr", "$.assignments[0].expr.op", schedule.to_json)


UNSIGNED, SIGNED = FixedType(4, 0, signed=False), FixedType(4, 0, signed=True)


def with_value(value, kind):
    """先合法构造，再绕过构造函数改常数值。"""
    expr = Const(0, kind)
    object.__setattr__(expr, "value", value)
    return expr


@pytest.mark.parametrize(
    "build,path",
    [
        (assignment, "$.expr.value"),
        (predicate, "$.predicate.value"),
        (nested, "$.expr.rhs.operand.value"),
    ],
    ids=["assignment", "predicate", "nested"],
)
@pytest.mark.parametrize(
    "value,kind",
    [(2, BitType()), (-1, BitType()), (16, UNSIGNED), (-9, SIGNED), (-1, TimeType(8))],
    ids=["bit-high", "bit-low", "unsigned-high", "signed-low", "time-low"],
)
def test_constants_must_fit_their_type(build, path, value, kind):
    """常数值必须在类型的范围内，否则拒收并给出字段路径。"""
    assert build(with_value(0, kind))
    rejected("classical_value", path, build, with_value(value, kind))


@pytest.mark.parametrize(
    "value,kind",
    [
        (0, BitType()),
        (1, BitType()),
        (0, UNSIGNED),
        (15, UNSIGNED),
        (-8, SIGNED),
        (7, SIGNED),
        (0, TimeType(8)),
    ],
)
def test_constants_at_the_type_bounds_are_accepted(value, kind):
    """边界值在范围内。"""
    assert assignment(with_value(value, kind)).expr.value == value


def test_schedules_reject_constants_changed_after_construction():
    """越界常数不能写入文档，因为解码会拒收它。"""
    expr = Const(1, BitType())
    schedule = make(
        NativeScheduleIR,
        schema_version="qaiji.native_schedule.v1",
        classical_vars=(ClassicalVar("s", BitType()),),
        assignments=(assignment(expr),),
    )
    assert NativeScheduleIR.from_json(schedule.to_json()) == schedule
    object.__setattr__(expr, "value", 2)
    rejected("classical_value", "$.assignments[0].expr.value", schedule.to_json)


@pytest.mark.parametrize(
    "op",
    ["EQ", "NE", "LT", "LE", "GT", "GE", "ADD", "SUB", "MUL", "AND", "OR", "XOR"],
)
def test_every_operator_is_accepted(op):
    """清单由手写给出，覆盖比较、算术与逻辑运算符。"""
    assert assignment(with_operator(op)).expr.op == op


def measured(register, value, bit_index=None):
    """测量寄存器的每一位后加入等值条件。返回电路与条件节点。"""
    built = Circuit(2)
    built.add_register(register)
    for index in range(register.size):
        built.add_measure(Measure(0, ClassicalBit(register, index)))
    node = Conditional(register, value, (BODY,), bit_index)
    built.add_conditional(node)
    return built, node


@pytest.mark.parametrize("value", [0, 1])
def test_one_bit_conditions_reject_a_bit_index(value):
    """构造函数把它规范为 ``None``，所以只有绕过构造函数才能得到 0。"""
    built, node = measured(C1, value)
    object.__setattr__(node, "bit_index", 0)
    rejected("source_condition", "$.gates[1].bit_index", lower_to_native, built, config())


@pytest.mark.parametrize(
    "register,value,bit_index",
    [(C1, 1, None), (C1, 1, 0), (C2, 1, 0), (C2, 0, 1), (C2, 3, None)],
)
def test_valid_equality_conditions_keep_the_circuit_identity(register, value, bit_index):
    """合法条件的快照身份等于电路身份。"""
    built, node = measured(register, value, bit_index)
    assert node.bit_index == (None if register is C1 else bit_index)
    assert _capture_source(built).source_kernel_ref == compute_kernel_ref(built)
    assert lower_to_native(built, config()).source_kernel_ref == compute_kernel_ref(built)


@pytest.mark.parametrize(
    "field,changed,code",
    [
        ("value", True, "source_condition"),
        ("value", IntSubclass(1), "source_condition"),
        ("value", 1.0, "source_condition"),
        ("bit_index", False, "source_condition"),
        ("bit_index", IntSubclass(0), "source_condition"),
        ("bit_index", [], "source_condition"),
        ("register", None, "source_reference"),
        ("register", RegisterSubclass("c", 2), None),
        ("register", RegisterEqualToAll("c", 2), None),
        ("body", [BODY], None),
    ],
)
def test_changed_condition_fields_are_rejected_or_keep_the_identity(field, changed, code):
    """改动后的字段要么被拒收，要么不改变身份。"""
    built, node = measured(C2, 1, 0)
    object.__setattr__(node, field, changed)
    if code is not None:
        rejected(code, f"$.gates[2].{field}", _capture_source, built)
    else:
        assert _capture_source(built).source_kernel_ref == compute_kernel_ref(built)


VARS, ASSIGN, PREDICATE, TRACKED = "classical_vars", "assignments", "predicate", "tracked_qubits"


def featured(features):
    """测量 q0、做一次等值条件，再只加入所列的经典特性。返回电路与已认证的调度。"""
    built = Circuit(2)
    built.add_register(C1)
    if VARS in features:
        built.add_classical_var(ClassicalVar("s", BitType()))
    built.add_measure(Measure(0, ClassicalBit(C1, 0)))
    built.add_conditional(Conditional(C1, 1, (PHASE if TRACKED in features else BODY,)))
    if ASSIGN in features:
        built.add_classical_assign(ClassicalAssign("s", ONE))
    if PREDICATE in features:
        built.add_conditional(Conditional(None, None, (BODY,), predicate=Not(Var("c"))))
    frame = "tracked" if TRACKED in features else "physical"
    schedule = lower_to_native(built, config(), conditional_frame=frame)
    assert validate_native_schedule(built, schedule, config()).valid
    return built, schedule


@pytest.mark.parametrize(
    "features,code,path",
    [
        ({VARS}, "classical_vars", "$.classical_vars"),
        ({VARS, ASSIGN}, "assignments", "$.assignments"),
        ({PREDICATE}, "predicate", "$.conditions[1].predicate"),
        ({TRACKED}, "tracked_qubits", "$.tracked_qubits"),
        ({VARS, PREDICATE}, "predicate", "$.conditions[1].predicate"),
        ({VARS, ASSIGN, PREDICATE}, "assignments", "$.assignments"),
        ({VARS, ASSIGN, PREDICATE, TRACKED}, "tracked_qubits", "$.tracked_qubits"),
    ],
    ids=lambda value: "+".join(sorted(value)) if isinstance(value, set) else None,
)
def test_projection_rejects_each_classical_feature(features, code, path):
    """投影记录不携带经典特性。赋值必须有目标变量，其余特性单独出现。"""
    built, schedule = featured(features)
    present = {
        VARS: schedule.classical_vars,
        ASSIGN: schedule.assignments,
        PREDICATE: [r for r in schedule.conditions if r.predicate is not None],
        TRACKED: schedule.tracked_qubits,
    }
    assert {name for name, found in present.items() if found} == features
    rejected(code, path, qubic_mapping, built, schedule, config())


def test_projection_certifies_before_it_rejects_features():
    """未通过认证的调度报告认证失败，不报告经典特性。"""
    built, schedule = featured({VARS})
    changed = replace(schedule, end_ns=schedule.end_ns + 1)
    with pytest.raises(NativeValidationError):
        qubic_mapping(built, changed, config())


def test_projection_accepts_schedules_without_classical_features():
    """等值条件不是经典特性，投影保留调度的全部字段。"""
    built, schedule = featured(set())
    projection = qubic_mapping(built, schedule, config())
    assert len(projection.conditions) == 1
    assert tuple(item.operation for item in projection.operations) == schedule.operations
    assert (projection.conditions, projection.events, projection.end_ns) == (
        schedule.conditions,
        schedule.events,
        schedule.end_ns,
    )


def test_classical_assignment_is_exported():
    """导出的是调度元素类型，不是电路节点 ``ClassicalAssign``。"""
    import qaiji.core.native as native

    assert "ClassicalAssignment" in native.__all__
    assert native.ClassicalAssignment is native_model.ClassicalAssignment
