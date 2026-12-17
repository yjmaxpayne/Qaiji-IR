# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图文档保留原始标识和声明顺序。"""

import json
from dataclasses import asdict
from typing import Any

from qaiji.core.program.cfg import CFG_VERSION, Block, ControlFlowGraph, Edge, GraphError, Region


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
