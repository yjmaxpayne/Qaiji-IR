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


def load_wire(
    data: bytes, layout: ChannelLayout, *, period_ps: Fraction, base_cycle: int = 0
) -> tuple[WireRecord, ...]:
    """按布局解码 QW01 小端字节。返回实发顺序的记录元组。

    period_ps 是每拍的有理皮秒数。base_cycle 是片首绝对拍。
    格式、布局、网格或样本无效时抛出 WireError。
    """
    if type(data) is not bytes:
        raise WireError("Expected bytes.", 0)
    if type(layout) is not ChannelLayout:
        raise WireError("Expected a channel layout.", 8)
    if len(data) < _HEADER.size:
        raise WireError("The header is incomplete.", len(data))
    expected = _HEADER.pack(b"QW01", 0, layout_digest(layout), 0)
    for offset in range(40):
        if data[offset] != expected[offset]:
            raise WireError("The version, flags or layout digest differs.", offset)

    # 已验证的摘要不属于段。若摘要残缺，先按段边界定位截断处。
    intact = sha256(memoryview(data)[:-32]).digest() == data[-32:]
    limit = len(data) - 32 if intact else len(data)
    count = _HEADER.unpack_from(data)[3]
    cursor = _HEADER.size
    if count > (limit - cursor) // _RECORD.size:
        raise WireError("The record count exceeds the available space.", 40)

    # 先检查全部段头和剩余字节。所有段都符合要求后再分配样本。
    clock = _Clock(layout, period_ps, base_cycle)
    entries: list[tuple[WireRecord, int]] = []
    for index in range(count):
        if cursor + _RECORD.size > limit:
            raise WireError("The record header is incomplete.", limit, index)
        row = WireRecord(*_RECORD.unpack_from(data, cursor))
        clock.check(row, index, cursor)
        cursor += _RECORD.size
        size = row.kind * 8 * row.sample_count
        if size > limit - cursor:
            raise WireError("The sample count exceeds the available space.", cursor - 4, index)
        entries.append((row, cursor))
        cursor += size

    if cursor + 32 != len(data):
        raise WireError("The slice length is incorrect.", min(len(data), cursor + 32))
    if not intact:
        raise WireError("The slice digest is incorrect.", cursor)
    return tuple(_read_samples(data, row, start) for row, start in entries)


def _read_samples(data: bytes, row: WireRecord, start: int) -> WireRecord:
    if row.kind == 0:
        return row

    def read(offset: int) -> float:
        value: float = struct.unpack_from("<d", data, offset)[0]
        if not math.isfinite(value):
            raise WireError("Expected a finite float.", offset, row.sequence)
        return value

    if row.kind == 1:
        return row._replace(samples=tuple(read(start + 8 * i) for i in range(row.sample_count)))
    pairs = tuple((read(p), read(p + 8)) for p in range(start, start + 16 * row.sample_count, 16))
    return row._replace(samples=pairs)
