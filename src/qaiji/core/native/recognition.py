# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""以独立游标产生式认证实际原生槽，不依赖生成或排程实现。"""

from __future__ import annotations

import math
from dataclasses import dataclass

from qaiji.core.circuit import Gate
from qaiji.core.classical import Measure

from .model import NativeOperation, SourceGroup, SourceLocation


@dataclass(frozen=True, slots=True, kw_only=True)
class _RuleCheck:
    """规则首因；操作索引相对于完整产物，非组内切片。"""

    code: str | None = None
    operation_index: int | None = None
    expected_phase_rad: float | None = None


def _recognize_group(
    node: Gate | Measure,
    source: SourceLocation,
    group: SourceGroup,
    operations: tuple[NativeOperation, ...],
    tracked: tuple[int, ...] = (),
) -> _RuleCheck:
    """检查单组切片；调用方负责源组对应关系及完整产物分组。

    `tracked` 是追踪条件帧的比特。条件体中，这些比特按无条件产生式消费。
    """
    name = "MEASURE" if isinstance(node, Measure) else node.gate_type.value
    if group.rule_id != "cz.v1." + name:
        return _RuleCheck(code="rule_id")
    if group.source != source or group.op_stop - group.op_start != len(operations):
        return _RuleCheck(code="rule_instance")
    conditional = source.body_offset is not None
    cursor = _Cursor(operations, source, tracked)
    if isinstance(node, Measure):
        cursor.slot("MEASURE", (node.qubit,))
        phase = 0.0
    else:
        if conditional:
            cursor.frames = {}
        cursor.gate(name, node.qubits, tuple(float(x) for x in node.params))
        cursor.close(node.qubits)
        phase = _phase_expected(node, conditional and node.qubits[0] not in tracked)
    if cursor.failure is not None:
        return _RuleCheck(code="rule_instance", operation_index=group.op_start + cursor.failure)
    if cursor.index != len(operations):
        return _RuleCheck(code="rule_instance", operation_index=group.op_start + cursor.index)
    if group.phase_rad.hex() != phase.hex():
        return _RuleCheck(code="rule_phase", expected_phase_rad=phase)
    return _RuleCheck(expected_phase_rad=phase)


def _net_frame_qubits(node: Gate, source: SourceLocation) -> frozenset[int]:
    """按产生式累加条件体门的帧，返回净帧非零的比特。只读源门，不读产物操作。"""
    cursor = _Cursor((), source)
    frames = cursor.frames = {}
    cursor.gate(node.gate_type.value, node.qubits, tuple(float(x) for x in node.params))
    return frozenset(q for q, frame in frames.items() if frame != 0.0)


class _Cursor:
    """直接消费实际槽。只保存首个不符位置，不构造期望操作流。

    `frames` 为 None 时按无条件产生式消费。条件体中它记录每个比特的帧：产生式的 RZ 与 Z
    只累加帧，不消费槽。有帧比特上的 RX90 先按帧平移相位，再消费。`tracked` 中的比特例外：
    它们的帧在运行时累加，RX90 的相位也在运行时减去该帧，所以槽保持产生式原值，没有尾部。
    """

    def __init__(
        self,
        operations: tuple[NativeOperation, ...],
        source: SourceLocation,
        tracked: tuple[int, ...] = (),
    ) -> None:
        self.operations = operations
        self.source = source
        self.tracked = tracked
        self.index = 0
        self.failure: int | None = None
        self.frames: dict[int, float] | None = None

    def slot(self, kind: str, qubits: tuple[int, ...], *params: float) -> None:
        """消费一个产生式槽。条件体中先按帧改写未追踪比特的槽，再检查。"""
        frames = self.frames
        if frames is not None and qubits[0] not in self.tracked:
            q = qubits[0]
            if kind == "Z":
                frames[q] = frames.get(q, 0.0) + math.pi
                return
            if kind == "RZ":
                frames[q] = frames.get(q, 0.0) + params[0]
                return
            if kind == "RX90" and q in frames:
                params = (math.remainder(params[0] - frames[q], math.tau),)
        self._take(kind, qubits, params)

    def close(self, qubits: tuple[int, ...]) -> None:
        """条件体：消费净帧非零比特的尾部。没有消费任何槽时，消费 RZ(+0.0)。"""
        if self.frames is None:
            return
        for q in qubits:
            frame = self.frames.get(q)
            if frame is None or frame == 0.0:
                continue
            half = math.remainder(0.5 * frame, math.tau)
            for phase in (math.pi, math.pi, half, half):
                self._take("RX90", (q,), (phase,))
        if self.index == 0:
            self._take("RZ", (qubits[0],), (0.0,))

    def _take(self, kind: str, qubits: tuple[int, ...], params: tuple[float, ...]) -> None:
        """逐槽核对精确字段，包括浮点负零。"""
        i = self.index
        self.index += 1
        if self.failure is not None:
            return
        if i >= len(self.operations):
            self.failure = i
            return
        op = self.operations[i]
        if (
            op.kind != kind
            or op.qubits != qubits
            or op.source != self.source
            or op.ordinal != i
            or tuple(p.hex() for p in op.params) != tuple(p.hex() for p in params)
        ):
            self.failure = i

    def h(self, q: int) -> None:
        """消费目标比特上的三槽 H 产生式。"""
        self.slot("RZ", (q,), math.pi / 2)
        self.slot("RX90", (q,), 0.0)
        self.slot("RZ", (q,), math.pi / 2)

    def cx(self, a: int, b: int) -> None:
        """保留控制、目标的源顺序。"""
        self.h(b)
        self.slot("CZ", (a, b))
        self.h(b)

    def zz(self, a: int, b: int, angle: float) -> None:
        """消费交换族中的 ZZ 产生式。"""
        self.cx(a, b)
        self.slot("RZ", (b,), angle)
        self.cx(a, b)

    def gate(self, name: str, qubits: tuple[int, ...], params: tuple[float, ...]) -> None:
        """手写封闭产生式；不调用展开器或共享模板。"""
        a = qubits[0]
        if name in {"I", "Z", "RZ", "RX90", "CZ"}:
            self.slot(name, qubits, *params)
        elif name in {"X", "Y", "RX180"}:
            axis = {"X": 0.0, "Y": math.pi / 2}.get(name, params[0] if params else 0.0)
            self.slot("RX90", (a,), axis)
            self.slot("RX90", (a,), axis)
        elif name == "H":
            self.h(a)
        elif name in {"S", "T"}:
            self.slot("RZ", (a,), math.pi / (2 if name == "S" else 4))
        elif name in {"RX", "RY"}:
            theta = params[0]
            if theta == 0.0:
                self.slot("RZ", (a,), theta)
            elif abs(theta) == math.pi / 2:
                # RX(±π/2) 的轴为 0 或 π。RY(±π/2) 的轴就是 ±π/2。
                self.slot("RX90", (a,), theta if name == "RY" else 0.0 if theta > 0 else math.pi)
            else:
                self.slot("RX90", (a,), -math.pi / 2 if name == "RX" else 0.0)
                self.slot("RZ", (a,), theta)
                self.slot("RX90", (a,), math.pi / 2 if name == "RX" else math.pi)
        elif name == "U3":
            theta, phi, lam = params
            if lam != 0.0:
                self.slot("RZ", (a,), lam)
            if abs(theta) == math.pi / 2:
                self.slot("RX90", (a,), theta)
            elif theta != 0.0:
                self.slot("RX90", (a,), 0.0)
                self.slot("RZ", (a,), theta)
                self.slot("RX90", (a,), math.pi)
            if phi != 0.0:
                self.slot("RZ", (a,), phi)
            if theta == 0.0 and lam == 0.0 and phi == 0.0:
                self.slot("RZ", (a,), lam)
        elif name in {"CX", "CNOT"}:
            self.cx(a, qubits[1])
        elif name == "SWAP":
            self.cx(a, qubits[1])
            self.cx(qubits[1], a)
            self.cx(a, qubits[1])
        elif name in {"ISWAP", "SQISWAP"}:
            b = qubits[1]
            angle = -math.pi / (2 if name == "ISWAP" else 4)
            self.h(a)
            self.h(b)
            self.zz(a, b, angle)
            self.h(a)
            self.h(b)
            self.slot("RX90", (a,), math.pi)
            self.slot("RX90", (b,), math.pi)
            self.zz(a, b, angle)
            self.slot("RX90", (a,), 0.0)
            self.slot("RX90", (b,), 0.0)
        else:
            raise ValueError("Unknown source gate kind.")


def _phase_expected(node: Gate, compensated: bool) -> float:
    """单独固定相位表达式，不沿产生式累计或取模。条件体中以 RX90 补偿的 Z 相位为 −π/2。"""
    name = node.gate_type.value
    if compensated and name == "Z":
        return -math.pi / 2
    if name == "U3":
        _, phi, lam = (float(x) for x in node.params)
        return -(phi / 2 + lam / 2)
    return {
        "I": 0.0,
        "Z": 0.0,
        "RZ": 0.0,
        "RX90": 0.0,
        "CZ": 0.0,
        "X": -math.pi / 2,
        "Y": -math.pi / 2,
        "H": -math.pi / 2,
        "S": -math.pi / 4,
        "T": -math.pi / 8,
        "RX": 0.0,
        "RY": 0.0,
        "RX180": 0.0,
        "CX": -math.pi,
        "CNOT": -math.pi,
        "SWAP": -3 * math.pi,
        "ISWAP": -6 * math.pi,
        "SQISWAP": -6 * math.pi,
    }[name]
