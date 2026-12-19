# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""将位测量与条件 X 转成显式分支。保留原始谓词和边。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

import openqasm3
from openqasm3 import ast
from openqasm3.parser import QASM3ParsingError

from qaiji.core.program.cfg import Block, ControlFlowGraph, Edge, GraphError, Instruction, Region
from qaiji.core.program.flow import check_values


def build_graph(
    graph: ControlFlowGraph,
    *,
    declarations: Mapping[str, str] | None = None,
    entry_values: Mapping[str, int] | None = None,
) -> ControlFlowGraph:
    """检查构造入口的变量和入边。保留原始图。

    Args:
        graph: 已完成结构检查的控制流图。
        declarations: 各变量的声明区域。单区域图可省略此表。
        entry_values: 入口变量的初值。这里只检查变量名。

    Returns:
        通过静态检查的输入图。

    Raises:
        GraphError: 变量未定义、越域或类型不匹配。
    """
    check_values(graph, declarations=declarations, entry_values=entry_values)
    return graph


def parse_graph(src: str) -> ControlFlowGraph:
    """读取 OpenQASM 3 的位测量、X 门和条件 X。

    Args:
        src: 含版本头的源码。量子位和位可按字面下标寻址。
            位数组只登记显式引用的下标。

    Returns:
        保留分支标签和声明顺序的控制流图。

    Raises:
        GraphError: 语法、版本、声明、操作或取值无效。
    """
    try:
        program = openqasm3.parse(src, ignore_version=True)
    except (QASM3ParsingError, ValueError, RecursionError) as exc:
        raise _syntax_error(src, exc) from exc
    if program.version not in ("3", "3.0"):
        raise GraphError("unsupported_version", "1:1", "3 or 3.0", program.version)
    return _Reader().read(program)


def _syntax_error(src: str, exc: Exception) -> GraphError:
    # 语法器和词法器分别提供记号与字符偏移。
    cause = exc.__cause__ or exc.__context__
    if cause is not None:
        for item in (cause, *cause.args):
            token = getattr(item, "offendingToken", None)
            if token is not None:
                return GraphError(
                    "invalid_syntax", f"{token.line}:{token.column + 1}", "OpenQASM 3", token.text
                )
        offset = getattr(cause, "startIndex", None)
        if isinstance(offset, int) and 0 <= offset < len(src):
            line = src.count("\n", 0, offset) + 1
            column = offset - src.rfind("\n", 0, offset)
            return GraphError("invalid_syntax", f"{line}:{column}", "OpenQASM 3", src[offset])
    return GraphError("invalid_syntax", "source", "OpenQASM 3", str(exc))


def _at(node: ast.QASMNode) -> str:
    span = node.span
    return f"{span.start_line}:{span.start_column + 1}" if span else "source"


class _Reader:
    def __init__(self) -> None:
        self.qubits: dict[str, tuple[int, int]] = {}
        self.bits: dict[str, int | None] = {}
        self.used: dict[str, set[int]] = {}
        self.blocks: list[Block] = []
        self.edges: list[Edge] = []
        self.pending: list[Instruction] = []
        self.current = "b0"

    def read(self, program: ast.Program) -> ControlFlowGraph:
        for node in program.statements:
            if isinstance(node, ast.Statement) and node.annotations:
                raise GraphError(
                    "unsupported_statement", _at(node), "no annotation", node.annotations
                )
            match node:
                case ast.Include(filename="stdgates.inc"):
                    continue
                case ast.QubitDeclaration(qubit=name, size=size):
                    self._declare(node, name.name, size)
                case ast.ClassicalDeclaration(
                    type=ast.BitType(size=size), identifier=name, init_expression=None
                ):
                    self._declare(node, name.name, size)
                case ast.QuantumMeasurementStatement(
                    measure=ast.QuantumMeasurement(qubit=q), target=t
                ):
                    self.pending.append(("measure", self._qubit(node, q), self._bit(node, t)))
                case ast.BranchingStatement():
                    self._branch(node)
                case _:
                    self.pending.append(self._gate(node))
        self._end(("return", ()))
        # 按声明和原始下标排列。宽数组只物化显式引用的元素。
        variables = []
        for key, width in self.bits.items():
            if width is None:
                variables.append((key, "bit"))
            else:
                variables.extend((f"{key}[{i}]", "bit") for i in sorted(self.used[key]))
        graph = ControlFlowGraph(
            "b0",
            (Region("root", None, ("b0",), (self.current,)),),
            tuple(self.blocks),
            tuple(self.edges),
            (("bit", "bit"),) if self.bits else (),
            tuple(variables),
        )
        return build_graph(graph, declarations={name: "root" for name, _ in variables})

    def _declare(self, node: ast.Statement, name: str, size: object) -> None:
        if name in self.qubits or name in self.bits:
            raise GraphError("duplicate_id", _at(node), "new name", name)
        if size is None:
            width = 1
        elif isinstance(size, ast.IntegerLiteral) and size.value > 0:
            width = size.value
        else:
            raise GraphError("invalid_size", _at(node), "positive width", size)
        if isinstance(node, ast.QubitDeclaration):
            offset = sum(width for _, width in self.qubits.values())
            self.qubits[name] = (offset, width)
        else:
            self.bits[name] = None if size is None else width
            self.used[name] = set()

    def _reference(self, node: ast.QASMNode, ref: object) -> tuple[str, int | None]:
        match ref:
            case ast.Identifier(name=name):
                return name, None
            case (
                ast.IndexedIdentifier(
                    name=ast.Identifier(name=name), indices=[[ast.IntegerLiteral(value=i)]]
                )
                | ast.IndexExpression(
                    collection=ast.Identifier(name=name), index=[ast.IntegerLiteral(value=i)]
                )
            ):
                return name, i
        raise GraphError("invalid_reference", _at(node), "scalar or indexed name", ref)

    def _qubit(self, node: ast.QASMNode, ref: object) -> int:
        name, index = self._reference(node, ref)
        if name not in self.qubits:
            raise GraphError("undefined_value", _at(node), "qubit", name)
        offset, width = self.qubits[name]
        if index is None and width == 1:
            return offset
        if index is None or not 0 <= index < width:
            raise GraphError("index_range", _at(node), range(width), index)
        return offset + index

    def _bit(self, node: ast.QASMNode, ref: object) -> str:
        name, index = self._reference(node, ref)
        if name not in self.bits:
            raise GraphError("undefined_value", _at(node), "bit", name)
        width = self.bits[name]
        if width is None:
            if index is not None:
                raise GraphError("index_range", _at(node), "scalar", index)
            return name
        if index is None or not 0 <= index < width:
            raise GraphError("index_range", _at(node), range(width), index)
        self.used[name].add(index)
        return f"{name}[{index}]"

    def _gate(self, node: ast.QASMNode) -> Instruction:
        match node:
            case ast.QuantumGate(
                name=ast.Identifier(name="x"),
                modifiers=[],
                arguments=[],
                duration=None,
                qubits=[q],
                annotations=[],
            ):
                return ("X", self._qubit(node, q))
        raise GraphError("unsupported_statement", _at(node), "X gate", node)

    def _condition(self, node: ast.BranchingStatement) -> object:
        expr = node.condition
        if isinstance(expr, ast.BinaryExpression):
            if (
                expr.op == ast.BinaryOperator["=="]
                and isinstance(expr.rhs, ast.IntegerLiteral)
                and expr.rhs.value in (0, 1)
            ):
                return ("eq", self._bit(node, expr.lhs), expr.rhs.value)
            raise GraphError("invalid_condition", _at(node), "bit equality", expr)
        return self._bit(node, expr)

    def _end(self, term: Instruction) -> None:
        self.blocks.append(Block(self.current, "root", (), tuple(self.pending), term))
        self.pending.clear()

    def _connect(self, start: str, end: str, label: Literal[0, 1] | None) -> None:
        self.edges.append(Edge(f"e{len(self.edges)}", start, end, label))

    def _branch(self, node: ast.BranchingStatement) -> None:
        start = self.current
        self._end(("branch", self._condition(node)))
        join = f"b{len(self.blocks)}"
        self._arm(start, join, 0, node.else_block)
        self._arm(start, join, 1, node.if_block)
        self.current = join

    def _arm(self, start: str, join: str, label: Literal[0, 1], body: list[ast.Statement]) -> None:
        if not body:
            self._connect(start, join, label)
            return
        self.current = f"b{len(self.blocks) + 1}"
        self._connect(start, self.current, label)
        self.pending.extend(self._gate(op) for op in body)
        self._end(("jump",))
        self._connect(self.current, join, None)
