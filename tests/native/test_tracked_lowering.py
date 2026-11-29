# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""检查条件帧追踪形式的降级与独立认证，以及它与源电路的幺正等价。

源电路与原生调度都是手写的，开始时刻由手算给出。期望值不由降级代码生成。
测量占 0–1000 ns，结果在 1200 ns 就绪，所以条件区间从 1200 ns 开始。
"""

import cmath
import math

import pytest

from qaiji.core.circuit import Circuit, Gate, GateType
from qaiji.core.classical import ClassicalBit, ClassicalRegister, Conditional, Measure
from qaiji.core.native import (
    NativeInputError,
    NativeScheduleIR,
    NativeValidationError,
    OperationSpec,
    QubitResource,
    ScheduleConfig,
    lower_to_native,
    qubic_mapping,
    validate_native_schedule,
)
from qaiji.core.native.model import (
    ConditionRead,
    ConditionRegion,
    MeasurementEvent,
    NativeOperation,
    RegisterDecl,
    SourceGroup,
    SourceLocation,
)
from qaiji.core.program import compute_kernel_ref

PI = math.pi
THIRD = math.pi / 3
DURATIONS = {"I": 0, "Z": 0, "RZ": 0, "RX90": 40, "MEASURE": 1000, "CZ": 96}
REGISTER = ClassicalRegister("c", 1)
MEASURE = (0, None, "MEASURE", 0.0, [("MEASURE", (0,), (), 0)])
U3_PARAMS = (PI / 2, -0.25, 0.25)


def config():
    """三比特合成配置，含一条 (1, 2) 耦合。"""
    specs = [
        OperationSpec(
            kind=kind,
            qubits=(q,),
            duration_ns=duration,
            resources=(f"q{q}",),
            result_latency_ns=200 if kind == "MEASURE" else 0,
        )
        for q in range(3)
        for kind, duration in DURATIONS.items()
        if kind != "CZ"
    ]
    specs.append(
        OperationSpec(
            kind="CZ", qubits=(1, 2), duration_ns=96, resources=("q1", "q2"), result_latency_ns=0
        )
    )
    return ScheduleConfig(
        qubit_resources=tuple(QubitResource(qubit=q, resource=f"q{q}") for q in range(3)),
        operation_specs=tuple(specs),
        cz_couplings=((1, 2),),
    )


def gate(name, qubits, *params):
    return Gate(GateType(name), qubits, params)


def when(*body):
    return Conditional(REGISTER, 1, body)


def source(*nodes):
    """先测量 q0 写入 c[0]，再依次执行给定节点。"""
    circuit = Circuit(3)
    circuit.cregs = [REGISTER]
    circuit.gates = [Measure(0, ClassicalBit(REGISTER, 0)), *nodes]
    return circuit


def schedule(circuit, tracked, groups, regions, end_ns):
    """把手写的组表写成调度对象。

    组为 (源门, 体内偏移, 门名, 相位, 操作表)，操作为 (种类, 比特, 参数, 开始时刻)。
    区间为 (源门, 首操作, 末操作后一位, 开始时刻, 结束时刻)。
    """
    operations = []
    records = []
    for gate_index, offset, name, phase, slots in (MEASURE, *groups):
        location = SourceLocation(gate_index=gate_index, body_offset=offset)
        start = len(operations)
        for ordinal, (kind, qubits, params, start_ns) in enumerate(slots):
            operations.append(
                NativeOperation(
                    kind=kind,
                    qubits=qubits,
                    params=params,
                    source=location,
                    ordinal=ordinal,
                    start_ns=start_ns,
                    duration_ns=DURATIONS[kind],
                    resources=tuple(f"q{q}" for q in qubits),
                    condition_id=None if offset is None else f"c{gate_index}",
                )
            )
        records.append(
            SourceGroup(
                source=location,
                rule_id=f"cz.v1.{name}",
                op_start=start,
                op_stop=len(operations),
                phase_rad=phase,
            )
        )
    return NativeScheduleIR(
        schema_version="qaiji.native_schedule.v1" if tracked else "qaiji.native_schedule.v0",
        source_kernel_ref=compute_kernel_ref(circuit),
        num_qubits=3,
        registers=(RegisterDecl(name="c", size=1),),
        operations=tuple(operations),
        groups=tuple(records),
        events=(
            MeasurementEvent(
                event_id="m0",
                source=SourceLocation(gate_index=0, body_offset=None),
                operation_index=0,
                qubit=0,
                register_name="c",
                bit_index=0,
                end_ns=1000,
                ready_ns=1200,
            ),
        ),
        conditions=tuple(
            ConditionRegion(
                condition_id=f"c{gate_index}",
                gate_index=gate_index,
                register_name="c",
                width=1,
                value=1,
                reads=(ConditionRead(bit_index=0, event_id="m0"),),
                op_start=op_start,
                op_stop=op_stop,
                start_ns=start_ns,
                end_ns=stop_ns,
            )
            for gate_index, op_start, op_stop, start_ns, stop_ns in regions
        ),
        end_ns=end_ns,
        **({"tracked_qubits": tracked} if tracked else {}),
    )


# 条件门 → (源参数, 组相位, 追踪形式的槽)。
TRACKED = {
    "z": ((), 0.0, [("Z", (1,), (), 1200)]),
    "rz": ((THIRD,), 0.0, [("RZ", (1,), (THIRD,), 1200)]),
    "s": ((), -PI / 4, [("RZ", (1,), (PI / 2,), 1200)]),
    "h": (
        (),
        -PI / 2,
        [
            ("RZ", (1,), (PI / 2,), 1200),
            ("RX90", (1,), (0.0,), 1200),
            ("RZ", (1,), (PI / 2,), 1240),
        ],
    ),
}


def program(kind, *, slots=None, phase=None, after=0.3):
    """条件门(q1) 后接无条件 RX90(0.3)(q1)。关键字参数各改动调度中的一处。"""
    params, right_phase, right_slots = TRACKED[kind]
    slots = right_slots if slots is None else slots
    circuit = source(when(gate(GateType[kind.upper()].value, (1,), *params)), rx90_after())
    name = kind.upper()
    stop = max(op[3] + DURATIONS[op[0]] for op in slots)
    groups = [
        (1, 0, name, right_phase if phase is None else phase, slots),
        (2, None, "RX90", 0.0, [("RX90", (1,), (after,), stop)]),
    ]
    regions = [(1, 1, 1 + len(slots), 1200, stop)]
    return circuit, schedule(circuit, (1,), groups, regions, stop + 40)


def rx90_after():
    return gate("RX90", (1,), 0.3)


def check(circuit, candidate):
    return validate_native_schedule(circuit, candidate, config())


def statuses(report):
    return tuple(getattr(report, name).status for name in ("source", "rules", "hp", "schedule"))


def issues(result):
    return [(issue.code, issue.path) for issue in result.issues]


def compensation(qubit, half, start):
    """物理形式的 4 个 RX90，乘积为 RZ(2·half)。"""
    return [
        ("RX90", (qubit,), (phase,), start + 40 * i) for i, phase in enumerate((PI, PI, half, half))
    ]


@pytest.mark.parametrize("kind", list(TRACKED))
def test_tracked_form_is_certified(kind):
    """保留 RZ 与 Z 的条件体通过全部检查，区间内的零时长操作也通过时序检查。"""
    circuit, candidate = program(kind)
    report = check(circuit, candidate)
    assert issues(report.rules) == issues(report.hp) == issues(report.schedule) == []
    assert statuses(report) == ("pass",) * 4
    assert report.valid
    assert report.all_results_ready_ns == (1280 if kind == "h" else 1240)


def u3_template(qubit, start):
    """U3(π/2, −0.25, 0.25) 的模板槽。净帧为 0.25 − 0.25 = 0.0。"""
    return [
        ("RZ", (qubit,), (0.25,), start),
        ("RX90", (qubit,), (PI / 2,), start),
        ("RZ", (qubit,), (-0.25,), start + 40),
    ]


def zero_net_program(qubit, slots):
    """条件体依次为 Z(q1) 与净帧为 0 的 U3(qubit)。只追踪 q1。"""
    assert U3_PARAMS[1] + U3_PARAMS[2] == 0.0
    circuit = source(when(gate("Z", (1,)), gate("U3", (qubit,), *U3_PARAMS)))
    groups = [
        (1, 0, "Z", 0.0, [("Z", (1,), (), 1200)]),
        (1, 1, "U3", -0.0, slots),
    ]
    return circuit, schedule(circuit, (1,), groups, [(1, 1, 2 + len(slots), 1200, 1240)], 1240)


def cx_program():
    """条件 CX(1, 2)：只有目标比特 q2 的净帧非零。"""
    circuit = source(when(gate("CX", (1, 2))))
    slots = [
        ("RZ", (2,), (PI / 2,), 1200),
        ("RX90", (2,), (0.0,), 1200),
        ("RZ", (2,), (PI / 2,), 1240),
        ("CZ", (1, 2), (), 1240),
        ("RZ", (2,), (PI / 2,), 1336),
        ("RX90", (2,), (0.0,), 1336),
        ("RZ", (2,), (PI / 2,), 1376),
    ]
    return circuit, schedule(
        circuit, (2,), [(1, 0, "CX", -PI, slots)], [(1, 1, 8, 1200, 1376)], 1376
    )


def cancelling_program():
    """两个条件门的帧互相抵消；每个门单独的净帧都非零，所以仍追踪 q1。"""
    first, second = 0.5, -0.5
    assert first + second == 0.0
    circuit = source(when(gate("RZ", (1,), first), gate("RZ", (1,), second)))
    groups = [
        (1, 0, "RZ", 0.0, [("RZ", (1,), (first,), 1200)]),
        (1, 1, "RZ", 0.0, [("RZ", (1,), (second,), 1200)]),
    ]
    return circuit, schedule(circuit, (1,), groups, [(1, 1, 3, 1200, 1200)], 1200)


PER_QUBIT = [
    pytest.param(
        lambda: zero_net_program(1, u3_template(1, 1200)), id="zero_net_group_on_tracked_qubit"
    ),
    pytest.param(
        lambda: zero_net_program(
            2, [("RX90", (2,), (math.remainder(PI / 2 - 0.25, math.tau),), 1200)]
        ),
        id="untracked_qubit_is_frame_free",
    ),
    pytest.param(cx_program, id="target_of_two_qubit_gate"),
    pytest.param(cancelling_program, id="frames_cancel_across_groups"),
]


@pytest.mark.parametrize("build", PER_QUBIT)
def test_tracking_applies_per_qubit(build):
    """追踪按比特判定，对该比特的每个条件组都有效。"""
    report = check(*build())
    assert issues(report.rules) == issues(report.hp) == []
    assert statuses(report) == ("pass",) * 4


def test_untracked_qubit_keeps_the_frame_free_form():
    """追踪集合非空时，未追踪比特仍不得在条件体中保留 RZ。"""
    report = check(*zero_net_program(2, u3_template(2, 1200)))
    assert issues(report.rules) == [("rule_instance", "$.operations[2]")]
    assert statuses(report) == ("pass", "fail", "pass", "pass")


def test_frame_adjusted_rx90_in_the_region_is_rejected():
    """追踪比特的 RX90 保持模板相位。按帧平移会使运行时重复减去帧。"""
    slots = list(TRACKED["h"][2])
    slots[1] = ("RX90", (1,), (-PI / 2,), 1200)
    report = check(*program("h", slots=slots))
    assert issues(report.rules) == [("rule_instance", "$.operations[2]")]
    assert issues(report.hp) == [("operator_mismatch", "$.groups[1]")]


def test_frame_adjusted_rx90_after_the_region_is_rejected():
    """条件区间后的帧取决于分支结果，所以编译期不得平移后面的 RX90。"""
    report = check(*program("rz", after=0.3 - THIRD))
    assert issues(report.rules) == [("rule_instance", "$.operations[2]")]
    assert issues(report.hp) == [("operator_mismatch", "$.groups[2]")]


def test_compensated_form_on_a_tracked_qubit_is_rejected():
    """已声明追踪的比特不得再用 RX90 补偿。两种形式的乘积相同，只有规则检查能区分。"""
    report = check(*program("rz", slots=compensation(1, THIRD / 2, 1200)))
    assert issues(report.rules) == [("rule_instance", "$.operations[1]")]
    assert statuses(report) == ("pass", "fail", "pass", "pass")


def test_tracked_z_with_the_compensated_phase_is_rejected():
    """保留的 Z 没有额外全局相位，−π/2 只属于 RX90 补偿形式。"""
    report = check(*program("z", phase=-PI / 2))
    assert issues(report.rules) == [("rule_phase", "$.groups[1].phase_rad")]
    assert statuses(report) == ("pass", "fail", "pass", "pass")


def extra_qubit_program():
    """q2 只有无条件 S，没有条件帧，但被列为追踪。"""
    circuit = source(when(gate("Z", (1,))), gate("S", (2,)))
    groups = [
        (1, 0, "Z", 0.0, [("Z", (1,), (), 1200)]),
        (2, None, "S", -PI / 4, [("RZ", (2,), (PI / 2,), 1200)]),
    ]
    return circuit, schedule(circuit, (1, 2), groups, [(1, 1, 2, 1200, 1200)], 1200)


def mixed_program():
    """q1 追踪，q2 的条件 S 用 RX90 补偿。各组单独都正确。"""
    circuit = source(when(gate("Z", (1,)), gate("S", (2,))))
    groups = [
        (1, 0, "Z", 0.0, [("Z", (1,), (), 1200)]),
        (1, 1, "S", -PI / 4, compensation(2, PI / 4, 1200)),
    ]
    return circuit, schedule(circuit, (1,), groups, [(1, 1, 6, 1200, 1360)], 1360)


@pytest.mark.parametrize("build", [extra_qubit_program, mixed_program])
def test_inconsistent_tracked_qubits_are_rejected(build):
    """追踪集合须等于从源重算的集合，不多也不少。只有一致性检查能拒收这两个输入。"""
    report = check(*build())
    assert issues(report.rules) == [("tracked_mismatch", "$.tracked_qubits")]
    assert statuses(report) == ("pass", "fail", "pass", "pass")
    assert all(group.rule.status == "pass" for group in report.groups)
    assert not report.valid
    assert report.all_results_ready_ns is None


def rz_physical_program(slots, stop):
    circuit = source(when(gate("RZ", (1,), THIRD)))
    groups = [(1, 0, "RZ", 0.0, slots)]
    return circuit, schedule(circuit, (), groups, [(1, 1, 1 + len(slots), 1200, stop)], stop)


def test_physical_form_is_unchanged():
    """追踪集合为空时，补偿形式仍通过，不要求集合等于源的重算结果。"""
    report = check(*rz_physical_program(compensation(1, THIRD / 2, 1200), 1360))
    assert statuses(report) == ("pass",) * 4
    assert report.all_results_ready_ns == 1360


def test_retained_frame_without_tracking_is_rejected():
    """没有声明追踪时，条件体不得保留 RZ。"""
    report = check(*rz_physical_program([("RZ", (1,), (THIRD,), 1200)], 1200))
    assert issues(report.rules) == [("rule_instance", "$.operations[1]")]
    assert statuses(report) == ("pass", "fail", "pass", "pass")


def multiply(left, right):
    size = range(len(left))
    return tuple(tuple(sum(left[i][k] * right[k][j] for k in size) for j in size) for i in size)


def rz(angle):
    return ((cmath.exp(-0.5j * angle), 0j), (0j, cmath.exp(0.5j * angle)))


def rx90(phase):
    """cos(π/4)·I − i·sin(π/4)·(cos φ·X + sin φ·Y)。"""
    r = math.sqrt(0.5)
    return (
        (r, -1j * r * cmath.exp(-1j * phase)),
        (-1j * r * cmath.exp(1j * phase), r),
    )


IDENTITY = ((1, 0), (0, 1))
IDEAL = {
    "z": ((1, 0), (0, -1)),
    "rz": rz(THIRD),
    "s": ((1, 0), (0, 1j)),
    "h": ((math.sqrt(0.5), math.sqrt(0.5)), (math.sqrt(0.5), -math.sqrt(0.5))),
}


def played(candidate, outcome):
    """按追踪解释求 q1 的幺正：RZ 与 Z 只改运行时帧，RX90 以 φ − F 播放，末尾剩余 RZ(F)。"""
    frame = 0.0
    total = IDENTITY
    for op in candidate.operations:
        if op.qubits != (1,) or (op.condition_id is not None and outcome == 0):
            continue
        if op.kind == "RX90":
            total = multiply(rx90(op.params[0] - frame), total)
        else:
            assert op.kind in ("RZ", "Z")
            frame += PI if op.kind == "Z" else op.params[0]
    return multiply(rz(frame), total)


def deviation(kind, outcome, candidate):
    """返回对齐全局相位后，播放幺正与理想源幺正的最大元素偏差。"""
    ideal = multiply(rx90(0.3), IDEAL[kind] if outcome else IDENTITY)
    actual = played(candidate, outcome)
    overlap = sum(ideal[i][j].conjugate() * actual[i][j] for i in range(2) for j in range(2))
    assert abs(overlap) > 0.1
    phase = overlap / abs(overlap)
    return max(abs(actual[i][j] - phase * ideal[i][j]) for i in range(2) for j in range(2))


@pytest.mark.parametrize("outcome", [0, 1])
@pytest.mark.parametrize("kind", list(TRACKED))
def test_tracked_form_matches_the_source_unitary(kind, outcome):
    """通过认证的追踪形式在两种分支结果下都等于源幺正，只差一个全局相位。"""
    circuit, candidate = program(kind)
    assert check(circuit, candidate).valid
    assert deviation(kind, outcome, candidate) <= 1e-10


def test_interpretation_detects_a_shifted_phase():
    """后面的 RX90 被编译期平移时，两种分支结果都偏离源幺正。"""
    _, candidate = program("rz", after=0.3 - THIRD)
    assert deviation("rz", 0, candidate) > 0.1
    assert deviation("rz", 1, candidate) > 0.1


# 「测 q0，再条件 Z(q1)」的 v0 文档全文：4 个 RX90 尾部，组相位 −π/2。
PHYSICAL_Z_DOCUMENT = (
    '{"conditions":[{"condition_id":"c1","end_ns":1360,"gate_index":1,"op_start":1,"op_stop":5,'
    '"reads":[{"bit_index":0,"event_id":"m0"}],"register_name":"c","start_ns":1200,"value":1,'
    '"width":1}],"end_ns":1360,"events":[{"bit_index":0,"end_ns":1000,"event_id":"m0",'
    '"operation_index":0,"qubit":0,"ready_ns":1200,"register_name":"c",'
    '"source":{"body_offset":null,"gate_index":0}}],"groups":[{"op_start":0,"op_stop":1,'
    '"phase_rad":0.0,"rule_id":"cz.v1.MEASURE","source":{"body_offset":null,"gate_index":0}},'
    '{"op_start":1,"op_stop":5,"phase_rad":-1.5707963267948966,"rule_id":"cz.v1.Z",'
    '"source":{"body_offset":0,"gate_index":1}}],"num_qubits":3,"operations":['
    '{"condition_id":null,"duration_ns":1000,"kind":"MEASURE","ordinal":0,"params":[],'
    '"qubits":[0],"resources":["q0"],"source":{"body_offset":null,"gate_index":0},'
    '"start_ns":0},{"condition_id":"c1","duration_ns":40,"kind":"RX90","ordinal":0,'
    '"params":[3.141592653589793],"qubits":[1],"resources":["q1"],'
    '"source":{"body_offset":0,"gate_index":1},"start_ns":1200},'
    '{"condition_id":"c1","duration_ns":40,"kind":"RX90","ordinal":1,'
    '"params":[3.141592653589793],"qubits":[1],"resources":["q1"],'
    '"source":{"body_offset":0,"gate_index":1},"start_ns":1240},'
    '{"condition_id":"c1","duration_ns":40,"kind":"RX90","ordinal":2,'
    '"params":[1.5707963267948966],"qubits":[1],"resources":["q1"],'
    '"source":{"body_offset":0,"gate_index":1},"start_ns":1280},'
    '{"condition_id":"c1","duration_ns":40,"kind":"RX90","ordinal":3,'
    '"params":[1.5707963267948966],"qubits":[1],"resources":["q1"],'
    '"source":{"body_offset":0,"gate_index":1},"start_ns":1320}],'
    '"registers":[{"name":"c","size":1}],"ruleset_version":"qaiji.cz_basis.v1",'
    '"schema_version":"qaiji.native_schedule.v0","source_kernel_ref":'
    '"sha256:5c6990265e2e0054f3388f7775d345886de1e188d9cdb2537ab99bfc82756f86"}'
)


def lower(circuit, mode):
    return lower_to_native(circuit, config(), conditional_frame=mode)


def test_default_lowering_keeps_the_physical_bytes():
    """默认路径的字节属于已发布行为。追踪形式只在显式请求时产生。"""
    circuit = source(when(gate("Z", (1,))))
    assert lower_to_native(circuit, config()).to_json() == PHYSICAL_Z_DOCUMENT
    assert lower(circuit, "physical").to_json() == PHYSICAL_Z_DOCUMENT
    assert lower(circuit, "tracked").to_json() != PHYSICAL_Z_DOCUMENT


@pytest.mark.parametrize(
    "build", [*(pytest.param(lambda k=k: program(k), id=k) for k in TRACKED), *PER_QUBIT]
)
def test_tracked_lowering_matches_the_hand_written_schedule(build):
    """输出逐字节等于手写调度：追踪比特保留模板槽，没有 4 个 RX90 尾部。"""
    circuit, expected = build()
    lowered = lower(circuit, "tracked")
    assert lowered.tracked_qubits == expected.tracked_qubits
    assert lowered.operations == expected.operations
    assert lowered.to_json() == expected.to_json()


def lift(matrix, qubit):
    """把 q1 或 q2 上的 2×2 矩阵放入 4×4 空间，下标为 2·b(q1) + b(q2)。"""
    left, right = (matrix, IDENTITY) if qubit == 1 else (IDENTITY, matrix)
    return tuple(
        tuple(left[i // 2][j // 2] * right[i % 2][j % 2] for j in range(4)) for i in range(4)
    )


CZ = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, -1))
CX = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 0, 1), (0, 0, 1, 0))


def u3(theta, phi, lam):
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return (
        (c, -cmath.exp(1j * lam) * s),
        (cmath.exp(1j * phi) * s, cmath.exp(1j * (phi + lam)) * c),
    )


def ideal_pair(circuit, outcome):
    """由源门的定义矩阵求 (q1, q2) 的幺正。结果为 0 时跳过条件体。"""
    total = lift(IDENTITY, 1)
    for node in circuit.gates[1:]:
        conditional = isinstance(node, Conditional)
        for inner in node.body if conditional else (node,):
            if conditional and outcome == 0:
                continue
            name = inner.gate_type.value
            if name == "CX":
                assert inner.qubits == (1, 2)
                total = multiply(CX, total)
                continue
            build = {"RZ": rz, "RX90": rx90, "U3": u3}.get(name)
            matrix = IDEAL[name.lower()] if build is None else build(*inner.params)
            total = multiply(lift(matrix, inner.qubits[0]), total)
    return total


def played_pair(candidate, outcome):
    """按追踪解释求 (q1, q2) 的幺正。未追踪比特的操作直接相乘，追踪比特在末尾剩余 RZ(F)。"""
    frames = dict.fromkeys(candidate.tracked_qubits, 0.0)
    total = lift(IDENTITY, 1)
    for op in candidate.operations:
        q = op.qubits[0]
        if op.kind == "MEASURE" or (op.condition_id is not None and outcome == 0):
            continue
        if op.kind == "CZ":
            total = multiply(CZ, total)
        elif op.kind == "RX90":
            total = multiply(lift(rx90(op.params[0] - frames.get(q, 0.0)), q), total)
        elif q in frames:
            frames[q] += PI if op.kind == "Z" else op.params[0]
        else:
            total = multiply(lift(IDEAL["z"] if op.kind == "Z" else rz(op.params[0]), q), total)
    for q, frame in frames.items():
        total = multiply(lift(rz(frame), q), total)
    return total


def distance(actual, ideal):
    """返回对齐全局相位后的最大元素偏差。重叠接近 0 时两个幺正明显不同，不对齐相位。"""
    size = range(len(ideal))
    overlap = sum(ideal[i][j].conjugate() * actual[i][j] for i in size for j in size)
    phase = overlap / abs(overlap) if abs(overlap) > 0.1 else 1.0
    return max(abs(actual[i][j] - phase * ideal[i][j]) for i in size for j in size)


def two_region_source():
    """第一个区间的帧须保留到第二个区间之后。净帧为 0 的 U3 也在已有帧的比特上。"""
    return source(
        when(gate("RZ", (1,), THIRD), gate("U3", (1,), *U3_PARAMS)),
        rx90_after(),
        gate("RZ", (1,), -0.4),
        when(gate("S", (1,)), gate("CX", (1, 2))),
        rx90_after(),
        gate("RX90", (2,), 1.1),
    )


SOURCES = {
    **{kind: lambda kind=kind: program(kind)[0] for kind in TRACKED},
    "cx": lambda: cx_program()[0],
    "two_regions": two_region_source,
}


@pytest.mark.parametrize("mode", ["physical", "tracked"])
@pytest.mark.parametrize("outcome", [0, 1])
@pytest.mark.parametrize("name", list(SOURCES))
def test_lowered_output_matches_the_source_unitary(name, outcome, mode):
    """降级的真实输出在两种分支结果下都等于源幺正，所以两种形式也互相等价。"""
    circuit = SOURCES[name]()
    assert distance(ideal_pair(circuit, 1), ideal_pair(circuit, 0)) > 0.1
    lowered = lower(circuit, mode)
    assert bool(lowered.tracked_qubits) is (mode == "tracked")
    assert distance(played_pair(lowered, outcome), ideal_pair(circuit, outcome)) <= 1e-10


def test_modes_agree_without_conditional_frames():
    """没有非零条件净帧时不需要追踪，文档仍为 v0。无条件帧与门内抵消的帧都不计入。"""
    assert U3_PARAMS[1] + U3_PARAMS[2] == 0.0
    circuit = source(
        gate("RZ", (1,), 0.7),
        when(gate("RX90", (1,), 0.2), gate("U3", (2,), *U3_PARAMS)),
        gate("Z", (2,)),
    )
    lowered = lower(circuit, "tracked")
    assert lowered.tracked_qubits == ()
    assert lowered.schema_version == "qaiji.native_schedule.v0"
    assert lowered.to_json() == lower(circuit, "physical").to_json()


def test_unknown_conditional_frame_is_rejected():
    """未知的取值不得静默选用任何一种形式。"""
    with pytest.raises(NativeInputError) as caught:
        lower(source(when(gate("Z", (1,)))), "virtual")
    assert (caught.value.code, caught.value.path) == ("enum", "$.conditional_frame")


def test_validation_error_lists_the_tracked_mismatch():
    """程序级规则问题不属于任何组，也须出现在异常的问题列表中。"""
    report = check(*extra_qubit_program())
    assert issues(report.rules) == [("tracked_mismatch", "$.tracked_qubits")]
    assert all(group.rule.issues == group.hp.issues == () for group in report.groups)
    assert issues(NativeValidationError(report)) == [("tracked_mismatch", "$.tracked_qubits")]


def test_projection_rejects_tracked_schedules():
    """投影不携带追踪集合，静默丢失它会改变后续 RX90 的相位。"""
    circuit, candidate = program("z")
    assert check(circuit, candidate).valid
    with pytest.raises(NativeInputError) as caught:
        qubic_mapping(circuit, candidate, config())
    assert (caught.value.code, caught.value.path) == ("tracked_qubits", "$.tracked_qubits")
    physical = lower_to_native(circuit, config())
    assert len(qubic_mapping(circuit, physical, config()).operations) == len(physical.operations)
