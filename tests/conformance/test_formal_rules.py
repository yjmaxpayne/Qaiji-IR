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
import hashlib
import itertools
import json
import math
import re
import shutil
from fractions import Fraction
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
    "free": (0.7, -2.3, 0.0, HALF_PI),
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
        count, qubits = PARAM_REQUIREMENTS[kind][1], (0, 1) if kind in TWO_QUBIT_GATES else (0,)
        for params in ((0.7, -1.3, 2.1), (-2.9, 0.4, 1.7)):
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
        for first, second, third in sample_points(row, CONDITIONAL_SAMPLES):
            # 第 3 个参数乘以 2，使 U3 的净帧不为 0。净帧为 0 时没有尾部，与表中的形式不同。
            params = (first, second, 2 * third)
            gate = Gate(kind, qubits, params[:count])
            source = SourceLocation(gate_index=0, body_offset=0)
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
