# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""将位测量、赋值、嵌套条件和循环转成控制流图。保留原始谓词和边。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass as _dataclass
from dataclasses import replace
from types import MappingProxyType as _MappingProxyType
from typing import Literal

import openqasm3
from openqasm3 import ast
from openqasm3.parser import QASM3ParsingError

from qaiji.core.classical_expr import BitType, FixedType
from qaiji.core.program.call import BoundCall, FunctionSpec, _bind_sites, _check_table
from qaiji.core.program.call import bind_calls as bind_calls
from qaiji.core.program.cfg import (
    Block,
    ControlFlowGraph,
    Edge,
    GraphError,
    Instruction,
    Region,
    _postorder,
)
from qaiji.core.program.flow import _branch_predicate, _dominators, _target, check_values
from qaiji.core.program.graph_codec import GraphIndex as _GraphIndex
from qaiji.core.program.graph_codec import SourceLink as _SourceLink
from qaiji.core.program.graph_codec import load_graph as _load_graph
from qaiji.core.program.origin import _L4_OPS
from qaiji.core.program.origin import index_program as _index_program


def _round_predecessors(graph: ControlFlowGraph) -> dict[str, list[str]]:
    """回访祖先块会清空句柄。能开始新一轮的块不保证收到任何测量。"""
    parents: dict[str, list[str]] = {b.id: [] for b in graph.blocks}
    children: dict[str, list[str]] = {b.id: [] for b in graph.blocks}
    for edge in graph.edges:
        parents[edge.target].append(edge.source)
        children[edge.source].append(edge.target)

    for cycle in graph.cyclic_components():
        # 分别从各入口沿环内路径查找首次回访。首次回访只能落在入口或汇合块。
        # 回访后截短的路径也是一条前缀。只需检查有限的汇合块集合。
        pending: list[tuple[str, frozenset[str]]] = [
            (key, frozenset())
            for key in cycle
            if key == graph.entry or any(p not in cycle for p in parents[key])
        ]
        visited: set[tuple[str, frozenset[str]]] = set()
        while pending:
            key, route = pending.pop()
            if key in route:
                parents[key] = []
                continue
            if (key, route) in visited:
                continue
            visited.add((key, route))
            if key == graph.entry or len(parents[key]) != 1:
                route = route | {key}
            pending.extend((child, route) for child in children[key] if child in cycle)
    return parents


def _entry_snapshots(graph: ControlFlowGraph, entry_names: set[str]) -> dict[str, set[str]]:
    """列出在块入口遮挡同名测量的快照。"""
    blocks = {block.id: block for block in graph.blocks}
    dom = _dominators(graph)
    snapshots: dict[str, set[str]] = {}
    masked = {}
    # 读值先查最近支配块的快照。非支配块的测量不能替换该快照。
    for key in sorted(dom, key=lambda k: len(dom[k])):
        parent = max(dom[key] - {key}, key=lambda k: len(dom[k]), default=None)
        # 首次入图时，未列入块形参的初值也属于入口快照。
        values = entry_names.copy() if parent is None else snapshots[parent].copy()
        values.update(blocks[key].parameters)
        masked[key] = values.copy()
        snapshots[key] = values
        for op in blocks[key].operations:
            target = _target(op)
            if target is not None and isinstance(name := op[target], str):
                if op[0] == "measure":
                    values.discard(name)
                else:
                    values.add(name)
    return masked


def _call_inputs(
    graph: ControlFlowGraph, entry_names: set[str]
) -> dict[tuple[str, int], dict[str, int]]:
    """按本轮前驱求交。仅保留每条路径都指向同一槽的有效测量。"""
    blocks = {block.id: block for block in graph.blocks}
    parents = _round_predecessors(graph)
    masked = _entry_snapshots(graph, entry_names)
    inputs = {}
    exits: dict[str, dict[str, int]] = {}
    for key in _postorder(parents):
        block = blocks[key]
        sources = parents[key]
        current = exits[sources[0]].copy() if sources else {}
        for source in sources[1:]:
            current = {
                name: slot for name, slot in current.items() if exits[source].get(name) == slot
            }
        for masked_name in masked[key]:
            current.pop(masked_name, None)
        latest = {slot: name for name, slot in current.items()}
        for i, op in enumerate(block.operations):
            if op[0] in ("ExternCall", "call"):
                inputs[key, i] = current.copy()
            target = _target(op)
            if target is None:
                continue
            name = op[target]
            if isinstance(name, str):
                current.pop(name, None)
                if len(op) == 3 and op[0] == "measure" and type(op[1]) is int:
                    slot = op[1]
                    previous = latest.get(slot)
                    if previous is not None and current.get(previous) == slot:
                        del current[previous]
                    current[name] = slot
                    latest[slot] = name
        exits[key] = current
    return inputs


def bind_graph_calls(
    graph: ControlFlowGraph,
    *,
    entry_values: Mapping[str, int] | None = None,
    functions: Mapping[str | int, FunctionSpec] | None = None,
    version: str = "",
) -> tuple[BoundCall, ...]:
    """绑定图内的静态调用。每个实参都必须来自本轮仍有效的测量。

    Args:
        graph: 保留原块和操作顺序的图。
        entry_values: 首次入图的初值。绑定只使用变量名。
        functions: 函数符号或编号到声明的映射。
        version: 调用方要求的函数表版本。

    Returns:
        按原图顺序排列的绑定记录。调用点名由块标识和操作下标组成。

    Raises:
        GraphError: 函数声明、版本、调用或实参来源有误。
    """
    if not any(op[0] in ("ExternCall", "call") for b in graph.blocks for op in b.operations):
        return ()
    entry_names = set(entry_values) if entry_values is not None else set()
    available = _call_inputs(graph, entry_names)
    sites = {}
    measurements: dict[tuple[str, int], dict[str, int]] = {}
    for block in graph.blocks:
        for i, op in enumerate(block.operations):
            if op[0] in ("ExternCall", "call"):
                current = available[block.id, i]
                sites[block.id, i] = f"{block.id}:{i}"
                measurements[block.id, i] = slots = {}
                if len(op) == 5 and isinstance(op[2], tuple):
                    for j, arg in enumerate(op[2]):
                        pos = f"blocks.{block.id}.operations[{i}][2][{j}]"
                        if type(arg) is not str or arg not in current:
                            raise GraphError("extern_argument", pos, "current measurement", arg)
                        slots[arg] = current[arg]
    return _bind_sites(
        graph,
        functions or {},
        version=version,
        measurements_at=measurements.__getitem__,
        sites=sites,
    )


def _check_call_branches(graph: ControlFlowGraph) -> None:
    """拒收外部调用与嵌套条件的组合。循环计数不构成一层条件。"""
    successors: dict[str, list[str]] = {b.id: [] for b in graph.blocks}
    incoming: dict[str, list[Edge]] = {b.id: [] for b in graph.blocks}
    for edge in graph.edges:
        successors[edge.source].append(edge.target)
        incoming[edge.target].append(edge)

    def arm(start: str, stop: str) -> set[str]:
        # 回访分支块后就进入新一轮。此时不能再沿另一个分支前进。
        seen = {stop}
        pending = [start]
        while pending:
            key = pending.pop()
            if key not in seen:
                seen.add(key)
                pending.extend(successors[key])
        return seen

    blocks = {b.id: b for b in graph.blocks}
    edges: dict[tuple[str, int | None], Edge] = {
        (edge.source, edge.label): edge for edge in graph.edges
    }
    dominators = _dominators(graph)

    def round_origins(start: str, header: str, current: str) -> set[int]:
        """逆查轮号在循环头的形参位置。若某条路径中断，返回空集。"""
        origins: set[int] = set()
        pending = [(start, current)]
        seen: set[tuple[str, str]] = set()
        while pending:
            key, variable = pending.pop()
            if (key, variable) in seen:
                continue
            seen.add((key, variable))
            parameters = blocks[key].parameters
            if key == header:
                if variable not in parameters:
                    return set()
                origins.add(parameters.index(variable))
                continue

            # 形参取实际入边的实参。其他变量取最近支配块的出口快照。
            if variable in parameters:
                column = parameters.index(variable)
                sources = [(edge.source, edge.args[column]) for edge in incoming[key]]
            else:
                parent = max(dominators[key] - {key}, key=lambda k: len(dominators[k]))
                sources = [(parent, variable)]
            for source, argument in sources:
                for op in blocks[source].operations:
                    target = _target(op)
                    if target is not None and op[target] == argument:
                        return set()
                pending.append((source, argument))
        return origins

    def is_counter(block: Block, condition: object) -> bool:
        # check_values 已检查谓词和边。比较为真时走的边须返回支配块。
        name, bit = _branch_predicate(condition, f"blocks.{block.id}.terminator[1]", ())
        back = edges[block.id, bit]
        if back.target not in dominators[block.id]:
            return False

        # 终结指令读取的位和回边传递的值都取末次写入。
        first: dict[object, int] = {}
        writes = {}
        for i, op in enumerate(block.operations):
            target = _target(op)
            if target is not None:
                first.setdefault(op[target], i)
                writes[op[target]] = i, op
        match writes.get(name):
            case compared, ("below", str(step), _, _):
                match writes.get(step):
                    case updated, ("increment", str(current), _) if updated < compared:
                        # 允许原地递增。此前若已重写轮号，就不能认作入口形参。
                        if first.get(current, updated) < updated:
                            return False
                        # 回边可以把结果传给多个形参。各路径必须读取同一个形参。
                        destinations = {i for i, arg in enumerate(back.args) if arg == step}
                        if not destinations:
                            return False
                        origins = round_origins(block.id, back.target, current)
                        return len(origins) == 1 and origins <= destinations
        return False

    conditions = []
    for block in graph.blocks:
        match block.terminator:
            case ("branch", condition):
                if not is_counter(block, condition):
                    conditions.append(block.id)
    for outer in conditions:
        left, right = successors[outer]
        # 两臂均可到达的块位于汇合处或其后。
        separate = arm(left, outer) ^ arm(right, outer)
        for inner in conditions:
            if inner in separate:
                raise GraphError(
                    "unsupported_combination",
                    f"blocks.{inner}.terminator",
                    "single condition with extern",
                    "nested if",
                )


def _check_frames(graph: ControlFlowGraph, sites: tuple[BoundCall, ...]) -> None:
    """动态帧块从同区前驱的末次定点调用读取返回值。"""
    predecessors: dict[str, list[Edge]] = {b.id: [] for b in graph.blocks}
    for edge in graph.edges:
        predecessors[edge.target].append(edge)
    blocks = {block.id: block for block in graph.blocks}
    calls = {bound.position: bound for bound in sites}
    variables = {name: index for index, (name, _) in enumerate(graph.variables)}
    for block in graph.blocks:
        for operation in block.operations:
            match operation:
                case ("ShiftPhase", _, float()):
                    continue
                case ("ShiftPhase" | "Play", *_):
                    break
        else:
            continue

        # 变量表的索引从零开始。禁止用位值、浮点数或负数作索引。
        match block.operations, predecessors[block.id]:
            case (
                (("ShiftPhase", str(frame), ("delta_var", index)), ("Play", target)),
                [Edge(source=source, label=None)],
            ) if (
                frame == target
                and re.fullmatch(r"d(?:0|[1-9][0-9]*)", frame)
                and type(index) is int
                and not block.parameters
                and block.id != graph.entry
            ):
                previous = blocks[source]
                site = calls.get((source, len(previous.operations) - 1))
                if (
                    site is not None
                    and isinstance(site.function.result_type, FixedType)
                    and previous.region == block.region
                    and variables[site.call.result] == index
                ):
                    continue
        raise GraphError(
            "extern_argument",
            f"blocks.{block.id}.operations",
            "a fixed call result and a matching frame for playback",
            block.operations,
        )


def _is_index(value: object) -> bool:
    return type(value) is int and value >= 0


def _check_operations(graph: ControlFlowGraph) -> None:
    """检查操作形状。取值检查只处理能定位写入目标的操作。"""
    for block in graph.blocks:
        for i, op in enumerate(block.operations):
            match op:
                case ("X", target) | ("measure", target, _):
                    valid = _is_index(target)
                case ("CZ", left, right):
                    valid = _is_index(left) and _is_index(right) and left != right
                case ("ShiftPhase", frame, float()):
                    valid = _is_index(frame) or (
                        isinstance(frame, str)
                        and re.fullmatch(r"d(?:0|[1-9][0-9]*)", frame) is not None
                    )
                case ("call" | "ExternCall" | "ShiftPhase" | "Play", *_):
                    # 调用绑定和动态帧检查各自保留原诊断。
                    continue
                case _:
                    valid = _target(op) is not None
            if not valid:
                raise GraphError(
                    "invalid_operation",
                    f"blocks.{block.id}.operations[{i}]",
                    "a supported operation with valid operands",
                    op,
                )


def build_graph(
    graph: ControlFlowGraph,
    *,
    declarations: Mapping[str, str] | None = None,
    entry_values: Mapping[str, int] | None = None,
    functions: Mapping[str | int, FunctionSpec] | None = None,
    version: str = "",
) -> ControlFlowGraph:
    """检查构造入口的操作、变量和入边。保留原始图。

    Args:
        graph: 已完成结构检查的控制流图。
        declarations: 各变量的声明区域。单区域图可省略此表。
        entry_values: 入口变量的初值。这里只检查变量名。
        functions: 函数符号或编号到声明的映射。
        version: 调用方要求的函数表版本。

    Returns:
        通过静态检查的输入图。

    Raises:
        GraphError: 操作、变量或入边无效，或图内的外部调用与嵌套条件组合。
    """
    _check_operations(graph)
    sites = bind_graph_calls(graph, entry_values=entry_values, functions=functions, version=version)
    check_values(graph, declarations=declarations, entry_values=entry_values)
    _check_frames(graph, sites)
    if sites:
        _check_call_branches(graph)
    return graph


def parse_graph_document(
    data: bytes,
    *,
    declarations: Mapping[str, str] | None = None,
    entry_values: Mapping[str, int] | None = None,
) -> ControlFlowGraph:
    """读取原图文档。按构造入口的规则检查取值。

    Args:
        data: 保留原始标识和表序的 qaiji.cfg/1 文档。文档使用 UTF-8 编码。
        declarations: 从变量名到声明区域的映射。单区域图可省略。
        entry_values: 入口变量的初值。这里只检查变量名。

    Returns:
        通过静态检查的原图。此入口不展开循环。

    Raises:
        GraphError: 文档、图结构、操作或取值无效。
    """
    return build_graph(_load_graph(data), declarations=declarations, entry_values=entry_values)


def graph_payload(
    graph: ControlFlowGraph,
) -> tuple[tuple[Instruction, ...], Mapping[str, _SourceLink]]:
    """按原块表和块内顺序收集量子操作和来源。

    Args:
        graph: 构造入口或图文档入口已检查的原图。

    Returns:
        L4 操作表和只读的来源表。键是原图文档的指针。
        操作记录列出入边。终结指令记录列出出边。边按原边表排列。
        赋值、调用、循环控制和终结指令不占 L4 操作号。
    """
    incoming: dict[str, list[str]] = {b.id: [] for b in graph.blocks}
    outgoing: dict[str, list[str]] = {b.id: [] for b in graph.blocks}
    for edge in graph.edges:
        incoming[edge.target].append(edge.id)
        outgoing[edge.source].append(edge.id)

    operations: list[Instruction] = []
    links: dict[str, _SourceLink] = {}
    for i, block in enumerate(graph.blocks):
        edges = tuple(incoming[block.id])
        for j, op in enumerate(block.operations):
            key = f"/blocks/{i}/operations/{j}"
            number = None
            if op[0] in _L4_OPS:
                number = len(operations)
                operations.append(op)
            links[key] = _SourceLink(block.id, key, number, edges)
        key = f"/blocks/{i}/terminator"
        links[key] = _SourceLink(block.id, key, None, tuple(outgoing[block.id]))
    return tuple(operations), _MappingProxyType(links)


@_dataclass(frozen=True, slots=True)
class _SourceProgram:
    graph: ControlFlowGraph
    operations: tuple[Instruction, ...]
    links: Mapping[str, _SourceLink]
    index: _GraphIndex


class _Positions:
    """将解析器的行列换算为原始字节区间。"""

    def __init__(self, text: str) -> None:
        self.text = text
        self.lines = [0]
        self.offsets = [0]
        for i, char in enumerate(text):
            if char == "\n":
                self.lines.append(i + 1)
            self.offsets.append(self.offsets[-1] + len(char.encode()))

    def interval(self, node: ast.Statement) -> tuple[int, int]:
        span = node.span
        assert span is not None
        start = self.lines[span.start_line - 1] + span.start_column
        end = self.lines[span.end_line - 1] + span.end_column + 1
        if isinstance(node, (ast.BranchingStatement, ast.WhileLoop, ast.ForInLoop)):
            # 忽略注释中的括号。单句循环头止于范围的右方括号。
            body = node.if_block if isinstance(node, ast.BranchingStatement) else node.block
            closer = "]" if isinstance(node, ast.ForInLoop) else ")"
            if body:
                child = body[0].span
                assert child is not None
                end = self.lines[child.start_line - 1] + child.start_column
            for token in re.finditer(r"//[^\n]*|/\*.*?\*/|[)\]{]", self.text[start:end], re.DOTALL):
                if token[0] == closer:
                    end = start + token.end()
                if token[0] == "{":
                    end = start + token.end()
                    break
        return self.offsets[start], self.offsets[end]


def _source_keys(keys: tuple[str, ...] | None, count: int) -> tuple[str, ...]:
    if keys is None:
        return tuple(str(i) for i in range(count))
    if type(keys) is not tuple:
        raise GraphError("invalid_shape", "keys", "tuple", keys)
    if len(keys) != count:
        raise GraphError("source_count", "keys", count, len(keys))
    seen = set()
    for i, key in enumerate(keys):
        if type(key) is not str:
            raise GraphError("invalid_shape", f"keys[{i}]", "str", key)
        if key in seen:
            raise GraphError("duplicate_key", f"keys[{i}]", "unique", key)
        seen.add(key)
    return keys


def parse_program(
    src: str,
    *,
    keys: tuple[str, ...] | None = None,
    functions: Mapping[str | int, FunctionSpec] | None = None,
    version: str = "",
) -> _SourceProgram:
    """读取分支、有界 for 和测量控制的 while。返回原图、L4 操作表、来源表和索引。

    Args:
        src: 含版本头的 OpenQASM 3 源码。
        keys: 按词法顺序指定的唯一来源键。省略时使用从零开始的十进制字符串。
        functions: 函数符号或编号到声明的映射。
        version: 函数表需要匹配的版本。

    Returns:
        来源表按词法顺序记录外部声明、测量、条件头、赋值和门。
        位置为半开字节区间。外部声明和各次调用分别记录位置。
        帧修正和播放各自记录后继块内的位置。
        条件头记录假边和真边。while 先记录首测边，再记录复测边。
        while 中的 X 记录入口边和回边。其他门只记录单入块的条件边。
        for 头对应计数块的退出边和回边。条件 break 单独记录退出边。

    Raises:
        GraphError: 源码、来源键或关联无效。
    """
    tree = _parse_source(src)
    reader = _Reader(functions or {}, version)
    graph = reader.read(tree)
    names = _source_keys(keys, len(reader.sources))
    positions = _Positions(src)
    pending = {b.id: iter(b.operations) for b in graph.blocks}
    incoming: dict[str, list[Edge]] = {b.id: [] for b in graph.blocks}
    outgoing: dict[str, dict[int, str]] = {b.id: {} for b in graph.blocks}
    for edge in graph.edges:
        incoming[edge.target].append(edge)
        if edge.label is not None:
            outgoing[edge.source][edge.label] = edge.id

    operations: list[Instruction] = []
    links: dict[str, _SourceLink] = {}
    for key, (block, statement) in zip(names, reader.sources, strict=True):
        number = None
        edges: tuple[str, ...] = ()
        if isinstance(statement, ast.BreakStatement):
            edges = (outgoing[block][1],)
        elif isinstance(statement, (ast.BranchingStatement, ast.WhileLoop, ast.ForInLoop)):
            edges = (outgoing[block][0], outgoing[block][1])
            if isinstance(statement, ast.WhileLoop):
                repeat = reader.while_block
                assert repeat is not None
                edges += (outgoing[repeat][0], outgoing[repeat][1])
        elif not isinstance(statement, ast.ExternDeclaration):
            op = next(pending[block])
            if op[0] in _L4_OPS:
                number = len(operations)
                operations.append(op)
            if isinstance(statement, ast.QuantumGate):
                # 两臂都到达的汇合门不依赖某一条条件边。
                match incoming[block]:
                    case [first, back] if block == reader.while_block:
                        edges = (first.id, back.id)
                    case [Edge(id=edge_id, label=0 | 1)]:
                        edges = (edge_id,)
        links[key] = _SourceLink(block, positions.interval(statement), number, edges)
    table = tuple(operations)
    index = _index_program(graph, src.encode(), table, links)
    return _SourceProgram(graph, table, _MappingProxyType(links), index)


def parse_graph(
    src: str,
    *,
    functions: Mapping[str | int, FunctionSpec] | None = None,
    version: str = "",
) -> ControlFlowGraph:
    """读取 OpenQASM 3 子集。支持位测量、位赋值、嵌套条件、循环、X 和 CZ。

    首个执行语句可用单层 for。循环区间使用整数常量。循环体可用条件 break 收尾。
    入口形参依次为从零开始的轮号和可选的上轮条件位。首轮不读取上轮的位。
    追踪时按形参名提供初值。
    外部调用可返回一位，用于直接判断或等值判断。含外部调用的图不支持嵌套条件。
    定点返回值可用作追踪帧的相位增量。修正后须在同一帧播放。
    测量控制的 while 使用一次首测。循环体执行 X 后复测同一位。图返回最后的测量位。

    Args:
        src: 含版本头的源码。量子位和位可按字面下标寻址。
            带宽度声明的位必须给出下标。位数组只登记显式引用的下标。
        functions: 函数符号或编号到声明的映射。
        version: 调用方要求的函数表版本。

    Returns:
        保留分支标签和声明顺序的控制流图。

    Raises:
        GraphError: 语法、版本、声明、操作或取值无效。
    """
    return _Reader(functions or {}, version).read(_parse_source(src))


def _parse_source(src: str) -> ast.Program:
    try:
        program = openqasm3.parse(src, ignore_version=True)
    except (QASM3ParsingError, ValueError, RecursionError) as exc:
        raise _syntax_error(src, exc) from exc
    if program.version not in ("3", "3.0"):
        location = _at(program) if program.version is not None else "1:1"
        raise GraphError("unsupported_version", location, "3 or 3.0", program.version)
    return program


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


class _SourceError(GraphError):
    """保留图或函数表的错误路径。另记源码中的行列。"""

    def __init__(self, error: GraphError, source_location: str) -> None:
        super().__init__(error.code, error.location, error.expected, error.actual)
        self.source_location = source_location
        self.args = (f"{error} Source {source_location}.",)


class _Measurement:
    """标记直接引用测量位的定义。复测时由读者取最新的句柄。"""


class _Reader:
    def __init__(self, functions: Mapping[str | int, FunctionSpec], version: str) -> None:
        self.functions = functions
        self.version = version
        self.sources: list[tuple[str, ast.Statement]] = []
        self.while_block: str | None = None
        self.externs: set[str] = set()
        self.words: dict[str, int] = {}
        self.fixed: dict[str, str] = {}
        self.result_types: dict[str | int, str] = {}
        self.qubits: dict[str, tuple[int, int]] = {}
        self.bits: dict[str, int | None] = {}
        self.used: dict[str, set[int]] = {}
        self.blocks: list[Block] = []
        self.frame_results: dict[str, str] = {}
        self.branch_locations: dict[str, str] = {}
        self.operation_locations: dict[str, str] = {}
        self.declaration_locations: dict[str, str] = {}
        self.word_locations: dict[str, str] = {}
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
        # 第一条 extern 就要检查整张表。后续声明也可能是错误来源。
        for node in program.statements:
            if isinstance(node, ast.ExternDeclaration):
                self.declaration_locations.setdefault(f"functions[{node.name.name!r}]", _at(node))
        self._statements(program.statements)
        self._end(("return", self.results))
        for word in self.words:
            if word not in self.fixed:
                error = GraphError("extern_argument", word, "fixed call target", word)
                raise _SourceError(error, self.word_locations[word])
        kinds = {kind: f"fixed{i}" for i, kind in enumerate(dict.fromkeys(self.fixed.values()))}
        variables = tuple(
            (key, kinds[self.fixed[key]] if key in self.fixed else "bit")
            for key in self._ordered_names()
        )
        types: tuple[tuple[str, str], ...] = (
            (("bit", "bit"),) if self.bits or self.loop_inputs else ()
        )
        types += tuple((key, kind) for kind, key in kinds.items())
        if self.loop_inputs:
            types = (("word", "fixed(16,0,signed)"), *types)
            variables = (*self.loop_inputs, *variables, *self.loop_outputs)
        # 位数组只登记显式引用的下标。读完整份源码后才能确定变量表索引。
        if self.frame_results:
            indices = {name: i for i, (name, _) in enumerate(variables)}
            for i, block in enumerate(self.blocks):
                if block.id in self.frame_results:
                    target = indices[self.frame_results[block.id]]
                    shift, play = block.operations
                    frame = shift[-1]
                    operation = ("ShiftPhase", frame, ("delta_var", target))
                    self.blocks[i] = replace(block, operations=(operation, play))
        graph = ControlFlowGraph(
            "b0",
            (Region("root", None, ("b0",), (self.current,)),),
            tuple(self.blocks),
            tuple(self.edges),
            types,
            tuple(variables),
            ("bit",) if self.results else (),
        )
        try:
            return build_graph(
                graph,
                declarations={name: "root" for name, _ in variables},
                entry_values=dict.fromkeys(graph.blocks[0].parameters, 0),
                functions=self.functions,
                version=self.version,
            )
        except GraphError as exc:
            path = exc.location.partition("]")[0] + "]"
            if path in self.operation_locations:
                raise _SourceError(exc, self.operation_locations[path]) from exc
            if exc.code != "unsupported_combination":
                raise
            location = self.branch_locations[exc.location]
            raise GraphError(exc.code, location, exc.expected, exc.actual) from exc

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
        statements = enumerate(body)
        for i, node in statements:
            if isinstance(node, ast.Statement) and node.annotations:
                raise GraphError(
                    "unsupported_statement", _at(node), "no annotation", node.annotations
                )
            if isinstance(
                node,
                (
                    ast.QuantumMeasurementStatement,
                    ast.ClassicalAssignment,
                    ast.ExternDeclaration,
                    ast.BranchingStatement,
                ),
            ):
                self.sources.append((self.current, node))
            match node:
                case ast.Include(filename="stdgates.inc"):
                    continue
                case ast.ExternDeclaration():
                    self._extern(node)
                case ast.ClassicalDeclaration(
                    type=ast.IntType(size=ast.IntegerLiteral(value=width)),
                    identifier=name,
                    init_expression=None,
                ) if self.externs:
                    self._declare(node, name.name, None)
                    self.words[self.visible[name.name]] = width
                    self.word_locations[self.visible[name.name]] = _at(node)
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
                    if isinstance(node.rvalue, ast.FunctionCall):
                        self._call(node, node.rvalue)
                        continue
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
                case ast.QuantumGate(
                    name=ast.Identifier(name="shift_phase"),
                    modifiers=[],
                    arguments=[ast.Identifier(name=result)],
                    duration=None,
                    qubits=[q],
                ):
                    if i + 2 != len(body):
                        raise GraphError(
                            "unsupported_statement", _at(node), "final phase and play", node
                        )
                    _, play = next(statements)
                    self._phase(node, result, self._qubit(node, q), play)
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
                    assert isinstance(node, ast.QuantumGate)
                    self.sources.append((self.current, node))
        if tail is not None:
            self._end(("jump",))
            self._connect(self.current, tail, None)

    def _phase(self, node: ast.QuantumGate, result: str, qubit: int, play: ast.QASMNode) -> None:
        """为追踪帧保留一个独立块。相位修正引用前一块的调用目标。"""
        name = self.visible.get(result)
        match self.pending:
            case [*_, ("ExternCall", _, _, _, target)] if target == name and name in self.fixed:
                pass
            case _:
                raise GraphError(
                    "extern_argument", _at(node), "preceding fixed call result", result
                )
        match play:
            case ast.QuantumGate(
                name=ast.Identifier(name="play"),
                modifiers=[],
                arguments=[],
                duration=None,
                annotations=[],
                qubits=[q],
            ) if self._qubit(play, q) == qubit:
                pass
            case _:
                raise GraphError("unsupported_statement", _at(play), "play on the same frame", play)
        assert name is not None
        self._end(("jump",))
        successor = self._new_block()
        self._connect(self.current, successor, None)
        self.current = successor
        self.sources.extend(((successor, node), (successor, play)))
        self.frame_results[successor] = name
        frame = f"d{qubit}"
        self.pending.extend((("ShiftPhase", frame), ("Play", frame)))

    def _extern(self, node: ast.ExternDeclaration) -> None:
        name = node.name.name
        if self.blocks or self.pending or self.counter is not None:
            raise GraphError("extern_argument", _at(node), "leading declaration", name)
        if name in self.externs or name in self.visible or name in self.qubits:
            raise GraphError("duplicate_id", _at(node), "new function", name)
        if name not in self.functions:
            raise GraphError("extern_argument", _at(node), "function table entry", name)
        if not self.externs:
            try:
                self.result_types = _check_table(self.functions, self.version)
            except GraphError as exc:
                symbol = exc.location.partition(".")[0]
                location = self.declaration_locations.get(symbol, _at(node))
                raise _SourceError(exc, location) from exc
        spec = self.functions[name]
        if len(node.arguments) != len(spec.measurement_order) or any(
            not isinstance(arg.type, ast.BitType)
            or arg.type.size is not None
            or arg.access is not None
            for arg in node.arguments
        ):
            raise GraphError("extern_argument", _at(node), "scalar bit arguments", node.arguments)
        kind = spec.result_type
        match node.return_type:
            case ast.BitType(size=None):
                matches = isinstance(kind, BitType)
            case ast.IntType(size=ast.IntegerLiteral(value=width)):
                matches = isinstance(kind, FixedType) and kind.width == width
            case _:
                matches = False
        if not matches:
            raise GraphError("extern_argument", _at(node), kind, node.return_type)
        self.externs.add(name)

    def _call(self, node: ast.ClassicalAssignment, call: ast.FunctionCall) -> None:
        name = call.name.name
        if name not in self.externs:
            raise GraphError("extern_argument", _at(node), "extern declaration", name)
        spec = self.functions[name]
        kind = spec.result_type
        if isinstance(kind, FixedType):
            ref, index = self._reference(node, node.lvalue)
            target = self.visible.get(ref, "")
            if index is not None or self.words.get(target) != kind.width:
                raise GraphError("extern_argument", _at(node), kind, ref)
            result_type = self.result_types[name]
            if self.fixed.setdefault(target, result_type) != result_type:
                raise GraphError("extern_argument", _at(node), self.fixed[target], result_type)
        else:
            target = self._bit(node, node.lvalue)
        args = []
        for arg in call.arguments:
            if not isinstance(arg, (ast.Identifier, ast.IndexExpression)):
                raise GraphError("extern_argument", _at(node), "measurement name", arg)
            args.append(self._read_bit(node, arg))
        path = f"blocks.{self.current}.operations[{len(self.pending)}]"
        self.operation_locations[path] = _at(node)
        self.pending.append(("ExternCall", name, tuple(args), spec.latency_bound_ns, target))
        self.definitions[target] = object()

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
        self.while_block = repeat
        self.sources.extend(((self.current, node), (repeat, gate), (repeat, measurement)))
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
        if name in self.visible or name in self.qubits or name in self.externs:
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
        header = len(self.sources)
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
        # 调用后的条件若在循环末尾，直接在汇合块计数。保留跳过 X 的原边。
        share_join = (
            test is None
            and not self.pending
            and any(op[0] == "ExternCall" for block in self.blocks for op in block.operations)
        )
        check = self.current if share_join else self._new_block()
        exit_block = self._new_block()
        # 计数块在循环体之后生成。来源中的循环头仍须排在循环体之前。
        self.sources.insert(header, (check, node))
        if test is not None:
            self.sources.extend(((self.current, test), (self.current, test.if_block[0])))
            self.branch_locations[f"blocks.{self.current}.terminator"] = _at(test)
            condition = self._condition(test)
            bit = condition[1] if isinstance(condition, tuple) else condition
            assert isinstance(bit, str)
            self.loop_inputs += ((fresh("bit_snapshot"), "bit"),)
            args += (bit,)
            self._end(("branch", condition))
            self._connect(self.current, check, 0)
            self._connect(self.current, exit_block, 1)
        elif not share_join:
            self._end(("jump",))
            self._connect(self.current, check, None)
        parameters = tuple(key for key, _ in self.loop_inputs)
        self.blocks[0] = replace(self.blocks[0], parameters=parameters)
        self.current = check
        self.pending.extend((("increment", index, successor), ("below", successor, count, more)))
        # below 的轮数来自循环头。保持图内路径，另记原始行列。
        self.operation_locations[f"blocks.{check}.operations[{len(self.pending) - 1}]"] = _at(node)
        self._end(("branch", more))
        self._connect(check, exit_block, 0)
        self.edges.append(Edge(f"e{len(self.edges)}", check, "b0", 1, args))
        self.current = exit_block
        self.visible = visible
        self.definitions.clear()
        self.counter = None

    def _declare(self, node: ast.Statement, name: str, size: object) -> None:
        if (
            name in self.qubits
            or name in self.visible
            or name == self.counter
            or name in self.externs
        ):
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
        if name in self.words:
            raise GraphError("merge_type", _at(node), "bit", name)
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
        self.branch_locations[f"blocks.{start}.terminator"] = _at(node)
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
