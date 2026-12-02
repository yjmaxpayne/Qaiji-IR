# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""OpenQASM 3 比特表达式：条件、带初值的声明、比特赋值、写出与往返。

参数 ID 以 ``-unchanged`` 结尾的用例是守卫：它们钉住改动前已有的行为。
预期节点与预期文本都用公开构造函数手写，不经解析器或写出器生成。
"""

from collections.abc import Callable

import pytest

from qaiji import Qasm3ParseError, Qasm3UnsupportedConstructError
from qaiji.codec import from_qasm3, parse_looped_qasm3, to_qasm3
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
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, Not, Var
from qaiji.core.loop import (
    BoundedLoop,
    ClassicalAssignTemplate,
    ConditionalTemplate,
    GateTemplate,
    MeasureTemplate,
    SourceSpan,
)
from qaiji.core.program import compute_kernel_ref

HEAD = 'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[3] q;\nbit[3] c;\n'
MEASURE = "c[0] = measure q[0];\nc[1] = measure q[1];\n"
LOOP_HEADER = "for int i in [0:1] {"
BIT = BitType()
C = ClassicalRegister("c", 3)
S = ClassicalVar("s", BIT)
T = ClassicalVar("t", BIT)
N = ClassicalVar("n", BIT)
C0, C1, C2 = Var("c[0]"), Var("c[1]"), Var("c[2]")
XOR01 = Binary("XOR", C0, C1)
BODY = (Gate(GateType.X, (2,)),)
BODY_T = (GateTemplate(GateType.X, (2,)),)
MEASURE_T = MeasureTemplate(0, "c", 0)
SPAN = SourceSpan(1, 1, 1, 1)
DECL = "classical declaration"
ASSIGN = "ClassicalAssignment"
DEPTH_LIMIT = 64
PARSER_DEPTH = f"bit expression nesting exceeds {DEPTH_LIMIT} levels"
WRITER_DEPTH = (
    f"Classical expression nesting exceeds {DEPTH_LIMIT} levels and is not serializable to OpenQASM"
)


# ---- 构造辅助 ----


def _program(*statements: str, s: bool = False) -> str:
    """头部、可选的 ``bit s;``、两次测量，再接 ``statements``，每条一行。"""
    return HEAD + ("bit s;\n" if s else "") + MEASURE + "".join(f"{x}\n" for x in statements)


def _in_loop(*statements: str) -> str:
    """循环体先测量 ``c[0]``，再接 ``statements``。"""
    body = "".join(f"  {x}\n" for x in statements)
    return f"{LOOP_HEADER}\n  c[0] = measure q[0];\n{body}}}"


def _pred(expr) -> Conditional:
    return Conditional(None, None, BODY, predicate=expr)


def _pred_t(expr) -> ConditionalTemplate:
    return ConditionalTemplate(None, None, BODY_T, predicate=expr)


def _circuit(*tail, registers=(), cvars=()) -> Circuit:
    """预期电路：寄存器 ``c`` 与 ``registers``、变量 ``cvars``、两次测量，再接 ``tail``。"""
    circuit = Circuit(3)
    for register in (C, *registers):
        circuit.add_register(register)
    for variable in cvars:
        circuit.add_classical_var(variable)
    for index in (0, 1):
        circuit.add_measure(Measure(index, ClassicalBit(C, index)))
    for node in tail:
        if isinstance(node, Conditional):
            circuit.add_conditional(node)
        elif isinstance(node, Gate):
            circuit.add_gate(node)
        else:
            circuit.add_classical_assign(node)
    return circuit


def _looped(body, *after, registers=(), cvars=(), loop_cvars=()) -> LoopedCircuit:
    """预期容器：两次顶层测量、一个循环（体内先测量 ``c[0]``），再接 ``after``。"""
    loop = BoundedLoop("i", 0, 1, (), (MEASURE_T, *body), SPAN, loop_cvars)
    measures = tuple(Measure(index, ClassicalBit(C, index)) for index in (0, 1))
    return LoopedCircuit(3, (C, *registers), (*measures, loop, *after), cvars)


def _located(text: str, statement: str, construct: str, detail: str) -> str:
    """拒收全文：位置取 ``statement`` 所在行的行首。"""
    line = text.splitlines().index(statement) + 1
    return f"{construct} at {line}:1: {detail}"


def _assert_raises(call: Callable[[], object], error: type[Exception], message: str) -> None:
    with pytest.raises(error) as info:
        call()
    assert str(info.value) == message


def _op(op: str) -> str:
    return f"unsupported operator '{op}' in bit expression"


# ---- 顶层与循环体的输入面 ----


@pytest.mark.parametrize(
    ("statement", "s", "expected"),
    [
        pytest.param(
            "if (c == 1) { x q[2]; }",
            False,
            _circuit(Conditional(C, 1, BODY)),
            id="cond-eq-register-unchanged",
        ),
        pytest.param(
            "if (c[0] == 1) { x q[2]; }",
            False,
            _circuit(Conditional(C, 1, BODY, 0)),
            id="cond-eq-bit-unchanged",
        ),
        pytest.param("if (c[0] ^ c[1]) { x q[2]; }", False, _circuit(_pred(XOR01)), id="cond-xor"),
        pytest.param(
            "if (c[0] & c[1]) { x q[2]; }",
            False,
            _circuit(_pred(Binary("AND", C0, C1))),
            id="cond-and",
        ),
        pytest.param(
            "if (c[0] | c[1]) { x q[2]; }",
            False,
            _circuit(_pred(Binary("OR", C0, C1))),
            id="cond-or",
        ),
        pytest.param(
            "if (c[0] ^ c[1] ^ c[2]) { x q[2]; }",
            False,
            _circuit(_pred(Binary("XOR", XOR01, C2))),
            id="cond-xor-chain",
        ),
        pytest.param("if (!c[0]) { x q[2]; }", False, _circuit(_pred(Not(C0))), id="cond-not"),
        pytest.param(
            "if (c[0]) { x q[2]; }",
            False,
            _circuit(Conditional(C, 1, BODY, 0)),
            id="cond-bare-bit",
        ),
        pytest.param(
            "if (s) { x q[2]; }",
            True,
            _circuit(
                Conditional(ClassicalRegister("s", 1), 1, BODY),
                registers=(ClassicalRegister("s", 1),),
            ),
            id="cond-bare-one-bit-register",
        ),
        pytest.param(
            "bit t;",
            False,
            _circuit(registers=(ClassicalRegister("t", 1),)),
            id="decl-bit-unchanged",
        ),
        pytest.param(
            "bit[2] r;",
            False,
            _circuit(registers=(ClassicalRegister("r", 2),)),
            id="decl-bit2-unchanged",
        ),
        pytest.param(
            "bit t = 0;",
            False,
            _circuit(ClassicalAssign("t", Const(0, BIT)), cvars=(T,)),
            id="init-literal",
        ),
        pytest.param(
            "bit t = c[0];",
            False,
            _circuit(ClassicalAssign("t", C0), cvars=(T,)),
            id="init-bit",
        ),
        pytest.param(
            "bit t = c[0] ^ c[1];",
            False,
            _circuit(ClassicalAssign("t", XOR01), cvars=(T,)),
            id="init-xor",
        ),
        pytest.param(
            "bit t = c[0] & c[1];",
            False,
            _circuit(ClassicalAssign("t", Binary("AND", C0, C1)), cvars=(T,)),
            id="init-and",
        ),
        pytest.param(
            "bit t = !c[0];",
            False,
            _circuit(ClassicalAssign("t", Not(C0)), cvars=(T,)),
            id="init-not",
        ),
        pytest.param(
            "s = c[0] ^ c[1];",
            True,
            _circuit(ClassicalAssign("s", XOR01), cvars=(S,)),
            id="assign-xor",
        ),
        pytest.param(
            "s = c[0];", True, _circuit(ClassicalAssign("s", C0), cvars=(S,)), id="assign-bit"
        ),
    ],
)
def test_probe_row_is_accepted(statement, s, expected):
    """单比特名字按是否被赋值区分变量与寄存器；条件交给 L3 归一。"""
    assert from_qasm3(_program(statement, s=s)) == expected


@pytest.mark.parametrize(
    ("statement", "s", "error", "construct", "detail"),
    [
        pytest.param(
            "if (~c[0]) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            _op("~"),
            id="cond-bitwise-not",
        ),
        pytest.param(
            "if (c[0] && c[1]) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            _op("&&"),
            id="cond-logical-and",
        ),
        pytest.param(
            "if (c != 1) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            _op("!="),
            id="cond-ne",
        ),
        pytest.param(
            "if (c < 2) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            _op("<"),
            id="cond-lt",
        ),
        pytest.param(
            "if (c[0] == c[1]) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            "non-literal rhs",
            id="cond-eq-non-literal-unchanged",
        ),
        pytest.param(
            "if (1 == c[0]) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            "non-literal rhs",
            id="cond-eq-literal-lhs-unchanged",
        ),
        pytest.param(
            "if ((c[0] ^ c[1]) == 1) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            "condition lhs must be a whole register",
            id="cond-xor-eq-literal-unchanged",
        ),
        pytest.param(
            "if (c + 1 == 2) { x q[2]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            "condition lhs must be a whole register",
            id="cond-arithmetic-unchanged",
        ),
        *(
            pytest.param(
                declaration,
                False,
                Qasm3UnsupportedConstructError,
                DECL,
                "only bit declarations are supported",
                id=f"decl-{name}-unchanged",
            )
            for declaration, name in [
                ("bool b;", "bool"),
                ("int[8] n;", "int8"),
                ("uint[8] n;", "uint8"),
                ("angle[17] a;", "angle17"),
            ]
        ),
        pytest.param(
            "bit t = measure q[2];",
            False,
            Qasm3UnsupportedConstructError,
            DECL,
            "measurement initializers are not supported",
            id="init-measure",
        ),
        pytest.param(
            "bit[2] r = c[0] ^ c[1];",
            False,
            Qasm3UnsupportedConstructError,
            DECL,
            "only a single bit takes an initializer",
            id="init-bit2",
        ),
        pytest.param(
            "s ^= c[0];",
            True,
            Qasm3UnsupportedConstructError,
            ASSIGN,
            "compound assignment '^=' is not supported",
            id="assign-xor-compound",
        ),
        pytest.param(
            "s |= c[0];",
            True,
            Qasm3UnsupportedConstructError,
            ASSIGN,
            "compound assignment '|=' is not supported",
            id="assign-or-compound",
        ),
        pytest.param(
            "c[2] = c[0] ^ c[1];",
            False,
            Qasm3UnsupportedConstructError,
            ASSIGN,
            "assignment target must be a name declared as 'bit'",
            id="lvalue-bit-index",
        ),
        pytest.param(
            "c = 0;",
            False,
            Qasm3UnsupportedConstructError,
            ASSIGN,
            "assignment target must be a name declared as 'bit'",
            id="lvalue-register",
        ),
        pytest.param(
            "u = c[0] ^ c[1];",
            False,
            Qasm3UnsupportedConstructError,
            ASSIGN,
            "assignment target 'u' is not declared",
            id="lvalue-undeclared",
        ),
        pytest.param(
            "if (c[0] == 1) { s = c[0] ^ c[1]; }",
            True,
            Qasm3UnsupportedConstructError,
            "if",
            "non-gate statement in if body",
            id="if-body-assign-unchanged",
        ),
        pytest.param(
            "if (c[0] == 1) { bit t; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            "non-gate statement in if body",
            id="if-body-decl-unchanged",
        ),
        pytest.param(
            "if (c[0] == 1) { x q[2]; } else { x q[1]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            "else branch is not supported",
            id="else-unchanged",
        ),
        pytest.param(
            "if (c[0] ^ c[1]) { x q[2]; } else { x q[1]; }",
            False,
            Qasm3UnsupportedConstructError,
            "if",
            "else branch is not supported",
            id="else-xor-unchanged",
        ),
    ],
)
def test_probe_row_is_rejected(statement, s, error, construct, detail):
    """列表外的运算符、初值与赋值目标各有专用文本；守卫行保持现有文本。"""
    text = _program(statement, s=s)
    _assert_raises(lambda: from_qasm3(text), error, _located(text, statement, construct, detail))


@pytest.mark.parametrize(
    ("statement", "s", "expected"),
    [
        pytest.param(
            "if (c[0] == 1) { x q[2]; }",
            False,
            _looped((ConditionalTemplate("c", 1, BODY_T, 0),)),
            id="loop-cond-eq-bit-unchanged",
        ),
        pytest.param(
            "if (c[0] ^ c[1]) { x q[2]; }",
            False,
            _looped((_pred_t(XOR01),)),
            id="loop-cond-xor",
        ),
        pytest.param(
            "bit t = c[0] ^ c[1];",
            False,
            _looped((ClassicalAssignTemplate("t", XOR01),), loop_cvars=(T,)),
            id="loop-init-xor",
        ),
        pytest.param(
            "s = c[0] ^ c[1];",
            True,
            _looped((ClassicalAssignTemplate("s", XOR01),), cvars=(S,)),
            id="loop-assign-xor",
        ),
    ],
)
def test_probe_loop_row_is_accepted(statement, s, expected):
    """循环体走另一条解析路径；只在循环体赋值的顶层名字也是变量。"""
    assert parse_looped_qasm3(_program(_in_loop(statement), s=s)).circuit == expected


def test_assigned_bit_reads_as_variable_in_condition():
    """``bit s;`` 被赋值后，条件 ``if (s)`` 是变量谓词，不是寄存器等值。"""
    text = _program("s = c[0];", "if (s) { x q[2]; }", s=True)
    assert from_qasm3(text) == _circuit(ClassicalAssign("s", C0), _pred(Var("s")), cvars=(S,))


def test_initializer_sits_at_the_declaration():
    """初值赋值留在声明处，不移到程序开头。"""
    text = _program("x q[0];", "bit t = 1;", "x q[1];")
    expected = _circuit(
        Gate(GateType.X, (0,)),
        ClassicalAssign("t", Const(1, BIT)),
        Gate(GateType.X, (1,)),
        cvars=(T,),
    )
    assert from_qasm3(text) == expected


@pytest.mark.parametrize(
    ("statements", "parse"),
    [
        pytest.param(("s = measure q[2];", "s = c[0];"), from_qasm3, id="measure-first"),
        pytest.param(("s = c[0];", "s = measure q[2];"), from_qasm3, id="assign-first"),
        pytest.param(
            (_in_loop("s = measure q[0];"), "s = c[0];"), parse_looped_qasm3, id="loop-measure"
        ),
    ],
)
def test_measured_and_assigned_name_is_rejected(statements, parse):
    """同一名字既被测量又被赋值时拒收；位置取赋值语句，与两者先后无关。"""
    text = _program(*statements, s=True)
    message = _located(text, "s = c[0];", ASSIGN, "name 's' is both measured and assigned")
    _assert_raises(lambda: parse(text), Qasm3UnsupportedConstructError, message)


@pytest.mark.parametrize(
    ("statements", "s", "expected"),
    [
        pytest.param(
            (_in_loop("if (c[0]) { x q[2]; }"),),
            False,
            _looped((ConditionalTemplate("c", 1, BODY_T, 0),)),
            id="bare-bit",
        ),
        pytest.param(
            (_in_loop("if (s) { x q[2]; }"),),
            True,
            _looped((ConditionalTemplate("s", 1, BODY_T),), registers=(ClassicalRegister("s", 1),)),
            id="one-bit-register",
        ),
        pytest.param(
            (_in_loop("s = c[0];"), "if (s) { x q[2]; }"),
            True,
            _looped((ClassicalAssignTemplate("s", C0),), _pred(Var("s")), cvars=(S,)),
            id="assigned-in-loop",
        ),
    ],
)
def test_loop_body_conditions(statements, s, expected):
    """名字的种类由整个程序决定，循环体中的赋值也计入。"""
    assert parse_looped_qasm3(_program(*statements, s=s)).circuit == expected


@pytest.mark.parametrize(
    ("statement", "s", "construct", "detail"),
    [
        pytest.param("bit t = 2;", False, DECL, "bit constant must be 0 or 1", id="init-2"),
        pytest.param("s = -1;", True, ASSIGN, "bit constant must be 0 or 1", id="assign-minus-1"),
        pytest.param(
            "if (c[0] ^ 2) { x q[2]; }", False, "if", "bit constant must be 0 or 1", id="cond-2"
        ),
        pytest.param("s = c[0] && c[1];", True, ASSIGN, _op("&&"), id="assign-logical-and"),
        pytest.param("bit t = ~c[0];", False, DECL, _op("~"), id="init-bitwise-not"),
    ],
)
def test_bad_bit_expression_is_rejected(statement, s, construct, detail):
    """比特常量只有 0 与 1；赋值与初值同样只接受列表内的运算符。"""
    text = _program(statement, s=s)
    message = _located(text, statement, construct, detail)
    _assert_raises(lambda: from_qasm3(text), Qasm3UnsupportedConstructError, message)


# ---- 写出与往返 ----

WORD = FixedType(8, 0)
UNASSIGNED = "Classical variable '{}' has no assignment and is not serializable to OpenQASM"
NOT_A_BIT = "Classical variable '{}' is not a bit and is not serializable to OpenQASM"
OPERATOR = "Classical operator '{}' is not serializable to OpenQASM"
NO_READ_BACK = "Circuit does not read back from its OpenQASM text"
# 每种能写出的表达式，参数为被读写的变量名；前两种是常量，不作条件。
EXPRESSIONS = [
    ("const-0", lambda v: Const(0, BIT)),
    ("const-1", lambda v: Const(1, BIT)),
    ("bit", lambda v: C0),
    ("not", lambda v: Not(Var(v))),
    ("xor", lambda v: Binary("XOR", Var(v), C1)),
    ("and", lambda v: Binary("AND", C0, Var(v))),
    ("or", lambda v: Binary("OR", Var(v), Const(1, BIT))),
]


def _chain(depth: int, shape: str):
    """``depth`` 层 XOR：左链把旧树放在左边，右嵌套把旧树放在右边。"""
    node = C0
    for k in range(1, depth + 1):
        leaf = Var(f"c[{k % 2}]")
        node = Binary("XOR", node, leaf) if shape == "left" else Binary("XOR", leaf, node)
    return node


def _chain_text(depth: int, shape: str) -> str:
    """与 ``_chain`` 同形的源码；``^`` 左结合，所以只有右嵌套需要括号。"""
    if shape == "left":
        return " ^ ".join(f"c[{k % 2}]" for k in range(depth + 1))
    text = "c[0]"
    for k in range(1, depth + 1):
        text = f"c[{k % 2}] ^ {text if k == 1 else f'({text})'}"
    return text


def _assigned(*tail, cvars=(S,)) -> Circuit:
    """``s`` 先被赋值 ``c[0]``，再接 ``tail``。"""
    return _circuit(ClassicalAssign("s", C0), *tail, cvars=cvars)


def _loop_assigned(*body) -> LoopedCircuit:
    """循环体声明 ``n``，先赋值 ``c[0]``，再接 ``body``。"""
    return _looped((ClassicalAssignTemplate("n", C0), *body), loop_cvars=(N,))


def test_writer_text():
    """变量声明紧跟寄存器且按 ``cvars`` 顺序（t 在 s 前）；只在优先级需要时加括号。"""
    circuit = _circuit(
        ClassicalAssign("t", XOR01),
        ClassicalAssign("s", Binary("AND", Not(Var("t")), Const(1, BIT))),
        ClassicalAssign("t", Binary("XOR", Binary("OR", C0, Var("s")), Const(0, BIT))),
        _pred(Not(Binary("XOR", Var("t"), Var("s")))),
        cvars=(T, S),
    )
    expected = (
        HEAD
        + "bit t;\nbit s;\n"
        + MEASURE
        + "t = c[0] ^ c[1];\n"
        + "s = !t & 1;\n"
        + "t = (c[0] | s) ^ 0;\n"
        + "if (!(t ^ s)) {\n  x q[2];\n}\n"
    )
    assert to_qasm3(circuit) == expected


@pytest.mark.parametrize(
    ("build", "message"),
    [
        pytest.param(lambda: _circuit(cvars=(S,)), UNASSIGNED.format("s"), id="unassigned"),
        pytest.param(
            lambda: _circuit(_pred(Binary("XOR", Var("s"), C0)), cvars=(S,)),
            UNASSIGNED.format("s"),
            id="unassigned-read",
        ),
        pytest.param(
            lambda: _looped((), loop_cvars=(N,)), UNASSIGNED.format("n"), id="loop-unassigned"
        ),
        pytest.param(
            lambda: _circuit(
                ClassicalAssign("w", Const(3, WORD)), cvars=(ClassicalVar("w", WORD),)
            ),
            NOT_A_BIT.format("w"),
            id="non-bit",
        ),
        pytest.param(
            lambda: _assigned(ClassicalAssign("s", Binary("ADD", C0, C1))),
            OPERATOR.format("ADD"),
            id="op-add",
        ),
        pytest.param(
            lambda: _assigned(ClassicalAssign("s", Binary("EQ", C0, C1))),
            OPERATOR.format("EQ"),
            id="op-eq",
        ),
        pytest.param(
            lambda: _assigned(_pred(Binary("NE", Var("s"), Const(1, BIT)))),
            OPERATOR.format("NE"),
            id="pred-ne",
        ),
        pytest.param(
            lambda: _assigned(_pred(Binary("EQ", C0, C1))), OPERATOR.format("EQ"), id="pred-eq"
        ),
        pytest.param(
            lambda: _loop_assigned(ClassicalAssignTemplate("n", Binary("ADD", C0, C1))),
            OPERATOR.format("ADD"),
            id="loop-op-add",
        ),
        pytest.param(
            lambda: _assigned(ClassicalAssign("s", _chain(DEPTH_LIMIT + 1, "left"))),
            WRITER_DEPTH,
            id="depth-65-assign",
        ),
        pytest.param(
            lambda: _assigned(_pred(_chain(DEPTH_LIMIT + 1, "left"))),
            WRITER_DEPTH,
            id="depth-65-cond",
        ),
        pytest.param(
            lambda: _circuit(ClassicalAssign("if", C0), cvars=(ClassicalVar("if", BIT),)),
            NO_READ_BACK,
            id="keyword-name",
        ),
    ],
)
def test_writer_rejects(build, message):
    """写出器只拒收不能写出的内容，文本写明原因；读不回时由自检拒收。"""
    circuit = build()
    _assert_raises(lambda: to_qasm3(circuit), Qasm3UnsupportedConstructError, message)


@pytest.mark.parametrize(
    "node",
    [pytest.param(ClassicalAssign("s", f("s")), id=f"assign-{name}") for name, f in EXPRESSIONS]
    + [pytest.param(_pred(f("s")), id=f"cond-{name}") for name, f in EXPRESSIONS[2:]],
)
def test_round_trip_top(node):
    """顶层每种能写出的节点读回相等，内核引用也相等。"""
    circuit = _assigned(node)
    back = from_qasm3(to_qasm3(circuit))
    assert back == circuit
    assert compute_kernel_ref(back) == compute_kernel_ref(circuit)


@pytest.mark.parametrize(
    "node",
    [
        pytest.param(ClassicalAssignTemplate("n", f("n")), id=f"assign-{name}")
        for name, f in EXPRESSIONS
    ]
    + [pytest.param(_pred_t(f("n")), id=f"cond-{name}") for name, f in EXPRESSIONS[2:]],
)
def test_round_trip_loop(node):
    """循环体中每种能写出的模板读回相等，展开后的内核引用也相等。"""
    looped = _loop_assigned(node)
    back = parse_looped_qasm3(to_qasm3(looped)).circuit
    assert back == looped
    assert compute_kernel_ref(back.expand().circuit) == compute_kernel_ref(looped.expand().circuit)


@pytest.mark.parametrize("shape", ["left", "right"])
@pytest.mark.parametrize("place", ["assign", "cond"])
def test_round_trip_depth(place, shape):
    """恰好在上限的嵌套能往返。"""
    expr = _chain(DEPTH_LIMIT, shape)
    circuit = _assigned(ClassicalAssign("s", expr) if place == "assign" else _pred(expr))
    assert from_qasm3(to_qasm3(circuit)) == circuit


@pytest.mark.parametrize("shape", ["left", "right"])
@pytest.mark.parametrize("place", ["assign", "cond"])
def test_parser_rejects_deep_expression(place, shape):
    """超过上限一层的嵌套由解析器拒收，条件与赋值相同。"""
    expr = _chain_text(DEPTH_LIMIT + 1, shape)
    statement = f"s = {expr};" if place == "assign" else f"if ({expr}) {{ x q[2]; }}"
    text = _program(statement, s=True)
    construct = ASSIGN if place == "assign" else "if"
    message = _located(text, statement, construct, PARSER_DEPTH)
    _assert_raises(lambda: from_qasm3(text), Qasm3UnsupportedConstructError, message)


@pytest.mark.parametrize("depth", [pytest.param(1000, id="left-1000-unchanged")])
def test_parser_keeps_recursion_error_text(depth):
    """守卫：使 openqasm3 自身递归出错的输入保持现有文本，不改报深度上限。"""
    text = _program(f"s = {_chain_text(depth, 'left')};", s=True)
    message = "source at 1:1: expression nesting exceeds parser limit"
    _assert_raises(lambda: from_qasm3(text), Qasm3ParseError, message)


# ---- 名字的源码作用域与报错先后 ----

LOOP_REGISTER = _in_loop("bit[1] r;", "r[0] = measure q[1];")


def test_loop_reads_its_own_register():
    """循环体的谓词与赋值能读本循环寄存器的位；模板保留基名，写出后读回相等。"""
    text = _program(
        _in_loop("bit[2] r;", "r[0] = measure q[1];", "if (!r[0]) { x q[2]; }", "s = r[0];"),
        s=True,
    )
    r0 = Var("r[0]")
    body = (MeasureTemplate(1, "r", 0), _pred_t(Not(r0)), ClassicalAssignTemplate("s", r0))
    loop = BoundedLoop("i", 0, 1, (ClassicalRegister("r", 2),), (MEASURE_T, *body), SPAN, ())
    measures = tuple(Measure(index, ClassicalBit(C, index)) for index in (0, 1))
    expected = LoopedCircuit(3, (C,), (*measures, loop), (S,))
    looped = parse_looped_qasm3(text).circuit
    assert looped == expected
    assert parse_looped_qasm3(to_qasm3(looped)).circuit == expected


def _undeclared(name: str) -> str:
    return f"name '{name}' is not declared"


def _both(name: str) -> str:
    return f"name '{name}' is both measured and assigned"


@pytest.mark.parametrize(
    ("statements", "s", "statement", "construct", "detail", "parse"),
    [
        pytest.param(
            (LOOP_REGISTER, "if (r__0[0]) { x q[2]; }"),
            False,
            "if (r__0[0]) { x q[2]; }",
            "if",
            _undeclared("r__0"),
            parse_looped_qasm3,
            id="expanded-name-in-condition",
        ),
        pytest.param(
            (LOOP_REGISTER, "s = r__1[0];"),
            True,
            "s = r__1[0];",
            ASSIGN,
            _undeclared("r__1"),
            parse_looped_qasm3,
            id="expanded-name-in-assignment",
        ),
        pytest.param(
            (_in_loop("bit t = c[0];"), "if (t) { x q[2]; }"),
            False,
            "if (t) { x q[2]; }",
            "if",
            _undeclared("t"),
            parse_looped_qasm3,
            id="loop-variable-after-loop",
        ),
        pytest.param(
            ("if (zz) { x q[2]; }",),
            False,
            "if (zz) { x q[2]; }",
            "if",
            _undeclared("zz"),
            from_qasm3,
            id="undeclared-name",
        ),
        pytest.param(
            ("if (1.5) { x q[2]; }",),
            False,
            "if (1.5) { x q[2]; }",
            "if",
            "FloatLiteral is not a bit expression",
            from_qasm3,
            id="float-literal-unchanged",
        ),
        pytest.param(
            ("s = true;",),
            True,
            "s = true;",
            ASSIGN,
            "BooleanLiteral is not a bit expression",
            from_qasm3,
            id="bool-literal-unchanged",
        ),
        pytest.param(
            ("bit s = 1;", "s = measure q[2];"),
            False,
            "bit s = 1;",
            DECL,
            _both("s"),
            from_qasm3,
            id="initializer-then-measure",
        ),
        pytest.param(
            ("bit[2] r = 1;", "s = measure q[2];", "s = 1;"),
            True,
            "bit[2] r = 1;",
            DECL,
            "only a single bit takes an initializer",
            from_qasm3,
            id="earlier-error-first",
        ),
        pytest.param(
            ("bit t = 1;", "if (t == 1) { x q[2]; }"),
            False,
            "if (t == 1) { x q[2]; }",
            "if",
            _op("=="),
            from_qasm3,
            id="variable-equality",
        ),
        pytest.param(
            (LOOP_HEADER, "bit t = 1;", "if (t == 1) { x q[2]; }", "}"),
            False,
            "if (t == 1) { x q[2]; }",
            "if",
            _op("=="),
            parse_looped_qasm3,
            id="loop-variable-equality",
        ),
    ],
)
def test_scope_and_order_rejections(statements, s, statement, construct, detail, parse):
    """名字按源码作用域查找；按源码顺序报第一个错误，文本带构造名与位置。"""
    text = _program(*statements, s=s)
    message = _located(text, statement, construct, detail)
    _assert_raises(lambda: parse(text), Qasm3UnsupportedConstructError, message)
