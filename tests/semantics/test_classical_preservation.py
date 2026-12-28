# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""check_preservation 对谓词、经典赋值与经典变量声明的判决。期望值全部手写。"""

import itertools
import math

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
from qaiji.core.classical_expr import Binary, BitType, FixedType, TimeType, Var
from qaiji.core.loop import (
    BoundedLoop,
    ClassicalAssignTemplate,
    ConditionalTemplate,
    GateTemplate,
    LoopedCircuit,
    SourceSpan,
)
from qaiji.core.semantics import EquivLevel, check_preservation

EXACT = EquivLevel.EXACT
PHASE = EquivLevel.UP_TO_PHASE
LOCAL = EquivLevel.UP_TO_LOCAL
UNDECIDED = ("unsupported", None, ())

M = ClassicalRegister("m", 2)
BIT = BitType()
SPARE = ClassicalVar("spare", FixedType(8, 0, signed=False))
BITS = (ClassicalVar("a", BIT), ClassicalVar("b", BIT), ClassicalVar("c", BIT))
READOUT = (
    Gate(GateType.H, (0,)),
    Measure(0, ClassicalBit(M, 0)),
    Measure(1, ClassicalBit(M, 1)),
)
X1 = Gate(GateType.X, (1,))
CX = Gate(GateType.CX, (0, 1))
# 两个条件体只差一个局域门。
BODY, LOCAL_BODY = (CX,), (CX, Gate(GateType.H, (1,)))

SAME = Binary("XOR", Var("m[0]"), Var("m[1]"))
OTHER_PREDICATES = {
    "operator": Binary("AND", Var("m[0]"), Var("m[1]")),
    "operand-order": Binary("XOR", Var("m[1]"), Var("m[0]")),
    "reference": Binary("XOR", Var("m[0]"), Var("m[0]")),
}

DECLARED = (ClassicalVar("a", BIT), SPARE)
OTHER_VARIABLES = {
    "type": (DECLARED[0], ClassicalVar("spare", TimeType(8))),
    "width": (DECLARED[0], ClassicalVar("spare", FixedType(9, 0, signed=False))),
    "name": (DECLARED[0], ClassicalVar("other", SPARE.type)),
    "order": (SPARE, DECLARED[0]),
    "unused": (*DECLARED, ClassicalVar("extra", BIT)),
}


def _by_id(cases: dict):
    return pytest.mark.parametrize("other", cases.values(), ids=cases.keys())


def _circuit(operations, variables=()) -> Circuit:
    """用受检接口构造含寄存器 ``m[2]`` 的两比特电路。"""
    circuit = Circuit(2)
    circuit.add_register(M)
    for variable in variables:
        circuit.add_classical_var(variable)
    for operation in operations:
        if isinstance(operation, Measure):
            circuit.add_measure(operation)
        elif isinstance(operation, Conditional):
            circuit.add_conditional(operation)
        elif isinstance(operation, ClassicalAssign):
            circuit.add_classical_assign(operation)
        else:
            circuit.add_gate(operation)
    return circuit


def _when(predicate, body=BODY) -> Conditional:
    return Conditional(None, None, body, predicate=predicate)


def _verdicts(left, right, **options) -> set:
    """按两个方向判定，返回 ``(status, equiv_level, failed_gate_indices)`` 的集合。"""
    summaries = (
        check_preservation(left, right, **options),
        check_preservation(right, left, **options),
    )
    return {(item.status, item.equiv_level, item.failed_gate_indices) for item in summaries}


def _region_verdicts(left, right, region: str) -> set:
    return _verdicts(left, right, requested_level=LOCAL, region=region)


# ---- 整电路判决 ----


def _rz(theta: float) -> tuple[Gate, ...]:
    return (Gate(GateType.RZ, (1,), (theta,)),)


BODY_CHANGES = {
    "same": ((X1,), (X1,), ("passed", EXACT, ())),
    "alias": ((Gate(GateType.CNOT, (0, 1)),), (CX,), ("passed", EXACT, ())),
    "one-turn": (_rz(0.3), _rz(0.3 + 2 * math.pi), ("passed", PHASE, ())),
    "two-turns": (_rz(0.3), _rz(0.3 + 4 * math.pi), ("passed", EXACT, ())),
    "one-turn-identity": (
        _rz(2 * math.pi),
        (Gate(GateType.I, (1,)),),
        ("passed", PHASE, ()),
    ),
    "different-gate": ((X1,), (Gate(GateType.Y, (1,)),), ("unsupported", None, (3,))),
    "different-length": ((X1,), (X1, X1), ("unsupported", None, (3,))),
}


@pytest.mark.parametrize("change", BODY_CHANGES.values(), ids=BODY_CHANGES.keys())
def test_equal_conditions_keep_the_level(change) -> None:
    """条件相等时由条件体决定结果；谓词形式与等值形式的结果相同。"""
    before, after, expected = change
    for make in (lambda body: Conditional(M, 1, body), lambda body: _when(SAME, body)):
        left, right = (_circuit((*READOUT, make(body))) for body in (before, after))
        assert _verdicts(left, right) == {expected}


FULL_TURN, IDENTITY = _rz(2 * math.pi), (Gate(GateType.I, (1,)),)


def _paths(outer: bool, first: bool, second: bool) -> tuple:
    """一个无条件门与两个条件体；为真的位置是整圈旋转，其余位置是恒等门。"""
    pick = {True: FULL_TURN, False: IDENTITY}
    return (
        *READOUT,
        *pick[outer],
        Conditional(M, 1, pick[first], bit_index=0),
        Conditional(M, 1, pick[second], bit_index=1),
    )


@pytest.mark.physics
@pytest.mark.parametrize("odd", list(itertools.product((False, True), repeat=3)))
def test_level_holds_on_every_path(odd) -> None:
    """两次测量给出 4 条路径。只有每条路径的算符都不变号时，级别才是 EXACT。"""
    outer, first, second = odd
    signs = {
        # RZ(2π) = −I，所以每个执行到的整圈旋转使算符变号一次。
        (-1) ** (outer + (first and m0) + (second and m1))
        for m0, m1 in itertools.product((False, True), repeat=2)
    }
    level = EXACT if signs == {1} else PHASE
    left, right = _circuit(_paths(*odd)), _circuit(_paths(False, False, False))
    assert _verdicts(left, right) == {("passed", level, ())}
    status = "passed" if level is EXACT else "unsupported"
    assert _verdicts(left, right, requested_level=EXACT) == {(status, level, ())}


@pytest.mark.physics
def test_level_holds_within_one_body() -> None:
    """同一条件体内的门总是一起执行，所以两个整圈旋转的变号可以抵消。"""
    left, right = (
        _circuit((*READOUT, Conditional(M, 1, body * 2))) for body in (FULL_TURN, IDENTITY)
    )
    assert _verdicts(left, right) == {("passed", EXACT, ())}


def test_repeated_condition_is_not_analysed() -> None:
    """两个条件体的条件相同时，变号其实抵消。判决不分析条件的关系，报较弱的级别。"""
    left, right = (
        _circuit((*READOUT, *(Conditional(M, 1, body),) * 2)) for body in (FULL_TURN, IDENTITY)
    )
    assert _verdicts(left, right) == {("passed", PHASE, ())}


# 下标：3 与 4 是赋值，5 是谓词条件。
CLASSICAL_NODES = (
    *READOUT,
    ClassicalAssign("a", Var("m[0]")),
    ClassicalAssign("b", Binary("XOR", Var("a"), Var("m[1]"))),
    _when(Binary("XOR", Var("a"), Var("b"))),
)
OTHER_NODES = {
    "predicate-operator": (5, _when(Binary("AND", Var("a"), Var("b")))),
    "predicate-operand-order": (5, _when(Binary("XOR", Var("b"), Var("a")))),
    "predicate-reference": (5, _when(Binary("XOR", Var("a"), Var("a")))),
    "equality-form": (5, Conditional(M, 1, BODY)),
    "assignment-target": (4, ClassicalAssign("c", Binary("XOR", Var("a"), Var("m[1]")))),
    "assignment-operator": (4, ClassicalAssign("b", Binary("AND", Var("a"), Var("m[1]")))),
    "assignment-operand-order": (4, ClassicalAssign("b", Binary("XOR", Var("m[1]"), Var("a")))),
    "gate": (4, Gate(GateType.I, (0,))),
}


@_by_id(OTHER_NODES)
def test_circuit_reports_the_different_node(other) -> None:
    """只列出不同的节点；它之前的相等赋值不算差异。"""
    index, node = other
    original = _circuit(CLASSICAL_NODES, BITS)
    assert _verdicts(original, _circuit(CLASSICAL_NODES, BITS)) == {("passed", EXACT, ())}
    changed = _circuit((*CLASSICAL_NODES[:index], node, *CLASSICAL_NODES[index + 1 :]), BITS)
    assert _verdicts(original, changed) == {("unsupported", None, (index,))}


@_by_id(OTHER_VARIABLES)
def test_circuit_rejects_different_variables(other) -> None:
    """没有节点引用声明，所以只有声明的比较能区分两侧。"""
    nodes = (*READOUT, Conditional(M, 1, BODY))
    original = _circuit(nodes, DECLARED)
    assert _verdicts(original, _circuit(nodes, DECLARED)) == {("passed", EXACT, ())}
    assert _verdicts(original, _circuit(nodes, other)) == {UNDECIDED}


# ---- 顶层条件体 region ----

OTHER_CONDITIONS = {
    **{name: _when(predicate, LOCAL_BODY) for name, predicate in OTHER_PREDICATES.items()},
    "equality-form": Conditional(M, 1, LOCAL_BODY),
}


@_by_id(OTHER_CONDITIONS)
def test_conditional_region_compares_its_condition(other) -> None:
    """两侧的条件体总是局域等价，所以只有条件的比较能区分两侧。"""
    original = _circuit((*READOUT, _when(SAME)))
    equal = _circuit((*READOUT, _when(SAME, LOCAL_BODY)))
    assert _region_verdicts(original, equal, "if:3") == {("passed", LOCAL, ())}
    changed = _circuit((*READOUT, other))
    assert _region_verdicts(original, changed, "if:3") == {UNDECIDED}


# 下标：3 是赋值，4 是 region 之外的谓词条件，5 是目标条件。
OTHER_OUTSIDE = {
    "assignment-target": (3, ClassicalAssign("c", Binary("XOR", Var("m[0]"), Var("m[1]")))),
    "assignment-operator": (3, ClassicalAssign("a", Binary("AND", Var("m[0]"), Var("m[1]")))),
    "assignment-operand-order": (
        3,
        ClassicalAssign("a", Binary("XOR", Var("m[1]"), Var("m[0]"))),
    ),
    "gate": (3, Gate(GateType.I, (0,))),
    "predicate": (4, _when(Binary("AND", Var("b"), Var("m[0]")), (X1,))),
}


@_by_id(OTHER_OUTSIDE)
def test_conditional_region_compares_the_nodes_outside(other) -> None:
    """region 之外的赋值与谓词条件须相同。"""
    index, node = other
    outside = (
        *READOUT,
        ClassicalAssign("a", SAME),
        _when(Binary("XOR", Var("b"), Var("m[0]")), (X1,)),
    )
    original = _circuit((*outside, _when(SAME)), BITS)
    equal = _circuit((*outside, _when(SAME, LOCAL_BODY)), BITS)
    assert _region_verdicts(original, equal, "if:5") == {("passed", LOCAL, ())}
    changed = (*outside[:index], node, *outside[index + 1 :], _when(SAME, LOCAL_BODY))
    assert _region_verdicts(original, _circuit(changed, BITS), "if:5") == {UNDECIDED}


@_by_id(OTHER_VARIABLES)
def test_conditional_region_rejects_different_variables(other) -> None:
    """没有节点引用声明，所以只有声明的比较能区分两侧。"""
    nodes = (*READOUT, Conditional(M, 1, LOCAL_BODY))
    original = _circuit((*READOUT, Conditional(M, 1, BODY)), DECLARED)
    equal = _circuit(nodes, DECLARED)
    assert _region_verdicts(original, equal, "if:3") == {("passed", LOCAL, ())}
    assert _region_verdicts(original, _circuit(nodes, other), "if:3") == {UNDECIDED}


# ---- 循环内条件体 region ----

T_CX = GateTemplate(GateType.CX, (0, 1))
T_BODY, T_LOCAL_BODY = (T_CX,), (T_CX, GateTemplate(GateType.H, (1,)))
T_VARIABLES = (ClassicalVar("t", BIT), ClassicalVar("u", BIT))
T_ASSIGN = ClassicalAssignTemplate("t", SAME)
T_SAME = Binary("XOR", Var("t"), Var("m[0]"))


def _template(body, predicate=T_SAME) -> ConditionalTemplate:
    return ConditionalTemplate(None, None, body, predicate=predicate)


def _looped(body, *, before=(), variables=(), loop_variables=T_VARIABLES) -> LoopedCircuit:
    """一个迭代 2 次的循环位于 ``before`` 之后。"""
    span = SourceSpan(line=1, column=0, end_line=1, end_column=1)
    loop = BoundedLoop("i", 0, 1, (), body, span, loop_variables)
    return LoopedCircuit(2, (M,), (*before, loop), variables)


def _expanded_conditions(circuit: LoopedCircuit) -> list:
    """展开后每次迭代的条件，不含条件体。"""
    return [
        (node.register, node.value, node.bit_index, node.predicate)
        for node in circuit.expand().circuit.gates
        if isinstance(node, Conditional)
    ]


OTHER_TEMPLATES = {
    "operator": _template(T_LOCAL_BODY, Binary("AND", Var("t"), Var("m[0]"))),
    "operand-order": _template(T_LOCAL_BODY, Binary("XOR", Var("m[0]"), Var("t"))),
    "reference": _template(T_LOCAL_BODY, Binary("XOR", Var("u"), Var("m[0]"))),
    "equality-form": ConditionalTemplate("m", 1, T_LOCAL_BODY),
}


@_by_id(OTHER_TEMPLATES)
def test_loop_conditional_compares_its_predicate(other) -> None:
    """两侧的条件体总是局域等价，所以只有条件的比较能区分两侧。"""
    original = _looped((T_ASSIGN, _template(T_BODY)))
    equal = _looped((T_ASSIGN, _template(T_LOCAL_BODY)))
    assert _region_verdicts(original, equal, "loop:0/if:1") == {("passed", LOCAL, ())}

    changed = _looped((T_ASSIGN, other))
    pairs = list(zip(_expanded_conditions(original), _expanded_conditions(changed), strict=True))
    assert len(pairs) == 2
    assert all(left != right for left, right in pairs)
    assert _region_verdicts(original, changed, "loop:0/if:1") == {UNDECIDED}


TOP_ASSIGN = ClassicalAssign("a", SAME)
OTHER_LOOP_OUTSIDE = {
    "template-target": (TOP_ASSIGN, ClassicalAssignTemplate("u", SAME)),
    "template-operator": (
        TOP_ASSIGN,
        ClassicalAssignTemplate("t", Binary("AND", Var("m[0]"), Var("m[1]"))),
    ),
    "top-level-operator": (
        ClassicalAssign("a", Binary("AND", Var("m[0]"), Var("m[1]"))),
        T_ASSIGN,
    ),
}


@_by_id(OTHER_LOOP_OUTSIDE)
def test_loop_conditional_compares_the_nodes_outside(other) -> None:
    """循环内与循环外的赋值都须相同。"""

    def build(top, assign, body):
        return _looped((assign, _template(body)), before=(top,), variables=BITS)

    original = build(TOP_ASSIGN, T_ASSIGN, T_BODY)
    equal = build(TOP_ASSIGN, T_ASSIGN, T_LOCAL_BODY)
    assert _region_verdicts(original, equal, "loop:1/if:1") == {("passed", LOCAL, ())}
    changed = build(*other, T_LOCAL_BODY)
    assert _region_verdicts(original, changed, "loop:1/if:1") == {UNDECIDED}


@pytest.mark.parametrize("place", ["variables", "loop_variables"])
@_by_id(OTHER_VARIABLES)
def test_loop_conditional_rejects_different_variables(place, other) -> None:
    """没有节点引用声明，所以只有声明的比较能区分两侧。"""

    def build(body, declared):
        options = {"loop_variables": (), place: declared}
        return _looped((ConditionalTemplate("m", 1, body),), **options)

    original = build(T_BODY, DECLARED)
    equal = build(T_LOCAL_BODY, DECLARED)
    assert _region_verdicts(original, equal, "loop:0/if:0") == {("passed", LOCAL, ())}
    changed = build(T_LOCAL_BODY, other)
    assert _region_verdicts(original, changed, "loop:0/if:0") == {UNDECIDED}


# ---- 整个循环体 region ----


@pytest.mark.parametrize("body", [(T_ASSIGN, T_CX), (T_CX, T_ASSIGN)], ids=["first", "last"])
def test_loop_body_with_an_assignment_is_undecided(body) -> None:
    """两侧相同，窗口含赋值模板就不判定；去掉赋值模板后可以判定。"""
    without = tuple(node for node in body if isinstance(node, GateTemplate))
    assert _region_verdicts(_looped(without), _looped(without), "loop:0") == {("passed", EXACT, ())}
    assert _region_verdicts(_looped(body), _looped(body), "loop:0") == {UNDECIDED}
