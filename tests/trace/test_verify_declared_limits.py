# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""证书边界声明与证据的绑定：``verify_declared_limits``。"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest
from _trace_fixtures import documents

from qaiji.core import trace
from qaiji.core.trace import (
    PreservationCertificate,
    TraceInputError,
    TraceLog,
    load_certificate,
    load_trace_log,
)

DOCS = documents(trace)
V1_0 = "qaiji.t.preservation_certificate/1.0"
CHAIN = "readout_chain_bypassed"
RESONATOR = "readout_resonator_static"
SYNC = "sync_controller_harness"
INJECTED = "qubic_verilator_injected"
ORDINARY = "cross_layer_record/0.2"
KINDS = frozenset({INJECTED})
# 夹具证书的两项比较都引用这两条记录。
AA = "sha256:aa"
BB = "sha256:bb"
CC = "sha256:cc"

MISMATCH = ("LOG_SET_MISMATCH",)
UNDECLARED_INJECTION = ("INJECTED_SOURCE_UNDECLARED",)
UNDECLARED_HARNESS = ("HARNESS_SYNC_UNDECLARED",)
LEGACY_REJECTED = ("LEGACY_EVIDENCE_REJECTED",)
FORM = ("NEW_COMPARISON_FORM",)


def _verify(
    certificate: Any,
    logs: Any,
    *,
    injected_kinds: Any = KINDS,
    harness_sync: Any = False,
) -> tuple[str, ...]:
    """按属性取被测函数，函数缺失时每个用例各自失败。"""
    return trace.verify_declared_limits(
        certificate, logs, injected_kinds=injected_kinds, harness_sync=harness_sync
    )


def _log(digest: str, *, kind: str = ORDINARY, layer: str = "l0") -> TraceLog:
    """夹具日志，只替换来源的哈希、格式名与层。"""
    base = load_trace_log(DOCS["trace_log_incubation_events"])
    return replace(base, source=replace(base.source, digest=digest, kind=kind, layer=layer))


def _certificate(
    *,
    source: str = "adc",
    limits: tuple[str, ...] = (RESONATOR,),
    extra: tuple[Any, ...] = (),
) -> PreservationCertificate:
    """夹具 1.1 证书，可改测量来源、边界声明，并追加比较项。"""
    base = load_certificate(DOCS["certificate_within"])
    return replace(
        base,
        assumptions=replace(base.assumptions, measurement_source=source),
        declared_limits=limits,
        comparisons=(*base.comparisons, *extra),
    )


def _legacy() -> PreservationCertificate:
    """由夹具文档改写的 1.0 存档解码得到的遗留对象。"""
    tree = json.loads(DOCS["certificate_within"])
    tree["schema"] = V1_0
    del tree["declared_limits"]
    del tree["assumptions"]["measurement_source"]
    del tree["assumptions"]["readout_model"]
    data = json.dumps(tree, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    legacy = load_certificate(data.encode("utf-8"))
    assert legacy.schema == V1_0
    return legacy


def _injected_certificate() -> PreservationCertificate:
    """声明齐全的注入证书：旁路读出链、静态读出腔、外壳同步。"""
    return _certificate(source="injected", limits=(CHAIN, RESONATOR, SYNC))


def _new_comparison(name: str, kind: str, tolerance: float | None) -> Any:
    """以夹具比较项为底，改名称、种类与容差；引用的记录不变。"""
    base = load_certificate(DOCS["certificate_within"]).comparisons[0]
    return replace(base, name=name, kind=kind, tolerance=tolerance)


@pytest.mark.parametrize(
    ("certificate", "logs", "harness_sync"),
    [
        pytest.param(_certificate(), (_log(AA), _log(BB)), False, id="ordinary"),
        pytest.param(
            _injected_certificate(),
            (_log(AA, kind=INJECTED, layer="rtl"), _log(BB)),
            True,
            id="injected-rtl",
        ),
    ],
)
def test_consistent_declarations_pass(
    certificate: PreservationCertificate, logs: tuple[TraceLog, ...], harness_sync: bool
) -> None:
    """声明与证据一致时返回空元组。"""
    assert _verify(certificate, logs, harness_sync=harness_sync) == ()


@pytest.mark.parametrize("source", ["adc", "none"])
def test_injected_kind_requires_injected_source(source: str) -> None:
    """证据来自注入格式时，证书不能自称读出链测量。"""
    certificate = _certificate(source=source)
    assert _verify(certificate, (_log(AA, kind=INJECTED), _log(BB))) == UNDECLARED_INJECTION


@pytest.mark.parametrize(
    ("kinds", "logs", "expected"),
    [
        pytest.param(frozenset(), (_log(AA, kind=INJECTED), _log(BB)), (), id="empty-set"),
        pytest.param(
            frozenset({ORDINARY}), (_log(AA), _log(BB)), UNDECLARED_INJECTION, id="fixture-kind"
        ),
    ],
)
def test_injected_kinds_come_from_caller(
    kinds: frozenset[str], logs: tuple[TraceLog, ...], expected: tuple[str, ...]
) -> None:
    """注入格式集合由目标登记，验证器不得写死格式名。"""
    assert _verify(_certificate(), logs, injected_kinds=kinds) == expected


@pytest.mark.parametrize(
    ("limits", "layer", "harness_sync", "expected"),
    [
        pytest.param((RESONATOR,), "rtl", True, UNDECLARED_HARNESS, id="undeclared"),
        pytest.param((RESONATOR, SYNC), "rtl", True, (), id="declared"),
        pytest.param((RESONATOR,), "rtl", False, (), id="no-harness"),
        pytest.param((RESONATOR,), "l1", True, (), id="l1-layer"),
    ],
)
def test_rtl_layer_requires_harness_limit(
    limits: tuple[str, ...], layer: str, harness_sync: bool, expected: tuple[str, ...]
) -> None:
    """RTL 证据在外壳同步下运行时，证书必须声明同步控制器由外壳提供。"""
    certificate = _certificate(limits=limits)
    logs = (_log(AA), _log(BB, layer=layer))
    assert _verify(certificate, logs, harness_sync=harness_sync) == expected


@pytest.mark.parametrize(
    ("logs", "expected"),
    [
        pytest.param((_log(AA),), MISMATCH, id="missing-one"),
        pytest.param((), MISMATCH, id="none-passed"),
        pytest.param((_log(AA), _log(BB), _log(CC)), MISMATCH, id="extra-one"),
        pytest.param((_log(AA), _log(BB), _log(CC, kind=INJECTED)), MISMATCH, id="extra-injected"),
        pytest.param((_log(AA), _log(AA), _log(BB)), (), id="duplicate-copy"),
    ],
)
def test_log_digests_must_equal_evidence_records(
    logs: tuple[TraceLog, ...], expected: tuple[str, ...]
) -> None:
    """传入日志的哈希集合必须恰好等于证书引用的记录集合；同一记录可传多份。"""
    assert _verify(_certificate(), logs) == expected


@pytest.mark.parametrize(
    ("certificate", "full", "harness_sync", "full_expected"),
    [
        pytest.param(
            _injected_certificate(),
            (_log(AA, kind=INJECTED, layer="rtl"), _log(BB)),
            True,
            (),
            id="complete-declarations",
        ),
        pytest.param(
            _certificate(),
            (_log(AA), _log(BB, kind=INJECTED)),
            False,
            UNDECLARED_INJECTION,
            id="omitted-injected-log",
        ),
    ],
)
def test_omitted_log_cannot_hide_violation(
    certificate: PreservationCertificate,
    full: tuple[TraceLog, ...],
    harness_sync: bool,
    full_expected: tuple[str, ...],
) -> None:
    """漏传一条被引用日志必须被拒收。

    只逐项检查声明的验证器看不到漏传的日志，会接受这两份输入；
    第二份漏掉的正是违反注入规则的日志。
    """
    assert _verify(certificate, full, harness_sync=harness_sync) == full_expected
    assert _verify(certificate, full[:1], harness_sync=harness_sync) == MISMATCH


LEGACY = _legacy()


@pytest.mark.parametrize(
    ("logs", "harness_sync", "expected"),
    [
        pytest.param((_log(AA, layer="rtl"), _log(BB)), False, LEGACY_REJECTED, id="rtl"),
        pytest.param(
            (_log(AA, kind=INJECTED), _log(BB)),
            False,
            (*UNDECLARED_INJECTION, *LEGACY_REJECTED),
            id="injected",
        ),
        pytest.param(
            (_log(AA, layer="rtl"), _log(BB)),
            True,
            (*UNDECLARED_HARNESS, *LEGACY_REJECTED),
            id="rtl-with-harness",
        ),
        pytest.param((_log(AA), _log(BB)), False, (), id="ordinary"),
    ],
)
def test_legacy_object_rejects_rtl_or_injected(
    logs: tuple[TraceLog, ...], harness_sync: bool, expected: tuple[str, ...]
) -> None:
    """1.0 存档没有边界声明，不能为 RTL 或注入证据作证；普通证据照常通过。"""
    assert _verify(LEGACY, logs, harness_sync=harness_sync) == expected


@pytest.mark.parametrize(
    ("name", "kind", "tolerance", "expected"),
    [
        pytest.param("emission_cycles", "cross_layer", 0.0, (), id="emission-valid"),
        pytest.param("branch_sequence", "cross_layer", 0.0, (), id="branch-valid"),
        pytest.param("emission_cycles", "same_layer", 0.0, FORM, id="emission-same-layer"),
        pytest.param("branch_sequence", "cross_layer", 1e-10, FORM, id="branch-nonzero-tolerance"),
        pytest.param("emission_cycles", "cross_layer", None, FORM, id="emission-no-tolerance"),
    ],
)
def test_new_comparison_form(
    name: str, kind: str, tolerance: float | None, expected: tuple[str, ...]
) -> None:
    """发出周期与分支序列是跨层比较，容差固定为 0。"""
    certificate = _certificate(extra=(_new_comparison(name, kind, tolerance),))
    assert _verify(certificate, (_log(AA), _log(BB))) == expected


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        pytest.param(
            {"certificate": object()},
            "certificate must be a PreservationCertificate",
            id="certificate",
        ),
        pytest.param({"logs": (_log(AA), BB)}, "logs must hold only TraceLog values", id="logs"),
        pytest.param(
            {"injected_kinds": INJECTED},
            "injected_kinds must be a frozenset of non-empty strings, "
            "got 'qubic_verilator_injected'",
            id="kinds-string",
        ),
        pytest.param(
            {"injected_kinds": frozenset({""})},
            "injected_kinds must be a frozenset of non-empty strings, got frozenset({''})",
            id="kinds-empty-item",
        ),
        pytest.param({"harness_sync": 1}, "harness_sync must be a bool, got 1", id="harness-int"),
    ],
)
def test_argument_types_rejected(changes: dict[str, Any], text: str) -> None:
    """参数类型错误时抛出说明错误的异常，不返回失败码。"""
    arguments: dict[str, Any] = dict(
        certificate=_certificate(),
        logs=(_log(AA), _log(BB)),
        injected_kinds=KINDS,
        harness_sync=False,
    )
    arguments.update(changes)
    with pytest.raises(TraceInputError) as info:
        _verify(
            arguments["certificate"],
            arguments["logs"],
            injected_kinds=arguments["injected_kinds"],
            harness_sync=arguments["harness_sync"],
        )
    assert str(info.value) == text


def test_target_parameters_are_required() -> None:
    """注入格式集合与外壳同步由目标登记，调用方必须显式给出。"""
    with pytest.raises(TypeError) as info:
        trace.verify_declared_limits(_certificate(), (_log(AA), _log(BB)))
    assert str(info.value) == (
        "verify_declared_limits() missing 2 required keyword-only arguments: "
        "'injected_kinds' and 'harness_sync'"
    )
