# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""经典表达式的类型、节点、类型推导、参照求值器、区间分析与能力查询。

值是声明类型的存储码（整数），有符号类型的值直接取负数。取值范围只由宽度与有无
符号决定，``frac_bits`` 只记录小数位数，不改变范围。字运算按声明宽度做补码回绕，
比较运算按数学值求值，结果为 ``BitType`` 的 0 或 1。存储码直接相乘不等于定点乘积，
所以 ``frac_bits > 0`` 的 ``MUL`` 被拒收。能否降级到某个目标由目标判定，本模块
不按目标能力拒收运算。
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Literal, get_args

from qaiji.exceptions import QaijiIRError

__all__ = [
    "Binary",
    "BinaryOp",
    "BitType",
    "ClassicalExpr",
    "ClassicalType",
    "ClassicalTypeError",
    "Const",
    "FixedType",
    "FprocRegister",
    "Not",
    "TimeType",
    "Var",
    "evaluate",
    "required_capabilities",
    "type_of",
    "value_range",
]


class ClassicalTypeError(QaijiIRError, TypeError):
    """经典表达式的操作数类型不一致、变量未声明，或值超出声明类型的范围。"""


def _store_integers(instance: object, *names: str) -> None:
    """把冻结实例的整数类字段存为 ``int``，非整数抛 ``TypeError``。"""
    for name in names:
        object.__setattr__(instance, name, operator.index(getattr(instance, name)))


def _shown(value: int) -> str:
    """返回消息中的整数；长整数只写位数，因为解释器限制十进制转换的长度。"""
    bits = value.bit_length()
    return str(value) if bits <= 256 else f"<{bits}-bit integer>"


@dataclass(frozen=True, slots=True)
class BitType:
    """单个比特，取值 0 或 1。"""


@dataclass(frozen=True, slots=True)
class FixedType:
    """定点字。``width`` 为总位宽，``frac_bits`` 为其中的小数位数。

    Example:
        >>> FixedType(8, 0).signed
        True

    Raises:
        TypeError: 某个字段不是整数。
        ValueError: ``width`` 小于 1，或 ``frac_bits`` 为负。
        ClassicalTypeError: ``signed`` 不等于 0 或 1。
    """

    width: int
    frac_bits: int
    signed: bool = True

    def __post_init__(self) -> None:
        _store_integers(self, "width", "frac_bits", "signed")
        if self.width < 1:
            raise ValueError(f"width must be at least 1, got {_shown(self.width)}")
        if self.frac_bits < 0:
            raise ValueError(f"frac_bits must not be negative, got {_shown(self.frac_bits)}")
        if self.signed not in (0, 1):
            raise ClassicalTypeError(f"signed must be 0 or 1, got {_shown(self.signed)}")
        object.__setattr__(self, "signed", bool(self.signed))


@dataclass(frozen=True, slots=True)
class TimeType:
    """无符号时间字，单位为 ns 整数。

    Raises:
        TypeError: ``width`` 不是整数。
        ValueError: ``width`` 小于 1。
    """

    width: int

    def __post_init__(self) -> None:
        _store_integers(self, "width")
        if self.width < 1:
            raise ValueError(f"width must be at least 1, got {_shown(self.width)}")


ClassicalType = BitType | FixedType | TimeType
BinaryOp = Literal["ADD", "SUB", "MUL", "AND", "OR", "XOR", "EQ", "NE", "LT", "LE", "GT", "GE"]

# 比较按数学含义命名：LT 为 <，LE 为 <=。目标 ISA 的助记符映射由目标负责。
_COMPARISONS: dict[str, Callable[[int, int], bool]] = {
    "EQ": operator.eq,
    "NE": operator.ne,
    "LT": operator.lt,
    "LE": operator.le,
    "GT": operator.gt,
    "GE": operator.ge,
}
_ARITHMETIC: dict[str, Callable[[int, int], int]] = {
    "ADD": operator.add,
    "SUB": operator.sub,
    "MUL": operator.mul,
}
_WORD_OPERATIONS: dict[str, Callable[[int, int], int]] = {
    **_ARITHMETIC,
    "AND": operator.and_,
    "OR": operator.or_,
    "XOR": operator.xor,
}


def _width(kind: ClassicalType) -> int:
    """返回类型的位宽，比特为 1。"""
    return 1 if isinstance(kind, BitType) else kind.width


def _bounds(kind: ClassicalType) -> tuple[int, int]:
    """返回类型可表示的闭区间。只有有符号定点字含负数。"""
    width = _width(kind)
    if isinstance(kind, FixedType) and kind.signed:
        return -(1 << (width - 1)), (1 << (width - 1)) - 1
    return 0, (1 << width) - 1


def _check_fits(value: int, kind: ClassicalType) -> None:
    """值超出类型范围时抛 ``ClassicalTypeError``。只比较位数，所以位宽不受内存限制。"""
    code = operator.index(value)
    signed = isinstance(kind, FixedType) and kind.signed
    width = _width(kind)
    magnitude = ~code if signed and code < 0 else code
    if magnitude < 0 or magnitude.bit_length() > width - signed:
        raise ClassicalTypeError(
            f"value {_shown(code)} does not fit {'signed' if signed else 'unsigned'} "
            f"{type(kind).__name__} of width {_shown(width)}"
        )


def _wrap(value: int, kind: ClassicalType) -> int:
    """按类型位宽做补码回绕，再按有无符号解释。"""
    low, _ = _bounds(kind)
    return (value - low) % (1 << _width(kind)) + low


@dataclass(frozen=True, slots=True)
class Const:
    """常量。``value`` 为存储码，构造时检查是否在 ``type`` 的范围内。

    Raises:
        TypeError: ``value`` 不是整数。
        ClassicalTypeError: ``value`` 超出 ``type`` 的范围。
    """

    value: int
    type: ClassicalType

    def __post_init__(self) -> None:
        _store_integers(self, "value")
        _check_fits(self.value, self.type)


@dataclass(frozen=True, slots=True)
class Var:
    """按名引用的变量。类型与取值分别由 ``types`` 与 ``env`` 映射给出。"""

    name: str


@dataclass(frozen=True, slots=True)
class Not:
    """按位取反，结果按操作数类型回绕。对比特即逻辑非。"""

    operand: ClassicalExpr


@dataclass(frozen=True, slots=True)
class Binary:
    """二元运算。两个操作数的类型必须完全相等。

    Raises:
        ValueError: ``op`` 不在 ``BinaryOp`` 中。
    """

    op: BinaryOp
    lhs: ClassicalExpr
    rhs: ClassicalExpr

    def __post_init__(self) -> None:
        if self.op not in get_args(BinaryOp):
            raise ValueError(f"unknown classical operator {self.op!r}")


ClassicalExpr = Const | Var | Not | Binary

FprocKind = Literal["measurement", "extern"]


@dataclass(frozen=True, slots=True)
class FprocRegister:
    """反馈处理器寄存器中一个值的来源。

    ``kind`` 为 ``"measurement"`` 时，``key`` 是产生该值的测量事件 id；为
    ``"extern"`` 时，``key`` 是外部调用 id。寄存器槽号由目标绑定，不在此记录。
    ``key`` 按原样保存，不去首尾空白。

    Example:
        >>> FprocRegister("measurement", "m0").kind
        'measurement'

    Raises:
        ValueError: ``kind`` 不是两个取值之一（精确匹配），或 ``key`` 为空白文本。
        TypeError: ``key`` 不是 ``str``。
    """

    kind: FprocKind
    key: str

    def __post_init__(self) -> None:
        if self.kind not in get_args(FprocKind):
            raise ValueError(
                f"FPROC register kind must be 'measurement' or 'extern', got {self.kind!r}"
            )
        if not isinstance(self.key, str):
            raise TypeError(f"FPROC register key must be str, got {type(self.key).__name__}")
        if not self.key.strip():
            raise ValueError("FPROC register key must be nonblank text")


def type_of(expr: ClassicalExpr, types: Mapping[str, ClassicalType]) -> ClassicalType:
    """推导表达式的类型。

    Args:
        expr: 待推导的表达式。
        types: 变量名到声明类型的映射。

    Returns:
        比较运算返回 ``BitType``；其余运算返回操作数类型。

    Raises:
        ClassicalTypeError: 变量未声明；某个二元运算的两个操作数类型不同；或 ``MUL``
            的操作数是 ``frac_bits > 0`` 的定点字。
    """
    match expr:
        case Const():
            return expr.type
        case Var():
            if expr.name not in types:
                raise ClassicalTypeError(f"variable {expr.name!r} has no declared type")
            return types[expr.name]
        case Not():
            return type_of(expr.operand, types)
        case Binary():
            lhs, rhs = type_of(expr.lhs, types), type_of(expr.rhs, types)
            if lhs != rhs:
                raise ClassicalTypeError(
                    f"operator {expr.op} needs operands of one type, got {lhs} and {rhs}"
                )
            if expr.op == "MUL" and isinstance(lhs, FixedType) and lhs.frac_bits > 0:
                raise ClassicalTypeError(
                    f"operator MUL does not support fixed-point operands with frac_bits > 0, "
                    f"got {lhs}"
                )
            return BitType() if expr.op in _COMPARISONS else lhs
    raise TypeError(f"not a classical expression: {expr!r}")


def evaluate(
    expr: ClassicalExpr, env: Mapping[str, int], types: Mapping[str, ClassicalType]
) -> int:
    """参照求值器：按声明宽度做补码回绕，比较按数学值。

    Args:
        expr: 待求值的表达式。
        env: 变量名到存储码的映射。
        types: 变量名到声明类型的映射。

    Returns:
        表达式的值（存储码）。比较运算返回 0 或 1。

    Raises:
        ClassicalTypeError: 类型推导失败，或变量值超出其声明类型的范围。
        ValueError: 某个变量在 ``env`` 中没有值。
    """
    type_of(expr, types)
    return _evaluate(expr, env, types)


def _evaluate(
    expr: ClassicalExpr, env: Mapping[str, int], types: Mapping[str, ClassicalType]
) -> int:
    """对已通过类型推导的表达式递归求值。"""
    match expr:
        case Const():
            return expr.value
        case Var():
            if expr.name not in env:
                raise ValueError(f"variable {expr.name!r} has no value")
            value = env[expr.name]
            _check_fits(value, types[expr.name])
            return value
        case Not():
            return _wrap(~_evaluate(expr.operand, env, types), type_of(expr.operand, types))
        case Binary():
            lhs = _evaluate(expr.lhs, env, types)
            rhs = _evaluate(expr.rhs, env, types)
            if expr.op in _COMPARISONS:
                return int(_COMPARISONS[expr.op](lhs, rhs))
            result = _WORD_OPERATIONS[expr.op](lhs, rhs)
            return _wrap(result, type_of(expr.lhs, types))
    raise TypeError(f"not a classical expression: {expr!r}")


def value_range(
    expr: ClassicalExpr,
    ranges: Mapping[str, tuple[int, int]],
    types: Mapping[str, ClassicalType],
) -> tuple[int, int]:
    """求表达式在给定变量区间下不回绕的数学闭区间。

    ``ADD``、``SUB``、``MUL`` 取操作数区间端点组合的最小与最大结果。结果越出声明范围
    时原样返回，不加宽、不夹到边界、不回绕，也不抛错；调用方据此判定字运算是否溢出。
    比较运算返回 ``(0, 1)``。``AND``、``OR``、``XOR`` 返回声明类型的全范围，对比特即
    ``(0, 1)``。``Not`` 返回操作数区间按 ``下界 + 上界 - x`` 反射后的区间。

    可靠性条件：每个字子表达式的区间都在其声明范围内时，返回值包含 ``evaluate``
    在给定变量区间内的全部结果。条件不成立时，返回值不是求值结果的界，因为求值会按
    声明宽度回绕。

    Args:
        expr: 待分析的表达式。
        ranges: 变量名到闭区间 ``(low, high)`` 的映射。未给出的变量取声明类型的全范围。
        types: 变量名到声明类型的映射。

    Returns:
        闭区间 ``(low, high)``。

    Raises:
        ClassicalTypeError: 类型推导失败，或某个变量区间的端点超出其声明类型的范围。
        ValueError: 某个变量区间的 ``low`` 大于 ``high``。
    """
    type_of(expr, types)
    return _range(expr, ranges, types)


def _range(
    expr: ClassicalExpr,
    ranges: Mapping[str, tuple[int, int]],
    types: Mapping[str, ClassicalType],
) -> tuple[int, int]:
    """对已通过类型推导的表达式递归求区间。"""
    match expr:
        case Const():
            return expr.value, expr.value
        case Var():
            kind = types[expr.name]
            if expr.name not in ranges:
                return _bounds(kind)
            low, high = ranges[expr.name]
            if low > high:
                raise ValueError(f"range of {expr.name!r} is empty: [{low}, {high}]")
            _check_fits(low, kind)
            _check_fits(high, kind)
            return low, high
        case Not():
            floor, ceiling = _bounds(type_of(expr.operand, types))
            low, high = _range(expr.operand, ranges, types)
            return floor + ceiling - high, floor + ceiling - low
        case Binary():
            # 先求两个操作数的区间，使比较与位运算内部的非法变量区间也被拒收。
            lhs = _range(expr.lhs, ranges, types)
            rhs = _range(expr.rhs, ranges, types)
            if expr.op in _COMPARISONS:
                return 0, 1
            floor, ceiling = _bounds(type_of(expr.lhs, types))
            if expr.op not in _ARITHMETIC:
                return floor, ceiling
            corners = [_ARITHMETIC[expr.op](a, b) for a in lhs for b in rhs]
            return min(corners), max(corners)
    raise TypeError(f"not a classical expression: {expr!r}")


def required_capabilities(
    expr: ClassicalExpr, types: Mapping[str, ClassicalType]
) -> frozenset[tuple[str, str]]:
    """列出表达式用到的运算与操作数类型，供目标判定能否降级。

    Args:
        expr: 待查询的表达式。
        types: 变量名到声明类型的映射。

    Returns:
        ``(运算名, 操作数类型的类名)`` 的集合。运算名取 ``Binary.op``，``Not`` 记为
        ``"NOT"``。比较运算记操作数类型，不记结果类型。常量与变量不贡献元素。

    Raises:
        ClassicalTypeError: 类型推导失败。
    """
    type_of(expr, types)
    return frozenset(_capabilities(expr, types))


def _capabilities(
    expr: ClassicalExpr, types: Mapping[str, ClassicalType]
) -> Iterator[tuple[str, str]]:
    """逐个产出表达式树中每个运算节点的 ``(运算名, 操作数类型的类名)``。"""
    match expr:
        case Not():
            yield "NOT", type(type_of(expr.operand, types)).__name__
            yield from _capabilities(expr.operand, types)
        case Binary():
            yield expr.op, type(type_of(expr.lhs, types)).__name__
            yield from _capabilities(expr.lhs, types)
            yield from _capabilities(expr.rhs, types)
