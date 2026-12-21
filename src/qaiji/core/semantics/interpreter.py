# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按实际原边解释测量、赋值、条件门与动态帧。"""

from collections.abc import Iterable, Mapping
from math import tau
from typing import Any, Literal, NamedTuple

from qaiji.core.classical_expr import FixedType
from qaiji.core.program.call import (
    BoundCall,
    CallExecution,
    CallMeasurements,
    CallResult,
    FunctionSpec,
    _bind_sites,
)
from qaiji.core.program.cfg import ControlFlowGraph, Edge, GraphError, Instruction
from qaiji.core.program.flow import (
    MeasurementSlots,
    ResultHandle,
    _branch_predicate,
    _code,
    _dominators,
    check_values,
)

__all__ = ["Observation", "Visit", "evaluate", "observe"]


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
    calls: tuple[tuple[CallResult, tuple[int, ...]], ...] = ()
    return_cursor: int = 0
    frames: tuple[tuple[str, int], ...] = ()
    plays: tuple[tuple[str, int], ...] = ()


def _calls(
    graph: ControlFlowGraph, functions: Mapping[str | int, FunctionSpec], version: str
) -> tuple[BoundCall, ...]:
    """按原位置绑定声明。发出请求时再按本轮句柄检查实参槽和代次。"""
    sites = {}
    orders: dict[tuple[str, int], dict[str, int]] = {}
    for block in graph.blocks:
        for index, operation in enumerate(block.operations):
            op: tuple[Any, ...] = operation
            if op[0] != "ExternCall":
                continue
            position = (block.id, index)
            sites[position] = f"{block.id}:{index}"
            spec = functions.get(op[1])
            orders[position] = (
                dict(zip(op[2], spec.measurement_order, strict=False)) if spec else {}
            )
    if not sites:
        return ()
    return _bind_sites(
        graph, functions, version=version, measurements_at=orders.__getitem__, sites=sites
    )


_PERIOD = 1 << 17


def _phase_delta(graph: ControlFlowGraph, variable: object, previous: Visit) -> int:
    """按原变量表读取前驱块末次调用的有符号转数。半字按最近偶数舍入。"""
    if type(variable) is not int or not 0 <= variable < len(graph.variables):
        raise GraphError("extern_argument", "delta_var", "variable index", variable)
    name = graph.variables[variable][0]
    if not previous.calls:
        raise GraphError("extern_argument", "delta_var", "previous call", name)
    result, _ = previous.calls[-1]
    bound = result.request.bound
    kind = bound.function.result_type
    if bound.call.result != name or not isinstance(kind, FixedType):
        raise GraphError("extern_argument", "delta_var", "fixed call result", name)
    scale = 1 << kind.frac_bits
    whole, rest = divmod(result.value * _PERIOD, scale)
    if 2 * rest > scale or (2 * rest == scale and whole % 2):
        whole += 1
    return whole % _PERIOD


class Observation(NamedTuple):
    """记录测量路径的终态。缺测时保留当前块已执行的操作。"""

    status: Literal["returned", "observed_prefix", "missing_input"]
    visits: tuple[Visit, ...]
    next_edge: str | None
    request: str | None


def evaluate(
    graph: ControlFlowGraph,
    measurements: Iterable[int],
    window: int,
    *,
    entry_values: Mapping[str, int] | None = None,
    declarations: Mapping[str, str] | None = None,
    functions: Mapping[str | int, FunctionSpec] | None = None,
    version: str = "",
    returns: Iterable[int] = (),
    initial_frames: Mapping[str, int] | None = None,
) -> tuple[Visit, ...]:
    """按 observe 的参数求值。只返回访问记录。缺测时抛出 GraphError。"""
    result = observe(
        graph,
        measurements,
        window,
        entry_values=entry_values,
        declarations=declarations,
        functions=functions,
        version=version,
        returns=returns,
        initial_frames=initial_frames,
    )
    if result.request is not None:
        raise GraphError("missing_input", result.request, "bit", None)
    return result.visits


def observe(
    graph: ControlFlowGraph,
    measurements: Iterable[int],
    window: int,
    *,
    entry_values: Mapping[str, int] | None = None,
    declarations: Mapping[str, str] | None = None,
    functions: Mapping[str | int, FunctionSpec] | None = None,
    version: str = "",
    returns: Iterable[int] = (),
    initial_frames: Mapping[str, int] | None = None,
) -> Observation:
    """沿当前路径取测量值。计数循环按原边回到入口。

    Args:
        graph: 通过前端检查的条件图、计数循环图或测量循环图。
        measurements: 按执行顺序提供的测量位。
        window: 测量循环的体访问上限。入口测量另计。有界图执行到返回。
        entry_values: 首次进入图时提供的整数存储码。
        declarations: 图中各变量的声明区域。单区域图可省略。
        functions: 位型和定点调用使用的函数表。
        version: 本次执行要求的函数表版本。
        returns: 按动态调用顺序提供的整数存储码。
        initial_frames: 每个初始相位字都必须是 17 位无符号整数。未指定的目标帧从零开始。

    Returns:
        正常退出时返回 returned。截止时返回 observed_prefix。
        next_edge 保存截止时选中的原边。此时尚未访问目标块。
        缺测时返回 missing_input。request 保存未满足的请求位置。
        visits 的末项保留请求前的状态。

    Raises:
        GraphError: 输入不合法、调用返回记录不足或图含不支持的操作。
    """
    if type(window) is not int or window < 1:
        raise GraphError("invalid_window", "window", "positive integer", window)
    bindings = check_values(graph, entry_values=entry_values, declarations=declarations)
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
    measured_loops = {
        edge.source
        for edge in graph.edges
        if edge.source == edge.target
        and edge.label is not None
        and any(op[0] == "measure" for op in blocks[edge.source].operations)
    }
    # 双入口环按测量块计步。出口继承支配块的环境。
    paired = {
        source: region.entries
        for region in graph.regions
        if len(region.entries) == 2
        for source in region.entries
        if any(op[0] == "measure" for op in blocks[source].operations)
    }
    steps = 0
    loop_exit = None
    exits: dict[str, dict[str, int]] = {}
    visits: list[Visit] = []
    frames = {} if initial_frames is None else dict(initial_frames)
    for frame, word in frames.items():
        if type(word) is not int or not 0 <= word < _PERIOD:
            raise GraphError("result_range", f"initial_frames.{frame}", (0, _PERIOD - 1), word)
    stream = iter(measurements)
    cursor = 0
    replies = iter(returns)
    return_cursor = 0
    block = blocks[graph.entry]
    incoming = None
    passed = {name: initial[name] for name in block.parameters}
    slots = MeasurementSlots()
    sources = CallMeasurements(slots)
    execution = CallExecution(_calls(graph, functions or {}, version), sources)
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
        # 测量循环的出口使用最后一次复测。入口直达出口时保留首测。
        parent = loop_exit or max(ancestors, key=lambda key: len(dom[key]), default=None)
        loop_exit = None
        values = exits[parent].copy() if parent is not None else {}
        if incoming is None:
            values.update(initial)
        values.update(passed)
        handles = references[parent].copy() if parent is not None else {}
        for parameter in passed:
            handles.pop(parameter, None)
        missing = None
        events = []
        measured = []
        generations = []
        increments = set()
        gates = []
        plays = []
        for index, operation in enumerate(block.operations):
            op: tuple[Any, ...] = operation
            match op:
                case ("measure", slot, name):
                    raw = next(stream, None)
                    if raw is None:
                        missing = f"measurements[{cursor}]"
                        break
                    bit = _code(raw, "bit", f"measurements[{cursor}]")
                    values[name] = bit
                    measured.append((slot, bit))
                    handles[name] = sources.measure(
                        name,
                        slot,
                        bit,
                        acquisition=f"blocks.{block.id}.operations[{index}]",
                        path=tuple(route),
                        visit=len(visits),
                        valid_time=0,
                    )
                    generations.append(handles[name].generation)
                    cursor += 1
                case ("ExternCall", _, _, _, name):
                    request = execution.issue(
                        (block.id, index), handles, visit=len(visits), at_ns=0
                    )
                    arguments = tuple(read(arg) for arg in request.bound.call.args)
                    try:
                        result = execution.consume(request, replies)
                    except GraphError as error:
                        if error.code != "undefined_value":
                            raise
                        raise GraphError(
                            "missing_input", f"returns[{return_cursor}]", kinds[name], None
                        ) from error
                    return_cursor += 1
                    values[name] = result.value
                    handles.pop(name, None)
                    events.append((result, arguments))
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
                case ("ShiftPhase", target, float(radians)):
                    key = f"d{target}" if isinstance(target, int) else target
                    delta = round(radians / tau * _PERIOD)
                    frames[key] = (frames.get(key, 0) + delta) % _PERIOD
                    gates.append(op)
                case ("ShiftPhase", str(frame), ("delta_var", variable)) if visits:
                    delta = _phase_delta(graph, variable, visits[-1])
                    frames[frame] = (frames.get(frame, 0) + delta) % _PERIOD
                    gates.append(op)
                case ("Play", str(frame)) if frame in frames:
                    plays.append((frame, frames[frame]))
                    gates.append(op)
                case ("X" | "CZ", *_):
                    gates.append(operation)
                case _:
                    raise GraphError(
                        "invalid_operation",
                        f"blocks.{block.id}.operations[{index}]",
                        "measure, ExternCall, assign, increment, below, ShiftPhase, Play, X or CZ",
                        op[0],
                    )
        exits[block.id] = values
        references[block.id] = handles
        term: tuple[Any, ...] | None = block.terminator
        assert term is not None
        results = (
            tuple(read(name) for name in term[1])
            if missing is None and term[0] == "return"
            else None
        )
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
                tuple(events),
                return_cursor,
                tuple(frames.items()),
                tuple(plays),
            )
        )
        if missing is not None:
            return Observation("missing_input", tuple(visits), None, missing)
        if results is not None:
            return Observation("returned", tuple(visits), None, None)
        label = None
        if term[0] == "branch":
            name, target = _branch_predicate(term[1], f"blocks.{block.id}.terminator[1]", values)
            label = int(read(name) == target)
        edge = edges[block.id, label]
        incoming = edge.id
        route.append(incoming)
        passed = {name: read(arg) for name, arg in bindings[edge.id]}
        if block.id in measured_loops:
            steps += 1
            if edge.target != block.id:
                loop_exit = block.id
            elif steps >= window:
                return Observation("observed_prefix", tuple(visits), edge.id, None)
        elif block.id in paired:
            steps += 1
            if edge.target in paired[block.id] and steps >= window:
                return Observation("observed_prefix", tuple(visits), edge.id, None)
        elif edge.target in exits:
            # 只允许将递增值传回对应的入口形参。新一轮不继承旧块的局部值。
            if edge.target != graph.entry or increments.isdisjoint(edge.args):
                raise GraphError("unsupported_loop", edge.target, "counter back edge", incoming)
            execution.next_round()
            exits.clear()
            references.clear()
        block = blocks[edge.target]
