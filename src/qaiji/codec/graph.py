# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""将位测量、赋值、嵌套条件和循环转成控制流图。保留原始谓词和边。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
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
    """读取 OpenQASM 3 子集。支持位测量、位赋值、嵌套条件、循环、X 和 CZ。

    首个执行语句可用单层 for。循环区间使用整数常量。循环体可用条件 break 收尾。
    入口形参依次为从零开始的轮号和可选的上轮条件位。首轮不读取上轮的位。
    追踪时按形参名提供初值。
    测量控制的 while 使用一次首测。循环体执行 X 后复测同一位。图返回最后的测量位。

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
    if match := re.match(r"L(\d+):C(\d+): (.*)", str(exc)):
        location = f"{match[1]}:{int(match[2]) + 1}"
        return GraphError("invalid_syntax", location, "OpenQASM 3", match[3])
    return GraphError("invalid_syntax", "source", "OpenQASM 3", str(exc))


def _at(node: ast.QASMNode) -> str:
    span = node.span
    return f"{span.start_line}:{span.start_column + 1}" if span else "source"


class _Measurement:
    """标记直接引用测量位的定义。复测时由读者取最新的句柄。"""


class _Reader:
    def __init__(self) -> None:
        self.qubits: dict[str, tuple[int, int]] = {}
        self.bits: dict[str, int | None] = {}
        self.used: dict[str, set[int]] = {}
        self.blocks: list[Block] = []
        self.edges: list[Edge] = []
        self.pending: list[Instruction] = []
        self.current = "b0"

        self.visible: dict[str, str] = {}
        # 每次写入和逻辑汇合各有独立标记。两个逻辑汇合可以共用一个图块。
        self.definitions: dict[str, object] = {}
        self.parameters: tuple[str, ...] = ()
        self.results: tuple[str, ...] = ()
        self.serial = 0
        self.counter: str | None = None
        self.loop_inputs: tuple[tuple[str, str], ...] = ()
        self.loop_outputs: tuple[tuple[str, str], ...] = ()

    def read(self, program: ast.Program) -> ControlFlowGraph:
        self._statements(program.statements)
        self._end(("return", self.results))
        variables = tuple((key, "bit") for key in self._ordered_names())
        types: tuple[tuple[str, str], ...] = (
            (("bit", "bit"),) if self.bits or self.loop_inputs else ()
        )
        if self.loop_inputs:
            types = (("word", "fixed(16,0,signed)"), *types)
            variables = (*self.loop_inputs, *variables, *self.loop_outputs)
        graph = ControlFlowGraph(
            "b0",
            (Region("root", None, ("b0",), (self.current,)),),
            tuple(self.blocks),
            tuple(self.edges),
            types,
            tuple(variables),
            ("bit",) if self.results else (),
        )
        return build_graph(
            graph,
            declarations={name: "root" for name, _ in variables},
            entry_values=dict.fromkeys(graph.blocks[0].parameters, 0),
        )

    def _ordered_names(self) -> list[str]:
        # 按声明和原始下标排列。宽数组只物化显式引用的元素。
        variables = []
        for key, width in self.bits.items():
            if width is None:
                variables.append(key)
            else:
                variables.extend(f"{key}[{i}]" for i in sorted(self.used[key]))
        return variables

    def _statements(
        self, body: Sequence[ast.Statement | ast.Pragma], tail: str | None = None
    ) -> None:
        for i, node in enumerate(body):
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
                    qubit = self._qubit(node, q)
                    target = self._bit(node, t)
                    self.pending.append(("measure", qubit, target))
                    if not isinstance(self.definitions.get(target), _Measurement):
                        self.definitions[target] = _Measurement()
                case ast.ClassicalAssignment():
                    if node.op != ast.AssignmentOperator["="]:
                        raise GraphError("unsupported_statement", _at(node), "=", node.op.name)
                    destination = self._bit(node, node.lvalue)
                    rhs = node.rvalue
                    if isinstance(rhs, ast.IntegerLiteral):
                        value: int | str = rhs.value
                        if value not in (0, 1):
                            raise GraphError("merge_type", _at(node), "bit", value)
                    else:
                        value = self._read_bit(node, rhs)
                    self.pending.append(("assign", destination, value))
                    self.definitions[destination] = object()
                case ast.WhileLoop():
                    if self.counter is not None or self.blocks or i + 1 != len(body):
                        raise GraphError(
                            "unsupported_loop",
                            _at(node),
                            "one final while after measurement",
                            "mixed loop",
                        )
                    self._measured(node)
                case ast.ForInLoop():
                    self._counted(node)
                case ast.BranchingStatement():
                    if tail is not None and i + 1 == len(body):
                        self._branch(node, tail)
                        return
                    self._branch(node)
                case _:
                    self.pending.append(self._gate(node))
        if tail is not None:
            self._end(("jump",))
            self._connect(self.current, tail, None)

    def _measured(self, node: ast.WhileLoop) -> None:
        # 首测和复测各自判定下一条边。返回值引用退出前的最后一次测量。
        match self.pending:
            case [("measure", _, str(bit))]:
                pass
            case _:
                raise GraphError(
                    "unsupported_loop", _at(node), "one initial measurement", self.pending
                )
        condition = self._condition(node)
        match node.block:
            case [
                gate,
                ast.QuantumMeasurementStatement(
                    measure=ast.QuantumMeasurement(qubit=ref)
                ) as measurement,
            ]:
                pass
            case _:
                raise GraphError("unsupported_loop", _at(node), "X then measurement", node.block)
        for statement in node.block:
            if statement.annotations:
                raise GraphError(
                    "unsupported_loop", _at(statement), "no annotation", statement.annotations
                )
        operation = self._gate(gate)
        if operation[0] != "X":
            raise GraphError("unsupported_loop", _at(gate), "X", operation[0])
        target = self._bit(measurement, measurement.target)
        if target != bit:
            raise GraphError("unsupported_loop", _at(measurement), bit, target)
        slot = self._qubit(measurement, ref)
        repeat = self._new_block()
        exit_block = self._new_block()
        self._end(("branch", condition))
        self._connect(self.current, exit_block, 0)
        self._connect(self.current, repeat, 1)
        self.current = repeat
        self.pending.extend((operation, ("measure", slot, target)))
        self._end(("branch", condition))
        self._connect(repeat, exit_block, 0)
        self._connect(repeat, repeat, 1)
        self.current = exit_block
        self.results = (bit,)

    def _counted(self, node: ast.ForInLoop) -> None:
        if self.counter is not None or self.blocks or self.pending:
            raise GraphError("unsupported_loop", _at(node), "one leading loop", "for")
        match node:
            case ast.ForInLoop(
                type=ast.IntType(size=None),
                set_declaration=ast.RangeDefinition(
                    start=ast.IntegerLiteral(value=first),
                    end=ast.IntegerLiteral(value=last),
                    step=None,
                ),
            ):
                count = last - first + 1
            case _:
                raise GraphError("unsupported_loop", _at(node), "for int in [start:end]", node)
        if count <= 0:
            raise GraphError("invalid_range", _at(node), "positive trip count", count)
        name = node.identifier.name
        if name in self.visible or name in self.qubits:
            raise GraphError("duplicate_id", _at(node), "new counter", name)
        self.counter = name
        visible = self.visible.copy()
        body = node.block
        test = None
        if body and isinstance(body[-1], ast.BranchingStatement):
            branch = body[-1]
            match branch.if_block:
                case [ast.BreakStatement() as stop]:
                    if branch.else_block:
                        raise GraphError(
                            "unsupported_loop", _at(branch), "no else on break", "else"
                        )
                    for part in (branch, stop):
                        if part.annotations:
                            raise GraphError(
                                "unsupported_statement",
                                _at(part),
                                "no annotation",
                                part.annotations,
                            )
                    test = branch
                    body = body[:-1]
        self._statements(body)

        # 源码声明保留原名。合成变量不能覆盖用户的位。
        def fresh(key: str) -> str:
            return key + "@loop" if key in self.bits else key

        index = fresh("round")
        successor = fresh("next_round")
        more = fresh("more")
        self.loop_inputs = ((index, "word"),)
        self.loop_outputs = ((successor, "word"), (more, "bit"))
        args: tuple[str, ...] = (successor,)
        check = self._new_block()
        exit_block = self._new_block()
        if test is None:
            self._end(("jump",))
            self._connect(self.current, check, None)
        else:
            condition = self._condition(test)
            bit = condition[1] if isinstance(condition, tuple) else condition
            assert isinstance(bit, str)
            self.loop_inputs += ((fresh("bit_snapshot"), "bit"),)
            args += (bit,)
            self._end(("branch", condition))
            self._connect(self.current, check, 0)
            self._connect(self.current, exit_block, 1)
        parameters = tuple(key for key, _ in self.loop_inputs)
        self.blocks[0] = replace(self.blocks[0], parameters=parameters)
        self.current = check
        self.pending.extend((("increment", index, successor), ("below", successor, count, more)))
        self._end(("branch", more))
        self._connect(check, exit_block, 0)
        self.edges.append(Edge(f"e{len(self.edges)}", check, "b0", 1, args))
        self.current = exit_block
        self.visible = visible
        self.definitions.clear()
        self.counter = None

    def _declare(self, node: ast.Statement, name: str, size: object) -> None:
        if name in self.qubits or name in self.visible or name == self.counter:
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
            key = (
                name
                if name not in self.bits and name not in dict(self.loop_inputs + self.loop_outputs)
                else f"{name}@{len(self.bits)}"
            )
            self.visible[name] = key
            self.bits[key] = None if size is None else width
            self.used[key] = set()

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
        if name not in self.visible:
            if name in self.bits:
                raise GraphError("scope_escape", _at(node), "visible bit", name)
            raise GraphError("undefined_value", _at(node), "bit", name)
        name = self.visible[name]
        width = self.bits[name]
        if width is None:
            if index is not None:
                raise GraphError("index_range", _at(node), "scalar", index)
            return name
        if index is None or not 0 <= index < width:
            raise GraphError("index_range", _at(node), range(width), index)
        self.used[name].add(index)
        return f"{name}[{index}]"

    def _read_bit(self, node: ast.QASMNode, ref: object) -> str:
        name = self._bit(node, ref)
        if name not in self.definitions:
            raise GraphError("undefined_value", _at(node), "dominating definition", name)
        return name

    def _gate(self, node: ast.QASMNode) -> Instruction:
        match node:
            case ast.QuantumGate(
                name=ast.Identifier(name="x"),
                modifiers=[],
                arguments=[],
                duration=None,
                qubits=[q],
            ):
                return ("X", self._qubit(node, q))
            case ast.QuantumGate(
                name=ast.Identifier(name="cz"),
                modifiers=[],
                arguments=[],
                duration=None,
                qubits=[left, right],
            ):
                control = self._qubit(node, left)
                target = self._qubit(node, right)
                if control == target:
                    raise GraphError("duplicate_qubit", _at(node), "distinct operands", control)
                return ("CZ", control, target)
        raise GraphError("unsupported_statement", _at(node), "X or CZ gate", node)

    def _condition(self, node: ast.BranchingStatement | ast.WhileLoop) -> object:
        expr = node.while_condition if isinstance(node, ast.WhileLoop) else node.condition
        if isinstance(expr, ast.BinaryExpression):
            if (
                expr.op == ast.BinaryOperator["=="]
                and isinstance(expr.rhs, ast.IntegerLiteral)
                and expr.rhs.value in (0, 1)
            ):
                return ("eq", self._read_bit(node, expr.lhs), expr.rhs.value)
            raise GraphError("invalid_condition", _at(node), "bit equality", expr)
        return self._read_bit(node, expr)

    def _end(self, term: Instruction) -> None:
        self.blocks.append(Block(self.current, "root", self.parameters, tuple(self.pending), term))
        self.parameters = ()
        self.pending.clear()

    def _connect(self, start: str, end: str, label: Literal[0, 1] | None) -> None:
        self.edges.append(Edge(f"e{len(self.edges)}", start, end, label))

    def _new_block(self) -> str:
        self.serial += 1
        return f"b{self.serial}"

    def _branch(self, node: ast.BranchingStatement, tail: str | None = None) -> None:
        start = self.current
        self._end(("branch", self._condition(node)))
        join = tail or self._new_block()
        offset = len(self.edges)
        yes = self._arm(start, join, 1, node.if_block)
        no = self._arm(start, join, 0, node.else_block)
        # 只有两路均有定义的值才可跨越汇合点。尾部嵌套条件共用外层汇合块。
        merged = yes.keys() & no.keys()
        changed = {key for key in merged if yes[key] is not no[key]}
        self.definitions = {key: object() if key in changed else yes[key] for key in merged}
        if tail is None:
            self.current = join
            if changed:
                self.parameters = tuple(k for k in self._ordered_names() if k in changed)
                for i in range(offset, len(self.edges)):
                    edge = self.edges[i]
                    if edge.target == join:
                        self.edges[i] = replace(edge, args=self.parameters)

    def _arm(
        self, start: str, join: str, label: Literal[0, 1], body: list[ast.Statement]
    ) -> dict[str, object]:
        if not body:
            self._connect(start, join, label)
            return self.definitions
        self.current = self._new_block()
        self._connect(start, self.current, label)
        visible, definitions = self.visible, self.definitions
        self.visible = visible.copy()
        self.definitions = definitions.copy()
        self._statements(body, join)
        result = self.definitions
        self.visible, self.definitions = visible, definitions
        return result
