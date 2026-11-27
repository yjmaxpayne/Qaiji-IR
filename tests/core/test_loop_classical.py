# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""循环电路中的经典变量、经典赋值与谓词：逐迭代改名、归一与 JSON 版本。"""

import json

import pytest

from qaiji.codec import to_qasm3
from qaiji.core._codec import canonical_json
from qaiji.core.circuit import Gate, GateType
from qaiji.core.classical import (
    ClassicalAssign,
    ClassicalRegister,
    ClassicalVar,
    Conditional,
)
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, Var, evaluate
from qaiji.core.loop import (
    BoundedLoop,
    ClassicalAssignTemplate,
    ConditionalTemplate,
    GateTemplate,
    LoopedCircuit,
    LoopIndex,
    MeasureTemplate,
    SourceSpan,
)
from qaiji.exceptions import LoopedCircuitError, Qasm3UnsupportedConstructError

SPAN = SourceSpan(line=1, column=0, end_line=1, end_column=1)
X0 = GateTemplate(GateType.X, (0,))
WORD = FixedType(4, 0, signed=False)


def _loop(body, *, registers=(), cvars=(), stop=1) -> BoundedLoop:
    return BoundedLoop("i", 0, stop, registers, body, SPAN, cvars)


def _classical_container() -> LoopedCircuit:
    """顶层与循环体都含经典特性；谓词都不可归一，保留谓词形式。"""
    loop = _loop(
        (
            MeasureTemplate(LoopIndex(), "m", 1),
            ClassicalAssignTemplate("n", Binary("XOR", Var("m[1]"), Var("s"))),
            ConditionalTemplate(None, None, (X0,), predicate=Var("n")),
        ),
        registers=(ClassicalRegister("m", 2),),
        cvars=(ClassicalVar("n", BitType()),),
    )
    return LoopedCircuit(
        2,
        (ClassicalRegister("c", 2),),
        (
            ClassicalAssign("s", Var("c[0]")),
            Conditional(
                None,
                None,
                (Gate(GateType.X, (1,)),),
                predicate=Binary("AND", Var("s"), Var("c[1]")),
            ),
            loop,
        ),
        (ClassicalVar("s", BitType()),),
    )


# ---- 逐迭代改名 ----


def test_loop_local_names_are_renamed_per_iteration():
    """循环内变量与寄存器在表达式、赋值目标与谓词中都换成第 k 次迭代的展开名。"""
    expanded = _classical_container().expand().circuit

    assert [variable.name for variable in expanded.cvars] == ["s", "n__0", "n__1"]
    assigns = [node for node in expanded.gates if isinstance(node, ClassicalAssign)]
    assert assigns == [
        ClassicalAssign("s", Var("c[0]")),
        ClassicalAssign("n__0", Binary("XOR", Var("m__0[1]"), Var("s"))),
        ClassicalAssign("n__1", Binary("XOR", Var("m__1[1]"), Var("s"))),
    ]
    predicates = [node.predicate for node in expanded.gates if isinstance(node, Conditional)]
    assert predicates == [Binary("AND", Var("s"), Var("c[1]")), Var("n__0"), Var("n__1")]


def test_carried_variable_accumulates_across_iterations():
    """循环外声明的变量不改名，所以每次迭代读到上一次迭代写入的值。"""
    increment = ClassicalAssignTemplate("acc", Binary("ADD", Var("acc"), Const(1, WORD)))
    looped = LoopedCircuit(1, (), (_loop((increment,), stop=2),), (ClassicalVar("acc", WORD),))

    expanded = looped.expand().circuit

    env = {"acc": 0}
    types = {variable.name: variable.type for variable in expanded.cvars}
    for node in expanded.gates:
        assert isinstance(node, ClassicalAssign)
        env[node.target] = evaluate(node.expr, env, types)
    assert [variable.name for variable in expanded.cvars] == ["acc"]
    assert env == {"acc": 3}


def test_expansion_records_assignment_provenance():
    provenance = _classical_container().expand().provenance

    regions = [(item.region_id, item.iteration) for item in provenance]
    assert regions == [
        (None, None),
        ("if:1", None),
        ("loop:2", 0),
        ("loop:2", 0),
        ("loop:2/if:2", 0),
        ("loop:2", 1),
        ("loop:2", 1),
        ("loop:2/if:2", 1),
    ]


def test_loop_variable_with_a_top_level_name_is_rejected():
    loop = _loop((), cvars=(ClassicalVar("s", BitType()),))
    looped = LoopedCircuit(1, (), (loop,), (ClassicalVar("s", BitType()),))

    with pytest.raises(LoopedCircuitError, match="top-level"):
        looped.expand()


def test_expanded_variable_name_that_is_taken_is_rejected():
    loop = _loop((), cvars=(ClassicalVar("n", BitType()),))
    looped = LoopedCircuit(1, (), (loop,), (ClassicalVar("n__1", BitType()),))

    with pytest.raises(LoopedCircuitError, match="'n__1' is already declared"):
        looped.expand()


# ---- 归一：一种条件只有一种编码 ----


def test_normalizable_top_level_predicate_is_stored_in_equality_form():
    register = ClassicalRegister("c", 2)
    body = (Gate(GateType.X, (0,)),)
    predicate = Binary("EQ", Var("c"), Const(2, FixedType(2, 0, signed=False)))

    looped = LoopedCircuit(1, (register,), (Conditional(None, None, body, predicate=predicate),))

    assert looped.operations == (Conditional(register, 2, body),)
    assert json.loads(looped.to_json())["schema"] == "qaiji.looped_circuit/0.1"


def test_normalizable_loop_predicate_is_stored_in_equality_form():
    template = ConditionalTemplate(None, None, (X0,), predicate=Var("m[1]"))
    loop = _loop((template,), registers=(ClassicalRegister("m", 2),))

    looped = LoopedCircuit(1, (), (loop,))

    (stored,) = looped.operations
    assert isinstance(stored, BoundedLoop)
    assert stored.body == (ConditionalTemplate("m", 1, (X0,), 1),)
    assert json.loads(looped.to_json())["schema"] == "qaiji.looped_circuit/0.1"


def test_0_2_document_with_only_a_normalizable_predicate_is_rejected():
    """0.2 文档中可归一的谓词解码后没有经典特性，所以它不是第二种编码。"""
    document = {
        "schema": "qaiji.looped_circuit/0.2",
        "num_qubits": 1,
        "cregs": [{"name": "c", "size": 1}],
        "cvars": [],
        "operations": [
            {
                "kind": "if",
                "register": None,
                "value": None,
                "bit": None,
                "predicate": {"kind": "var", "name": "c"},
                "body": [{"kind": "gate", "gate_type": "X", "qubits": [0], "params": []}],
            }
        ],
    }

    with pytest.raises(LoopedCircuitError, match="has no classical features"):
        LoopedCircuit.from_json(canonical_json(document))


# ---- JSON 版本 ----


def test_container_without_classical_features_keeps_0_1_bytes():
    looped = LoopedCircuit(
        1,
        (ClassicalRegister("c", 1),),
        (
            Gate(GateType.X, (0,)),
            _loop(
                (MeasureTemplate(0, "m", 0), ConditionalTemplate("m", 1, (X0,))),
                registers=(ClassicalRegister("m", 1),),
            ),
        ),
    )

    expected = (
        b'{"cregs":[{"name":"c","size":1}],"num_qubits":1,"operations":['
        b'{"gate_type":"X","kind":"gate","params":[],"qubits":[0]},'
        b'{"body":[{"bit":0,"kind":"measure","qubit":0,"register":"m"},'
        b'{"bit":null,"body":[{"gate_type":"X","kind":"gate","params":[],"qubits":[0]}],'
        b'"kind":"if","register":"m","value":1}],'
        b'"kind":"loop","registers":[{"name":"m","size":1}],'
        b'"span":{"column":0,"end_column":1,"end_line":1,"line":1},'
        b'"start":0,"stop":1,"variable":"i"}],"schema":"qaiji.looped_circuit/0.1"}'
    )
    assert looped.to_json() == expected


def test_classical_container_round_trips_under_0_2():
    looped = _classical_container()

    data = looped.to_json()

    tree = json.loads(data)
    assert tree["schema"] == "qaiji.looped_circuit/0.2"
    assert tree["cvars"] == [{"name": "s", "type": {"kind": "bit"}}]
    assert tree["operations"][0] == {
        "kind": "assign",
        "target": "s",
        "expr": {"kind": "var", "name": "c[0]"},
    }
    assert LoopedCircuit.from_json(data) == looped
    assert LoopedCircuit.from_json(data).to_json() == data


def test_0_2_document_without_classical_features_is_rejected():
    document = {
        "schema": "qaiji.looped_circuit/0.2",
        "num_qubits": 1,
        "cregs": [],
        "cvars": [],
        "operations": [{"kind": "gate", "gate_type": "X", "qubits": [0], "params": []}],
    }

    with pytest.raises(LoopedCircuitError, match="has no classical features"):
        LoopedCircuit.from_json(canonical_json(document))


def test_0_1_document_with_a_classical_key_is_rejected():
    tree = json.loads(_classical_container().to_json())
    tree["schema"] = "qaiji.looped_circuit/0.1"

    with pytest.raises(LoopedCircuitError, match="unknown"):
        LoopedCircuit.from_json(canonical_json(tree))


# ---- OpenQASM 写出 ----


@pytest.mark.parametrize(
    ("template", "message"),
    [
        (ClassicalAssignTemplate("n", Var("m[0]")), "Classical assignments in loop bodies"),
        (
            ConditionalTemplate(None, None, (X0,), predicate=Binary("XOR", Var("m[0]"), Var("n"))),
            "Predicate conditionals in loop bodies",
        ),
    ],
)
def test_qasm3_writer_rejects_classical_loop_templates(template, message):
    loop = _loop(
        (template,),
        registers=(ClassicalRegister("m", 1),),
        cvars=(ClassicalVar("n", BitType()),),
    )

    with pytest.raises(Qasm3UnsupportedConstructError, match=message):
        to_qasm3(LoopedCircuit(1, (), (loop,)))
