# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""将当前调用的返回值用于追踪帧或条件分支。"""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

from qaiji.core.classical_expr import BitType, FixedType
from qaiji.core.program.call import CallResult, FunctionSpec
from qaiji.core.program.cfg import Edge, GraphError
from qaiji.core.program.flow import _branch_predicate
from qaiji.core.pulse.model import ClassicalSection, Play, ShiftPhase

type PhaseTables = Mapping[FunctionSpec, tuple[int, ...]]


_PERIOD = 1 << 17


def _word(value: int) -> int:
    if type(value) is not int or not 0 <= value < _PERIOD:
        raise GraphError("result_range", "phase_word", (0, _PERIOD - 1), value)
    return value


def phase_word(result: CallResult, tables: PhaseTables) -> int:
    """将已消费的定点转数或位结果转换为 17 位相位字。

    Args:
        result: 本轮调用返回的整数存储码。
        tables: 各位型函数声明对应的两项相位字。按位值 0、1 排列。

    Raises:
        GraphError: 位表缺项、多项或含有非法相位字。
    """
    function = result.request.bound.function
    kind = function.result_type
    if isinstance(kind, FixedType):
        scaled = Fraction(result.value * _PERIOD, 1 << kind.frac_bits)
        return round(scaled) % _PERIOD
    words = tables.get(function, ())
    if len(words) != 2:
        raise GraphError("result_range", "phase_table", 2, len(words))
    return tuple(_word(word) for word in words)[result.value]


class FrameState:
    """按执行顺序维护各追踪帧的相位字。静态相位单独计算。"""

    def __init__(self, section: ClassicalSection, tables: PhaseTables) -> None:
        self._words = {frame: 0 for frame, _ in section.tracked_frames}
        self._tables = dict(tables)

    def _read(self, frame: str) -> int:
        if frame not in self._words:
            raise GraphError("undefined_value", "frame", tuple(self._words), frame)
        return self._words[frame]

    def overwrite(self, frame: str, value: int) -> None:
        """用指定的相位字覆盖追踪帧。帧未知或相位字非法时抛出 GraphError。"""
        self._read(frame)
        self._words[frame] = _word(value)

    def reset(self, frame: str) -> None:
        """将指定帧的相位字复位为零。帧未知时抛出 GraphError。"""
        self.overwrite(frame, 0)

    def shift(self, operation: ShiftPhase, result: CallResult) -> int:
        """将本轮修正累加到指定帧。返回本轮的相位增量。

        Raises:
            GraphError: 结果目标与增量变量不同、位表非法或帧未知。
        """
        target = result.request.bound.call.result
        if operation.delta_var != target:
            raise GraphError("extern_argument", "delta_var", target, operation.delta_var)
        delta = phase_word(result, self._tables)
        frame = operation.frame
        self._words[frame] = (self._read(frame) + delta) % _PERIOD
        return delta

    def play(self, operation: Play) -> int:
        """返回本次播放继承的相位字。帧未知时抛出 GraphError。"""
        return self._read(operation.frame)


def result_edge(result: CallResult, edges: tuple[Edge, ...], condition: object) -> Edge:
    """返回调用所在块按本轮返回位选中的原边。

    Args:
        result: 当前分支条件引用的调用结果。
        edges: 原图中的分支边。
        condition: 调用所在块的原始分支条件。

    Raises:
        GraphError: 条件无效、条件未引用本次位结果或原图缺少目标边。
    """
    bound = result.request.bound
    kind = bound.function.result_type
    if not isinstance(kind, BitType):
        raise GraphError("merge_type", "condition", BitType(), kind)
    target = bound.call.result
    key, bit = _branch_predicate(condition, "condition", (target,))
    if key != target:
        raise GraphError("extern_argument", "condition", target, key)
    label = int(result.value == bit)
    source = bound.position[0]
    for edge in edges:
        if edge.source == source and edge.label == label:
            return edge
    raise GraphError("undefined_value", "edge", (source, label), edges)
