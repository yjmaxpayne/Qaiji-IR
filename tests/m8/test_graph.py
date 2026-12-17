# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图的构造与区域边界。"""

import json
from dataclasses import replace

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


def _bounded_loop() -> ControlFlowGraph:
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block("E", "root", ("round", "bit_snapshot"), (("measure", 0, "m"),), ("branch", "m")),
            Block(
                "C",
                "root",
                (),
                (("increment", "round", "next_round"), ("below", "next_round", 3, "more")),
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
        sort_keys=True,
    ).encode()


def _check_original_edges(graph: ControlFlowGraph, case: str) -> None:
    edges = {e.id: e for e in graph.edges}
    if case == "B02":
        assert (len(graph.edges), edges.get("C1")) == (
            4,
            Edge("C1", "C", "E", 1, ("next_round", "m")),
        )
    elif case == "B06":
        assert edges.get("X1") == Edge("X1", "X", "X", 1)
    elif case == "B05":
        assert edges["E0"].target == "F"
    elif case == "B16b":
        assert [e.id for e in graph.edges if e.source == "B" and e.label == 1] == ["91"]
    elif case in {"B03", "B04"}:
        bits, path = ("10", "EBJ") if case == "B03" else ("1110", "EBABJ")
        for source, bit, target in zip(path[:-1], bits, path[1:], strict=True):
            successors = [
                e.target for e in graph.edges if e.source == source and e.label == int(bit)
            ]
            assert successors == [target], (source, bit, target, successors)


@pytest.mark.parametrize("case", ["B01", "B02", "B03", "B04", "B05", "B06", "B16a", "B16b"])
def test_graph_02(case: str) -> None:
    """比较独立文档与构造入口。逐边检查读回的原图。"""
    expected = _raw_graph(case)
    document = _document(expected)
    written = graph_codec.dump_graph(expected)
    assert json.dumps(json.loads(written), sort_keys=True).encode() == document
    for data in (document, written):
        # 先检查解码的块，避免后续结构检查掩盖首差。
        if case in {"B01", "B16a"}:
            blocks = {b.id: b for b in graph_codec._decode_document(data)["blocks"]}
            if case == "B01":
                assert blocks["J"].terminator == ("return", ())
            else:
                assert blocks["A"].region == "inner"
        graph = graph_codec.load_graph(data)
        _check_original_edges(graph, case)
        assert graph == expected
        assert _document(graph) == document
