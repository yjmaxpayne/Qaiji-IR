# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按原始块和边检查变量的定义、声明区域与传参类型。"""

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, NamedTuple

from qaiji.core.classical_expr import BitType, ClassicalTypeError, Const, FixedType, TimeType
from qaiji.core.program.cfg import Block, ControlFlowGraph, Edge, GraphError, Instruction


def _dominators(graph: ControlFlowGraph) -> dict[str, set[str]]:
    """除入口外，支配块必须支配该块的每个前驱。"""
    predecessors: dict[str, list[str]] = {block.id: [] for block in graph.blocks}
    for edge in graph.edges:
        predecessors[edge.target].append(edge.source)
    all_blocks = set(predecessors)
    dom = dict.fromkeys(predecessors, all_blocks)
    dom[graph.entry] = {graph.entry}
    changed = True
    while changed:
        changed = False
        for name, sources in predecessors.items():
            if name == graph.entry:
                continue
            shared = set.intersection(*(dom[source] for source in sources))
            current = shared | {name}
            if current != dom[name]:
                dom[name] = current
                changed = True
    return dom


def _target(op: Instruction) -> int | None:
    """目标位置沿用图编码器中的操作格式。"""
    match op:
        case ("assign", _, _):
            return 1
        case ("measure" | "increment", _, _):
            return 2
        case ("below", _, _, _):
            return 3
        case ("call" | "ExternCall", _, tuple(), _, _):
            return 4
    return None


def _writes(block: Block) -> set[str]:
    names = set(block.parameters)
    for op in block.operations:
        index = _target(op)
        if index is not None and isinstance(name := op[index], str):
            names.add(name)
    return names


def check_values(
    graph: ControlFlowGraph,
    *,
    declarations: Mapping[str, str] | None = None,
    entry_values: Mapping[str, int] | None = None,
) -> dict[str, tuple[tuple[str, str], ...]]:
    """按原始边标识返回形参与实参的有序配对。

    Args:
        graph: 已通过结构检查的图。
        declarations: 每个变量的声明区域。只有单区域图可省略此表。
        entry_values: 入口已提供的变量值。静态检查只使用变量名。

    Returns:
        原边标识到有序配对元组的映射。

    Raises:
        GraphError: 变量缺少定义、越过声明区域或类型不符。
    """
    bindings = _bindings(graph, declarations, entry_values)
    _check_types(graph)
    return bindings


def _branch_predicate(value: object, location: str, names: Iterable[str]) -> tuple[str, int]:
    """返回条件引用的变量和使条件为真的位值。保留原图的分支标签。"""
    match value:
        case str() as key:
            return key, 1
        case ("eq", str() as key, (0 | 1) as bit) if type(bit) is int:
            return key, bit
    raise GraphError("undefined_value", location, tuple(names), value)


def _bindings(
    graph: ControlFlowGraph,
    declarations: Mapping[str, str] | None,
    entry_values: Mapping[str, int] | None,
) -> dict[str, tuple[tuple[str, str], ...]]:
    """先检查定义、作用域与常量。入口值由执行路径检查。"""
    parents = {r.id: r.parent for r in graph.regions}
    types = dict(graph.types)
    variables = dict(graph.variables)
    initial = set(entry_values or ())
    if declarations is None and len(parents) == 1:
        declarations = dict.fromkeys(variables, next(iter(parents)))
    regions = dict(declarations or {})
    for table, names in (("declarations", regions), ("entry", entry_values or {})):
        for name in names:
            if name not in variables:
                raise GraphError("undefined_value", f"{table}.{name}", tuple(variables), name)
    for name, kind in variables.items():
        if regions.get(name) not in parents:
            raise GraphError(
                "scope_escape", f"declarations.{name}", tuple(parents), regions.get(name)
            )
        if kind not in types:
            raise GraphError("merge_type", f"variables.{name}", tuple(types), kind)

    blocks = {b.id: b for b in graph.blocks}
    outgoing: dict[str, list[Edge]] = {b.id: [] for b in graph.blocks}
    for edge in graph.edges:
        outgoing[edge.source].append(edge)
    writes = {b.id: _writes(b) for b in graph.blocks}
    dom = _dominators(graph)
    bindings: dict[str, tuple[tuple[str, str], ...]] = {}

    def check_block(block: Block) -> None:
        path = f"blocks.{block.id}"
        visible = set()
        region: str | None = block.region
        while region is not None:
            visible.add(region)
            region = parents[region]
        defined = initial.copy()
        for source in dom[block.id] - {block.id}:
            defined.update(writes[source])

        def variable(value: object, location: str, *, read: bool = True) -> str:
            if not isinstance(value, str) or value not in variables:
                raise GraphError("undefined_value", location, tuple(variables), value)
            if regions[value] not in visible:
                raise GraphError("scope_escape", location, regions[value], block.region)
            if read and value not in defined:
                raise GraphError("undefined_value", location, "dominating definition", value)
            return types[variables[value]]

        for i, parameter in enumerate(block.parameters):
            location = f"{path}.parameters[{i}]"
            variable(parameter, location, read=False)
            if block.id == graph.entry and parameter not in initial:
                raise GraphError("undefined_value", location, "entry value", parameter)
            defined.add(parameter)

        for i, op in enumerate(block.operations):
            index = _target(op)
            if index is None:
                continue
            position = f"{path}.operations[{i}]"
            args: tuple[object, ...] = op
            dest = args[index]
            location = f"{position}[{index}]"
            kind = variable(dest, location, read=False)
            if args[0] == "measure":
                _match(location, "bit", kind)
            elif args[0] == "assign" and isinstance(args[2], str):
                _match(f"{position}[2]", kind, variable(args[2], f"{position}[2]"))
            elif args[0] == "increment":
                _match(f"{position}[1]", kind, variable(args[1], f"{position}[1]"))
            elif args[0] == "below":
                _match(location, "bit", kind)
                left = variable(args[1], f"{position}[1]")
                if isinstance(args[2], str):
                    _match(f"{position}[2]", left, variable(args[2], f"{position}[2]"))
            elif args[0] in ("call", "ExternCall"):
                inputs = args[2]
                assert isinstance(inputs, tuple)
                for j, arg in enumerate(inputs):
                    variable(arg, f"{position}[2][{j}]")
            assert isinstance(dest, str)
            defined.add(dest)

        term: tuple[object, ...] | None = block.terminator
        assert term is not None
        if term[0] == "branch":
            location = f"{path}.terminator[1]"
            key, _ = _branch_predicate(term[1], location, variables)
            _match(location, "bit", variable(key, location))
        elif term[0] == "return":
            results = term[1]
            assert isinstance(results, tuple)
            for i, result in enumerate(results):
                variable(result, f"{path}.results[{i}]")

        for edge in outgoing[block.id]:
            params = blocks[edge.target].parameters
            args_on_edge = edge.args
            position = f"edges.{edge.id}.args"
            if len(args_on_edge) != len(params):
                raise GraphError("merge_type", position, len(params), len(args_on_edge))
            pairs = tuple(zip(params, args_on_edge, strict=False))
            for i, (parameter, arg) in enumerate(pairs):
                location = f"{position}[{i}]"
                actual = variable(arg, location)
                if parameter not in variables:
                    raise GraphError(
                        "undefined_value",
                        f"blocks.{edge.target}.parameters[{i}]",
                        tuple(variables),
                        parameter,
                    )
                _match(location, types[variables[parameter]], actual)
            bindings[edge.id] = pairs

    for block in graph.blocks:
        check_block(block)
    _check_operands(graph, {name: types[key] for name, key in graph.variables})
    return bindings


def _match(location: str, expected: str, actual: str) -> None:
    if actual != expected:
        raise GraphError("merge_type", location, expected, actual)


_Site = tuple[str, int | None, str]


def _fresh_dominators(predecessors: dict[str, set[str]]) -> dict[str, set[str | None]]:
    """求本轮必经的块。None 表示尚未回访过任何块。"""
    fresh: dict[str, set[str | None]] = {key: {key} for key in predecessors}
    # 从最小集合开始。若沿前驱能绕过某个支配块成环，回访就可能清除其快照。
    changed = True
    while changed:
        changed = False
        for key, sources in predecessors.items():
            common = set.intersection(*(fresh[s] for s in sources)) if sources else {None}
            if not common <= fresh[key]:
                fresh[key].update(common)
                changed = True
    return fresh


def reaching_definitions(
    graph: ControlFlowGraph,
    *,
    declarations: Mapping[str, str] | None = None,
    entry_values: Mapping[str, int] | None = None,
) -> dict[str, dict[str, frozenset[_Site]]]:
    """按原始块标识与形参名返回所有可能的定义点。

    定义点记录原始块、操作下标和变量名。入口初值的下标为 None。
    形参转发原定义点。每条写操作产生一个新定义点。

    Args:
        graph: 已通过结构检查的图。
        declarations: 变量的声明区域。单区域图可省略此表。
        entry_values: 入口初值。分析只使用变量名。

    Returns:
        按原块和形参索引的定义点集合。

    Raises:
        GraphError: 变量缺少定义、越过声明区域或类型不符。
    """
    bindings = check_values(graph, declarations=declarations, entry_values=entry_values)
    initial: dict[str, set[_Site]] = {
        name: {(graph.entry, None, name)} for name in entry_values or ()
    }
    parameters: dict[str, dict[str, set[_Site]]] = {
        block.id: {name: set() for name in block.parameters} for block in graph.blocks
    }
    for name, sites in parameters[graph.entry].items():
        sites.update(initial[name])

    # 每块只保留同名变量的最后一次写入。形参集合保持引用，供回边更新。
    writes = {key: dict(values) for key, values in parameters.items()}
    measures: dict[str, dict[str, set[_Site]]] = {key: {} for key in parameters}
    for block in graph.blocks:
        for index, op in enumerate(block.operations):
            target = _target(op)
            if target is not None:
                dest = op[target]
                assert isinstance(dest, str)
                writes[block.id][dest] = {(block.id, index, dest)}
                if op[0] == "measure":
                    # 同名赋值会生成快照，但不会删除该变量的测量句柄。
                    measures[block.id][dest] = writes[block.id][dest]

    # 支配块构成一条链。最接近边源的写入覆盖较早的定义。
    dom = _dominators(graph)
    predecessors: dict[str, set[str]] = {key: set() for key in parameters}
    for edge in graph.edges:
        predecessors[edge.target].add(edge.source)
    fresh = _fresh_dominators(predecessors)

    def latest(start: str, name: str, owner: str | None, direct: bool) -> set[_Site]:
        """逆查每条路径上的末次测量。回到支配块的边会清空句柄。"""
        sites: set[_Site] = set()
        pending = [start]
        seen: set[str] = set()
        while pending:
            key = pending.pop()
            if key in seen or (not direct and owner in fresh[key]):
                continue
            seen.add(key)
            if name in measures[key]:
                sites.update(measures[key][name])
            else:
                pending.extend(pred for pred in predecessors[key] if key not in dom[pred])
        return sites

    links: list[tuple[set[_Site], set[_Site]]] = []
    for edge in graph.edges:
        visible = initial.copy()
        owners: dict[str, str] = {}
        for source in sorted(dom[edge.source], key=lambda key: len(dom[key])):
            visible.update(writes[source])
            owners.update(dict.fromkeys(writes[source], source))
        for parameter, argument in bindings[edge.id]:
            owner = owners.get(argument)
            direct = owner is not None and measures[owner].get(argument) is visible[argument]
            if direct:
                visible[argument] = latest(edge.source, argument, owner, True)
            elif owner not in fresh[edge.source]:
                # 回访可能清除支配块快照。为此路径另取本轮测量，不改形参本身。
                fallback = latest(edge.source, argument, owner, False)
                links.append((parameters[edge.target][parameter], fallback))
            links.append((parameters[edge.target][parameter], visible[argument]))

    # 每次新增的定义点都来自有限的入口或写操作。只沿显式传参传播。
    changed = True
    while changed:
        changed = False
        for destination, incoming in links:
            if not incoming <= destination:
                destination.update(incoming)
                changed = True

    return {
        key: {name: frozenset(sites) for name, sites in values.items()}
        for key, values in parameters.items()
    }


class ValueVisit(NamedTuple):
    """保留原块与入边标识。游标是本块结束时已消费的测量数。"""

    block: str
    incoming: str | None
    parameters: tuple[int, ...]
    cursor: int
    results: tuple[int, ...]


def _value_type(kind: str) -> BitType | FixedType | TimeType:
    """解析声明。检查位宽时不构造常量或计算码值范围。"""
    if kind == "bit":
        return BitType()
    if fixed := re.fullmatch(r"fixed\(([0-9]+),([0-9]+),(signed|unsigned)\)", kind):
        width, frac, sign = fixed.groups()
        return FixedType(int(width), int(frac), sign == "signed")
    if time := re.fullmatch(r"time\(([0-9]+)\)", kind):
        return TimeType(int(time[1]))
    raise ValueError(kind)


def _check_types(graph: ControlFlowGraph) -> None:
    """检查全部声明，包括只在边上传递的字。"""
    for key, kind in graph.types:
        try:
            _value_type(kind)
        except (ClassicalTypeError, ValueError) as exc:
            raise GraphError("merge_type", f"types.{key}", "classical type", kind) from exc


def _code(value: object, kind: str, location: str) -> int:
    """用经典常量的范围检查验证存储码。"""
    if type(value) is not int:
        raise GraphError("merge_type", location, kind, value)
    try:
        return Const(value, _value_type(kind)).value
    except (ClassicalTypeError, ValueError) as exc:
        raise GraphError("merge_type", location, kind, value) from exc


def _check_operands(graph: ControlFlowGraph, kinds: dict[str, str]) -> None:
    """检查所有前驱的常量。未访问的块不消耗测量。"""
    for block in graph.blocks:
        for i, name in enumerate(block.parameters):
            if name in block.parameters[:i]:
                raise GraphError(
                    "merge_type", f"blocks.{block.id}.parameters[{i}]", "unique parameter", name
                )
        for i, op in enumerate(block.operations):
            path = f"blocks.{block.id}.operations[{i}]"
            args: tuple[Any, ...] = op
            match args:
                case ("assign", name, value) if not isinstance(value, str):
                    _code(value, kinds[name], path + "[2]")
                case ("below", name, limit, _) if not isinstance(limit, str):
                    _code(limit, kinds[name], path + "[2]")


def trace_values(
    graph: ControlFlowGraph,
    measurements: Iterable[int],
    *,
    declarations: Mapping[str, str] | None = None,
    entry_values: Mapping[str, int] | None = None,
    slots: "MeasurementSlots | None" = None,
) -> Iterator[ValueVisit]:
    """沿实际路径逐块取值。每次只读取当前块需要的测量。

    Args:
        graph: 只含经典取值和无写入门操作的图。
        measurements: 按访问顺序排列的测量位。
        declarations: 各变量的声明区域。单区域图可省略。
        entry_values: 首次进入图时的整数存储码。
        slots: 本次执行的测量槽表。默认创建新表。
            量子位编号标识逻辑槽。输入位已有效，读写时刻均为零。

    Yields:
        各块的形参值、游标与返回值。无界图由调用者控制观察长度。

    Raises:
        GraphError: 定义、类型或作用域错误，测量缺失或过期，或操作不受支持。
    """
    bindings = _bindings(graph, declarations, entry_values)
    types = dict(graph.types)
    kinds = {name: types[key] for name, key in graph.variables}
    initial = {
        name: _code(value, kinds[name], f"entry.{name}")
        for name, value in (entry_values or {}).items()
    }
    # 保留入口码的诊断位置和顺序，再检查其余声明。
    _check_types(graph)
    blocks = {b.id: b for b in graph.blocks}
    edges: dict[tuple[str, int | None], Edge] = {(e.source, e.label): e for e in graph.edges}
    dom = _dominators(graph)
    parents = {
        key: max(sources - {key}, key=lambda k: len(dom[k]))
        for key, sources in dom.items()
        if key != graph.entry
    }
    exits: dict[str, dict[str, int]] = {}
    table = MeasurementSlots() if slots is None else slots
    measured: dict[str, ResultHandle] = {}
    route: list[str] = []
    edges_taken: list[str] = []

    def read(name: str) -> int:
        # 形参和赋值都保存位快照。直接引用测量变量时才读取当前句柄。
        if name in values:
            return values[name]
        if name not in measured:
            raise GraphError("undefined_value", name, "value in current iteration", None)
        handle = measured[name]
        return table.read(
            handle, acquisition=handle.acquisition, path=handle.path, visit=handle.visit, at_ns=0
        )

    stream = iter(measurements)
    cursor = 0
    block = blocks[graph.entry]
    incoming: str | None = None
    passed = {name: initial[name] for name in block.parameters}
    while True:
        # 路径回到祖先块时开始新一轮。仅保留入边已复制的实参。
        if block.id in route:
            del route[route.index(block.id) :]
            exits.clear()
            measured.clear()
        route.append(block.id)
        parent = parents.get(block.id, "")
        values = initial.copy() if incoming is None else exits.get(parent, {}).copy()
        values.update(passed)
        for i, op in enumerate(block.operations):
            path = f"blocks.{block.id}.operations[{i}]"
            args: tuple[Any, ...] = op
            match args:
                case ("measure", slot, name):
                    bit = next(stream, None)
                    if bit is None:
                        raise GraphError("undefined_value", f"measurements[{cursor}]", "bit", None)
                    value = _code(bit, "bit", f"measurements[{cursor}]")
                    measured[name] = table.write(
                        slot,
                        value,
                        acquisition=path,
                        path=tuple(edges_taken),
                        visit=len(edges_taken),
                        valid_time=0,
                    )
                    values.pop(name, None)
                    cursor += 1
                case ("assign", name, source):
                    values[name] = read(source) if isinstance(source, str) else source
                case ("increment", source, name):
                    values[name] = _code(read(source) + 1, kinds[name], path + "[2]")
                case ("below", source, limit, name):
                    bound = read(limit) if isinstance(limit, str) else limit
                    values[name] = int(read(source) < bound)
                case ("X" | "CZ" | "ShiftPhase" | "Play", *_):
                    pass
                case _:
                    raise GraphError("invalid_operation", path, "value operation", op[0])
        exits[block.id] = values
        term: tuple[Any, ...] | None = block.terminator
        assert term is not None
        results = tuple(read(k) for k in term[1]) if term[0] == "return" else ()
        yield ValueVisit(block.id, incoming, tuple(passed.values()), cursor, results)
        if term[0] == "return":
            return
        label = None
        if term[0] == "branch":
            key, bit = _branch_predicate(term[1], f"blocks.{block.id}.terminator[1]", kinds)
            label = int(read(key) == bit)
        edge = edges[block.id, label]
        incoming = edge.id
        edges_taken.append(incoming)
        passed = {name: read(arg) for name, arg in bindings[edge.id]}
        block = blocks[edge.target]


class ResultHandle(NamedTuple):
    """标记一次槽写入。有效时刻的单位为 ns。"""

    slot: int
    acquisition: str
    path: tuple[str, ...]
    visit: int
    generation: int
    valid_time: int


def _natural(name: str, value: int) -> None:
    if type(value) is not int or value < 0:
        raise GraphError("invalid_shape", name, "nonnegative integer", value)


def _check_origin(acquisition: str, path: tuple[str, ...], visit: int) -> None:
    if type(acquisition) is not str:
        raise GraphError("invalid_shape", "acquisition", "string", acquisition)
    if type(path) is not tuple or any(type(edge) is not str for edge in path):
        raise GraphError("invalid_shape", "path", "edge identifiers", path)
    _natural("visit", visit)


class MeasurementSlots:
    """保存一次执行中每个槽的最新测量。每次写入都会使旧句柄失效。"""

    def __init__(self) -> None:
        self._slots: dict[int, tuple[ResultHandle, int]] = {}

    def write(
        self,
        slot: int,
        bit: int,
        *,
        acquisition: str,
        path: tuple[str, ...],
        visit: int,
        valid_time: int,
    ) -> ResultHandle:
        """写入测量位。返回本次写入的句柄。

        Args:
            slot: 槽号。
            bit: 测量位。
            acquisition: 采集标识。
            path: 到达采集点的原始边序列。
            visit: 采集点的访问序号。
            valid_time: 结果开始有效的时刻，单位为 ns。

        Raises:
            GraphError: 位值、标识、序号或时刻不合法。
        """
        _natural("slot", slot)
        _check_origin(acquisition, path, visit)
        _natural("valid_time", valid_time)
        value = _code(bit, "bit", "bit")
        previous = self._slots.get(slot)
        generation = 1 if previous is None else previous[0].generation + 1
        handle = ResultHandle(slot, acquisition, path, visit, generation, valid_time)
        self._slots[slot] = handle, value
        return handle

    def read(
        self,
        handle: ResultHandle,
        *,
        acquisition: str,
        path: tuple[str, ...],
        visit: int,
        at_ns: int,
    ) -> int:
        """按预期来源读取测量位。

        Args:
            handle: 本表最近一次写入该槽时返回的原句柄。
            acquisition: 预期的采集标识。
            path: 到达该采集点的原始边序列。
            visit: 预期的访问序号。
            at_ns: 读取时刻，单位为 ns。

        Raises:
            GraphError: 输入不合法、槽未定义、句柄过期或读取过早。
        """
        if type(handle) is not ResultHandle:
            raise GraphError("invalid_shape", "handle", "ResultHandle", type(handle).__name__)
        _natural("slot", handle.slot)
        _check_origin(acquisition, path, visit)
        _natural("at_ns", at_ns)
        location = f"slots[{handle.slot}]"
        record = self._slots.get(handle.slot)
        if record is None:
            raise GraphError("undefined_value", location, "measurement", None)
        current, value = record
        # 不同执行可产生字段完全相同的句柄。仅当前槽持有的原句柄有效。
        if current is not handle:
            raise GraphError("stale_result", location, "current handle", handle)
        origin = (acquisition, path, visit)
        actual = (current.acquisition, current.path, current.visit)
        if origin != actual:
            raise GraphError("stale_result", location, origin, actual)
        if at_ns < current.valid_time:
            raise GraphError("result_not_ready", location, current.valid_time, at_ns)
        return value
