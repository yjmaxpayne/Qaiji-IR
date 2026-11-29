# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""Convenient authenticated native lowering."""

from typing import Literal

from qaiji.core.circuit import Circuit

from .config import ScheduleConfig
from .diagnostics import CheckResult, NativeValidationError, NativeValidationReport
from .model import NativeScheduleIR, _copy, _fail
from .rules import _expand_source, _tracked_qubits
from .scheduler import _schedule_source, _SchedulingError
from .source import _capture_source
from .validation import _result, _validate_snapshot


def lower_to_native(
    circuit: Circuit,
    config: ScheduleConfig,
    *,
    conditional_frame: Literal["physical", "tracked"] = "physical",
) -> NativeScheduleIR:
    """从同一份电路快照生成原生调度，并独立认证其内容。

    Args:
        circuit: 源电路。
        config: 排程配置。
        conditional_frame: 条件体非零净帧的形式。`"physical"` 在条件体内用 RX90 补偿净帧。
            `"tracked"` 保留这些比特的 RZ 与 Z，并把比特列入 `tracked_qubits`；它们的帧须在
            运行时累加，RX90(φ) 须以 φ − F 播放。没有非零条件净帧时，两种形式的输出相同。

    Returns:
        通过认证的原生调度。

    Raises:
        NativeInputError: 输入不符合要求，或 `conditional_frame` 取值未知。
        NativeValidationError: 排程或认证失败。
    """
    if conditional_frame not in ("physical", "tracked"):
        _fail("enum", "$.conditional_frame", "Unknown conditional frame form.")
    snapshot = _capture_source(circuit)
    configuration = _copy(config, ScheduleConfig, "$")
    tracked = _tracked_qubits(snapshot) if conditional_frame == "tracked" else ()
    groups = _expand_source(snapshot, tracked)
    try:
        schedule = _schedule_source(snapshot, configuration, groups, tracked)
    except _SchedulingError as error:
        pending = CheckResult(status="not_run", issues=())
        report = NativeValidationReport(
            source=_result(),
            rules=pending,
            hp=pending,
            schedule=_result(error.code, error.path, error.source, error.operation_index),
            groups=(),
            all_results_ready_ns=None,
        )
        raise NativeValidationError(report) from error
    report = _validate_snapshot(snapshot, schedule, configuration)
    if not report.valid:
        raise NativeValidationError(report)
    return schedule
