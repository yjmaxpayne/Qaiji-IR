# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图保留原始标识和操作顺序。来源表由调用方单独保存。"""

import math
from dataclasses import dataclass
from typing import Literal

CFG_VERSION = "qaiji.cfg/1"
type Instruction = tuple[str, *tuple[object, ...]]


class GraphError(ValueError):
    """记录首个结构错误的位置、期望值和实值。"""

    def __init__(self, code: str, location: str, expected: object, actual: object) -> None:
        self.code = code
        self.location = location
        self.expected = expected
        self.actual = actual
        super().__init__(f"{code} at {location}. Expected {expected!r}. Got {actual!r}.")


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
        GraphError: 表字段无效、参数非有限、边悬空、边跨越未授权区域或块缺少终结指令。
    """

    entry: str
    regions: tuple[Region, ...]
    blocks: tuple[Block, ...]
    edges: tuple[Edge, ...]
    types: tuple[tuple[str, str], ...]
    variables: tuple[tuple[str, str], ...]
    result_signature: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check_shape(self)
        blocks = {block.id: block for block in self.blocks}
        regions = {region.id: region for region in self.regions}
        for block in self.blocks:
            if block.terminator is None:
                raise GraphError("missing_terminator", f"blocks.{block.id}.terminator", 1, 0)
        for edge in self.edges:
            if edge.target not in blocks:
                raise GraphError(
                    "dangling_target", f"edges.{edge.id}.target", tuple(blocks), edge.target
                )
            if edge.source not in blocks:
                raise GraphError(
                    "dangling_source", f"edges.{edge.id}.source", tuple(blocks), edge.source
                )

            source = blocks[edge.source].region
            target = blocks[edge.target].region
            if source == target:
                continue
            # 只检查边穿过的边界。共同祖先内的跳转无需额外授权。
            leaving = _ancestors(source, regions)
            entering = _ancestors(target, regions)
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
                        "region_crossing",
                        f"edges.{edge.id}.target",
                        f"{region.id}.entries",
                        edge.target,
                    )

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


def _require(value: object, kind: type, path: str) -> None:
    if type(value) is not kind:
        raise GraphError("invalid_shape", path, kind.__name__, type(value).__name__)


def _names(values: tuple[str, ...], path: str) -> None:
    _require(values, tuple, path)
    for index, name in enumerate(values):
        _require(name, str, f"{path}[{index}]")


def _check_parameter(value: object, path: str) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise GraphError("non_finite", path, "finite", str(value))
    if isinstance(value, (tuple, list)):
        for index, item in enumerate(value):
            _check_parameter(item, f"{path}[{index}]")
    if isinstance(value, dict):
        for key, item in value.items():
            _check_parameter(item, f"{path}.{key}")


def _check_instruction(value: Instruction, path: str) -> None:
    _require(value, tuple, path)
    if not value:
        raise GraphError("invalid_shape", path, "opcode", 0)
    _require(value[0], str, f"{path}[0]")
    _check_parameter(value, path)


def _check_shape(graph: ControlFlowGraph) -> None:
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
    for index, block in enumerate(graph.blocks):
        path = f"blocks[{index}]"
        _require(block, Block, path)
        _require(block.id, str, f"{path}.id")
        _require(block.region, str, f"{path}.region")
        _names(block.parameters, f"{path}.parameters")
        _require(block.operations, tuple, f"{path}.operations")
        for position, op in enumerate(block.operations):
            _check_instruction(op, f"{path}.operations[{position}]")
        if block.terminator is not None:
            _check_instruction(block.terminator, f"{path}.terminator")

    _require(graph.edges, tuple, "edges")
    for index, edge in enumerate(graph.edges):
        path = f"edges[{index}]"
        _require(edge, Edge, path)
        _require(edge.id, str, f"{path}.id")
        _require(edge.source, str, f"{path}.source")
        _require(edge.target, str, f"{path}.target")
        _names(edge.args, f"{path}.args")


def _ancestors(name: str, regions: dict[str, Region]) -> list[Region]:
    path: list[Region] = []
    seen: set[str] = set()
    while True:
        if name not in regions or name in seen:
            raise GraphError("invalid_region", f"regions.{name}", "acyclic region path", name)
        seen.add(name)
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
