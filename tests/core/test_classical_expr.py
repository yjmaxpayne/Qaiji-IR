# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""经典表达式：类型规则、拒收输入、参照求值器的真值表、区间分析与能力查询。

期望值一律在测试中用 Python 运算算出，不调用被测求值器。测试的回绕函数用
「掩码后减 2^w」算法，实现用「减下界取模再加下界」算法，两侧不共用代码。
期望区间由手算或 Python 枚举得出；实现取端点组合，测试枚举区间内全部取值。
"""

from __future__ import annotations

import dataclasses
import itertools
import subprocess
import sys

import pytest

from qaiji.core.classical_expr import (
    Binary,
    BitType,
    ClassicalTypeError,
    Const,
    FixedType,
    FprocRegister,
    Not,
    TimeType,
    Var,
    evaluate,
    required_capabilities,
    type_of,
    value_range,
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
    assert type_of(Binary("MUL", Var("u"), Const(3, U8)), types) == U8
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
        (FixedType(5, 0, False), 5, False, "MUL", 7, 9),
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


Q83 = FixedType(8, 3, True)


def _width_and_sign(kind) -> tuple[int, bool]:
    """返回类型的位宽与有无符号；只有有符号定点字含负数。"""
    if isinstance(kind, BitType):
        return 1, False
    return kind.width, isinstance(kind, FixedType) and kind.signed


def _reachable(op: str, kind, x_range, y_range) -> set[int]:
    """枚举两个变量区间内的全部输入，返回回绕后的全部可达值。"""
    width, signed = _width_and_sign(kind)
    return {
        _wrap(ARITHMETIC[op](a, b), width, signed)
        for a in range(x_range[0], x_range[1] + 1)
        for b in range(y_range[0], y_range[1] + 1)
    }


def _binary_range(op: str, kind, x_range, y_range) -> tuple[int, int]:
    """求 ``op(x, y)`` 在给定变量区间下的区间。"""
    expr = Binary(op, Var("x"), Var("y"))
    return value_range(expr, {"x": x_range, "y": y_range}, {"x": kind, "y": kind})


def test_fixed_point_multiplication_is_rejected() -> None:
    types = {"q": Q83, "s": S8, "u": U8, "t": TimeType(4), "p": BIT}
    # 正控：小数位为 0 的定点字、时间字与比特的乘法合法；带小数位的加减法合法。
    for name in ("s", "u", "t", "p"):
        assert type_of(Binary("MUL", Var(name), Var(name)), types) == types[name]
    for op in ("ADD", "SUB"):
        assert type_of(Binary(op, Var("q"), Var("q")), types) == Q83
    product = Binary("MUL", Var("q"), Var("q"))
    unsigned_fraction = FixedType(8, 2, False)
    rejected = [
        product,
        Binary("MUL", Const(1, unsigned_fraction), Const(1, unsigned_fraction)),
        Not(product),
        Binary("LT", product, Var("q")),
    ]
    for expr in rejected:
        with pytest.raises(ClassicalTypeError, match="frac_bits"):
            type_of(expr, types)
    with pytest.raises(ClassicalTypeError, match="frac_bits"):
        evaluate(product, {"q": 1}, types)
    with pytest.raises(ClassicalTypeError, match="frac_bits"):
        value_range(product, {}, types)
    with pytest.raises(ClassicalTypeError, match="frac_bits"):
        required_capabilities(product, types)


@pytest.mark.parametrize(
    ("kind", "x_range", "y_range", "expected"),
    [
        (S8, (-10, 20), (3, 7), (-7, 27)),
        (U8, (3, 40), (10, 200), (13, 240)),
        (TimeType(6), (5, 9), (0, 50), (5, 59)),
    ],
)
def test_add_range_is_exact_when_no_wrap(kind, x_range, y_range, expected) -> None:
    reachable = _reachable("ADD", kind, x_range, y_range)
    assert expected == (min(reachable), max(reachable))
    assert _binary_range("ADD", kind, x_range, y_range) == expected


@pytest.mark.parametrize(
    ("kind", "x_range", "y_range", "expected"),
    [
        (S8, (-10, 20), (3, 7), (-17, 17)),
        (U8, (50, 90), (3, 40), (10, 87)),
    ],
)
def test_sub_range_pairs_opposite_bounds(kind, x_range, y_range, expected) -> None:
    reachable = _reachable("SUB", kind, x_range, y_range)
    assert expected == (min(reachable), max(reachable))
    assert _binary_range("SUB", kind, x_range, y_range) == expected


@pytest.mark.parametrize(
    ("kind", "x_range", "y_range", "expected"),
    [
        (S8, (-5, 3), (-4, 6), (-30, 20)),
        (S8, (-6, -2), (-5, 4), (-24, 30)),
        (U8, (2, 5), (3, 40), (6, 200)),
        (BIT, (0, 1), (0, 1), (0, 1)),
    ],
)
def test_mul_range_takes_extreme_corner_products(kind, x_range, y_range, expected) -> None:
    reachable = _reachable("MUL", kind, x_range, y_range)
    assert expected == (min(reachable), max(reachable))
    assert _binary_range("MUL", kind, x_range, y_range) == expected


@pytest.mark.parametrize(
    ("op", "kind", "x_range", "y_range", "expected"),
    [
        ("ADD", U8, (0, 100), (200, 200), (200, 300)),
        ("ADD", U8, (0, 55), (200, 200), (200, 255)),
        ("SUB", U8, (0, 5), (10, 10), (-10, -5)),
        ("ADD", S8, (100, 120), (0, 10), (100, 130)),
        ("SUB", S8, (-128, -120), (1, 1), (-129, -121)),
        ("SUB", S8, (-127, -120), (1, 1), (-128, -121)),
        ("MUL", S8, (10, 20), (10, 10), (100, 200)),
        ("ADD", TimeType(4), (8, 9), (8, 8), (16, 17)),
        ("ADD", BIT, (0, 1), (0, 1), (0, 2)),
    ],
)
def test_range_is_unwrapped_when_result_leaves_declared_range(
    op, kind, x_range, y_range, expected
) -> None:
    # 越出声明范围时返回不回绕的数学区间，目标侧据此判定溢出；恰好到 255 与 -128 的用例不越界。
    unwrapped = {
        ARITHMETIC[op](a, b)
        for a in range(x_range[0], x_range[1] + 1)
        for b in range(y_range[0], y_range[1] + 1)
    }
    assert expected == (min(unwrapped), max(unwrapped))
    assert _binary_range(op, kind, x_range, y_range) == expected


def test_comparison_and_bit_logic_ranges_are_zero_to_one() -> None:
    for op in COMPARISONS:
        assert _binary_range(op, S8, (50, 60), (-20, -10)) == (0, 1)
        assert _binary_range(op, U8, (7, 7), (7, 7)) == (0, 1)
    for op in BITWISE:
        assert _binary_range(op, BIT, (0, 1), (1, 1)) == (0, 1)
        # 字的位运算取声明类型的全范围。
        assert _binary_range(op, U8, (3, 4), (5, 6)) == (0, 255)
        assert _binary_range(op, S8, (3, 4), (5, 6)) == (-128, 127)


@pytest.mark.parametrize(
    ("kind", "operand_range", "expected"),
    [
        (S8, (-10, 20), (-21, 9)),
        (U8, (3, 7), (248, 252)),
        (TimeType(4), (0, 5), (10, 15)),
        (BIT, (0, 0), (1, 1)),
        (BIT, (0, 1), (0, 1)),
    ],
)
def test_not_range_reflects_operand_range(kind, operand_range, expected) -> None:
    width, signed = _width_and_sign(kind)
    low, high = operand_range
    flipped = {_wrap(~a, width, signed) for a in range(low, high + 1)}
    assert expected == (min(flipped), max(flipped))
    assert value_range(Not(Var("x")), {"x": operand_range}, {"x": kind}) == expected


def test_variable_ranges_are_validated_and_default_to_declared_range() -> None:
    types = {"x": S8, "y": S8, "u": U8}
    assert value_range(Const(-7, S8), {}, types) == (-7, -7)
    assert value_range(Var("x"), {"x": (-3, 9)}, types) == (-3, 9)
    # 未给区间的变量取声明类型的全范围。
    assert value_range(Var("x"), {}, types) == (-128, 127)
    assert value_range(Var("u"), {}, types) == (0, 255)
    # 缺省区间的变量参与运算时，结果仍是不回绕的数学区间。
    assert value_range(Binary("ADD", Var("u"), Const(1, U8)), {}, types) == (1, 256)
    with pytest.raises(ValueError, match="empty"):
        value_range(Var("x"), {"x": (5, 1)}, types)
    with pytest.raises(ValueError, match="empty"):
        value_range(Binary("LT", Var("x"), Var("y")), {"x": (5, 1)}, types)
    for bad in ((-129, 0), (0, 128)):
        with pytest.raises(ClassicalTypeError, match="does not fit"):
            value_range(Var("x"), {"x": bad}, types)
    with pytest.raises(ClassicalTypeError, match="does not fit"):
        value_range(Binary("AND", Var("u"), Var("u")), {"u": (-1, 3)}, types)
    with pytest.raises(ClassicalTypeError, match="one type"):
        value_range(Binary("ADD", Var("x"), Var("u")), {}, types)
    with pytest.raises(ClassicalTypeError, match="'z'"):
        value_range(Var("z"), {"z": (0, 1)}, types)


def test_nested_ranges_use_inner_results() -> None:
    types = {"x": S8, "y": S8, "u": U8}
    ranges = {"x": (-3, 4), "y": (1, 2), "u": (0, 100)}
    scaled = Binary("ADD", Binary("MUL", Var("x"), Const(2, S8)), Var("y"))
    assert value_range(scaled, ranges, types) == (-5, 10)
    # 内层越界时返回数学区间 [200, 300]，外层取反按 255 - x 反射这个区间。
    overflowing = Not(Binary("ADD", Var("u"), Const(200, U8)))
    assert value_range(overflowing, ranges, types) == (-45, 55)
    flags = Binary("XOR", Binary("LT", Var("x"), Var("y")), Not(Binary("EQ", Var("x"), Var("y"))))
    assert value_range(flags, ranges, types) == (0, 1)


def test_required_capabilities_lists_operations_with_operand_types() -> None:
    t4 = TimeType(4)
    types = {"x": S8, "y": S8, "t": t4, "p": BIT, "u": U8}
    expr = Binary(
        "OR",
        Binary("LT", Var("x"), Var("y")),
        Not(Binary("EQ", Binary("ADD", Var("t"), Const(1, t4)), Var("t"))),
    )
    found = required_capabilities(expr, types)
    assert type(found) is frozenset
    assert found == frozenset(
        {
            ("OR", "BitType"),
            ("LT", "FixedType"),
            ("NOT", "BitType"),
            ("EQ", "TimeType"),
            ("ADD", "TimeType"),
        }
    )
    words = Not(Binary("MUL", Binary("XOR", Var("u"), Var("u")), Var("u")))
    assert required_capabilities(words, types) == frozenset(
        {("NOT", "FixedType"), ("MUL", "FixedType"), ("XOR", "FixedType")}
    )
    repeated = Binary("ADD", Binary("ADD", Var("u"), Var("u")), Var("u"))
    assert required_capabilities(repeated, types) == frozenset({("ADD", "FixedType")})
    assert required_capabilities(Var("p"), types) == frozenset()
    assert required_capabilities(Const(3, U8), types) == frozenset()
    with pytest.raises(ClassicalTypeError, match="one type"):
        required_capabilities(Binary("ADD", Var("x"), Var("u")), types)


def test_fproc_register_keeps_kind_and_key() -> None:
    """两种值来源都可构造，key 按原样保存，对象冻结且按值相等。"""
    measured = FprocRegister("measurement", " m0 ")
    external = FprocRegister("extern", "读出-0")
    assert (measured.kind, measured.key) == ("measurement", " m0 ")
    assert (external.kind, external.key) == ("extern", "读出-0")
    assert type(measured.key) is str and type(external.kind) is str
    assert measured == FprocRegister("measurement", " m0 ")
    assert measured != FprocRegister("extern", " m0 ")
    assert hash(measured) == hash(FprocRegister("measurement", " m0 "))
    with pytest.raises(dataclasses.FrozenInstanceError):
        measured.key = "m1"  # type: ignore[misc]


@pytest.mark.parametrize("kind", ["register", "Measurement", "EXTERN", "meas", "measurement ", ""])
def test_fproc_register_rejects_unknown_kinds(kind: str) -> None:
    """kind 精确匹配两个取值：大小写、前缀与首尾空白都不放宽。"""
    assert FprocRegister("measurement", "m0").kind == "measurement"
    with pytest.raises(ValueError, match="kind"):
        FprocRegister(kind, "m0")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("key", "error"),
    [("", ValueError), ("   ", ValueError), (7, TypeError), (None, TypeError), (b"m0", TypeError)],
)
def test_fproc_register_rejects_blank_or_non_text_keys(key: object, error: type) -> None:
    """key 必须是非空白文本：空白串抛 ``ValueError``，非 ``str`` 抛 ``TypeError``。"""
    assert FprocRegister("extern", "m0").key == "m0"
    with pytest.raises(error, match="key") as raised:
        FprocRegister("extern", key)  # type: ignore[arg-type]
    other = TypeError if error is ValueError else ValueError
    assert not isinstance(raised.value, other)


# ---- 构造时的整数规则 ----


class _Index:
    """只实现 ``__index__`` 的整数对象。"""

    def __init__(self, value: int) -> None:
        self._value = value

    def __index__(self) -> int:
        return self._value

    def __lt__(self, other: int) -> bool:
        return self._value < other

    def __le__(self, other: int) -> bool:
        return self._value <= other

    def __ge__(self, other: int) -> bool:
        return self._value >= other


@pytest.mark.parametrize(
    ("build", "field", "expected"),
    [
        pytest.param(lambda: Const(True, BIT), "value", 1, id="boolean-value"),  # type: ignore[arg-type]
        pytest.param(lambda: Const(_Index(7), U8), "value", 7, id="index-value"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(True, 0), "width", 1, id="boolean-width"),
        pytest.param(lambda: FixedType(_Index(8), 0), "width", 8, id="index-width"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, _Index(3)), "frac_bits", 3, id="index-fraction"),  # type: ignore[arg-type]
        pytest.param(lambda: TimeType(_Index(5)), "width", 5, id="index-time-width"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, 0, 1), "signed", True, id="signed-one"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, 0, 0), "signed", False, id="signed-zero"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, 0, _Index(0)), "signed", False, id="signed-index"),  # type: ignore[arg-type]
    ],
)
def test_integer_like_fields_are_stored_as_integers(build, field: str, expected) -> None:
    """相等的节点须有相同的字段类型，否则写出的文本与字节不同。"""
    stored = getattr(build(), field)
    assert (type(stored), stored) == (type(expected), expected)


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(lambda: Const(1.0, BIT), id="float-value"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8.0, 0), id="float-width"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, 0.0), id="float-fraction"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, 0, 1.0), id="float-signed"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, 0, "no"), id="text-signed"),  # type: ignore[arg-type]
        pytest.param(lambda: FixedType(8, 0, None), id="none-signed"),  # type: ignore[arg-type]
        pytest.param(lambda: TimeType(4.0), id="float-time-width"),  # type: ignore[arg-type]
    ],
)
def test_non_integer_fields_are_rejected(build) -> None:
    with pytest.raises(TypeError, match="cannot be interpreted as an integer"):
        build()


@pytest.mark.parametrize(
    "signed",
    [
        pytest.param(2, id="two"),
        pytest.param(-1, id="minus-one"),
        pytest.param(10**5000, id="many-digits"),
    ],
)
def test_signedness_outside_zero_and_one_is_rejected(signed: int) -> None:
    with pytest.raises(ClassicalTypeError, match="signed must be 0 or 1"):
        FixedType(8, 0, signed)  # type: ignore[arg-type]


# ---- 范围检查不构造 2 的位宽次幂 ----


@pytest.mark.parametrize(
    ("kind", "low", "high"),
    [
        (FixedType(1, 0, True), -1, 0),
        (FixedType(2, 0, True), -2, 1),
        (FixedType(3, 0, True), -4, 3),
        (FixedType(1, 0, False), 0, 1),
        (FixedType(2, 0, False), 0, 3),
        (FixedType(3, 0, False), 0, 7),
        (TimeType(1), 0, 1),
        (TimeType(2), 0, 3),
        (TimeType(3), 0, 7),
        (BIT, 0, 1),
    ],
)
def test_every_small_constant_is_checked_against_hand_written_bounds(kind, low, high) -> None:
    for value in range(-10, 11):
        if low <= value <= high:
            assert Const(value, kind).value == value
        else:
            with pytest.raises(ClassicalTypeError, match="does not fit"):
                Const(value, kind)


_HUGE_WIDTH_SCRIPT = """
import resource, sys
resource.setrlimit(resource.RLIMIT_AS, (4 << 30, 4 << 30))
from qaiji.core.classical_expr import ClassicalTypeError, Const, FixedType, TimeType
base, exponent = map(int, sys.argv[1:])
width = base**exponent
signed, unsigned, time = FixedType(width, 0), FixedType(width, 0, False), TimeType(width)
for value, kind in ((5, signed), (-5, signed), (5, unsigned), (5, time), (-1, unsigned), (-1, time)):
    try:
        print("accepted", Const(value, kind).value)
    except Exception as error:
        print(type(error).__name__)
"""


@pytest.mark.parametrize("exponent", [18, 30, 5000])
def test_huge_widths_are_checked_without_building_bounds(exponent: int) -> None:
    """超大位宽在限制内存与时间的子进程中检查，失败时不影响测试进程。"""
    finished = subprocess.run(
        [sys.executable, "-c", _HUGE_WIDTH_SCRIPT, "10", str(exponent)],
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    assert finished.stdout.splitlines() == [
        "accepted 5",
        "accepted -5",
        "accepted 5",
        "accepted 5",
        "ClassicalTypeError",
        "ClassicalTypeError",
    ]


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        pytest.param(2**64, "18446744073709551616", id="65-bits"),
        pytest.param(10**5000, "16610-bit", id="many-digits"),
        pytest.param(-(10**5000), "16610-bit", id="many-negative-digits"),
    ],
)
def test_range_error_omits_the_bounds_and_survives_huge_values(value: int, shown: str) -> None:
    with pytest.raises(ClassicalTypeError, match="does not fit") as raised:
        Const(value, FixedType(64, 0, False))
    assert shown in str(raised.value)
    # 无符号 64 位的上界。
    assert "18446744073709551615" not in str(raised.value)


def test_fproc_register_is_exported_from_core() -> None:
    """``qaiji.core`` 导出的就是本模块中的同一个类。"""
    import qaiji.core

    assert qaiji.core.FprocRegister is FprocRegister
    assert "FprocRegister" in qaiji.core.__all__
