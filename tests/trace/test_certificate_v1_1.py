# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""证书 1.1：边界声明、两个必填假设字段、构造检查与 1.0 存档的遗留解码。"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from qaiji.core.semantics import EquivLevel
from qaiji.core.trace import (
    CERTIFICATE_SCHEMA,
    Assumptions,
    Comparison,
    PreservationCertificate,
    ResultLatency,
    SymbolicLevel,
    ToleranceSource,
    TraceInputError,
    dump_certificate,
    load_certificate,
)

V1_1 = "qaiji.t.preservation_certificate/1.1"
V1_0 = "qaiji.t.preservation_certificate/1.0"
CHAIN = "readout_chain_bypassed"
RESONATOR = "readout_resonator_static"
SYNC = "sync_controller_harness"


def _assumptions(**changes: Any) -> Assumptions:
    """默认假设：ADC 测量、静态光子数读出模型。"""
    fields: dict[str, Any] = dict(
        result_latency_ns=ResultLatency(value=200, source="config"),
        measurement_source="adc",
        readout_model="static_photon_number",
    )
    fields.update(changes)
    return Assumptions(**fields)


def _comparison(name: str = "population") -> Comparison:
    return Comparison(
        name=name,
        kind="cross_layer",
        tolerance=0.1,
        delta=0.0,
        verdict="within",
        evidence_refs=(("sha256:aa", "o:encoded_population"),),
    )


def _certificate(**changes: Any) -> PreservationCertificate:
    """默认 1.1 证书：只声明静态读出腔，与默认假设相容。"""
    fields: dict[str, Any] = dict(
        program_ref="k-1",
        expected_key="110",
        symbolic=SymbolicLevel(
            level=EquivLevel.UP_TO_PHASE, stage="native_lowering", ruleset_version="v1"
        ),
        comparisons=(_comparison(),),
        exclusions=(),
        numerical_verdict="within",
        tolerance_source=ToleranceSource(rule="max_spread", digest="sha256:ee"),
        assumptions=_assumptions(),
        declared_limits=(RESONATOR,),
    )
    fields.update(changes)
    return PreservationCertificate(**fields)


def _encode(tree: dict[str, Any]) -> bytes:
    """按规范形式编码 JSON 树：键排序、紧凑分隔符、UTF-8。"""
    return json.dumps(tree, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )


def _legacy_tree() -> dict[str, Any]:
    """手写的 1.0 证书文档，字段值取自既有夹具。"""
    return {
        "schema": V1_0,
        "program_ref": "k-1",
        "expected_key": "110",
        "symbolic": {
            "level": EquivLevel.UP_TO_PHASE.value,
            "stage": "native_lowering",
            "ruleset_version": "v1",
        },
        "comparisons": [
            {
                "name": "population",
                "kind": "cross_layer",
                "tolerance": "3fb999999999999a",
                "delta": "0000000000000000",
                "verdict": "within",
                "evidence_refs": [["sha256:aa", "o:encoded_population"]],
            }
        ],
        "exclusions": [],
        "numerical_verdict": "within",
        "tolerance_source": {"rule": "max_spread", "digest": "sha256:ee"},
        "assumptions": {"result_latency_ns": {"value": 200, "source": "config"}},
    }


def _assert_rejects(error: type[Exception], text: str, call: Callable[[], Any]) -> None:
    """断言调用以给定类型与全文报错。"""
    with pytest.raises(error) as info:
        call()
    assert str(info.value) == text


# --- 模型：模式字面量、边界声明与假设字段 -----------------------------------------


def test_schema_literal_is_1_1() -> None:
    """构造入口的默认模式必须是 1.1，否则新字段会以旧版本号写出。"""
    assert CERTIFICATE_SCHEMA == V1_1
    assert _certificate().schema == V1_1


@pytest.mark.parametrize(
    ("source", "limits"),
    [
        ("adc", (RESONATOR,)),
        ("injected", (CHAIN, RESONATOR)),
        ("none", (RESONATOR,)),
    ],
    ids=["adc", "injected", "none"],
)
def test_construction_accepts_measurement_source(source: str, limits: tuple[str, ...]) -> None:
    """三种测量来源在声明齐全时都能构造；声明按字典序给出。"""
    certificate = _certificate(
        assumptions=_assumptions(measurement_source=source), declared_limits=limits
    )
    assert certificate.assumptions.measurement_source == source
    assert certificate.assumptions.readout_model == "static_photon_number"
    assert certificate.declared_limits == limits
    assert certificate.schema == V1_1


def test_declared_limits_accept_full_vocabulary() -> None:
    """词表的 3 项可以同时声明，缺任何一项都会让合法证书无法构造。"""
    certificate = _certificate(declared_limits=(CHAIN, RESONATOR, SYNC))
    assert certificate.declared_limits == (CHAIN, RESONATOR, SYNC)


@pytest.mark.parametrize(
    ("limits", "text"),
    [
        (
            (RESONATOR, "rtl_cycle_exact"),
            "declared limit must be one of ('readout_chain_bypassed', "
            "'readout_resonator_static', 'sync_controller_harness'), got 'rtl_cycle_exact'",
        ),
        (
            (SYNC, RESONATOR),
            "declared_limits must be sorted and unique, got "
            "('sync_controller_harness', 'readout_resonator_static')",
        ),
        (
            (RESONATOR, RESONATOR),
            "declared_limits must be sorted and unique, got "
            "('readout_resonator_static', 'readout_resonator_static')",
        ),
    ],
    ids=["unknown-item", "unsorted", "duplicate"],
)
def test_declared_limits_rejected(limits: tuple[str, ...], text: str) -> None:
    """声明只收词表内的项，且须有序、不重复，这样同一证书只有一种字节形式。"""
    _assert_rejects(TraceInputError, text, lambda: _certificate(declared_limits=limits))


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        (
            {"measurement_source": "rtl"},
            "assumptions.measurement_source must be one of ('adc', 'injected', 'none'), got 'rtl'",
        ),
        (
            {"measurement_source": None},
            "assumptions.measurement_source must be one of ('adc', 'injected', 'none'), got None",
        ),
        (
            {"readout_model": "dispersive_time_varying"},
            "assumptions.readout_model must be one of ('static_photon_number',), "
            "got 'dispersive_time_varying'",
        ),
        (
            {"readout_model": None},
            "assumptions.readout_model must be one of ('static_photon_number',), got None",
        ),
    ],
    ids=["source-rtl", "source-none-value", "model-dynamic", "model-none-value"],
)
def test_assumption_values_rejected(changes: dict[str, Any], text: str) -> None:
    """None 只允许出现在解码得到的遗留对象中，直接构造必须拒收。"""
    _assert_rejects(TraceInputError, text, lambda: _assumptions(**changes))


def test_assumption_fields_are_required() -> None:
    """两个新字段没有默认值；默认值会让调用方不声明来源就签发证书。"""
    _assert_rejects(
        TypeError,
        "Assumptions.__init__() missing 2 required keyword-only arguments: "
        "'measurement_source' and 'readout_model'",
        lambda: Assumptions(result_latency_ns=ResultLatency(value=200, source="config")),
    )


# --- 构造检查：只看证书自身 --------------------------------------------------------


def test_injected_source_requires_bypass_limit() -> None:
    """直写注入的测量结果旁路了读出链，证书必须如实声明。"""
    _assert_rejects(
        TraceInputError,
        "measurement_source 'injected' requires declared limit 'readout_chain_bypassed'",
        lambda: _certificate(
            assumptions=_assumptions(measurement_source="injected"),
            declared_limits=(RESONATOR,),
        ),
    )


def test_static_readout_requires_resonator_limit() -> None:
    """静态光子数模型没有对读出腔做时变建模，任何来源下都必须声明。"""
    _assert_rejects(
        TraceInputError,
        "readout_model 'static_photon_number' requires declared limit 'readout_resonator_static'",
        lambda: _certificate(declared_limits=()),
    )


def test_direct_construction_rejects_1_0_schema() -> None:
    """构造入口只产出 1.1；否则新证书可借 1.0 绕过构造检查。"""
    _assert_rejects(
        TraceInputError,
        "certificate schema must be one of ('qaiji.t.preservation_certificate/1.1',), "
        "got 'qaiji.t.preservation_certificate/1.0'",
        lambda: _certificate(schema=V1_0),
    )


# --- 1.1 编解码 ---------------------------------------------------------------------


def test_certificate_1_1_round_trip() -> None:
    """1.1 文档写出声明与两个新假设字段，解码后相等，重编码字节不变。"""
    certificate = _certificate(
        assumptions=_assumptions(measurement_source="injected"),
        declared_limits=(CHAIN, RESONATOR),
    )
    data = dump_certificate(certificate)
    tree = json.loads(data)
    assert tree["schema"] == "qaiji.t.preservation_certificate/1.1"
    assert tree["declared_limits"] == ["readout_chain_bypassed", "readout_resonator_static"]
    assert tree["assumptions"] == {
        "measurement_source": "injected",
        "readout_model": "static_photon_number",
        "result_latency_ns": {"source": "config", "value": 200},
    }
    assert sorted(tree) == [
        "assumptions",
        "comparisons",
        "declared_limits",
        "exclusions",
        "expected_key",
        "numerical_verdict",
        "program_ref",
        "schema",
        "symbolic",
        "tolerance_source",
    ]
    assert load_certificate(data) == certificate
    assert dump_certificate(load_certificate(data)) == data


def test_certificate_1_1_carries_new_comparisons() -> None:
    """新比较量只对 1.0 拒收，1.1 证书必须能携带它们。"""
    new = tuple(
        replace(_comparison(name), tolerance=0.0, evidence_refs=(("sha256:cc", "e:0"),))
        for name in ("emission_cycles", "branch_sequence")
    )
    certificate = _certificate(comparisons=(_comparison(), *new))
    assert load_certificate(dump_certificate(certificate)) == certificate


@pytest.mark.parametrize(
    ("where", "text"),
    [
        ("certificate", "certificate: missing keys ['declared_limits'], unknown []"),
        ("assumptions", "assumptions: missing keys ['readout_model'], unknown []"),
    ],
    ids=["declared-limits", "readout-model"],
)
def test_decoding_1_1_requires_new_keys(where: str, text: str) -> None:
    """1.1 文档缺新键时拒收，解码器不得替缺失的声明补默认值。"""
    tree = json.loads(dump_certificate(_certificate()))
    if where == "certificate":
        del tree["declared_limits"]
    else:
        del tree["assumptions"]["readout_model"]
    _assert_rejects(TraceInputError, text, lambda: load_certificate(_encode(tree)))


# --- 1.0 遗留解码 -------------------------------------------------------------------


def test_legacy_document_decodes_to_legacy_object() -> None:
    """1.0 存档解码为遗留对象：两个新字段为 None，重编码得原字节。"""
    data = _encode(_legacy_tree())
    certificate = load_certificate(data)
    assert certificate.schema == "qaiji.t.preservation_certificate/1.0"
    assert certificate.declared_limits == ()
    assert certificate.assumptions.measurement_source is None
    assert certificate.assumptions.readout_model is None
    assert certificate.assumptions.result_latency_ns == ResultLatency(value=200, source="config")
    assert certificate.program_ref == "k-1"
    assert dump_certificate(certificate) == data


def test_legacy_object_cannot_be_rebuilt() -> None:
    """遗留对象经 replace 重建也走构造入口，因此不能派生新的 1.0 证书。"""
    legacy = load_certificate(_encode(_legacy_tree()))
    _assert_rejects(
        TraceInputError,
        "certificate schema must be one of ('qaiji.t.preservation_certificate/1.1',), "
        "got 'qaiji.t.preservation_certificate/1.0'",
        lambda: replace(legacy, program_ref="k-2"),
    )


@pytest.mark.parametrize("name", ["emission_cycles", "branch_sequence"])
def test_legacy_document_rejects_new_comparisons(name: str) -> None:
    """1.0 文档不得携带新比较量，否则新证书可借旧版本绕过新规则。"""
    tree = _legacy_tree()
    tree["comparisons"].append(
        {
            "name": name,
            "kind": "cross_layer",
            "delta": "0000000000000000",
            "verdict": "within",
            "evidence_refs": [["sha256:cc", "e:0"]],
        }
    )
    _assert_rejects(
        TraceInputError,
        f"certificate schema 'qaiji.t.preservation_certificate/1.0' cannot carry comparison "
        f"'{name}'",
        lambda: load_certificate(_encode(tree)),
    )


@pytest.mark.parametrize(
    ("where", "text"),
    [
        ("certificate", "certificate: missing keys [], unknown ['declared_limits']"),
        ("assumptions", "assumptions: missing keys [], unknown ['measurement_source']"),
    ],
    ids=["declared-limits-unchanged", "measurement-source-unchanged"],
)
def test_legacy_document_rejects_new_keys(where: str, text: str) -> None:
    """1.0 文档的键集合保持原样，新键只属于 1.1。"""
    tree = _legacy_tree()
    if where == "certificate":
        tree["declared_limits"] = [RESONATOR]
    else:
        tree["assumptions"]["measurement_source"] = "adc"
    _assert_rejects(TraceInputError, text, lambda: load_certificate(_encode(tree)))


@pytest.mark.parametrize("verdict", ["exceeded"], ids=["verdict-unchanged"])
def test_legacy_document_keeps_value_checks(verdict: str) -> None:
    """遗留解码仍执行既有值检查，私有路径不得跳过判决规则。"""
    tree = _legacy_tree()
    tree["numerical_verdict"] = verdict
    _assert_rejects(
        TraceInputError,
        "numerical verdict 'exceeded' disagrees with the rule: 'within'",
        lambda: load_certificate(_encode(tree)),
    )
