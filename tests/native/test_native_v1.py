# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""L2 谓词、经典变量与经典赋值的 JSON 往返，以及按特性选定的 schema 字面量。

输入文档都是手写的定值，不由被测代码生成。
"""

import json
from dataclasses import replace

import pytest

from qaiji.core.classical import ClassicalVar
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, Not, Var
from qaiji.core.native.errors import NativeInputError
from qaiji.core.native.model import NativeScheduleIR

V0 = "qaiji.native_schedule.v0"
V1 = "qaiji.native_schedule.v1"
_U2 = {"kind": "fixed", "width": 2, "frac_bits": 0, "signed": False}


def _op(kind, qubit, gate_index, start, duration, body_offset=None, condition_id=None):
    return {
        "kind": kind,
        "qubits": [qubit],
        "params": [0.5] if kind == "RX90" else [],
        "source": {"gate_index": gate_index, "body_offset": body_offset},
        "ordinal": 0,
        "start_ns": start,
        "duration_ns": duration,
        "resources": [f"q{qubit}"],
        "condition_id": condition_id,
    }


def _group(gate_index, start, body_offset=None, kind="MEASURE"):
    return {
        "source": {"gate_index": gate_index, "body_offset": body_offset},
        "rule_id": f"cz.v1.{kind}",
        "op_start": start,
        "op_stop": start + 1,
        "phase_rad": 0.0,
    }


def _event(index, ready):
    return {
        "event_id": f"m{index}",
        "source": {"gate_index": index, "body_offset": None},
        "operation_index": index,
        "qubit": index,
        "register_name": "r",
        "bit_index": index,
        "end_ns": ready - 10,
        "ready_ns": ready,
    }


def _var(name):
    return {"kind": "var", "name": name}


def _binary(op, lhs, rhs):
    return {"kind": "binary", "op": op, "lhs": lhs, "rhs": rhs}


_BOTH_READS = [{"bit_index": 0, "event_id": "m0"}, {"bit_index": 1, "event_id": "m1"}]


def v0_document():
    """两次测量写入 2 位寄存器 r，门 3 的条件体在 r == 3 时执行一个 RX90。"""
    return {
        "schema_version": V0,
        "ruleset_version": "qaiji.cz_basis.v1",
        "source_kernel_ref": "sha256:" + "b" * 64,
        "num_qubits": 2,
        "registers": [{"name": "r", "size": 2}],
        "operations": [
            _op("MEASURE", 0, 0, 0, 30),
            _op("MEASURE", 1, 1, 30, 30),
            _op("RX90", 1, 3, 70, 20, body_offset=0, condition_id="c3"),
        ],
        "groups": [_group(0, 0), _group(1, 1), _group(3, 2, body_offset=0, kind="RX90")],
        "events": [_event(0, 40), _event(1, 70)],
        "conditions": [
            {
                "condition_id": "c3",
                "gate_index": 3,
                "register_name": "r",
                "width": 2,
                "value": 3,
                "reads": list(_BOTH_READS),
                "op_start": 2,
                "op_stop": 3,
                "start_ns": 70,
                "end_ns": 90,
            }
        ],
        "end_ns": 90,
    }


def v1_document():
    """门 2 把 r[0] ^ r[1] 写入比特变量 s；门 3 的条件谓词为 r[0] ^ (not s)。"""
    document = v0_document()
    document["schema_version"] = V1
    document["classical_vars"] = [{"name": "s", "type": {"kind": "bit"}}]
    document["assignments"] = [
        {
            "gate_index": 2,
            "target": "s",
            "expr": _binary("XOR", _var("r[0]"), _var("r[1]")),
            "reads": [dict(read) for read in _BOTH_READS],
            "at_ns": 70,
        }
    ]
    document["tracked_qubits"] = []
    region = document["conditions"][0]
    for key in ("register_name", "width", "value"):
        del region[key]
    region["predicate"] = _binary("XOR", _var("r[0]"), {"kind": "not", "operand": _var("s")})
    region["reads"] = [{"bit_index": 0, "event_id": "m0"}]
    return document


def canonical(document):
    return json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def reject(document, code, path):
    with pytest.raises(NativeInputError) as caught:
        NativeScheduleIR.from_json(json.dumps(document))
    assert (caught.value.code, caught.value.path) == (code, path)


def test_v1_document_roundtrips_byte_for_byte():
    """谓词、经典变量与经典赋值都随 L2 往返，重编码与输入的规范字节一致。"""
    text = canonical(v1_document())
    schedule = NativeScheduleIR.from_json(text)
    assert schedule.schema_version == V1
    assert schedule.classical_vars == (ClassicalVar("s", BitType()),)
    assert schedule.conditions[0].predicate == Binary("XOR", Var("r[0]"), Not(Var("s")))
    assert schedule.conditions[0].register_name is None
    assert schedule.assignments[0].target == "s"
    assert schedule.assignments[0].expr == Binary("XOR", Var("r[0]"), Var("r[1]"))
    assert schedule.to_json() == text
    assert NativeScheduleIR.from_json(schedule.to_json()) == schedule


def test_schedule_without_features_keeps_v0_bytes():
    """不含经典特性的 L2 仍写 v0 字面量与旧字段集，字节与输入完全相同。"""
    text = canonical(v0_document())
    assert f'"schema_version":"{V0}"' in text
    schedule = NativeScheduleIR.from_json(text)
    assert schedule.schema_version == V0
    assert schedule.to_json() == text


def test_adding_a_feature_requires_v1():
    """在 Python 中给 v0 程序加入经典特性时报错，不静默升级字面量；显式取 v1 时接受。"""
    schedule = NativeScheduleIR.from_json(canonical(v0_document()))
    feature = (ClassicalVar("t", BitType()),)
    with pytest.raises(NativeInputError) as caught:
        replace(schedule, classical_vars=feature)
    assert (caught.value.code, caught.value.path) == ("SCHEMA", "$.schema_version")
    extended = replace(schedule, schema_version=V1, classical_vars=feature)
    assert extended.schema_version == V1
    assert '"classical_vars":[{"name":"t","type":{"kind":"bit"}}]' in extended.to_json()


def test_v1_document_without_features_is_non_canonical():
    """v1 文档不含任何新特性时拒收，保证一个程序只有一种编码。"""
    document = v0_document()
    document["schema_version"] = V1
    document["classical_vars"] = []
    document["assignments"] = []
    document["tracked_qubits"] = []
    reject(document, "NON_CANONICAL", "$.schema_version")


def test_field_set_follows_the_literal():
    """v0 文档不得带 v1 键；v1 文档不得缺 v1 键。"""
    with_v1_key = v0_document()
    with_v1_key["classical_vars"] = []
    reject(with_v1_key, "keys", "$")
    missing = v1_document()
    del missing["assignments"]
    reject(missing, "keys", "$")
    predicate_in_v0 = v0_document()
    predicate_in_v0["conditions"][0]["predicate"] = _var("r[0]")
    reject(predicate_in_v0, "keys", "$.conditions[0]")


@pytest.mark.parametrize(
    ("predicate", "reads"),
    [
        (_var("r[1]"), [{"bit_index": 1, "event_id": "m1"}]),
        (_binary("EQ", {"kind": "const", "value": 2, "type": _U2}, _var("r")), _BOTH_READS),
    ],
    ids=["bit_reference", "const_eq_register"],
)
def test_reducible_predicate_is_non_canonical(predicate, reads):
    """可归一为等值形式的谓词在 L2 拒收；正控为同位置的不可归一谓词（v1 文档本身）。"""
    document = v1_document()
    document["conditions"][0]["predicate"] = predicate
    document["conditions"][0]["reads"] = reads
    reject(document, "NON_CANONICAL", "$.conditions[0].predicate")


def test_classical_record_errors_are_diagnostics():
    """未知标签与经典构造器的异常都转为带路径的 NativeInputError。"""
    unknown = v1_document()
    unknown["classical_vars"][0]["type"] = {"kind": "float"}
    reject(unknown, "enum", "$.classical_vars[0].type.kind")
    empty_name = v1_document()
    empty_name["classical_vars"][0]["name"] = ""
    reject(empty_name, "classical_value", "$.classical_vars[0]")


def test_predicate_must_be_bit_typed():
    document = v1_document()
    document["conditions"][0]["predicate"] = _binary("ADD", _var("r"), _var("r"))
    document["conditions"][0]["reads"] = _BOTH_READS
    reject(document, "classical_type", "$.conditions[0].predicate")


def test_assignment_needs_a_declared_target_of_the_same_type():
    """目标 s 为比特；表达式改为 2 位寄存器 r（定点字）时类型不符，谓词保持合法。"""
    wrong_type = v1_document()
    wrong_type["assignments"][0]["expr"] = _var("r")
    reject(wrong_type, "classical_type", "$.assignments[0].expr")
    undeclared = v1_document()
    undeclared["assignments"][0]["target"] = "u"
    reject(undeclared, "classical_reference", "$.assignments[0].target")


def test_reads_list_each_referenced_register_bit():
    """谓词与赋值的 reads 须恰好列出引用的寄存器比特，按比特序排列。"""
    missing = v1_document()
    missing["conditions"][0]["reads"] = []
    reject(missing, "read_bits", "$.conditions[0].reads")
    reordered = v1_document()
    reordered["assignments"][0]["reads"].reverse()
    reject(reordered, "read_bits", "$.assignments[0].reads")
    wrong_event = v1_document()
    wrong_event["assignments"][0]["reads"][1]["event_id"] = "m0"
    reject(wrong_event, "read_bits", "$.assignments[0].reads[1]")


def test_predicate_and_register_value_are_exclusive():
    region = NativeScheduleIR.from_json(canonical(v1_document())).conditions[0]
    for changes in ({"register_name": "r", "width": 2, "value": 1}, {"predicate": None}):
        with pytest.raises(NativeInputError) as caught:
            replace(region, **changes)
        assert (caught.value.code, caught.value.path) == ("condition_form", "$.predicate")


def test_classical_variable_names_differ_from_registers():
    document = v1_document()
    document["classical_vars"].append({"name": "r", "type": {"kind": "bit"}})
    reject(document, "duplicate_register", "$.classical_vars[1].name")


def test_fixed_constant_round_trips():
    """常量携带的定点类型逐字段往返。"""
    document = v1_document()
    document["classical_vars"][0]["type"] = dict(_U2)
    document["assignments"][0]["expr"] = {"kind": "const", "value": 3, "type": dict(_U2)}
    document["assignments"][0]["reads"] = []
    document["conditions"][0]["predicate"] = _binary("LT", _var("s"), _var("r"))
    document["conditions"][0]["reads"] = _BOTH_READS
    schedule = NativeScheduleIR.from_json(canonical(document))
    assert schedule.assignments[0].expr == Const(3, FixedType(2, 0, signed=False))
    assert schedule.to_json() == canonical(document)


def tracked_document(qubits):
    """在 v0 文档中只加入追踪比特，不加入其他经典特性。"""
    document = v0_document()
    document["schema_version"] = V1
    document["classical_vars"] = []
    document["assignments"] = []
    document["tracked_qubits"] = qubits
    return document


def test_tracked_qubits_roundtrip_byte_for_byte():
    """只有追踪比特时也取 v1；重编码与输入的规范字节一致。"""
    text = canonical(tracked_document([0, 1]))
    schedule = NativeScheduleIR.from_json(text)
    assert schedule.tracked_qubits == (0, 1)
    assert schedule.to_json() == text


def test_tracked_qubits_require_v1():
    """给 v0 对象加入追踪比特时报错，不静默升级字面量。"""
    schedule = NativeScheduleIR.from_json(canonical(v0_document()))
    assert schedule.tracked_qubits == ()
    with pytest.raises(NativeInputError) as caught:
        replace(schedule, tracked_qubits=(1,))
    assert (caught.value.code, caught.value.path) == ("SCHEMA", "$.schema_version")


def test_tracked_qubits_key_follows_the_literal():
    """v0 文档不得带追踪比特的键，v1 文档不得缺这个键。"""
    in_v0 = v0_document()
    in_v0["tracked_qubits"] = []
    reject(in_v0, "keys", "$")
    # 用含谓词的文档：缺键时字面量仍合法，拒收只能来自键集检查。
    missing = v1_document()
    assert NativeScheduleIR.from_json(json.dumps(missing)).tracked_qubits == ()
    del missing["tracked_qubits"]
    reject(missing, "keys", "$")


@pytest.mark.parametrize(
    ("qubits", "code", "path"),
    [
        ([1, 0], "tracked_order", "$.tracked_qubits"),
        ([1, 1], "tracked_order", "$.tracked_qubits"),
        ([0, 2], "qubit_range", "$.tracked_qubits[1]"),
        ([True], "integer", "$.tracked_qubits[0]"),
    ],
)
def test_tracked_qubits_are_sorted_unique_and_in_range(qubits, code, path):
    """同一集合只有一种写法，每个元素都是程序中的比特。"""
    reject(tracked_document(qubits), code, path)
