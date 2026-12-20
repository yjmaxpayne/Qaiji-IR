# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按实际原边解释测量、赋值与条件门。"""

from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from qaiji.core.program.cfg import ControlFlowGraph, Edge, GraphError, Instruction
from qaiji.core.program.flow import (
    MeasurementSlots,
    ResultHandle,
    _branch_predicate,
    _code,
    _dominators,
    check_values,
)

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
    generations: tuple[int, ...] = ()


def evaluate(
    graph: ControlFlowGraph,
    measurements: Iterable[int],
    window: int,
    *,
    entry_values: Mapping[str, int] | None = None,
) -> tuple[Visit, ...]:
    """沿当前路径取测量值。计数循环按原边回到入口。

    Args:
        graph: 单区域条件图或计数循环图。
        measurements: 按执行顺序提供的测量位。
        window: 观察步数。有界图执行到返回。
        entry_values: 首次进入图时提供的整数存储码。

    Returns:
        按执行顺序排列的访问记录。

    Raises:
        GraphError: 输入不合法、记录不足或图含不支持的操作。
    """
    if type(window) is not int or window < 1:
        raise GraphError("invalid_window", "window", "positive integer", window)
    bindings = check_values(graph, entry_values=entry_values)
    types = dict(graph.types)
    kinds = {name: types[key] for name, key in graph.variables}
    initial = {
        name: _code(value, kinds[name], f"entry.{name}")
        for name, value in (entry_values or {}).items()
    }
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
    passed = {name: initial[name] for name in block.parameters}
    slots = MeasurementSlots()
    references: dict[str, dict[str, ResultHandle]] = {}
    route: list[str] = []

    def read(key: str) -> int:
        handle = handles.get(key)
        if handle is None:
            return values[key]
        return slots.read(
            handle, acquisition=handle.acquisition, path=handle.path, visit=handle.visit, at_ns=0
        )

    while True:
        # 汇合时只继承直接支配块的环境。分支私有值通过实参传递。
        ancestors = dom[block.id] - {block.id}
        parent = max(ancestors, key=lambda key: len(dom[key]), default=None)
        values = exits[parent].copy() if parent is not None else {}
        if incoming is None:
            values.update(initial)
        values.update(passed)
        handles = references[parent].copy() if parent is not None else {}
        for parameter in passed:
            handles.pop(parameter, None)
        measured = []
        generations = []
        increments = set()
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
                    handles[name] = slots.write(
                        slot,
                        bit,
                        acquisition=f"blocks.{block.id}.operations[{index}]",
                        path=tuple(route),
                        visit=len(visits),
                        valid_time=0,
                    )
                    generations.append(handles[name].generation)
                    cursor += 1
                case ("assign", name, source):
                    values[name] = read(source) if isinstance(source, str) else source
                    handles.pop(name, None)
                case ("increment", source, name):
                    location = f"blocks.{block.id}.operations[{index}][2]"
                    values[name] = _code(read(source) + 1, kinds[name], location)
                    handles.pop(name, None)
                    increments.add(name)
                case ("below", source, limit, name):
                    bound = read(limit) if isinstance(limit, str) else limit
                    values[name] = int(read(source) < bound)
                    handles.pop(name, None)
                case ("X" | "CZ", *_):
                    gates.append(operation)
                case _:
                    raise GraphError(
                        "invalid_operation",
                        f"blocks.{block.id}.operations[{index}]",
                        "measure, assign, increment, below, X or CZ",
                        op[0],
                    )
        exits[block.id] = values
        references[block.id] = handles
        term: tuple[Any, ...] | None = block.terminator
        assert term is not None
        results = tuple(read(name) for name in term[1]) if term[0] == "return" else None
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
                tuple(generations),
            )
        )
        if results is not None:
            return tuple(visits)
        label = None
        if term[0] == "branch":
            name, target = _branch_predicate(term[1], f"blocks.{block.id}.terminator[1]", values)
            label = int(read(name) == target)
        edge = edges[block.id, label]
        incoming = edge.id
        route.append(incoming)
        passed = {name: read(arg) for name, arg in bindings[edge.id]}
        if edge.target in exits:
            # 只允许将递增值传回对应的入口形参。新一轮不继承旧块的局部值。
            if edge.target != graph.entry or increments.isdisjoint(edge.args):
                raise GraphError("unsupported_loop", edge.target, "counter back edge", incoming)
            exits.clear()
            references.clear()
        block = blocks[edge.target]
