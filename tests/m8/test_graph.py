# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""控制流图的构造与区域边界。"""

from dataclasses import replace

import pytest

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
        graph = ControlFlowGraph(
            "E",
            (Region("root", None, ("E",), ("J",)),),
            (
                Block(
                    "E", "root", ("round", "bit_snapshot"), (("measure", 0, "m"),), ("branch", "m")
                ),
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
