# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""用于测量与前馈控制的不可变经典值。"""

from dataclasses import KW_ONLY, dataclass

from qaiji.core.circuit import Gate
from qaiji.core.classical_expr import ClassicalExpr, ClassicalType

__all__ = [
    "ClassicalAssign",
    "ClassicalBit",
    "ClassicalRegister",
    "ClassicalVar",
    "Conditional",
    "Measure",
]


@dataclass(frozen=True)
class ClassicalRegister:
    """一个具名的定宽经典寄存器。"""

    name: str
    size: int

    def __post_init__(self) -> None:
        if not self.name or not self.name.isidentifier():
            raise ValueError("Classical register name must be a non-empty identifier")
        if self.size < 1:
            raise ValueError("Classical register size must be at least one")


@dataclass(frozen=True)
class ClassicalBit:
    """经典寄存器内按下标定位的一个比特。"""

    register: ClassicalRegister
    index: int

    def __post_init__(self) -> None:
        if self.index < 0 or self.index >= self.register.size:
            raise ValueError(
                f"Classical bit index {self.index} is outside register "
                f"{self.register.name!r} of size {self.register.size}"
            )


@dataclass(frozen=True)
class Measure:
    """一次从单个量子比特到单个经典比特的测量。"""

    qubit: int
    target: ClassicalBit

    def __post_init__(self) -> None:
        if self.qubit < 0:
            raise ValueError("Measurement qubit must be non-negative")


@dataclass(frozen=True)
class Conditional:
    """当寄存器（或其中一个比特）等于某个值、或当谓词为 1 时执行的门序列。

    等值形式给出 ``register`` 与 ``value``（可再给 ``bit_index``）；谓词形式只给关键字参数
    ``predicate``，此时 ``register``、``value``、``bit_index`` 都为 ``None``。谓词的类型检查与
    归一化由 :meth:`Circuit.add_conditional` 按电路内的声明完成，本类只检查二者恰好给出其一。

    Example:
        >>> from qaiji.core.classical_expr import Var
        >>> Conditional(None, None, (), predicate=Var("c[0]")).register is None
        True

    Raises:
        ValueError: 谓词与等值字段同时给出；两种形式都未给出；或等值字段越界。
    """

    register: ClassicalRegister | None
    value: int | None
    body: tuple[Gate, ...]
    bit_index: int | None = None
    """被比较的比特下标；``None`` 表示比较整个寄存器。1 位寄存器上的 0 归一为 ``None``。"""
    _: KW_ONLY
    predicate: ClassicalExpr | None = None
    """结果类型须为 ``BitType`` 的经典表达式；``None`` 表示等值形式。"""

    def __post_init__(self) -> None:
        body = tuple(self.body)
        object.__setattr__(self, "body", body)
        if self.predicate is not None:
            if (self.register, self.value, self.bit_index) != (None, None, None):
                raise ValueError(
                    "Conditional takes either a predicate or a register value, not both"
                )
        elif self.register is None or self.value is None:
            raise ValueError("Conditional needs a register and a value, or a predicate")
        elif self.value < 0:
            raise ValueError("Conditional value must be non-negative")
        elif self.bit_index is not None:
            if not 0 <= self.bit_index < self.register.size:
                raise ValueError(
                    f"Conditional bit index {self.bit_index} is outside register "
                    f"{self.register.name!r} of size {self.register.size}"
                )
            if self.value not in (0, 1):
                raise ValueError("Bit-level conditional value must be 0 or 1")
            if self.register.size == 1:
                object.__setattr__(self, "bit_index", None)
        if any(not isinstance(operation, Gate) for operation in body):
            raise ValueError("Conditional body may only contain gates")


@dataclass(frozen=True)
class ClassicalVar:
    """电路内声明的一个具名经典变量。

    名字须是标识符，所以不会与比特引用 ``名[i]`` 混淆。

    Example:
        >>> from qaiji.core.classical_expr import BitType
        >>> ClassicalVar("s", BitType()).name
        's'

    Raises:
        TypeError: 名字不是 ``str``，或类型不是 ``BitType``、``FixedType`` 或 ``TimeType``。
        ValueError: 名字不是非空标识符。
    """

    name: str
    type: ClassicalType

    def __post_init__(self) -> None:
        if not isinstance(self.name, str):
            raise TypeError(
                f"Classical variable name must be a str, got {type(self.name).__name__}"
            )
        if not isinstance(self.type, ClassicalType):
            raise TypeError(
                f"Classical variable type must be a classical type, got {type(self.type).__name__}"
            )
        if not self.name or not self.name.isidentifier():
            raise ValueError("Classical variable name must be a non-empty identifier")


@dataclass(frozen=True)
class ClassicalAssign:
    """把一个经典表达式的值写入已声明的经典变量。

    目标名与表达式的类型由 :meth:`Circuit.add_classical_assign` 按电路内的声明检查。

    Example:
        >>> from qaiji.core.classical_expr import Var
        >>> ClassicalAssign("s", Var("c[0]")).target
        's'
    """

    target: str
    expr: ClassicalExpr
