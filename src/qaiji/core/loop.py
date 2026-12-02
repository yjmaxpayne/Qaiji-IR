# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""有界循环的电路容器，以及把它展开成平坦电路的规则。"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import KW_ONLY, dataclass, field, fields, replace
from typing import Any, Never

from qaiji.core._codec import CodecFault, canonical_json, f64_from_hex, f64_to_hex, parse_json
from qaiji.core.circuit import Circuit, Gate, GateType
from qaiji.core.classical import (
    ClassicalAssign,
    ClassicalBit,
    ClassicalRegister,
    ClassicalVar,
    Conditional,
    Measure,
)
from qaiji.core.classical_expr import (
    Binary,
    BitType,
    ClassicalExpr,
    ClassicalTypeError,
    Const,
    FixedType,
    Not,
    TimeType,
    Var,
)
from qaiji.exceptions import LoopedCircuitError, LoopNotExpandedError

__all__ = [
    "BoundedLoop",
    "ClassicalAssignTemplate",
    "ConditionalTemplate",
    "ExpandedCircuit",
    "GateTemplate",
    "LoopIndex",
    "LoopedCircuit",
    "MeasureTemplate",
    "OperationProvenance",
    "SourceSpan",
]

LOOPED_CIRCUIT_SCHEMA = "qaiji.looped_circuit/0.1"
LOOPED_CIRCUIT_SCHEMA_V2 = "qaiji.looped_circuit/0.2"
"""含经典变量、经典赋值或谓词条件的容器使用的 schema。"""
MAX_LOOP_ITERATIONS = 1024
"""一个循环最多迭代的次数。容器与解析器共用此上限。"""


@dataclass(frozen=True, slots=True)
class LoopIndex:
    """把循环变量用作整数下标。"""


QubitRef = int | LoopIndex
BitRef = int | LoopIndex


@dataclass(frozen=True, slots=True)
class GateTemplate:
    """循环体内的门；比特可以是循环变量。"""

    gate_type: GateType
    qubits: tuple[QubitRef, ...]
    params: tuple[float, ...] = ()

    def __post_init__(self) -> None:
        if not all(math.isfinite(param) for param in self.params):
            raise LoopedCircuitError("Gate template parameters must be finite")


@dataclass(frozen=True, slots=True)
class MeasureTemplate:
    """循环体内的测量；寄存器按名称引用。"""

    qubit: QubitRef
    register: str
    bit: BitRef


@dataclass(frozen=True, slots=True)
class ConditionalTemplate:
    """循环体内的条件体；寄存器按名称引用。

    等值形式给出 ``register`` 与 ``value``；谓词形式只给出 ``predicate``，规则同
    :class:`~qaiji.core.classical.Conditional`。

    Raises:
        LoopedCircuitError: 两种形式同时给出，或都不完整。
    """

    register: str | None
    value: int | None
    body: tuple[GateTemplate, ...]
    bit: BitRef | None = None
    _: KW_ONLY
    predicate: ClassicalExpr | None = None
    """结果类型须为 ``BitType`` 的经典表达式。

    构造 :class:`LoopedCircuit` 时按原名检查类型，``expand()`` 再把循环内名字改名。
    """

    def __post_init__(self) -> None:
        if self.predicate is not None:
            if (self.register, self.value, self.bit) != (None, None, None):
                raise LoopedCircuitError(
                    "Conditional template takes either a predicate or a register value, not both"
                )
        elif self.register is None or self.value is None:
            raise LoopedCircuitError(
                "Conditional template needs a register and a value, or a predicate"
            )


@dataclass(frozen=True, slots=True)
class ClassicalAssignTemplate:
    """循环体内的经典赋值；循环内声明的名字按迭代改名。"""

    target: str
    expr: ClassicalExpr


@dataclass(frozen=True, slots=True)
class SourceSpan:
    """节点在源文本中的位置。不参与相等比较。"""

    line: int
    column: int
    end_line: int
    end_column: int


BodyNode = GateTemplate | MeasureTemplate | ConditionalTemplate | ClassicalAssignTemplate


@dataclass(frozen=True, slots=True)
class BoundedLoop:
    """整数区间上的有界循环。区间含两端，迭代数不超过 :data:`MAX_LOOP_ITERATIONS`。"""

    variable: str
    start: int
    stop: int
    """上界，含在区间内。``stop < start`` 表示 0 次迭代。"""
    registers: tuple[ClassicalRegister, ...]
    """循环体声明的寄存器。第 ``k`` 次迭代展开为 ``<名称>__k``。"""
    body: tuple[BodyNode, ...]
    span: SourceSpan = field(compare=False)
    cvars: tuple[ClassicalVar, ...] = ()
    """循环体声明的经典变量。第 ``k`` 次迭代展开为 ``<名称>__k``。"""

    def __post_init__(self) -> None:
        count = max(0, self.stop - self.start + 1)
        if count > MAX_LOOP_ITERATIONS:
            raise LoopedCircuitError(
                f"Loop over [{self.start}:{self.stop}] has {count} iterations; "
                f"the limit is {MAX_LOOP_ITERATIONS}"
            )

    @property
    def values(self) -> tuple[int, ...]:
        """按迭代顺序返回循环变量的取值。"""
        return tuple(range(self.start, self.stop + 1))


@dataclass(frozen=True, slots=True)
class OperationProvenance:
    """展开后一个操作的来源：region 结构路径与迭代序号。"""

    region_id: str | None
    iteration: int | None


@dataclass(frozen=True)
class ExpandedCircuit:
    """展开结果；``provenance`` 与 ``circuit.gates`` 逐项对齐。"""

    circuit: Circuit
    provenance: tuple[OperationProvenance, ...]


Operation = Gate | Measure | Conditional | ClassicalAssign | BoundedLoop


@dataclass(frozen=True)
class LoopedCircuit:
    """含有界循环的电路。读取平坦操作序列前须先调用 :meth:`expand`。

    Example:
        >>> from qaiji.core.circuit import GateType
        >>> loop = BoundedLoop("i", 0, 1, (), (GateTemplate(GateType.X, (LoopIndex(),)),),
        ...                    SourceSpan(1, 0, 1, 0))
        >>> len(LoopedCircuit(2, (), (loop,)).expand().circuit.gates)
        2

    Raises:
        LoopedCircuitError: 谓词的类型不合法，或谓词可见的寄存器与变量的声明不合法（如重名）。
    """

    num_qubits: int
    cregs: tuple[ClassicalRegister, ...]
    operations: tuple[Operation, ...]
    cvars: tuple[ClassicalVar, ...] = ()
    """顶层经典变量，在循环外声明，展开时不改名，所以能跨迭代携带值。"""

    def __post_init__(self) -> None:
        object.__setattr__(self, "cregs", tuple(self.cregs))
        object.__setattr__(self, "cvars", tuple(self.cvars))
        operations = tuple(self._normalized(node) for node in self.operations)
        object.__setattr__(self, "operations", operations)

    def _normalized(self, node: Operation) -> Operation:
        """把可归一为等值形式的谓词条件换成等值形式，使同一条件只有一种编码。"""
        if isinstance(node, Conditional) and node.predicate is not None:
            condition = _normal_condition(node.predicate, self.cregs, self.cvars)
            if condition.register is None:
                return node
            return Conditional(condition.register, condition.value, node.body, condition.bit_index)
        if not isinstance(node, BoundedLoop):
            return node
        registers = (*self.cregs, *node.registers)
        variables = (*self.cvars, *node.cvars)
        body = list(node.body)
        for position, template in enumerate(body):
            if not isinstance(template, ConditionalTemplate) or template.predicate is None:
                continue
            condition = _normal_condition(template.predicate, registers, variables)
            if condition.register is not None:
                body[position] = ConditionalTemplate(
                    condition.register.name, condition.value, template.body, condition.bit_index
                )
        return replace(node, body=tuple(body))

    @property
    def gates(self) -> Never:
        """总是抛出 :class:`LoopNotExpandedError`。"""
        raise LoopNotExpandedError("LoopedCircuit has no flat gate list; call expand() first")

    def expand(self) -> ExpandedCircuit:
        """按迭代顺序展开全部循环。

        寄存器顺序：先是顶层寄存器，再按循环顺序、迭代序号、循环内声明顺序排列。经典变量顺序
        相同。表达式、谓词与赋值目标中的循环内名字 ``n`` 与 ``n[i]`` 改写为 ``n__k`` 与
        ``n__k[i]``；顶层寄存器与顶层变量不改名。

        赋值的目标与表达式只能使用可见的名字：顶层名字，以及赋值所在循环声明的名字。展开名
        不可见。迭代 0 次的循环也检查。

        Returns:
            平坦电路，以及与 ``circuit.gates`` 对齐的来源。

        Raises:
            LoopedCircuitError: 展开名与已声明名称或其他展开名相同，循环寄存器或循环变量与
                顶层寄存器或顶层变量同名，循环体引用未声明的寄存器，或赋值使用不可见的名字。
            ValueError: 门、测量、条件体或赋值不合法，例如比特越界（由 ``Circuit``、``Gate``、
                ``ClassicalBit`` 校验）。
            ClassicalTypeError: 谓词或赋值表达式的类型不合法。
        """
        circuit = Circuit(self.num_qubits)
        for register in self.cregs:
            circuit.add_register(register)
        for variable in self.cvars:
            circuit.add_classical_var(variable)
        scopes = self._declare_loop_registers(circuit)
        self._check_assignment_scopes()

        provenance: list[OperationProvenance] = []
        for position, node in enumerate(self.operations):
            if isinstance(node, BoundedLoop):
                for iteration, value in enumerate(node.values):
                    scope, renames = scopes[(position, iteration)]
                    for body_position, template in enumerate(node.body):
                        _add(circuit, _instantiate(template, value, scope, renames))
                        region = f"loop:{position}"
                        if isinstance(template, ConditionalTemplate):
                            region += f"/if:{body_position}"
                        provenance.append(OperationProvenance(region, iteration))
                continue
            _add(circuit, node)
            region_id = f"if:{position}" if isinstance(node, Conditional) else None
            provenance.append(OperationProvenance(region_id, None))
        return ExpandedCircuit(circuit, tuple(provenance))

    def _check_assignment_scopes(self) -> None:
        """检查每个赋值的目标与表达式只使用可见的名字，与迭代次数无关。"""
        top_level = _declared_names(self.cregs, self.cvars)
        for node in self.operations:
            if isinstance(node, BoundedLoop):
                visible = top_level | _declared_names(node.registers, node.cvars)
                for template in node.body:
                    if isinstance(template, ClassicalAssignTemplate):
                        _check_names(template, visible)
            elif isinstance(node, ClassicalAssign):
                _check_names(node, top_level)

    def _declare_loop_registers(
        self, circuit: Circuit
    ) -> dict[tuple[int, int], tuple[dict[str, ClassicalRegister], dict[str, str]]]:
        """声明每次迭代的展开寄存器与展开变量，返回寄存器作用域与改名表。

        改名表只含循环内声明的名字，所以顶层寄存器与顶层变量在表达式中保持原名。
        """
        top_level = {register.name: register for register in self.cregs}
        top_names = _declared_names(self.cregs, self.cvars)
        loops = [
            (position, node)
            for position, node in enumerate(self.operations)
            if isinstance(node, BoundedLoop)
        ]
        for _, loop in loops:
            for register in loop.registers:
                if register.name in top_names:
                    raise LoopedCircuitError(
                        f"Loop register {register.name!r} has the name of a top-level "
                        "register or variable"
                    )
            for variable in loop.cvars:
                if variable.name in top_names:
                    raise LoopedCircuitError(
                        f"Loop classical variable {variable.name!r} has the name of a top-level "
                        "register or variable"
                    )
        taken = set(top_names)
        taken.update(register.name for _, loop in loops for register in loop.registers)
        taken.update(variable.name for _, loop in loops for variable in loop.cvars)

        def expanded(kind: str, name: str, iteration: int) -> str:
            result = f"{name}__{iteration}"
            if result in taken:
                raise LoopedCircuitError(f"Expanded {kind} name {result!r} is already declared")
            taken.add(result)
            return result

        scopes: dict[tuple[int, int], tuple[dict[str, ClassicalRegister], dict[str, str]]] = {}
        for position, loop in loops:
            for iteration in range(len(loop.values)):
                scope, renames = dict(top_level), {}
                for register in loop.registers:
                    renames[register.name] = expanded("register", register.name, iteration)
                    scope[register.name] = ClassicalRegister(renames[register.name], register.size)
                    circuit.add_register(scope[register.name])
                for variable in loop.cvars:
                    renames[variable.name] = expanded("variable", variable.name, iteration)
                    circuit.add_classical_var(ClassicalVar(renames[variable.name], variable.type))
                scopes[(position, iteration)] = scope, renames
        return scopes

    def to_json(self) -> bytes:
        """编码为规范 JSON。

        不含经典特性的电路写 ``qaiji.looped_circuit/0.1``，字节与只支持 0.1 时相同。含经典
        变量、经典赋值或谓词条件的电路写 ``qaiji.looped_circuit/0.2``：顶层与循环节点加
        ``cvars``，条件节点加 ``predicate``，赋值节点为 ``assign``。表达式与类型的标签同 L2。
        浮点参数写成 binary64 十六进制。``span`` 写入输出，尽管它不参与相等比较。0.2 的输出
        在返回前经 :meth:`from_json` 解码一次。

        Returns:
            UTF-8 字节；同一电路在任何进程中得到相同字节。

        Raises:
            LoopedCircuitError: 含经典特性的电路无法编码，或 :meth:`from_json` 拒收编码结果，
                例如表达式嵌套过深，或整数超出解析器的范围。
        """
        if not _has_classical_features(self):
            return canonical_json(self._tree(False))
        try:
            data = canonical_json(self._tree(True))
            LoopedCircuit.from_json(data)
        except (ValueError, RecursionError) as exc:
            raise LoopedCircuitError(f"circuit cannot be encoded: {exc}") from exc
        return data

    def _tree(self, v2: bool) -> dict[str, Any]:
        tree: dict[str, Any] = {
            "schema": LOOPED_CIRCUIT_SCHEMA_V2 if v2 else LOOPED_CIRCUIT_SCHEMA,
            "num_qubits": self.num_qubits,
            "cregs": [_register_tree(register) for register in self.cregs],
            "operations": [_operation_tree(node, v2) for node in self.operations],
        }
        if v2:
            tree["cvars"] = [_variable_tree(variable) for variable in self.cvars]
        return tree

    @classmethod
    def from_json(cls, data: bytes) -> LoopedCircuit:
        """解码 :meth:`to_json` 的输出。

        Args:
            data: schema 为 ``qaiji.looped_circuit/0.1`` 或 ``qaiji.looped_circuit/0.2`` 的
                UTF-8 JSON。

        Returns:
            与编码前相等的电路，``span`` 一并恢复。

        Raises:
            LoopedCircuitError: 严格解析器拒收文档（重复键、嵌套过深、非整数数值等），schema
                不同，某个对象有未知键或缺键，字段类型或值不合法，参数非有限，
                循环迭代数超过上限，谓词的类型或作用域不合法，0.2 文档在归一后不含经典特性，
                或归一改变了 0.2 文档的操作。
        """
        try:
            tree = parse_json(data)
        except CodecFault as fault:
            raise LoopedCircuitError(f"document is not valid JSON: {fault}") from fault
        found = tree.get("schema") if isinstance(tree, dict) else None
        if found not in (LOOPED_CIRCUIT_SCHEMA, LOOPED_CIRCUIT_SCHEMA_V2):
            raise LoopedCircuitError(
                f"unknown schema {found!r}; expected {LOOPED_CIRCUIT_SCHEMA!r} "
                f"or {LOOPED_CIRCUIT_SCHEMA_V2!r}"
            )
        v2 = found == LOOPED_CIRCUIT_SCHEMA_V2
        keys = {"schema", "num_qubits", "cregs", "operations"} | ({"cvars"} if v2 else set())
        tree = _object("circuit", tree, keys)
        table = _KEYS_V2 if v2 else _KEYS
        try:
            num_qubits = _int("num_qubits", tree["num_qubits"])
            cregs = tuple(_register_of(item) for item in _list("cregs", tree["cregs"]))
            operations = tuple(
                _operation_of(item, table) for item in _list("operations", tree["operations"])
            )
            cvars = tuple(_variable_of(item) for item in _list("cvars", tree.get("cvars", [])))
            circuit = cls(num_qubits, cregs, operations, cvars)
        except LoopedCircuitError:
            raise
        except (ValueError, TypeError, KeyError) as exc:
            raise LoopedCircuitError(f"malformed document: {exc}") from exc
        if v2 and not _has_classical_features(circuit):
            raise LoopedCircuitError(
                f"{LOOPED_CIRCUIT_SCHEMA_V2!r} document has no classical features after "
                f"normalization; write {LOOPED_CIRCUIT_SCHEMA!r}"
            )
        if v2 and circuit.operations != operations:
            raise LoopedCircuitError(
                f"normalization changes the operations of the {LOOPED_CIRCUIT_SCHEMA_V2!r} "
                "document; write each condition in its equality form if it has one"
            )
        return circuit


def _is_classical(node: Operation | BodyNode) -> bool:
    if isinstance(node, ClassicalAssign | ClassicalAssignTemplate):
        return True
    return isinstance(node, Conditional | ConditionalTemplate) and node.predicate is not None


def _declared_names(
    registers: tuple[ClassicalRegister, ...], variables: tuple[ClassicalVar, ...]
) -> set[str]:
    return {register.name for register in registers} | {variable.name for variable in variables}


def _names_in(expr: ClassicalExpr) -> Iterator[str]:
    """按从左到右的顺序给出表达式中的变量名。"""
    if isinstance(expr, Var):
        yield expr.name
    elif isinstance(expr, Not):
        yield from _names_in(expr.operand)
    elif isinstance(expr, Binary):
        yield from _names_in(expr.lhs)
        yield from _names_in(expr.rhs)


def _check_names(node: ClassicalAssign | ClassicalAssignTemplate, visible: set[str]) -> None:
    """完整名字与 ``[`` 之前的部分都不可见时，抛 ``LoopedCircuitError``。"""
    for name in (node.target, *_names_in(node.expr)):
        if name not in visible and name.partition("[")[0] not in visible:
            raise LoopedCircuitError(f"Assignment uses {name!r}, which is not in its scope")


def _has_classical_features(circuit: LoopedCircuit) -> bool:
    """判定容器是否须用 0.2；编码器选 schema 与解码器检查都只用此函数。"""
    if circuit.cvars:
        return True
    for node in circuit.operations:
        if isinstance(node, BoundedLoop) and (node.cvars or any(map(_is_classical, node.body))):
            return True
        if _is_classical(node):
            return True
    return False


def _normal_condition(
    predicate: ClassicalExpr,
    registers: tuple[ClassicalRegister, ...],
    variables: tuple[ClassicalVar, ...],
) -> Conditional:
    """经 :class:`Circuit` 的公开接口检查并归一谓词，返回体为空的条件。

    归一规则只在 :meth:`Circuit.add_conditional` 中；此处只声明可见的名字，并把
    :class:`Circuit` 的错误转为 ``LoopedCircuitError``。
    """
    scratch = Circuit(1)
    try:
        for register in registers:
            scratch.add_register(register)
        for variable in variables:
            scratch.add_classical_var(variable)
        scratch.add_conditional(Conditional(None, None, (), predicate=predicate))
    except (ValueError, ClassicalTypeError) as exc:
        raise LoopedCircuitError(f"invalid condition predicate: {exc}") from exc
    condition = scratch.gates[-1]
    assert isinstance(condition, Conditional)
    return condition


def _register_tree(register: ClassicalRegister) -> dict[str, Any]:
    return {"name": register.name, "size": register.size}


def _ref_tree(ref: int | LoopIndex | None) -> Any:
    return {"kind": "loop_index"} if isinstance(ref, LoopIndex) else ref


def _gate_tree(gate: Gate | GateTemplate) -> dict[str, Any]:
    return {
        "kind": "gate",
        "gate_type": gate.gate_type.value,
        "qubits": [_ref_tree(qubit) for qubit in gate.qubits],
        "params": [f64_to_hex(param) for param in gate.params],
    }


# 表达式与类型的标签同 L2；``_PRIMITIVE`` 列出取值为 JSON 标量的字段及其类型。
_CLASSICAL_TYPES: dict[str, type] = {"bit": BitType, "fixed": FixedType, "time": TimeType}
_EXPRESSIONS: dict[str, type] = {"const": Const, "var": Var, "not": Not, "binary": Binary}
_TAGS = {cls: tag for table in (_CLASSICAL_TYPES, _EXPRESSIONS) for tag, cls in table.items()}
_PRIMITIVE: dict[str, type] = {
    "value": int,
    "width": int,
    "frac_bits": int,
    "signed": bool,
    "name": str,
    "op": str,
}


def _classical_tree(node: Any) -> dict[str, Any]:
    if type(node) not in _TAGS:
        raise LoopedCircuitError(
            f"Cannot encode {type(node).__name__} as a classical expression or type"
        )
    tree: dict[str, Any] = {"kind": _TAGS[type(node)]}
    for item in fields(node):
        child = getattr(node, item.name)
        tree[item.name] = child if item.name in _PRIMITIVE else _classical_tree(child)
    return tree


def _variable_tree(variable: ClassicalVar) -> dict[str, Any]:
    return {"name": variable.name, "type": _classical_tree(variable.type)}


def _assign_tree(node: ClassicalAssign | ClassicalAssignTemplate) -> dict[str, Any]:
    return {"kind": "assign", "target": node.target, "expr": _classical_tree(node.expr)}


def _predicate_tree(predicate: ClassicalExpr | None) -> Any:
    return None if predicate is None else _classical_tree(predicate)


def _template_tree(template: BodyNode, v2: bool) -> dict[str, Any]:
    if isinstance(template, GateTemplate):
        return _gate_tree(template)
    if isinstance(template, MeasureTemplate):
        return {
            "kind": "measure",
            "qubit": _ref_tree(template.qubit),
            "register": template.register,
            "bit": _ref_tree(template.bit),
        }
    if isinstance(template, ClassicalAssignTemplate):
        return _assign_tree(template)
    tree = {
        "kind": "if",
        "register": template.register,
        "value": template.value,
        "bit": _ref_tree(template.bit),
        "body": [_gate_tree(gate) for gate in template.body],
    }
    if v2:
        tree["predicate"] = _predicate_tree(template.predicate)
    return tree


def _operation_tree(node: Operation, v2: bool) -> dict[str, Any]:
    if isinstance(node, Gate):
        return _gate_tree(node)
    if isinstance(node, Measure):
        return {
            "kind": "measure",
            "qubit": node.qubit,
            "register": _register_tree(node.target.register),
            "bit": node.target.index,
        }
    if isinstance(node, ClassicalAssign):
        return _assign_tree(node)
    if isinstance(node, Conditional):
        tree = {
            "kind": "if",
            "register": None if node.register is None else _register_tree(node.register),
            "value": node.value,
            "bit": node.bit_index,
            "body": [_gate_tree(gate) for gate in node.body],
        }
        if v2:
            tree["predicate"] = _predicate_tree(node.predicate)
        return tree
    span = node.span
    tree = {
        "kind": "loop",
        "variable": node.variable,
        "start": node.start,
        "stop": node.stop,
        "registers": [_register_tree(register) for register in node.registers],
        "body": [_template_tree(template, v2) for template in node.body],
        "span": {
            "line": span.line,
            "column": span.column,
            "end_line": span.end_line,
            "end_column": span.end_column,
        },
    }
    if v2:
        tree["cvars"] = [_variable_tree(variable) for variable in node.cvars]
    return tree


_KEYS = {
    "gate": {"kind", "gate_type", "qubits", "params"},
    "measure": {"kind", "qubit", "register", "bit"},
    "if": {"kind", "register", "value", "bit", "body"},
    "loop": {"kind", "variable", "start", "stop", "registers", "body", "span"},
}
_KEYS_V2 = {
    **_KEYS,
    "if": _KEYS["if"] | {"predicate"},
    "loop": _KEYS["loop"] | {"cvars"},
    "assign": {"kind", "target", "expr"},
}


def _int(where: str, value: Any) -> int:
    if type(value) is not int:
        raise LoopedCircuitError(f"{where} must be an integer, got {value!r}")
    return value


def _str(where: str, value: Any) -> str:
    if type(value) is not str:
        raise LoopedCircuitError(f"{where} must be a string, got {value!r}")
    return value


def _list(where: str, value: Any) -> list[Any]:
    if type(value) is not list:
        raise LoopedCircuitError(f"{where} must be a list, got {value!r}")
    return value


def _object(where: str, tree: Any, keys: set[str]) -> dict[str, Any]:
    if not isinstance(tree, dict):
        raise LoopedCircuitError(f"{where} must be a JSON object")
    missing, unknown = keys - set(tree), set(tree) - keys
    if missing or unknown:
        raise LoopedCircuitError(
            f"{where}: missing keys {sorted(missing)}, unknown {sorted(unknown)}"
        )
    return tree


def _node(tree: Any, table: dict[str, set[str]] = _KEYS) -> tuple[str, dict[str, Any]]:
    kind = tree.get("kind") if isinstance(tree, dict) else None
    if kind not in table:
        raise LoopedCircuitError(f"unknown node kind {kind!r}")
    return kind, _object(kind, tree, table[kind])


def _classical_of(tree: Any, table: dict[str, type]) -> Any:
    """按 ``table`` 解码一个类型或表达式节点；类型字段只接受类型节点。"""
    kind = tree.get("kind") if isinstance(tree, dict) else None
    if kind not in table:
        raise LoopedCircuitError(f"unknown classical node kind {kind!r}")
    cls = table[kind]
    names = [item.name for item in fields(cls)]
    tree = _object(kind, tree, {"kind", *names})
    arguments = []
    for name in names:
        expected = _PRIMITIVE.get(name)
        if expected is None:
            child_table = _CLASSICAL_TYPES if name == "type" else _EXPRESSIONS
            arguments.append(_classical_of(tree[name], child_table))
        elif type(tree[name]) is not expected:
            raise LoopedCircuitError(f"{kind} {name} must be {expected.__name__}")
        else:
            arguments.append(tree[name])
    return cls(*arguments)


def _expression_of(tree: Any) -> ClassicalExpr:
    expression: ClassicalExpr = _classical_of(tree, _EXPRESSIONS)
    return expression


def _optional_expression_of(tree: Any) -> ClassicalExpr | None:
    return None if tree is None else _expression_of(tree)


def _variable_of(tree: Any) -> ClassicalVar:
    tree = _object("classical variable", tree, {"name", "type"})
    return ClassicalVar(
        _str("variable name", tree["name"]), _classical_of(tree["type"], _CLASSICAL_TYPES)
    )


def _register_of(tree: Any) -> ClassicalRegister:
    tree = _object("register", tree, {"name", "size"})
    return ClassicalRegister(
        _str("register name", tree["name"]), _int("register size", tree["size"])
    )


def _ref_of(tree: Any) -> int | LoopIndex:
    if not isinstance(tree, dict):
        return _int("index", tree)
    tree = _object("loop index", tree, {"kind"})
    if tree["kind"] != "loop_index":
        raise LoopedCircuitError(f"unknown index kind {tree['kind']!r}")
    return LoopIndex()


def _gate_node(tree: Any) -> dict[str, Any]:
    kind, node = _node(tree)
    if kind != "gate":
        raise LoopedCircuitError(f"conditional body holds a {kind!r} node; expected 'gate'")
    return node


def _params_of(tree: Any) -> tuple[float, ...]:
    params = []
    for text in _list("params", tree):
        value = f64_from_hex(text)
        if value is None:
            raise LoopedCircuitError(f"params must be 16-digit binary64 hex strings, got {text!r}")
        if not math.isfinite(value):
            raise LoopedCircuitError(f"params must be finite binary64, got {text!r}")
        params.append(value)
    return tuple(params)


def _gate_of(tree: Any) -> Gate:
    tree = _gate_node(tree)
    qubits = tuple(_int("qubit", qubit) for qubit in _list("qubits", tree["qubits"]))
    return Gate(GateType(_str("gate_type", tree["gate_type"])), qubits, _params_of(tree["params"]))


def _gate_template_of(tree: Any) -> GateTemplate:
    tree = _gate_node(tree)
    qubits = tuple(_ref_of(qubit) for qubit in _list("qubits", tree["qubits"]))
    gate_type = GateType(_str("gate_type", tree["gate_type"]))
    return GateTemplate(gate_type, qubits, _params_of(tree["params"]))


def _template_of(tree: Any, table: dict[str, set[str]]) -> BodyNode:
    kind, tree = _node(tree, table)
    if kind == "gate":
        return _gate_template_of(tree)
    if kind == "measure":
        register = _str("register", tree["register"])
        return MeasureTemplate(_ref_of(tree["qubit"]), register, _ref_of(tree["bit"]))
    if kind == "assign":
        return ClassicalAssignTemplate(_str("target", tree["target"]), _expression_of(tree["expr"]))
    if kind == "if":
        bit = None if tree["bit"] is None else _ref_of(tree["bit"])
        body = tuple(_gate_template_of(item) for item in _list("body", tree["body"]))
        name = None if tree["register"] is None else _str("register", tree["register"])
        value = None if tree["value"] is None else _int("value", tree["value"])
        predicate = _optional_expression_of(tree.get("predicate"))
        return ConditionalTemplate(name, value, body, bit, predicate=predicate)
    raise LoopedCircuitError("a loop body cannot hold a loop")


def _operation_of(tree: Any, table: dict[str, set[str]]) -> Operation:
    kind, tree = _node(tree, table)
    if kind == "gate":
        return _gate_of(tree)
    if kind == "measure":
        target = ClassicalBit(_register_of(tree["register"]), _int("bit", tree["bit"]))
        return Measure(_int("qubit", tree["qubit"]), target)
    if kind == "assign":
        return ClassicalAssign(_str("target", tree["target"]), _expression_of(tree["expr"]))
    if kind == "if":
        body = tuple(_gate_of(item) for item in _list("body", tree["body"]))
        bit = None if tree["bit"] is None else _int("bit", tree["bit"])
        value = None if tree["value"] is None else _int("value", tree["value"])
        register = None if tree["register"] is None else _register_of(tree["register"])
        predicate = _optional_expression_of(tree.get("predicate"))
        return Conditional(register, value, body, bit, predicate=predicate)
    span = _object("span", tree["span"], {"line", "column", "end_line", "end_column"})
    return BoundedLoop(
        _str("variable", tree["variable"]),
        _int("start", tree["start"]),
        _int("stop", tree["stop"]),
        tuple(_register_of(item) for item in _list("registers", tree["registers"])),
        tuple(_template_of(item, table) for item in _list("body", tree["body"])),
        SourceSpan(*(_int(key, span[key]) for key in ("line", "column", "end_line", "end_column"))),
        tuple(_variable_of(item) for item in _list("cvars", tree.get("cvars", []))),
    )


def _add(circuit: Circuit, node: Gate | Measure | Conditional | ClassicalAssign) -> None:
    if isinstance(node, Gate):
        circuit.add_gate(node)
    elif isinstance(node, Measure):
        circuit.add_measure(node)
    elif isinstance(node, ClassicalAssign):
        circuit.add_classical_assign(node)
    else:
        circuit.add_conditional(node)


def _index(ref: int | LoopIndex, value: int) -> int:
    return value if isinstance(ref, LoopIndex) else ref


def _register(scope: dict[str, ClassicalRegister], name: str) -> ClassicalRegister:
    if name not in scope:
        raise LoopedCircuitError(f"Loop body uses undeclared register {name!r}")
    return scope[name]


def _gate(template: GateTemplate, value: int) -> Gate:
    qubits = tuple(_index(qubit, value) for qubit in template.qubits)
    return Gate(template.gate_type, qubits, template.params)


def _rename(expr: ClassicalExpr, renames: dict[str, str]) -> ClassicalExpr:
    """把表达式中基名在 ``renames`` 中的 ``n`` 与 ``n[i]`` 改为展开名，其余名字不变。"""
    if isinstance(expr, Var):
        base, bracket, rest = expr.name.partition("[")
        return Var(renames[base] + bracket + rest) if base in renames else expr
    if isinstance(expr, Not):
        return Not(_rename(expr.operand, renames))
    if isinstance(expr, Binary):
        return Binary(expr.op, _rename(expr.lhs, renames), _rename(expr.rhs, renames))
    return expr


def _instantiate(
    template: BodyNode, value: int, scope: dict[str, ClassicalRegister], renames: dict[str, str]
) -> Gate | Measure | Conditional | ClassicalAssign:
    if isinstance(template, GateTemplate):
        return _gate(template, value)
    if isinstance(template, MeasureTemplate):
        target = ClassicalBit(_register(scope, template.register), _index(template.bit, value))
        return Measure(_index(template.qubit, value), target)
    if isinstance(template, ClassicalAssignTemplate):
        target_name = renames.get(template.target, template.target)
        return ClassicalAssign(target_name, _rename(template.expr, renames))
    body = tuple(_gate(gate, value) for gate in template.body)
    if template.predicate is not None:
        return Conditional(None, None, body, predicate=_rename(template.predicate, renames))
    assert template.register is not None and template.value is not None
    bit = None if template.bit is None else _index(template.bit, value)
    return Conditional(_register(scope, template.register), template.value, body, bit)
