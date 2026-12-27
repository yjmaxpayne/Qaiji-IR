# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图文档保留原始标识和声明顺序。"""

import json
import re
import struct
from collections import Counter, defaultdict
from collections.abc import Generator, Mapping
from dataclasses import dataclass, fields, replace
from hashlib import sha256
from types import MappingProxyType
from typing import Any

from qaiji.core.program.cfg import (
    CFG_VERSION,
    Block,
    ControlFlowGraph,
    Edge,
    GraphError,
    Region,
    _ancestors,
    _require,
    _walk,
)


def _document_fields(value: Any) -> dict[str, Any]:
    # 逐层取值。asdict 会深复制只读映射。
    return {field.name: getattr(value, field.name) for field in fields(value)}


def _json_text(value: object, *, canonical: bool) -> str:
    """原图按声明顺序写出。规范图按键排序，省去分隔空白。"""
    comma, colon = (",", ":") if canonical else (", ", ": ")
    chunks: list[str] = []

    def visit(node: Any) -> Generator[Any, Any, None]:
        if isinstance(node, (Block, Edge, Region)):
            node = _document_fields(node)
        if isinstance(node, Mapping):
            chunks.append("{")
            for index, key in enumerate(sorted(node) if canonical else node):
                if index:
                    chunks.append(comma)
                chunks.append(json.dumps(key, ensure_ascii=False))
                chunks.append(colon)
                yield visit(node[key])
            chunks.append("}")
        elif isinstance(node, (tuple, list)):
            chunks.append("[")
            for index, item in enumerate(node):
                if index:
                    chunks.append(comma)
                yield visit(item)
            chunks.append("]")
        else:
            chunks.append(json.dumps(node, ensure_ascii=False, allow_nan=False))

    _walk(visit(value))
    return "".join(chunks)


def dump_graph(graph: ControlFlowGraph) -> bytes:
    """将原图的各表按声明顺序写入 UTF-8 文档。

    Args:
        graph: 含原始标识的控制流图。

    Returns:
        图文档的字节串。

    Raises:
        ValueError: 参数含非有限浮点数。
    """
    document = {"version": CFG_VERSION, **_document_fields(graph)}
    return _json_text(document, canonical=False).encode()


def load_graph(data: bytes) -> ControlFlowGraph:
    """从原始图文档恢复控制流图。

    Args:
        data: 图文档的字节串。

    Returns:
        保留原始标识和边顺序的控制流图。

    Raises:
        GraphError: 文档编码、字段、版本或图结构无效。
    """
    return ControlFlowGraph(**_decode_document(data))


class _ObjectPairs(list[tuple[str, Any]]):
    """保留原始对象成员。解析完父节点后，才能给重复键标出完整路径。"""


def _read_json(text: str) -> Any:
    """仅让标准库读取标量。容器由显式栈展开，保留重复键和文档顺序。"""
    decoder = json.JSONDecoder()
    pos = 0

    def peek() -> str:
        nonlocal pos
        while pos < len(text) and text[pos] in " \r\n\t":
            pos += 1
        return text[pos : pos + 1]

    def value() -> Generator[Any, Any, Any]:
        nonlocal pos
        start = peek()
        if start not in ("[", "{"):
            scalar, pos = decoder.raw_decode(text, pos)
            return scalar
        pos += 1
        pairs = _ObjectPairs()
        items = []
        end = "]" if start == "[" else "}"
        if peek() != end:
            while True:
                if start == "[":
                    items.append((yield value()))
                else:
                    if peek() != '"':
                        raise ValueError("Expected a JSON key")
                    key, pos = decoder.raw_decode(text, pos)
                    if peek() != ":":
                        raise ValueError("Expected a colon after the JSON key")
                    pos += 1
                    pairs.append((key, (yield value())))
                if peek() != ",":
                    break
                pos += 1
        if peek() != end:
            raise ValueError("Expected the end of a JSON container")
        pos += 1
        return items if start == "[" else pairs

    root = _walk(value())
    if peek():
        raise ValueError("Unexpected data after the JSON value")
    return root


def _freeze_arrays(value: Any) -> Any:
    parts: list[str] = []

    def visit(node: Any) -> Generator[Any, Any, Any]:
        if isinstance(node, _ObjectPairs):
            result = {}
            for key, child in node:
                parts.append(f".{key}" if parts and parts[-1] else key)
                if key in result:
                    raise GraphError("duplicate_key", "".join(parts), 1, 2)
                result[key] = yield visit(child)
                parts.pop()
            return result
        if isinstance(node, list):
            items = []
            for i, item in enumerate(node):
                parts.append(f"[{i}]")
                items.append((yield visit(item)))
                parts.pop()
            return tuple(items)
        return node

    return _walk(visit(value))


def _fields(row: dict[str, Any], names: tuple[str, ...], path: str = "") -> None:
    _require(row, dict, path or "$")
    prefix = f"{path}." if path else ""
    for name in names:
        if name not in row:
            raise GraphError("missing_field", prefix + name, 1, 0)
    for key in row:
        if key not in names:
            raise GraphError("unknown_field", prefix + key, 0, 1)


def _decode_document(data: bytes) -> dict[str, Any]:
    _require(data, bytes, "$")
    try:
        raw = _read_json(data.decode("utf-8"))
        tables: dict[str, Any] = _freeze_arrays(raw)
    except UnicodeDecodeError as error:
        raise GraphError("invalid_document", "$", "UTF-8", error.start) from error
    except GraphError:
        raise
    except ValueError as error:
        raise GraphError("invalid_document", "$", "JSON", "syntax error") from error
    except RecursionError as error:
        raise GraphError("invalid_document", "$", "JSON", "excessive nesting") from error

    _fields(tables, ("version", *(field.name for field in fields(ControlFlowGraph))))
    version = tables.pop("version")
    if version != CFG_VERSION:
        raise GraphError("unsupported_version", "version", CFG_VERSION, version)
    for table, model in (("regions", Region), ("blocks", Block), ("edges", Edge)):
        _require(tables[table], tuple, table)
        names = tuple(field.name for field in fields(model))
        for i, row in enumerate(tables[table]):
            _fields(row, names, f"{table}[{i}]")
        tables[table] = tuple(model(**row) for row in tables[table])
    return tables


def _ordered_graph(graph: ControlFlowGraph) -> tuple[list[Block], list[Edge], list[Region]]:
    """先归一位等值条件和空臂，再按分支标签广度优先遍历。"""
    blocks = {b.id: b for b in graph.blocks}
    regions = {r.id: r for r in graph.regions}
    entries = {entry for region in graph.regions for entry in region.entries}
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
                and arm.id not in entries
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
    """保留单个美元前缀给类型标记。普通对象的同名前缀多写一个美元符号。"""

    def visit(node: Any) -> Generator[Any, Any, Any]:
        if isinstance(node, float):
            return {"$f64": struct.pack(">d", node).hex()}
        if isinstance(node, tuple):
            items = []
            for item in node:
                items.append((yield visit(item)))
            return items
        if isinstance(node, Mapping):
            result = {}
            for key, child in node.items():
                result["$" + key if key.startswith("$") else key] = yield visit(child)
            return result
        return node

    return _walk(visit(value))


def _reference(table: dict[str, int], key: Any, path: str, code: str = "undefined_value") -> int:
    if not isinstance(key, str):
        kind = "dict" if isinstance(key, Mapping) else type(key).__name__
        raise GraphError("invalid_shape", path, "str", kind)
    if key not in table:
        raise GraphError(code, path, tuple(table), key)
    return table[key]


def _instruction(op: tuple[Any, ...] | None, variables: dict[str, int], path: str) -> list[Any]:
    """固定引用位置直接写编号。混合位置用标记区分引用、浮点数和普通参数。"""
    assert op is not None
    name, *args = op

    def ref(index: int) -> int:
        return _reference(variables, op[index], f"{path}[{index}]")

    match op:
        case ("branch", _):
            return [name, ref(1)]
        case ("return", results):
            return [name, [variables[result] for result in results]]
        case ("measure", qubit, _):
            return [name, _encode_value(qubit), ref(2)]
        case ("ExternCall" | "call", symbol, params, latency, _):
            _require(params, tuple, f"{path}[2]")
            inputs = [_reference(variables, p, f"{path}[2][{i}]") for i, p in enumerate(params)]
            return [name, _encode_value(symbol), inputs, _encode_value(latency), ref(4)]
        case ("assign" | "increment" | "below", *_):
            encoded = []
            for i, arg in enumerate(args, 1):
                if (name, i) in {("assign", 2), ("below", 2)}:
                    encoded.append({"$ref": ref(i)} if isinstance(arg, str) else _encode_value(arg))
                else:
                    encoded.append(ref(i))
            return [name, *encoded]
        case ("ShiftPhase", frame, float() as angle):
            return [name, _encode_value(frame), struct.pack(">d", angle).hex()]
        case ("ShiftPhase", frame, str() as text):
            return [name, _encode_value(frame), {"$str": text}]
    return [name, *map(_encode_value, args)]


def canonical_graph(graph: ControlFlowGraph) -> dict[str, Any]:
    """生成独立的规范投影。位等值条件写作 ``("branch", ("eq", name, bit))``。

    Args:
        graph: 已通过结构检查的原图。

    Returns:
        按规范编号排列的表。子区出口指向边，根区出口指向返回块。
        只给到达的区域及其祖先编号。未访问的空子区不影响规范身份。

    Raises:
        GraphError: 变量或类型引用无效。
    """
    return _projection(graph, *_ordered_graph(graph))


def _projection(
    graph: ControlFlowGraph, blocks: list[Block], edges: list[Edge], regions: list[Region]
) -> dict[str, Any]:
    block_ids = {b.id: i for i, b in enumerate(blocks)}
    region_ids = {r.id: i for i, r in enumerate(regions)}
    edge_ids = {e.id: i for i, e in enumerate(edges)}
    types = {name: i for i, (name, _) in enumerate(graph.types)}
    variables = {name: i for i, (name, _) in enumerate(graph.variables)}
    return {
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
        "variables": [
            [name, _reference(types, t, f"variables[{i}][1]", "unknown_type")]
            for i, (name, t) in enumerate(graph.variables)
        ],
        "result_signature": [types[t] for t in graph.result_signature],
        "blocks": [
            [
                region_ids[b.region],
                [
                    _reference(variables, p, f"blocks.{b.id}.parameters[{i}]")
                    for i, p in enumerate(b.parameters)
                ],
                [
                    _instruction(op, variables, f"blocks.{b.id}.operations[{i}]")
                    for i, op in enumerate(b.operations)
                ],
                _instruction(b.terminator, variables, f"blocks.{b.id}.terminator"),
            ]
            for b in blocks
        ],
        "edges": [
            [
                block_ids[e.source],
                block_ids[e.target],
                e.label,
                [
                    _reference(variables, arg, f"edges.{e.id}.args[{i}]")
                    for i, arg in enumerate(e.args)
                ],
            ]
            for e in edges
        ],
    }


def canonical_bytes(graph: ControlFlowGraph) -> bytes:
    """将原图编码为紧凑的 UTF-8 规范字节。无效引用引发 GraphError。"""
    return _canonical_bytes(canonical_graph(graph))


def _canonical_bytes(value: object) -> bytes:
    text = _json_text(value, canonical=True)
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
    """返回原图规范字节的 SHA-256 十六进制串。无效引用引发 GraphError。"""
    return sha256(canonical_bytes(graph)).hexdigest()


@dataclass(frozen=True, slots=True)
class SourceLink:
    """将半开字节区间或文档指针关联到原块、L4 操作和原边。"""

    block: str
    position: tuple[int, int] | str
    operation: int | None
    edges: tuple[str, ...] = ()


_Origin = tuple[int | str, int | None, int, int | None, tuple[int, ...]]


@dataclass(frozen=True, slots=True)
class GraphIndex:
    """按规范编号查原始块与边。按原始来源键查位置与关联。"""

    nodes: tuple[str, ...]
    edges: tuple[str, ...]
    canonical: bytes
    file_digest: str
    origins: Mapping[str, _Origin]

    @property
    def semantic_id(self) -> str:
        """返回规范图的 SHA-256。"""
        return sha256(self.canonical).hexdigest()

    @property
    def origin_id(self) -> str:
        """返回文件摘要与来源表的联合 SHA-256。"""
        return sha256(_canonical_bytes([self.file_digest, dict(self.origins)])).hexdigest()


def index_graph(
    graph: ControlFlowGraph, source: bytes, links: Mapping[str, SourceLink]
) -> GraphIndex:
    """将上游提供的原始标识映射到规范编号。

    Args:
        graph: 已通过结构检查的原图。
        source: 源文件或图文档的原始字节。
        links: 用来源键索引的记录。仅引用规范化保留的块和边。

    Returns:
        规范图、原始标识与独立的来源表。文档指针占用起点字段，终点为空。

    Raises:
        GraphError: 来源引用未知块或边，或图中的变量或类型引用无效。
    """
    blocks, edges, regions = _ordered_graph(graph)
    nodes = tuple(b.id for b in blocks)
    branches = tuple(e.id for e in edges)
    node_ids = {name: i for i, name in enumerate(nodes)}
    edge_ids = {name: i for i, name in enumerate(branches)}
    origins: dict[str, _Origin] = {}
    for key, link in links.items():
        position = link.position
        try:
            node = node_ids[link.block]
            branch_ids = tuple(edge_ids[name] for name in link.edges)
        except KeyError as exc:
            raise GraphError("unknown_origin", key, "canonical block or edge", exc.args[0]) from exc
        start, end = (position, None) if isinstance(position, str) else position
        origins[key] = (start, end, node, link.operation, branch_ids)
    wire = _canonical_bytes(_projection(graph, blocks, edges, regions))
    return GraphIndex(nodes, branches, wire, sha256(source).hexdigest(), MappingProxyType(origins))
