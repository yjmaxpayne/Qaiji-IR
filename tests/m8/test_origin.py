# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""用独立的图和测量记录检查两个前端入口。"""

import itertools
import json
from dataclasses import replace
from pathlib import Path

import pytest

from qaiji.core.program.cfg import Block, ControlFlowGraph, Edge, GraphError, Region
from qaiji.core.program.flow import trace_values
from qaiji.core.program.graph_codec import canonical_bytes, semantic_id

_HEADER = 'OPENQASM 3.0;\ninclude "stdgates.inc";\n'
_FLAT = _HEADER + "qubit q;\nx q;"
_BAD = {
    "tail": ("qubit q; bit t; t = measure q;\nreset q;", "unsupported_statement", "4:1"),
    "variable": ("qubit q; t = measure q;", "undefined_value", "3:10"),
    "repeat": ("bit t; bit t;", "duplicate_id", "3:8"),
    "missing": ("qubit w; x q;", "undefined_value", "3:10"),
    "bound": ("qubit[2] q; x q[2];", "index_range", "3:13"),
    "literal": ("qubit q; bit t; t = measure q;\nif(t==2) x q;", "invalid_condition", "4:1"),
    "operator": ("qubit q; bit t; t = measure q;\nif(t!=1) x q;", "invalid_condition", "4:1"),
    "gate": ("qubit q; bit t; t = measure q;\nif(t) y q;", "unsupported_statement", "4:7"),
    "width": ("qubit[0] q;", "invalid_size", "3:1"),
    "include": ('include "other.inc";', "unsupported_statement", "3:1"),
    "syntax": ("qubit q; x q", "invalid_syntax", "3:13"),
    "ending": ("qubit q; x q;\n  %", "invalid_syntax", "4:3"),
    "lexer": ("qubit q; x q;\n  ☃", "invalid_syntax", "4:3"),
    "bit_bound": ("qubit q; bit[2] t; t[2] = measure q;", "index_range", "3:20"),
    "bit_index": ("qubit q; bit t; t[0] = measure q;", "index_range", "3:17"),
    "array": ("qubit q; bit[1] t; t = measure q;", "index_range", "3:20"),
    "broadcast": ("qubit[2] q; x q;", "index_range", "3:13"),
    "nonliteral": ("qubit q; bit t; t = measure q;\nif(t==t) x q;", "invalid_condition", "4:1"),
    "annotation": ("qubit q;\n@note\nbit a;", "unsupported_statement", "4:1"),
    "inner_note": (
        "qubit q; bit t; t=measure q; if(t) {\n@note\nx q;}",
        "unsupported_statement",
        "4:1",
    ),
}


def _flat_pair(count):
    fixture = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())
    plan = fixture["programs"]["S1"]
    assert count in plan["counts"] and 1 <= count <= 6
    names = "zacdbf"[:count]
    qubits = list(reversed(range(count)))
    source = _HEADER + f"qubit[{count}] q;\n" + "".join(f"bit {name};\n" for name in names)
    blocks = []
    edges = []
    for i, name in enumerate(names):
        start = plan["measure"][i][0]
        arm = plan["X"][i]
        end = "J" if i + 1 == count else plan["measure"][i + 1][0]
        source += f"{name} = measure q[{qubits[i]}];\nif ({name}) x q[{i}];\n"
        blocks.append(Block(start, "root", (), (("measure", qubits[i], name),), ("branch", name)))
        blocks.append(Block(arm, "root", (), (("X", i),), ("jump",)))
        edges.extend(
            (
                Edge(start + "0", start, end, 0),
                Edge(start + "1", start, arm, 1),
                Edge(arm, arm, end, None),
            )
        )
    blocks.append(Block("J", "root", (), (), ("return", ())))
    expected = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        tuple(blocks),
        tuple(edges),
        (("bit", "bit"),),
        tuple((name, "bit") for name in names),
    )
    return source, expected


def _paths(graph, count):
    blocks = {b.id: b for b in graph.blocks}
    names = "zacdbf"[:count]
    measures = [op for b in graph.blocks for op in b.operations if op[0] == "measure"]
    assert tuple(measures) == tuple(("measure", count - i - 1, n) for i, n in enumerate(names))
    for bits in itertools.product((0, 1), repeat=count):
        visits = list(trace_values(graph, bits))
        assert visits[-1].cursor == count
        gates = [op for v in visits for op in blocks[v.block].operations if op[0] != "measure"]
        expected = [("X", i) for i, bit in enumerate(bits) if bit]
        assert gates == expected


_NESTED = _HEADER + "qubit[2] q; bit a; bit b; bit d; a = measure q[1];\n"
_BRANCH_ERRORS = {
    "partial": ("if (a) d = 1;\nif(d) x q[0];", "undefined_value", "5:1"),
    "escape": ("if (a) {bit t; t = 1;}\nif(t) x q[0];", "scope_escape", "5:1"),
    "assign_range": ("if (a) {\nd = 2;}", "merge_type", "5:1"),
    "compound": ("d += 1;", "unsupported_statement", "4:1"),
    "expression": ("d = a + b;", "invalid_reference", "4:1"),
    "same": ("cz q[0],q[0];", "duplicate_qubit", "4:1"),
    "angle": ("cz(1) q[0],q[1];", "unsupported_statement", "4:1"),
    "modifier": ("inv @ cz q[0],q[1];", "unsupported_statement", "4:1"),
    "duration": ("cz[1ns] q[0],q[1];", "unsupported_statement", "4:1"),
    "single": ("cz q[0];", "unsupported_statement", "4:1"),
    "read": ("d = b;", "undefined_value", "4:1"),
    "local_qubit": ("if(a){\nqubit r;}", "invalid_syntax", "5:1"),
    "local_include": ('if(a){\ninclude "stdgates.inc";}', "invalid_syntax", "5:1"),
    "assign_note": ("if(a){\n@note\nd = 0;}", "unsupported_statement", "5:1"),
}


def _diamond():
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block("I", "root", (), (("measure", 0, "b"),), ("branch", "b")),
            Block("H", "root", (), (("assign", "d", 1), ("X", 0)), ("jump",)),
            Block("L", "root", (), (("assign", "d", 0),), ("jump",)),
            Block("F", "root", (), (("assign", "d", 0),), ("jump",)),
            Block("E", "root", (), (("measure", 1, "a"),), ("branch", "a")),
            Block("J", "root", ("d",), (("CZ", 0, 1),), ("return", ())),
        ),
        (
            Edge("E1", "E", "I", 1),
            Edge("E0", "E", "F", 0),
            Edge("I1", "I", "H", 1),
            Edge("I0", "I", "L", 0),
            *(Edge(name + "J", name, "J", None, ("d",)) for name in "HLF"),
        ),
        (("bit", "bit"),),
        tuple((name, "bit") for name in "abd"),
    )


def _check_nested(frontend):
    fixture = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())
    manual = _diamond()
    built = frontend.build_graph(manual)
    assert built == manual
    for source in fixture["sources"]:
        parsed = frontend.parse_graph(source["text"])
        for graph in (parsed, built):
            blocks = {b.id: b for b in graph.blocks}
            outer = blocks[graph.entry]
            inner = blocks[
                next(e.target for e in graph.edges if e.source == outer.id and e.label == 1)
            ]
            assert inner.terminator[0] == "branch"
            if graph is parsed:
                assert (outer.terminator, inner.terminator) == (
                    ("branch", ("eq", "a", 1)),
                    ("branch", ("eq", "b", 1)),
                )
            for record, expected, gates in (
                ("11", 1, ["X", "CZ"]),
                ("0", 0, ["CZ"]),
                ("10", 0, ["CZ"]),
            ):
                visits = list(trace_values(graph, (int(x) for x in record + "0")))
                assert visits[-1].cursor == len(record)
                assert visits[-1].parameters == (expected,)
                assert type(visits[-1].parameters[0]) is int
                actual = [
                    op[0]
                    for v in visits
                    for op in blocks[v.block].operations
                    if op[0] in ("X", "CZ")
                ]
                assert actual == gates
            assert json.loads(canonical_bytes(graph)) == fixture["canonical"]
            assert semantic_id(graph) == source["semantic"]


def _check_binding(frontend, case):
    declarations = None
    if case == "scope":
        graph = ControlFlowGraph(
            "E",
            (Region("r", None, ("E",), ("J",)), Region("s", "r", ("I",), ("out",))),
            (
                Block("E", "r", (), (), ("jump",)),
                Block("I", "s", (), (("assign", "t", 1),), ("jump",)),
                Block("J", "r", (), (("assign", "a", "t"),), ("return", ())),
            ),
            (Edge("in", "E", "I", None), Edge("out", "I", "J", None)),
            (("bit", "bit"),),
            (("a", "bit"), ("t", "bit")),
        )
        declarations = {"t": "s", "a": "r"}
        expected = ("scope_escape", "blocks.J.operations[0][2]", "s", "r")
    else:
        graph = _diamond()
        kind = "fixed(8,0,signed)" if case == "incoming" else "fixed(0,0,signed)"
        graph = replace(
            graph, types=(*graph.types, ("word", kind)), variables=(*graph.variables, ("w", "word"))
        )
        if case == "incoming":
            graph = replace(
                graph,
                blocks=tuple(
                    replace(b, operations=(("assign", "w", 0),)) if b.id == "F" else b
                    for b in graph.blocks
                ),
                edges=tuple(replace(e, args=("w",)) if e.id == "FJ" else e for e in graph.edges),
            )
            expected = ("merge_type", "edges.FJ.args[0]", "bit", kind)
        elif case == "word":
            graph = replace(
                graph,
                blocks=tuple(
                    replace(b, operations=(("assign", "w", 0), *b.operations)) if b.id == "F" else b
                    for b in graph.blocks
                ),
            )
            expected = ("merge_type", "blocks.F.operations[0][2]", kind, 0)
        else:
            expected = ("merge_type", "types.word", "classical type", kind)
    with pytest.raises(GraphError) as caught:
        frontend.build_graph(graph, declarations=declarations)
    err = caught.value
    assert (err.code, err.location, err.expected, err.actual) == expected


def _check_join(parse, case):
    if case == "both":
        graph = parse(
            _NESTED + "b=measure q[0]; if(a) {if(b)d=1;else d=0;}"
            "else {if(b)d=0;else d=1;}if(d)x q[1];"
        )
        blocks = {b.id: b for b in graph.blocks}
        joins = [b for b in graph.blocks if b.parameters == ("d",)]
        assert len(joins) == 1
        assert sum(e.target == joins[0].id for e in graph.edges) == 4
        for a, b in itertools.product((0, 1), repeat=2):
            visits = list(trace_values(graph, [a, b]))
            join = next(v for v in visits if v.block == joins[0].id)
            assert join.parameters == (int(a == b),)
            assert [op for v in visits for op in blocks[v.block].operations if op[0] == "X"] == [
                ("X", 1)
            ] * int(a == b)
    elif case == "pair":
        graph = parse(_NESTED + "bit z;bit y;if(a){y=0;z=1;}else{z=0;y=1;}")
        assert graph.blocks[-1].parameters == ("z", "y")
        for bit in (0, 1):
            assert list(trace_values(graph, [bit]))[-1].parameters == (bit, 1 - bit)
    elif case == "keep":
        graph = parse(_NESTED + "d=0;if(a)d=1;if(d)x q[0];")
        for bit in (0, 1):
            assert list(trace_values(graph, [bit]))[1 + bit].parameters == (bit,)
    elif case == "copy":
        graph = parse(_NESTED + "d=a;a=measure q[0];if(d)x q[1];")
        assert graph.blocks[0].operations[1] == ("assign", "d", "a")
        assert len(list(trace_values(graph, [1, 0]))) == 3
    elif case == "locals":
        graph = parse(_NESTED + "if(a){bit t;t=1;}else{bit t;t=0;}")
        assert len(graph.variables) == 5
        assert not graph.blocks[-1].parameters
    elif case == "sequence":
        graph = parse(_NESTED + "if(a){b=measure q[0];if(b)x q[1];x q[0];}")
        blocks = {b.id: b for b in graph.blocks}
        for bit in (0, 1):
            visits = list(trace_values(graph, [1, bit]))
            assert [op[1] for v in visits for op in blocks[v.block].operations if op[0] == "X"] == [
                1
            ] * bit + [0]
    else:
        graph = parse(_NESTED + "d=1; if(d)x q[0];")
        assert graph.blocks[0].operations[-1] == ("assign", "d", 1)


@pytest.mark.parametrize(
    "case",
    [
        "legacy",
        "comment",
        "polarity",
        "normalized",
        "undefined",
        "version",
        "indexed",
        "sparse",
        *range(1, 7),
        *_BAD,
        *_BRANCH_ERRORS,
        "nested",
        "scope",
        "incoming",
        "word",
        "unused",
        "both",
        "pair",
        "keep",
        "copy",
        "locals",
        "sequence",
        "constant",
    ],
)
def test_origin_01(case):
    from qaiji.codec import graph as frontend
    from qaiji.codec import qasm3

    parse = frontend.parse_graph
    if case == "nested":
        _check_nested(frontend)
    elif case in ("scope", "incoming", "word", "unused"):
        _check_binding(frontend, case)
    elif case in ("both", "pair", "keep", "copy", "locals", "sequence", "constant"):
        _check_join(parse, case)
    elif case in _BRANCH_ERRORS:
        body, code, position = _BRANCH_ERRORS[case]
        with pytest.raises(GraphError) as caught:
            parse(_NESTED + body)
        error = caught.value
        assert (error.code, error.location) == (code, position)
        assert error.expected != error.actual
    elif case == "legacy":
        parse(_FLAT)
        assert type(qasm3.parse_qasm3(_FLAT)) is qasm3.ParsedQasm3
        with pytest.raises(qasm3.Qasm3UnsupportedConstructError):
            qasm3.parse_qasm3(_HEADER + "qubit q; bit t; while(t) x q;")
    elif case == "comment":
        source = _FLAT + "\n   \n  // x q;\n  // λ\n"
        assert parse(source).blocks[0].operations == (("X", 0),)
    elif case in ("polarity", "normalized", "indexed"):
        prefix = _HEADER + "qubit q; bit[2] z; z[1] = measure q;\n"
        if case == "indexed":
            result = parse(prefix + "if (z[1]) x q;")
            assert result.blocks[0].operations == (("measure", 0, "z[1]"),)
            assert result.blocks[0].terminator == ("branch", "z[1]")
        elif case == "polarity":
            for value in (0, 1):
                graph = parse(prefix + f"if (z[1] == {value}) x q;")
                assert graph.blocks[0].terminator == ("branch", ("eq", "z[1]", value))
                for bit in (0, 1):
                    visits = list(trace_values(graph, [bit]))
                    edge = next(e for e in graph.edges if e.id == visits[1].incoming)
                    assert edge.label == int(bit == value)
                    dest = next(b for b in graph.blocks if b.id == edge.target)
                    assert dest.operations == ((("X", 0),) if bit == value else ())
        else:
            direct = parse(prefix + "if(z[1]) x q;")
            swapped = parse(prefix + "if(z[1]==0) {} else {x q;}")
            assert direct.blocks[0].terminator == ("branch", "z[1]")
            assert swapped.blocks[0].terminator == ("branch", ("eq", "z[1]", 0))
            assert canonical_bytes(swapped) == canonical_bytes(direct)
            assert semantic_id(swapped) == semantic_id(direct)
    elif case == "sparse":
        source = (
            _HEADER
            + "qubit[3] q; bit[8] z; bit a; z[1]=measure q[1]; z[0]=measure q[0]; z[5]=measure q[2];"
        )
        ops = (("measure", 1, "z[1]"), ("measure", 0, "z[0]"), ("measure", 2, "z[5]"))
        manual = ControlFlowGraph(
            "E",
            (Region("r", None, ("E",), ("E",)),),
            (Block("E", "r", (), ops, ("return", ())),),
            (),
            (("bit", "bit"),),
            tuple((key, "bit") for key in ("z[0]", "z[1]", "z[5]", "a")),
        )
        actual = parse(source)
        assert actual.variables == manual.variables
        assert canonical_bytes(actual) == canonical_bytes(frontend.build_graph(manual))
    elif case == "undefined":
        _, good = _flat_pair(1)
        bad = replace(good, blocks=(replace(good.blocks[0], operations=()), *good.blocks[1:]))
        with pytest.raises(GraphError, match="undefined_value"):
            frontend.build_graph(bad)
    elif case == "version":
        with pytest.raises(GraphError, match="unsupported_version"):
            parse(_FLAT.replace("3.0", "2.0"))
    elif type(case) is int:
        source, expected = _flat_pair(case)
        built = frontend.build_graph(expected)
        assert built == expected
        parsed = parse(source)
        for graph in (built, parsed):
            _paths(graph, case)
            assert canonical_bytes(graph) == canonical_bytes(expected)
            assert semantic_id(graph) == semantic_id(expected)
    else:
        body, code, location = _BAD[case]
        with pytest.raises(GraphError) as info:
            parse(_HEADER + body)
        error = info.value
        assert (error.code, error.location) == (code, location)
        assert error.actual != error.expected
        if case in ("syntax", "ending", "lexer"):
            assert error.expected == "OpenQASM 3"
            assert error.actual == {"syntax": "<EOF>", "ending": "%", "lexer": "☃"}[case]
