# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""不可变的门值对象，以及电路级的量子容器。"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from enum import Enum
from typing import TYPE_CHECKING

from qaiji.constants import DEFAULT_TOLERANCE

if TYPE_CHECKING:
    from qaiji.core.classical import (
        ClassicalAssign,
        ClassicalRegister,
        ClassicalVar,
        Conditional,
        Measure,
    )
    from qaiji.core.classical_expr import ClassicalExpr, ClassicalType

__all__ = [
    "CANONICAL_ALIASES",
    "PARAM_REQUIREMENTS",
    "SINGLE_QUBIT_GATES",
    "TWO_QUBIT_GATES",
    "Circuit",
    "Gate",
    "GateType",
]


class GateType(Enum):
    """电路级 IR 能够表示的门类型。"""

    I = "I"  # noqa: E741 - 恒等门的标准记法
    X = "X"
    Y = "Y"
    Z = "Z"
    H = "H"
    S = "S"
    T = "T"
    RX = "RX"
    RY = "RY"
    RZ = "RZ"
    U3 = "U3"
    CNOT = "CNOT"
    CX = "CX"
    CZ = "CZ"
    SWAP = "SWAP"
    RX90 = "RX90"
    RX180 = "RX180"
    ISWAP = "ISWAP"
    SQISWAP = "SQISWAP"


SINGLE_QUBIT_GATES: frozenset[GateType] = frozenset(
    {
        GateType.I,
        GateType.X,
        GateType.Y,
        GateType.Z,
        GateType.H,
        GateType.S,
        GateType.T,
        GateType.RX,
        GateType.RY,
        GateType.RZ,
        GateType.U3,
        GateType.RX90,
        GateType.RX180,
    }
)
"""恰好作用在一个量子比特上的门类型。"""

TWO_QUBIT_GATES: frozenset[GateType] = frozenset(
    {
        GateType.CNOT,
        GateType.CX,
        GateType.CZ,
        GateType.SWAP,
        GateType.ISWAP,
        GateType.SQISWAP,
    }
)
"""恰好作用在两个不同量子比特上的门类型。"""

PARAM_REQUIREMENTS: dict[GateType, tuple[int, int]] = {
    GateType.I: (0, 0),
    GateType.X: (0, 0),
    GateType.Y: (0, 0),
    GateType.Z: (0, 0),
    GateType.H: (0, 0),
    GateType.S: (0, 0),
    GateType.T: (0, 0),
    GateType.RX: (1, 1),
    GateType.RY: (1, 1),
    GateType.RZ: (1, 1),
    GateType.U3: (3, 3),
    GateType.CNOT: (0, 0),
    GateType.CX: (0, 0),
    GateType.CZ: (0, 0),
    GateType.SWAP: (0, 0),
    GateType.RX90: (1, 1),
    GateType.RX180: (1, 1),
    GateType.ISWAP: (0, 0),
    GateType.SQISWAP: (0, 0),
}
"""每种门类型的参数个数上下界（闭区间）。"""

CANONICAL_ALIASES: dict[GateType, GateType] = {
    GateType.CNOT: GateType.CX,
}
"""结构上不同、但共享同一规范形式的门写法。"""

_ROTATION_GATES = frozenset({GateType.RX, GateType.RY, GateType.RZ})


def _tau_multiple_exponent(theta: float, *, atol: float = DEFAULT_TOLERANCE) -> int | None:
    """当 theta 为 2*pi*k 时返回绕数 k，否则返回 None。

    这是"theta == 0 (mod 2*pi)"这一判断的唯一真相来源：门折叠、注册表中 RZ 的特例、
    保持性相位规则三者都在问同一个问题，绝不能给出不同的答案。用 ``k * tau`` 反推
    残差可以让判据在任意量级下都保持精确，而取模的做法会随 theta 增大不断累积表示
    误差。

    Args:
        theta: 以弧度表示的角度，保持书写时的原值（未预先归一化）。
        atol: 残差的绝对容差。

    Returns:
        绕数 k；theta 不是整圈时返回 None。注意 k == 0 是合法结果：调用方必须用
        ``is not None`` 来判断。
    """
    winding = round(theta / math.tau)
    return winding if abs(theta - winding * math.tau) <= atol else None


@dataclass(frozen=True)
class Gate:
    """作用在一个或多个量子比特上的不可变门。"""

    gate_type: GateType
    qubits: tuple[int, ...]
    params: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        """归一化序列，并拒绝非法的门状态。"""
        object.__setattr__(self, "qubits", tuple(self.qubits))
        object.__setattr__(self, "params", tuple(self.params))

        if not self.qubits:
            raise ValueError("Gate must act on at least one qubit")
        if self.gate_type in SINGLE_QUBIT_GATES and len(self.qubits) != 1:
            raise ValueError(f"Single-qubit gate {self.gate_type.value} requires one qubit")
        if self.gate_type in TWO_QUBIT_GATES and len(self.qubits) != 2:
            raise ValueError(f"Two-qubit gate {self.gate_type.value} requires two qubits")

        minimum, maximum = PARAM_REQUIREMENTS[self.gate_type]
        if not minimum <= len(self.params) <= maximum:
            raise ValueError(
                f"Gate {self.gate_type.value} requires {minimum}-{maximum} parameters, "
                f"got {len(self.params)}"
            )
        if any(not math.isfinite(param) for param in self.params):
            raise ValueError("Gate parameters must be finite")
        if len(self.qubits) != len(set(self.qubits)):
            raise ValueError("Gate qubits must be unique")

    def canonicalize(self) -> Gate:
        """返回规范形式的门，且不改变结构相等性。"""
        gate_type = CANONICAL_ALIASES.get(self.gate_type, self.gate_type)
        params = self.params

        if gate_type in _ROTATION_GATES:
            # 折叠判据读取的是书写时的原始角度：先归一化会让大量级下的整圈被取模
            # 残差掩盖。归一化只施加于存活下来的那个旋转门。
            if _tau_multiple_exponent(params[0]) is not None:
                return Gate(GateType.I, self.qubits)
            params = (params[0] % math.tau, *params[1:])

        return Gate(gate_type, self.qubits, params)


def _node_eq(
    left: Gate | Measure | Conditional | ClassicalAssign,
    right: Gate | Measure | Conditional | ClassicalAssign,
) -> bool:
    """比较操作节点，并在所有门体内部一致地施加容差。"""
    from qaiji.core.classical import ClassicalAssign, Conditional, Measure

    if isinstance(left, Gate) and isinstance(right, Gate):
        return (
            left.gate_type is right.gate_type
            and left.qubits == right.qubits
            and len(left.params) == len(right.params)
            and all(
                abs(left_param - right_param) <= DEFAULT_TOLERANCE
                for left_param, right_param in zip(left.params, right.params, strict=True)
            )
        )
    if isinstance(left, Measure) and isinstance(right, Measure):
        return left == right
    if isinstance(left, ClassicalAssign) and isinstance(right, ClassicalAssign):
        return left == right
    if isinstance(left, Conditional) and isinstance(right, Conditional):
        return (
            left.register == right.register
            and left.value == right.value
            and left.bit_index == right.bit_index
            and left.predicate == right.predicate
            and len(left.body) == len(right.body)
            and all(
                _node_eq(left_gate, right_gate)
                for left_gate, right_gate in zip(left.body, right.body, strict=True)
            )
        )
    return False


class Circuit:
    """定宽量子比特之上的有序操作序列。"""

    __hash__ = None  # type: ignore[assignment]  # 显式声明为不可哈希的值容器。

    def __init__(self, num_qubits: int):
        if num_qubits < 1:
            raise ValueError("Circuit must have at least one qubit")

        self.num_qubits = num_qubits
        self.gates: list[Gate | Measure | Conditional | ClassicalAssign] = []
        self.cregs: list[ClassicalRegister] = []
        self.cvars: list[ClassicalVar] = []

    def _validate_gate_qubits(self, gate: Gate) -> None:
        for qubit in gate.qubits:
            if qubit < 0 or qubit >= self.num_qubits:
                raise ValueError(
                    f"Gate acts on qubit {qubit}, but circuit only has "
                    f"qubits 0-{self.num_qubits - 1}"
                )

    def _has_register(self, register: ClassicalRegister) -> bool:
        return any(existing is register or existing == register for existing in self.cregs)

    def _declared_names(self) -> set[str]:
        return {register.name for register in self.cregs} | {var.name for var in self.cvars}

    def _classical_types(self) -> dict[str, ClassicalType]:
        """返回谓词与赋值可引用的名字到类型的映射。

        整个寄存器按无符号整数字定型（1 位寄存器为 ``BitType``），``名[i]`` 为 ``BitType``，
        经典变量取其声明类型。
        """
        from qaiji.core.classical_expr import BitType, FixedType

        types: dict[str, ClassicalType] = {}
        for register in self.cregs:
            whole = BitType() if register.size == 1 else FixedType(register.size, 0, signed=False)
            types[register.name] = whole
            types.update((f"{register.name}[{i}]", BitType()) for i in range(register.size))
        types.update((variable.name, variable.type) for variable in self.cvars)
        return types

    def _register_reference(self, expr: ClassicalExpr) -> tuple[ClassicalRegister, int | None]:
        """把指向寄存器或其比特的 ``Var`` 解析为 ``(寄存器, 比特下标)``；否则抛 ``LookupError``。"""
        from qaiji.core.classical_expr import Var

        if isinstance(expr, Var):
            for register in self.cregs:
                if expr.name == register.name:
                    return register, None
                for index in range(register.size):
                    if expr.name == f"{register.name}[{index}]":
                        return register, index
        raise LookupError(expr)

    def _normalize_conditional(self, conditional: Conditional) -> Conditional:
        """检查谓词的结果类型，并把「寄存器或比特等于常数」的谓词改写为等值形式。

        归一覆盖 ``Var EQ Const``、``Const EQ Var`` 与单独的比特引用（等价于该比特为 1）。
        其余写法与引用经典变量的谓词保留谓词形式。
        """
        from qaiji.core.classical_expr import Binary, BitType, ClassicalTypeError, Const, type_of

        predicate = conditional.predicate
        if predicate is None:
            return conditional
        kind = type_of(predicate, self._classical_types())
        if kind != BitType():
            raise ClassicalTypeError(f"Conditional predicate must have type BitType, got {kind}")
        candidates = [(predicate, 1)]
        if isinstance(predicate, Binary) and predicate.op == "EQ":
            for side, constant in ((predicate.lhs, predicate.rhs), (predicate.rhs, predicate.lhs)):
                if isinstance(constant, Const):
                    candidates.append((side, constant.value))
        for reference, value in candidates:
            try:
                register, bit_index = self._register_reference(reference)
            except LookupError:
                continue
            return replace(
                conditional, register=register, value=value, bit_index=bit_index, predicate=None
            )
        return conditional

    def add_register(self, register: ClassicalRegister) -> None:
        """追加一个寄存器，同时保证它不与已声明的寄存器或经典变量重名。"""
        if register.name in self._declared_names():
            raise ValueError(f"Classical register {register.name!r} is already declared")
        self.cregs.append(register)

    def add_classical_var(self, variable: ClassicalVar) -> None:
        """声明一个经典变量，同时保证它不与已声明的寄存器或经典变量重名。"""
        if variable.name in self._declared_names():
            raise ValueError(f"Classical variable {variable.name!r} is already declared")
        self.cvars.append(variable)

    def add_gate(self, gate: Gate) -> None:
        """追加一个作用比特落在电路范围内的门。"""
        self._validate_gate_qubits(gate)
        self.gates.append(gate)

    def add_measure(self, measurement: Measure) -> None:
        """追加一次测量，要求比特在范围内且目标寄存器已声明。"""
        if measurement.qubit < 0 or measurement.qubit >= self.num_qubits:
            raise ValueError(
                f"Measurement uses qubit {measurement.qubit}, but circuit only has "
                f"qubits 0-{self.num_qubits - 1}"
            )
        if not self._has_register(measurement.target.register):
            raise ValueError("Measurement target register is not declared by this circuit")
        self.gates.append(measurement)

    def add_conditional(self, conditional: Conditional) -> None:
        """追加一个条件节点，其寄存器须已声明、体内门须在范围内。

        谓词按本电路的寄存器与经典变量做类型检查，恰为「寄存器或比特等于常数」时归一为
        等值形式，所以电路内同一条件只有一种编码。

        Raises:
            ClassicalTypeError: 谓词引用未声明的名字，或其结果类型不是 ``BitType``。
            ValueError: 寄存器未声明，或体内门越界。
        """
        conditional = self._normalize_conditional(conditional)
        if conditional.register is not None and not self._has_register(conditional.register):
            raise ValueError("Conditional register is not declared by this circuit")
        for gate in conditional.body:
            self._validate_gate_qubits(gate)
        self.gates.append(conditional)

    def h(self, qubit: int) -> None:
        """追加一个 Hadamard 门。"""
        self.add_gate(Gate(GateType.H, (qubit,)))

    def x(self, qubit: int) -> None:
        """追加一个 Pauli-X 门。"""
        self.add_gate(Gate(GateType.X, (qubit,)))

    def y(self, qubit: int) -> None:
        """追加一个 Pauli-Y 门。"""
        self.add_gate(Gate(GateType.Y, (qubit,)))

    def z(self, qubit: int) -> None:
        """追加一个 Pauli-Z 门。"""
        self.add_gate(Gate(GateType.Z, (qubit,)))

    def s(self, qubit: int) -> None:
        """追加一个 S 门。"""
        self.add_gate(Gate(GateType.S, (qubit,)))

    def t(self, qubit: int) -> None:
        """追加一个 T 门。"""
        self.add_gate(Gate(GateType.T, (qubit,)))

    def rx(self, qubit: int, angle: float = math.pi) -> None:
        """追加一个绕 X 轴的旋转。"""
        self.add_gate(Gate(GateType.RX, (qubit,), (angle,)))

    def ry(self, qubit: int, angle: float) -> None:
        """追加一个绕 Y 轴的旋转。"""
        self.add_gate(Gate(GateType.RY, (qubit,), (angle,)))

    def rz(self, qubit: int, angle: float) -> None:
        """追加一个绕 Z 轴的旋转。"""
        self.add_gate(Gate(GateType.RZ, (qubit,), (angle,)))

    def rx90(self, qubit: int, phase: float = 0.0) -> None:
        """追加一个带相位参数的四分之一圈 X 门。"""
        self.add_gate(Gate(GateType.RX90, (qubit,), (phase,)))

    def rx180(self, qubit: int, phase: float = 0.0) -> None:
        """追加一个带相位参数的半圈 X 门。"""
        self.add_gate(Gate(GateType.RX180, (qubit,), (phase,)))

    def u3(self, qubit: int, theta: float, phi: float, lam: float) -> None:
        """追加一个通用单比特门。"""
        self.add_gate(Gate(GateType.U3, (qubit,), (theta, phi, lam)))

    def cnot(self, control: int, target: int) -> None:
        """追加一个受控非门。"""
        self.add_gate(Gate(GateType.CNOT, (control, target)))

    def cx(self, control: int, target: int) -> None:
        """追加一个受控 X 门。"""
        self.add_gate(Gate(GateType.CX, (control, target)))

    def cz(self, control: int, target: int) -> None:
        """追加一个受控 Z 门。"""
        self.add_gate(Gate(GateType.CZ, (control, target)))

    def add_classical_assign(self, assign: ClassicalAssign) -> None:
        """追加一次经典赋值，其目标须是已声明的经典变量，表达式类型须与目标类型相同。

        Raises:
            ValueError: 目标不是已声明的经典变量。
            ClassicalTypeError: 表达式引用未声明的名字，或其类型与目标类型不同。
        """
        from qaiji.core.classical_expr import ClassicalTypeError, type_of

        variable = next((var for var in self.cvars if var.name == assign.target), None)
        if variable is None:
            raise ValueError(
                f"Assignment target {assign.target!r} is not a declared classical variable"
            )
        kind = type_of(assign.expr, self._classical_types())
        if kind != variable.type:
            raise ClassicalTypeError(
                f"Assignment to {assign.target!r} needs type {variable.type}, got {kind}"
            )
        self.gates.append(assign)

    def copy(self) -> Circuit:
        """复制可变容器，同时安全地共享不可变节点。"""
        copied = Circuit(self.num_qubits)
        copied.gates = list(self.gates)
        copied.cregs = list(self.cregs)
        copied.cvars = list(self.cvars)
        return copied

    def canonicalize(self) -> Circuit:
        """返回一个新电路，其中每个门都被约化为规范形式。

        测量与经典赋值原样透传；每个 Conditional 都会用规范化后的体内门重建，并像
        :meth:`add_conditional` 一样归一谓词。``qaiji.codec``
        不消费本方法 —— OpenQASM 往返始终是结构性的，绝不做隐式归一化。

        Returns:
            一个新电路，其宽度、寄存器声明、节点数量与节点种类序列都与当前电路
            逐位置一致。
        """
        from qaiji.core.classical import ClassicalAssign, Conditional, Measure

        canonical = Circuit(self.num_qubits)
        for register in self.cregs:
            canonical.add_register(register)
        for variable in self.cvars:
            canonical.add_classical_var(variable)
        for operation in self.gates:
            if isinstance(operation, Gate):
                canonical.add_gate(operation.canonicalize())
            elif isinstance(operation, Measure):
                canonical.add_measure(operation)
            elif isinstance(operation, ClassicalAssign):
                canonical.add_classical_assign(operation)
            else:
                body = tuple(gate.canonicalize() for gate in operation.body)
                canonical.add_conditional(
                    Conditional(
                        operation.register,
                        operation.value,
                        body,
                        operation.bit_index,
                        predicate=operation.predicate,
                    )
                )
        return canonical

    def __eq__(self, other: object) -> bool:
        """比较电路结构，其中门的数值参数按容差比较。"""
        return (
            isinstance(other, Circuit)
            and self.num_qubits == other.num_qubits
            and self.cregs == other.cregs
            and self.cvars == other.cvars
            and len(self.gates) == len(other.gates)
            and all(
                _node_eq(left, right) for left, right in zip(self.gates, other.gates, strict=True)
            )
        )

    def __len__(self) -> int:
        """返回电路中的操作数量。"""
        return len(self.gates)

    def __str__(self) -> str:
        """渲染一份紧凑的、人类可读的电路清单。"""
        lines = [f"Circuit({self.num_qubits} qubits)"]
        for index, operation in enumerate(self.gates):
            if isinstance(operation, Gate):
                params = ""
                if operation.params:
                    params = f"({', '.join(f'{param:.4f}' for param in operation.params)})"
                qubits = ", ".join(str(qubit) for qubit in operation.qubits)
                lines.append(
                    f"  {index:2d}: {operation.gate_type.value}{params} -> qubits [{qubits}]"
                )
            else:
                lines.append(f"  {index:2d}: {operation!r}")
        return "\n".join(lines)
