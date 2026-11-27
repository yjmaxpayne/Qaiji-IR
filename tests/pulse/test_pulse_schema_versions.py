# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""L1 schema 按特性选字面量：不含经典特性的程序仍为 ``qaiji.pulse/0.1``，字节与身份不变。"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from _pulse_fixtures import play, program, rejects
from pulse.test_pulse_classical import _classical_program
from pulse.test_pulse_codec import GOLDEN, full_program
from pulse.test_two_body_drive import _two_body
from qaiji.core.pulse import (
    PulseContractError,
    PulseProgramIR,
    dump_pulse_program,
    load_pulse_program,
    pulse_program_id,
)
from qaiji.core.pulse import model as pulse_model
from qaiji.core.pulse.model import PULSE_SCHEMA_CLASSICAL

CONFORMANCE = Path(__file__).resolve().parents[1] / "conformance" / "data" / "pulse.json"
V1 = "qaiji.pulse/0.1"
V2 = "qaiji.pulse/0.2"


def _v1_identity(content: bytes) -> str:
    """独立参考：按 0.1 字面量用 hashlib 计算身份，不经被测编码器。"""
    return "sha256:" + hashlib.sha256(V1.encode() + b"\0" + content).hexdigest()


FROZEN: dict[str, Callable[[], bytes]] = {
    "conformance": CONFORMANCE.read_bytes,
    "golden": lambda: GOLDEN,
}
BUILT: dict[str, Callable[[], PulseProgramIR]] = {
    "full": full_program,
    "model": lambda: program([play(amplitude=-1.0), play(frame="d1", amplitude=1.0)]),
    "two_body": lambda: _two_body()[1],
}


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_frozen_documents_keep_bytes_and_identity(name: str) -> None:
    """存档的 0.1 文档经「解码 → 编码」后字节与身份不变。"""
    content = FROZEN[name]()
    assert json.loads(content)["schema"] == V1
    decoded = load_pulse_program(content)
    assert decoded.schema == V1
    assert dump_pulse_program(decoded) == content
    assert pulse_program_id(decoded) == _v1_identity(content)


@pytest.mark.parametrize("name", sorted(BUILT))
def test_built_programs_keep_0_1_bytes_and_identity(name: str) -> None:
    """测试内构造的程序编为 0.1；解码再编码后字节与身份不变。"""
    built = BUILT[name]()
    content = dump_pulse_program(built)
    assert built.schema == V1
    assert json.loads(content)["schema"] == V1
    decoded = load_pulse_program(content)
    assert dump_pulse_program(decoded) == content
    assert pulse_program_id(decoded) == pulse_program_id(built) == _v1_identity(content)


def _patch_predicate(monkeypatch: pytest.MonkeyPatch, result: bool | None = None) -> list[int]:
    """把判定函数换成计数包装。``result`` 为 None 时委托原函数，否则返回固定值。"""
    original = pulse_model._has_classical_features
    calls: list[int] = []

    def wrapper(candidate: PulseProgramIR) -> bool:
        calls.append(1)
        return original(candidate) if result is None else result

    monkeypatch.setattr(pulse_model, "_has_classical_features", wrapper)
    return calls


def _document(**changes: Any) -> bytes:
    """以存档的 0.1 金值文档为基，改写或增加根字段；基文档不经被测编码器。"""
    tree = json.loads(GOLDEN)
    tree.update(changes)
    return json.dumps(tree).encode()


# 0.2 形态的无特性文档：play 记录带 dynamic: null，classical 为 null。
_V2_PLAIN = dict(
    schema=V2,
    classical=None,
    instructions=[
        item | {"dynamic": None} if item["kind"] == "play" else item
        for item in json.loads(GOLDEN)["instructions"]
    ],
)


def test_encoder_and_decoder_call_the_single_feature_predicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """编码器选字面量与解码器的 NON_CANONICAL 检查都调用同一判定函数。"""
    built = full_program()
    calls = _patch_predicate(monkeypatch)
    dump_pulse_program(built)
    assert len(calls) >= 1
    calls.clear()
    load_pulse_program(GOLDEN)
    assert len(calls) >= 1
    calls.clear()
    with pytest.raises(PulseContractError) as caught:
        load_pulse_program(_document(**_V2_PLAIN))
    assert [item.code for item in caught.value.diagnostics] == ["NON_CANONICAL"]
    assert len(calls) >= 1


def test_feature_predicate_decides_constructor_literal(monkeypatch: pytest.MonkeyPatch) -> None:
    """判定为含特性时，构造入口收 0.2、拒 0.1：字面量只由判定函数决定。"""
    _patch_predicate(monkeypatch, result=True)
    assert program(schema=PULSE_SCHEMA_CLASSICAL).schema == V2
    rejects("SCHEMA", "/schema", program)


def test_decoder_defers_to_feature_predicate(monkeypatch: pytest.MonkeyPatch) -> None:
    """真实特性文档在判定为不含特性时被拒：解码器没有另一处特性判定。"""
    content = dump_pulse_program(_classical_program())
    assert load_pulse_program(content).schema == V2
    _patch_predicate(monkeypatch, result=False)
    rejects("NON_CANONICAL", "/schema", load_pulse_program, content)


def test_constructor_rejects_0_2_without_features() -> None:
    """不含经典特性的程序不得标为 0.2，保证一个程序只有一种编码。"""
    assert PULSE_SCHEMA_CLASSICAL == V2
    rejects("NON_CANONICAL", "/schema", lambda: program(schema=V2))


@pytest.mark.parametrize(
    ("changes", "code", "path"),
    [
        pytest.param(dict(classical={}), "KEYS", "", id="v1-with-classical"),
        pytest.param(dict(schema=V2), "KEYS", "", id="v2-without-classical"),
        pytest.param(_V2_PLAIN, "NON_CANONICAL", "/schema", id="v2-no-features"),
        pytest.param(dict(schema="qaiji.pulse/0.3"), "SCHEMA", "/schema", id="unknown-literal"),
    ],
)
def test_schema_literal_key_sets(changes: dict[str, Any], code: str, path: str) -> None:
    """解码器按字面量要求各自的精确键集；未知字面量报 SCHEMA。"""
    rejects(code, path, load_pulse_program, _document(**changes))
