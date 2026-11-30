# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""根据已验证源快照及配套规则展开进行串行排程。"""

from __future__ import annotations

from collections.abc import Sequence

from qaiji.core.classical import ClassicalAssign, Conditional, Measure
from qaiji.core.classical_expr import ClassicalExpr

from .config import ScheduleConfig
from .model import (
    NATIVE_SCHEDULE_SCHEMA_CLASSICAL,
    NATIVE_SCHEDULE_SCHEMA_VERSION,
    ClassicalAssignment,
    ConditionRead,
    ConditionRegion,
    MeasurementEvent,
    NativeOperation,
    NativeScheduleIR,
    RegisterDecl,
    SourceGroup,
    SourceLocation,
    _referenced_bits,
    _referenced_variables,
    _uint,
)
from .rules import _UnscheduledGroup
from .source import _SourceSnapshot


class _SchedulingError(ValueError):
    """产物生成前的语义失败，由后续认证编排包装。"""

    def __init__(
        self,
        code: str,
        path: str,
        source: SourceLocation,
        operation_index: int | None,
        message: str,
    ) -> None:
        self.code, self.path = code, path
        self.source, self.operation_index = source, operation_index
        super().__init__(message)


def _schedule_source(
    snapshot: _SourceSnapshot,
    config: ScheduleConfig,
    groups: tuple[_UnscheduledGroup, ...],
    tracked: tuple[int, ...] = (),
) -> NativeScheduleIR:
    """消费与快照配套的规则展开；条件、经典赋值和测量目标直接来自完整源序。"""
    specs = {(spec.kind, spec.qubits): spec for spec in config.operation_specs}
    couplings = set(config.cz_couplings)
    operations: list[NativeOperation] = []
    scheduled_groups: list[SourceGroup] = []
    events: list[MeasurementEvent] = []
    conditions: list[ConditionRegion] = []
    assignments: list[ClassicalAssignment] = []
    latest: dict[tuple[str, int], MeasurementEvent] = {}
    # 各经典变量最近一次赋值的可用时刻。
    written: dict[str, int] = {}
    registers = tuple(RegisterDecl(name=reg.name, size=reg.size) for reg in snapshot.cregs)
    widths = {register.name: register.size for register in registers}
    order = {name: position for position, name in enumerate(widths)}
    cursor = 0
    group_index = 0

    def emit_group(condition_id: str | None) -> None:
        nonlocal cursor, group_index
        group = groups[group_index]
        group_index += 1
        start = len(operations)
        for slot in group.operations:
            index = len(operations)
            path = f"$.operations[{index}]"
            spec = specs.get((slot.kind, slot.qubits))
            if spec is None:
                raise _SchedulingError(
                    "config_missing",
                    path,
                    group.source,
                    index,
                    "Missing ordered operation specification.",
                )
            if slot.kind == "CZ" and tuple(sorted(slot.qubits)) not in couplings:
                raise _SchedulingError(
                    "coupling_missing",
                    path + ".qubits",
                    group.source,
                    index,
                    "Missing CZ coupling.",
                )
            end = _uint(cursor + spec.duration_ns, path + ".end_ns")
            operations.append(
                NativeOperation(
                    kind=slot.kind,
                    qubits=slot.qubits,
                    params=slot.params,
                    source=group.source,
                    ordinal=slot.ordinal,
                    start_ns=cursor,
                    duration_ns=spec.duration_ns,
                    resources=spec.resources,
                    condition_id=condition_id,
                )
            )
            cursor = end
        scheduled_groups.append(
            SourceGroup(
                source=group.source,
                rule_id=group.rule_id,
                phase_rad=group.phase_rad,
                op_start=start,
                op_stop=len(operations),
            )
        )

    def bind(
        bits: Sequence[tuple[str, int]], path: str, source: SourceLocation
    ) -> tuple[tuple[ConditionRead, ...], int]:
        """把各比特绑定到最近一次在前的测量，并返回这些结果全部可读的时刻。"""
        reads = []
        ready_ns = 0
        for position, (name, bit) in enumerate(bits):
            event = latest.get((name, bit))
            if event is None:
                raise _SchedulingError(
                    "condition_binding",
                    f"{path}.reads[{position}].event_id",
                    source,
                    None,
                    "Condition bit has no preceding measurement."
                    if path.startswith("$.conditions")
                    else "Assignment bit has no preceding measurement.",
                )
            reads.append(ConditionRead(bit_index=bit, event_id=event.event_id))
            ready_ns = max(ready_ns, event.ready_ns)
        return tuple(reads), ready_ns

    def bind_expression(
        expr: ClassicalExpr, path: str, field: str, source: SourceLocation
    ) -> tuple[tuple[ConditionRead, ...], int]:
        """绑定表达式的全部引用，先比特后变量，并返回这些值全部可读的时刻。"""
        reads, ready_ns = bind(_referenced_bits(expr, widths, order), path, source)
        for name in _referenced_variables(expr, widths):
            if name not in written:
                raise _SchedulingError(
                    "variable_binding",
                    f"{path}.{field}",
                    source,
                    None,
                    "Classical variable has no preceding assignment.",
                )
            ready_ns = max(ready_ns, written[name])
        return reads, ready_ns

    for gate_index, node in enumerate(snapshot.gates):
        if isinstance(node, ClassicalAssign):
            reads, ready_ns = bind_expression(
                node.expr,
                f"$.assignments[{len(assignments)}]",
                "expr",
                SourceLocation(gate_index=gate_index, body_offset=None),
            )
            # 可用时刻按源序不减，所以后一个赋值不会先于前一个赋值生效。赋值不推进量子游标。
            previous_ns = assignments[-1].at_ns if assignments else 0
            at_ns = max(cursor, ready_ns, previous_ns)
            written[node.target] = at_ns
            assignments.append(
                ClassicalAssignment(
                    gate_index=gate_index,
                    target=node.target,
                    expr=node.expr,
                    reads=reads,
                    at_ns=at_ns,
                )
            )
        elif isinstance(node, Conditional):
            source = SourceLocation(gate_index=gate_index, body_offset=None)
            path = f"$.conditions[{len(conditions)}]"
            register = node.register
            if register is None:
                # 快照中的条件只有一种形式，没有寄存器时必有谓词。
                assert node.predicate is not None
                reads, ready_ns = bind_expression(node.predicate, path, "predicate", source)
            else:
                bits = range(register.size) if node.bit_index is None else (node.bit_index,)
                reads, ready_ns = bind([(register.name, bit) for bit in bits], path, source)
            cursor = max(cursor, ready_ns)
            start_ns, op_start = cursor, len(operations)
            condition_id = f"c{gate_index}"
            for _ in node.body:
                emit_group(condition_id)
            conditions.append(
                ConditionRegion(
                    condition_id=condition_id,
                    gate_index=gate_index,
                    register_name=None if register is None else register.name,
                    width=None if register is None else register.size,
                    value=node.value,
                    bit_index=node.bit_index,
                    predicate=node.predicate,
                    reads=reads,
                    op_start=op_start,
                    op_stop=len(operations),
                    start_ns=start_ns,
                    end_ns=cursor,
                )
            )
        else:
            emit_group(None)
            if isinstance(node, Measure):
                index = len(operations) - 1
                spec = specs[("MEASURE", (node.qubit,))]
                ready = _uint(cursor + spec.result_latency_ns, f"$.events[{len(events)}].ready_ns")
                event = MeasurementEvent(
                    event_id=f"m{len(events)}",
                    source=operations[index].source,
                    operation_index=index,
                    qubit=node.qubit,
                    register_name=node.target.register.name,
                    bit_index=node.target.index,
                    end_ns=cursor,
                    ready_ns=ready,
                )
                events.append(event)
                latest[node.target.register.name, node.target.index] = event
    # 赋值的目标都须声明，所以有赋值时 `cvars` 必不为空。
    classical = tracked or snapshot.cvars or any(c.predicate is not None for c in conditions)
    return NativeScheduleIR(
        schema_version=(
            NATIVE_SCHEDULE_SCHEMA_CLASSICAL if classical else NATIVE_SCHEDULE_SCHEMA_VERSION
        ),
        source_kernel_ref=snapshot.source_kernel_ref,
        num_qubits=snapshot.num_qubits,
        registers=registers,
        operations=tuple(operations),
        groups=tuple(scheduled_groups),
        events=tuple(events),
        conditions=tuple(conditions),
        end_ns=cursor,
        tracked_qubits=tracked,
        classical_vars=snapshot.cvars,
        assignments=tuple(assignments),
    )
