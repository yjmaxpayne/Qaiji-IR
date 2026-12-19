# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按原始块和边检查变量的定义、声明区域与传参类型。"""

from collections.abc import Mapping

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

    Raises:
        GraphError: 变量缺少定义、越过声明区域或类型不符。
    """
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
            _match(location, "bit", variable(term[1], location))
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
    return bindings


def _match(location: str, expected: str, actual: str) -> None:
    if actual != expected:
        raise GraphError("merge_type", location, expected, actual)
