# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""目标字段宽度与值域检查。

每个拒收用例先给出合法正控，再只改变目标条件。程序与表达式全部手写。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest

from _pulse_fixtures import FLAT, GAUSS, play, program, rejects
from qaiji.core.classical_expr import (
    Binary,
    BitType,
    ClassicalType,
    Const,
    FixedType,
    FprocRegister,
    TimeType,
    Var,
)
from qaiji.core.pulse import (
    Assign,
    ClassicalSection,
    DynamicParam,
    FieldSpec,
    PulseProgramIR,
    ReadFproc,
    check_field_widths,
)
from qaiji.core.pulse.model import PULSE_SCHEMA_CLASSICAL

Q15 = FixedType(16, 15)
# 实数值域 [-2, 2)：幅度变量必须靠写入来证明落在 [-1, 1]。
Q14 = FixedType(16, 14)
TURNS = FixedType(17, 17, signed=False)
INDEX2 = FixedType(2, 0, signed=False)
TARGET = {
    "phase": FieldSpec(width=17, modular=True),
    "frequency": FieldSpec(width=9),
    "amplitude": FieldSpec(width=16),
    "envelope": FieldSpec(width=2),
}


def _freqs(count: int) -> tuple[int, ...]:
    return tuple(5_000_000_000 + step for step in range(count))


def _read(dest: str) -> ReadFproc:
    return ReadFproc(at_ns=0, dest=dest, fproc=FprocRegister("extern", "e0"))


def _set(dest: str, expr: Any) -> Assign:
    return Assign(at_ns=0, dest=dest, expr=expr)


def _add(lhs: str, rhs: str) -> Binary:
    return Binary(op="ADD", lhs=Var(lhs), rhs=Var(rhs))


def _program(
    variables: Mapping[str, ClassicalType],
    ops: tuple[Any, ...] = (),
    dynamics: tuple[DynamicParam, ...] = (),
    tracked: tuple[tuple[str, str], ...] = (),
) -> PulseProgramIR:
    """d0 上依次放带动态参数的 Play，经典段只含给定的变量、写入与追踪帧。"""
    plays = [play(start_ns=40 * index, dynamic=item) for index, item in enumerate(dynamics)]
    section = ClassicalSection(
        vars=tuple(sorted(variables.items())), ops=ops, tracked_frames=tracked, predicates=()
    )
    return program(plays, classical=section, schema=PULSE_SCHEMA_CLASSICAL)


def _single(kind: ClassicalType, field: str, table: Any = None, ops: tuple[Any, ...] = ()) -> Any:
    """只含变量 v 与一个动态参数的程序。"""
    dynamic = DynamicParam(field=field, var="v", table=table)
    return _program({"v": kind}, ops, (dynamic,))


def test_matching_widths_pass_and_modular_uses_are_recorded() -> None:
    built = _program(
        {"amp": Q15, "e": INDEX2, "f": FixedType(9, 0, signed=False), "ph": TURNS, "tr": TURNS},
        ops=(_read("amp"), _set("f", Const(2, FixedType(9, 0, signed=False)))),
        dynamics=(
            DynamicParam(field="amplitude", var="amp"),
            DynamicParam(field="frequency", var="f", table=_freqs(3)),
            DynamicParam(field="phase", var="ph"),
            DynamicParam(field="envelope", var="e", table=(GAUSS, FLAT, GAUSS, FLAT)),
        ),
        tracked=(("d1", "tr"),),
    )
    # 相位变量未写入、值域为全范围，取模字段仍不做值域检查。
    assert check_field_widths(built, TARGET) == (
        "/instructions/2/dynamic",
        "/classical/tracked_frames/0/1",
    )


def test_program_without_classical_features_has_no_uses() -> None:
    assert check_field_widths(program([play()]), TARGET) == ()


@pytest.mark.parametrize(
    ("good", "bad", "field", "table"),
    [
        pytest.param(Q15, FixedType(17, 15), "amplitude", None, id="fixed"),
        pytest.param(Q15, FixedType(15, 14), "amplitude", None, id="fixed-narrow"),
        pytest.param(TimeType(9), TimeType(10), "frequency", _freqs(512), id="time"),
        pytest.param(TURNS, FixedType(18, 18, signed=False), "phase", None, id="phase-modular"),
    ],
)
def test_one_extra_bit_is_rejected(
    good: ClassicalType, bad: ClassicalType, field: str, table: Any
) -> None:
    """变量先写入 0，值域可证；坏程序只违反宽度规则。"""

    def build(kind: ClassicalType) -> PulseProgramIR:
        return _single(kind, field, table, (_set("v", Const(0, kind)),))

    check_field_widths(build(good), TARGET)
    rejects("FIELD_WIDTH", "/instructions/0/dynamic/var", check_field_widths, build(bad), TARGET)


def test_bit_variable_needs_a_one_bit_field() -> None:
    """比特宽度恒为 1，不能超宽；与 2 位字段相差 1 位时同样拒收。"""
    built = _single(BitType(), "frequency", _freqs(2))
    check_field_widths(built, {"frequency": FieldSpec(width=1)})
    rejects(
        "FIELD_WIDTH",
        "/instructions/0/dynamic/var",
        check_field_widths,
        built,
        {"frequency": FieldSpec(width=2)},
    )


def test_tracked_frame_phase_var_is_checked() -> None:
    def build(kind: ClassicalType) -> PulseProgramIR:
        return _program({"tr": kind}, tracked=(("d1", "tr"),))

    assert check_field_widths(build(TURNS), TARGET) == ("/classical/tracked_frames/0/1",)
    rejects(
        "FIELD_WIDTH",
        "/classical/tracked_frames/0/1",
        check_field_widths,
        build(FixedType(18, 18, signed=False)),
        TARGET,
    )


def test_undescribed_field_is_rejected() -> None:
    built = _single(TURNS, "phase")
    check_field_widths(built, TARGET)
    fields = {key: value for key, value in TARGET.items() if key != "phase"}
    rejects("FIELD_SPEC", "/instructions/0/dynamic", check_field_widths, built, fields)


@pytest.mark.parametrize(
    ("built", "path"),
    [
        pytest.param(_single(TURNS, "phase"), "/instructions/0/dynamic", id="play"),
        pytest.param(
            _program({"tr": TURNS}, tracked=(("d1", "tr"),)),
            "/classical/tracked_frames/0/1",
            id="tracked-frame",
        ),
    ],
)
def test_phase_field_must_be_modular(built: PulseProgramIR, path: str) -> None:
    """相位字段按设计取模。目标把它描述为非取模时报错，两条相位用途路径各测一次。"""
    check_field_widths(built, TARGET)
    fields = TARGET | {"phase": FieldSpec(width=17, modular=False)}
    rejects("FIELD_SPEC", path, check_field_widths, built, fields)


@pytest.mark.parametrize(
    ("ops", "code"),
    [
        pytest.param((_set("v", Const(16384, Q14)),), None, id="plus-one"),
        pytest.param((_set("v", Const(-16384, Q14)),), None, id="minus-one"),
        pytest.param((_set("v", Const(16385, Q14)),), "FIELD_RANGE", id="above-one"),
        pytest.param((), "FIELD_RANGE", id="unwritten"),
        pytest.param((_read("v"),), "FIELD_RANGE", id="read"),
        pytest.param(
            (_set("v", Const(100, Q14)), _set("v", Const(16385, Q14))),
            "FIELD_RANGE",
            id="second-write",
        ),
    ],
)
def test_amplitude_range_needs_proof(ops: tuple[Any, ...], code: str | None) -> None:
    built = _single(Q14, "amplitude", ops=ops)
    if code is None:
        assert check_field_widths(built, TARGET) == ()
    else:
        rejects(code, "/instructions/0/dynamic/var", check_field_widths, built, TARGET)


@pytest.mark.parametrize(
    ("x_write", "code"),
    [
        pytest.param(_set("x", Const(8192, Q14)), None, id="proven"),
        pytest.param(_set("x", Const(8193, Q14)), "FIELD_RANGE", id="overflow"),
        pytest.param(_read("x"), "FIELD_RANGE", id="unproven"),
    ],
)
def test_amplitude_range_follows_inputs(x_write: Any, code: str | None) -> None:
    """v = x + x 列在 x 的写入之后，值域由 x 的写入推出。"""
    dynamic = DynamicParam(field="amplitude", var="v")
    built = _program({"v": Q14, "x": Q14}, (x_write, _set("v", _add("x", "x"))), (dynamic,))
    if code is None:
        assert check_field_widths(built, TARGET) == ()
    else:
        rejects(code, "/instructions/0/dynamic/var", check_field_widths, built, TARGET)


@pytest.mark.parametrize("field", ["frequency", "envelope"])
def test_index_range_must_fit_table(field: str) -> None:
    def table(count: int) -> tuple[Any, ...]:
        return _freqs(count) if field == "frequency" else (GAUSS,) * count

    fields = {field: FieldSpec(width=2)}
    check_field_widths(_single(INDEX2, field, table(4)), fields)
    check_field_widths(_single(INDEX2, field, table(3), (_set("v", Const(2, INDEX2)),)), fields)
    rejects(
        "FIELD_RANGE",
        "/instructions/0/dynamic/var",
        check_field_widths,
        _single(INDEX2, field, table(3)),
        fields,
    )


def test_index_overflow_falls_back_to_declared_range() -> None:
    """有符号 3 位下标 y + y 的数学区间 [0, 6] 在表内，但求值回绕到负数。"""
    signed3 = FixedType(3, 0)
    fields = {"frequency": FieldSpec(width=3)}

    def build(y: int) -> PulseProgramIR:
        dynamic = DynamicParam(field="frequency", var="v", table=_freqs(8))
        ops = (_set("y", Const(y, signed3)), _set("v", _add("y", "y")))
        return _program({"v": signed3, "y": signed3}, ops, (dynamic,))

    check_field_widths(build(1), fields)
    rejects("FIELD_RANGE", "/instructions/0/dynamic/var", check_field_widths, build(3), fields)


@pytest.mark.parametrize(
    ("ops", "code"),
    [
        pytest.param(
            (Assign(at_ns=100, dest="v", expr=Const(100, Q14)),),
            "FIELD_RANGE",
            id="play-before-write",
        ),
        pytest.param(
            (_set("v", _add("x", "x")), _set("x", Const(8192, Q14))),
            "FIELD_RANGE",
            id="read-listed-before-write",
        ),
        pytest.param(
            (
                _set("x", Const(1, Q14)),
                _set("v", Binary(op="ADD", lhs=Var("x"), rhs=Const(-16385, Q14))),
            ),
            None,
            id="no-zero-initial",
        ),
    ],
)
def test_initial_register_value_is_unknown(ops: tuple[Any, ...], code: str | None) -> None:
    """寄存器可能保留上一次运行的值：看不见任何写入的读取取声明全范围。

    ``Play`` 在 0 ns 读 ``v``，看见 ``at_ns`` 不晚于读取时刻的写入。``Assign`` 只看见列表中
    排在它前面的写入：同刻列在 ``x`` 写入之前的 ``v = x + x`` 读到 ``x`` 的未知初值。
    """
    names = {op.dest for op in ops}
    built = _program(
        {name: Q14 for name in names | {"v"}}, ops, (DynamicParam(field="amplitude", var="v"),)
    )
    if code is None:
        assert check_field_widths(built, TARGET) == ()
    else:
        rejects(code, "/instructions/0/dynamic/var", check_field_widths, built, TARGET)


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        pytest.param({"width": 0}, "/width", id="zero"),
        pytest.param({"width": True}, "/width", id="bool"),
        pytest.param({"width": "16"}, "/width", id="text"),
        pytest.param({"modular": 1}, "/modular", id="modular-int"),
    ],
)
def test_field_spec_checks_its_values(changes: dict[str, Any], path: str) -> None:
    assert FieldSpec(width=16).modular is False
    rejects("FIELD_SPEC", path, lambda: FieldSpec(**({"width": 16} | changes)))
