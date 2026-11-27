# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""经典表达式：类型规则、拒收输入与参照求值器的真值表。

期望值一律在测试中用 Python 运算算出，不调用被测求值器。测试的回绕函数用
「掩码后减 2^w」算法，实现用「减下界取模再加下界」算法，两侧不共用代码。
"""

from __future__ import annotations

import dataclasses
import itertools

import pytest

from qaiji.core.classical_expr import (
    Binary,
    BitType,
    ClassicalTypeError,
    Const,
    FixedType,
    Not,
    TimeType,
    Var,
    evaluate,
    type_of,
)
from qaiji.exceptions import QaijiIRError

S8 = FixedType(8, 0, True)
U8 = FixedType(8, 0, False)
BIT = BitType()

# 含边界的 8 位样本：有符号样本含负数，使「按补码位型比较」与数学比较取值不同。
SIGNED_SAMPLES = (-128, -127, -1, 0, 1, 126, 127)
UNSIGNED_SAMPLES = (0, 1, 127, 128, 254, 255)
WORD_CASES = {"signed": (S8, SIGNED_SAMPLES), "unsigned": (U8, UNSIGNED_SAMPLES)}

COMPARISONS = {
    "EQ": lambda a, b: a == b,
    "NE": lambda a, b: a != b,
    "LT": lambda a, b: a < b,
    "LE": lambda a, b: a <= b,
    "GT": lambda a, b: a > b,
    "GE": lambda a, b: a >= b,
}
ARITHMETIC = {
    "ADD": lambda a, b: a + b,
    "SUB": lambda a, b: a - b,
    "MUL": lambda a, b: a * b,
}
BITWISE = {
    "AND": lambda a, b: a & b,
    "OR": lambda a, b: a | b,
    "XOR": lambda a, b: a ^ b,
}


def _wrap(value: int, width: int, signed: bool) -> int:
    """按宽度截取补码位型，有符号时把最高位解释为负权。"""
    pattern = value & ((1 << width) - 1)
    if signed and pattern >> (width - 1):
        return pattern - (1 << width)
    return pattern


def _binary(op: str, a: int, b: int, kind) -> int:
    """用变量输入求一个二元表达式的值，并断言结果是 ``int`` 而不是 ``bool``。"""
    actual = evaluate(Binary(op, Var("a"), Var("b")), {"a": a, "b": b}, {"a": kind, "b": kind})
    assert type(actual) is int
    return actual


def _mismatches(op: str, kind, samples, expected_of) -> list[tuple[int, int, int]]:
    """枚举全部有序输入对，返回求值结果与期望不符的 ``(a, b, 实际值)``。"""
    found = []
    for a, b in itertools.product(samples, repeat=2):
        actual = _binary(op, a, b, kind)
        if actual != expected_of(a, b):
            found.append((a, b, actual))
    return found


def test_fixed_type_defaults_to_signed() -> None:
    assert FixedType(8, 0) == S8
    with pytest.raises(dataclasses.FrozenInstanceError):
        S8.width = 4  # type: ignore[misc]


def test_nonpositive_width_and_negative_fraction_are_rejected() -> None:
    assert FixedType(1, 0, False).width == 1
    assert TimeType(1).width == 1
    with pytest.raises(ValueError, match="width"):
        FixedType(0, 0)
    with pytest.raises(ValueError, match="width"):
        TimeType(0)
    with pytest.raises(ValueError, match="frac_bits"):
        FixedType(8, -1)


def test_type_of_follows_operand_types() -> None:
    q83 = FixedType(8, 3, True)
    types = {"x": q83, "y": q83, "u": U8, "p": BIT}
    assert type_of(Const(5, U8), {}) == U8
    assert type_of(Var("x"), types) == q83
    assert type_of(Binary("ADD", Var("x"), Var("y")), types) == q83
    assert type_of(Binary("MUL", Var("x"), Var("y")), types) == q83
    assert type_of(Binary("AND", Var("u"), Const(3, U8)), types) == U8
    assert type_of(Binary("LT", Var("x"), Var("y")), types) == BIT
    assert type_of(Binary("EQ", Var("u"), Const(3, U8)), types) == BIT
    assert type_of(Not(Var("u")), types) == U8
    assert type_of(Not(Binary("GE", Var("x"), Var("y"))), types) == BIT
    assert type_of(Binary("XOR", Var("p"), Const(1, BIT)), types) == BIT


def test_mismatched_operand_types_are_rejected() -> None:
    assert issubclass(ClassicalTypeError, TypeError)
    assert issubclass(ClassicalTypeError, QaijiIRError)
    types = {"b": BIT, "f": FixedType(4, 0, True)}
    # 正控：同类型操作数合法。
    assert type_of(Binary("ADD", Var("f"), Var("f")), types) == types["f"]
    mismatched = [
        Binary("ADD", Var("b"), Var("f")),
        Binary("LT", Var("b"), Var("f")),
        Binary("AND", Const(1, S8), Const(1, U8)),
        Binary("SUB", Const(1, FixedType(8, 2, True)), Const(1, S8)),
        Not(Binary("ADD", Var("b"), Var("f"))),
    ]
    for expr in mismatched:
        with pytest.raises(ClassicalTypeError, match="one type"):
            type_of(expr, types)
    with pytest.raises(ClassicalTypeError, match="one type"):
        evaluate(Binary("ADD", Var("b"), Var("f")), {"b": 1, "f": 1}, types)


@pytest.mark.parametrize(
    ("value", "kind", "accepted"),
    [
        (3, FixedType(2, 0, False), True),
        (0, FixedType(2, 0, False), True),
        (4, FixedType(2, 0, False), False),
        (-1, FixedType(2, 0, False), False),
        (1, FixedType(2, 0, True), True),
        (-2, FixedType(2, 0, True), True),
        (2, FixedType(2, 0, True), False),
        (-3, FixedType(2, 0, True), False),
        (127, FixedType(8, 4, True), True),
        (128, FixedType(8, 4, True), False),
        (1, BIT, True),
        (2, BIT, False),
        (-1, BIT, False),
        (15, TimeType(4), True),
        (16, TimeType(4), False),
        (-1, TimeType(4), False),
    ],
)
def test_overwide_constant_is_rejected(value: int, kind, accepted: bool) -> None:
    if accepted:
        assert Const(value, kind).value == value
    else:
        with pytest.raises(ClassicalTypeError, match="does not fit"):
            Const(value, kind)


def test_unknown_operator_is_rejected() -> None:
    with pytest.raises(ValueError, match="operator"):
        Binary("SHL", Const(1, U8), Const(1, U8))  # type: ignore[arg-type]


def test_undeclared_variable_is_rejected() -> None:
    with pytest.raises(ClassicalTypeError, match="'z'"):
        type_of(Binary("ADD", Var("z"), Const(1, U8)), {})
    with pytest.raises(ClassicalTypeError, match="'z'"):
        evaluate(Var("z"), {"z": 1}, {})


@pytest.mark.parametrize("op", [*BITWISE, "NOT"])
def test_bit_logic_truth_table(op: str) -> None:
    if op == "NOT":
        for a in (0, 1):
            actual = evaluate(Not(Var("a")), {"a": a}, {"a": BIT})
            assert type(actual) is int
            assert actual == 1 - a
        return
    assert _mismatches(op, BIT, (0, 1), BITWISE[op]) == []


@pytest.mark.parametrize("op", list(COMPARISONS))
def test_bit_comparison_truth_table(op: str) -> None:
    assert _mismatches(op, BIT, (0, 1), lambda a, b: int(COMPARISONS[op](a, b))) == []


@pytest.mark.parametrize("op", list(COMPARISONS))
@pytest.mark.parametrize("signedness", list(WORD_CASES))
def test_word_comparison_truth_table(signedness: str, op: str) -> None:
    kind, samples = WORD_CASES[signedness]
    expected = lambda a, b: int(COMPARISONS[op](a, b))  # noqa: E731
    assert _mismatches(op, kind, samples, expected) == []


@pytest.mark.parametrize("op", list(ARITHMETIC))
@pytest.mark.parametrize("signedness", list(WORD_CASES))
def test_word_arithmetic_wraps_at_declared_width(signedness: str, op: str) -> None:
    kind, samples = WORD_CASES[signedness]
    expected = lambda a, b: _wrap(ARITHMETIC[op](a, b), 8, kind.signed)  # noqa: E731
    assert _mismatches(op, kind, samples, expected) == []


@pytest.mark.parametrize("op", [*BITWISE, "NOT"])
@pytest.mark.parametrize("signedness", list(WORD_CASES))
def test_word_bitwise_wraps_at_declared_width(signedness: str, op: str) -> None:
    kind, samples = WORD_CASES[signedness]
    if op == "NOT":
        for a in samples:
            actual = evaluate(Not(Var("a")), {"a": a}, {"a": kind})
            assert type(actual) is int
            assert actual == _wrap(~a, 8, kind.signed)
        return
    expected = lambda a, b: _wrap(BITWISE[op](a, b), 8, kind.signed)  # noqa: E731
    assert _mismatches(op, kind, samples, expected) == []


@pytest.mark.parametrize(
    ("kind", "width", "signed", "op", "a", "b"),
    [
        (FixedType(5, 0, True), 5, True, "ADD", 15, 1),
        (FixedType(5, 0, True), 5, True, "SUB", -16, 1),
        (FixedType(5, 2, False), 5, False, "ADD", 31, 1),
        (FixedType(5, 2, False), 5, False, "MUL", 7, 9),
        (TimeType(4), 4, False, "ADD", 15, 1),
        (TimeType(4), 4, False, "SUB", 0, 1),
        (BIT, 1, False, "ADD", 1, 1),
    ],
)
def test_wraparound_uses_the_declared_width(kind, width, signed, op, a, b) -> None:
    assert _binary(op, a, b, kind) == _wrap(ARITHMETIC[op](a, b), width, signed)


def test_environment_values_are_checked() -> None:
    assert evaluate(Var("x"), {"x": 255}, {"x": U8}) == 255
    assert evaluate(Var("x"), {"x": -128}, {"x": S8}) == -128
    for value, kind in ((256, U8), (-1, U8), (-129, S8), (128, S8)):
        with pytest.raises(ClassicalTypeError, match="does not fit"):
            evaluate(Var("x"), {"x": value}, {"x": kind})
    with pytest.raises(ValueError, match="no value"):
        evaluate(Var("x"), {}, {"x": U8})


def test_nested_expression_evaluates_inner_results() -> None:
    types = {"a": S8, "b": S8}
    env = {"a": 100, "b": 127}
    a, b = env["a"], env["b"]
    flags = Binary("XOR", Binary("LT", Var("a"), Var("b")), Binary("EQ", Var("a"), Var("b")))
    assert evaluate(flags, env, types) == int(a < b) ^ int(a == b)
    assert evaluate(Not(Binary("GE", Var("a"), Var("b"))), env, types) == 1 - int(a >= b)
    scaled = Binary("ADD", Binary("MUL", Var("a"), Const(3, S8)), Var("b"))
    assert evaluate(scaled, env, types) == _wrap(_wrap(a * 3, 8, True) + b, 8, True)
