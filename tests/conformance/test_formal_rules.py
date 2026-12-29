# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""逐项比对 Python 规则与 Lean 证明的导出表。

`proofs/rules.json` 由 `bash proofs/check.sh` 从 Lean 的定义导出。证明以同一份定义为对象。
本文件比对源门矩阵、CZ 模板、条件体改写与保持性判决。测试只用 Python，不需要 Lean。

表中的角度是 4 个有理数，次序为 π 与 3 个参数的系数。表是有限取样。
比对通过不证明两侧处处相同。
"""

from __future__ import annotations

import cmath
import copy
import dataclasses
import hashlib
import itertools
import json
import math
import re
import shutil
from fractions import Fraction
from functools import partial
from pathlib import Path

import pytest

from qaiji.core import gate_matrix
from qaiji.core.circuit import PARAM_REQUIREMENTS, TWO_QUBIT_GATES, Circuit, Gate, GateType
from qaiji.core.classical import (
    ClassicalAssign,
    ClassicalBit,
    ClassicalRegister,
    ClassicalVar,
    Conditional,
    Measure,
)
from qaiji.core.classical_expr import BitType, Var
from qaiji.core.native import rules
from qaiji.core.native.model import SourceLocation
from qaiji.core.semantics import preservation
from qaiji.core.semantics.types import EquivLevel

ROOT = Path(__file__).resolve().parents[2]
PROOFS = ROOT / "proofs"
RULES = PROOFS / "rules.json"
PROJECT_FILES = ("lakefile.toml", "lake-manifest.json", "lean-toolchain")
HALF_PI = math.pi / 2

# 表中的局部比特 0、1 换成 3、2。写死的下标与排序在比特 (0, 1) 上不会失败。
QUBITS = (3, 2)

# 模板的分支按位选择，所以取 ±π/2 两侧的相邻浮点数。绝对值大于 π 的点用来发现 RZ 折返。
TEMPLATE_SAMPLES = {
    "zero": (0.0, -0.0),
    "generic": (
        *(0.7, -2.3, 4.0, -7.5, 5e-324),
        *(math.nextafter(sign * HALF_PI, end) for sign in (1, -1) for end in (0, 9 * sign)),
    ),
    "nonzero": (0.3, -1.9, 4.0, -7.5, 5e-324, HALF_PI),
    "free": (0.7, -2.3, 4.0, -7.5, 0.0, HALF_PI),
}

# 条件体的取样点是二进制小数，所以帧的加减没有舍入。
SEQUENCE_SAMPLES = ((0.75, -1.25, 2.5), (-0.5, 3.0, 1.125), (4.5, -7.25, 8.0))

# `generic` 不得取 4.5：U3 在 (4.5, -1.5, -3.0) 处净帧为 0，正确实现会失败。
CONDITIONAL_SAMPLES = {
    "zero": (0.0, -0.0),
    "generic": (0.75, -2.5, 5.25),
    "nonzero": (0.125, -1.5, -7.25),
    "free": (0.75, -2.5, 5.25),
}


# ── 读取与角度 ─────────────────────────────────────────────────────


def load_tables(path):
    """读取导出表。文件缺失时测试失败，不跳过。"""
    if not path.is_file():
        pytest.fail(f"{path} does not exist. Run `bash proofs/check.sh` to export it.")
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def tables():
    """导出表。在 fixture 中读取，所以文件缺失不会中断收集。"""
    return load_tables(RULES)


def is_bare(angle):
    """角度恰好是 1 个参数，没有 π 项，系数为 1。"""
    return angle[0] == 0 and [c for c in angle[1:] if c != 0] == [1]


def evaluate(angle, params):
    """求角度的浮点值。单个参数原样返回，所以保留零的符号。"""
    if is_bare(angle):
        return params[angle[1:].index(1)]
    terms = [float(Fraction(angle[0])) * math.pi] if angle[0] != 0 else []
    terms += [float(Fraction(c)) * x for c, x in zip(angle[1:], params, strict=True) if c != 0]
    return math.fsum(terms)


# ── 源门矩阵与模板 ─────────────────────────────────────────────────


def compare_sources(tables):
    """逐元比对源门矩阵。只用绝对误差，因为矩阵含零元。"""
    for row in tables["sources"]:
        kind = GateType(row["gate"])
        # 比特取降序，用来发现按下标大小选择控制位的错误。矩阵以门的第 1 个比特为高位。
        count, qubits = PARAM_REQUIREMENTS[kind][1], (1, 0) if kind in TWO_QUBIT_GATES else (0,)
        # 最后 1 组的绝对值都大于 π，用来发现转角折返。
        for params in ((0.7, -1.3, 2.1), (-2.9, 0.4, 1.7), (4.0, -5.5, 6.0)):
            got = gate_matrix.source_operator(Gate(kind, qubits, params[:count]))
            shape = [len(line) for line in row["matrix"]]
            assert [len(line) for line in got] == shape, f"{row['gate']}: matrix shape"
            for i, line in enumerate(row["matrix"]):
                for j, terms in enumerate(line):
                    want = sum(
                        float(Fraction(c)) * cmath.exp(1j * evaluate(a, params)) for c, a in terms
                    )
                    error = abs(got[i][j] - want)
                    assert error <= 1e-12, f"{row['gate']}: matrix element ({i}, {j}) at {params}"


def test_source_matrices_match(tables):
    """源门矩阵与证明所用的矩阵相同。"""
    compare_sources(tables)


def sample_points(row, samples):
    """返回 1 种形式的取样点。`samples` 给出每个分支的取样值。"""
    axes = [samples["free"]] * PARAM_REQUIREMENTS[GateType(row["gate"])][1]
    for name, axis, *value in row["when"]:
        axes[axis] = (float(Fraction(value[0])) * math.pi,) if value else samples[name]
    points = [(*point, 0.0, 0.0, 0.0)[:3] for point in itertools.product(*axes)]
    # RX、RY 的 ±π/2 形式只对应 1 个浮点数，无参数的门没有可变的参数。其余形式至少取 2 点。
    single = not axes or (len(axes) == 1 and row["when"] and row["when"][0][0] == "eq_pi")
    distinct = len({tuple(x.hex() for x in point) for point in points})
    enough = distinct == 1 if single else distinct >= 2
    assert enough, f"{row['gate']} {row['when']}: {distinct} sample points"
    return points


def place(qubits):
    """把表中的局部比特换成取样比特。"""
    return [QUBITS[q] for q in qubits]


def compare_slots(label, got, want, params, axis_tolerance=None):
    """逐槽比对种类、比特与角度。给出 `axis_tolerance` 时，RX90 的轴相位按 2π 取模。"""
    shape = [(kind, list(qubits), len(angles)) for kind, qubits, angles in got]
    expected = [(kind, place(qubits), len(angles)) for kind, qubits, *angles in want]
    assert shape == expected, f"{label}: slots {shape} != {expected} at {params}"
    for index, ((kind, _, values), slot) in enumerate(zip(got, want, strict=True)):
        for value, angle in zip(values, slot[2:], strict=True):
            target = evaluate(angle, params)
            if kind == "RX90" and axis_tolerance is not None:
                same = abs(math.remainder(value - target, math.tau)) <= axis_tolerance
            elif is_bare(angle):
                same = value.hex() == target.hex()
            else:
                same = abs(value - target) <= 1e-15
            assert same, f"{label}: {kind} angle in slot {index}: {value} != {target} at {params}"


def compare_phase(label, got, angle, params):
    """比对登记相位。相位不取模。"""
    want = evaluate(angle, params)
    assert abs(got - want) <= 1e-15, f"{label}: phase {got} != {want} at {params}"


def compare_templates(tables):
    """在每种形式的取样点上比对模板槽与登记相位。"""
    for row in tables["templates"]:
        kind, label = GateType(row["gate"]), f"{row['gate']} {row['when']}"
        count, qubits = PARAM_REQUIREMENTS[kind][1], QUBITS[: 1 + (kind in TWO_QUBIT_GATES)]
        for params in sample_points(row, TEMPLATE_SAMPLES):
            slots = rules._gate_slots(kind, qubits, params[:count])
            compare_slots(label, slots, row["slots"], params)
            compare_phase(label, rules._phase(kind, params[:count], False), row["phase"], params)


def test_templates_match(tables):
    """40 种形式的槽、参数与登记相位都与证明所用的模板相同。"""
    compare_templates(tables)


def compare_forms(tables):
    """要求每个参数点恰好满足 1 种形式的条件。"""
    holds = {
        "zero": lambda x: x == 0,
        "nonzero": lambda x: x != 0,
        "generic": lambda x: x not in (0, HALF_PI, -HALF_PI),
        "eq_pi": lambda x, value: x == float(Fraction(value)) * math.pi,
    }
    grid = (0.0, -0.0, HALF_PI, -HALF_PI, math.nextafter(HALF_PI, 0), 0.7)
    for kind in GateType:
        forms = [row["when"] for row in tables["templates"] if row["gate"] == kind.value]
        for params in itertools.product(grid, repeat=3):
            hits = sum(
                all(holds[name](params[axis], *value) for name, axis, *value in when)
                for when in forms
            )
            assert hits == 1, f"{kind.value}: {hits} forms at {params}"


def test_each_parameter_point_has_one_form(tables):
    """形式的条件互斥，并覆盖一般点与边界点。"""
    compare_forms(tables)


# ── 条件体改写 ─────────────────────────────────────────────────────


def compare_rewrites(tables):
    """比对长度不超过 3 的槽序列在每个追踪集合上的改写结果。"""
    for before, tracked, after in tables["rewrites"]:
        label = f"{before} tracked={tracked}"
        for params in SEQUENCE_SAMPLES:
            specs = tuple(
                (kind, tuple(place(qubits)), tuple(evaluate(a, params) for a in angles))
                for kind, qubits, *angles in before
            )
            got = rules._frame_free(specs, QUBITS, tuple(place(tracked)))
            compare_slots(label, got, after, params, axis_tolerance=1e-14)
            if after == [["RZ", [0], [0, 0, 0, 0]]]:
                zero = got[0][2][0]
                assert zero.hex() == (0.0).hex(), f"{label}: placeholder is RZ({zero})"


def test_rewrites_match(tables):
    """条件体的帧改写与证明所用的改写相同，占位槽是 RZ(+0.0)。"""
    compare_rewrites(tables)


def compare_conditionals(tables):
    """比对条件体中整个门的槽与登记相位。"""
    for row in tables["conditionals"]:
        kind = GateType(row["gate"])
        label = f"{row['gate']} {row['when']} tracked={row['tracked']}"
        count, qubits = PARAM_REQUIREMENTS[kind][1], QUBITS[: 1 + (kind in TWO_QUBIT_GATES)]
        points = sample_points(row, CONDITIONAL_SAMPLES)
        # 体内的每个门都要改写，所以取首个位置与 1 个非零位置。
        for offset, (first, second, third) in itertools.product((0, 1), points):
            # 第 3 个参数乘以 2，使 U3 的净帧不为 0。净帧为 0 时没有尾部，与表中的形式不同。
            params = (first, second, 2 * third)
            gate = Gate(kind, qubits, params[:count])
            source = SourceLocation(gate_index=0, body_offset=offset)
            group = rules._group(gate, source, tuple(place(row["tracked"])))
            slots = [(op.kind, op.qubits, op.params) for op in group.operations]
            compare_slots(label, slots, row["slots"], params, axis_tolerance=2e-14)
            compare_phase(label, group.phase_rad, row["phase"], params)


def test_conditional_gates_match(tables):
    """条件体中每个门的槽与登记相位都与证明所用的结果相同。"""
    compare_conditionals(tables)


# ── 保持性判决 ─────────────────────────────────────────────────────


def decode_gate(row):
    """译码 1 个门。判决表的角度都是 π 的倍数，没有参数。"""
    name, qubits, angles = row
    return Gate(GateType(name), tuple(qubits), tuple(evaluate(a, (0, 0, 0)) for a in angles))


def decode_program(row):
    """译码 1 个程序。表中的整数记号各对应 1 个不同的经典对象。"""
    num_qubits, declaration, nodes = row
    circuit = Circuit(num_qubits)
    a, w = ClassicalRegister("a", 1), ClassicalRegister("w", 2)
    for register in (a, w, *[ClassicalRegister("extra", 1)] * (declaration == 1)):
        circuit.add_register(register)
    for name in ("v", "u", *["extra"] * (declaration == 2)):
        circuit.add_classical_var(ClassicalVar(name, BitType()))
    # 对每个字段，都有 1 对记号只差该字段。所以判决漏比任一字段时，比对失败。
    targets = (ClassicalBit(a, 0), ClassicalBit(w, 0), ClassicalBit(w, 1))
    assigns = (("v", Var("a")), ("v", Var("w[0]")), ("u", Var("a")))
    conditions = (
        {"register": a, "value": 1},
        {"register": w, "value": 1, "bit_index": 0},
        {"register": w, "value": 1, "bit_index": 1},
        {"register": w, "value": 0, "bit_index": 1},
        {"register": w, "value": 1},
        {"register": None, "value": None, "predicate": Var("v")},
        {"register": None, "value": None, "predicate": Var("u")},
    )
    for node in nodes:
        match node:
            case ["gate", gate]:
                circuit.add_gate(decode_gate(gate))
            case ["measure", qubit, token]:
                circuit.add_measure(Measure(qubit, targets[token]))
            case ["assign", token]:
                circuit.add_classical_assign(ClassicalAssign(*assigns[token]))
            case ["cond", token, body]:
                gates = tuple(decode_gate(gate) for gate in body)
                circuit.add_conditional(Conditional(body=gates, **conditions[token]))
            case _:
                raise AssertionError(f"Unknown node in the verdict table: {node}")
    return circuit


def compare_verdicts(tables):
    """用默认等级与 `EXACT` 各请求一次，比对每对程序的判决。"""
    levels = {None: None, "exact": EquivLevel.EXACT, "up_to_phase": EquivLevel.UP_TO_PHASE}
    for left, right, level in tables["verdicts"]:
        label, pair = f"{left} -> {right}", (decode_program(left), decode_program(right))
        summary = preservation.check_preservation(*pair)
        got = summary.equiv_level if summary.status == "passed" else None
        assert got == levels[level], f"{label}: verdict {got} != {levels[level]}"
        strict = preservation.check_preservation(*pair, requested_level=EquivLevel.EXACT)
        passed = strict.status == "passed"
        assert passed == (level == "exact"), f"{label}: EXACT request passed={passed}"


def test_verdicts_match(tables):
    """保持性判决与证明所用的判决函数相同。"""
    compare_verdicts(tables)


# ── 表的完整性 ─────────────────────────────────────────────────────


def outline(program):
    """返回程序的轮廓：条件体只保留条件与体长，其余内容不变。"""
    num_qubits, declaration, nodes = program
    kept = [[*node[:2], len(node[2])] if node[0] == "cond" else node for node in nodes]
    return [num_qubits, declaration, kept]


def body_turns(program):
    """返回每个条件体中 RZ 转角之和，单位为整圈。"""
    return [
        sum(Fraction(angles[0][0]) for name, _, angles in node[2] if name == "RZ") / 2
        for node in program[2]
        if node[0] == "cond"
    ]


def parity_program(parity):
    """生成奇偶组合的程序。第 1 项是无条件部分，其余每项是 1 个条件体。"""

    def turn(odd):
        return ["RZ", [1], [[2 * odd, 0, 0, 0]]]

    nodes = [["gate", turn(parity[0])]]
    for token, odd in enumerate(parity[1:]):
        nodes += [["measure", 0, token], ["cond", token, [turn(odd)]]]
    return [2, 0, nodes]


def check_coverage(tables):
    """要求表含有全部规定的组合。逐行比对发现不了被删去的行。"""
    names = {kind.value for kind in GateType}
    for key in ("sources", "templates"):
        found = {row["gate"] for row in tables[key]}
        assert found == names, f"{key}: gate set differs by {sorted(found ^ names)}"

    kinds = [(name, [q]) for name in ("I", "Z", "RZ", "RX90") for q in (0, 1)] + [("CZ", [0, 1])]
    subsets = ([], [0], [1], [0, 1])
    # 第 k 个槽使用第 k 个参数，所以每个角度都是独立变量。
    variables = ([0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1])
    rewrites = {repr(row[:2]) for row in tables["rewrites"]}
    for length in (1, 2, 3):
        for sequence in itertools.product(kinds, repeat=length):
            slots = [
                [name, qubits, variable] if name in ("RZ", "RX90") else [name, qubits]
                for (name, qubits), variable in zip(sequence, variables, strict=False)
            ]
            for tracked in subsets:
                assert repr([slots, tracked]) in rewrites, f"rewrites: no row {slots} {tracked}"

    conditionals = {repr([r["gate"], r["when"], r["tracked"]]) for r in tables["conditionals"]}
    for row in tables["templates"]:
        for tracked in subsets if GateType(row["gate"]) in TWO_QUBIT_GATES else subsets[:2]:
            key = [row["gate"], row["when"], tracked]
            assert repr(key) in conditionals, f"conditionals: no row {key}"

    verdicts = tables["verdicts"]
    pairs = {
        (left[2][0][1][0], right[2][0][1][0])
        for left, right, _ in verdicts
        if [node[0] for node in left[2]] == [node[0] for node in right[2]] == ["gate"]
    }
    missing = set(itertools.product(names, repeat=2)) - pairs
    assert not missing, f"verdicts: no gate pair {sorted(missing)}"
    programs = [[left, right] for left, right, _ in verdicts]
    for count in (0, 1, 2, 3):
        for parity in itertools.product((0, 1), repeat=1 + count):
            pair = [parity_program(parity), parity_program((0,) * (1 + count))]
            assert pair in programs, f"verdicts: no row with parities {parity}"

    # 轮廓相同的程序对只在条件体内不同，所以判决只由条件体决定。
    aligned = [row for row in verdicts if outline(row[0]) == outline(row[1])]
    rejected = [row for row in aligned if row[2] is None]
    assert rejected, "verdicts: no row that fails only inside a conditional body"
    turns = [
        first - second
        for left, right, level in aligned
        if level == "up_to_phase"
        for first, second in zip(body_turns(left), body_turns(right), strict=True)
    ]
    assert 3 in turns, "verdicts: no conditional body that differs by 3 full turns"


def test_tables_cover_the_required_space(tables):
    """表含有全部门、槽序列、追踪子集、门类型对与奇偶组合。"""
    check_coverage(tables)


# ── 新鲜度 ─────────────────────────────────────────────────────────


def check_freshness(tables, proofs):
    """要求证明源文件的集合与摘要都等于导出时的记录。"""
    found = {name for name in PROJECT_FILES if (proofs / name).is_file()}
    for folder, subfolders, names in proofs.walk():
        # `.lake` 含依赖的源码与构建产物，它们不属于本工程。
        subfolders[:] = [name for name in subfolders if name != ".lake"]
        sources = (folder / name for name in names if name.endswith(".lean"))
        found |= {path.relative_to(proofs).as_posix() for path in sources}
    changed = found ^ set(tables["inputs"])
    advice = "Run `bash proofs/check.sh`."
    assert not changed, f"Files differ from the export: {sorted(changed)}. {advice}"
    for name, digest in tables["inputs"].items():
        got = hashlib.sha256((proofs / name).read_bytes()).hexdigest()
        assert got == digest, f"{name} changed after the export. {advice}"


def test_proof_sources_are_fresh(tables):
    """导出表由当前的证明源文件生成。"""
    check_freshness(tables, PROOFS)


def test_changed_proof_source_is_detected(tables, tmp_path):
    """改动、删除或新增任一证明源文件都使新鲜度检查失败。"""
    copy = tmp_path / "proofs"
    shutil.copytree(PROOFS, copy, ignore=shutil.ignore_patterns(".lake"))
    (copy / ".lake").mkdir()
    (copy / ".lake" / "Dependency.lean").touch()
    check_freshness(tables, copy)

    for name in tables["inputs"]:
        path = copy / name
        content = path.read_bytes()
        path.write_bytes(content + b"\n")
        with pytest.raises(AssertionError, match=f"^{re.escape(name)} changed after the export"):
            check_freshness(tables, copy)
        path.unlink()
        with pytest.raises(AssertionError, match=re.escape(f"from the export: ['{name}']")):
            check_freshness(tables, copy)
        path.write_bytes(content)

    for name in ("QaijiProofs/Extra.lean", "QaijiProofs/Sub/Extra.lean", "Extra.lean"):
        path = copy / name
        path.parent.mkdir(exist_ok=True)
        path.touch()
        with pytest.raises(AssertionError, match=re.escape(f"from the export: ['{name}']")):
            check_freshness(tables, copy)
        path.unlink()
    check_freshness(tables, copy)


def test_missing_export_is_a_failure_not_a_skip(tmp_path):
    """导出文件缺失时，读取函数使测试失败，并写出恢复命令。"""
    outcomes = (pytest.fail.Exception, pytest.skip.Exception)
    with pytest.raises(outcomes, match=re.escape("bash proofs/check.sh")) as caught:
        load_tables(tmp_path / "rules.json")
    assert caught.type is pytest.fail.Exception


# ── 错误实现 ───────────────────────────────────────────────────────
# 每个工厂接收正确实现，返回只含 1 处缺陷的替身。


def for_gate(kind, wrong):
    """只对 1 种门使用 `wrong`。它的第 1 个参数是已绑定该门的正确实现。"""

    def factory(correct):
        return lambda k, *args: (
            wrong(partial(correct, k), *args) if k is kind else correct(k, *args)
        )

    return factory


def wrapped(angle):
    """把角度折返到 [−π, π]。"""
    return math.remainder(angle, math.tau)


def on_tracked_rz(change):
    """用 `change` 改变已追踪比特上的 RZ 转角。"""

    def factory(frame_free):
        def wrong(specs, qubits, tracked):
            return tuple(
                (kind, q, (change(p[0]),)) if kind == "RZ" and q[0] in tracked else (kind, q, p)
                for kind, q, p in frame_free(specs, qubits, tracked)
            )

        return wrong

    return factory


def negative_placeholder(frame_free):
    """全部槽都被吸收时，把占位槽写成 RZ(−0.0)。"""

    def wrong(specs, qubits, tracked):
        out = frame_free(specs, qubits, tracked)
        absorbed = out == (("RZ", qubits[:1], (0.0,)),) and out != specs
        return (("RZ", qubits[:1], (-0.0,)),) if absorbed else out

    return wrong


def phase_from_qubit_0(group):
    """按比特 0 是否被追踪选择相位，不看门的比特。"""

    def wrong(node, source, tracked=()):
        phase = rules._phase(node.gate_type, node.params, 0 not in tracked)
        return dataclasses.replace(group(node, source, tracked), phase_rad=phase)

    return wrong


def rx90_as_rotation(exponent):
    """把 2π 整圈规则用于 RX90 的轴相位。"""

    def wrong(left, right):
        if left.gate_type is right.gate_type is GateType.RX90 and left.qubits == right.qubits:
            return preservation._tau_multiple_exponent(right.params[0] - left.params[0])
        return exponent(left, right)

    return wrong


def identity_without_sign(exponent):
    """旋转门换成 I 时丢掉相位指数。"""

    def wrong(left, right):
        k = exponent(left, right)
        return 0 if k is not None and GateType.I in (left.gate_type, right.gate_type) else k

    return wrong


def condition_without(field):
    """条件比较删去 1 个字段。"""
    kept = {"register", "value", "bit_index", "predicate"} - {field}
    return lambda same: lambda left, right: all(getattr(left, k) == getattr(right, k) for k in kept)


def level_by(exact):
    """用 `exact` 决定等级。它接收无条件部分的指数，以及各条件体指数的列表。"""

    def factory(check):
        def wrong(left, right, requested_level=EquivLevel.UP_TO_PHASE):
            result = check(left, right)
            if result.status != "passed":
                return result
            exponent, outer, bodies = preservation._gate_diff_exponent, 0, []
            for a, b in zip(left.gates, right.gates, strict=True):
                if isinstance(a, Gate):
                    outer += exponent(a, b)
                elif isinstance(a, Conditional):
                    bodies.append(sum(map(exponent, a.body, b.body)))
            level = EquivLevel.EXACT if exact(outer, bodies) else EquivLevel.UP_TO_PHASE
            passed = level is EquivLevel.EXACT or requested_level is EquivLevel.UP_TO_PHASE
            status = "passed" if passed else "unsupported"
            return preservation.PreservationSummary(status=status, equiv_level=level)

        return wrong

    return factory


def on_right_nodes(change):
    """判决前用 `change(left, right)` 替换右侧的每个节点，使判决看不到这处差别。"""

    def factory(check):
        def wrong(left, right, **options):
            if len(left.gates) == len(right.gates):
                right = copy.copy(right)
                right.gates = list(map(change, left.gates, right.gates))
            return check(left, right, **options)

        return wrong

    return factory


def hide_measure_index(left, right):
    """测量目标的寄存器相同时，把下标改成与左侧相同。"""
    if isinstance(left, Measure) and isinstance(right, Measure):
        if left.target.register == right.target.register:
            return dataclasses.replace(right, target=left.target)
    return right


def hide_body_violation(left, right):
    """条件体中不合规则的门对换成相同的门。"""
    if isinstance(left, Conditional) and isinstance(right, Conditional):
        if len(left.body) == len(right.body):
            exponent = preservation._gate_diff_exponent
            pairs = zip(left.body, right.body, strict=True)
            body = tuple(a if exponent(a, b) is None else b for a, b in pairs)
            return dataclasses.replace(right, body=body)
    return right


def verdict_message(left, right, verdicts):
    """返回判决比对的失败消息。`left` 与 `right` 是 2 比特程序的节点。"""
    return f"{[2, 0, left]} -> {[2, 0, right]}: verdict {verdicts}"


def after_measure(*body):
    """返回先测量、再执行 1 个条件体的节点。"""
    return [["measure", 0, 0], ["cond", 0, [*body]]]


FULL_TURN, NO_TURN = (["RZ", [1], [[turns, 0, 0, 0]]] for turns in (2, 0))
FLIP, IDENTITY = ["X", [1], []], ["I", [1], []]

# 每项依次为：被替换的对象、属性名、工厂、比对函数、预期消息的开头。对象为 None 时替换表。
WRONG = {
    "s_matrix_as_t": (
        *(gate_matrix, "source_operator"),
        lambda operator: (
            lambda g: operator(Gate(GateType.T, g.qubits) if g.gate_type is GateType.S else g)
        ),
        *(compare_sources, "S: matrix element (1, 1)"),
    ),
    "ry_minus_half_pi_axis": (
        *(rules, "_gate_slots"),
        for_gate(
            GateType.RY,
            lambda slots, q, p: (("RX90", q, (HALF_PI,)),) if p[0] == -HALF_PI else slots(q, p),
        ),
        *(compare_templates, "RY [['eq_pi', 0, '-1/2']]: RX90 angle in slot 0"),
    ),
    "cx_qubits_reversed": (
        *(rules, "_gate_slots"),
        for_gate(GateType.CX, lambda slots, q, p=(): slots(q[::-1], p)),
        *(compare_templates, "CX []: slots"),
    ),
    "rx_short_branch_by_tolerance": (
        *(rules, "_gate_slots"),
        for_gate(
            GateType.RX,
            lambda slots, q, p: slots(q, (HALF_PI,) if abs(p[0] - HALF_PI) < 1e-12 else p),
        ),
        *(compare_templates, "RX [['generic', 0]]: slots"),
    ),
    "swap_phase_zero": (
        *(rules, "_phase"),
        for_gate(GateType.SWAP, lambda phase, params, compensated: 0.0),
        *(compare_templates, "SWAP []: phase 0.0"),
    ),
    "rz_wrapped": (
        *(rules, "_gate_slots"),
        for_gate(GateType.RZ, lambda slots, q, p: slots(q, (wrapped(p[0]),))),
        *(compare_templates, "RZ []: RZ angle in slot 0"),
    ),
    "ry_minus_half_pi_form_missing": (
        *(None, "templates"),
        lambda rows: [r for r in rows if (r["gate"], r["when"]) != ("RY", [["eq_pi", 0, "-1/2"]])],
        *(compare_forms, "RY: 0 forms at (-1.5707963267948966"),
    ),
    "identity_rewrite": (
        *(rules, "_frame_free"),
        lambda frame_free: lambda specs, qubits, tracked: specs,
        *(compare_rewrites, "[['Z', [0]]] tracked=[]: slots"),
    ),
    "tail_without_rx90_pi": (
        *(rules, "_frame_free"),
        lambda frame_free: (
            lambda *a: tuple(s for s in frame_free(*a) if (s[0], s[2]) != ("RX90", (math.pi,)))
        ),
        *(compare_rewrites, "[['Z', [0]]] tracked=[]: slots"),
    ),
    "tracked_set_ignored": (
        *(rules, "_frame_free"),
        lambda frame_free: lambda specs, qubits, tracked: frame_free(specs, qubits, ()),
        *(compare_rewrites, "[['Z', [0]]] tracked=[0]: slots"),
    ),
    "tracked_rz_turned": (
        *(rules, "_frame_free"),
        on_tracked_rz(lambda angle: angle + math.tau),
        *(compare_rewrites, "[['RZ', [0], [0, 1, 0, 0]]] tracked=[0]: RZ angle in slot 0"),
    ),
    "tracked_rz_wrapped": (
        *(rules, "_frame_free"),
        on_tracked_rz(wrapped),
        *(compare_rewrites, "[['RZ', [0], [0, 1, 0, 0]]] tracked=[0]: RZ angle in slot 0"),
    ),
    "placeholder_negative_zero": (
        *(rules, "_frame_free"),
        negative_placeholder,
        compare_rewrites,
        "[['RZ', [0], [0, 1, 0, 0]], ['RZ', [0], [0, -1, 0, 0]]] tracked=[]: "
        "placeholder is RZ(-0.0)",
    ),
    "tracked_rz_turned_in_a_gate": (
        *(rules, "_frame_free"),
        on_tracked_rz(lambda angle: angle + math.tau),
        *(compare_conditionals, "RZ [] tracked=[0]: RZ angle in slot 0"),
    ),
    "conditional_z_phase_zero": (
        *(rules, "_phase"),
        for_gate(GateType.Z, lambda phase, params, compensated: phase(params, False)),
        *(compare_conditionals, "Z [] tracked=[]: phase 0.0"),
    ),
    "tracked_z_phase_compensated": (
        *(rules, "_phase"),
        for_gate(GateType.Z, lambda phase, params, compensated: phase(params, True)),
        *(compare_conditionals, "Z [] tracked=[0]: phase -1.57"),
    ),
    "compensated_phase_from_qubit_0": (
        *(rules, "_group"),
        phase_from_qubit_0,
        *(compare_conditionals, "Z [] tracked=[0]: phase -1.57"),
    ),
    "summation_of_0_9_0": (
        *(preservation, "check_preservation"),
        level_by(lambda outer, bodies: (outer + sum(bodies)) % 2 == 0),
        compare_verdicts,
        verdict_message(
            [["gate", FULL_TURN], *after_measure(FULL_TURN)],
            [["gate", NO_TURN], *after_measure(NO_TURN)],
            "EXACT != UP_TO_PHASE",
        ),
    ),
    "body_parity_by_absolute_value": (
        *(preservation, "check_preservation"),
        level_by(lambda outer, bodies: outer % 2 == 0 and all(abs(k) != 1 for k in bodies)),
        compare_verdicts,
        verdict_message(
            after_measure(*[FULL_TURN] * 3), after_measure(*[IDENTITY] * 3), "EXACT != UP_TO_PHASE"
        ),
    ),
    "r3_for_rx90": (
        *(preservation, "_gate_diff_exponent"),
        rx90_as_rotation,
        compare_verdicts,
        verdict_message(
            [["gate", ["RX90", [0], [[0, 0, 0, 0]]]]],
            [["gate", ["RX90", [0], [[2, 0, 0, 0]]]]],
            "UP_TO_PHASE != None",
        ),
    ),
    "r4_without_sign": (
        *(preservation, "_gate_diff_exponent"),
        identity_without_sign,
        compare_verdicts,
        verdict_message(
            [["gate", ["I", [0], []]]],
            [["gate", ["RX", [0], [[2, 0, 0, 0]]]]],
            "EXACT != UP_TO_PHASE",
        ),
    ),
    # 每对条件记号只差被删去的字段。
    **{
        f"condition_without_{field}": (
            *(preservation, "_same_condition"),
            condition_without(field),
            compare_verdicts,
            verdict_message(
                [["cond", first, [IDENTITY]]], [["cond", second, [IDENTITY]]], "EXACT != None"
            ),
        )
        for field, first, second in (
            ("register", 0, 4),
            ("value", 2, 3),
            ("bit_index", 1, 2),
            ("predicate", 5, 6),
        )
    },
    "measure_index_ignored": (
        *(preservation, "check_preservation"),
        on_right_nodes(hide_measure_index),
        compare_verdicts,
        verdict_message([["measure", 0, 1]], [["measure", 0, 2]], "EXACT != None"),
    ),
    "body_violation_ignored": (
        *(preservation, "check_preservation"),
        on_right_nodes(hide_body_violation),
        compare_verdicts,
        verdict_message(after_measure(FLIP), after_measure(IDENTITY), "EXACT != None"),
    ),
    "verdict_rows_missing": (
        *(None, "verdicts"),
        lambda rows: [
            row
            for row in rows
            if row[0][2]
            not in [after_measure(*body) for body in ([FULL_TURN] * 3, [FLIP], [FULL_TURN, FLIP])]
        ],
        *(check_coverage, "verdicts: no row that fails only inside a conditional body"),
    ),
}


@pytest.mark.parametrize(("owner", "name", "wrong", "check", "message"), WRONG.values(), ids=WRONG)
def test_wrong_implementation_is_rejected(tables, monkeypatch, owner, name, wrong, check, message):
    """正确实现通过比对，错误实现以预期的消息失败。"""
    check(tables)
    # 再注入只转发的替身。它通过比对并且被调用，所以注入点有效，注入方式不改变结果。
    if owner is None:
        correct, calls = tables[name], [name]
        monkeypatch.setitem(tables, name, list(correct))
    else:
        correct, calls = getattr(owner, name), []
        monkeypatch.setattr(owner, name, lambda *a, **k: calls.append(name) or correct(*a, **k))
    check(tables)
    assert calls, f"{check.__name__} does not call {name}"

    if owner is None:
        monkeypatch.setitem(tables, name, wrong(correct))
    else:
        monkeypatch.setattr(owner, name, wrong(correct))
    with pytest.raises(AssertionError, match=f"^{re.escape(message)}"):
        check(tables)


# ── 文档 ───────────────────────────────────────────────────────────

SEMANTICS_PAGE = "core-concepts/semantics.rst"
PROOFS_PAGE = "development/formal-proofs.rst"

# 每个等级的依据列须引用的全部定理，以及须写明的陈述。
BASIS = {
    "EXACT": ({"Qaiji.verdict_exact"}, "定理只对理想角度成立"),
    "UP_TO_PHASE": ({"Qaiji.verdict_passed"}, "不表示符号确实改变"),
    "UP_TO_LOCAL": (set(), "没有证明"),
    "ENTANGLEMENT": (set(), "UnsupportedEquivLevelError"),
}


@pytest.fixture(scope="module")
def pages():
    """语义页与开发页的正文，以页名为键。"""
    names = (SEMANTICS_PAGE, PROOFS_PAGE)
    return {name: (ROOT / "doc/source" / name).read_text(encoding="utf-8") for name in names}


def cited_theorems(text):
    """返回正文引用的定理名。"""
    return set(re.findall(r"(?<!\w)Qaiji\.\w+", text))


def level_rows(text):
    """返回等价级别表的各行。单元格去掉换行与缩进，所以陈述可以跨行。"""
    table = re.split(r"^(?=\S)", text.partition(".. list-table:: 等价级别\n")[2], flags=re.M)[0]
    return [
        ["".join(map(str.strip, cell.splitlines())) for cell in re.split(r"(?m)^     - ", row)]
        for row in re.split(r"(?m)^   \* - ", table)[1:]
    ]


def check_documentation(tables, pages):
    """要求文档写明每个等级的依据与前提，并只引用主定理清单中的定理。"""
    theorems = set(tables["statements"])
    for name, text in pages.items():
        unknown = cited_theorems(text) - theorems
        assert not unknown, f"{name}: not in the main theorem list: {sorted(unknown)}"
    columns, *rows = level_rows(pages[SEMANTICS_PAGE])
    assert columns == ["级别", "含义", "依据与前提"], f"Level table columns: {columns}"
    levels = [row[0].strip("`") for row in rows]
    assert levels == list(BASIS), f"Level table rows: {levels}"
    for level, row in zip(levels, rows, strict=True):
        expected, statement = BASIS[level]
        cited = cited_theorems(row[-1])
        assert cited == expected, f"{level}: the basis cites {sorted(cited)}"
        assert statement in row[-1], f"{level}: the basis does not state {statement!r}"
    unlisted = theorems - cited_theorems(pages[PROOFS_PAGE])
    assert not unlisted, f"{PROOFS_PAGE}: does not list {sorted(unlisted)}"


def test_documentation_states_the_basis_of_each_level(tables, pages):
    """语义页写明 4 个等级的依据与前提，开发页列出全部主定理。"""
    check_documentation(tables, pages)


# 每项依次为：页名、匹配旧文本的正则、新文本、预期消息的开头。
WRONG_PAGES = {
    "renamed_theorem": (
        *(SEMANTICS_PAGE, r"定理 ``Qaiji\.verdict_exact``", "定理 ``Qaiji.verdict_exakt``"),
        f"{SEMANTICS_PAGE}: not in the main theorem list: ['Qaiji.verdict_exakt']",
    ),
    "unknown_theorem": (
        *(PROOFS_PAGE, r"``Qaiji\.forms_cover``", "``Qaiji.forms_cover``、``Qaiji.forms_unique``"),
        f"{PROOFS_PAGE}: not in the main theorem list: ['Qaiji.forms_unique']",
    ),
    "same_theorem_twice": (
        *(SEMANTICS_PAGE, r"定理 ``Qaiji\.verdict_passed``", "定理 ``Qaiji.verdict_exact``"),
        "UP_TO_PHASE: the basis cites ['Qaiji.verdict_exact']",
    ),
    "level_row_missing": (
        *(SEMANTICS_PAGE, r"   \* - ``UP_TO_LOCAL``\n(?:     .*\n)+", ""),
        "Level table rows: ['EXACT', 'UP_TO_PHASE', 'ENTANGLEMENT']",
    ),
    "unproved_not_stated": (
        *(SEMANTICS_PAGE, r"没有证明", ""),
        "UP_TO_LOCAL: the basis does not state",
    ),
    "ideal_angles_not_stated": (
        *(SEMANTICS_PAGE, r"定理只对理想角度成立。", ""),
        "EXACT: the basis does not state",
    ),
    "sign_change_not_disclaimed": (
        *(SEMANTICS_PAGE, r"所以这个级别不表示符号确实改变。", ""),
        "UP_TO_PHASE: the basis does not state",
    ),
    "lemma_as_main_theorem": (
        *(PROOFS_PAGE, r"``Qaiji\.forms_cover``", "``Qaiji.forms_cover``、``Qaiji.forms_ok``"),
        f"{PROOFS_PAGE}: not in the main theorem list: ['Qaiji.forms_ok']",
    ),
    "main_theorem_not_listed": (
        *(PROOFS_PAGE, r"``Qaiji\.forms_count``", ""),
        f"{PROOFS_PAGE}: does not list ['Qaiji.forms_count']",
    ),
    "theorem_for_unproved_level": (
        *(SEMANTICS_PAGE, r"没有证明", "没有证明。参见 ``Qaiji.verdict_passed``"),
        "UP_TO_LOCAL: the basis cites ['Qaiji.verdict_passed']",
    ),
    "basis_column_renamed": (
        *(SEMANTICS_PAGE, r"     - 依据与前提\n", "     - 说明\n"),
        "Level table columns: ['级别', '含义', '说明']",
    ),
    "error_outside_the_basis": (
        *(SEMANTICS_PAGE, r"(后续层预留的词汇。)(\n     - 没有判决。)([^*]*?Error`。)"),
        *(r"\1\3\2", "ENTANGLEMENT: the basis does not state"),
    ),
}


@pytest.mark.parametrize(
    ("name", "pattern", "text", "message"), WRONG_PAGES.values(), ids=WRONG_PAGES
)
def test_wrong_documentation_is_rejected(tables, pages, name, pattern, text, message):
    """当前文档通过检查，替换 1 处后以预期的消息失败。"""
    check_documentation(tables, pages)
    wrong, hits = re.subn(pattern, text, pages[name])
    assert hits == 1, f"{pattern!r} occurs {hits} times in {name}"
    with pytest.raises(AssertionError, match=f"^{re.escape(message)}"):
        check_documentation(tables, {**pages, name: wrong})
