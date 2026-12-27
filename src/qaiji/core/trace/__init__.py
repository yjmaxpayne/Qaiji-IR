# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""T 层：轨迹日志、保持证书、容差表的值类型、规范编解码与证书检查器。"""

from qaiji.core.trace._certificate import (
    certificate_status,
    dump_certificate_v2,
    load_certificate_v2,
    read_certificate,
)
from qaiji.core.trace._events import VisitEvents, read_emissions, read_events
from qaiji.core.trace._evidence import verify_evidence
from qaiji.core.trace._identity import (
    Compilation,
    Execution,
    TraceIdentity,
    partition,
    read_identity,
)
from qaiji.core.trace._links import verify_changes, verify_links
from qaiji.core.trace._trace_log import dump_trace_log_v2, load_trace_log_v2
from qaiji.core.trace.check import check_certificate, sequence_delta, verify_declared_limits
from qaiji.core.trace.codec import (
    dump_certificate,
    dump_integer_sequence,
    dump_tolerances,
    dump_trace_log,
    load_certificate,
    load_tolerances,
    load_trace_log,
)
from qaiji.core.trace.model import (
    CERTIFICATE_SCHEMA,
    TOLERANCES_SCHEMA,
    TRACE_LOG_SCHEMA,
    Assumptions,
    Comparison,
    Exclusion,
    PreservationCertificate,
    ResultLatency,
    SymbolicLevel,
    ToleranceEntry,
    ToleranceSource,
    ToleranceTable,
    TraceEvent,
    TraceInputError,
    TraceLog,
    TraceSource,
    numerical_verdict_of,
)

__all__ = [
    "CERTIFICATE_SCHEMA",
    "TOLERANCES_SCHEMA",
    "TRACE_LOG_SCHEMA",
    "Assumptions",
    "Comparison",
    "Compilation",
    "Exclusion",
    "Execution",
    "PreservationCertificate",
    "ResultLatency",
    "SymbolicLevel",
    "ToleranceEntry",
    "ToleranceSource",
    "ToleranceTable",
    "TraceEvent",
    "TraceIdentity",
    "TraceInputError",
    "TraceLog",
    "TraceSource",
    "VisitEvents",
    "certificate_status",
    "check_certificate",
    "dump_certificate",
    "dump_certificate_v2",
    "dump_integer_sequence",
    "dump_tolerances",
    "dump_trace_log",
    "dump_trace_log_v2",
    "load_certificate",
    "load_certificate_v2",
    "load_tolerances",
    "load_trace_log",
    "load_trace_log_v2",
    "numerical_verdict_of",
    "partition",
    "read_certificate",
    "read_emissions",
    "read_events",
    "read_identity",
    "sequence_delta",
    "verify_changes",
    "verify_declared_limits",
    "verify_evidence",
    "verify_links",
]
