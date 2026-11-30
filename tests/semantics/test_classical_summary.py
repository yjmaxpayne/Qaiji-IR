# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""经典变量、经典赋值与谓词在语义摘要、分类与数据流中的表示。期望值全部手写。"""

import hashlib
import json
from collections.abc import Iterable

import pytest

from factories import bell_circuit, feedforward_circuit
from qaiji.codec import parse_qasm3, to_qasm3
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
from qaiji.core.program import compute_kernel_ref
from qaiji.core.semantics.annotation import SemanticAnnotation
from qaiji.core.semantics.dataflow import ClassicalEdge, build_dataflow_summary
from qaiji.core.semantics.registry import annotate_circuit
from qaiji.core.semantics.summary import (
    _encode_operation,
    build_semantic_summary,
    canonical_summary_hash,
)
from qaiji.core.semantics.types import CartanRole, EquivLevel, MorphismType

M = ClassicalRegister("m", 2)
F = ClassicalRegister("f", 1)
BIT = BitType()
WORD = FixedType(2, 0, signed=False)
BODY = (Gate(GateType.X, (0,)),)


def _when(predicate, body=BODY) -> Conditional:
    return Conditional(None, None, body, predicate=predicate)


def _build(variables: Iterable[ClassicalVar], operations: Iterable[object]) -> Circuit:
    """用受检接口构造含寄存器 ``m[2]`` 与 ``f[1]`` 的两比特电路。"""
    circuit = Circuit(2)
    circuit.add_register(M)
    circuit.add_register(F)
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


def _summary(circuit: Circuit) -> dict:
    return build_semantic_summary(circuit=circuit, annotations=annotate_circuit(circuit))


def _canonical(summary: dict) -> str:
    return json.dumps(summary, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _full_circuit(clock: TimeType | None = None) -> Circuit:
    """含三种类型、四种表达式节点、一次测量、三次赋值与一个谓词条件的电路。"""
    clock = clock or TimeType(16)
    word = FixedType(4, 2, signed=False)
    return _build(
        (ClassicalVar("flag", BIT), ClassicalVar("acc", word), ClassicalVar("clock", clock)),
        (
            Gate(GateType.H, (0,)),
            Measure(0, ClassicalBit(M, 1)),
            ClassicalAssign("flag", Binary("XOR", Var("flag"), Var("m[1]"))),
            ClassicalAssign("acc", Binary("ADD", Var("acc"), Const(3, word))),
            ClassicalAssign("clock", Const(40, clock)),
            _when(
                Binary("AND", Not(Var("flag")), Binary("LT", Var("acc"), Const(5, word))),
                (Gate(GateType.X, (1,)), Gate(GateType.RZ, (0,), (0.5,))),
            ),
        ),
    )


FULL_SUMMARY = {
    "summary_schema_version": "qaiji.semantic_summary.v1",
    "status_label": "available",
    "num_qubits": 2,
    "cregs": [["m", 2], ["f", 1]],
    "classical_vars": [
        ["flag", ["bit"]],
        ["acc", ["fixed", 4, 2, False]],
        ["clock", ["time", 16]],
    ],
    "operations": [
        ["gate", "H", [0], []],
        ["measure", 0, "m", 1],
        ["assign", "flag", ["binary", "XOR", ["var", "flag"], ["var", "m[1]"]]],
        [
            "assign",
            "acc",
            ["binary", "ADD", ["var", "acc"], ["const", 3, ["fixed", 4, 2, False]]],
        ],
        ["assign", "clock", ["const", 40, ["time", 16]]],
        [
            "conditional_predicate",
            [
                "binary",
                "AND",
                ["not", ["var", "flag"]],
                ["binary", "LT", ["var", "acc"], ["const", 5, ["fixed", 4, 2, False]]],
            ],
            [["X", [1], []], ["RZ", [0], ["0.5"]]],
        ],
    ],
    "annotation_count": 8,
    "gate_coverage": {"covered": 3, "total_gate_types": 19},
    "morphism_counts": {
        "UNITARY": 1,
        "MEASUREMENT": 1,
        "CLASSICAL_CTRL": 4,
        "PERMUTATION": 1,
        "PHASE": 1,
    },
    "equiv_level_counts": {"EXACT": 8},
    "cartan_counts": {"K": 3, "NONE": 5},
    "measurement_handles": [
        {
            "measurement_id": "m0",
            "qubit_index": 0,
            "creg_name": "m",
            "creg_index": 1,
            "source": "measure_node",
        }
    ],
    "classical_edges": [
        {"source_handle": source, "target": target, "edge_kind": kind}
        for source, target, kind in (
            ("m0", "assign2", "measurement_to_assignment"),
            ("assign2", "cond5", "assignment_to_condition"),
            ("assign3", "cond5", "assignment_to_condition"),
        )
    ],
    "condition_model": "REGISTER_ALU",
    "unitary_segment_count": 2,
}


# ---- 摘要 ----


def test_complete_classical_summary():
    assert _summary(_full_circuit()) == FULL_SUMMARY


def _unchecked_assignment() -> Circuit:
    """没有声明、只有赋值的电路；受检接口不接受它，直接写入 ``gates``。"""
    circuit = Circuit(1)
    circuit.gates.append(ClassicalAssign("s", Const(0, BIT)))
    return circuit


@pytest.mark.parametrize(
    ("circuit", "variables"),
    [
        pytest.param(_build((ClassicalVar("s", BIT),), ()), [["s", ["bit"]]], id="declaration"),
        pytest.param(_build((), (_when(Not(Var("f"))),)), [], id="predicate"),
        pytest.param(_unchecked_assignment(), [], id="assignment"),
    ],
)
def test_each_feature_selects_the_classical_version(circuit, variables):
    summary = _summary(circuit)
    assert summary["summary_schema_version"] == "qaiji.semantic_summary.v1"
    assert summary["classical_vars"] == variables


# ---- 身份 ----

A, B = ClassicalVar("a", BIT), ClassicalVar("b", BIT)
M0, M1 = Var("m[0]"), Var("m[1]")


def _predicate(expr) -> Circuit:
    return _build((), (_when(expr),))


def _declared(*variables: ClassicalVar) -> Circuit:
    return _build(variables, ())


def _typed(kind) -> Circuit:
    return _declared(ClassicalVar("a", kind))


def _assigned(target: str, expr) -> Circuit:
    return _build((A, B), (ClassicalAssign(target, expr),))


def _constants(kind) -> Circuit:
    return _predicate(Binary("LT", Const(1, kind), Const(2, kind)))


@pytest.mark.parametrize(
    ("left", "right"),
    [
        pytest.param(
            _predicate(Binary("AND", M0, M1)), _predicate(Binary("OR", M0, M1)), id="operator"
        ),
        pytest.param(
            _predicate(Binary("LT", M0, M1)), _predicate(Binary("LT", M1, M0)), id="operand-order"
        ),
        pytest.param(
            _predicate(Binary("XOR", Binary("XOR", M0, M1), Var("f"))),
            _predicate(Binary("XOR", M0, Binary("XOR", M1, Var("f")))),
            id="nesting",
        ),
        pytest.param(
            _predicate(Binary("XOR", M0, M1)), _predicate(Not(Binary("XOR", M0, M1))), id="negation"
        ),
        pytest.param(
            _predicate(Binary("LT", Var("m"), Const(1, WORD))),
            _predicate(Binary("LT", Var("m"), Const(2, WORD))),
            id="constant-value",
        ),
        pytest.param(
            _constants(FixedType(8, 0, signed=False)), _constants(TimeType(8)), id="constant-types"
        ),
        pytest.param(
            _build((A, B), (_when(Binary("XOR", Var("a"), M0)),)),
            _build((A, B), (_when(Binary("XOR", Var("b"), M0)),)),
            id="referenced-name",
        ),
        pytest.param(
            _build((), (_when(Binary("XOR", M0, M1), (Gate(GateType.X, (0,)),)),)),
            _build((), (_when(Binary("XOR", M0, M1), (Gate(GateType.X, (1,)),)),)),
            id="body",
        ),
        pytest.param(_declared(A), _declared(B), id="variable-name"),
        pytest.param(_typed(BIT), _typed(TimeType(1)), id="variable-type-bit-time"),
        pytest.param(
            _typed(FixedType(4, 0, signed=False)),
            _typed(TimeType(4)),
            id="variable-type-fixed-time",
        ),
        pytest.param(_typed(FixedType(4, 0)), _typed(FixedType(5, 0)), id="fixed-width"),
        pytest.param(_typed(TimeType(4)), _typed(TimeType(5)), id="time-width"),
        pytest.param(_typed(FixedType(4, 0)), _typed(FixedType(4, 1)), id="fraction-bits"),
        pytest.param(
            _typed(FixedType(4, 0, signed=True)),
            _typed(FixedType(4, 0, signed=False)),
            id="signedness",
        ),
        pytest.param(_declared(A, B), _declared(B, A), id="declaration-order"),
        pytest.param(_declared(), _declared(A), id="unused-declaration"),
        pytest.param(_assigned("a", M0), _assigned("b", M0), id="assignment-target"),
        pytest.param(_assigned("a", M0), _assigned("a", M1), id="assignment-expression"),
    ],
)
def test_single_difference_changes_the_identity(left, right):
    # 电路都没有测量，也没有赋值到条件的边，所以只有编码本身能区分每一对。
    assert canonical_summary_hash(_summary(left)) != canonical_summary_hash(_summary(right))


@pytest.mark.parametrize(
    ("left", "right"),
    [
        pytest.param(
            _predicate(Binary("XOR", M0, Const(True, BIT))),
            _predicate(Binary("XOR", M0, Const(1, BIT))),
            id="boolean-constant",
        ),
        pytest.param(
            _typed(FixedType(4, 0, signed=1)),  # type: ignore[arg-type]
            _typed(FixedType(4, 0, signed=True)),
            id="integer-signedness",
        ),
    ],
)
def test_equal_nodes_share_an_identity(left, right):
    assert (left.gates, left.cvars) == (right.gates, right.cvars)
    assert canonical_summary_hash(_summary(left)) == canonical_summary_hash(_summary(right))


def test_boolean_constant_normalizes_to_an_integer_condition():
    """归一后的条件与整数常量的条件相等，所以身份与写出的文本也须相同。"""
    circuits = []
    for value in (True, 1):
        predicate = Binary("EQ", Var("f"), Const(value, BIT))
        circuits.append(_build((), (Measure(0, ClassicalBit(F, 0)), _when(predicate))))
    boolean, integer = circuits

    stored = boolean.gates[-1]
    assert (type(stored.value), stored.value) == (int, 1)
    assert boolean == integer
    assert compute_kernel_ref(boolean) == compute_kernel_ref(integer)
    assert parse_qasm3(to_qasm3(boolean)).circuit == boolean


def _constant_with_float_value() -> Const:
    """先合法构造，再绕过构造函数改常数值，使编码器收到非整数。"""
    constant = Const(1, BIT)
    object.__setattr__(constant, "value", 1.0)
    return constant


@pytest.mark.parametrize(
    ("expr", "message"),
    [
        pytest.param("m[0]", "Cannot encode str as a classical expression", id="expression"),
        pytest.param(Not("m[0]"), "Cannot encode str as a classical expression", id="nested"),
        pytest.param(
            _constant_with_float_value(), "cannot be interpreted as an integer", id="constant"
        ),
    ],
)
def test_unknown_expression_content_is_rejected(expr, message):
    with pytest.raises(TypeError, match=message):
        _encode_operation(ClassicalAssign("s", expr))


def test_unknown_variable_type_is_rejected():
    """先合法构造，再绕过构造函数改类型，使编码器收到未知类型。"""
    variable = ClassicalVar("a", BIT)
    object.__setattr__(variable, "type", "bit")
    with pytest.raises(TypeError, match="Cannot encode str as a classical type"):
        _summary(_declared(variable))


# ---- 无经典特性的电路：身份不变 ----

# 取自支持经典特性之前的实现对同一电路的输出。
EQUALITY_BYTES = (
    '{"annotation_count":6,"cartan_counts":{"K":3,"NONE":3},"classical_edges":['
    '{"edge_kind":"measurement_to_condition","source_handle":"m0","target":"cond2"},'
    '{"edge_kind":"measurement_to_condition","source_handle":"m0","target":"cond3"}],'
    '"condition_model":"REGISTER_ALU","cregs":[["c",2]],"equiv_level_counts":{"EXACT":6},'
    '"gate_coverage":{"covered":3,"total_gate_types":19},"measurement_handles":['
    '{"creg_index":1,"creg_name":"c","measurement_id":"m0","qubit_index":0,'
    '"source":"measure_node"}],"morphism_counts":{"CLASSICAL_CTRL":2,"MEASUREMENT":1,'
    '"PERMUTATION":1,"PHASE":1,"UNITARY":1},"num_qubits":2,"operations":['
    '["gate","H",[0],[]],["measure",0,"c",1],["conditional","c",1,[["RZ",[1],["0.5"]]],1],'
    '["conditional","c",2,[["X",[1],[]]]]],"status_label":"available",'
    '"summary_schema_version":"qaiji.semantic_summary.v0","unitary_segment_count":2}'
)


def _equality_circuit() -> Circuit:
    register = ClassicalRegister("c", 2)
    circuit = Circuit(2)
    circuit.add_register(register)
    circuit.h(0)
    circuit.add_measure(Measure(0, ClassicalBit(register, 1)))
    circuit.add_conditional(Conditional(register, 1, (Gate(GateType.RZ, (1,), (0.5,)),), 1))
    circuit.add_conditional(Conditional(register, 2, (Gate(GateType.X, (1,)),)))
    return circuit


def test_canonical_bytes_without_classical_features():
    assert _canonical(_summary(_equality_circuit())) == EQUALITY_BYTES


@pytest.mark.parametrize(
    ("factory", "expected"),
    [
        pytest.param(
            _equality_circuit,
            "sha256:312e8337a69f98a645f6c912b1794235ef32758464dba93f1a89c86160008fa7",
            id="equality-conditions",
        ),
        # 以下两个值与兼容性基线中的内核引用相同。
        pytest.param(
            bell_circuit,
            "sha256:afe9bc2fd0c5ae8b243a4a8615bbe457adde36c1753835884557bc2d31e043d1",
            id="bell",
        ),
        pytest.param(
            feedforward_circuit,
            "sha256:82687501ff4b7e29c24778be0577d11d4b1a6c194df2f9041158e4fa589eae2d",
            id="feedforward",
        ),
    ],
)
def test_kernel_ref_without_classical_features(factory, expected):
    assert compute_kernel_ref(factory()) == expected


def test_kernel_ref_covers_classical_features():
    expected = hashlib.sha256(_canonical(FULL_SUMMARY).encode()).hexdigest()
    reference = compute_kernel_ref(_full_circuit())
    assert reference == f"sha256:{expected}"
    assert compute_kernel_ref(_full_circuit(TimeType(17))) != reference
    # 只有一个未使用变量的类型不同。
    assert compute_kernel_ref(_typed(BIT)) != compute_kernel_ref(_typed(TimeType(1)))


# ---- 分类 ----


def test_assignment_annotation_and_position():
    assign = ClassicalAssign("a", M0)
    circuit = _build((A,), (Gate(GateType.H, (0,)), assign, _when(Not(Var("a"))), assign))
    annotations = annotate_circuit(circuit)
    assert [(note.gate_index, note.body_offset, note.morphism) for note in annotations] == [
        (0, None, MorphismType.UNITARY),
        (1, None, MorphismType.CLASSICAL_CTRL),
        (2, None, MorphismType.CLASSICAL_CTRL),
        (2, 0, MorphismType.PERMUTATION),
        (3, None, MorphismType.CLASSICAL_CTRL),
    ]
    assert annotations[1] == SemanticAnnotation(
        gate_index=1,
        morphism=MorphismType.CLASSICAL_CTRL,
        equiv_level=EquivLevel.EXACT,
        cartan=CartanRole.NONE,
    )


# ---- 数据流 ----


def _measure(register: ClassicalRegister, index: int) -> Measure:
    return Measure(0, ClassicalBit(register, index))


@pytest.mark.parametrize(
    ("operations", "expected"),
    [
        pytest.param(
            (_measure(M, 0), _measure(M, 1), _when(Binary("XOR", M1, Var("a")))),
            [("m1", "cond2", "measurement_to_condition")],
            id="direct-bit",
        ),
        pytest.param(
            (_measure(F, 0), _when(Not(Var("f")))),
            [("m0", "cond1", "measurement_to_condition")],
            id="one-bit-register",
        ),
        pytest.param(
            (
                _measure(M, 0),
                _measure(F, 0),
                _measure(M, 1),
                _when(Binary("LT", Var("m"), Const(2, WORD))),
            ),
            [
                ("m0", "cond3", "measurement_to_condition"),
                ("m2", "cond3", "measurement_to_condition"),
            ],
            id="two-bit-register",
        ),
        pytest.param(
            (
                _measure(M, 0),
                ClassicalAssign("a", M0),
                ClassicalAssign("b", Var("a")),
                _when(Not(Var("b"))),
            ),
            [
                ("m0", "assign1", "measurement_to_assignment"),
                ("assign1", "assign2", "assignment_to_assignment"),
                ("assign2", "cond3", "assignment_to_condition"),
            ],
            id="assignment-chain",
        ),
        pytest.param(
            (
                _measure(M, 0),
                ClassicalAssign("a", M0),
                _when(Not(Var("a"))),
                ClassicalAssign("a", Const(0, BIT)),
            ),
            [
                ("m0", "assign1", "measurement_to_assignment"),
                ("assign1", "cond2", "assignment_to_condition"),
            ],
            id="two-assignments-to-one-variable",
        ),
        pytest.param(
            (
                _measure(M, 0),
                ClassicalAssign("a", M0),
                ClassicalAssign("a", Const(0, BIT)),
                _when(Not(Var("a"))),
            ),
            [
                ("m0", "assign1", "measurement_to_assignment"),
                ("assign2", "cond3", "assignment_to_condition"),
            ],
            id="latest-assignment-before-a-condition",
        ),
        pytest.param(
            (
                _measure(M, 0),
                _measure(M, 1),
                ClassicalAssign("a", M0),
                _when(Not(Var("a"))),
                ClassicalAssign("a", M1),
                _when(Not(Var("a"))),
            ),
            [
                ("m0", "assign2", "measurement_to_assignment"),
                ("assign2", "cond3", "assignment_to_condition"),
                ("m1", "assign4", "measurement_to_assignment"),
                ("assign4", "cond5", "assignment_to_condition"),
            ],
            id="conditions-between-assignments",
        ),
        pytest.param(
            (ClassicalAssign("b", Var("a")), ClassicalAssign("a", Const(1, BIT))),
            [],
            id="assignment-reads-before-the-first-write",
        ),
        pytest.param(
            (_when(Not(Var("a"))), ClassicalAssign("a", Const(1, BIT))),
            [],
            id="condition-reads-before-the-first-write",
        ),
        pytest.param(
            (_measure(M, 0), *(ClassicalAssign("a", Binary("XOR", Var("a"), M0)),) * 3),
            [
                ("m0", "assign1", "measurement_to_assignment"),
                ("assign1", "assign2", "assignment_to_assignment"),
                ("m0", "assign2", "measurement_to_assignment"),
                ("assign2", "assign3", "assignment_to_assignment"),
                ("m0", "assign3", "measurement_to_assignment"),
            ],
            id="accumulation",
        ),
        pytest.param(
            (
                ClassicalAssign("a", Var("b")),
                ClassicalAssign("b", Var("a")),
                ClassicalAssign("a", Var("b")),
            ),
            [
                ("assign0", "assign1", "assignment_to_assignment"),
                ("assign1", "assign2", "assignment_to_assignment"),
            ],
            id="mutual-reads",
        ),
        # 测量边不判断先后，所以读取也连到后面的测量。
        pytest.param(
            (
                ClassicalAssign("a", M0),
                _when(Not(M0)),
                Conditional(M, 1, BODY, 0),
                _measure(M, 0),
            ),
            [
                ("m0", "assign0", "measurement_to_assignment"),
                ("m0", "cond1", "measurement_to_condition"),
                ("m0", "cond2", "measurement_to_condition"),
            ],
            id="later-measurement",
        ),
        pytest.param(
            (
                _measure(M, 0),
                ClassicalAssign("a", Const(0, BIT)),
                ClassicalAssign("b", Const(0, BIT)),
                _when(Binary("XOR", Var("b"), Binary("XOR", M0, Var("a")))),
            ),
            [
                ("assign2", "cond3", "assignment_to_condition"),
                ("m0", "cond3", "measurement_to_condition"),
                ("assign1", "cond3", "assignment_to_condition"),
            ],
            id="reference-order-across-kinds",
        ),
        pytest.param(
            (_measure(M, 0), _when(Binary("XOR", M0, Not(M0)))),
            [("m0", "cond1", "measurement_to_condition")],
            id="repeated-reference",
        ),
        pytest.param(
            (
                _measure(M, 0),
                _when(Binary("OR", M0, Binary("LT", Var("m"), Const(2, WORD)))),
            ),
            [("m0", "cond1", "measurement_to_condition")],
            id="bit-and-its-register",
        ),
        pytest.param(
            (_measure(F, 0), ClassicalAssign("a", M0), _when(Binary("XOR", M0, M1))),
            [],
            id="unrelated-measurement",
        ),
        pytest.param(
            (_measure(M, 0), ClassicalAssign("a", Binary("XOR", Var("a"), M0))),
            [("m0", "assign1", "measurement_to_assignment")],
            id="self-reference",
        ),
        pytest.param(
            (_measure(M, 0), _measure(M, 1), _when(Binary("XOR", M1, M0))),
            [
                ("m1", "cond2", "measurement_to_condition"),
                ("m0", "cond2", "measurement_to_condition"),
            ],
            id="reference-order",
        ),
        pytest.param(
            (
                _measure(M, 0),
                _measure(M, 1),
                Conditional(M, 1, BODY, 1),
                _when(Binary("XOR", M0, Var("a"))),
                Conditional(M, 2, BODY),
            ),
            [
                ("m1", "cond2", "measurement_to_condition"),
                ("m0", "cond3", "measurement_to_condition"),
                ("m0", "cond4", "measurement_to_condition"),
                ("m1", "cond4", "measurement_to_condition"),
            ],
            id="equality-and-predicate",
        ),
    ],
)
def test_classical_edges(operations, expected):
    edges = build_dataflow_summary(_build((A, B), operations))["classical_edges"]
    assert edges == tuple(ClassicalEdge(*edge) for edge in expected)


def test_variable_edges_grow_linearly():
    """每次赋值只读取前一次赋值的值，所以 50 次赋值恰有 49 条边。"""
    step = ClassicalAssign("a", Binary("XOR", Var("a"), Var("a")))
    edges = build_dataflow_summary(_build((A,), (step,) * 50))["classical_edges"]
    assert len(edges) == 49
    assert edges == tuple(
        ClassicalEdge(f"assign{i}", f"assign{i + 1}", "assignment_to_assignment") for i in range(49)
    )


def test_assignment_without_a_conditional_has_no_condition_model():
    dataflow = build_dataflow_summary(_build((A,), (_measure(M, 0), ClassicalAssign("a", M0))))
    assert dataflow["classical_edges"] == (
        ClassicalEdge("m0", "assign1", "measurement_to_assignment"),
    )
    assert dataflow["condition_model"] is None


def test_predicate_without_sources_has_a_condition_model():
    dataflow = build_dataflow_summary(_predicate(Binary("XOR", M0, M1)))
    assert (dataflow["classical_edges"], dataflow["condition_model"]) == ((), "REGISTER_ALU")


def test_dataflow_rejects_an_unknown_expression():
    circuit = Circuit(1)
    circuit.gates.append(ClassicalAssign("s", "m[0]"))
    with pytest.raises(TypeError, match="Cannot read references from str"):
        build_dataflow_summary(circuit)
