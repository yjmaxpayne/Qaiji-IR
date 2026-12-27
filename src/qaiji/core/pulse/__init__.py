# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""L1 脉冲层：不可修改的帧、端口与绝对时间指令，帧相位函数，严格编解码与内容身份。

包根 ``qaiji`` 与 ``qaiji.core`` 不导出本包。
公开入口只导入本包的公开模块。这些模块直接使用标准库、
``qaiji.exceptions``、``qaiji.core._codec``、``qaiji.core.classical_expr``
和 ``qaiji.core.native`` 及其 ``model`` 模块。

私有模块 ``_frames`` 在执行时从 ``qaiji.core.program.call`` 和
``qaiji.core.program.cfg`` 导入类型。
它还从 ``qaiji.core.program.flow`` 导入位条件解析函数。
私有模块 ``_external`` 只在类型检查时从 ``qaiji.core.program.call`` 导入 ``BoundCall``。
"""

from .check import FieldSpec, check_field_widths, check_pulse_program
from .codec import dump_pulse_program, load_pulse_program, native_schedule_ref, pulse_program_id
from .errors import PulseContractError, PulseDiagnostic
from .model import (
    PULSE_SCHEMA,
    Acquire,
    Assign,
    ClassicalSection,
    DynamicParam,
    Envelope,
    Frame,
    Play,
    Port,
    PulseProgramIR,
    ReadFproc,
    ShiftPhase,
)
from .phase import PHASE_ATOL, carrier_phase, frame_phase, phases_equal
from .resources import (
    PORT_RESOURCES_SCHEMA,
    PortResourceEntry,
    PortResourceMap,
    check_port_resources,
    dump_port_resources,
    load_port_resources,
    port_resources_id,
)

__all__ = [
    "PHASE_ATOL",
    "PORT_RESOURCES_SCHEMA",
    "PULSE_SCHEMA",
    "Acquire",
    "Assign",
    "ClassicalSection",
    "DynamicParam",
    "Envelope",
    "FieldSpec",
    "Frame",
    "Play",
    "Port",
    "PortResourceEntry",
    "PortResourceMap",
    "PulseContractError",
    "PulseDiagnostic",
    "PulseProgramIR",
    "ReadFproc",
    "ShiftPhase",
    "carrier_phase",
    "check_field_widths",
    "check_port_resources",
    "check_pulse_program",
    "dump_port_resources",
    "dump_pulse_program",
    "frame_phase",
    "load_port_resources",
    "load_pulse_program",
    "native_schedule_ref",
    "phases_equal",
    "port_resources_id",
    "pulse_program_id",
]
