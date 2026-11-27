# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""``qaiji.pulse/0.2`` 的编解码：经典类型逐字节往返，以及按字面量的拒收输入。

往返用例同时比较解码对象、重编码字节与手写的 JSON 片段。手写片段不经被测编码器，
所以丢弃类型字段的编码器即使与解码器配套也会被检出。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from _pulse_fixtures import DRAG, FLAT, GAUSS, acquire, play, program, rejects
from pulse.test_pulse_codec import GOLDEN
from qaiji.core.classical_expr import (
    Binary,
    BitType,
    ClassicalType,
    Const,
    FixedType,
    FprocRegister,
    Not,
    TimeType,
    Var,
)
from qaiji.core.pulse import (
    Assign,
    ClassicalSection,
    DynamicParam,
    Play,
    PulseProgramIR,
    ReadFproc,
    dump_pulse_program,
    load_pulse_program,
)

V2 = "qaiji.pulse/0.2"
BIT = BitType()
AMP = FixedType(16, 15)
INDEX = FixedType(2, 0, signed=False)
TURNS = FixedType(16, 16, signed=False)
CLOCK = TimeType(24)


def _round_trip(built: PulseProgramIR) -> bytes:
    """断言对象往返与字节往返都精确成立，返回编码字节。"""
    content = dump_pulse_program(built)
    decoded = load_pulse_program(content)
    assert decoded == built
    assert dump_pulse_program(decoded) == content
    return content


@pytest.mark.parametrize(
    ("kind", "value", "expected"),
    [
        pytest.param(BIT, 1, {"kind": "bit"}, id="bit"),
        pytest.param(
            FixedType(12, 4),
            -5,
            {"kind": "fixed", "width": 12, "frac_bits": 4, "signed": True},
            id="fixed",
        ),
        pytest.param(
            FixedType(8, 8, signed=False),
            200,
            {"kind": "fixed", "width": 8, "frac_bits": 8, "signed": False},
            id="fixed-unsigned",
        ),
        pytest.param(CLOCK, 123456, {"kind": "time", "width": 24}, id="time"),
    ],
)
def test_classical_type_round_trips(
    kind: ClassicalType, value: int, expected: dict[str, Any]
) -> None:
    """变量与常量的类型在往返后精确重现，编码中带全部类型字段。"""
    section = ClassicalSection(
        vars=(("x", kind),),
        ops=(Assign(at_ns=0, dest="x", expr=Const(value, kind)),),
        tracked_frames=(),
        predicates=(),
    )
    tree = json.loads(_round_trip(program([play()], classical=section, schema=V2)))
    assert tree["schema"] == V2
    assert tree["classical"]["vars"] == [{"name": "x", "type": expected}]
    assert tree["classical"]["ops"][0]["expr"] == {
        "kind": "const",
        "value": value,
        "type": expected,
    }


def _full_program() -> PulseProgramIR:
    """含 3 种类型、4 种表达式节点、2 种经典操作与 4 种动态字段的 0.2 程序。"""
    envelopes = DynamicParam(field="envelope", var="eidx", table=(GAUSS, FLAT, DRAG))
    hertz = DynamicParam(field="frequency", var="fidx", table=(4_900_000_123, 5_000_000_000))
    section = ClassicalSection(
        vars=(
            ("amp", AMP),
            ("eidx", INDEX),
            ("fidx", BIT),
            ("m", BIT),
            ("n", BIT),
            ("ph", TURNS),
            ("t", CLOCK),
        ),
        ops=(
            ReadFproc(at_ns=1000, dest="m", fproc=FprocRegister("measurement", "m0"), source=0),
            Assign(at_ns=1000, dest="n", expr=Binary("XOR", Not(Var("m")), Const(1, BIT))),
            ReadFproc(at_ns=1000, dest="t", fproc=FprocRegister("extern", "clock")),
            Assign(
                at_ns=1000, dest="amp", expr=Binary("ADD", Var("amp"), Const(-3, AMP)), source=4
            ),
        ),
        tracked_frames=(("r1", "ph"),),
        predicates=(("c0", "n"),),
    )
    return program(
        [
            acquire(),
            play(dynamic=DynamicParam(field="amplitude", var="amp")),
            play(frame="d1", dynamic=envelopes),
            play(start_ns=1000, dynamic=hertz),
            play(frame="d1", start_ns=1000, dynamic=DynamicParam(field="phase", var="ph")),
        ],
        [("c0", 1000, 2000)],
        classical=section,
        schema=V2,
    )


def test_classical_program_round_trips() -> None:
    """全段往返：表达式、经典操作、追踪帧、谓词与动态参数都精确重现。"""
    built = _full_program()
    assert built.classical is not None
    assert {type(kind) for _, kind in built.classical.vars} == {BitType, FixedType, TimeType}
    assigns = [op.expr for op in built.classical.ops if type(op) is Assign]
    nodes = {type(node) for expr in assigns for node in (expr, expr.lhs, expr.rhs)}
    assert nodes == {Binary, Not, Var, Const}
    assert {type(op) for op in built.classical.ops} == {ReadFproc, Assign}
    dynamics = [item.dynamic for item in built.instructions if type(item) is Play]
    assert {item.field for item in dynamics if item} == {
        "phase",
        "amplitude",
        "frequency",
        "envelope",
    }
    tree = json.loads(_round_trip(built))
    plays = [item for item in tree["instructions"] if item["kind"] == "play"]
    assert plays[1]["dynamic"] == {
        "field": "envelope",
        "var": "eidx",
        "table": [
            {"shape": "gaussian", "rel_sigma": "4014000000000000"},
            {"shape": "constant"},
            {"shape": "drag", "rel_sigma": "4014000000000000", "beta_ns": "3fe6666666666666"},
        ],
    }
    assert tree["classical"]["ops"][2] == {
        "kind": "read_fproc",
        "at_ns": 1000,
        "dest": "t",
        "fproc": {"kind": "extern", "key": "clock"},
        "source": None,
    }


def _v2_tree() -> dict[str, Any]:
    """真实 0.2 文档的 JSON 树。"""
    return json.loads(dump_pulse_program(_full_program()))


def _without_dynamics(tree: dict[str, Any]) -> dict[str, Any]:
    for item in tree["instructions"]:
        if item["kind"] == "play":
            item["dynamic"] = None
    return tree


def _v1_with_section() -> dict[str, Any]:
    tree = json.loads(GOLDEN)
    tree["classical"] = _v2_tree()["classical"]
    return tree


def _v2_empty_section() -> dict[str, Any]:
    tree = _without_dynamics(_v2_tree())
    tree["classical"] = dict(vars=[], ops=[], tracked_frames=[], predicates=[])
    return tree


def _v2_without_section() -> dict[str, Any]:
    tree = _v2_tree()
    del tree["classical"]
    return tree


def _v2_declared_only() -> dict[str, Any]:
    tree = _without_dynamics(_v2_tree())
    tree["classical"] = dict(
        vars=[{"name": "x", "type": {"kind": "bit"}}], ops=[], tracked_frames=[], predicates=[]
    )
    return tree


def v2_bit_tree() -> dict[str, Any]:
    """手写的合法 0.2 文档：以存档 0.1 金值文档为基，段只含比特类型，不经被测编码器。"""
    tree = _without_dynamics(json.loads(GOLDEN))
    bit = {"kind": "bit"}
    tree["schema"] = V2
    tree["classical"] = dict(
        vars=[{"name": "x", "type": bit}],
        ops=[
            {
                "kind": "assign",
                "at_ns": 0,
                "dest": "x",
                "expr": {"kind": "const", "value": 1, "type": bit},
                "source": None,
            }
        ],
        tracked_frames=[],
        predicates=[],
    )
    return tree


@pytest.mark.parametrize(
    ("build", "code", "path"),
    [
        pytest.param(_v1_with_section, "KEYS", "", id="v1-with-section"),
        pytest.param(_v2_empty_section, "NON_CANONICAL", "/classical", id="v2-empty-section"),
        pytest.param(_v2_without_section, "KEYS", "", id="v2-without-section"),
        pytest.param(_v2_declared_only, "UNUSED_VAR", "/classical/vars/0", id="v2-declared-only"),
    ],
)
def test_classical_documents_reject(
    build: Callable[[], dict[str, Any]], code: str, path: str
) -> None:
    """每份文档相对合法文档只改一处，由对应规则拒收。"""
    rejects(code, path, load_pulse_program, json.dumps(build()).encode())


@pytest.mark.parametrize(
    ("kind", "code", "path"),
    [
        pytest.param({"kind": "word"}, "KIND", "/classical/vars/0/type/kind", id="unknown-kind"),
        pytest.param(
            {"kind": "time", "width": True}, "JSON_TYPE", "/classical/vars/0/type/width", id="bool"
        ),
        pytest.param(
            {"kind": "time", "width": 0}, "CLASSICAL_RECORD", "/classical/vars/0/type", id="zero"
        ),
    ],
)
def test_classical_records_decode_strictly(kind: dict[str, Any], code: str, path: str) -> None:
    """经典类型记录按标签、JSON 类型与构造检查严格解码，错误都是诊断而非裸异常。"""
    tree = v2_bit_tree()
    tree["classical"]["vars"][0]["type"] = kind
    rejects(code, path, load_pulse_program, json.dumps(tree).encode())
