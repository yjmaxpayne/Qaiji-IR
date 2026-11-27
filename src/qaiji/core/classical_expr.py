# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""经典表达式的类型、节点、类型推导与参照求值器。

值是声明类型的存储码（整数），有符号类型的值直接取负数。取值范围只由宽度与有无
符号决定，``frac_bits`` 只记录小数位数，不改变范围。字运算按声明宽度做补码回绕，
比较运算按数学值求值，结果为 ``BitType`` 的 0 或 1。能否降级到某个目标由目标判定，
本模块不按目标能力拒收运算。
"""

from __future__ import annotations

import operator
from collections.abc import Callable, Mapping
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
    "Not",
    "TimeType",
    "Var",
    "evaluate",
    "type_of",
]


class ClassicalTypeError(QaijiIRError, TypeError):
    """经典表达式的操作数类型不一致、变量未声明，或值超出声明类型的范围。"""


@dataclass(frozen=True, slots=True)
class BitType:
    """单个比特，取值 0 或 1。"""


@dataclass(frozen=True, slots=True)
class FixedType:
    """定点字。``width`` 为总位宽，``frac_bits`` 为其中的小数位数。

    Example:
        >>> FixedType(8, 0).signed
        True
    """

    width: int
    frac_bits: int
    signed: bool = True

    def __post_init__(self) -> None:
        if self.width < 1:
            raise ValueError(f"width must be at least 1, got {self.width}")
        if self.frac_bits < 0:
            raise ValueError(f"frac_bits must not be negative, got {self.frac_bits}")


@dataclass(frozen=True, slots=True)
class TimeType:
    """无符号时间字，单位为 ns 整数。"""

    width: int

    def __post_init__(self) -> None:
        if self.width < 1:
            raise ValueError(f"width must be at least 1, got {self.width}")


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
_WORD_OPERATIONS: dict[str, Callable[[int, int], int]] = {
    "ADD": operator.add,
    "SUB": operator.sub,
    "MUL": operator.mul,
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
    """值超出类型范围时抛 ``ClassicalTypeError``。"""
    low, high = _bounds(kind)
    if not low <= value <= high:
        raise ClassicalTypeError(f"value {value} does not fit {kind} (range [{low}, {high}])")


def _wrap(value: int, kind: ClassicalType) -> int:
    """按类型位宽做补码回绕，再按有无符号解释。"""
    low, _ = _bounds(kind)
    return (value - low) % (1 << _width(kind)) + low


@dataclass(frozen=True, slots=True)
class Const:
    """常量。``value`` 为存储码，构造时检查是否在 ``type`` 的范围内。

    Raises:
        ClassicalTypeError: ``value`` 超出 ``type`` 的范围。
    """

    value: int
    type: ClassicalType

    def __post_init__(self) -> None:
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


def type_of(expr: ClassicalExpr, types: Mapping[str, ClassicalType]) -> ClassicalType:
    """推导表达式的类型。

    Args:
        expr: 待推导的表达式。
        types: 变量名到声明类型的映射。

    Returns:
        比较运算返回 ``BitType``；其余运算返回操作数类型。

    Raises:
        ClassicalTypeError: 变量未声明，或某个二元运算的两个操作数类型不同。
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
