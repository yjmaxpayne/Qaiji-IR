# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图文档保留原始标识和声明顺序。"""

import json
import math
import re
import struct
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from hashlib import sha256
from typing import Any

from qaiji.core.program.cfg import (
    CFG_VERSION,
    Block,
    ControlFlowGraph,
    Edge,
    GraphError,
    Region,
    _ancestors,
)


def dump_graph(graph: ControlFlowGraph) -> bytes:
    """将原图的各表按声明顺序写入 UTF-8 文档。

    Args:
        graph: 含原始标识的控制流图。

    Returns:
        图文档的字节串。

    Raises:
        ValueError: 参数含非有限浮点数。
    """
    document = {"version": CFG_VERSION, **asdict(graph)}
    return json.dumps(document, ensure_ascii=False, allow_nan=False).encode()


def load_graph(data: bytes) -> ControlFlowGraph:
    """从原始图文档恢复控制流图。

    Args:
        data: 图文档的字节串。

    Returns:
        保留原始标识和边顺序的控制流图。

    Raises:
        GraphError: 文档版本不匹配或图结构检查失败。
        ValueError: JSON 语法错误。
    """
    return ControlFlowGraph(**_decode_document(data))


def _decode_document(data: bytes) -> dict[str, Any]:
    document = json.loads(data)
    version = document.pop("version")
    if version != CFG_VERSION:
        raise GraphError("unsupported_version", "version", CFG_VERSION, version)
    tables: dict[str, Any] = _freeze_arrays(document)
    tables["regions"] = tuple(Region(**row) for row in tables["regions"])
    tables["blocks"] = tuple(Block(**row) for row in tables["blocks"])
    tables["edges"] = tuple(Edge(**row) for row in tables["edges"])
    return tables


def _freeze_arrays(value: Any) -> Any:
    """恢复表内的元组。指令也可以包含实参或结果序列。"""
    if isinstance(value, list):
        return tuple(_freeze_arrays(item) for item in value)
    if isinstance(value, dict):
        return {key: _freeze_arrays(item) for key, item in value.items()}
    return value


def _ordered_graph(graph: ControlFlowGraph) -> tuple[list[Block], list[Edge], list[Region]]:
    """先归一位等值条件和空臂，再按分支标签广度优先遍历。"""
    blocks = {b.id: b for b in graph.blocks}
    regions = {r.id: r for r in graph.regions}
    incoming = Counter(e.target for e in graph.edges)
    outgoing: dict[str, list[Edge]] = defaultdict(list)
    for edge in graph.edges:
        outgoing[edge.source].append(edge)

    order = [graph.entry]
    seen = {graph.entry}
    edges: list[Edge] = []
    visited: dict[str, Region] = {}
    # 列表末尾追加的块在同层块之后访问。
    for name in order:
        block = blocks[name]
        if block.region not in visited:
            for region in reversed(_ancestors(block.region, regions)):
                visited[region.id] = region
        successors = outgoing[name]
        match block.terminator:
            case ("branch", ("eq", str() as variable, (0 | 1) as bit)):
                blocks[name] = replace(block, terminator=("branch", variable))
                if bit == 0:
                    successors = [replace(e, label=0 if e.label else 1) for e in successors]
        for edge in sorted(successors, key=lambda e: e.label or 0):
            arm = blocks[edge.target]
            # 只绕过同区、单入且无载荷的空臂。保留跨区边和汇合点。
            if (
                edge.label is not None
                and not edge.args
                and arm.region == block.region
                and arm.id != graph.entry
                and incoming[arm.id] == 1
                and not arm.parameters
                and not arm.operations
                and arm.terminator == ("jump",)
            ):
                (jump,) = outgoing[arm.id]
                if blocks[jump.target].region == arm.region:
                    edge = replace(edge, target=jump.target, args=jump.args)
            edges.append(edge)
            if edge.target not in seen:
                seen.add(edge.target)
                order.append(edge.target)
    return [blocks[key] for key in order], edges, list(visited.values())


def _encode_value(value: Any) -> Any:
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Graph parameters must be finite.")
        return struct.pack(">d", value).hex()
    if isinstance(value, (list, tuple)):
        return [_encode_value(v) for v in value]
    if isinstance(value, dict):
        return {key: _encode_value(v) for key, v in value.items()}
    return value


def _instruction(op: tuple[Any, ...] | None, variables: dict[str, int]) -> list[Any]:
    """只替换变量位置的局部名。外部函数和门名称可以与变量重名。"""
    assert op is not None
    name, *args = op
    match op:
        case ("branch", bit):
            return [name, variables[bit]]
        case ("return", results):
            return [name, [variables[result] for result in results]]
        case ("measure", qubit, dest):
            return [name, qubit, variables[dest]]
        case ("ExternCall" | "call", symbol, params, latency, dest):
            return [name, symbol, [variables[p] for p in params], latency, variables[dest]]
        case ("assign" | "increment" | "below", *_):
            args = [variables[a] if isinstance(a, str) else a for a in args]
    return [name, *args]


def canonical_graph(graph: ControlFlowGraph) -> dict[str, Any]:
    """生成独立的规范投影。位等值条件写作 ``("branch", ("eq", name, bit))``。

    Args:
        graph: 已通过结构检查的原图。

    Returns:
        按规范编号排列的表。子区出口指向边，根区出口指向返回块。

    Raises:
        ValueError: 参数含非有限浮点数。
    """
    blocks, edges, regions = _ordered_graph(graph)
    block_ids = {b.id: i for i, b in enumerate(blocks)}
    region_ids = {r.id: i for i, r in enumerate(regions)}
    edge_ids = {e.id: i for i, e in enumerate(edges)}
    types = {name: i for i, (name, _) in enumerate(graph.types)}
    variables = {name: i for i, (name, _) in enumerate(graph.variables)}
    projection: dict[str, Any] = _encode_value(
        {
            "version": CFG_VERSION,
            "entry": block_ids[graph.entry],
            "regions": [
                [
                    region_ids[r.parent] if r.parent is not None else None,
                    sorted(block_ids[b] for b in r.entries),
                    sorted((block_ids if r.parent is None else edge_ids)[x] for x in r.exits),
                ]
                for r in regions
            ],
            "types": [description for _, description in graph.types],
            "variables": [[name, types[t]] for name, t in graph.variables],
            "result_signature": [types[t] for t in graph.result_signature],
            "blocks": [
                [
                    region_ids[b.region],
                    [variables[p] for p in b.parameters],
                    [_instruction(op, variables) for op in b.operations],
                    _instruction(b.terminator, variables),
                ]
                for b in blocks
            ],
            "edges": [
                [
                    block_ids[e.source],
                    block_ids[e.target],
                    e.label,
                    [variables[arg] for arg in e.args],
                ]
                for e in edges
            ],
        }
    )
    return projection


def canonical_bytes(graph: ControlFlowGraph) -> bytes:
    """将原图编码为紧凑的 UTF-8 规范字节。非有限参数引发 ValueError。"""
    text = json.dumps(
        canonical_graph(graph), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    # 每次消费一个完整转义，避免把字面反斜线后的字母当作控制字符。
    escapes = {
        r"\b": r"\u0008",
        r"\t": r"\u0009",
        r"\n": r"\u000a",
        r"\f": r"\u000c",
        r"\r": r"\u000d",
    }
    return re.sub(r"\\.", lambda m: escapes.get(m[0], m[0]), text).encode()


def semantic_id(graph: ControlFlowGraph) -> str:
    """返回原图规范字节的 SHA-256 十六进制串。非有限参数引发 ValueError。"""
    return sha256(canonical_bytes(graph)).hexdigest()
