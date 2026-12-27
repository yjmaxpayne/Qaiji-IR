# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""保留外部调用的调度依赖与读取元数据。"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from qaiji.core.classical_expr import BitType, FixedType, FprocRegister
from qaiji.core.pulse.model import ReadFproc, _int

if TYPE_CHECKING:
    from qaiji.core.program.call import BoundCall


class CallDependency(NamedTuple):
    """将 L2 操作下标与原图中的静态调用点关联。"""

    source: int
    bound: BoundCall


class ExternalRead(NamedTuple):
    """将调用依赖和声明信息与 L1 读取一起传递。"""

    dependency: CallDependency
    operation: ReadFproc
    latency_bound_ns: int
    result_type: BitType | FixedType
    target: str


def external_read(bound: BoundCall, *, source: int, at_ns: int) -> ExternalRead:
    """将已绑定的调用点关联到读取操作。

    Args:
        bound: 静态调用点及其函数声明。
        source: L2 操作下标。
        at_ns: L1 读取时刻，单位为纳秒。

    Returns:
        调用依赖、读取操作和结果元数据。
    """
    _int(source, "/source", 0)
    operation = ReadFproc(
        at_ns=at_ns,
        dest=bound.call.result,
        fproc=FprocRegister("extern", bound.key),
        source=source,
    )
    return ExternalRead(
        dependency=CallDependency(source, bound),
        operation=operation,
        latency_bound_ns=bound.call.latency_bound_ns,
        result_type=bound.function.result_type,
        target=bound.call.result,
    )
