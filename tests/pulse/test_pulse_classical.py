# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""L1 经典段、动态参数与构造检查。

每个拒收用例相对合法基线只违反一条规则。基线先作为正控构造成功。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from _pulse_fixtures import GAUSS, acquire, play, program, rejects
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, FprocRegister, Not, Var
from qaiji.core.pulse import (
    Assign,
    ClassicalSection,
    DynamicParam,
    Play,
    PulseProgramIR,
    ReadFproc,
)
from qaiji.core.pulse.model import PULSE_SCHEMA_CLASSICAL, _has_classical_features

BIT = BitType()
AMP = FixedType(16, 15)
TURNS = FixedType(16, 16, signed=False)
VARS = (("amp", AMP), ("m", BIT), ("n", BIT), ("ph", TURNS))


def _read(**changes: Any) -> ReadFproc:
    key = changes.pop("key", "m0")
    values: dict[str, Any] = dict(at_ns=1000, dest="m", fproc=FprocRegister("measurement", key))
    return ReadFproc(**(values | changes))


def _assign(**changes: Any) -> Assign:
    values: dict[str, Any] = dict(at_ns=1000, dest="n", expr=Not(Var("m")))
    return Assign(**(values | changes))


def _section(**changes: Any) -> ClassicalSection:
    values: dict[str, Any] = dict(
        vars=VARS,
        ops=(_read(), _assign()),
        tracked_frames=(("d1", "ph"),),
        predicates=(("c0", "n"),),
    )
    return ClassicalSection(**(values | changes))


def _classical_program(
    *, frame: str = "d0", var: str = "amp", schema: str = PULSE_SCHEMA_CLASSICAL, **section: Any
) -> PulseProgramIR:
    """基线：a0 采集 m0，d0 上的 Play 带幅度动态参数，条件 c0 读位变量 n。"""
    dynamic = DynamicParam(field="amplitude", var=var)
    return program(
        [acquire(), play(frame=frame, dynamic=dynamic)],
        [("c0", 1000, 2000)],
        classical=_section(**section),
        schema=schema,
    )


def test_baseline_program_carries_classical_features() -> None:
    built = _classical_program()
    assert built.classical == _section()
    assert built.instructions[1].dynamic == DynamicParam(field="amplitude", var="amp")
    assert _has_classical_features(built)
    assert not _has_classical_features(program([play()]))


def test_section_normalizes_sequences_to_tuples() -> None:
    listed = ClassicalSection(
        vars=[list(item) for item in VARS],
        ops=[_read(), _assign()],
        tracked_frames=[["d1", "ph"]],
        predicates=[["c0", "n"]],
    )
    assert listed == _section()
    assert type(listed.vars[0]) is tuple


def test_classical_program_needs_the_classical_schema_literal() -> None:
    rejects("SCHEMA", "/schema", lambda: _classical_program(schema="qaiji.pulse/0.1"))


def test_dynamic_play_on_tracked_frame_is_rejected() -> None:
    rejects("DYNAMIC_PARAM", "/instructions/1/dynamic", lambda: _classical_program(frame="d1"))


def test_undeclared_dynamic_var_is_rejected() -> None:
    rejects(
        "UNDECLARED_VAR",
        "/instructions/1/dynamic/var",
        lambda: _classical_program(var="ghost", vars=VARS[1:]),
    )


@pytest.mark.parametrize(
    ("changes", "path"),
    [
        ({"ops": (_read(), _assign(expr=Binary("XOR", Var("m"), Var("ghost"))))}, "/ops/1/expr"),
        ({"ops": (_read(), _assign(dest="ghost"))}, "/ops/1/dest"),
        ({"predicates": (("c0", "ghost"),)}, "/predicates/0/1"),
        ({"tracked_frames": (("d1", "ghost"),), "vars": VARS[:3]}, "/tracked_frames/0/1"),
    ],
    ids=["expr", "dest", "predicate", "tracked_frame"],
)
def test_undeclared_section_reference_is_rejected(changes: dict[str, Any], path: str) -> None:
    rejects("UNDECLARED_VAR", path, lambda: _section(**changes))


def test_unused_var_is_rejected() -> None:
    rejects(
        "UNUSED_VAR",
        "/classical/vars/4",
        lambda: _classical_program(vars=(*VARS, ("zz", BIT))),
    )


def test_assign_before_its_input_is_rejected() -> None:
    rejects("CLASSICAL_ORDER", "/ops/1/at_ns", lambda: _section(ops=(_read(), _assign(at_ns=999))))


def test_ops_must_be_sorted_by_time() -> None:
    """读者列在时间更早的写入之前：列表顺序与时间顺序冲突，按 ``ORDER`` 拒收。"""
    rejects("ORDER", "/ops/1/at_ns", lambda: _section(ops=(_assign(), _read(at_ns=500))))


def test_read_of_unknown_event_is_rejected() -> None:
    rejects(
        "FPROC_SOURCE",
        "/classical/ops/0/fproc",
        lambda: _classical_program(ops=(_read(key="m9"), _assign())),
    )


def test_empty_section_is_rejected() -> None:
    rejects(
        "NON_CANONICAL",
        "",
        lambda: ClassicalSection(vars=(), ops=(), tracked_frames=(), predicates=()),
    )


@pytest.mark.parametrize(
    ("changes", "code", "path"),
    [
        ({"tracked_frames": (("dx", "ph"),)}, "FRAME_REF", "/classical/tracked_frames/0/0"),
        ({"predicates": (("cx", "n"),)}, "CONDITION_REF", "/classical/predicates/0/0"),
    ],
    ids=["frame", "condition"],
)
def test_section_bindings_need_declared_targets(
    changes: dict[str, Any], code: str, path: str
) -> None:
    rejects(code, path, lambda: _classical_program(**changes))


def test_section_keys_are_unique_and_sorted() -> None:
    rejects("ORDER", "/vars/1", lambda: _section(vars=(VARS[1], VARS[0], *VARS[2:])))


@pytest.mark.parametrize(
    ("field", "table", "path"),
    [
        ("detuning", None, "/field"),
        ("frequency", None, "/table"),
        ("frequency", (), "/table"),
        ("envelope", (5,), "/table"),
        ("frequency", (GAUSS,), "/table"),
        ("amplitude", (1,), "/table"),
        ("phase", (GAUSS,), "/table"),
    ],
)
def test_dynamic_table_matches_field(field: str, table: Any, path: str) -> None:
    rejects("DYNAMIC_PARAM", path, lambda: DynamicParam(field=field, var="x", table=table))


def test_dynamic_tables_are_stored_as_tuples() -> None:
    frequency = DynamicParam(field="frequency", var="x", table=[5_000_000_000])
    assert frequency.table == (5_000_000_000,)
    assert DynamicParam(field="envelope", var="x", table=[GAUSS]).table == (GAUSS,)


@pytest.mark.parametrize(
    ("build", "path"),
    [
        (lambda: _read(fproc="m0"), "/fproc"),
        (lambda: _assign(expr=1), "/expr"),
        (lambda: _assign(expr=Not(1)), "/expr"),
        (lambda: play(dynamic="amp"), "/dynamic"),
        (lambda: _section(ops=(play(),)), "/ops/0"),
        (lambda: program(classical="x"), "/classical"),
    ],
    ids=["fproc", "expr", "nested_expr", "dynamic", "op", "classical"],
)
def test_classical_records_check_types(build: Callable[[], Any], path: str) -> None:
    rejects("TYPE", path, build)


@pytest.mark.parametrize(
    "const",
    [
        pytest.param(Const(1 << 100, FixedType(128, 0)), id="wide-signed"),
        pytest.param(Const(1 << 63, FixedType(64, 0, signed=False)), id="unsigned64-top"),
    ],
)
def test_constants_fit_the_interchange_integer(const: Const) -> None:
    """常量在自身类型内合法，但超出交换格式的 signed64 整数：构造即拒收，不等到解码。"""
    rejects("INTEGER", "/expr", lambda: _assign(expr=const))


def test_assign_expression_must_type_check() -> None:
    """比特与 16 位定点字相加：表达式推导不出类型。"""
    mixed = _assign(dest="amp", expr=Binary(op="ADD", lhs=Var("m"), rhs=Var("amp")))
    rejects("CLASSICAL_TYPE", "/ops/2/expr", lambda: _section(ops=(_read(), _assign(), mixed)))


def test_assign_type_must_match_dest() -> None:
    """表达式是 16 位定点字，写入的比特变量 ``n`` 类型不同。"""
    rejects(
        "CLASSICAL_TYPE",
        "/ops/1/expr",
        lambda: _section(ops=(_read(), _assign(expr=Const(1, AMP)))),
    )


def test_measurement_read_needs_a_bit_var() -> None:
    """测量结果是 1 位，读入 16 位定点变量即拒收。"""
    wide = _read(dest="amp")
    rejects("CLASSICAL_TYPE", "/ops/2/dest", lambda: _section(ops=(_read(), _assign(), wide)))


def test_predicate_needs_a_bit_var() -> None:
    rejects("CLASSICAL_TYPE", "/predicates/0/1", lambda: _section(predicates=(("c0", "amp"),)))


def test_play_without_dynamic_is_unchanged() -> None:
    assert play().dynamic is None
    assert isinstance(play(), Play)
    assert program([play()]).classical is None
