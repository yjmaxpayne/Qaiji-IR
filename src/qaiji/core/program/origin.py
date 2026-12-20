# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""检查原图的来源与 L4 操作引用。"""

from collections import deque
from collections.abc import Mapping
from dataclasses import replace as _replace
from typing import cast

from qaiji.core.program.cfg import (
    ControlFlowGraph,
    GraphError,
    Instruction,
    _freeze_instruction,
    _require,
)
from qaiji.core.program.graph_codec import (
    GraphIndex,
    SourceLink,
    _canonical_bytes,
    _ordered_graph,
    index_graph,
)

_L4_OPS = frozenset(("measure", "X", "CZ", "ShiftPhase", "Play"))


def _offset(key: str, link: SourceLink, size: int) -> int:
    position = cast(tuple[int, int], link.position)
    _require(position, tuple, key)
    if len(position) == 2:
        start, end = position
        if type(start) is int and type(end) is int and 0 <= start < end <= size:
            return start
    raise GraphError("source_interval", key, f"0 <= start < end <= {size}", position)


def _project_links(
    graph: ControlFlowGraph, links: Mapping[str, SourceLink]
) -> Mapping[str, SourceLink]:
    """将空臂的跳转关联到条件边。保留原始来源表。"""
    blocks, _, _ = _ordered_graph(graph)
    retained = {block.id for block in blocks}
    # 规范化只删除同区单入空臂。用原入边找到所属条件块。
    folded = {edge.target: edge for edge in graph.edges if edge.target not in retained}
    if not folded:
        return links
    owners = {name: edge.source for name, edge in folded.items()}
    branches = {edge.id: folded[edge.source].id for edge in graph.edges if edge.source in folded}
    return {
        key: _replace(
            link,
            block=owners.get(link.block, link.block),
            edges=tuple(branches.get(e, e) for e in link.edges),
        )
        for key, link in links.items()
    }


def index_program(
    graph: ControlFlowGraph,
    source: bytes,
    operations: tuple[Instruction, ...],
    links: Mapping[str, SourceLink],
    *,
    document: bool = False,
) -> GraphIndex:
    """检查原图的 L4 载荷与来源引用。再按规范图创建索引。

    Args:
        graph: 前端已检查的原图。
        source: 原始字节。
        operations: 源码按词法顺序排列。图文档按原块表和块内顺序排列。
        links: 用来源键索引的记录。每个 L4 操作须有一条记录。
        document: 图文档使用原表指针。源码使用非空半开字节区间。

    Returns:
        规范图和来源索引。

    Raises:
        GraphError: 来源位置、操作引用或操作载荷无效。
    """
    # 块内操作次序与输入一致。跨块时用原始位置恢复顺序。
    pending: dict[str, deque[Instruction]] = {}
    pointers: dict[str, tuple[str, int | None]] = {}
    count = 0
    for i, block in enumerate(graph.blocks):
        pending[block.id] = deque()
        for j, op in enumerate(block.operations):
            slot = None
            if op[0] in _L4_OPS:
                pending[block.id].append(op)
                slot = count
                count += 1
            pointers[f"/blocks/{i}/operations/{j}"] = block.id, slot
        pointers[f"/blocks/{i}/terminator"] = block.id, None
    if len(operations) != count:
        raise GraphError("l4_count", "operations", count, len(operations))

    ordered: list[tuple[int, str, SourceLink]] = []
    seen: dict[int | str, str] = {}
    for key, link in links.items():
        if document:
            pos = cast(str, link.position)
            _require(pos, str, key)
            if pos not in pointers:
                raise GraphError("source_pointer", key, "a graph position", pos)
            owner, slot = pointers[pos]
            if owner != link.block:
                raise GraphError("l4_block", key, owner, link.block)
            if (slot is None) != (link.operation is None):
                raise GraphError("l4_reference", key, slot, link.operation)
            if slot is None:
                continue
            order = slot
            location: str | int = pos
        else:
            order = _offset(key, link, len(source))
            if link.operation is None:
                continue
            location = order
        if location in seen:
            raise GraphError("duplicate_position", key, seen[location], location)
        seen[location] = key
        ordered.append((order, key, link))
    if len(ordered) != count:
        raise GraphError("l4_count", "links", count, len(ordered))

    for number, (_, key, link) in enumerate(sorted(ordered)):
        if type(link.operation) is not int or link.operation != number:
            raise GraphError("l4_reference", key, number, link.operation)
        if not pending.get(link.block):
            raise GraphError("l4_block", key, "a block with a matching operation", link.block)
        expected = pending[link.block].popleft()
        actual = _freeze_instruction(operations[number], key)
        # 区分 False、0 与 0.0。普通元组比较会把三者视为同一值。
        if _canonical_bytes(expected) != _canonical_bytes(actual):
            raise GraphError("l4_payload", key, expected, actual)
    return index_graph(graph, source, _project_links(graph, links))
