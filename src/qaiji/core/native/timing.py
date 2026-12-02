# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""不依赖生成器的独立源布局、经典因果和串行时间检查。"""

from __future__ import annotations

from dataclasses import dataclass

from qaiji.core.classical import ClassicalAssign, Conditional, Measure
from qaiji.core.classical_expr import Binary, ClassicalExpr, Not

from .config import ScheduleConfig
from .model import (
    ConditionRead,
    NativeScheduleIR,
    SourceLocation,
    _referenced_bits,
    _referenced_variables,
    _uint,
)
from .source import _SourceSnapshot


@dataclass(frozen=True, slots=True)
class _TimingCheck:
    code: str | None = None
    path: str | None = None
    source: SourceLocation | None = None
    operation_index: int | None = None
    all_results_ready_ns: int | None = None


def _same_expression(expected: ClassicalExpr | None, actual: ClassicalExpr | None) -> bool:
    """逐节点比较两个表达式。

    运算符可以是改写了相等方法的 ``str`` 子类，所以只比较内置文本。叶子字段的类型已由模型检查。
    """
    if isinstance(expected, Binary) and isinstance(actual, Binary):
        return (
            str.__eq__(expected.op, actual.op) is True
            and _same_expression(expected.lhs, actual.lhs)
            and _same_expression(expected.rhs, actual.rhs)
        )
    if isinstance(expected, Not) and isinstance(actual, Not):
        return _same_expression(expected.operand, actual.operand)
    return expected == actual


def _check_assignment_source(
    node: ClassicalAssign, gate_index: int, schedule: NativeScheduleIR, index: int
) -> _TimingCheck | None:
    path = f"$.assignments[{index}]"
    source = SourceLocation(gate_index=gate_index, body_offset=None)
    if index >= len(schedule.assignments):
        return _TimingCheck("source_assignments", path, source)
    assignment = schedule.assignments[index]
    if assignment.gate_index != gate_index:
        return _TimingCheck("source_assignments", path + ".gate_index", source)
    if assignment.target != node.target:
        return _TimingCheck("source_assignments", path + ".target", source)
    if not _same_expression(node.expr, assignment.expr):
        return _TimingCheck("source_assignments", path + ".expr", source)
    return None


def _check_source_layout(snapshot: _SourceSnapshot, schedule: NativeScheduleIR) -> _TimingCheck:
    """仅检查 V1 组、条件和赋值的完整性；调用方先检查身份与头字段。"""
    expected_sources = []
    for gate_index, node in enumerate(snapshot.gates):
        if isinstance(node, ClassicalAssign):
            continue
        offsets = range(len(node.body)) if isinstance(node, Conditional) else (None,)
        for offset in offsets:
            expected_sources.append(SourceLocation(gate_index=gate_index, body_offset=offset))
    for index, source in enumerate(expected_sources):
        if index >= len(schedule.groups):
            return _TimingCheck("source_groups", f"$.groups[{index}]", source)
        group = schedule.groups[index]
        if group.source != source:
            return _TimingCheck(
                "source_groups", f"$.groups[{index}].source", source, group.op_start
            )
    if len(schedule.groups) > len(expected_sources):
        index = len(expected_sources)
        group = schedule.groups[index]
        return _TimingCheck("source_groups", f"$.groups[{index}]", group.source, group.op_start)

    group_index = 0
    operation_index = 0
    condition_index = 0
    assignment_index = 0
    for gate_index, node in enumerate(snapshot.gates):
        if isinstance(node, ClassicalAssign):
            issue = _check_assignment_source(node, gate_index, schedule, assignment_index)
            if issue:
                return issue
            assignment_index += 1
            continue
        if not isinstance(node, Conditional):
            operation_index = schedule.groups[group_index].op_stop
            group_index += 1
            continue
        source = SourceLocation(gate_index=gate_index, body_offset=None)
        start = operation_index
        for _ in node.body:
            operation_index = schedule.groups[group_index].op_stop
            group_index += 1
        diagnostic_index = start if node.body else None
        path = f"$.conditions[{condition_index}]"
        if condition_index >= len(schedule.conditions):
            return _TimingCheck("source_conditions", path, source, diagnostic_index)
        region = schedule.conditions[condition_index]
        register = node.register
        # 谓词形式的寄存器字段都为 None。先比较谓词，所以换用另一种形式时报谓词。
        expected = (
            ("gate_index", region.gate_index == gate_index),
            ("condition_id", region.condition_id == f"c{gate_index}"),
            ("predicate", _same_expression(node.predicate, region.predicate)),
            ("register_name", region.register_name == (register.name if register else None)),
            ("width", region.width == (register.size if register else None)),
            ("value", region.value == node.value),
            ("bit_index", region.bit_index == node.bit_index),
            ("op_start", region.op_start == start),
            ("op_stop", region.op_stop == operation_index),
        )
        for field, matches in expected:
            if not matches:
                return _TimingCheck(
                    "source_conditions", path + "." + field, source, diagnostic_index
                )
        condition_index += 1
    if condition_index < len(schedule.conditions):
        region = schedule.conditions[condition_index]
        source = SourceLocation(gate_index=region.gate_index, body_offset=None)
        extra_index = region.op_start if region.op_start < region.op_stop else None
        return _TimingCheck(
            "source_conditions", f"$.conditions[{condition_index}]", source, extra_index
        )
    if assignment_index < len(schedule.assignments):
        gate_index = schedule.assignments[assignment_index].gate_index
        source = SourceLocation(gate_index=gate_index, body_offset=None)
        return _TimingCheck("source_assignments", f"$.assignments[{assignment_index}]", source)
    return _TimingCheck()


def _check_timing(
    snapshot: _SourceSnapshot, schedule: NativeScheduleIR, config: ScheduleConfig
) -> _TimingCheck:
    """V4 首错检查；前置为 V0 形状/图关系及完整 V1 源对应。

    规则和矩阵检查无需成功。派生整数时刻超预算沿用模型的 NativeInputError 契约。
    """
    specs = {(spec.kind, spec.qubits): spec for spec in config.operation_specs}
    couplings = set(config.cz_couplings)
    ends: list[int] = []
    for index, op in enumerate(schedule.operations):
        path = f"$.operations[{index}]"
        spec = specs.get((op.kind, op.qubits))
        if spec is None:
            return _TimingCheck("config_missing", path, op.source, index)
        if op.kind == "CZ" and tuple(sorted(op.qubits)) not in couplings:
            return _TimingCheck("coupling_missing", path + ".qubits", op.source, index)
        if op.duration_ns != spec.duration_ns:
            return _TimingCheck("duration_mismatch", path + ".duration_ns", op.source, index)
        if op.resources != spec.resources:
            return _TimingCheck("resources_mismatch", path + ".resources", op.source, index)
        ends.append(_uint(op.start_ns + op.duration_ns, path + ".end_ns"))

    # 从真实源 Measure 序列及其组推导期望目标。
    source_groups = {(g.source.gate_index, g.source.body_offset): g for g in schedule.groups}
    measurements = [(i, node) for i, node in enumerate(snapshot.gates) if isinstance(node, Measure)]
    if len(schedule.events) != len(measurements):
        expected_indices = {source_groups[i, None].op_start for i, _ in measurements}
        actual_indices = {event.operation_index for event in schedule.events}
        missing = next(
            (
                source_groups[i, None]
                for i, _ in measurements
                if source_groups[i, None].op_start not in actual_indices
            ),
            None,
        )
        if missing is not None:
            return _TimingCheck("measurement_events", "$.events", missing.source, missing.op_start)
        extra = next(
            event for event in schedule.events if event.operation_index not in expected_indices
        )
        return _TimingCheck("measurement_events", "$.events", extra.source, extra.operation_index)
    ready_times: list[int] = []
    for event_index, (gate_index, measurement) in enumerate(measurements):
        event = schedule.events[event_index]
        group = source_groups[gate_index, None]
        index = group.op_start
        source = SourceLocation(gate_index=gate_index, body_offset=None)
        path = f"$.events[{event_index}]"
        if group.op_stop != index + 1 or schedule.operations[index].kind != "MEASURE":
            return _TimingCheck("measurement_events", path + ".operation_index", source, index)
        op = schedule.operations[index]
        ready = _uint(ends[index] + specs[op.kind, op.qubits].result_latency_ns, path + ".ready_ns")
        expected = (
            ("event_id", f"m{event_index}"),
            ("source", source),
            ("operation_index", index),
            ("qubit", measurement.qubit),
            ("register_name", measurement.target.register.name),
            ("bit_index", measurement.target.index),
            ("end_ns", ends[index]),
            ("ready_ns", ready),
        )
        for field, value in expected:
            if getattr(event, field) != value:
                return _TimingCheck("measurement_events", path + "." + field, source, index)
        ready_times.append(ready)

    # 资源占用推导前先验证全局 start 非递减，包括零时长槽。
    for index in range(1, len(schedule.operations)):
        op = schedule.operations[index]
        if op.start_ns < schedule.operations[index - 1].start_ns:
            return _TimingCheck("serial_time", f"$.operations[{index}].start_ns", op.source, index)

    cursor = 0
    latest: dict[tuple[str, int], int] = {}
    last_end: dict[str, int] = {}
    event_index = 0
    condition_index = 0
    # 变量与前一个赋值的时刻只取重算值，不取自调度。
    written: dict[str, int] = {}
    last_write = 0
    assignment_index = 0
    registers = {register.name: register.size for register in snapshot.cregs}
    order = {name: position for position, name in enumerate(registers)}

    def inputs(expr: ClassicalExpr) -> tuple[list[tuple[str, int]], set[str]]:
        return _referenced_bits(expr, registers, order), _referenced_variables(expr, registers)

    def available(
        bits: list[tuple[str, int]],
        variables: set[str],
        reads: tuple[ConditionRead, ...],
        path: str,
        field: str,
        source: SourceLocation,
    ) -> int | _TimingCheck:
        """返回全部输入可用的最早时刻；先检查比特的绑定，再检查变量。

        ``latest`` 只含已由 ``consume`` 检查过起点的测量。源检查已确认表达式与寄存器相同，
        所以模型保证 ``reads`` 与 ``bits`` 等长。
        """
        ready = 0
        for position, bit in enumerate(bits):
            preceding = latest.get(bit)
            if preceding is None or reads[position].event_id != f"m{preceding}":
                return _TimingCheck(
                    "condition_binding", path + f".reads[{position}].event_id", source
                )
            ready = max(ready, ready_times[preceding])
        for name in variables:
            if name not in written:
                return _TimingCheck("variable_binding", path + field, source)
            ready = max(ready, written[name])
        return ready

    def consume(start: int, stop: int, ready: int = 0) -> _TimingCheck | None:
        nonlocal cursor
        for index in range(start, stop):
            op = schedule.operations[index]
            path = f"$.operations[{index}].start_ns"
            if op.start_ns < ready:
                return _TimingCheck("result_not_ready", path, op.source, index)
            if op.duration_ns:
                if any(op.start_ns < last_end.get(resource, 0) for resource in op.resources):
                    return _TimingCheck("resource_overlap", path, op.source, index)
                for resource in op.resources:
                    last_end[resource] = ends[index]
            if op.start_ns != cursor:
                return _TimingCheck("serial_time", path, op.source, index)
            cursor = _uint(cursor + op.duration_ns, f"$.operations[{index}].end_ns")
        return None

    for gate_index, node in enumerate(snapshot.gates):
        if isinstance(node, Conditional):
            region = schedule.conditions[condition_index]
            path = f"$.conditions[{condition_index}]"
            source = SourceLocation(gate_index=gate_index, body_offset=None)
            bits: list[tuple[str, int]] = []
            variables: set[str] = set()
            if node.predicate is not None:
                bits, variables = inputs(node.predicate)
            elif node.register is not None:
                size = node.register.size
                indices = range(size) if node.bit_index is None else (node.bit_index,)
                bits = [(node.register.name, bit) for bit in indices]
            inputs_ready = available(bits, variables, region.reads, path, ".predicate", source)
            if isinstance(inputs_ready, _TimingCheck):
                return inputs_ready
            if region.start_ns < inputs_ready:
                return _TimingCheck("result_not_ready", path + ".start_ns", source)
            cursor = max(cursor, inputs_ready)
            expected_start = cursor
            issue = consume(region.op_start, region.op_stop, inputs_ready)
            if issue:
                return issue
            if region.start_ns != expected_start:
                return _TimingCheck("condition_slot", path + ".start_ns", source)
            if region.end_ns != cursor:
                return _TimingCheck("condition_slot", path + ".end_ns", source)
            condition_index += 1
        elif isinstance(node, ClassicalAssign):
            assignment = schedule.assignments[assignment_index]
            path = f"$.assignments[{assignment_index}]"
            source = SourceLocation(gate_index=gate_index, body_offset=None)
            bits, variables = inputs(node.expr)
            inputs_ready = available(bits, variables, assignment.reads, path, ".expr", source)
            if isinstance(inputs_ready, _TimingCheck):
                return inputs_ready
            # 赋值不推进游标；全部赋值按源序单调不减。
            last_write = max(cursor, inputs_ready, last_write)
            if assignment.at_ns != last_write:
                return _TimingCheck("assignment_slot", path + ".at_ns", source)
            written[node.target] = last_write
            assignment_index += 1
        else:
            group = source_groups[gate_index, None]
            issue = consume(group.op_start, group.op_stop)
            if issue:
                return issue
            if isinstance(node, Measure):
                latest[node.target.register.name, node.target.index] = event_index
                event_index += 1
    if schedule.end_ns != cursor:
        return _TimingCheck("end_time", "$.end_ns")
    return _TimingCheck(all_results_ready_ns=max([cursor, *ready_times]))
