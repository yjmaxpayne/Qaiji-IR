# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""电路中测量节点、经典赋值节点与条件节点之间的数据流边。"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from qaiji.core.classical import ClassicalAssign, Conditional, Measure
from qaiji.core.classical_expr import Binary, Const, Not, Var
from qaiji.core.semantics.types import ConditionModel

if TYPE_CHECKING:
    from qaiji.core.circuit import Circuit
    from qaiji.core.classical_expr import ClassicalExpr

__all__ = ["ClassicalEdge", "MeasurementHandle", "build_dataflow_summary"]


@dataclass(frozen=True, slots=True)
class MeasurementHandle:
    """指向某次测量的经典目的地的句柄。"""

    measurement_id: str
    qubit_index: int
    creg_name: str
    creg_index: int
    source: str = "measure_node"


@dataclass(frozen=True, slots=True)
class ClassicalEdge:
    """从一次测量或一次经典赋值指向一个条件或经典赋值节点的声明式数据流边。

    ``edge_kind`` 写明两端的种类，如 ``assignment_to_condition``。
    """

    source_handle: str
    target: str
    edge_kind: str = "measurement_to_condition"


def _references(expr: ClassicalExpr | None) -> Iterator[str]:
    """从左到右产出表达式引用的名字，重复引用会重复产出。"""
    if isinstance(expr, Var):
        yield expr.name
    elif isinstance(expr, Not):
        yield from _references(expr.operand)
    elif isinstance(expr, Binary):
        yield from _references(expr.lhs)
        yield from _references(expr.rhs)
    elif not isinstance(expr, Const):
        raise TypeError(f"Cannot read references from {type(expr).__name__}")


def _expression_edges(
    expr: ClassicalExpr | None,
    writers: Mapping[str, Sequence[tuple[str, str]]],
    target: str,
    target_kind: str,
) -> Iterator[ClassicalEdge]:
    """从写入被引用名字的每个节点向 ``target`` 连边，同一来源只连一条。

    边先按名字的首次引用排列，再按来源在 ``gates`` 中的位置排列。
    """
    sources = dict.fromkeys(
        source for name in _references(expr) for source in writers.get(name, ())
    )
    for handle, source_kind in sources:
        yield ClassicalEdge(handle, target, f"{source_kind}_to_{target_kind}")


def build_dataflow_summary(circuit: Circuit) -> dict[str, Any]:
    """直接读取电路中的测量节点、经典赋值节点与条件节点。

    等值条件：只要测量句柄与条件节点共享同一个寄存器名，二者之间就连一条边；位级
    条件只连写入该位的句柄，寄存器级条件读取整个寄存器，因此写入该寄存器的每一个
    句柄都会被连上。

    谓词条件与赋值表达式：只从直接引用的名字连边，不追踪赋值的上游。寄存器名对应
    写入该寄存器的每次测量，``名[i]`` 只对应写入该位的测量，经典变量名对应写入该
    变量的每次赋值。赋值节点的标识为 ``assign`` 加它在 ``gates`` 中的下标。引用自身
    目标的赋值有一条指向自身的边。同一对端点只连一条边。

    这些边表达的是声明式数据流，而非因果证明：即便某个节点在门序中排在与之匹配的
    来源之前，边依然会连上 —— 顺序与因果属于 L2 调度层的议题，不由语义层判定。

    Args:
        circuit: 待读取的电路。

    Returns:
        一个 dict，含 ``measurement_handles``，即 ``MeasurementHandle`` 元组；以及
        ``classical_edges``，即 ``ClassicalEdge`` 元组 —— 都是带类型的值对象，尚未
        JSON 编码；那一步投影是 summary.py 的职责，正如 ``operations`` 的编码也
        归它所有。另含 ``condition_model``，取值为 ``ConditionModel.REGISTER_ALU.value``
        或 ``None``，始终存在，只取决于有没有条件节点；以及
        ``unitary_segment_count``，即顶层 measure 数量加一。

    Raises:
        TypeError: 谓词或赋值表达式含未知的节点类型。
    """
    handles: list[MeasurementHandle] = []
    # 表达式中的名字 -> 写入它的节点，按 gates 顺序排列；每项为（标识，种类）。
    writers: dict[str, list[tuple[str, str]]] = {}
    for index, operation in enumerate(circuit.gates):
        if isinstance(operation, Measure):
            handle = MeasurementHandle(
                measurement_id=f"m{len(handles)}",
                qubit_index=operation.qubit,
                creg_name=operation.target.register.name,
                creg_index=operation.target.index,
            )
            handles.append(handle)
            for name in (handle.creg_name, f"{handle.creg_name}[{handle.creg_index}]"):
                writers.setdefault(name, []).append((handle.measurement_id, "measurement"))
        elif isinstance(operation, ClassicalAssign):
            writers.setdefault(operation.target, []).append((f"assign{index}", "assignment"))

    edges: list[ClassicalEdge] = []
    has_conditional = False
    for index, operation in enumerate(circuit.gates):
        if isinstance(operation, Conditional):
            has_conditional = True
            target = f"cond{index}"
            register = operation.register
            if register is None:
                edges.extend(_expression_edges(operation.predicate, writers, target, "condition"))
                continue
            edges.extend(
                ClassicalEdge(source_handle=handle.measurement_id, target=target)
                for handle in handles
                if handle.creg_name == register.name
                and operation.bit_index in (None, handle.creg_index)
            )
        elif isinstance(operation, ClassicalAssign):
            edges.extend(_expression_edges(operation.expr, writers, f"assign{index}", "assignment"))

    return {
        "measurement_handles": tuple(handles),
        "classical_edges": tuple(edges),
        "condition_model": ConditionModel.REGISTER_ALU.value if has_conditional else None,
        "unitary_segment_count": len(handles) + 1,
    }
