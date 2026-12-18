# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""通用波形切片。"""

from __future__ import annotations

import math
import struct
from fractions import Fraction
from hashlib import sha256
from typing import NamedTuple

from qaiji.core.waveform.errors import WaveformContractError, WaveformDiagnostic
from qaiji.core.waveform.layout import ChannelLayout, layout_digest


class WireError(WaveformContractError):
    """记录从零开始的字节偏移和段号。片头错误没有段号。"""

    def __init__(self, message: str, offset: int, record: int | None = None) -> None:
        self.offset = offset
        self.record = record
        diagnostic = WaveformDiagnostic(
            category="INVALID_WAVEFORM",
            code="wire_invalid",
            path="" if record is None else f"/{record}",
            message=f"{message} Offset={offset}, record={record}.",
        )
        super().__init__(diagnostics=(diagnostic,))


class WireRecord(NamedTuple):
    """按实发顺序保存一段。空闲段不带样本。"""

    sequence: int
    channel: int
    kind: int
    cycle: int
    sample_count: int
    samples: tuple[float, ...] | tuple[tuple[float, float], ...] = ()


_HEADER = struct.Struct("<4sI32sI")
_RECORD = struct.Struct("<QIBQI")


def dump_wire(
    layout: ChannelLayout,
    records: tuple[WireRecord, ...],
    *,
    period_ps: Fraction,
    base_cycle: int = 0,
) -> bytes:
    """按布局和实发顺序将记录元组写为 QW01 小端字节。

    period_ps 是每拍的有理皮秒数。base_cycle 是片首绝对拍。
    周期相对片首。空闲、实数和 IQ 段的类型分别为 0、1 和 2。
    实数段用浮点元组。IQ 段用浮点数对的元组。样本无量纲。
    输入、网格或顺序无效时抛出 WireError。
    """
    if type(layout) is not ChannelLayout:
        raise WireError("Expected a channel layout.", 8)
    if type(records) is not tuple or len(records) >= 2**32:
        raise WireError("Expected a tuple with fewer than 2**32 records.", 40)
    clock = _Clock(layout, period_ps, base_cycle)
    data = bytearray(_HEADER.pack(b"QW01", 0, layout_digest(layout), len(records)))
    for index, row in enumerate(records):
        clock.check(row, index, len(data))
        data.extend(_RECORD.pack(*row[:5]))
        _append_payload(data, row)
    data.extend(sha256(data).digest())
    return bytes(data)


class _Clock:
    """用整样本位置检查每个通道的区间。"""

    def __init__(self, layout: ChannelLayout, period: Fraction, base: int) -> None:
        if type(period) is not Fraction or period <= 0:
            raise WireError("Expected a positive rational period in ps.", 0)
        if type(base) is not int or base < 0:
            raise WireError("Expected a nonnegative integer for the first cycle.", 0)
        self.layout = layout
        self.period = period
        self.base = base
        self.previous = (-1, -1)
        self.ends: dict[int, int] = {}

    def check(self, row: WireRecord, index: int, offset: int) -> None:
        """检查段头和网格。记录下一段最早可用的位置。"""
        if type(row) is not WireRecord:
            raise WireError("Expected a wire record.", offset, index)
        seq, channel, kind, cycle, count, _ = row
        if type(seq) is not int or seq != index:
            raise WireError("The sequence number differs from the record index.", offset, index)
        if type(channel) is not int or not 0 <= channel < len(self.layout.rows):
            raise WireError("The channel is outside the layout.", offset + 8, index)
        if type(kind) is not int or kind not in (0, 1, 2):
            raise WireError("Expected type 0, 1 or 2.", offset + 12, index)
        if type(cycle) is not int or not 0 <= cycle < 2**64:
            raise WireError("Expected a u64 cycle.", offset + 13, index)
        if type(count) is not int or not 0 < count < 2**32:
            raise WireError("Expected a positive u32 sample count.", offset + 21, index)
        self._place(row, offset + 13)

    def _place(self, row: WireRecord, offset: int) -> None:
        key = row.cycle, row.channel
        if key < self.previous:
            raise WireError("Records must follow cycle and channel order.", offset, row.sequence)
        grid = self.layout.rows[row.channel]
        start = ((self.base + row.cycle) * self.period - grid.origin_ps) * grid.hz / 10**12
        if start.denominator != 1:
            raise WireError("The start time is outside the sample grid.", offset, row.sequence)
        if row.channel in self.ends and start < self.ends[row.channel]:
            raise WireError("Records on the same channel overlap.", offset, row.sequence)
        self.ends[row.channel] = start.numerator + row.sample_count
        self.previous = key


def _append_payload(data: bytearray, row: WireRecord) -> None:
    samples = row.samples
    if type(samples) is not tuple:
        raise WireError("Expected a tuple of samples.", len(data), row.sequence)
    if row.kind == 0:
        if samples:
            raise WireError("An idle record cannot contain samples.", len(data), row.sequence)
        return
    if len(samples) != row.sample_count:
        raise WireError(
            "The sample count differs from the payload length.", len(data) - 4, row.sequence
        )
    for value in samples:
        if row.kind == 1:
            _append_float(data, value, row.sequence)
        else:
            if type(value) is not tuple or len(value) != 2:
                raise WireError("Expected an I/Q pair.", len(data), row.sequence)
            _append_float(data, value[0], row.sequence)
            _append_float(data, value[1], row.sequence)


def _append_float(data: bytearray, value: object, index: int) -> None:
    if type(value) is not float or not math.isfinite(value):
        raise WireError("Expected a finite float.", len(data), index)
    data.extend(struct.pack("<d", value))
