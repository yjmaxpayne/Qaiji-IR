# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""L3 经典变量、经典赋值与条件谓词：二选一、类型检查、归一化与消费方边界。"""

import pytest

from qaiji import Qasm3UnsupportedConstructError
from qaiji.codec import to_qasm3
from qaiji.core import (
    Circuit,
    ClassicalAssign,
    ClassicalBit,
    ClassicalRegister,
    ClassicalVar,
    Conditional,
    Gate,
    GateType,
    LoopedCircuit,
    Measure,
)
from qaiji.core.classical_expr import (
    Binary,
    BitType,
    ClassicalTypeError,
    Const,
    FixedType,
    Not,
    Var,
)
from qaiji.core.native import OperationSpec, QubitResource, ScheduleConfig, lower_to_native
from qaiji.core.program import compute_kernel_ref
from qaiji.core.semantics import (
    EquivLevel,
    annotate_circuit,
    build_dataflow_summary,
    build_semantic_summary,
    check_preservation,
)
from qaiji.core.semantics.summary import _encode_operation

BODY = (Gate(GateType.X, (0,)),)
WORD = FixedType(2, 0, signed=False)


def _circuit() -> Circuit:
    """含 2 位寄存器 ``c``、1 位寄存器 ``f`` 与比特变量 ``s`` 的电路。"""
    circuit = Circuit(1)
    circuit.add_register(ClassicalRegister("c", 2))
    circuit.add_register(ClassicalRegister("f", 1))
    circuit.add_classical_var(ClassicalVar("s", BitType()))
    return circuit


def _predicate_conditional(predicate) -> Conditional:
    return Conditional(None, None, BODY, predicate=predicate)


# ---- 节点构造 ----


def test_classical_var_keeps_name_and_type():
    variable = ClassicalVar("acc", WORD)
    assert (variable.name, variable.type) == ("acc", WORD)


@pytest.mark.parametrize("name", ["", "c[0]", "1x"])
def test_classical_var_rejects_a_non_identifier_name(name):
    with pytest.raises(ValueError, match="identifier"):
        ClassicalVar(name, BitType())


@pytest.mark.parametrize(
    ("name", "kind", "message"),
    [
        pytest.param(5, BitType(), "name must be a str, got int", id="name"),
        pytest.param("s", "bit", "type must be a classical type, got str", id="type"),
    ],
)
def test_classical_var_rejects_a_field_of_a_wrong_type(name, kind, message):
    with pytest.raises(TypeError, match=message):
        ClassicalVar(name, kind)


def test_classical_var_accepts_a_str_subclass_name():
    name = type("Name", (str,), {})("s")
    assert ClassicalVar(name, BitType()).name is name


def test_qasm3_writer_rejects_an_unused_variable():
    with pytest.raises(Qasm3UnsupportedConstructError) as raised:
        to_qasm3(_circuit())
    assert str(raised.value) == (
        "Classical variable 's' has no assignment and is not serializable to OpenQASM"
    )


def test_assign_keeps_target_and_expression():
    assign = ClassicalAssign("s", Var("c[0]"))
    assert (assign.target, assign.expr) == ("s", Var("c[0]"))


def test_positional_conditional_has_no_predicate():
    register = ClassicalRegister("c", 2)
    conditional = Conditional(register, 1, BODY, 0)
    assert conditional.predicate is None
    assert (conditional.register, conditional.value, conditional.bit_index) == (register, 1, 0)


def test_conditional_accepts_a_predicate_alone():
    predicate = Binary("XOR", Var("c[0]"), Var("c[1]"))
    conditional = _predicate_conditional(predicate)
    assert conditional.predicate == predicate
    assert (conditional.register, conditional.value, conditional.bit_index) == (None, None, None)


@pytest.mark.parametrize(
    "fields",
    [
        {"register": ClassicalRegister("c", 2), "value": None, "bit_index": None},
        {"register": None, "value": 1, "bit_index": None},
        {"register": None, "value": None, "bit_index": 0},
    ],
    ids=["register", "value", "bit_index"],
)
def test_conditional_rejects_a_predicate_with_an_equality_form(fields):
    with pytest.raises(ValueError, match="either a predicate or"):
        Conditional(body=BODY, predicate=Var("c[0]"), **fields)


def test_conditional_rejects_a_missing_condition():
    with pytest.raises(ValueError, match="needs a register and a value"):
        Conditional(None, None, BODY)


# ---- 电路内的变量声明 ----


@pytest.mark.parametrize("order", ["register_first", "var_first", "duplicate_var"])
def test_classical_var_name_must_not_clash(order):
    circuit = Circuit(1)
    if order == "register_first":
        circuit.add_register(ClassicalRegister("c", 2))
        with pytest.raises(ValueError, match="already declared"):
            circuit.add_classical_var(ClassicalVar("c", BitType()))
    elif order == "var_first":
        circuit.add_classical_var(ClassicalVar("c", BitType()))
        with pytest.raises(ValueError, match="already declared"):
            circuit.add_register(ClassicalRegister("c", 2))
    else:
        circuit.add_classical_var(ClassicalVar("c", BitType()))
        with pytest.raises(ValueError, match="already declared"):
            circuit.add_classical_var(ClassicalVar("c", WORD))


def test_copy_keeps_classical_vars_independent():
    circuit = _circuit()
    copied = circuit.copy()
    copied.add_classical_var(ClassicalVar("t", BitType()))
    assert circuit.cvars == [ClassicalVar("s", BitType())]
    assert copied.cvars == [ClassicalVar("s", BitType()), ClassicalVar("t", BitType())]


# ---- 谓词的类型检查 ----


def test_non_bit_predicate_is_rejected():
    circuit = _circuit()
    with pytest.raises(ClassicalTypeError, match="BitType"):
        circuit.add_conditional(_predicate_conditional(Var("c")))
    assert circuit.gates == []


def test_unknown_predicate_name_is_rejected():
    circuit = _circuit()
    with pytest.raises(ClassicalTypeError, match="'d\\[0\\]'"):
        circuit.add_conditional(_predicate_conditional(Var("d[0]")))


def test_predicate_on_an_out_of_range_bit_is_rejected():
    circuit = _circuit()
    with pytest.raises(ClassicalTypeError, match="'c\\[2\\]'"):
        circuit.add_conditional(_predicate_conditional(Var("c[2]")))


# ---- 归一化 ----


@pytest.mark.parametrize(
    ("predicate", "register", "value", "bit_index"),
    [
        (Binary("EQ", Var("c"), Const(2, WORD)), "c", 2, None),
        (Binary("EQ", Const(3, WORD), Var("c")), "c", 3, None),
        (Binary("EQ", Var("c[1]"), Const(0, BitType())), "c", 0, 1),
        (Var("c[1]"), "c", 1, 1),
        (Var("f"), "f", 1, None),
    ],
    ids=["var_eq_const", "const_eq_var", "bit_eq_const", "bare_bit", "one_bit_register"],
)
def test_equality_predicates_share_one_encoding(predicate, register, value, bit_index):
    by_predicate, by_equality = _circuit(), _circuit()
    target = next(r for r in by_equality.cregs if r.name == register)
    by_predicate.add_conditional(_predicate_conditional(predicate))
    by_equality.add_conditional(Conditional(target, value, BODY, bit_index))

    stored = by_predicate.gates[-1]
    assert stored.predicate is None
    assert stored == by_equality.gates[-1]
    assert by_predicate == by_equality
    assert compute_kernel_ref(by_predicate) == compute_kernel_ref(by_equality)


def test_canonicalize_normalizes_a_bypassed_equality_predicate():
    circuit, expected = _circuit(), _circuit()
    circuit.gates.append(_predicate_conditional(Binary("EQ", Var("c"), Const(2, WORD))))
    expected.add_conditional(Conditional(expected.cregs[0], 2, BODY))

    canonical = circuit.canonicalize()
    assert canonical.gates[-1].predicate is None
    assert canonical == expected


@pytest.mark.parametrize(
    "predicate",
    [
        Binary("XOR", Var("c[0]"), Var("c[1]")),
        Not(Var("c[0]")),
        Binary("NE", Var("c"), Const(2, WORD)),
        Binary("EQ", Var("s"), Const(1, BitType())),
        Var("s"),
    ],
    ids=["xor", "not", "ne", "var_eq_const", "bare_var"],
)
def test_other_predicates_keep_the_predicate_form(predicate):
    circuit = _circuit()
    circuit.add_conditional(_predicate_conditional(predicate))
    stored = circuit.gates[-1]
    assert (stored.register, stored.value, stored.predicate) == (None, None, predicate)
    canonical = circuit.canonicalize()
    assert canonical.gates[-1].predicate == predicate
    assert canonical.cvars == circuit.cvars


def test_circuits_differing_only_in_predicate_are_not_equal():
    left, right = _circuit(), _circuit()
    left.add_conditional(_predicate_conditional(Binary("XOR", Var("c[0]"), Var("c[1]"))))
    right.add_conditional(_predicate_conditional(Binary("OR", Var("c[0]"), Var("c[1]"))))
    assert left != right


def test_circuits_differing_only_in_classical_vars_are_not_equal():
    left, right = _circuit(), _circuit()
    right.add_classical_var(ClassicalVar("t", BitType()))
    assert left != right


# ---- 经典赋值 ----


def test_assign_with_a_matching_type_is_stored_and_survives_canonicalize():
    circuit = _circuit()
    assign = ClassicalAssign("s", Binary("XOR", Var("c[0]"), Var("c[1]")))
    circuit.add_classical_assign(assign)
    assert circuit.gates == [assign]
    assert circuit.canonicalize() == circuit


def test_assign_rejects_a_type_mismatch():
    circuit = _circuit()
    with pytest.raises(ClassicalTypeError, match="'s'"):
        circuit.add_classical_assign(ClassicalAssign("s", Var("c")))
    assert circuit.gates == []


def test_assign_rejects_an_undeclared_target():
    circuit = _circuit()
    with pytest.raises(ValueError, match="'t' is not a declared classical variable"):
        circuit.add_classical_assign(ClassicalAssign("t", Var("c[0]")))


def test_assign_rejects_a_register_as_target():
    circuit = _circuit()
    with pytest.raises(ValueError, match="'f' is not a declared classical variable"):
        circuit.add_classical_assign(ClassicalAssign("f", Var("c[0]")))


# ---- 谓词与赋值的消费方 ----


def _xor_circuit() -> Circuit:
    circuit = _circuit()
    circuit.add_conditional(_predicate_conditional(Binary("XOR", Var("c[0]"), Var("c[1]"))))
    return circuit


def test_qasm3_writer_rejects_a_predicate():
    # 异或谓词可以写出；不等比较不在比特表达式之内，所以仍被拒收。
    circuit = _circuit()
    circuit.add_classical_assign(ClassicalAssign("s", Var("c[0]")))
    circuit.add_conditional(_predicate_conditional(Binary("NE", Var("c[0]"), Var("c[1]"))))
    with pytest.raises(Qasm3UnsupportedConstructError) as raised:
        to_qasm3(circuit)
    assert str(raised.value) == "Classical operator 'NE' is not serializable to OpenQASM"


def test_loop_encoding_keeps_a_predicate():
    predicate = Binary("XOR", Var("c[0]"), Var("c[1]"))
    looped = LoopedCircuit(1, (ClassicalRegister("c", 2),), (_predicate_conditional(predicate),))
    assert LoopedCircuit.from_json(looped.to_json()) == looped


def test_native_lowering_keeps_a_predicate():
    circuit = _circuit()
    for index in range(2):
        circuit.add_measure(Measure(0, ClassicalBit(circuit.cregs[0], index)))
    predicate = Binary("XOR", Var("c[0]"), Var("c[1]"))
    circuit.add_conditional(_predicate_conditional(predicate))
    durations = {"I": 0, "Z": 0, "RZ": 0, "RX90": 40, "MEASURE": 1000}
    config = ScheduleConfig(
        qubit_resources=(QubitResource(qubit=0, resource="q0"),),
        operation_specs=tuple(
            OperationSpec(
                kind=kind,
                qubits=(0,),
                duration_ns=duration,
                resources=("q0",),
                result_latency_ns=5 if kind == "MEASURE" else 0,
            )
            for kind, duration in durations.items()
        ),
        cz_couplings=(),
    )
    lowered = lower_to_native(circuit, config)
    (condition,) = lowered.conditions
    assert lowered.schema_version == "qaiji.native_schedule.v1"
    assert condition.predicate == predicate
    assert condition.register_name is None
    assert condition.width is None
    assert condition.value is None
    assert condition.bit_index is None
    assert [(r.bit_index, r.event_id) for r in condition.reads] == [(0, "m0"), (1, "m1")]
    # 两次测量在 1000 与 2000 ns 结束，结果各再延迟 5 ns。
    assert condition.start_ns == 2005


def _assign_circuit() -> Circuit:
    circuit = _circuit()
    circuit.add_classical_assign(ClassicalAssign("s", Var("c[0]")))
    return circuit


def test_qasm3_writer_rejects_an_assignment():
    # 比特赋值可以写出；加法不在比特表达式之内，所以仍被拒收。
    circuit = _circuit()
    circuit.add_classical_assign(ClassicalAssign("s", Binary("ADD", Var("c[0]"), Var("c[1]"))))
    with pytest.raises(Qasm3UnsupportedConstructError) as raised:
        to_qasm3(circuit)
    assert str(raised.value) == "Classical operator 'ADD' is not serializable to OpenQASM"


def test_semantic_classification_labels_an_assignment():
    (annotation,) = annotate_circuit(_assign_circuit())
    assert annotation.gate_index == 0
    assert annotation.morphism.value == "CLASSICAL_CTRL"


def test_dataflow_summary_accepts_a_predicate():
    # 电路内没有测量：只按边判断有无条件的写法会漏掉条件模型。
    summary = build_dataflow_summary(_xor_circuit())
    assert summary["classical_edges"] == ()
    assert summary["condition_model"] == "REGISTER_ALU"


def test_semantic_summary_encodes_an_assignment():
    summary = build_semantic_summary(circuit=_assign_circuit(), annotations=())
    assert summary["operations"] == [["assign", "s", ["var", "c[0]"]]]


def test_operation_encoding_encodes_a_predicate():
    assert _encode_operation(_xor_circuit().gates[-1]) == [
        "conditional_predicate",
        ["binary", "XOR", ["var", "c[0]"], ["var", "c[1]"]],
        [["X", [0], []]],
    ]


def test_preservation_compares_predicates():
    # 两侧谓词不同而等值字段都为 None：只比较等值字段的判定会误判为保持。
    other = _circuit()
    other.add_conditional(_predicate_conditional(Binary("AND", Var("c[0]"), Var("c[1]"))))
    different = check_preservation(_xor_circuit(), other)
    assert (different.status, different.failed_gate_indices) == ("unsupported", (0,))
    same = check_preservation(_xor_circuit(), _xor_circuit())
    assert (same.status, same.equiv_level) == ("passed", EquivLevel.EXACT)
