# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""独立检查接口表、图路径、来源、布局和波形字节。"""

import json
import struct
from base64 import b64decode
from hashlib import sha256
from itertools import product
from pathlib import Path

import pytest

_ROOT = Path(__file__).parent
_VERSIONS = {
    "IF-7": "qaiji.call/1",
    "IF-8": "qaiji.trace/2",
    "IF-9": "qaiji.cfg/1",
    "IF-10": "QL1",
    "IF-11": "QW01",
}
_SCENARIOS = ("S1", "S2", "S3", "S4", "S5", "S7", "S8")
# 将摘要留在夹具之外，防止重签后的错误样例通过。
_EXPECTED = {
    "IF-7": "bdc54487b12dd22ca4955626f5460a512e6f4cc390ced604e2cf6238124a4830",
    "IF-8": "71c667521e2920278b625e2e2b2e47e869ff12a64cd30af7d02989f0ca56e623",
    "IF-9": "c981d3716ca9404dc8e401ff2a521a73de65e196b719047aa9bd387c17b2ac8c",
    "IF-10": "7e46074d0cf86a3836e30c87c659ec2ea73332a60d2848b8fe6d62298a10641a",
    "IF-11": "174f00fb0ae7b1a77f473dbb00ef6460716d0e1e300db64c0ce47d16dc03230f",
    "S1": "23b5a6acd56f9315f50798da4e7157525e13893ea0d24b086d4c506fd6e51a05",
    "S2": "ffdfd81763f8d6abb19920b13821c8d7aa1729d5fa09ad781ceba8c8ed5bb053",
    "S3": "c28215cfcf958248870f48331ec9ffc3fe16427f90739cf0419407690e6612d9",
    "S4": "e64d14dd969963208cab6bccd4bdc6921fd4e41362c400f5ff66b9f168c2e561",
    "S5": "f72dfcbcf9366597b3472040a45292fc0a39a0d86a33b586c5e950e4c62e4765",
    "S7": "40c53c177569c8066a68d756dbbe45adb4fdd6721c59e5f198174250594afcc0",
    "S8": "fabec0cf3aae6948d646b5b283bcdf73964911bcb4b8f8851481510b344de03b",
    "semantic": "417afa834f2b2bff07a35cd2b100a99c2d23582cdfd8bbc298b488fffc3fb3e1",
    "origin": "7b06e07b6369a6c3380e84809ce435fccf51a83656bdc8a3e6e49ef897965931",
    "measurement": "dda0edb02edcfeaf6187f187e5c673964d8c5368e893b8d767d81209dd14d692",
    "argument": "ec6fc97f26a9ae4848da2a37712cf14ae45eabf6838b393ab79877f1e3937a5a",
    "visit": "7cfdd4cbf7bbbbd97dc3e4aee366addca300ad3696a1df3f847a5be62aad14c6",
}
_REASONS = {
    "measurement": "measurement_limit",
    "argument": "extern_argument",
    "visit": "wrong_visit",
}


def _unique(pairs: list[tuple]) -> dict:
    assert len(dict(pairs)) == len(pairs)
    return dict(pairs)


def _digest(value: object) -> str:
    # 夹具字符串不含控制字符。
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(data.encode()).hexdigest()


def _walk(edges: dict, labels: str) -> str:
    """只沿给定的原边走，不求值。空表表示返回。"""
    path = "E"
    choices = iter(labels)
    while targets := edges[path[-1]]:
        if len(targets) == 2:
            bit = next(choices, None)
            if bit is None:
                break
            path += targets[int(bit)]
        else:
            (target,) = targets
            path += target
        assert len(path) <= 128
    assert next(choices, None) is None, path
    return path


def _flat_paths(program: dict) -> None:
    for count in program["counts"]:
        # 各测量使用独立的位。最后一处汇合才返回。
        stages = "EABCDF"
        stop = (stages + "J")[count]
        edges = {**program["edges"], stop: []}
        for bits in product("01", repeat=count):
            path = "".join(
                stages[i] + ("UVWXYZ"[i] if bit == "1" else "") for i, bit in enumerate(bits)
            )
            assert _walk(edges, "".join(bits)) == path + stop


def _external_paths(program: dict) -> None:
    for count in program["counts"]:
        for bits in product("01", repeat=count):
            labels = "".join(bit + str(int(i + 1 < count)) for i, bit in enumerate(bits))
            expected = "".join(program["step"][bit] for bit in bits) + "J"
            assert _walk(program["edges"], labels) == expected
        assert _walk(program["frame_edges"], "1" * (count - 1) + "0") == "EFN" * count + "J"


def _paths(case: str, program: dict) -> None:
    if case == "S5":
        assert program["body"] == "S4"
        assert program["counts"] == [2, 4, 8, 16]
        assert "paths" not in program
    elif case in ("S1", "S4"):
        assert program["counts"] == list(range(1, 7 if case == "S1" else 4))
        if case == "S1":
            _flat_paths(program)
        else:
            _external_paths(program)
    else:
        for record, labels, expected in program["paths"]:
            if case == "S2":
                value, cursor, gates = program["values"][record]
                assert value == int(expected[-2] == "H")
                assert cursor == len(record)
                assert gates == (["X", "CZ"] if value else ["CZ"])
            if case == "S3":
                count, bits = record.split(":")
                assert len(bits) <= int(count)
                assert labels == "".join(
                    "1" if bit == "1" else "0" + str(int(i + 1 < int(count)))
                    for i, bit in enumerate(bits)
                )
            if case != "S3":
                assert labels == record
            assert _walk(program["edges"], labels) == expected, record
        if case in ("S7", "S8"):
            short, long = program["prefixes"]
            for size, prefix in zip((7, 17), (short, long), strict=True):
                assert _walk(program["edges"], "1" * (size + 1)) == prefix
            assert long.startswith(short)
            assert program["missing_input"] == ["1", "undetermined"]
            assert program["cutoff"] == ["continue", short[-1], long[-1]]


def _source(case: str, data: dict) -> None:
    assert len(data["sources"]) == 2
    first, second = data["sources"]
    assert second["text"] == first["text"].replace("x q[0];", "  x q[0];")
    if case == "semantic":
        assert first["semantic"] == second["semantic"]
        names = "EFIJLH"
        edges = {key: "" for key in names}
        for start, end, _, _ in data["canonical"]["edges"]:
            edges[names[start]] += names[end]
        assert edges == data["programs"]["S2"]["edges"]
    for source in (first, second):
        if case == "semantic":
            projection = data["canonical"]
            assert _digest(projection) == source["semantic"]
        else:
            raw = source["text"].encode()
            assert sha256(raw).hexdigest() == source["file"]
            origins = source["origins"]
            assert set(origins) == set(data["tokens"])
            for name, (start, end, *links) in origins.items():
                assert raw[start:end].decode() == data["tokens"][name]
                assert links == first["origins"][name][2:]
            assert _digest([source["file"], origins]) == source["origin"]
    if case == "origin":
        assert first["origin"] != second["origin"]
        assert second["origins"]["X"][0] - first["origins"]["X"][0] == 2


def _diagnostic(case: str, examples: list) -> None:
    good, bad = examples
    assert good[-1] is None
    assert good[1] == bad[1] == (6 if case == "measurement" else 2)
    if case == "measurement":
        assert (good[0], bad[0]) == (6, 7)
    else:
        key = "generation" if case == "argument" else "visit"
        assert good[0] == {**bad[0], key: 2}
        assert bad[0][key] == 1
    assert bad[-1] == _REASONS[case]
    for value, limit, location, reason in examples:
        if case == "measurement":
            reject = value > limit
        elif case == "argument":
            reject = value["generation"] != limit
        else:
            reject = value["visit"] != limit
        assert (_REASONS[case] if reject else None) == reason, location


@pytest.mark.parametrize("case", [*_VERSIONS, *_SCENARIOS, "semantic", "origin", *_REASONS])
def test_vectors_01(case: str) -> None:
    """检查各表的类型和版本。按原始边检查路径。"""
    contracts = json.loads((_ROOT / "contracts.json").read_bytes(), object_pairs_hook=_unique)
    data = json.loads((_ROOT / "fixtures/graphs.json").read_bytes(), object_pairs_hook=_unique)
    if case in _VERSIONS:
        assert set(contracts["interfaces"]) == set(_VERSIONS)
        table = contracts["interfaces"][case]
        assert table["version"] == _VERSIONS[case]
        assert _digest(table) == contracts["table_sha256"][case]
        assert _digest(table) == _EXPECTED[case]
    elif case in _SCENARIOS:
        assert case in data["programs"]
        program = data["programs"][case]
        _paths(case, program)
        assert _digest(program) == contracts["program_sha256"][case]
        assert _digest(program) == _EXPECTED[case]
    elif case in ("semantic", "origin"):
        _source(case, data)
        assert _digest(data["canonical" if case == "semantic" else "sources"]) == _EXPECTED[case]
    else:
        assert case in data["checks"]
        _diagnostic(case, data["checks"][case])
        assert _digest(data["checks"][case]) == _EXPECTED[case]


_LAYOUTS = {
    "single": b'["QL1",[[0,1,1000000000,0,0,[0]]]]',
    "shared": b'["QL1",[[0,1,1000000000,0,1,[1,0]]]]',
    "dual": b'["QL1",[[0,1,1000000000,0,0,[0]],[1,1,1000000000,0,0,[1]]]]',
}
_LEGACY = {
    "program": "877816846eb8a25a38f44d3134f6fff717766e5dcefefd14b53b9cc7c22db08e",
    "certificate": "a600ae58a57b715efe91a054c9f4eb1dcbdd93e9b8924e23af0ca1505e52f27c",
    "waveform": "91c69430ce271bc8e20cd9ab6b72dc711f037e4fa5b64f8a8aba5f3ed0b64f99",
}


def _compare_bytes(expected: bytes, actual: bytes) -> None:
    for offset in range(max(len(expected), len(actual))):
        left = expected[offset : offset + 1].hex()
        right = actual[offset : offset + 1].hex()
        assert left == right, f"offset {offset}: {left or 'EOF'} -> {right or 'EOF'}"


def _slice_bytes(case: str, legacy: dict) -> bytes:
    # 手列的向量使用字节偏移。这里从字段值独立计算各段的长度与位型。
    record = struct.Struct("<QIBQI")
    layout = "shared" if case == "migrated" else "dual"
    first = record.pack(0, 0, 2, 0, 1) + struct.pack("<dd", 1.0, -0.5)
    if case == "migrated":
        wave = json.loads(legacy["waveform"])
        sample = wave["segments"][0]["samples"][0]["array"]
        assert sample["dtype"] == "f64le"
        assert sample["shape"] == [4]
        raw = b64decode(sample["data"], validate=True)
        assert raw == struct.pack("<4d", 0.75, -0.5, 0.25, -0.0)
        records = [record.pack(0, 0, 1, 0, 4) + raw]
    elif case == "short":
        records = [first]
    else:
        real = record.pack(1, 1, 1, 0, 4) + struct.pack("<4d", 0.0, -0.0, 0.5, -1.0)
        records = [first, real, record.pack(2, 0, 0, 2, 1)]
    header = struct.pack("<4sI32sI", b"QW01", 0, sha256(_LAYOUTS[layout]).digest(), len(records))
    body = header + b"".join(records)
    return body + sha256(body).digest()


def _legacy_document(case: str, data: dict) -> None:
    from qaiji.core.program import ProgramIR
    from qaiji.core.trace import dump_certificate, load_certificate
    from qaiji.core.waveform import dump_waveform, load_waveform

    assert data["tags"] == ["0.8.3", "0.8.4"]
    assert data["migration"] == {
        "layout": "shared",
        "ports": ["d0", "z0"],
        "channel": "ch0",
        "kind": "mixed_output",
        "slice": "migrated",
    }
    raw = data[case].encode()
    assert sha256(raw).hexdigest() == _LEGACY[case]
    if case == "program":
        assert ProgramIR.from_json(data[case]).to_json() == data[case]
    elif case == "waveform":
        wave = load_waveform(raw)
        assert wave.channels[0].ports == ("z0", "d0")
        assert dump_waveform(wave) == raw
    else:
        cert = load_certificate(raw)
        assert cert.schema == "qaiji.t.preservation_certificate/1.1"
        assert cert.assumptions.measurement_source == "injected"
        assert cert.assumptions.readout_model == "static_photon_number"
        assert cert.declared_limits == ("readout_chain_bypassed", "readout_resonator_static")
        assert dump_certificate(cert) == raw


_BINDINGS = ("duplicate", "dangling", "undeclared", "grid", "unbound", "basis")


def _grid_binding(samples: list) -> None:
    # 布局先列端口 1，端口号与列表下标不同。
    row = json.loads(_LAYOUTS["shared"])[1][0]
    good, bad = samples
    for sample, rate, error, location in (
        (good, 1_000_000_000, None, None),
        (bad, 500_000_000, "layout_invalid", {"row": 0, "port": 1}),
    ):
        expected = {
            "row": row,
            "grids": {"0": [1_000_000_000, 0], "1": [rate, 0]},
            "mixed_output": True,
            "error": error,
            "location": location,
        }
        _compare_field(expected, sample, "grid.fixture")

        # 按布局顺序找首个冲突。诊断不得取自夹具声明。
        channel, _, hz, origin, _, ports = sample["row"]
        actual = None
        for port in ports:
            if sample["grids"].get(str(port)) != [hz, origin]:
                actual = {"row": channel, "port": port}
                break
        code = "layout_invalid" if actual is not None else None
        _compare_field([error, location], [code, actual], "grid.diagnostic")


def _binding(case: str, data: dict) -> None:
    # 每一对输入只改变一个字段。端口号按旧端口表 d0、z0 排列。
    if case == "grid":
        _grid_binding(data["checks"][case])
        return
    good, bad = data["checks"][case]
    row = json.loads(_LAYOUTS["single" if case == "dangling" else "shared"])[1][0]
    assert _digest(good) == _digest(
        {"row": row, "grid": [row[2], row[3]], "mixed_output": True, "error": None}
    )
    error = "legacy_binding_missing" if case in ("unbound", "basis") else "layout_invalid"
    variants = {
        "duplicate": {"row": [*row[:-1], [1, 0, 0]]},
        "dangling": {"row": [*row[:-1], [1]]},
        "undeclared": {"row": [*row[:4], 0, row[5]]},
        "unbound": {"grid": None},
        "basis": {"mixed_output": False},
    }
    expected = {**good, **variants[case], "error": error}
    assert _digest(bad) == _digest(expected)
    for sample in (good, bad):
        _, _, _, _, mix, ports = sample["row"]
        if case == "duplicate":
            reject = len(set(ports)) != len(ports)
        elif case == "dangling":
            reject = sorted(ports) != list(range(len(ports)))
        elif case == "undeclared":
            reject = len(ports) > 1 and mix == 0
        elif case == "unbound":
            reject = sample["grid"] is None
        else:
            reject = not sample["mixed_output"]
        assert reject == (sample["error"] is not None), case


# 每条替换规则给出段号、起点、右开终点、替换值和是否重算尾摘要。
_WIRE_ERRORS = {
    "length": [0, 65, 69, "00000000", True],
    "overflow": [0, 65, 69, "ffffffff", True],
    "truncated": [None, 198, 199, "", False],
    "wrong_layout": [None, 8, 9, "2f", True],
    "version": [None, 3, 4, "32", True],
    "trailing": [None, 199, 199, "ff", False],
    "kind": [0, 56, 57, "03", True],
    "finite": [0, 69, 77, "000000000000f07f", True],
    "overlap": [2, 155, 163, "0000000000000000", True],
    "digest": [None, 167, 168, "00", False],
}


@pytest.mark.parametrize(
    "case", [*_WIRE_ERRORS, *_LAYOUTS, "mix", "long", "short", "migrated", *_LEGACY, *_BINDINGS]
)
def test_vectors_02(case: str) -> None:
    """逐字节检查布局、切片与旧文档。旧混合输出不拆分。"""
    root = _ROOT / "fixtures"
    wire = json.loads((root / "wire.json").read_bytes(), object_pairs_hook=_unique)
    legacy = json.loads((root / "legacy.json").read_bytes(), object_pairs_hook=_unique)
    if case in _LAYOUTS:
        _compare_bytes(_LAYOUTS[case], wire["layouts"][case].encode())
    elif case in _LEGACY:
        _legacy_document(case, legacy)
    elif case == "mix":
        inputs = wire["mix"]["inputs"]
        assert _digest(inputs) == _digest({"1": [1, -1, 0], "0": [-0.25, 0.5, 0.25]})
        assert len(wire["mix"]["output"]) == 3
        for i, expected in enumerate((0.75, -0.5, 0.25)):
            total = 0.0
            for port in (1, 0):
                total += inputs[str(port)][i]
            assert struct.pack("<d", total) == struct.pack("<d", expected)
            assert struct.pack("<d", expected) == struct.pack("<d", wire["mix"]["output"][i])
    elif case in _WIRE_ERRORS:
        example = wire["wire_invalid"][case]
        assert _digest(example) == _digest(_WIRE_ERRORS[case])
        _, start, end, patch, resign = example
        original = _slice_bytes("long", legacy)
        altered = original[:start] + bytes.fromhex(patch) + original[end:]
        if resign:
            altered = altered[:-32] + sha256(altered[:-32]).digest()
        assert altered != original
    elif case in _BINDINGS:
        _binding(case, wire)
    else:
        actual = bytes.fromhex(wire["slices"][case])
        _compare_bytes(_slice_bytes(case, legacy), actual)


def _route_expectations() -> dict:
    # 按需求表的原始顺序展开编号。证据目录以场景编号命名。
    rows = [
        ("native", [34], [39]),
        ("execute", [29, 30], [34, 35]),
        ("execute", [28, 29], [33, 34]),
        ("execute", [31, 32], [36, 37]),
        ("execute", [20, 21, 22, 23, 37], [22, 23, 24, 25, 42, 43]),
        ("compile", [25], [27]),
        ("reject", [31], [36]),
        ("execute", [39, 40], [46, 48]),
        ("execute", [39, 40], [47, 48]),
        ("reject", [28, 30], [33, 35]),
        ("replay", [41, 42], [49, 50, 51]),
    ]
    native = ["Statistics", "MergeRotationsDAG", "DecomposeToNative"]
    old = ["Parse", "旧语义策略", *native, "适配原生门"]
    device = [
        "Parse",
        "L3",
        *native,
        "ScheduleLowering",
        "PulseLowering",
        "FrameTracking",
        "Waveform",
        "TimedLowering",
        "TimedChecks",
        "发布",
    ]
    return {
        "schema": "routes/1",
        "scenarios": {
            f"S{i}": {
                "fr": [f"FR-{n}" for n in fr],
                "ac": [f"AC-{n}" for n in ac],
                "evidence": f"S{i}/",
                "outcome": outcome,
            }
            for i, (outcome, fr, ac) in enumerate(rows)
        },
        "paths": {
            "S0.default": old,
            "S0.planned": old,
            "S0.device": ["Parse", "旧诊断"],
            **dict.fromkeys((*_SCENARIOS, "TS-1", "TS-2", "TS-3"), device),
            "S6": ["资源检查"],
            "S9": ["结构检查"],
            "S10": [],
        },
        "checks": [
            "trigger_slack",
            "branch_alignment",
            "measurement_freshness",
            "sync_after_shift",
            "rotation_phase_only",
            "fproc_slot_overwrite",
            "element_overlap",
        ],
        "readers": {
            "old_q": ["0.8.3", "0.8.4"],
            "new_q": ["0.9.0"],
            "old_e": ["0.10.0"],
            "new_e": ["0.11.0"],
            "unknown_required": True,
        },
    }


def _acceptance_inputs() -> dict:
    # 限制只适用于对应入口。持续执行的窗口只限制观测次数。
    return {
        "bounds": {
            "S0": {"gates": ["X"], "measurements": 0, "isa": ["absent", "planned", "ValueError"]},
            "S1": {"independent_bits": [1, 6], "7": "measurement_limit"},
            "S2": {"depth": 2, "3": "nesting_limit", "join": "CZ"},
            "S3": {
                "rounds": [1, 2, 3],
                "0": "round_limit",
                "4": "round_limit",
                "nested": "unsupported_loop",
            },
            "S4": {
                "rounds": [1, 2, 3],
                "calls_per_round": 1,
                "2": "call_limit",
                "paths": ["X", "frame"],
            },
            "S5": {"body": "TS-2", "rounds": [2, 4, 8, 16], "17": "round_limit", "unroll": False},
            "S6": {
                "valid_graph": True,
                "C": "accept",
                "C+1": "resource_and_location",
                "missing": "undetermined",
            },
            "S7": {"exit": [0, 1, 7, 17], "prefix": [7, 17], "missing": "undetermined"},
            "S8": {"exit": ["A", "B", "ABA", "BAB"], "prefix": [7, 17], "missing": "undetermined"},
            "S9": {
                "control": "S8",
                "reject": ["dangling_target", "region_crossing", "missing_terminator"],
            },
            "S10": {
                "inputs": ["single", "shared", "distinct"],
                "adapter": "B0",
                "reject": "channel_swap",
            },
        },
        "entrances": {
            "legacy": ["S0"],
            "qasm_and_api": [f"S{i}" for i in range(1, 8)],
            "graph_and_document": ["S8", "S9"],
            "layout_and_bytes": ["S10"],
            "longest_path_measurements": dict.fromkeys(["S1", "S2", "S3", "S4"], 6),
            "unbounded": ["S7", "S8"],
            "direct": {
                "PassManager": "ordered",
                "StagedPassManager": "ordered",
                "LoweringPipeline": "legal_subchain",
                "end": "declared",
            },
            "conversions_as_needed": ["Circuit->DAG", "DAG->Circuit"],
            "barriers": ["measurement", "call", "frame", "control_edge"],
        },
        "dependencies": {
            "Parse": ["source_or_graph"],
            "L3": ["L4", "origin"],
            "ScheduleLowering": ["L3", "native_L4", "platform", "latency"],
            "PulseLowering": ["L2", "L4", "source_refs", "isa_config"],
            "FrameTracking": ["L1", "incoming_frames"],
            "Waveform": ["final_L1", "layout", "sample_rate", "drive_builder", "L2"],
            "TimedLowering": ["final_L1", "L2", "origin", "templates", "build_config"],
            "TimedChecks": ["candidate_isa", "final_L1", "timing_profile", "T2"],
            "发布": ["report", "origin", "layer_digests"],
        },
    }


def _compatibility_inputs() -> dict:
    legacy = json.loads((_ROOT / "fixtures/legacy.json").read_bytes(), object_pairs_hook=_unique)
    certificate = json.loads(legacy["certificate"], object_pairs_hook=_unique)
    assert legacy["tags"] == ["0.8.3", "0.8.4"]
    assert certificate["declared_limits"] == ["readout_chain_bypassed", "readout_resonator_static"]
    return {
        "cross_read": [
            {"producer": f"Q/{version}", "reader": reader, "input": name, "expected": "preserve"}
            for version in legacy["tags"]
            for reader in ("Q/0.9.0", "E/0.11.0")
            for name in ("program", "waveform", "certificate")
        ],
        "certificate": {
            "schema": certificate["schema"],
            "limits": certificate["declared_limits"],
            "trace": False,
            "new_version": "2.0",
        },
        "unknown_required": {
            "readers": ["Q/0.8.3", "Q/0.8.4", "E/0.10.0"],
            "input": {"required": ["unknown"]},
            "expected": "reject_before_decode",
            "reason": "unknown_required",
            "silent_drop": "block_delivery",
        },
        "plugin": {
            "producer": "E/0.10.0",
            "reader": "E/0.11.x",
            "owner": "E",
            "input": ["ordinary", "feedback", "legal_plugin"],
            "expected": "preserve_diagnostics",
            "calls": 1,
            "incompatible": "report_before_execution",
        },
    }


def _compare_field(expected: object, actual: object, path: str) -> None:
    assert type(actual) is type(expected), path
    if isinstance(expected, dict) and isinstance(actual, dict):
        assert set(actual) == set(expected), path
        for key, value in expected.items():
            _compare_field(value, actual[key], f"{path}.{key}")
    elif isinstance(expected, list) and isinstance(actual, list):
        assert len(actual) == len(expected), path
        for index, value in enumerate(expected):
            _compare_field(value, actual[index], f"{path}[{index}]")
    else:
        assert actual == expected, path


@pytest.mark.parametrize("case", ["routes", "acceptance", "compatibility"])
def test_vectors_03(case: str) -> None:
    """逐键检查能力、步骤和旧读者组合。"""
    contracts = json.loads((_ROOT / "contracts.json").read_bytes(), object_pairs_hook=_unique)
    expected = {
        "routes": _route_expectations,
        "acceptance": _acceptance_inputs,
        "compatibility": _compatibility_inputs,
    }[case]()
    assert case in contracts
    _compare_field(expected, contracts[case], case)
