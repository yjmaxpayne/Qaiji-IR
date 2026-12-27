# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图保留原始标识和操作顺序。来源表由调用方单独保存。"""

import math
from collections.abc import Generator, Iterator, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Literal

from qaiji.exceptions import QaijiIRError

CFG_VERSION = "qaiji.cfg/1"
type Instruction = tuple[str, *tuple[object, ...]]


class GraphError(QaijiIRError, ValueError):
    """记录首个结构错误的位置、期望值和实值。"""

    def __init__(self, code: str, location: str, expected: object, actual: object) -> None:
        self.code = code
        self.location = location
        self.expected = expected
        self.actual = actual
        try:
            displayed = repr(actual)
        except (ValueError, RecursionError):
            # 整数位数或容器深度超出显示限制时，actual 仍保留原值。
            displayed = f"<{type(actual).__name__}>"
        super().__init__(f"{code} at {location}. Expected {expected!r}. Got {displayed}.")


@dataclass(frozen=True, slots=True)
class Region:
    """入口列出块。子区出口列出边。根区出口列出返回块。"""

    id: str
    parent: str | None
    entries: tuple[str, ...]
    exits: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Block:
    """块按顺序保存形参和操作。末尾单列终结指令。"""

    id: str
    region: str
    parameters: tuple[str, ...]
    operations: tuple[Instruction, ...]
    terminator: Instruction | None


@dataclass(frozen=True, slots=True)
class Edge:
    """边保留原始标识。跳转边不带标签。实参按形参位置排列。"""

    id: str
    source: str
    target: str
    label: Literal[0, 1] | None
    args: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ControlFlowGraph:
    """按声明顺序保存图。类型表和变量表分别关联类型描述与类型标识。

    Raises:
        GraphError: 表字段无效、参数非有限、边悬空、边跨越未授权区域、终结指令或返回签名无效。
    """

    entry: str
    regions: tuple[Region, ...]
    blocks: tuple[Block, ...]
    edges: tuple[Edge, ...]
    types: tuple[tuple[str, str], ...]
    variables: tuple[tuple[str, str], ...]
    result_signature: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "blocks", _check_shape(self))
        _check_ids("regions", [r.id for r in self.regions])
        _check_ids("blocks", [b.id for b in self.blocks])
        _check_ids("edges", [e.id for e in self.edges])
        _check_ids("types", [name for name, _ in self.types])
        _check_ids("variables", [name for name, _ in self.variables])

        regions = {region.id: region for region in self.regions}
        blocks = {block.id: block for block in self.blocks}
        if self.entry not in blocks:
            raise GraphError("dangling_entry", "entry", tuple(blocks), self.entry)
        _check_tree(self.entry, regions)
        paths: dict[str, list[Region]] = {}
        terms = {}
        for block in self.blocks:
            terms[block.id] = _terminator(block)
            if block.region not in regions:
                raise GraphError(
                    "invalid_region", f"blocks.{block.id}.region", tuple(regions), block.region
                )
            paths[block.id] = _ancestors(block.region, regions)

        # 程序入口没有对应的跨区边。根区已单独检查，子区从外到内检查。
        for region in reversed(paths[self.entry][:-1]):
            if self.entry not in region.entries:
                raise GraphError("region_crossing", "entry", f"{region.id}.entries", self.entry)

        successors: dict[str, list[str]] = {name: [] for name in blocks}
        outgoing: dict[str, list[Edge]] = {name: [] for name in blocks}
        for edge in self.edges:
            if edge.target not in blocks:
                raise GraphError(
                    "dangling_target", f"edges.{edge.id}.target", tuple(blocks), edge.target
                )
            if edge.source not in blocks:
                raise GraphError(
                    "dangling_source", f"edges.{edge.id}.source", tuple(blocks), edge.source
                )
            successors[edge.source].append(edge.target)
            outgoing[edge.source].append(edge)
            _check_crossing(edge, paths)

        edges = {edge.id: edge for edge in self.edges}
        for region in self.regions:
            _check_boundaries(region, paths, edges, terms)
        _check_reachable(self.entry, successors)
        _check_outputs(self, terms, outgoing)

    def cyclic_components(self) -> frozenset[frozenset[str]]:
        """返回包含环的各强连通分量的块标识集合。"""
        successors: dict[str, list[str]] = {block.id: [] for block in self.blocks}
        predecessors: dict[str, list[str]] = {block.id: [] for block in self.blocks}
        for edge in self.edges:
            successors[edge.source].append(edge.target)
            predecessors[edge.target].append(edge.source)

        # 按原图的逆后序遍历反图。显式栈避免长路径耗尽递归深度。
        assigned: set[str] = set()
        cycles: set[frozenset[str]] = set()
        for start in reversed(_postorder(successors)):
            if start in assigned:
                continue
            component = {start}
            pending = [start]
            while pending:
                for source in predecessors[pending.pop()]:
                    if source not in assigned and source not in component:
                        component.add(source)
                        pending.append(source)
            assigned.update(component)
            if len(component) > 1 or start in successors[start]:
                cycles.add(frozenset(component))
        return frozenset(cycles)


def _require(value: object, kind: type, path: str | list[str]) -> None:
    # 参数路径可能很长。只有诊断需要完整的路径。
    def location() -> str:
        return path if isinstance(path, str) else "".join(path)

    if type(value) is not kind:
        raise GraphError("invalid_shape", location(), kind.__name__, type(value).__name__)
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise GraphError("invalid_text", location(), "UTF-8", error.start) from error


def _names(values: tuple[str, ...], path: str) -> None:
    _require(values, tuple, path)
    for index, name in enumerate(values):
        _require(name, str, f"{path}[{index}]")


@dataclass(frozen=True, slots=True, eq=False)
class _ParameterObject(Mapping[str, object]):
    """保留映射的值相等语义。块和图可共享不可变的参数快照。"""

    _data: MappingProxyType[str, object]

    def __getitem__(self, key: str) -> object:
        return self._data[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def __deepcopy__(self, memo: dict[int, object]) -> "_ParameterObject":
        return self


def _walk(root: Generator[Any, Any, Any]) -> Any:
    """显式保存父节点的迭代位置。子节点返回时，向父节点传回结果。"""
    stack = [root]
    result = None
    while stack:
        try:
            child = stack[-1].send(result)
        except StopIteration as done:
            stack.pop()
            result = done.value
        else:
            stack.append(child)
            result = None
    return result


def _freeze_parameter(value: object, path: str) -> object:
    active: set[int] = set()
    parts = [path]

    def visit(node: object) -> Generator[Any, Any, object]:
        if not isinstance(node, (tuple, list, dict, MappingProxyType, _ParameterObject)):
            return _parameter_scalar(node, parts)
        # 只检查当前祖先。相邻参数可以复用同一个可变容器。
        if id(node) in active:
            raise GraphError("invalid_shape", path, "JSON value", "excessive nesting")
        active.add(id(node))
        if isinstance(node, (tuple, list)):
            items = []
            for index, child in enumerate(node):
                parts.append(f"[{index}]")
                items.append((yield visit(child)))
                parts.pop()
            frozen: object = tuple(items)
        else:
            result = {}
            for i, (key, item) in enumerate(node.items()):
                parts.append(f".keys[{i}]")
                _require(key, str, parts)
                parts[-1] = f".{key}"
                result[key] = yield visit(item)
                parts.pop()
            frozen = _ParameterObject(MappingProxyType(result))
        active.remove(id(node))
        return frozen

    return _walk(visit(value))


def _parameter_scalar(value: object, parts: list[str]) -> object:
    if value is None or type(value) is bool:
        return value
    if type(value) is int:
        try:
            str(value)
        except ValueError as error:
            raise GraphError(
                "invalid_shape", "".join(parts), "decimal integer", "too many digits"
            ) from error
        return value
    if type(value) is float:
        if not math.isfinite(value):
            raise GraphError("non_finite", "".join(parts), "finite", str(value))
        return value
    if isinstance(value, str):
        _require(value, str, parts)
        return value
    raise GraphError("invalid_shape", "".join(parts), "JSON value", type(value).__name__)


def _freeze_instruction(value: Instruction, path: str) -> Instruction:
    _require(value, tuple, path)
    if not value:
        raise GraphError("invalid_shape", path, "opcode", 0)
    _require(value[0], str, f"{path}[0]")
    args = []
    for i, item in enumerate(value[1:], 1):
        location = f"{path}[{i}]"
        try:
            args.append(_freeze_parameter(item, location))
        except RecursionError as error:
            raise GraphError(
                "invalid_shape", location, "JSON value", "excessive nesting"
            ) from error
    return (value[0], *args)


def _check_shape(graph: ControlFlowGraph) -> tuple[Block, ...]:
    """先按行号检查字段。标识有效后，才能用标识定位结构错误。"""
    _require(graph.entry, str, "entry")
    _names(graph.result_signature, "result_signature")
    for name, table in (("types", graph.types), ("variables", graph.variables)):
        _require(table, tuple, name)
        for index, pair in enumerate(table):
            path = f"{name}[{index}]"
            _names(pair, path)
            if len(pair) != 2:
                raise GraphError("invalid_shape", path, 2, len(pair))

    _require(graph.regions, tuple, "regions")
    for index, region in enumerate(graph.regions):
        path = f"regions[{index}]"
        _require(region, Region, path)
        _require(region.id, str, f"{path}.id")
        if region.parent is not None:
            _require(region.parent, str, f"{path}.parent")
        _names(region.entries, f"{path}.entries")
        _names(region.exits, f"{path}.exits")

    _require(graph.blocks, tuple, "blocks")
    blocks = []
    for index, block in enumerate(graph.blocks):
        path = f"blocks[{index}]"
        _require(block, Block, path)
        _require(block.id, str, f"{path}.id")
        _require(block.region, str, f"{path}.region")
        _names(block.parameters, f"{path}.parameters")
        _require(block.operations, tuple, f"{path}.operations")
        operations = tuple(
            _freeze_instruction(op, f"{path}.operations[{position}]")
            for position, op in enumerate(block.operations)
        )
        term = block.terminator
        if term is not None:
            term = _freeze_instruction(term, f"{path}.terminator")
        blocks.append(replace(block, operations=operations, terminator=term))

    _require(graph.edges, tuple, "edges")
    for index, edge in enumerate(graph.edges):
        path = f"edges[{index}]"
        _require(edge, Edge, path)
        _require(edge.id, str, f"{path}.id")
        _require(edge.source, str, f"{path}.source")
        _require(edge.target, str, f"{path}.target")
        _names(edge.args, f"{path}.args")
    return tuple(blocks)


# 操作数和出边数分别约束终结指令及其边表。
_TERMINATORS = {"branch": (1, 2), "jump": (0, 1), "return": (1, 0)}


def _terminator(block: Block) -> Instruction:
    path = f"blocks.{block.id}.terminator"
    terms = [(i, op) for i, op in enumerate(block.operations) if op[0] in _TERMINATORS]
    if block.terminator is not None:
        terms.append((len(block.operations), block.terminator))
    if not terms:
        raise GraphError("missing_terminator", path, 1, 0)
    if len(terms) > 1:
        raise GraphError("multiple_terminators", path, 1, len(terms))
    index, term = terms[-1]
    if block.terminator is None:
        last = len(block.operations) - 1
        raise GraphError(
            "misplaced_terminator",
            f"blocks.{block.id}.operations[{index}]",
            path if index == last else last,
            index,
        )
    if term[0] not in _TERMINATORS:
        raise GraphError("invalid_terminator", path, tuple(_TERMINATORS), term[0])
    size = 1 + _TERMINATORS[term[0]][0]
    if len(term) != size:
        raise GraphError("invalid_terminator", path, size, len(term))
    return term


def _check_outputs(
    graph: ControlFlowGraph, terms: dict[str, Instruction], outgoing: dict[str, list[Edge]]
) -> None:
    types = dict(graph.types)
    variables = dict(graph.variables)
    for i, name in enumerate(graph.result_signature):
        if name not in types:
            raise GraphError("unknown_type", f"result_signature[{i}]", tuple(types), name)

    for block_id, term in terms.items():
        path = f"blocks.{block_id}"
        edges = outgoing[block_id]
        count = _TERMINATORS[term[0]][1]
        if len(edges) != count:
            raise GraphError("invalid_outdegree", f"{path}.outgoing", count, len(edges))
        if term[0] == "branch":
            for edge in edges:
                label_path = f"edges.{edge.id}.label"
                if type(edge.label) is not int:
                    raise GraphError("invalid_label", label_path, "int", type(edge.label).__name__)
                if edge.label not in (0, 1):
                    raise GraphError("invalid_label", label_path, (0, 1), edge.label)
            labels = tuple(edge.label for edge in edges)
            if len(set(labels)) != len(labels):
                raise GraphError("invalid_labels", f"{path}.labels", (0, 1), labels)
        elif term[0] == "jump":
            edge = edges[0]
            if edge.label is not None:
                raise GraphError("invalid_label", f"edges.{edge.id}.label", None, edge.label)
        else:
            _check_results(term[-1], f"{path}.results", graph.result_signature, variables)


def _check_results(
    results: object, path: str, signature: tuple[str, ...], variables: dict[str, str]
) -> None:
    if type(results) is not tuple:
        raise GraphError("invalid_shape", path, "tuple", type(results).__name__)
    if len(results) != len(signature):
        raise GraphError("return_arity", path, len(signature), len(results))
    for i, (name, expected) in enumerate(zip(results, signature, strict=True)):
        location = f"{path}[{i}]"
        _require(name, str, location)
        if name not in variables:
            raise GraphError("undefined_value", location, tuple(variables), name)
        actual = variables[name]
        if actual != expected:
            raise GraphError("return_type", location, expected, actual)


def _check_ids(table: str, names: list[str]) -> None:
    seen: set[str] = set()
    for index, name in enumerate(names):
        if name in seen:
            raise GraphError("duplicate_id", f"{table}[{index}]", "unique id", name)
        seen.add(name)


def _check_tree(entry: str, regions: dict[str, Region]) -> None:
    roots = [r for r in regions.values() if r.parent is None]
    if len(roots) != 1:
        raise GraphError("invalid_region", "regions", 1, len(roots))
    root = roots[0]
    path = f"regions.{root.id}.entries"
    if len(root.entries) != 1:
        raise GraphError("invalid_entry", path, 1, len(root.entries))
    if root.entries[0] != entry:
        raise GraphError("invalid_entry", path, entry, root.entries[0])

    # 从每个区域向上检查，直到父链汇入已检查的路径。
    checked = {r.id for r in roots}
    for region in regions.values():
        chain: set[str] = set()
        while region.id not in checked:
            chain.add(region.id)
            parent = region.parent
            path = f"regions.{region.id}.parent"
            if parent not in regions:
                raise GraphError("invalid_region", path, tuple(regions), parent)
            if parent in chain:
                raise GraphError("invalid_region", path, "acyclic", parent)
            region = regions[parent]
        checked.update(chain)


def _check_boundaries(
    region: Region,
    paths: dict[str, list[Region]],
    edges: dict[str, Edge],
    terms: dict[str, Instruction],
) -> None:
    for i, entry in enumerate(region.entries):
        path = f"regions.{region.id}.entries[{i}]"
        if entry not in paths:
            raise GraphError("dangling_entry", path, tuple(paths), entry)
        if region not in paths[entry]:
            raise GraphError("invalid_entry", path, region.id, entry)
    for i, name in enumerate(region.exits):
        path = f"regions.{region.id}.exits[{i}]"
        if region.parent is None:
            if name not in paths:
                raise GraphError("dangling_exit", path, tuple(paths), name)
            if terms[name][0] != "return":
                raise GraphError("invalid_exit", path, "return", terms[name][0])
            continue
        if name not in edges:
            raise GraphError("dangling_exit", path, tuple(edges), name)
        edge = edges[name]
        if region not in paths[edge.source] or region in paths[edge.target]:
            raise GraphError("invalid_exit", path, f"{region.id}.exits", name)


def _check_crossing(edge: Edge, paths: dict[str, list[Region]]) -> None:
    if paths[edge.source][0] == paths[edge.target][0]:
        return
    leaving, entering = paths[edge.source].copy(), paths[edge.target].copy()
    # 只检查边穿过的边界。共同祖先内的跳转无需额外授权。
    while leaving and entering and leaving[-1] == entering[-1]:
        leaving.pop()
        entering.pop()
    for region in leaving:
        if edge.id not in region.exits:
            raise GraphError(
                "region_crossing", f"edges.{edge.id}.source", f"{region.id}.exits", edge.id
            )
    for region in reversed(entering):
        if edge.target not in region.entries:
            raise GraphError(
                "region_crossing", f"edges.{edge.id}.target", f"{region.id}.entries", edge.target
            )


def _check_reachable(entry: str, successors: dict[str, list[str]]) -> None:
    seen = {entry}
    pending = [entry]
    while pending:
        for target in successors[pending.pop()]:
            if target not in seen:
                seen.add(target)
                pending.append(target)
    for block in successors:
        if block not in seen:
            reachable = tuple(name for name in successors if name in seen)
            raise GraphError("unreachable_block", f"blocks.{block}", reachable, block)


def _ancestors(name: str, regions: dict[str, Region]) -> list[Region]:
    path: list[Region] = []
    while True:
        region = regions[name]
        path.append(region)
        if region.parent is None:
            return path
        name = region.parent


def _postorder(successors: dict[str, list[str]]) -> list[str]:
    order: list[str] = []
    seen: set[str] = set()
    for start in successors:
        if start in seen:
            continue
        seen.add(start)
        stack = [(start, iter(successors[start]))]
        while stack:
            current, targets = stack[-1]
            target = next(targets, None)
            if target is None:
                order.append(current)
                stack.pop()
            elif target not in seen:
                seen.add(target)
                stack.append((target, iter(successors[target])))
    return order
