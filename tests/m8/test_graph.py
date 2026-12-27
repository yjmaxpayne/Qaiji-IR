# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图的构造与区域边界。"""

import json
import sys
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import pytest

from qaiji.core.program import graph_codec
from qaiji.core.program.cfg import Block, ControlFlowGraph, Edge, GraphError, Region


def _two_entries() -> ControlFlowGraph:
    """构造双入口环。两层区域共用入口块和出口边。"""
    return ControlFlowGraph(
        entry="E",
        regions=(
            Region("root", None, ("E",), ("J",)),
            Region("outer", "root", ("B", "A"), ("BJ", "AJ")),
            Region("inner", "outer", ("A", "B"), ("AJ", "BJ")),
        ),
        blocks=(
            Block(
                "B", "inner", (), (("ShiftPhase", 1, 0.25), ("measure", 0, "b")), ("branch", "b")
            ),
            Block("E", "root", (), (("measure", 1, "e"),), ("branch", "e")),
            Block("A", "inner", (), (("X", 0), ("measure", 0, "a")), ("branch", "a")),
            Block("J", "root", (), (("CZ", 0, 1),), ("return", ())),
        ),
        edges=(
            Edge("B1", "B", "A", 1),
            Edge("E0", "E", "A", 0),
            Edge("E1", "E", "B", 1),
            Edge("AJ", "A", "J", 0),
            Edge("A1", "A", "B", 1),
            Edge("BJ", "B", "J", 0),
        ),
        types=(("bit", "bit"),),
        variables=(("e", "bit"), ("a", "bit"), ("b", "bit")),
    )


def _check_boundary(graph: ControlFlowGraph, case: str) -> None:
    root, outer, inner = graph.regions
    assert set(inner.entries) == set(outer.entries) == {"A", "B"}
    assert set(inner.exits) == set(outer.exits) == {"AJ", "BJ"}
    assert graph.edges[2] == Edge("E1", "E", "B", 1)
    assert graph.blocks[-1].terminator == ("return", ())
    if case == "A01":
        expected = ("dangling_target", "edges.E1.target", ("B", "E", "A", "J"), "Z")
        changes = {
            "edges": (*graph.edges[:2], replace(graph.edges[2], target="Z"), *graph.edges[3:])
        }
    elif case == "A03":
        expected = ("missing_terminator", "blocks.J.terminator", 1, 0)
        changes = {"blocks": (*graph.blocks[:-1], replace(graph.blocks[-1], terminator=None))}
    elif case == "A11":
        # 从内层退出后进入兄弟区域。共有祖先无需授权。
        left = replace(inner, id="left", parent="root")
        right = Region("right", "root", ("Y",), ("YJ",))
        blocks = (
            *tuple(
                replace(block, region="left") if block.region == "inner" else block
                for block in graph.blocks
            ),
            Block("Y", "right", (), (), ("jump",)),
        )
        edges = (
            *tuple(
                replace(edge, target="Y") if edge.target == "J" else edge for edge in graph.edges
            ),
            Edge("YJ", "Y", "J", None),
        )
        graph = replace(graph, regions=(root, left, right), blocks=blocks, edges=edges)
        assert graph.edges[3].target == right.entries[0] == "Y"
        expected = ("region_crossing", "edges.AJ.target", "right.entries", "Y")
        changes = {"regions": (root, left, replace(right, entries=()))}
    else:
        expected = {
            "A02": ("region_crossing", "edges.E1.target", "inner.entries", "B"),
            "A06": ("region_crossing", "edges.BJ.source", "outer.exits", "BJ"),
            "A08": ("region_crossing", "edges.E1.target", "outer.entries", "B"),
            "A09": ("region_crossing", "edges.AJ.source", "inner.exits", "AJ"),
        }[case]
        if case == "A02":
            inner = replace(inner, entries=("A",))
        elif case == "A06":
            outer = replace(outer, exits=("AJ",))
        elif case == "A08":
            outer = replace(outer, entries=("A",))
        else:
            inner = replace(inner, exits=("BJ",))
        changes = {"regions": (root, outer, inner)}

    with pytest.raises(GraphError) as caught:
        replace(graph, **changes)
    error = caught.value
    assert (error.code, error.location, error.expected, error.actual) == expected
    assert type(error.actual) is type(expected[-1])


@pytest.mark.parametrize("case", [f"A{i:02d}" for i in range(1, 12)])
def test_graph_01(case: str) -> None:
    """比较原边、环成员、形参顺序和结构诊断。"""
    if case == "A04":
        graph = _two_entries()
        assert [(e.id, e.source, e.target, e.label) for e in graph.edges] == [
            ("B1", "B", "A", 1),
            ("E0", "E", "A", 0),
            ("E1", "E", "B", 1),
            ("AJ", "A", "J", 0),
            ("A1", "A", "B", 1),
            ("BJ", "B", "J", 0),
        ]
        assert graph.cyclic_components() == frozenset({frozenset({"A", "B"})})
    elif case == "A05":
        graph = _bounded_loop()
        assert graph.blocks[0].parameters == ("round", "bit_snapshot")
        assert graph.edges[-1].id == "C1"
        assert graph.edges[-1].args == ("next_round", "m")
    elif case == "A07":
        graph = ControlFlowGraph(
            "E",
            (Region("root", None, ("E",), ("E",)),),
            (
                Block(
                    "E",
                    "root",
                    (),
                    (("measure", 0, "m"), ("ExternCall", 129, ("m",), 2000, "r")),
                    ("return", ("r",)),
                ),
            ),
            (),
            (("bit", "bit"),),
            (("m", "bit"), ("r", "bit")),
            ("bit",),
        )
        assert graph.blocks[0].operations == (
            ("measure", 0, "m"),
            ("ExternCall", 129, ("m",), 2000, "r"),
        )
        _, function_id, _, latency, _ = graph.blocks[0].operations[1]
        assert type(function_id) is type(latency) is int
    elif case == "A10":
        graph = ControlFlowGraph(
            "X",
            (Region("root", None, ("X",), ()),),
            (Block("X", "root", (), (), ("jump",)),),
            (Edge("XX", "X", "X", None),),
            (),
            (),
        )
        assert graph.edges == (Edge("XX", "X", "X", None),)
        assert graph.cyclic_components() == frozenset({frozenset({"X"})})
    else:
        _check_boundary(_two_entries(), case)


def _bounded_loop(limit: int = 3) -> ControlFlowGraph:
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block("E", "root", ("round", "bit_snapshot"), (("measure", 0, "m"),), ("branch", "m")),
            Block(
                "C",
                "root",
                (),
                (("increment", "round", "next_round"), ("below", "next_round", limit, "more")),
                ("branch", "more"),
            ),
            Block("J", "root", (), (("X", 0),), ("return", ())),
        ),
        (
            Edge("E0", "E", "C", 0),
            Edge("E1", "E", "J", 1),
            Edge("C0", "C", "J", 0),
            Edge("C1", "C", "E", 1, ("next_round", "m")),
        ),
        (("word", "fixed(16,0,signed)"), ("bit", "bit")),
        (
            ("round", "word"),
            ("bit_snapshot", "bit"),
            ("m", "bit"),
            ("next_round", "word"),
            ("more", "bit"),
        ),
    )


def _nested_branch() -> ControlFlowGraph:
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block("F", "root", (), (("assign", "d", 0),), ("jump",)),
            Block("E", "root", (), (("measure", 1, "a"),), ("branch", "a")),
            Block("I", "root", (), (("measure", 0, "b"),), ("branch", "b")),
            Block("J", "root", ("d",), (("CZ", 0, 1),), ("return", ())),
            Block("L", "root", (), (("assign", "d", 0),), ("jump",)),
            Block("H", "root", (), (("assign", "d", 1), ("X", 0)), ("jump",)),
        ),
        (
            Edge("E1", "E", "I", 1),
            Edge("E0", "E", "F", 0),
            Edge("FJ", "F", "J", None, ("d",)),
            Edge("I0", "I", "L", 0),
            Edge("I1", "I", "H", 1),
            Edge("LJ", "L", "J", None, ("d",)),
            Edge("HJ", "H", "J", None, ("d",)),
        ),
        (("bit", "bit"),),
        (("a", "bit"), ("b", "bit"), ("d", "bit")),
    )


def _self_loop() -> ControlFlowGraph:
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block("E", "root", (), (("measure", 0, "位"),), ("branch", "位")),
            Block("X", "root", (), (("X", 0), ("measure", 0, "位")), ("branch", "位")),
            Block("J", "root", (), (), ("return", ("位",))),
        ),
        (
            Edge("E0", "E", "J", 0),
            Edge("E1", "E", "X", 1),
            Edge("X0", "X", "J", 0),
            Edge("X1", "X", "X", 1),
        ),
        (("bit", "bit"),),
        (("位", "bit"),),
        ("bit",),
    )


def _raw_graph(case: str) -> ControlFlowGraph:
    if case in {"B01", "B05"}:
        return _nested_branch()
    if case == "B02":
        return _bounded_loop()
    if case == "B06":
        return _self_loop()
    graph = _two_entries()
    return replace(graph, edges=(replace(graph.edges[0], id="91"), *graph.edges[1:]))


def _document(graph: ControlFlowGraph) -> bytes:
    """按原始字段手列文档。键顺序与构造器的参数顺序不同。"""
    return json.dumps(
        {
            "version": "qaiji.cfg/1",
            "entry": graph.entry,
            "regions": [
                {"id": r.id, "entries": r.entries, "exits": r.exits, "parent": r.parent}
                for r in graph.regions
            ],
            "blocks": [
                {
                    "id": b.id,
                    "region": b.region,
                    "operations": b.operations,
                    "parameters": b.parameters,
                    "terminator": b.terminator,
                }
                for b in graph.blocks
            ],
            "edges": [
                {
                    "id": e.id,
                    "source": e.source,
                    "label": e.label,
                    "target": e.target,
                    "args": e.args,
                }
                for e in graph.edges
            ],
            "types": graph.types,
            "variables": graph.variables,
            "result_signature": graph.result_signature,
        },
        default=dict,
        sort_keys=True,
    ).encode()


def _check_original_edges(original: tuple[Edge, ...], case: str) -> None:
    edges = {e.id: e for e in original}
    if case == "B02":
        assert (len(original), edges.get("C1")) == (
            4,
            Edge("C1", "C", "E", 1, ("next_round", "m")),
        )
    elif case == "B06":
        assert (len(original), edges.get("X1")) == (4, Edge("X1", "X", "X", 1))
    elif case == "B05":
        assert edges["E0"].target == "F"
    elif case == "B16b":
        assert [e.id for e in original if e.source == "B" and e.label == 1] == ["91"]
    elif case in {"B03", "B04"}:
        bits, path = ("10", "EBJ") if case == "B03" else ("1110", "EBABJ")
        for source, bit, target in zip(path[:-1], bits, path[1:], strict=True):
            successors = [e.target for e in original if e.source == source and e.label == int(bit)]
            assert successors == [target], (source, bit, target, successors)


def _check_identity(graph: ControlFlowGraph, expected: dict, digest: str | None = None) -> None:
    """从手列表得到字节。先检查原图，再逐项检查规范身份。"""
    data = _document(graph)
    wire = json.dumps(expected, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    wire = wire.replace(rb"\n\b\f\r\t\\n", rb"\u000a\u0008\u000c\u000d\u0009\\n")
    expected = json.loads(wire)
    calculated = sha256(wire).hexdigest()
    if digest is not None:
        assert calculated == digest
    for original in (graph, graph_codec.load_graph(data)):
        restored = graph_codec.load_graph(graph_codec.dump_graph(original))
        for item in (original, restored):
            assert _document(item) == data
            assert graph_codec.canonical_graph(item) == expected
            assert graph_codec.canonical_bytes(item) == wire
            assert graph_codec.semantic_id(item) == calculated


def _check_nested(case: str) -> None:
    graph = _nested_branch()
    assert [edge.label for edge in graph.edges[:2]] == [1, 0]
    assert graph.blocks[0].id == "F" and graph.edges[2].target == "J"
    assert graph.blocks[-1].operations == (("assign", "d", 1), ("X", 0))
    fixture = json.loads(Path(__file__).with_name("fixtures").joinpath("graphs.json").read_bytes())
    expected = fixture["canonical"]
    digest = fixture["sources"][0]["semantic"]
    _check_identity(graph, expected, digest)
    if case == "B09a":
        for bit in (1, 0):
            branch = replace(graph.blocks[1], terminator=("branch", ("eq", "a", bit)))
            edges = (replace(graph.edges[0], label=bit), replace(graph.edges[1], label=1 - bit))
            _check_identity(
                replace(
                    graph,
                    blocks=(graph.blocks[0], branch, *graph.blocks[2:]),
                    edges=(*edges, *graph.edges[2:]),
                ),
                expected,
                digest,
            )
    if case == "B10c":
        join = replace(graph.blocks[3], operations=(("CZ", 0, 1), ("CZ", 1, 0)))
        expected["blocks"][3][2].append(["CZ", 1, 0])
        _check_identity(
            replace(graph, blocks=(*graph.blocks[:3], join, *graph.blocks[4:])), expected
        )


def _check_two_entries() -> None:
    graph = _two_entries()
    root, outer, inner = graph.regions
    assert inner.entries != outer.entries
    _check_identity(
        replace(graph, regions=(outer, root, inner)),
        {
            "version": "qaiji.cfg/1",
            "entry": 0,
            "result_signature": [],
            "regions": [[None, [0], [3]], [0, [1, 2], [2, 4]], [1, [1, 2], [2, 4]]],
            "types": ["bit"],
            "variables": [["e", 0], ["a", 0], ["b", 0]],
            "blocks": [
                [0, [], [["measure", 1, 0]], ["branch", 0]],
                [2, [], [["X", 0], ["measure", 0, 1]], ["branch", 1]],
                [2, [], [["ShiftPhase", 1, "3fd0000000000000"], ["measure", 0, 2]], ["branch", 2]],
                [0, [], [["CZ", 0, 1]], ["return", []]],
            ],
            "edges": [
                [0, 1, 0, []],
                [0, 2, 1, []],
                [1, 3, 0, []],
                [1, 2, 1, []],
                [2, 3, 0, []],
                [2, 1, 1, []],
            ],
        },
    )


def _check_empty_arm() -> None:
    graph = _self_loop()
    expected = {
        "version": "qaiji.cfg/1",
        "entry": 0,
        "result_signature": [0],
        "regions": [[None, [0], [1]]],
        "types": ["bit"],
        "variables": [["位", 0]],
        "blocks": [
            [0, [], [["measure", 0, 0]], ["branch", 0]],
            [0, [], [], ["return", [0]]],
            [0, [], [["X", 0], ["measure", 0, 0]], ["branch", 0]],
        ],
        "edges": [[0, 1, 0, []], [0, 2, 1, []], [2, 1, 0, []], [2, 2, 1, []]],
    }
    _check_identity(graph, expected)
    empty = Block("F", "root", (), (), ("jump",))
    edges = (replace(graph.edges[0], target="F"), *graph.edges[1:], Edge("FJ", "F", "J", None))
    _check_identity(replace(graph, blocks=(*graph.blocks, empty), edges=edges), expected)


def _check_declarations() -> None:
    graph = _bounded_loop()
    start, counter, end = graph.blocks
    start = replace(start, parameters=("z", "a"))
    counter = replace(counter, operations=(("increment", "z", "next_round"), counter.operations[1]))
    variables = (("z", "word"), ("a", "bit"), *graph.variables[2:])
    _check_identity(
        replace(graph, blocks=(start, counter, end), variables=variables),
        {
            "version": "qaiji.cfg/1",
            "entry": 0,
            "result_signature": [],
            "regions": [[None, [0], [2]]],
            "types": ["fixed(16,0,signed)", "bit"],
            "variables": [["z", 0], ["a", 1], ["m", 1], ["next_round", 0], ["more", 1]],
            "blocks": [
                [0, [0, 1], [["measure", 0, 2]], ["branch", 2]],
                [0, [], [["increment", 0, 3], ["below", 3, 3, 4]], ["branch", 4]],
                [0, [], [["X", 0]], ["return", []]],
            ],
            "edges": [[0, 1, 0, []], [0, 2, 1, []], [1, 2, 0, []], [1, 0, 1, [3, 2]]],
        },
    )


_FLOATS = {
    "B11a": (1.5, "3ff8000000000000"),
    "B11b": (-0.0, "8000000000000000"),
    "B11c": (5e-324, "0000000000000001"),
    "B11d": (sys.float_info.max, "7fefffffffffffff"),
}

_STRINGS = {
    "B12a": {"λ": 1, "a": 2},
    "B12b": "λ",
    "B12c": "\n\b\f\r\t\\n",
    "B12d": "\x1f",
    "B12e": '"\\',
    "B12f": {"a": 0, "b": 1},
}


def _check_operands(case: str) -> None:
    if case == "B10b":
        operations = (("ExternCall", "f", ("g",), 10, "f"), ("ExternCall", "g", ("f",), 20, "g"))
        expected = [["ExternCall", "f", [1], 10, 0], ["ExternCall", "g", [0], 20, 1]]
    elif case in _FLOATS:
        value, bits = _FLOATS[case]
        operations = (("ShiftPhase", 1, value),)
        expected = [["ShiftPhase", 1, bits]]
    else:
        operand = 10 if case == "B11e" else _STRINGS[case]
        operations = (("gate", "custom", operand),)
        expected = [["gate", "custom", operand]]
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("E",)),),
        (Block("E", "root", (), operations, ("return", ("g",))),),
        (),
        (("t", "bit"),),
        (("f", "t"), ("g", "t")),
        ("t",),
    )
    if case in _FLOATS:
        restored = graph_codec.load_graph(graph_codec.dump_graph(graph))
        assert restored.blocks[0].operations[0][-1].hex() == value.hex()
    _check_identity(
        graph,
        {
            "version": "qaiji.cfg/1",
            "entry": 0,
            "result_signature": [0],
            "regions": [[None, [0], [0]]],
            "types": ["bit"],
            "variables": [["f", 0], ["g", 0]],
            "blocks": [[0, [], expected, ["return", [1]]]],
            "edges": [],
        },
    )


_SOURCE_CASES = ["B13", "B14a", "B14b", "B14c", "B14d", "B14e", "B15a", "B15b", "B17"]


def _check_pointers() -> None:
    graph = _two_entries()
    data = _document(graph)
    table = json.loads(data)["blocks"]
    assert [b["id"] for b in table] == ["B", "E", "A", "J"]
    assert table[2]["operations"][0] == ["X", 0]
    links = {
        "X": graph_codec.SourceLink("A", "/blocks/2/operations/0", 1, ("E0", "B1")),
        "frame": graph_codec.SourceLink("B", "/blocks/0/operations/0", 3, ("E1", "A1")),
    }
    for item in (graph, graph_codec.load_graph(data)):
        index = graph_codec.index_graph(item, data, links)
        assert index.origins["X"][0] == "/blocks/2/operations/0"
        assert index.origins == {
            "X": ("/blocks/2/operations/0", None, 1, 1, (0, 5)),
            "frame": ("/blocks/0/operations/0", None, 2, 3, (1, 3)),
        }
        assert index.file_digest == sha256(data).hexdigest()
        assert index.nodes == ("E", "A", "B", "J")
        assert index.edges == ("E0", "E1", "AJ", "A1", "BJ", "B1")


def _check_sources(case: str) -> None:
    if case == "B14e":
        return _check_pointers()
    graph = _nested_branch()
    assert graph.blocks[0].id == "F" and graph.entry == "E"
    assert graph.edges[0].id == "E1"
    fixture = json.loads(Path(__file__).with_name("fixtures").joinpath("graphs.json").read_bytes())
    wire = json.dumps(fixture["canonical"], sort_keys=True, separators=(",", ":")).encode()
    # 按词法顺序指定原始块、L4 操作和分支边。两处相同的赋值分别定位。
    routes = {
        "E": ("E", 0, ()),
        "outer": ("E", None, ("E0", "E1")),
        "I": ("I", 1, ()),
        "inner": ("I", None, ("I0", "I1")),
        "H": ("H", None, ()),
        "X": ("H", 2, ("I1",)),
        "L": ("L", None, ()),
        "F": ("F", None, ()),
        "J": ("J", 3, ()),
    }
    for source in fixture["sources"]:
        data = source["text"].encode()
        links = {}
        end = 0
        for key, (block, op, edges) in routes.items():
            token = fixture["tokens"][key].encode()
            start = data.index(token, end)
            end = start + len(token)
            links[key] = graph_codec.SourceLink(block, (start, end), op, edges)
        start, end = source["origins"]["X"][:2]
        assert data[start:end] == b"x q[0];"
        assert len(data[:start].decode()) == start - 1
        for item in (
            graph,
            graph_codec.load_graph(_document(graph)),
            graph_codec.load_graph(graph_codec.dump_graph(graph)),
        ):
            index = graph_codec.index_graph(item, data, links)
            if case == "B17":
                assert index.nodes[0] == "E"
            if case == "B13":
                assert index.canonical == wire
                assert index.semantic_id == source["semantic"]
            if case == "B14a":
                assert set(index.origins) == set(routes)
            if case == "B14b":
                assert index.origins["X"][2] == 5
            if case == "B14c":
                assert index.origins["X"][3] == 2
            if case == "B14d":
                assert index.origins["X"][4] == (4,)
            if case == "B15a":
                assert index.origins["X"][:2] == (start, end)
            if case == "B15b":
                assert index.origin_id == source["origin"]
            assert index.nodes == tuple("EFIJLH")
            assert index.edges == ("E0", "E1", "FJ", "I0", "I1", "LJ", "HJ")
            assert index.file_digest == source["file"]
            assert json.dumps(dict(index.origins), sort_keys=True) == json.dumps(
                source["origins"], sort_keys=True
            )


_BITS = "3ff8000000000000"
_ZERO_BITS = "8000000000000000"
_VALUES = {
    "assign": (
        (("assign", "d", "x"), ["assign", 1, {"$ref": 0}]),
        (("assign", "d", 0), ["assign", 1, 0]),
    ),
    "below": (
        (("below", "d", "x", "x"), ["below", 1, {"$ref": 0}, 0]),
        (("below", "d", 0, "x"), ["below", 1, 0, 0]),
    ),
    "gate": (
        (("gate", "custom", 1.5), ["gate", "custom", {"$f64": _BITS}]),
        (("gate", "custom", _BITS), ["gate", "custom", _BITS]),
    ),
    "nested": (
        (
            ("gate", "custom", {"λ": [1, {"x": -0.0}], "a": True}),
            ["gate", "custom", {"a": True, "λ": [1, {"x": {"$f64": _ZERO_BITS}}]}],
        ),
        (
            ("gate", "custom", {"λ": [1, {"x": _ZERO_BITS}], "a": True}),
            ["gate", "custom", {"a": True, "λ": [1, {"x": _ZERO_BITS}]}],
        ),
    ),
    "phase": (
        (("ShiftPhase", 1, 1.5), ["ShiftPhase", 1, _BITS]),
        (("ShiftPhase", 1, _BITS), ["ShiftPhase", 1, {"$str": _BITS}]),
    ),
    "objects": (
        (("assign", "d", {"$ref": 0}), ["assign", 1, {"$$ref": 0}]),
        (("gate", "custom", {"$f64": _BITS}), ["gate", "custom", {"$$f64": _BITS}]),
        (("ShiftPhase", 1, {"$str": _BITS}), ["ShiftPhase", 1, {"$$str": _BITS}]),
        (
            ("assign", "d", {"$": 1, "$$": 2, "$$f64": 3}),
            ["assign", 1, {"$$": 1, "$$$": 2, "$$$f64": 3}],
        ),
    ),
    "empty": (
        (("assign", "d", 0), ["assign", 1, 0]),
        (("assign", "d", 1), ["assign", 1, 1]),
    ),
}


def _operand_graph(operations: tuple) -> ControlFlowGraph:
    return ControlFlowGraph(
        "E",
        (Region("R", None, ("E",), ("E",)),),
        (Block("E", "R", (), operations, ("return", ("d",))),),
        (),
        (("bit", "bit"),),
        (("x", "bit"), ("d", "bit")),
        ("bit",),
    )


def _graph_input(graph: ControlFlowGraph, route: str) -> ControlFlowGraph:
    data = _document(graph)
    item = graph if route == "direct" else graph_codec.load_graph(data)
    assert _document(item) == data
    assert _document(graph_codec.load_graph(graph_codec.dump_graph(item))) == data
    return item


def _check_distinct_values(case: str, route: str) -> None:
    values = _VALUES[case]
    items = []
    for operation, _ in values:
        operations = (
            (("measure", 0, "x"), operation)
            if case in {"assign", "below", "empty"}
            else (operation,)
        )
        graph = _operand_graph(operations)
        if case in {"gate", "nested", "phase"}:
            graph = replace(
                graph,
                types=(),
                variables=(),
                result_signature=(),
                blocks=(replace(graph.blocks[0], terminator=("return", ())),),
            )
        if case == "empty":
            graph = replace(graph, regions=(*graph.regions, Region("unused", "R", (), ())))
        items.append(_graph_input(graph, route))

    wires = [graph_codec.canonical_bytes(item) for item in items]
    digests = [graph_codec.semantic_id(item) for item in items]
    assert len(set(wires)) == len(set(digests)) == len(values), (wires, digests)
    for item, wire, digest, (_, op) in zip(items, wires, digests, values, strict=True):
        ops = [["measure", 0, 0], op] if case in {"assign", "below", "empty"} else [op]
        result = case not in {"gate", "nested", "phase"}
        projection = {
            "version": "qaiji.cfg/1",
            "entry": 0,
            "regions": [[None, [0], [0]]],
            "blocks": [[0, [], ops, ["return", [1] if result else []]]],
            "edges": [],
            "types": ["bit"] if result else [],
            "variables": [["x", 0], ["d", 0]] if result else [],
            "result_signature": [0] if result else [],
        }
        target = json.dumps(
            projection, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode()
        assert wire == target
        assert digest == sha256(target).hexdigest()
        index = graph_codec.index_graph(item, b"source", {})
        assert index.canonical == target and index.semantic_id == digest


_MISSING = ("undefined_value", ("x", "d"), "missing")
_BAD_OPERANDS = {
    "measure": (("measure", 0, "missing"), "operations[0][2]", _MISSING),
    "extern": (("ExternCall", "x", ("x", "missing"), 9, "d"), "operations[1][2][1]", _MISSING),
    "symbol": (("call", "d", ("x",), 8, "missing"), "operations[1][4]", _MISSING),
    "shape": (("call", "d", "x", 8, "d"), "operations[1][2]", ("invalid_shape", "tuple", "str")),
    "source": (("assign", "d", "missing"), "operations[1][2]", _MISSING),
    "dest": (("assign", 1, 0), "operations[1][1]", ("invalid_shape", "str", "int")),
    "increment": (("increment", 0, "d"), "operations[1][1]", ("invalid_shape", "str", "int")),
    "left": (("below", 0, 3, "d"), "operations[1][1]", ("invalid_shape", "str", "int")),
}


def _check_lookup(case: str, route: str) -> None:
    graph = _operand_graph((("measure", 0, "x"), ("assign", "d", 0)))
    block = graph.blocks[0]
    if case in _BAD_OPERANDS:
        op, field, issue = _BAD_OPERANDS[case]
        operations = list(block.operations)
        operations[0 if case == "measure" else 1] = op
        graph = replace(graph, blocks=(replace(block, operations=tuple(operations)),))
        path = f"blocks.E.{field}"
    elif case == "type":
        graph = replace(
            graph,
            blocks=(replace(block, terminator=("return", ("x",))),),
            variables=(("x", "bit"), ("d", "missing")),
        )
        path, issue = "variables[1][1]", ("unknown_type", ("bit",), "missing")
    else:
        condition = {"x": 1} if case == "branch" else ("eq", "x", 2) if case == "eq" else "x"
        block = replace(
            block,
            parameters=("x", "missing" if case == "params" else "d"),
            terminator=("branch", condition),
        )
        graph = replace(
            graph,
            blocks=(block,),
            regions=(Region("R", None, ("E",), ()),),
            edges=(
                Edge("L", "E", "E", 0, ("x", "missing" if case == "args" else "d")),
                Edge("H", "E", "E", 1, ("d", "x")),
            ),
        )
        path, issue = (
            "blocks.E.terminator[1]",
            ("invalid_shape", "str", "dict" if case == "branch" else "tuple"),
        )
        if case == "params":
            path, issue = "blocks.E.parameters[1]", _MISSING
        if case == "args":
            path, issue = "edges.L.args[1]", _MISSING
    item = _graph_input(graph, route)
    code, expected, actual = issue
    for encode in (
        graph_codec.semantic_id,
        graph_codec.canonical_bytes,
        graph_codec.canonical_graph,
    ):
        with pytest.raises(GraphError) as caught:
            encode(item)
        _check_error(caught.value, code, path, expected, actual)


def _check_declared_arm(route: str) -> None:
    graph = _operand_graph((("measure", 0, "x"),))
    arm = Block("F", "child", (), (), ("jump",))
    head = replace(graph.blocks[0], region="child", terminator=("branch", "x"))
    end = Block("J", "child", (), (), ("return", ("x",)))
    edges = (Edge("left", "E", "F", 0), Edge("right", "E", "J", 1), Edge("join", "F", "J", None))
    root = Region("R", None, ("E",), ("J",))
    for entries in (("E", "F"), ("E",)):
        child = Region("child", "R", entries, ())
        item = _graph_input(
            replace(graph, blocks=(head, arm, end), edges=edges, regions=(root, child)), route
        )
        assert item.regions[1].entries == entries
        index = graph_codec.index_graph(item, b"", {})
        assert index.nodes == (*entries, "J")
        assert json.loads(index.canonical)["regions"][1][1] == list(range(len(entries)))


_PROJECTIONS = [
    f"{route}-{case}"
    for route in ("direct", "document")
    for case in (*_VALUES, *_BAD_OPERANDS, "entry", "type", "branch", "eq", "params", "args")
]


_PATHS = {
    "nested-0": ("0-", "EFJ"),
    "nested-10": ("10-", "EILJ"),
    "nested-11": ("11-", "EIHJ"),
    "bounded-1:1": ("1", "EJ"),
    "bounded-1:0": ("00", "ECJ"),
    "bounded-2:1": ("1", "EJ"),
    "bounded-2:01": ("011", "ECEJ"),
    "bounded-2:00": ("0100", "ECECJ"),
    "bounded-3:1": ("1", "EJ"),
    "bounded-3:01": ("011", "ECEJ"),
    "bounded-3:001": ("01011", "ECECEJ"),
    "bounded-3:000": ("010100", "ECECECJ"),
    "self-0": ("0", "EJ"),
    "self-10": ("10", "EXJ"),
    "self-11111110": ("11111110", "EXXXXXXXJ"),
    "self-111111111111111110": ("111111111111111110", "EXXXXXXXXXXXXXXXXXJ"),
    "self-prefix7": ("11111111", "EXXXXXXXX"),
    "self-prefix17": ("111111111111111111", "EXXXXXXXXXXXXXXXXXX"),
    "dual-00": ("00", "EAJ"),
    "dual-10": ("10", "EBJ"),
    "dual-0110": ("0110", "EABAJ"),
    "dual-1110": ("1110", "EBABJ"),
    "dual-11111110": ("11111110", "EBABABABJ"),
    "dual-prefix7": ("11111111", "EBABABABA"),
    "dual-prefix17": ("111111111111111111", "EBABABABABABABABABA"),
}
_PATH_CASES = [f"{route}-{name}" for route in ("direct", "document") for name in _PATHS]


def _check_path(case: str) -> None:
    """按手列标签逐边检查路径。连字符表示无条件跳转。"""
    route, name = case.split("-", 1)
    kind, key = name.split("-")
    labels, path = _PATHS[name]
    if kind == "bounded":
        limit = int(key.split(":")[0])
        graph = _bounded_loop(limit)
    else:
        graph = {"nested": _nested_branch, "dual": _two_entries, "self": _self_loop}[kind]()
    if route == "document":
        graph = graph_codec.load_graph(_document(graph))
    if kind == "bounded":
        counter = next(block for block in graph.blocks if block.id == "C")
        assert counter.operations[1] == ("below", "next_round", limit, "more")
        assert type(counter.operations[1][2]) is int

    assert graph.entry == path[0]
    for step, (source, bit, target) in enumerate(zip(path[:-1], labels, path[1:], strict=True)):
        label = None if bit == "-" else int(bit)
        (edge,) = (e for e in graph.edges if e.source == source and e.label == label)
        assert type(edge.label) is type(label)
        assert edge.target == target, (step, edge.id, source, label, target, edge.target)


_RAW_CASES = ["B01", "B02", "B03", "B04", "B05", "B06", "B16a", "B16b"]
_NESTED_CASES = ["B07a", "B07b", "B08b", "B08c", "B09a", "B10c"]
_OPERAND_CASES = ["B10b", *_FLOATS, "B11e", *_STRINGS]


@pytest.mark.parametrize(
    "case",
    [
        *_PROJECTIONS,
        *_RAW_CASES,
        *_PATH_CASES,
        *_NESTED_CASES,
        "B08a",
        "B09b",
        "B10a",
        *_OPERAND_CASES,
        *_SOURCE_CASES,
    ],
)
def test_graph_02(case: str) -> None:
    """比较独立文档与构造入口。逐边检查读回的原图。"""
    if case in _PATH_CASES:
        return _check_path(case)
    if case in _PROJECTIONS:
        route, key = case.split("-")
        if key == "entry":
            return _check_declared_arm(route)
        if key in _VALUES:
            return _check_distinct_values(key, route)
        return _check_lookup(key, route)
    if case in _SOURCE_CASES:
        return _check_sources(case)
    if case in _NESTED_CASES:
        return _check_nested(case)
    if case == "B08a":
        return _check_two_entries()
    if case == "B09b":
        return _check_empty_arm()
    if case == "B10a":
        return _check_declarations()
    if case in _OPERAND_CASES:
        return _check_operands(case)
    expected = _raw_graph(case)
    document = _document(expected)
    written = graph_codec.dump_graph(expected)
    assert json.dumps(json.loads(written), sort_keys=True).encode() == document
    for data in (document, written):
        # 结构检查会先报告出度错误，掩盖丢失的原边。
        if case in {"B02", "B06"}:
            _check_original_edges(graph_codec._decode_document(data)["edges"], case)
        if case in {"B01", "B16a"}:
            blocks = {b.id: b for b in graph_codec._decode_document(data)["blocks"]}
            if case == "B01":
                assert blocks["J"].terminator == ("return", ())
            else:
                assert blocks["A"].region == "inner"
        graph = graph_codec.load_graph(data)
        _check_original_edges(graph.edges, case)
        assert graph == expected
        assert _document(graph) == document


def _check_error(error: GraphError, code: str, path: str, expected: object, actual: object) -> None:
    assert (error.code, error.location) == (code, path)
    assert type(error.expected) is type(expected) and error.expected == expected
    assert type(error.actual) is type(actual) and error.actual == actual


def _reject_document(data: bytes, code: str, path: str, expected: object, actual: object) -> None:
    with pytest.raises(GraphError) as caught:
        graph_codec.load_graph(data)
    _check_error(caught.value, code, path, expected, actual)


def _check_raw_document(case: str, data: bytes) -> None:
    if case in {"C02a", "C02b"}:
        if case == "C02a":
            field, duplicate, path = b'"entry": "E"', b'"entry": "E"', "entry"
        else:
            field, duplicate, path = b'"id": "E"', rb'"\u0069d": "E"', "blocks[1].id"
        assert data.count(field) == 1
        raw = data.replace(field, field + b", " + duplicate)
        assert json.loads(raw) == json.loads(data)
        with pytest.raises(GraphError) as caught:
            graph_codec._decode_document(raw)
        _check_error(caught.value, "duplicate_key", path, 1, 2)
        _reject_document(raw, "duplicate_key", path, 1, 2)
    elif case == "C02a-json":
        _reject_document(data[:-1], "invalid_document", "$", "JSON", "syntax error")
    elif case == "C02a-utf8":
        _reject_document(data + b"\xff", "invalid_document", "$", "UTF-8", len(data))
    elif case == "C02a-root":
        _reject_document(b"[]", "invalid_shape", "$", "dict", "tuple")
    else:
        doc = json.loads(data)
        if case == "C02b-row":
            doc["blocks"][2] = None
            _reject_document(
                json.dumps(doc).encode(), "invalid_shape", "blocks[2]", "dict", "NoneType"
            )
        elif case == "C02b-missing":
            del doc["regions"][0]["exits"]
            _reject_document(json.dumps(doc).encode(), "missing_field", "regions[0].exits", 1, 0)
        else:
            row, prefix = (doc, "") if case == "C02a-extra" else (doc["edges"][2], "edges[2].")
            row["unknown"] = 1
            _reject_document(json.dumps(doc).encode(), "unknown_field", prefix + "unknown", 0, 1)


# 图表的结构在两个入口相同。路径包含表索引，便于定位没有合法标识的行。
_SHAPES = {
    "entry": ("entry", 1, "str", "int"),
    "regions": ("regions", {}, "tuple", "dict"),
    "region-id": ("regions[0].id", 1, "str", "int"),
    "region-parent": ("regions[0].parent", 0, "str", "int"),
    "region-entries": ("regions[0].entries", "E", "tuple", "str"),
    "region-exits": ("regions[0].exits[0]", False, "str", "bool"),
    "blocks": ("blocks", None, "tuple", "NoneType"),
    "block-id": ("blocks[2].id", 1, "str", "int"),
    "block-region": ("blocks[2].region", 1, "str", "int"),
    "block-parameters": ("blocks[3].parameters[0]", 1, "str", "int"),
    "block-operations": ("blocks[1].operations", {}, "tuple", "dict"),
    "operation": ("blocks[5].operations[1]", "X", "tuple", "str"),
    "opcode": ("blocks[5].operations[1][0]", 1, "str", "int"),
    "empty": ("blocks[5].operations[1]", (), "opcode", 0),
    "terminator": ("blocks[2].terminator", {}, "tuple", "dict"),
    "edges": ("edges", {}, "tuple", "dict"),
    "edge-id": ("edges[2].id", 1, "str", "int"),
    "edge-source": ("edges[2].source", 1, "str", "int"),
    "edge-target": ("edges[2].target", 1, "str", "int"),
    "edge-args": ("edges[2].args[0]", 1, "str", "int"),
    "types": ("types[0][1]", 1, "str", "int"),
    "variables": ("variables[1][0]", 1, "str", "int"),
    "pair": ("variables[2]", ("d",), 2, 1),
    "result": ("result_signature", {}, "tuple", "dict"),
}


def _change_field(obj, path: list[str], value):
    if not path:
        return value
    key, *rest = path
    if isinstance(obj, (tuple, list)):
        items = list(obj)
        items[int(key)] = _change_field(items[int(key)], rest, value)
        return tuple(items)
    if isinstance(obj, dict):
        return {**obj, key: _change_field(obj[key], rest, value)}
    return replace(obj, **{key: _change_field(getattr(obj, key), rest, value)})


def _check_both_inputs(graph, data, path, value, expected, actual, code="invalid_shape") -> None:
    fields = path.replace("[", ".").replace("]", "").split(".")
    doc = _change_field(json.loads(data), fields, value)
    _reject_document(json.dumps(doc).encode(), code, path, expected, actual)
    with pytest.raises(GraphError) as caught:
        _change_field(graph, fields, value)
    _check_error(caught.value, code, path, expected, actual)


_DOCUMENT_CASES = [
    "C02a",
    "C02b",
    "C02a-json",
    "C02a-utf8",
    "C02a-root",
    "C02a-extra",
    "C02b-row",
    "C02b-missing",
    "C02b-extra",
    "C14",
    "C15a",
    "C15b",
    "C15c",
    *(f"C15c-{name}" for name in _SHAPES),
]


_STRUCTURE_CASES = [
    "C01a",
    "C01b",
    "C01b-parent",
    "C01d",
    "C03-regions",
    "C03-blocks",
    "C03-edges",
    "C03-types",
    "C03-variables",
    "C04a",
    "C04b",
    "C04b-outside",
    "C05",
    "C05-cycle",
    "C06",
    "C08a",
    "C08b",
    "C08c",
    "C09a",
    "C09a-mismatch",
    "C09b",
    "C10a",
    "C10b",
    "C10b-root",
    "C10b-source",
    "C10b-target",
]


_TERMINATOR_CASES = [
    "C01c",
    "C07a",
    "C07b",
    "C07b-bool",
    "C07a-count",
    "C07a-extra",
    "C11a",
    "C11a-short",
    "C11b",
    "C11b-tail",
    "C11b-name",
    "C11b-type",
    "C11b-value",
    "C12a",
    "C12a-results",
    "C12a-edge",
    "C12b",
    "C12c",
    "C12c-kind",
    "C12c-branch",
    "C13a",
    "C13a-extra",
    "C13b",
    "C13b-target",
]


def _terminator_input(case: str):
    if case == "C01c" or case.startswith("C07"):
        graph = _two_entries()
        assert graph.blocks[-1].terminator == ("return", ())
        assert graph.edges[1:3] == (Edge("E0", "E", "A", 0), Edge("E1", "E", "B", 1))
        assert graph.edges[4] == Edge("A1", "A", "B", 1)
        if case == "C01c":
            changes = {"blocks": (*graph.blocks[:-1], replace(graph.blocks[-1], terminator=None))}
            return graph, changes, ("missing_terminator", "blocks.J.terminator", 1, 0)
        if case == "C07a-count":
            edges = (*graph.edges[:2], *graph.edges[3:])
            return graph, {"edges": edges}, ("invalid_outdegree", "blocks.E.outgoing", 2, 1)
        if case == "C07a-extra":
            edges = (*graph.edges, Edge("E2", "E", "A", 0))
            return graph, {"edges": edges}, ("invalid_outdegree", "blocks.E.outgoing", 2, 3)
        label, diagnostic = {
            "C07a": (0, ("invalid_labels", "blocks.E.labels", (0, 1), (0, 0))),
            "C07b": (2, ("invalid_label", "edges.E1.label", (0, 1), 2)),
            "C07b-bool": (True, ("invalid_label", "edges.E1.label", "int", "bool")),
        }[case]
        return graph, {"edges": _change_field(graph.edges, ["2", "label"], label)}, diagnostic

    graph = _nested_branch()
    jump, entry, inner, end, low, high = graph.blocks
    assert jump.terminator == ("jump",) and graph.edges[2] == Edge("FJ", "F", "J", None, ("d",))
    assert [e.source for e in graph.edges if e.target == "J"] == ["F", "L", "H"]
    assert end.operations == (("CZ", 0, 1),) and end.terminator == ("return", ())
    assert graph.result_signature == ()
    if case == "C13a":
        edges = (*graph.edges[:2], *graph.edges[3:])
        return graph, {"edges": edges}, ("invalid_outdegree", "blocks.F.outgoing", 1, 0)
    if case == "C13a-extra":
        edges = (*graph.edges, Edge("FJ2", "F", "J", None, ("d",)))
        return graph, {"edges": edges}, ("invalid_outdegree", "blocks.F.outgoing", 1, 2)
    if case == "C13b":
        edges = _change_field(graph.edges, ["2", "label"], 0)
        return graph, {"edges": edges}, ("invalid_label", "edges.FJ.label", None, 0)
    if case == "C13b-target":
        blocks = (replace(jump, terminator=("jump", "J")), *graph.blocks[1:])
        return graph, {"blocks": blocks}, ("invalid_terminator", "blocks.F.terminator", 1, 2)
    if case == "C12c-branch":
        blocks = (jump, replace(entry, terminator=("branch",)), inner, end, low, high)
        return graph, {"blocks": blocks}, ("invalid_terminator", "blocks.E.terminator", 2, 1)
    if case == "C12a-edge":
        edges = (*graph.edges, Edge("JE", "J", "E", None))
        return graph, {"edges": edges}, ("invalid_outdegree", "blocks.J.outgoing", 0, 1)

    if case == "C12b":
        bad = replace(end, operations=(("return", ()), *end.operations), terminator=None)
        diagnostic = ("misplaced_terminator", "blocks.J.operations[0]", 1, 0)
    elif case == "C12c":
        bad = replace(end, operations=(*end.operations, ("return", ())))
        diagnostic = ("multiple_terminators", "blocks.J.terminator", 1, 2)
    elif case.startswith("C11") and case != "C11a":
        pair = ("d", "w")
        signature = ("bit", "fixed")
        if case == "C11b":
            pair, signature = ("d",), ("bit",)
        end = replace(
            end, operations=(*end.operations, ("assign", "w", 12)), terminator=("return", pair)
        )
        graph = replace(
            graph,
            blocks=(jump, entry, inner, end, low, high),
            types=(*graph.types, ("fixed", "fixed(16,0,signed)")),
            variables=(*graph.variables, ("w", "fixed")),
            result_signature=signature,
        )
        if case == "C11b-type":
            return (
                graph,
                {"types": (("bit", "bit"),)},
                ("unknown_type", "result_signature[1]", ("bit",), "fixed"),
            )
        results, diagnostic = {
            "C11a-short": (("d",), ("return_arity", "blocks.J.results", 2, 1)),
            "C11b": (("w",), ("return_type", "blocks.J.results[0]", "bit", "fixed")),
            "C11b-tail": (("d", "d"), ("return_type", "blocks.J.results[1]", "fixed", "bit")),
            "C11b-name": (
                ("z", "w"),
                ("undefined_value", "blocks.J.results[0]", ("a", "b", "d", "w"), "z"),
            ),
            "C11b-value": ((1, "w"), ("invalid_shape", "blocks.J.results[0]", "str", "int")),
        }[case]
        bad = replace(end, terminator=("return", results))
    else:
        term, diagnostic = {
            "C11a": (("return", ("d",)), ("return_arity", "blocks.J.results", 0, 1)),
            "C12a": (("return", (), "E"), ("invalid_terminator", "blocks.J.terminator", 2, 3)),
            "C12a-results": (
                ("return", ""),
                ("invalid_shape", "blocks.J.results", "tuple", "str"),
            ),
            "C12c-kind": (
                ("halt", ()),
                ("invalid_terminator", "blocks.J.terminator", ("branch", "jump", "return"), "halt"),
            ),
        }[case]
        bad = replace(end, terminator=term)
    return graph, {"blocks": (jump, entry, inner, bad, low, high)}, diagnostic


def _structure_input(case: str):
    if case in _TERMINATOR_CASES:
        return _terminator_input(case)
    if case in {"C04a", "C05", "C05-cycle"}:
        graph = _nested_branch()
        names = ("F", "E", "I", "J", "L", "H")
        assert tuple(b.id for b in graph.blocks) == names
        if case == "C04a":
            return graph, {"entry": "Z"}, ("dangling_entry", "entry", names, "Z")
        changes = {"blocks": (*graph.blocks, Block("U", "root", (), (), ("return", ())))}
        if case == "C05-cycle":
            changes = {
                "blocks": (*graph.blocks, Block("U", "root", (), (), ("jump",))),
                "edges": (*graph.edges, Edge("UU", "U", "U", None)),
            }
        return graph, changes, ("unreachable_block", "blocks.U", names, "U")

    graph = _two_entries()
    root, outer, inner = graph.regions
    assert outer.entries == ("B", "A") and inner.entries == ("A", "B")
    assert outer.exits == ("BJ", "AJ") and inner.exits == ("AJ", "BJ")
    assert graph.edges[2] == Edge("E1", "E", "B", 1)
    assert graph.edges[4] == Edge("A1", "A", "B", 1)
    names = ("B", "E", "A", "J")
    if case == "C01a":
        edges = _change_field(graph.edges, ["2", "target"], "Z")
        return graph, {"edges": edges}, ("dangling_target", "edges.E1.target", names, "Z")
    if case == "C06":
        edges = (*graph.edges, Edge("ZJ", "Z", "J", None))
        return graph, {"edges": edges}, ("dangling_source", "edges.ZJ.source", names, "Z")
    if case.startswith("C03-"):
        table = case.removeprefix("C03-")
        index, duplicate = {
            "regions": (1, "outer"),
            "blocks": (1, "E"),
            "edges": (1, "E0"),
            "types": (0, "bit"),
            "variables": (1, "a"),
        }[table]
        rows = getattr(graph, table)
        changes = {table: (*rows, rows[index])}
        return graph, changes, ("duplicate_id", f"{table}[{len(rows)}]", "unique id", duplicate)
    if case.startswith("C08"):
        # 附区没有入边。只沿跨区边检查父链会漏掉这个区域。
        extra = Region("extra", "outer", (), ())
        graph = replace(graph, regions=(*graph.regions, extra))
        parent, diagnostic = {
            "C08a": ("extra", ("invalid_region", "regions.extra.parent", "acyclic", "extra")),
            "C08b": (
                "Z",
                (
                    "invalid_region",
                    "regions.extra.parent",
                    ("root", "outer", "inner", "extra"),
                    "Z",
                ),
            ),
            "C08c": (None, ("invalid_region", "regions", 1, 2)),
        }[case]
        return graph, {"regions": (root, outer, inner, replace(extra, parent=parent))}, diagnostic
    if case == "C09b":
        blocks = _change_field(graph.blocks, ["2", "region"], "Z")
        return (
            graph,
            {"blocks": blocks},
            ("invalid_region", "blocks.A.region", ("root", "outer", "inner"), "Z"),
        )

    if case == "C10b-source":
        # E1 的两端都在附区外。只有源块归属检查能发现这条声明。
        extra = Region("extra", "root", (), ())
        graph = replace(graph, regions=(*graph.regions, extra))
        diagnostic = ("invalid_exit", "regions.extra.exits[0]", "extra.exits", "E1")
        return graph, {"regions": (root, outer, inner, replace(extra, exits=("E1",)))}, diagnostic

    path, value, diagnostic = {
        "C01b": ("2.entries", ("A",), ("region_crossing", "edges.E1.target", "inner.entries", "B")),
        "C01b-parent": (
            "1.entries",
            ("A",),
            ("region_crossing", "edges.E1.target", "outer.entries", "B"),
        ),
        "C01d": ("1.exits", ("AJ",), ("region_crossing", "edges.BJ.source", "outer.exits", "BJ")),
        "C04b": (
            "2.entries",
            ("A", "B", "Z"),
            ("dangling_entry", "regions.inner.entries[2]", names, "Z"),
        ),
        "C04b-outside": (
            "2.entries",
            ("A", "B", "J"),
            ("invalid_entry", "regions.inner.entries[2]", "inner", "J"),
        ),
        "C09a": ("0.entries", ("E", "J"), ("invalid_entry", "regions.root.entries", 1, 2)),
        "C09a-mismatch": ("0.entries", ("J",), ("invalid_entry", "regions.root.entries", "E", "J")),
        "C10a": ("2.exits", ("BJ",), ("region_crossing", "edges.AJ.source", "inner.exits", "AJ")),
        "C10b": (
            "2.exits",
            ("AJ", "BJ", "ZJ"),
            ("dangling_exit", "regions.inner.exits[2]", ("B1", "E0", "E1", "AJ", "A1", "BJ"), "ZJ"),
        ),
        "C10b-root": (
            "0.exits",
            ("J", "Z"),
            ("dangling_exit", "regions.root.exits[1]", names, "Z"),
        ),
        "C10b-target": (
            "2.exits",
            ("AJ", "BJ", "B1"),
            ("invalid_exit", "regions.inner.exits[2]", "inner.exits", "B1"),
        ),
    }[case]
    return graph, {"regions": _change_field(graph.regions, path.split("."), value)}, diagnostic


def _check_structure(case: str) -> None:
    graph, changes, diagnostic = _structure_input(case)
    assert graph_codec.load_graph(_document(graph)) == graph
    if case == "C03-types":
        shared = replace(graph, variables=(*graph.variables, ("bit", "bit")))
        assert graph_codec.load_graph(_document(shared)) == shared
    with pytest.raises(GraphError) as caught:
        replace(graph, **changes)
    _check_error(caught.value, *diagnostic)
    doc = {**json.loads(_document(graph)), **changes}
    _reject_document(json.dumps(doc, default=asdict).encode(), *diagnostic)


_BOUNDARY_CASES = [
    f"{case}-{route}"
    for case in (
        "entry-child",
        "entry-inner",
        "entry-outer",
        "exit-jump",
        "exit-branch",
        "term-only",
        "term-last",
        "term-early",
    )
    for route in ("construct", "document")
]


def _boundary_input(case: str):
    root = Region("R", None, ("E",), ("E",))
    entry = Block("E", "S", (), (), ("return", ()))
    child = Region("S", "R", ("E",), ())
    if case == "entry-child":
        graph = ControlFlowGraph("E", (root, child), (entry,), (), (), ())
        changes = {"regions": (root, replace(child, entries=()))}
        return graph, changes, ("region_crossing", "entry", "S.entries", "E")
    if case in {"entry-inner", "entry-outer"}:
        root = replace(root, exits=("F",))
        outer = replace(child, entries=("E", "F"))
        inner = Region("T", "S", ("F", "E"), ())
        blocks = (replace(entry, id="F", region="T"), Block("E", "T", (), (), ("jump",)))
        graph = ControlFlowGraph(
            "E", (root, outer, inner), blocks, (Edge("EF", "E", "F", None),), (), ()
        )
        assert outer.entries == ("E", "F") and inner.entries == ("F", "E")
        if case == "entry-inner":
            regions = (root, outer, replace(inner, entries=("F",)))
            expected = "T.entries"
        else:
            regions = (root, replace(outer, entries=("F",)), inner)
            expected = "S.entries"
        return graph, {"regions": regions}, ("region_crossing", "entry", expected, "E")
    if case == "exit-jump":
        loop = Block("E", "R", (), (), ("jump",))
        graph = ControlFlowGraph(
            "E", (replace(root, exits=()),), (loop,), (Edge("EE", "E", "E", None),), (), ()
        )
        assert graph.edges[0].source == graph.edges[0].target == "E"
        return graph, {"regions": (root,)}, ("invalid_exit", "regions.R.exits[0]", "return", "jump")
    if case == "exit-branch":
        graph = _two_entries()
        root, outer, inner = graph.regions
        assert root.exits == ("J",) and graph.blocks[1].terminator == ("branch", "e")
        assert outer.entries == ("B", "A") and inner.entries == ("A", "B")
        regions = (replace(root, exits=("J", "E")), outer, inner)
        return (
            graph,
            {"regions": regions},
            ("invalid_exit", "regions.root.exits[1]", "return", "branch"),
        )

    ops = () if case == "term-only" else (("X", 0),)
    entry = replace(entry, region="R", operations=ops)
    graph = ControlFlowGraph("E", (root,), (entry,), (), (), ())
    assert entry.terminator == ("return", ())
    if case == "term-early":
        bad = replace(entry, operations=(entry.terminator, *ops), terminator=None)
        diagnostic = ("misplaced_terminator", "blocks.E.operations[0]", 1, 0)
    else:
        bad = replace(entry, operations=(*ops, entry.terminator), terminator=None)
        index = 0 if case == "term-only" else 1
        assert bad.operations[index] == entry.terminator
        diagnostic = (
            "misplaced_terminator",
            f"blocks.E.operations[{index}]",
            "blocks.E.terminator",
            index,
        )
    return graph, {"blocks": (bad,)}, diagnostic


def _check_program_boundary(case: str) -> None:
    kind, route = case.rsplit("-", 1)
    graph, changes, diagnostic = _boundary_input(kind)
    if route == "document":
        data = _document(graph)
        assert graph_codec.load_graph(data) == graph
        doc = {**json.loads(data), **changes}
        _reject_document(json.dumps(doc, default=asdict).encode(), *diagnostic)
    else:
        with pytest.raises(GraphError) as caught:
            replace(graph, **changes)
        _check_error(caught.value, *diagnostic)


def _parameter_graph(payload):
    return ControlFlowGraph(
        "E",
        (Region("R", None, ("E",), ("E",)),),
        (Block("E", "R", (), (("param", payload),), ("return", ())),),
        (),
        (),
        (),
    )


def _check_deep_parameter(case):
    """用浅层模板拼接手列字节。逐层检查值，避免比较器自身递归。"""
    array = case == "deep-array"
    left, right, step = ("[", "]", "[0]") if array else ('{"x": ', "}", ".x")
    template = json.dumps({"version": "qaiji.cfg/1", **asdict(_parameter_graph("leaf"))})
    canonical = (
        '{"blocks":[[0,[],[["param",leaf]],["return",[]]]],"edges":[],"entry":0,'
        '"regions":[[null,[0],[0]]],"result_signature":[],"types":[],'
        '"variables":[],"version":"qaiji.cfg/1"}'
    )
    limit = sys.getrecursionlimit()
    for depth in (20, limit - 1, limit, limit + 1):
        values = [1, True, -0.0, "位", None]
        payload = {"z": values, "$x": values}
        for _ in range(depth):
            payload = [payload] if array else {"x": payload}
        raw = '[1, true, -0.0, "位", null]'
        leaf = '{"z": ' + raw + ', "$x": ' + raw + "}"
        wire = template.replace('"leaf"', left * depth + leaf + right * depth).encode()
        tagged = '[1,true,{"$f64":"8000000000000000"},"位",null]'
        identity = '{"$$x":' + tagged + ',"z":' + tagged + "}"
        expected = canonical.replace(
            "leaf", left.strip() * depth + identity + right * depth
        ).encode()
        graph = _parameter_graph(payload)
        data = graph_codec.dump_graph(graph)
        assert data == wire
        for current in (graph, graph_codec.load_graph(data)):
            node = current.blocks[0].operations[0][1]
            for _ in range(depth):
                if array:
                    assert type(node) is tuple and len(node) == 1
                    node = node[0]
                else:
                    assert isinstance(node, Mapping) and tuple(node) == ("x",)
                    node = node["x"]
            assert isinstance(node, Mapping) and tuple(node) == ("z", "$x")
            for item in node.values():
                assert type(item) is tuple and item == tuple(values)
                assert tuple(map(type, item)) == (int, bool, float, str, type(None))
                assert item[2].hex() == "-0x0.0p+0"
            assert graph_codec.dump_graph(current) == wire
            assert graph_codec.canonical_bytes(current) == expected
            assert graph_codec.semantic_id(current) == sha256(expected).hexdigest()

        root = "blocks[0].operations[0][1]"
        path = root + step * depth
        if array:
            values[2] = float("-inf")
            issue = ("non_finite", path + ".z[2]", "finite", "-inf")
            with pytest.raises(GraphError) as caught:
                _parameter_graph(payload)
            _check_error(caught.value, *issue)
            _reject_document(wire.replace(b"-0.0", b"-Infinity", 1), *issue)
            bad = wire.replace(b"null]", b"null,]", 1)
            _reject_document(bad, "invalid_document", "$", "JSON", "syntax error")
        else:
            duplicate = wire.replace(b'"$x"', b'"z"')
            _reject_document(duplicate, "duplicate_key", path + ".z", 1, 2)
            payload["x"] = payload
            with pytest.raises(GraphError) as caught:
                _parameter_graph(payload)
            _check_error(caught.value, "invalid_shape", root, "JSON value", "excessive nesting")
    assert sys.getrecursionlimit() == limit


_JSON_CASES = {
    "json-key": b"{2: 1}",
    "json-colon": b'{"x"= 1}',
    "json-end": b"[1}",
    "json-tail": b'{"x": 1}',
    "json-empty": b'{"x": 1}',
    "json-space": b'{\r\n\t"x" : [ { }, [], "\\u4f4d" ] }',
}


def _check_json_case(case):
    template = json.dumps({"version": "qaiji.cfg/1", **asdict(_parameter_graph("leaf"))})
    wire = template.replace('"leaf"', '{"x": 1}').encode()
    assert graph_codec.dump_graph(graph_codec.load_graph(wire)) == wire
    if case == "json-empty":
        return _reject_document(b'{"":{"x":1,"\\u0078":2}}', "duplicate_key", "x", 1, 2)
    data = wire.replace(b'{"x": 1}', _JSON_CASES[case])
    if case == "json-space":
        restored = graph_codec.load_graph(b"\t" + data + b"\n")
        assert (
            graph_codec.dump_graph(restored)
            == json.dumps(json.loads(data), ensure_ascii=False).encode()
        )
        return
    if case == "json-tail":
        data += b" true"
    _reject_document(data, "invalid_document", "$", "JSON", "syntax error")


_PARAMETER_CASES = [
    *_JSON_CASES,
    "deep-array",
    "deep-object",
    "param-array",
    "param-object",
    "param-readonly",
    "param-types",
    "param-term",
    "param-copy",
    "param-key",
    "param-collision",
    "param-inner-key",
    "param-invalid",
    "param-huge",
    "param-cycle",
    "param-opcode",
    "param-name",
    "param-text",
    "param-surrogate-key",
    "param-nonfinite",
    "param-duplicate",
]


def _check_parameter_snapshot(case, graph, data, payload, expected):
    restored = graph_codec.load_graph(data)
    digest = graph_codec.semantic_id(graph)
    if case == "param-object":
        inner = payload["z"][1]
        inner["x"] = "changed"
        payload["z"].append(2)
        payload["a"] = False
        assert inner["x"] == "changed" and len(payload["z"]) == 3 and not payload["a"]
    for current in (graph, restored):
        if case == "param-copy":
            block = deepcopy(current.blocks[0])
            assert block == current.blocks[0]
            assert block.operations[1][1] == expected
            current = deepcopy(current)
            assert current.blocks[0] == block
        wire = graph_codec.dump_graph(current)
        assert json.loads(wire) == json.loads(data)
        assert graph_codec.semantic_id(current) == digest
        for checked in (current, graph_codec.load_graph(wire)):
            value = checked.blocks[0].operations[1][1]
            if case in {"param-readonly", "param-copy"}:
                for obj, key in ((value, "z"), (value["z"][1], "x")):
                    with pytest.raises(TypeError):
                        obj[key] = "changed"
            assert type(value) is type(graph.blocks[0].operations[1][1])
            if case == "param-array":
                assert type(value) is tuple
            else:
                assert isinstance(value, Mapping)
                assert expected == value
            assert value == expected
            if case == "param-types":
                assert type(value["z"]) is tuple
                assert type(value["z"][1]) is type(value)
                items = value["z"][1]["x"]
                assert type(items) is tuple
                assert tuple(map(type, items)) == (int, bool, float, str, type(None))
                assert items[2].hex() == "-0x0.0p+0"
            if case == "param-term":
                bit = checked.blocks[0].terminator[1]
                assert type(bit) is tuple and bit == ("eq", "位", 0)
                assert type(bit[2]) is int


def _check_parameter_case(case):
    if case in _JSON_CASES:
        return _check_json_case(case)
    if case in {"deep-array", "deep-object"}:
        return _check_deep_parameter(case)
    base = _self_loop()
    path = "blocks[0].operations[1][1]"
    payload = {"z": [0, {"y": "λ", "x": [1, True, -0.0, "字", None]}], "a": True}
    expected = {"z": (0, {"y": "λ", "x": (1, True, -0.0, "字", None)}), "a": True}
    if case == "param-array":
        payload, expected = [0], (0,)
    elif case not in {"param-object", "param-types"}:
        payload = {"z": (0, {"y": "λ", "x": 1}), "a": True}
        expected = {"z": (0, {"y": "λ", "x": 1}), "a": True}
    first = base.blocks[0]
    ops = (*first.operations, ("param", payload))
    term = ("branch", ["eq", "位", 0]) if case == "param-term" else first.terminator
    doc = json.loads(_document(base))
    doc["blocks"][0].update(operations=ops, terminator=term)
    data = json.dumps(doc).encode()
    block = replace(first, operations=ops, terminator=term)
    if case == "param-copy":
        assert deepcopy(block) == block
    graph = replace(base, blocks=(block, *base.blocks[1:]))
    if case in {
        "param-array",
        "param-object",
        "param-readonly",
        "param-types",
        "param-term",
        "param-copy",
    }:
        return _check_parameter_snapshot(case, graph, data, payload, expected)
    assert graph_codec.load_graph(data) == graph
    assert json.loads(graph_codec.dump_graph(graph)) == json.loads(data)
    if case == "param-duplicate":
        assert data.count(b'"x":') == 1
        raw = data.replace(b'"x":', b'"x": 1, "x":')
        assert json.loads(raw) == json.loads(data)
        return _reject_document(raw, "duplicate_key", path + ".z[1].x", 1, 2)
    if case == "param-opcode":
        return _check_both_inputs(
            graph, data, "blocks[0].operations[1][0]", "op\ud800", "UTF-8", 2, "invalid_text"
        )
    if case == "param-name":
        return _check_both_inputs(graph, data, "types[0][1]", "p\udfff", "UTF-8", 1, "invalid_text")
    if case == "param-nonfinite":
        bad, issue = {"z": [0, -float("inf")]}, ("non_finite", path + ".z[1]", "finite", "-inf")
    elif case == "param-text":
        bad, issue = {"x": [1, "t\ud800"]}, ("invalid_text", path + ".x[1]", "UTF-8", 1)
    elif case == "param-surrogate-key":
        bad, issue = (
            {"x": [1, {"k\udfff": 0}]},
            ("invalid_text", path + ".x[1].keys[0]", "UTF-8", 1),
        )
    elif case == "param-inner-key":
        bad, issue = (
            {"x": [1, {"key": 0, False: 1}]},
            ("invalid_shape", path + ".x[1].keys[1]", "str", "bool"),
        )
    elif case == "param-invalid":
        bad, issue = {"x": [1, object()]}, ("invalid_shape", path + ".x[1]", "JSON value", "object")
    elif case == "param-cycle":
        bad = []
        bad.append(bad)
        issue = ("invalid_shape", path, "JSON value", "excessive nesting")
    elif case == "param-huge":
        previous = sys.get_int_max_str_digits()
        limit = sys.int_info.str_digits_check_threshold
        try:
            sys.set_int_max_str_digits(limit)
            with pytest.raises(GraphError) as caught:
                _change_field(graph, ["blocks", "0", "operations", "1", "1"], 10**limit)
            _check_error(caught.value, "invalid_shape", path, "decimal integer", "too many digits")
        finally:
            sys.set_int_max_str_digits(previous)
        return
    else:
        bad = {1: "x"} if case == "param-key" else {1: "a", "1": "b"}
        issue = ("invalid_shape", path + ".keys[0]", "str", "int")
    if case in {"param-text", "param-surrogate-key", "param-nonfinite"}:
        doc["blocks"][0]["operations"] = (*first.operations, ("param", bad))
        _reject_document(json.dumps(doc).encode(), *issue)
    with pytest.raises(GraphError) as caught:
        _change_field(graph, ["blocks", "0", "operations", "1", "1"], bad)
    _check_error(caught.value, *issue)


_CONTAINER_CASES = [
    f"{field}-{kind}" for field in ("direct", "wire", "version") for kind in ("array", "object")
]


def _check_container_error(case: str) -> None:
    """先检查浅层提示。深层实值逐层读取，避免比较器本身递归。"""
    graph = ControlFlowGraph(
        "E",
        (Region("R", None, ("E",), ()),),
        (Block("E", "R", (), (), ("jump",)),),
        (Edge("L", "E", "E", None),),
        (),
        (),
    )
    wire = _document(graph)
    assert graph_codec.load_graph(wire) == graph
    field, kind = case.split("-")
    if field == "version":
        prefix, original = b'"version": ', b'"qaiji.cfg/1"'
        code, location, expected = "unsupported_version", "version", "qaiji.cfg/1"
    else:
        prefix, original = b'"label": ', b"null"
        code, location, expected = "invalid_label", "edges.L.label", None
    target = prefix + original
    assert wire.count(target) == 1
    array = kind == "array"
    container = (list if field == "direct" else tuple) if array else dict
    left, right = ("[", ",true]") if array else ('{"位":', ',"a":true}')
    limit = sys.getrecursionlimit()
    # Python 3.14 stops at the size of the C stack, which is far above the recursion limit.
    for depth in (1, *(limit * 2**power for power in range(10))):
        value = 73
        for _ in range(depth):
            value = container((value, True)) if array else {"位": value, "a": True}
        try:
            text = repr(value)
        except RecursionError:
            assert depth > 1
            text = f"<{container.__name__}>"
        else:
            if depth > 1:
                continue

        payload = (left * depth + "73" + right * depth).encode()
        with pytest.raises(GraphError) as caught:
            if field == "direct":
                replace(graph, edges=(replace(graph.edges[0], label=value),))
            else:
                graph_codec.load_graph(wire.replace(target, prefix + payload))
        issue = caught.value
        assert type(issue.code) is str and issue.code == code
        assert type(issue.location) is str and issue.location == location
        assert type(issue.expected) is type(expected) and issue.expected == expected
        node = issue.actual
        if field == "direct":
            assert node is value
        for _ in range(depth):
            assert type(node) is container and len(node) == 2
            if array:
                assert node[1] is True
                node = node[0]
            else:
                assert node["a"] is True
                node = node["位"]
        assert type(node) is int and node == 73
        assert str(issue) == f"{code} at {location}. Expected {expected!r}. Got {text}."
        assert sys.getrecursionlimit() == limit
        if depth > 1:
            return
    pytest.fail("The fixture did not exceed the repr recursion limit.")


_LABEL_CASES = ["label-jump", "label-branch"]


def _check_integer_label(case: str) -> None:
    if case == "label-jump":
        term = ("jump",)
        edges = (Edge("L", "E", "E", None),)
        expected = None
    else:
        term = ("branch", "bit")
        edges = (Edge("L", "E", "E", 0), Edge("R", "E", "E", 1))
        expected = (0, 1)
    graph = ControlFlowGraph(
        "E",
        (Region("R", None, ("E",), ()),),
        (Block("E", "R", (), (), term),),
        edges,
        (("bit", "bit"),),
        (("bit", "bit"),),
    )
    wire = _document(graph)
    assert graph_codec.load_graph(wire) == graph
    assert graph_codec.load_graph(graph_codec.dump_graph(graph)) == graph
    field = b'"label": null' if expected is None else b'"label": 0'
    assert wire.count(field) == 1
    limit = sys.get_int_max_str_digits()
    for label in (73, 10 ** (limit or sys.int_info.default_max_str_digits)):
        with pytest.raises(GraphError) as caught:
            replace(graph, edges=(replace(edges[0], label=label), *edges[1:]))
        issue = ("invalid_label", "edges.L.label", expected, label)
        _check_error(caught.value, *issue)
        if label == 73 or not limit:
            text = repr(label)
            _reject_document(wire.replace(field, b'"label": ' + text.encode()), *issue)
        else:
            text = "<int>"
            raw = wire.replace(field, b'"label": 1' + b"0" * limit)
            _reject_document(raw, "invalid_document", "$", "JSON", "syntax error")
        assert (
            str(caught.value)
            == f"invalid_label at edges.L.label. Expected {expected!r}. Got {text}."
        )
        assert sys.get_int_max_str_digits() == limit


@pytest.mark.parametrize(
    "case",
    _DOCUMENT_CASES
    + _STRUCTURE_CASES
    + _TERMINATOR_CASES
    + _BOUNDARY_CASES
    + _PARAMETER_CASES
    + _LABEL_CASES
    + _CONTAINER_CASES,
)
def test_graph_03(case: str) -> None:
    """先比较合法图，再逐项检查文档和构造入口的首个错误。"""
    if case in _CONTAINER_CASES:
        return _check_container_error(case)
    if case in _LABEL_CASES:
        return _check_integer_label(case)
    if case in _PARAMETER_CASES:
        return _check_parameter_case(case)
    if case in _BOUNDARY_CASES:
        return _check_program_boundary(case)
    if case in _STRUCTURE_CASES + _TERMINATOR_CASES:
        return _check_structure(case)
    graph = _nested_branch()
    data = _document(graph)
    assert graph_codec.load_graph(data) == graph
    assert json.loads(graph_codec.dump_graph(graph)) == json.loads(data)
    if case.startswith("C02"):
        return _check_raw_document(case, data)
    if case == "C14":
        graph = replace(
            graph,
            blocks=(
                *graph.blocks[:-1],
                replace(
                    graph.blocks[-1],
                    operations=(
                        ("assign", "d", 1),
                        ("ShiftPhase", 1, 0.25),
                    ),
                ),
            ),
        )
        data = _document(graph)
        assert graph_codec.load_graph(data) == graph
        assert json.loads(graph_codec.dump_graph(graph)) == json.loads(data)
        path = "blocks[5].operations[1][2]"
        for number in ("inf", "-inf", "nan"):
            _check_both_inputs(graph, data, path, float(number), "finite", number, "non_finite")
        assert data.count(b"0.25") == 1
        _reject_document(data.replace(b"0.25", b"1e999"), "non_finite", path, "finite", "inf")
    elif case.startswith("C15c-"):
        _check_both_inputs(graph, data, *_SHAPES[case.removeprefix("C15c-")])
    elif case == "C15b":
        doc = json.loads(data)
        doc["version"] = "qaiji.cfg/2"
        _reject_document(
            json.dumps(doc).encode(), "unsupported_version", "version", "qaiji.cfg/1", "qaiji.cfg/2"
        )
    else:
        fields = ("entry", "regions", "blocks", "edges", "types", "variables", "result_signature")
        for key in ("version",) if case == "C15a" else fields:
            doc = json.loads(data)
            del doc[key]
            _reject_document(json.dumps(doc).encode(), "missing_field", key, 1, 0)
