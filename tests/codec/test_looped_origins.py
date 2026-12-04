# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""验证 ``ParsedLoopedQasm3.expand``：展开后的电路带逐位对齐的源码旁表与来源。"""

from __future__ import annotations

import dataclasses

import pytest

from qaiji.codec import OperationOrigin, parse_looped_qasm3, parse_qasm3

HEAD = 'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[4] q;\nbit[4] c;\nh q[0];\n'
TAIL = "c = measure q;\nif (c == 1) { x q[1]; h q; }\n"
# syndrome loop 的一轮：两次测量写同一个循环体寄存器，中间夹比特赋值，末尾按结果翻转辅助比特。
ROUND = (
    "  bit[2] s;\n  bit u;\n  bit t;\n"
    "  h q[3]; cz q[0], q[3]; cz q[3], q[1]; h q[3]; s[0] = measure q[3];\n"
    "  u = s[0];\n"
    "  h q[3]; cz q[1], q[3]; cz q[2], q[3]; h q[3]; s[1] = measure q[3];\n"
    "  t = u ^ s[1];\n"
    "  if (s[1] == 1) { x q[3]; }\n"
)
# 每轮操作的独立预期：构造名或门名，以及 origin 指向的源码文本（不含分号）。
ROUND_OPERATIONS = (
    ("h", "h q[3]"),
    ("cz", "cz q[0], q[3]"),
    ("cz", "cz q[3], q[1]"),
    ("h", "h q[3]"),
    ("measure", "s[0] = measure q[3]"),
    ("ClassicalAssignment", "u = s[0]"),
    ("h", "h q[3]"),
    ("cz", "cz q[1], q[3]"),
    ("cz", "cz q[2], q[3]"),
    ("h", "h q[3]"),
    ("measure", "s[1] = measure q[3]"),
    ("ClassicalAssignment", "t = u ^ s[1]"),
    ("if", "if (s[1] == 1) { x q[3]; }"),
)
# 版本头不是语句。循环前有 include、qubit、bit、h 四条语句。
LOOP_STATEMENT_INDEX = 4


def syndrome_loop(rounds: int) -> str:
    return HEAD + f"for int r in [1:{rounds}] {{\n{ROUND}}}\n" + TAIL


def loop_free_twin(rounds: int) -> str:
    """把循环换成同样行数的寄存器声明：语句序号与行号不变，声明不产生操作。"""
    loop = f"for int r in [1:{rounds}] {{\n{ROUND}}}\n"
    return HEAD + "bit[1] pad;" + "\n" * loop.count("\n") + TAIL


MIXED = (
    "OPENQASM 3.0;\n"
    'include "stdgates.inc";\n'
    "qubit[3] q;\n"
    "bit[3] c;\n"
    "CX q[0], q[1]; ccx q[0], q[1], q[2];\n"
    "rz(π) q[2];\n"
    "c = measure q;\n"
    "if (c == 1) { x q[1]; h q; }\n"
)
LOOP_FREE = {
    "mixed": MIXED,
    "single": "qubit q; x q;",
    "bit-variable": (
        "qubit[2] q;\nbit[2] c;\nc[0] = measure q[0];\nbit v = c[0];\nv = v ^ c[0];\nh q;\n"
    ),
}
LOOPED = {
    "syndrome-1": syndrome_loop(1),
    "syndrome-2": syndrome_loop(2),
    "syndrome-3": syndrome_loop(3),
    "while": "OPENQASM 3.0;\nqubit[4] q;\nint i = 0;\nwhile (i < 2) { x q[i]; i += 1; }\n",
    "broadcast": "qubit[2] q;\nbit[2] c;\nfor int i in [0:1] { h q; c[i] = measure q[i]; }\n",
    "initializer": (
        "qubit[2] q;\nbit[2] c;\nfor int i in [0:1] { c[i] = measure q[i]; bit v = c[0]; }\n"
    ),
    "empty-range": "qubit[2] q;\nfor int i in [1:0] { x q[i]; }\nx q[0];\n",
}


def _source_text(src: str, origin: OperationOrigin) -> str:
    """按闭区间 code point 坐标切出 origin 指向的文本，去掉末尾分号。"""
    lines = src.split("\n")
    if origin.line == origin.end_line:
        text = lines[origin.line - 1][origin.column - 1 : origin.end_column]
    else:
        head = lines[origin.line - 1][origin.column - 1 :]
        middle = lines[origin.line : origin.end_line - 1]
        tail = lines[origin.end_line - 1][: origin.end_column]
        text = "\n".join([head, *middle, tail])
    return text.rstrip(";")


@pytest.mark.parametrize("src", LOOP_FREE.values(), ids=LOOP_FREE.keys())
def test_loop_free_expand_equals_strict_parse(src):
    """不含循环的程序：展开结果与 ``parse_qasm3`` 的电路、旁表与版本逐项相同。"""
    strict = parse_qasm3(src)
    parsed, provenance = parse_looped_qasm3(src).expand()
    assert parsed.circuit == strict.circuit
    assert parsed.origins == strict.origins
    assert parsed.declared_version == strict.declared_version
    assert len(provenance) == len(strict.circuit.gates)
    # 正控：夹具确实含条件体 origin，旁表比较能看见条件体。
    if src is MIXED:
        assert strict.origins[-1].body


@pytest.mark.parametrize("src", LOOPED.values(), ids=LOOPED.keys())
def test_expand_matches_circuit_expansion(src):
    """含循环的程序：电路与来源等于循环电路的展开，旁表与操作逐位对齐。"""
    looped = parse_looped_qasm3(src)
    reference = looped.circuit.expand()
    parsed, provenance = looped.expand()
    assert parsed.circuit == reference.circuit
    assert provenance == reference.provenance
    assert len(parsed.origins) == len(parsed.circuit.gates)
    assert parsed.declared_version == looped.declared_version


@pytest.mark.parametrize("rounds", [1, 2, 3])
def test_body_origins_repeat_per_iteration(rounds):
    """循环体的每个操作在每一轮都带体语句的 origin。条件保留条件体的 origin。"""
    src = syndrome_loop(rounds)
    parsed, provenance = parse_looped_qasm3(src).expand()
    begin = next(i for i, item in enumerate(provenance) if item.iteration is not None)
    width = len(ROUND_OPERATIONS)
    assert [item.iteration for item in provenance[begin : begin + rounds * width]] == [
        k for k in range(rounds) for _ in range(width)
    ]
    segments = [parsed.origins[begin + k * width : begin + (k + 1) * width] for k in range(rounds)]
    for segment in segments:
        assert segment == segments[0]
        assert [(o.raw_name, _source_text(src, o)) for o in segment] == list(ROUND_OPERATIONS)
        assert {o.statement_index for o in segment} == {LOOP_STATEMENT_INDEX}
        assert all(o.broadcast_index == 0 and o.expansion_index == 0 for o in segment)
        body = segment[-1].body
        assert [(o.raw_name, _source_text(src, o)) for o in body] == [("x", "x q[3]")]
        assert body[0].line == segment[-1].line


@pytest.mark.parametrize("rounds", [1, 2, 3])
def test_outside_origins_match_loop_free_twin(rounds):
    """循环之外的操作保留 ``parse_qasm3`` 对无循环孪生程序给出的 origin。"""
    parsed, provenance = parse_looped_qasm3(syndrome_loop(rounds)).expand()
    twin = parse_qasm3(loop_free_twin(rounds)).origins
    outside = [
        origin
        for origin, item in zip(parsed.origins, provenance, strict=True)
        if item.iteration is None
    ]
    assert outside == list(twin)
    assert twin[-1].body and twin[-1].raw_name == "if"


def test_origins_stay_out_of_looped_equality():
    """旁表是元数据：两个只差旁表的循环解析结果相等。"""
    looped = parse_looped_qasm3(syndrome_loop(2))
    stripped = dataclasses.replace(looped, origins=())
    assert looped.origins
    assert stripped == looped
    assert "origins" not in repr(looped)


def test_length_mismatch_is_rejected():
    """旁表长度与展开后的操作数不一致时拒收，不返回错位的旁表。"""
    looped = parse_looped_qasm3(syndrome_loop(1))
    with pytest.raises(ValueError, match="origins"):
        dataclasses.replace(looped, origins=looped.origins[:-1]).expand()
