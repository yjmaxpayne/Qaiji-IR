# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""循环电路中的经典变量、经典赋值与谓词：逐迭代改名、归一与 JSON 版本。"""

import json
import re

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
from qaiji.core.classical_expr import (
    Binary,
    BitType,
    Const,
    FixedType,
    Not,
    TimeType,
    Var,
    evaluate,
)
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


BIT = BitType()
S, T = ClassicalVar("s", BIT), ClassicalVar("t", BIT)
ONE_BIT = ClassicalRegister("m", 1)
GATE_TREE = {"kind": "gate", "gate_type": "X", "qubits": [0], "params": []}


def _when(predicate) -> ConditionalTemplate:
    return ConditionalTemplate(None, None, (X0,), predicate=predicate)


def _document(**changes) -> bytes:
    """手写的 0.2 文档：一个顶层变量 ``s``，其余字段由参数替换。"""
    tree = {
        "schema": "qaiji.looped_circuit/0.2",
        "num_qubits": 1,
        "cregs": [],
        "cvars": [{"name": "s", "type": {"kind": "bit"}}],
        "operations": [],
    }
    return canonical_json({**tree, **changes})


@pytest.mark.parametrize(
    "looped",
    [
        pytest.param(LoopedCircuit(1, (), (), (S,)), id="top-level-variable"),
        pytest.param(LoopedCircuit(1, (), (_loop((), cvars=(S,)),)), id="loop-variable"),
        pytest.param(
            LoopedCircuit(
                1,
                (),
                (
                    _loop(
                        (_when(Binary("XOR", Var("m[0]"), Var("m[1]"))),),
                        registers=(ClassicalRegister("m", 2),),
                    ),
                ),
            ),
            id="loop-predicate",
        ),
    ],
)
def test_each_classical_feature_alone_selects_0_2(looped):
    """每种特性单独出现时都须写 0.2，否则该特性会从文档中丢失。"""
    data = looped.to_json()

    assert json.loads(data)["schema"] == "qaiji.looped_circuit/0.2"
    assert LoopedCircuit.from_json(data) == looped


def test_time_variable_round_trips():
    data = _document(cvars=[{"name": "w", "type": {"kind": "time", "width": 24}}])

    looped = LoopedCircuit.from_json(data)

    assert looped.cvars == (ClassicalVar("w", TimeType(24)),)
    assert looped.to_json() == data


@pytest.mark.parametrize(
    ("value", "kind", "message"),
    [
        (True, {"kind": "bit"}, "const value must be int"),
        (
            1,
            {"kind": "fixed", "width": "4", "frac_bits": 0, "signed": False},
            "fixed width must be int",
        ),
        (
            1,
            {"kind": "fixed", "width": 4, "frac_bits": 0, "signed": 1},
            "fixed signed must be bool",
        ),
    ],
    ids=["boolean-value", "text-width", "integer-signed"],
)
def test_scalar_fields_of_a_wrong_type_are_rejected(value, kind, message):
    """解码器检查 JSON 的字段类型，不依赖构造函数的整数规则。"""
    constant = {"kind": "const", "value": value, "type": kind}
    data = _document(operations=[{"kind": "assign", "target": "s", "expr": constant}])

    with pytest.raises(LoopedCircuitError, match=message):
        LoopedCircuit.from_json(data)


@pytest.mark.parametrize("place", ["top-level", "loop"])
def test_document_changed_by_normalization_is_rejected(place):
    """可归一的谓词只能写成等值形式。文档含其他经典特性时也是如此。"""
    condition = {
        "kind": "if",
        "register": None,
        "value": None,
        "bit": None,
        "predicate": {"kind": "var", "name": "c"},
        "body": [GATE_TREE],
    }
    loop = {
        "kind": "loop",
        "variable": "i",
        "start": 0,
        "stop": 1,
        "registers": [],
        "cvars": [],
        "body": [condition],
        "span": {"line": 1, "column": 0, "end_line": 1, "end_column": 1},
    }
    operation = condition if place == "top-level" else loop
    data = _document(cregs=[{"name": "c", "size": 1}], operations=[operation])

    with pytest.raises(LoopedCircuitError, match="normalization changes"):
        LoopedCircuit.from_json(data)


# ---- 编码器只写出解码器接受的 0.2 文档 ----


def _xor_chain(operators: int):
    """左嵌套的 XOR 链；每个运算符使 JSON 多一层。"""
    expr = Var("s")
    for _ in range(operators):
        expr = Binary("XOR", expr, Var("s"))
    return expr


@pytest.mark.parametrize(
    ("build", "deepest"),
    [
        # 解析器接受 32 层。根、operations、assign 占 3 层，最深的变量占 1 层。
        pytest.param(lambda expr: ClassicalAssign("s", expr), 28, id="assignment"),
        # 根、operations、loop、body、if 占 5 层，最深的变量占 1 层。
        pytest.param(lambda expr: _loop((_when(expr),)), 26, id="loop-predicate"),
    ],
)
def test_expression_depth_limit_of_the_encoder(build, deepest):
    accepted = LoopedCircuit(1, (), (build(_xor_chain(deepest)),), (S,))
    rejected = LoopedCircuit(1, (), (build(_xor_chain(deepest + 1)),), (S,))

    assert LoopedCircuit.from_json(accepted.to_json()) == accepted
    with pytest.raises(LoopedCircuitError, match="DEPTH"):
        rejected.to_json()


def _equality(value, size: int) -> tuple[ClassicalRegister, Conditional]:
    register = ClassicalRegister("c", size)
    return register, Conditional(register, value, (Gate(GateType.X, (0,)),))


@pytest.mark.parametrize(
    ("build", "message"),
    [
        pytest.param(
            lambda: ClassicalAssign("s", Const(2**63, FixedType(64, 0, signed=False))),
            "INTEGER",
            id="unsigned-64-bit",
        ),
        pytest.param(
            lambda: ClassicalAssign("s", Const(10**5000, FixedType(20000, 0))),
            "cannot be encoded",
            id="many-digits",
        ),
        pytest.param(
            lambda: ClassicalAssign("s", _xor_chain(5000)), "cannot be encoded", id="very-deep"
        ),
        pytest.param(
            lambda: _equality(True, 1)[1], "value must be an integer", id="boolean-equality"
        ),
    ],
)
def test_content_the_decoder_rejects_is_not_encoded(build, message):
    looped = LoopedCircuit(1, (ClassicalRegister("c", 1),), (build(),), (S,))

    with pytest.raises(LoopedCircuitError, match=message):
        looped.to_json()


@pytest.mark.parametrize(
    ("value", "size", "encoded"),
    [(True, 1, b'"value":true'), (2**63, 64, b'"value":9223372036854775808')],
    ids=["boolean", "unsigned-64-bit"],
)
def test_0_1_encoding_of_an_equality_value_is_unchanged(value, size, encoded):
    """0.1 的字节不变，所以这两种值仍写出解码器拒收的文档。"""
    register, conditional = _equality(value, size)

    data = LoopedCircuit(1, (register,), (conditional,)).to_json()

    assert data == (
        b'{"cregs":[{"name":"c","size":%d}],"num_qubits":1,"operations":[{"bit":null,'
        b'"body":[{"gate_type":"X","kind":"gate","params":[],"qubits":[0]}],'
        b'"kind":"if","register":{"name":"c","size":%d},%s}],'
        b'"schema":"qaiji.looped_circuit/0.1"}' % (size, size, encoded)
    )
    with pytest.raises(LoopedCircuitError):
        LoopedCircuit.from_json(data)


# ---- 名字与作用域 ----


@pytest.mark.parametrize("stop", [-1, 1])
def test_loop_register_with_a_top_level_variable_name_is_rejected(stop):
    """循环寄存器不得遮挡顶层变量，0 次迭代时也是如此。"""
    body = (ClassicalAssignTemplate("t", Var("m")),)
    loop = _loop(body, registers=(ONE_BIT,), stop=stop)
    looped = LoopedCircuit(1, (), (loop,), (ClassicalVar("m", BIT), T))

    with pytest.raises(LoopedCircuitError, match=r"Loop register 'm' .*top-level"):
        looped.expand()


@pytest.mark.parametrize(
    ("variables", "name", "message"),
    [
        pytest.param((ClassicalVar("m", BIT), T), "m", "'m' is already declared", id="duplicate"),
        pytest.param((T,), "absent", "absent", id="undeclared"),
        pytest.param((T,), "m__1", "m__1", id="expanded-name"),
    ],
)
def test_invalid_loop_predicate_scope_is_a_container_error(variables, name, message):
    loop = _loop((_when(Binary("XOR", Var(name), Var("t"))),), registers=(ONE_BIT,))

    with pytest.raises(LoopedCircuitError, match=message):
        LoopedCircuit(1, (), (loop,), variables)


N = ClassicalVar("n", BIT)


@pytest.mark.parametrize(
    ("operations", "name"),
    [
        pytest.param(
            (_loop((ClassicalAssignTemplate("t", Var("m__1[0]")),), registers=(ONE_BIT,)),),
            "m__1[0]",
            id="other-iteration",
        ),
        pytest.param(
            (
                _loop(
                    (
                        ClassicalAssignTemplate(
                            "t", Binary("XOR", Var("m"), Binary("AND", Var("t"), Var("m__1")))
                        ),
                    ),
                    registers=(ONE_BIT,),
                ),
            ),
            "m__1",
            id="nested-right-operand",
        ),
        pytest.param(
            (
                _loop(
                    (ClassicalAssignTemplate("t", Not(Binary("XOR", Var("m__0"), Var("t")))),),
                    registers=(ONE_BIT,),
                ),
            ),
            "m__0",
            id="nested-left-operand-under-not",
        ),
        pytest.param(
            (ClassicalAssign("t", Var("n__1")), _loop((), cvars=(N,))),
            "n__1",
            id="top-level-read",
        ),
        pytest.param(
            (_loop((), cvars=(N,)), ClassicalAssign("n__0", Const(1, BIT))),
            "n__0",
            id="top-level-write",
        ),
        pytest.param(
            (
                _loop((), cvars=(N,)),
                _loop((ClassicalAssignTemplate("n__0", Const(1, BIT)),)),
            ),
            "n__0",
            id="write-to-another-loop",
        ),
        pytest.param(
            (
                _loop((), cvars=(N,)),
                _loop((ClassicalAssignTemplate("t", Var("n__0")),)),
            ),
            "n__0",
            id="read-from-another-loop",
        ),
        pytest.param(
            (
                _loop((), cvars=(N,)),
                _loop((ClassicalAssignTemplate("t", Var("n__0")),), stop=-1),
            ),
            "n__0",
            id="no-iterations",
        ),
    ],
)
def test_assignment_outside_its_scope_is_rejected(operations, name):
    """展开名只由展开过程产生；赋值不得按展开名读写其他迭代或其他循环的数据。"""
    looped = LoopedCircuit(1, (), operations, (T,))

    with pytest.raises(LoopedCircuitError, match=f"{re.escape(repr(name))}.*scope"):
        looped.expand()


def test_similar_names_in_their_own_scopes_still_expand():
    """形如展开名的顶层名字仍可用；顶层等值条件仍可引用展开寄存器。"""
    expanded_register = ClassicalRegister("m__0", 2)
    condition = Conditional(expanded_register, 1, (Gate(GateType.X, (0,)),))
    first = _loop(
        (
            ClassicalAssignTemplate("n", Binary("XOR", Var("m[1]"), Var("n__7"))),
            ClassicalAssignTemplate("n__7", Binary("AND", Var("n"), Var("m__x[0]"))),
        ),
        registers=(ClassicalRegister("m", 2),),
        cvars=(N,),
    )
    second = _loop((ClassicalAssignTemplate("p", Var("n__7")),), cvars=(ClassicalVar("p", BIT),))
    looped = LoopedCircuit(
        1,
        (ClassicalRegister("m__x", 1),),
        (first, condition, second, ClassicalAssign("n__7", Var("m__x"))),
        (ClassicalVar("n__7", BIT),),
    )

    assert looped.expand().circuit.gates == [
        ClassicalAssign("n__0", Binary("XOR", Var("m__0[1]"), Var("n__7"))),
        ClassicalAssign("n__7", Binary("AND", Var("n__0"), Var("m__x[0]"))),
        ClassicalAssign("n__1", Binary("XOR", Var("m__1[1]"), Var("n__7"))),
        ClassicalAssign("n__7", Binary("AND", Var("n__1"), Var("m__x[0]"))),
        condition,
        ClassicalAssign("p__0", Var("n__7")),
        ClassicalAssign("p__1", Var("n__7")),
        ClassicalAssign("n__7", Var("m__x")),
    ]


def test_negated_loop_names_are_renamed():
    body = (ClassicalAssignTemplate("t", Not(Var("m[0]"))),)
    looped = LoopedCircuit(1, (), (_loop(body, registers=(ONE_BIT,)),), (T,))

    assert looped.expand().circuit.gates == [
        ClassicalAssign("t", Not(Var("m__0[0]"))),
        ClassicalAssign("t", Not(Var("m__1[0]"))),
    ]


def test_expanded_variable_name_of_another_loop_variable_is_rejected():
    """``a`` 的第 1 次迭代名与循环变量 ``a__1`` 的声明名相同。"""
    loop = _loop((), cvars=(ClassicalVar("a", BIT), ClassicalVar("a__1", BIT)))

    with pytest.raises(LoopedCircuitError, match="'a__1' is already declared"):
        LoopedCircuit(1, (), (loop,)).expand()


@pytest.mark.parametrize(
    ("body", "cvars"),
    [
        pytest.param((X0,), (), id="no-predicate"),
        pytest.param((_when(Binary("XOR", Var("m"), Var("s"))),), (S,), id="predicate"),
    ],
)
def test_register_list_encodes_like_a_tuple(body, cvars):
    from_list, from_tuple = (
        LoopedCircuit(1, (), (_loop(body, registers=registers),), cvars)
        for registers in ([ONE_BIT], (ONE_BIT,))
    )

    assert from_list.to_json() == from_tuple.to_json()


# ---- OpenQASM 写出 ----


@pytest.mark.parametrize(
    ("template", "message"),
    [
        # 比特赋值可以写出；加法不在比特表达式之内。
        (
            ClassicalAssignTemplate("n", Binary("ADD", Var("m[0]"), Var("m[0]"))),
            "Classical operator 'ADD' is not serializable to OpenQASM",
        ),
        # 异或谓词可以写出；谓词读到的 n 没有赋值。
        (
            ConditionalTemplate(None, None, (X0,), predicate=Binary("XOR", Var("m[0]"), Var("n"))),
            "Classical variable 'n' has no assignment and is not serializable to OpenQASM",
        ),
    ],
)
def test_qasm3_writer_rejects_classical_loop_templates(template, message):
    loop = _loop(
        (template,),
        registers=(ClassicalRegister("m", 1),),
        cvars=(ClassicalVar("n", BitType()),),
    )

    with pytest.raises(Qasm3UnsupportedConstructError) as raised:
        to_qasm3(LoopedCircuit(1, (), (loop,)))
    assert str(raised.value) == message


@pytest.mark.parametrize(
    ("cvars", "loop_cvars"),
    [
        pytest.param((ClassicalVar("n", BitType()),), (), id="top-level"),
        pytest.param((), (ClassicalVar("n", BitType()),), id="loop-body"),
    ],
)
def test_qasm3_writer_rejects_unused_container_variables(cvars, loop_cvars):
    """循环体用例只在第二个循环声明变量，只检查第一个循环的写法会漏掉它。"""
    loops = (_loop((X0,)), _loop((X0,), cvars=loop_cvars))

    with pytest.raises(Qasm3UnsupportedConstructError) as raised:
        to_qasm3(LoopedCircuit(1, (), loops, cvars))
    assert str(raised.value) == (
        "Classical variable 'n' has no assignment and is not serializable to OpenQASM"
    )


def _assigned_container(expr) -> LoopedCircuit:
    """顶层声明比特变量 ``s`` 并把 ``expr`` 赋给它的容器。"""
    return LoopedCircuit(
        1,
        (ClassicalRegister("c", 1),),
        (ClassicalAssign("s", expr),),
        (ClassicalVar("s", BitType()),),
    )


def test_qasm3_writer_rejects_a_container_assignment():
    """容器同时含变量声明与赋值时，写出器报告赋值中不能写出的运算。"""
    with pytest.raises(Qasm3UnsupportedConstructError) as raised:
        to_qasm3(_assigned_container(Binary("ADD", Var("c[0]"), Var("c[0]"))))
    assert str(raised.value) == "Classical operator 'ADD' is not serializable to OpenQASM"


def test_qasm3_writer_reports_an_out_of_range_bit():
    """``c`` 可见但只有 2 位，展开时类型推导失败。"""
    loop = _loop(
        (ClassicalAssignTemplate("n", Var("c[5]")),), cvars=(ClassicalVar("n", BitType()),)
    )
    looped = LoopedCircuit(1, (ClassicalRegister("c", 2),), (loop,))

    with pytest.raises(LoopedCircuitError, match=r"LoopedCircuit cannot be expanded: .*'c\[5\]'"):
        to_qasm3(looped)


def test_encoder_rejects_an_unknown_classical_node():
    """赋值在构造时不检查表达式，所以由编码器拒收字符串。"""
    looped = _assigned_container("c")

    with pytest.raises(LoopedCircuitError, match="Cannot encode str"):
        looped.to_json()
