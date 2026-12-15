# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""T 层文档的规范 JSON 编解码：轨迹日志、保持证书与容差文件。"""

from __future__ import annotations

import json
import struct
from collections.abc import Callable, Iterable
from typing import Any

from qaiji.core._codec import canonical_json, f64_to_hex
from qaiji.core.semantics import EquivLevel
from qaiji.core.trace.model import (
    _EVENT_FIELDS,
    _EVENT_FLOATS,
    _HEX,
    _LEGACY_CERTIFICATE_SCHEMA,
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
    _legacy_certificate,
)


def _f64_from_hex(name: str, text: Any) -> float:
    if not isinstance(text, str) or not _HEX.fullmatch(text):
        raise TraceInputError(f"{name} must be a 16-digit binary64 hex string, got {text!r}")
    return float(struct.unpack(">d", bytes.fromhex(text))[0])


def _object(
    where: str, tree: Any, required: set[str], optional: frozenset[str] = frozenset()
) -> dict[str, Any]:
    if not isinstance(tree, dict):
        raise TraceInputError(f"{where} must be a JSON object")
    missing, unknown = required - set(tree), set(tree) - required - optional
    if missing or unknown:
        raise TraceInputError(f"{where}: missing keys {sorted(missing)}, unknown {sorted(unknown)}")
    return dict(tree)


def _parse(data: bytes, *schemas: str) -> Any:
    try:
        tree = json.loads(data)
    except ValueError as exc:
        raise TraceInputError(f"document is not valid JSON: {exc}") from exc
    found = tree.get("schema") if isinstance(tree, dict) else None
    if found not in schemas:
        expected = " or ".join(repr(schema) for schema in schemas)
        raise TraceInputError(f"unknown schema {found!r}; expected {expected}")
    return tree


def _decode[T](build: Callable[[], T]) -> T:
    try:
        return build()
    except TraceInputError:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        raise TraceInputError(f"malformed document: {exc}") from exc


def _event_tree(event: TraceEvent) -> dict[str, Any]:
    tree: dict[str, Any] = {"id": event.id, "kind": event.kind}
    for name in _EVENT_FIELDS:
        value = getattr(event, name)
        if value is not None:
            tree[name] = f64_to_hex(value) if name in _EVENT_FLOATS else value
    return tree


def _event_of(tree: Any) -> TraceEvent:
    tree = _object("event", tree, {"id", "kind"}, frozenset(_EVENT_FIELDS))
    fields: dict[str, Any] = {
        k: _f64_from_hex(k, v) if k in _EVENT_FLOATS else v
        for k, v in tree.items()
        if k not in ("id", "kind")
    }
    return TraceEvent(id=tree["id"], kind=tree["kind"], **fields)


def dump_trace_log(log: TraceLog) -> bytes:
    """把轨迹日志编码为规范 JSON 字节；浮点数写为 binary64 十六进制字符串。"""
    source = log.source
    return canonical_json(
        {
            "schema": log.schema,
            "source": {
                "kind": source.kind,
                "digest": source.digest,
                "program_ref": source.program_ref,
                "layer": source.layer,
            },
            "events": [_event_tree(event) for event in log.events],
        }
    )


def load_trace_log(data: bytes) -> TraceLog:
    """解码 ``dump_trace_log`` 输出的字节。

    Raises:
        TraceInputError: 模式未知、缺键或有未知键、浮点数不是十六进制字符串，
            或值违反类型契约。
    """
    tree = _object("trace log", _parse(data, TRACE_LOG_SCHEMA), {"schema", "source", "events"})

    def build() -> TraceLog:
        source = _object("source", tree["source"], {"kind", "digest", "program_ref", "layer"})
        if not isinstance(tree["events"], list):
            raise TraceInputError("events must be a JSON array")
        events = tuple(_event_of(event) for event in tree["events"])
        return TraceLog(source=TraceSource(**source), events=events, schema=tree["schema"])

    return _decode(build)


_COMPARISON_KEYS = {"name", "kind", "delta", "verdict", "evidence_refs"}
_CERTIFICATE_KEYS = {
    "schema",
    "program_ref",
    "expected_key",
    "symbolic",
    "comparisons",
    "exclusions",
    "numerical_verdict",
    "tolerance_source",
    "assumptions",
}
_CERTIFICATE_KEYS_1_1 = _CERTIFICATE_KEYS | {"declared_limits"}
_ASSUMPTIONS_KEYS_1_1 = {"result_latency_ns", "measurement_source", "readout_model"}


def _comparison_tree(comparison: Comparison) -> dict[str, Any]:
    tree: dict[str, Any] = {
        "name": comparison.name,
        "kind": comparison.kind,
        "delta": f64_to_hex(comparison.delta),
        "verdict": comparison.verdict,
        "evidence_refs": [list(ref) for ref in comparison.evidence_refs],
    }
    if comparison.tolerance is not None:
        tree["tolerance"] = f64_to_hex(comparison.tolerance)
    return tree


def _comparison_of(tree: Any) -> Comparison:
    tree = _object("comparison", tree, _COMPARISON_KEYS, frozenset({"tolerance"}))
    tolerance = tree.get("tolerance")
    return Comparison(
        name=tree["name"],
        kind=tree["kind"],
        tolerance=None if tolerance is None else _f64_from_hex("tolerance", tolerance),
        delta=_f64_from_hex("delta", tree["delta"]),
        verdict=tree["verdict"],
        evidence_refs=tree["evidence_refs"],
    )


def dump_certificate(certificate: PreservationCertificate) -> bytes:
    """把保持证书编码为规范 JSON 字节；1.0 遗留证书写回原 1.0 形式。"""
    symbolic = certificate.symbolic
    latency = certificate.assumptions.result_latency_ns
    assumptions: dict[str, Any] = {
        "result_latency_ns": {"value": latency.value, "source": latency.source}
    }
    tree: dict[str, Any] = {
        "schema": certificate.schema,
        "program_ref": certificate.program_ref,
        "expected_key": certificate.expected_key,
        "symbolic": {
            "level": symbolic.level.value,
            "stage": symbolic.stage,
            "ruleset_version": symbolic.ruleset_version,
        },
        "comparisons": [_comparison_tree(c) for c in certificate.comparisons],
        "exclusions": [
            {"layer": e.layer, "dominant_key": e.dominant_key} for e in certificate.exclusions
        ],
        "numerical_verdict": certificate.numerical_verdict,
        "tolerance_source": {
            "rule": certificate.tolerance_source.rule,
            "digest": certificate.tolerance_source.digest,
        },
        "assumptions": assumptions,
    }
    if certificate.schema != _LEGACY_CERTIFICATE_SCHEMA:
        assumptions["measurement_source"] = certificate.assumptions.measurement_source
        assumptions["readout_model"] = certificate.assumptions.readout_model
        tree["declared_limits"] = list(certificate.declared_limits)
    return canonical_json(tree)


def load_certificate(data: bytes) -> PreservationCertificate:
    """解码 ``dump_certificate`` 输出的字节。

    Raises:
        TraceInputError: 模式未知、缺键或有未知键、浮点数不是十六进制字符串，
            或值违反类型契约或判决契约。
    """
    tree = _parse(data, CERTIFICATE_SCHEMA, _LEGACY_CERTIFICATE_SCHEMA)
    legacy = tree["schema"] == _LEGACY_CERTIFICATE_SCHEMA
    tree = _object("certificate", tree, _CERTIFICATE_KEYS if legacy else _CERTIFICATE_KEYS_1_1)

    def build() -> PreservationCertificate:
        symbolic = _object("symbolic", tree["symbolic"], {"level", "stage", "ruleset_version"})
        assumptions = _object(
            "assumptions",
            tree["assumptions"],
            {"result_latency_ns"} if legacy else _ASSUMPTIONS_KEYS_1_1,
        )
        latency = ResultLatency(
            **_object("result_latency_ns", assumptions["result_latency_ns"], {"value", "source"})
        )
        fields: dict[str, Any] = dict(
            program_ref=tree["program_ref"],
            expected_key=tree["expected_key"],
            symbolic=SymbolicLevel(
                level=EquivLevel(symbolic["level"]),
                stage=symbolic["stage"],
                ruleset_version=symbolic["ruleset_version"],
            ),
            comparisons=tuple(_comparison_of(c) for c in tree["comparisons"]),
            exclusions=tuple(
                Exclusion(**_object("exclusion", e, {"layer", "dominant_key"}))
                for e in tree["exclusions"]
            ),
            numerical_verdict=tree["numerical_verdict"],
            tolerance_source=ToleranceSource(
                **_object("tolerance_source", tree["tolerance_source"], {"rule", "digest"})
            ),
        )
        if legacy:
            return _legacy_certificate(result_latency_ns=latency, **fields)
        return PreservationCertificate(
            **fields,
            assumptions=Assumptions(
                result_latency_ns=latency,
                measurement_source=assumptions["measurement_source"],
                readout_model=assumptions["readout_model"],
            ),
            declared_limits=tuple(tree["declared_limits"]),
            schema=tree["schema"],
        )

    return _decode(build)


_LADDER = (1e-10, 1e-6, 1e-3)
_TOLERANCES_KEYS = {"schema", "rule", "comparisons", "calibration_records"}


def dump_tolerances(table: ToleranceTable) -> bytes:
    """把容差表编码为规范 JSON 字节；浮点数写为 binary64 十六进制字符串。"""
    return canonical_json(
        {
            "schema": table.schema,
            "rule": table.rule,
            "comparisons": {
                name: {
                    "max_abs_delta": f64_to_hex(entry.max_abs_delta),
                    "tolerance": f64_to_hex(entry.tolerance),
                }
                for name, entry in table.comparisons.items()
            },
            "calibration_records": list(table.calibration_records),
        }
    )


def load_tolerances(data: bytes) -> ToleranceTable:
    """解码 ``dump_tolerances`` 输出的字节；此处不检查精度阶梯。

    Raises:
        TraceInputError: 模式或规则未知、缺键或有未知键、浮点数不是十六进制字符串，
            或值违反类型契约。
    """
    tree = _object("tolerances", _parse(data, TOLERANCES_SCHEMA), _TOLERANCES_KEYS)

    def entry(name: str, value: Any) -> ToleranceEntry:
        fields = _object(f"tolerance entry {name!r}", value, {"max_abs_delta", "tolerance"})
        return ToleranceEntry(**{k: _f64_from_hex(k, v) for k, v in fields.items()})

    def build() -> ToleranceTable:
        comparisons, records = tree["comparisons"], tree["calibration_records"]
        if not isinstance(comparisons, dict) or not isinstance(records, list):
            raise TraceInputError("comparisons must be an object; calibration_records a list")
        return ToleranceTable(
            comparisons={name: entry(name, value) for name, value in comparisons.items()},
            calibration_records=tuple(records),
            rule=tree["rule"],
            schema=tree["schema"],
        )

    return _decode(build)


# --- 整数序列观测文档 -------------------------------------------------------------

_SEQUENCE_KIND = "integer_sequence"


def _integers(values: Any) -> tuple[int, ...]:
    """返回元素都是 ``int`` 的元组；``bool`` 不算 ``int``。

    Raises:
        TraceInputError: ``values`` 不可迭代，或有元素不是 ``int``。
    """
    try:
        items = tuple(values)
    except TypeError:
        raise TraceInputError(f"integer sequence must be iterable, got {values!r}") from None
    if not all(type(item) is int for item in items):
        raise TraceInputError(f"integer sequence must hold only int values, got {items!r}")
    return items


def dump_integer_sequence(values: Iterable[int]) -> bytes:
    """把整数序列编码为 ``integer_sequence`` 观测文档的规范 JSON 字节。

    Raises:
        TraceInputError: ``values`` 不可迭代，或有元素不是 ``int``（``bool`` 不算）。
    """
    return canonical_json({"kind": _SEQUENCE_KIND, "values": list(_integers(values))})


def _sequence_of(data: bytes) -> tuple[int, ...]:
    """解码 ``integer_sequence`` 观测文档，返回其中的整数序列。

    Raises:
        TraceInputError: 字节不是 JSON 对象、种类不是 ``integer_sequence``，
            或有元素不是 ``int``。
    """
    try:
        tree = json.loads(data)
    except ValueError:
        raise TraceInputError("integer sequence document is not JSON") from None
    if not isinstance(tree, dict) or tree.get("kind") != _SEQUENCE_KIND:
        raise TraceInputError(f"document kind must be {_SEQUENCE_KIND!r}")
    if not isinstance(tree.get("values"), list):
        raise TraceInputError("integer sequence document must hold a values list")
    return _integers(tree["values"])
