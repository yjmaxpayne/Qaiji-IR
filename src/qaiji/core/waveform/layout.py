# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""独立输出通道布局。QL1 保留通道顺序和每行的端口顺序。"""

from __future__ import annotations

import cmath
import json
from dataclasses import dataclass
from hashlib import sha256
from typing import NamedTuple

from qaiji.core._codec import canonical_json
from qaiji.core.waveform.errors import WaveformContractError, WaveformDiagnostic


class LayoutError(WaveformContractError):
    """用行号和端口号定位布局错误。无法定位的字段为 None。"""

    def __init__(self, message: str, row: int | None = None, port: int | None = None) -> None:
        self.row = row
        self.port = port
        diagnostic = WaveformDiagnostic(
            category="INVALID_WAVEFORM",
            code="layout_invalid",
            path="" if row is None else f"/1/{row}",
            message=f"{message} Row={row}, port={port}.",
        )
        super().__init__(diagnostics=(diagnostic,))


class LayoutRow(NamedTuple):
    """记录输出方向、采样率、时基、混合规则和有序端口。"""

    channel: int
    direction: int
    hz: int
    origin_ps: int
    mix: int
    ports: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class ChannelLayout:
    """按通道号保存不可变的布局行。行或端口不合法时抛出 LayoutError。"""

    rows: tuple[LayoutRow, ...]

    def __post_init__(self) -> None:
        if type(self.rows) is not tuple:
            raise LayoutError("Expected a tuple of rows.")
        owners: dict[int, int] = {}
        for index, row in enumerate(self.rows):
            _check_row(index, row)
            for port in row.ports:
                if type(port) is not int:
                    raise LayoutError("Expected an integer port.", index)
                if not 0 <= port < 2**32:
                    raise LayoutError("Expected a u32 port.", index, port)
                if port in owners:
                    raise LayoutError("Duplicate port.", index, port)
                owners[port] = index
        # 端口号互异且非负。用端口数检查连续性，避免按输入的最大编号分配空间。
        for port, index in owners.items():
            if port >= len(owners):
                raise LayoutError("Port numbers must start at zero and have no gaps.", index, port)


def _check_row(index: int, row: LayoutRow) -> None:
    if type(row) is not LayoutRow:
        raise LayoutError("Expected a layout row.", index)
    if type(row.ports) is not tuple or not row.ports:
        raise LayoutError("Expected a nonempty tuple of ports.", index)
    first = row.ports[0] if type(row.ports[0]) is int else None
    if any(type(field) is not int for field in row[:-1]):
        raise LayoutError("Expected integer fields.", index, first)
    if not 0 <= row.channel < 2**32:
        raise LayoutError("Expected a u32 channel.", index, first)
    if row.channel != index:
        raise LayoutError("Channel number must match the row index.", index, first)
    if row.direction != 1:
        raise LayoutError("Expected output direction 1.", index, first)
    if not 0 < row.hz < 2**64:
        raise LayoutError("Expected a positive u64 sample rate.", index, first)
    if not -(2**63) <= row.origin_ps < 2**63:
        raise LayoutError("Expected a signed 64-bit time origin.", index, first)
    if row.mix != int(len(row.ports) > 1):
        raise LayoutError("Use mix 0 for one port and 1 for multiple ports.", index, first)


def dump_layout(layout: ChannelLayout) -> bytes:
    """把独立布局编码为规范 QL1 字节。参数类型错误时抛出 LayoutError。"""
    if type(layout) is not ChannelLayout:
        raise LayoutError("Expected a channel layout.")
    return canonical_json(["QL1", layout.rows])


def layout_digest(layout: ChannelLayout) -> bytes:
    """返回全部规范字节的 32 字节 SHA-256 摘要。参数类型错误时抛出 LayoutError。"""
    return sha256(dump_layout(layout)).digest()


def load_layout(data: bytes) -> ChannelLayout:
    """读取规范 QL1 字节。格式或布局不合法时抛出 LayoutError。"""
    if type(data) is not bytes:
        raise LayoutError("Expected layout bytes.")
    # 旧解析器只收有符号 64 位整数。QL1 的采样率占无符号 64 位。
    try:
        value = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError) as exc:
        raise LayoutError("Invalid JSON document.") from exc
    if not isinstance(value, list) or len(value) != 2 or value[0] != "QL1":
        raise LayoutError("Expected a QL1 document.")
    if not isinstance(value[1], list):
        raise LayoutError("Expected a row array.")
    rows = []
    for index, fields in enumerate(value[1]):
        if not isinstance(fields, list) or len(fields) != 6:
            raise LayoutError("Expected six fields.", index)
        if not isinstance(fields[5], list):
            raise LayoutError("Expected a port array.", index)
        rows.append(
            LayoutRow(fields[0], fields[1], fields[2], fields[3], fields[4], tuple(fields[5]))
        )
    layout = ChannelLayout(tuple(rows))
    if canonical_json(value) != data:
        raise LayoutError("Expected canonical QL1 bytes.")
    return layout


class PortGrid(NamedTuple):
    """由端口表声明端口号、整数采样率和皮秒时基。"""

    port: int
    hz: int
    origin_ps: int


type _Samples = tuple[float | complex, ...]


@dataclass(frozen=True, slots=True)
class LayoutBinding:
    """按端口号绑定实际声明和布局。声明与布局不符时抛出 LayoutError。

    调用者提供端口表和变换的原始 SHA-256 摘要。本类只检查摘要的格式。
    """

    layout: ChannelLayout
    grids: tuple[PortGrid, ...]
    port_table_sha256: bytes
    transform_sha256: bytes

    def __post_init__(self) -> None:
        if type(self.layout) is not ChannelLayout:
            raise LayoutError("Expected a channel layout.")
        if type(self.grids) is not tuple:
            raise LayoutError("Expected a tuple of port grids.")
        for digest in (self.port_table_sha256, self.transform_sha256):
            if type(digest) is not bytes or len(digest) != 32:
                raise LayoutError("Expected a SHA-256 digest in 32 bytes.")
        count = 0
        for row in self.layout.rows:
            for port in row.ports:
                if port >= len(self.grids):
                    raise LayoutError("The port has no grid.", row.channel, port)
                _check_grid(row, port, self.grids[port])
                count += 1
        if len(self.grids) > count:
            raise LayoutError("The layout omits a declared port.", None, count)

    @property
    def identity(self) -> tuple[bytes, bytes, bytes]:
        """依次返回布局、端口表和变换的摘要。"""
        return layout_digest(self.layout), self.port_table_sha256, self.transform_sha256

    def mix(self, samples: tuple[_Samples, ...]) -> tuple[_Samples, ...]:
        """按端口号接收样本元组。按通道号返回样本元组。

        同一通道的各端口须显式补齐空闲。实数或复数样本须同型且有限。
        样本无效或求和溢出时抛出 LayoutError。
        """
        if type(samples) is not tuple:
            raise LayoutError("Expected a tuple of samples by port.")
        if len(samples) > len(self.grids):
            raise LayoutError("An undeclared port has samples.", None, len(self.grids))
        return tuple(_mix_row(row, samples) for row in self.layout.rows)


def _check_grid(row: LayoutRow, port: int, grid: PortGrid) -> None:
    if type(grid) is not PortGrid:
        raise LayoutError("Expected a port grid.", row.channel, port)
    index, hz, origin = grid
    if type(index) is not int or index != port:
        raise LayoutError("The port number differs from its index.", row.channel, port)
    # 正整数频率相等时，有理周期相等。不转成浮点数。
    if type(hz) is not int or hz != row.hz:
        raise LayoutError("The sample rates differ.", row.channel, port)
    if type(origin) is not int or origin != row.origin_ps:
        raise LayoutError("The time origins differ.", row.channel, port)


def _mix_row(row: LayoutRow, samples: tuple[_Samples, ...]) -> _Samples:
    streams: list[_Samples] = []
    for port in row.ports:
        if port >= len(samples):
            raise LayoutError("The port has no samples.", row.channel, port)
        stream = samples[port]
        if type(stream) is not tuple:
            raise LayoutError("Expected a tuple of samples.", row.channel, port)
        if streams and len(stream) != len(streams[0]):
            raise LayoutError("The sample counts differ.", row.channel, port)
        streams.append(stream)
    if not streams[0]:
        return ()
    kind = type(streams[0][0])
    output = []
    for values in zip(*streams, strict=False):
        total: float | complex = 0j if kind is complex else 0.0
        for port, value in zip(row.ports, values, strict=True):
            if type(value) is not float and type(value) is not complex:
                raise LayoutError("Expected a float or complex sample.", row.channel, port)
            if type(value) is not kind:
                raise LayoutError("The sample types differ.", row.channel, port)
            total = total + value if row.mix else value
            if not cmath.isfinite(total):
                raise LayoutError("The sample or sum is not finite.", row.channel, port)
        output.append(total)
    return tuple(output)
