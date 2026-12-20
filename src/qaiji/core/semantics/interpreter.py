# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按实际原边解释测量、赋值与条件门。"""

from collections.abc import Iterable
from typing import Any, NamedTuple

from qaiji.core.program.cfg import ControlFlowGraph, Edge, GraphError, Instruction
from qaiji.core.program.flow import _branch_predicate, _code, _dominators, check_values

__all__ = ["Visit", "evaluate"]


class Visit(NamedTuple):
    """记录入块的实参和本块结束时的状态。只有返回块提供返回值。"""

    ordinal: int
    block: str
    incoming: str | None
    parameters: tuple[int, ...]
    values: dict[str, int]
    measurements: tuple[tuple[int, int], ...]
    cursor: int
    gates: tuple[Instruction, ...]
    results: tuple[int, ...] | None


def evaluate(
    graph: ControlFlowGraph, measurements: Iterable[int], window: int
) -> tuple[Visit, ...]:
    """沿当前路径取测量值。无回访的路径执行到返回。

    Args:
        graph: 单区域条件图。
        measurements: 按执行顺序提供的测量位。
        window: 观察步数。无回访的路径不消耗步数。

    Returns:
        按执行顺序排列的访问记录。

    Raises:
        GraphError: 输入不合法、记录不足或图含不支持的操作。
    """
    if type(window) is not int or window < 1:
        raise GraphError("invalid_window", "window", "positive integer", window)
    bindings = check_values(graph)
    dom = _dominators(graph)
    blocks = {block.id: block for block in graph.blocks}
    edges: dict[tuple[str, int | None], Edge] = {
        (edge.source, edge.label): edge for edge in graph.edges
    }
    exits: dict[str, dict[str, int]] = {}
    visits: list[Visit] = []
    stream = iter(measurements)
    cursor = 0
    block = blocks[graph.entry]
    incoming = None
    passed: dict[str, int] = {}
    while True:
        if block.id in exits:
            raise GraphError("unsupported_loop", block.id, "acyclic path", incoming)
        # 汇合时只继承直接支配块的环境。分支私有值通过实参传递。
        ancestors = dom[block.id] - {block.id}
        parent = max(ancestors, key=lambda key: len(dom[key]), default=None)
        values = exits[parent].copy() if parent is not None else {}
        values.update(passed)
        measured = []
        gates = []
        for index, operation in enumerate(block.operations):
            op: tuple[Any, ...] = operation
            match op:
                case ("measure", slot, name):
                    raw = next(stream, None)
                    if raw is None:
                        raise GraphError("missing_input", f"measurements[{cursor}]", "bit", None)
                    bit = _code(raw, "bit", f"measurements[{cursor}]")
                    values[name] = bit
                    measured.append((slot, bit))
                    cursor += 1
                case ("assign", name, source):
                    values[name] = values[source] if isinstance(source, str) else source
                case ("X" | "CZ", *_):
                    gates.append(operation)
                case _:
                    raise GraphError(
                        "invalid_operation",
                        f"blocks.{block.id}.operations[{index}]",
                        "measure, assign, X or CZ",
                        op[0],
                    )
        exits[block.id] = values
        term: tuple[Any, ...] | None = block.terminator
        assert term is not None
        results = tuple(values[name] for name in term[1]) if term[0] == "return" else None
        visits.append(
            Visit(
                len(visits),
                block.id,
                incoming,
                tuple(passed.values()),
                values,
                tuple(measured),
                cursor,
                tuple(gates),
                results,
            )
        )
        if results is not None:
            return tuple(visits)
        label = None
        if term[0] == "branch":
            name, target = _branch_predicate(term[1], f"blocks.{block.id}.terminator[1]", values)
            label = int(values[name] == target)
        edge = edges[block.id, label]
        incoming = edge.id
        passed = {name: values[arg] for name, arg in bindings[edge.id]}
        block = blocks[edge.target]
