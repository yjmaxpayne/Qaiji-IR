# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""独立检查接口表、手列的原图路径与源码位置。"""

import json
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
    # 夹具仅用整数和无控制字符的字符串。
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
