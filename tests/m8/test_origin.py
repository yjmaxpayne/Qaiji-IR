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


_LOOP_HEADER = _HEADER + "qubit[2] q; bit m;\n"
_LOOP_BODY = "m = measure q[0]; if (m) { break; }"
_COUNTED = "for int i in [0:2] "
_LOOP_ERRORS = {
    "exit_note": (
        _COUNTED + "{ m = measure q[0];\n@note\nif(m) break; }",
        "unsupported_statement",
        "5:1",
    ),
    "break_note": (
        _COUNTED + "{ m = measure q[0]; if(m) {\n@note\nbreak; } }",
        "unsupported_statement",
        "5:1",
    ),
    "first_expr": ("for int i in [m:2] { x q[1]; }", "unsupported_loop", "4:1"),
    "last_expr": ("for int i in [0:m] { x q[1]; }", "unsupported_loop", "4:1"),
    "redeclare": (_COUNTED + "{\nbit i; }", "duplicate_id", "5:1"),
    "after": (_COUNTED + "{ m = measure q[1]; }\nif(m) x q[1];", "undefined_value", "5:1"),
    "nested_loop": (_COUNTED + "{\n" + _COUNTED + "{ x q[1]; } }", "unsupported_loop", "5:1"),
    "conditional_loop": (
        "m = measure q[0]; if(m) {\n" + _COUNTED + "{ x q[1]; } }",
        "unsupported_loop",
        "5:1",
    ),
    "prior": ("x q[0];\n" + _COUNTED + "{ x q[1]; }", "unsupported_loop", "5:1"),
    "stride": ("for int i in [0:2:4] { x q[1]; }", "unsupported_loop", "4:1"),
    "set": ("for int i in {0,2} { x q[1]; }", "unsupported_loop", "4:1"),
    "empty_range": ("for int i in [1:0] { x q[1]; }", "invalid_range", "4:1"),
    "sized": ("for int[8] i in [0:1] { x q[1]; }", "unsupported_loop", "4:1"),
    "unsigned": ("for uint i in [0:1] { x q[1]; }", "unsupported_loop", "4:1"),
    "bare_break": (_COUNTED + "{\nbreak; }", "unsupported_statement", "5:1"),
    "exit_else": (
        _COUNTED + "{ m = measure q[0];\nif(m) break; else x q[1]; }",
        "unsupported_loop",
        "5:1",
    ),
    "exit_before": (_COUNTED + "{\nif(m) break; }", "undefined_value", "5:1"),
    "shadow": ("for int m in [0:1] { x q[1]; }", "duplicate_id", "4:1"),
    "local_bit": (_COUNTED + "{ bit a; a = measure q[1]; }\nif(a) x q[0];", "scope_escape", "5:1"),
}


def _loop_pair(limit, nested=False):
    header = _LOOP_HEADER + ("bit d;\n" if nested else "")
    body = _LOOP_BODY
    names = [("round", "word"), ("bit_snapshot", "bit"), ("m", "bit")]
    blocks = [
        Block("E", "root", ("round", "bit_snapshot"), (("measure", 0, "m"),), ("branch", "m"))
    ]
    if nested:
        body = """m = measure q[0];
if(m) {
  m = measure q[1];
  if(m) { d = 1; x q[0]; } else d = 0;
} else d = 0;
cz q[0], q[1];
if(d) break;
"""
        names.append(("d", "bit"))
        blocks.extend(
            (
                Block("I", "root", (), (("measure", 1, "m"),), ("branch", "m")),
                Block("H", "root", (), (("assign", "d", 1), ("X", 0)), ("jump",)),
                Block("L", "root", (), (("assign", "d", 0),), ("jump",)),
                Block("F", "root", (), (("assign", "d", 0),), ("jump",)),
                Block("D", "root", ("d",), (("CZ", 0, 1),), ("branch", "d")),
            )
        )
        edges = [
            Edge("E0", "E", "F", 0),
            Edge("E1", "E", "I", 1),
            Edge("I0", "I", "L", 0),
            Edge("I1", "I", "H", 1),
            *(Edge(k + "D", k, "D", None, ("d",)) for k in "HLF"),
        ]
        origin, predicate = "D", "d"
    else:
        edges = []
        origin, predicate = "E", "m"
    blocks.extend(
        (
            Block(
                "C",
                "root",
                (),
                (("increment", "round", "next_round"), ("below", "next_round", limit, "more")),
                ("branch", "more"),
            ),
            Block("J", "root", (), (("X", 0),), ("return", ())),
        )
    )
    edges.extend(
        (
            Edge(origin + "0", origin, "C", 0),
            Edge(origin + "1", origin, "J", 1),
            Edge("C0", "C", "J", 0),
            Edge("C1", "C", "E", 1, ("next_round", predicate)),
        )
    )
    names.extend((("next_round", "word"), ("more", "bit")))
    source = header + f"for int i in [0:{limit - 1}] {{ {body} }} x q[0];"
    return source, ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        tuple(blocks),
        tuple(edges),
        (("word", "fixed(16,0,signed)"), ("bit", "bit")),
        tuple(names),
    )


def _check_rounds(frontend, case):
    parse = frontend.parse_graph
    if case in _LOOP_ERRORS:
        source, code, location = _LOOP_ERRORS[case]
        with pytest.raises(GraphError) as failure:
            parse(_LOOP_HEADER + source)
        error = failure.value
        assert (error.code, error.location) == (code, location)
        assert error.expected and error.actual is not None
        return
    if case == "fixed":
        graph = parse(_LOOP_HEADER + _COUNTED + "{ x q[1]; } x q[0];")
        assert graph.blocks[-1].operations == (("X", 0),)
        assert graph.blocks[0].parameters == ("round",)
        assert graph.blocks[0].operations == (("X", 1),)
        return
    if case == "late_alias":
        graph = parse(
            _HEADER + "qubit q; " + _COUNTED + "{ x q; } bit more; more=measure q; if(more) x q;"
        )
        assert graph.blocks[2].operations == (("measure", 0, "more@0"),)
        assert graph.blocks[2].terminator == ("branch", "more@0")
        assert len(dict(graph.variables)) == 4
        return
    if case == "alias":
        graph = parse(
            _LOOP_HEADER + "bit round; " + _COUNTED + "{ round = measure q[1]; if(round) break; }"
        )
        assert graph.blocks[0].parameters == ("round@loop", "bit_snapshot")
        assert graph.blocks[0].terminator == ("branch", "round")
        return
    if case == "offset":
        graph = parse(_LOOP_HEADER + "for int i in [2:4] { " + _LOOP_BODY + " }")
        assert graph.blocks[1].operations[1][2] == 3
        return
    if case == "inverted_exit":
        graph = parse(_LOOP_HEADER + _COUNTED + "{ m = measure q[1]; if(m==0) break; }")
        assert graph.blocks[0].terminator == ("branch", ("eq", "m", 0))
        visits = list(trace_values(graph, [1, 0, 0], entry_values={"round": 0, "bit_snapshot": 0}))
        assert [v.cursor for v in visits] == [1, 1, 2, 2]
        return
    initial = {"round": int(case == "resume"), "bit_snapshot": 1}
    nested = case == "loop_nested"
    fixture = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())["programs"][
        "S3"
    ]
    assert len(fixture["paths"]) == 9
    for limit in [3] if case != "rounds" else (1, 2, 3):
        source, manual = _loop_pair(limit, nested)
        built = frontend.build_graph(manual, entry_values=initial)
        parsed = parse(source)
        assert built == manual
        for item in (built, parsed):
            by_id = {b.id: b for b in item.blocks}
            by_edge = {edge.id: edge for edge in item.edges}
            (back,) = [edge for edge in item.edges if edge.target == item.entry]
            assert back.args == ("next_round", "d" if nested else "m")
            if case == "resume":
                visits = list(
                    itertools.islice(trace_values(item, [0, 0, 1], entry_values=initial), 7)
                )
                assert (
                    repr([v.parameters for v in visits if v.block == item.entry])
                    == "[(1, 1), (2, 0)]"
                )
                assert visits[-1].cursor == 2
            elif nested:
                for bits, consumed in (("0", 1), ("10", 2)):
                    visits = list(trace_values(item, map(int, bits + "11"), entry_values=initial))
                    assert visits[-1].cursor == consumed + 2
                    ops = [op[0] for v in visits for op in by_id[v.block].operations]
                    assert ops.count("CZ") == ops.count("X") == 2
                    assert ops.index("CZ") < ops.index("increment") < ops.index("X")
            else:
                labels = {item.entry: "E", back.source: "C", item.regions[0].exits[0]: "J"}
                for key, expected, path in fixture["paths"]:
                    count, bits = key.split(":")
                    if int(count) != limit:
                        continue
                    stream = iter(map(int, bits + "1"))
                    visits = list(
                        itertools.islice(trace_values(item, stream, entry_values=initial), 9)
                    )
                    actual = "".join(labels[v.block] for v in visits)
                    assert actual == path
                    assert "".join(str(by_edge[v.incoming].label) for v in visits[1:]) == expected
                    assert repr([v.parameters for v in visits if v.block == item.entry]) == repr(
                        [(0, 1), (1, 0), (2, 0)][: len(bits)]
                    )
                    assert visits[-1].cursor == len(bits) and list(stream) == [1]
            assert canonical_bytes(item) == canonical_bytes(manual)


_WHILE_HEADER = _HEADER + "qubit[3] q; bit m; bit n;\n"
_FIRST = "m = measure q[0];\n"
_REPEAT = "while (m) { x q[0]; m = measure q[0]; }"
_WHILE_ERRORS = {
    "prelude": ("m = 0; " + _FIRST + _REPEAT, "5:1"),
    "absent": (_REPEAT, "4:1"),
    "unmeasured": ("m = 1;\n" + _REPEAT, "5:1"),
    "other": ("n = measure q[0];\n" + _REPEAT, "5:1"),
    "trailing": (_FIRST + _REPEAT + " x q[0];", "5:1"),
    "in_branch": (_FIRST + "if(m) {\n" + _FIRST + _REPEAT + " }", "7:1"),
    "in_for": ("for int i in [0:1] {\n" + _FIRST + _REPEAT + " }", "6:1"),
    "no_repeat": (_FIRST + "while(m) x q[0];", "5:1"),
    "extra": (_FIRST + _REPEAT[:-1] + "m = measure q[0]; }", "5:1"),
    "target": (_FIRST + "while(m) { x q[0];\nn = measure q[0]; }", "6:1"),
    "gate": (_FIRST + "while(m) {\ncz q[0], q[1]; m = measure q[0]; }", "6:1"),
    "marked_x": (_FIRST + "while(m) {\n@skip\nx q[0]; m = measure q[0]; }", "6:1"),
    "marked_bit": (_FIRST + "while(m) { x q[0];\n@skip\nm = measure q[0]; }", "6:1"),
    "literal": (_FIRST + "while(m) { x q[0]; m = 0; }", "5:1"),
}


_WHILE_CASES = (
    *(f"reject_{key}" for key in _WHILE_ERRORS),
    "until_one",
    "until_zero",
    "paths",
    "static",
    "continuous",
    "missing_measure",
)


def _measured_graph():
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


def _check_measured(frontend, case):
    parse = frontend.parse_graph
    if case.startswith("reject_"):
        key = case.removeprefix("reject_")
        body, position = _WHILE_ERRORS[key]
        with pytest.raises(GraphError) as caught:
            parse(_WHILE_HEADER + body)
        error = caught.value
        code = "undefined_value" if key == "other" else "unsupported_loop"
        assert (error.code, error.location) == (code, position)
        assert error.actual != error.expected
        return
    if case in ("until_one", "until_zero"):
        bit = int(case == "until_one")
        source = _HEADER + "qubit[3] q; bit[4] z; z[2] = measure q[2];\n"
        graph = parse(source + f"while(z[2] == {bit}) {{ x q[1]; z[2] = measure q[0]; }}")
        start, repeat, end = graph.blocks
        assert start.operations == (("measure", 2, "z[2]"),)
        assert repeat.operations == (("X", 1), ("measure", 0, "z[2]"))
        assert start.terminator == repeat.terminator == ("branch", ("eq", "z[2]", bit))
        assert end.terminator == ("return", ("z[2]",))
        assert graph.result_signature == ("bit",)
        visits = list(itertools.islice(trace_values(graph, [bit, 1 - bit, bit]), 3))
        assert [v.block for v in visits] == [start.id, repeat.id, end.id]
        assert repr(visits[-1].results) == repr((1 - bit,))
        return
    source = _HEADER + "qubit q; bit 位; 位 = measure q; while(位) { x q; 位 = measure q; }"
    manual = _measured_graph()
    fixture = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())["programs"][
        "S7"
    ]
    for item in (parse(source), frontend.build_graph(manual)):
        if case == "static":
            assert sum(op[0] == "X" for b in item.blocks for op in b.operations) == 1
            assert len(item.blocks) == 3 and len(item.edges) == 4
            assert canonical_bytes(item) == canonical_bytes(manual)
            continue
        if case == "missing_measure":
            visits = trace_values(item, [1])
            assert next(visits).cursor == 1
            with pytest.raises(GraphError) as caught:
                next(visits)
            assert (caught.value.code, caught.value.location) == (
                "undefined_value",
                "measurements[1]",
            )
            continue
        start, repeat, end = item.blocks
        names = {start.id: "E", repeat.id: "X", end.id: "J"}
        if case == "continuous":
            for path in fixture["prefixes"]:
                visits = list(itertools.islice(trace_values(item, itertools.repeat(1)), len(path)))
                assert "".join(names[v.block] for v in visits) == path
                assert [v.cursor for v in visits] == list(range(1, len(path) + 1))
            continue
        paths = [*fixture["paths"], ["110", "110", "EXXJ"]]
        assert [len(p[0]) - 1 for p in paths] == [0, 1, 7, 17, 2]
        for bits, labels, path in paths:
            # 独立沿原边读取固定记录。再检查取值器实际选择的边。
            cursor = item.entry
            blocks = {b.id: b for b in item.blocks}
            for index, bit in enumerate(map(int, bits)):
                current = blocks[cursor]
                if index == 0:
                    assert current.operations == (("measure", 0, "位"),)
                else:
                    assert current.operations == (("X", 0), ("measure", 0, "位"))
                assert current.terminator == ("branch", "位")
                cursor = next(e.target for e in item.edges if e.source == cursor and e.label == bit)
                assert names[cursor] == path[index + 1]
            assert blocks[cursor].terminator == ("return", ("位",))
            stream = iter([*map(int, bits), 1])
            visits = list(itertools.islice(trace_values(item, stream), len(path)))
            assert [v.cursor for v in visits] == [*range(1, len(bits) + 1), len(bits)]
            assert "".join(names[v.block] for v in visits) == path
            assert visits[-1].results == (0,) and list(stream) == [1]
            edges = {e.id: e for e in item.edges}
            actual = [edges[v.incoming] for v in visits[1:]]
            assert repr([edge.label for edge in actual]) == repr(list(map(int, labels)))
            assert [names[edge.source] for edge in actual] == list(path[:-1])
            assert [names[edge.target] for edge in actual] == list(path[1:])
        assert semantic_id(item) == semantic_id(manual)


_VERSION_INPUTS = {
    "first": ("", "1:1"),
    "moved": ("\n// comment\n  ", "3:3"),
    "fake": ("// OPENQASM 2.0;\n/*π*/  ", "2:8"),
    "absent": ("\n  ", "1:1"),
}


def _check_header(frontend, case):
    from qaiji.core.program.graph_codec import dump_graph

    _, mode, kind = case.split("_")
    read = frontend.parse_graph if mode == "graph" else frontend.parse_program
    options = {}
    position = None
    if kind in _VERSION_INPUTS:
        prefix, path = _VERSION_INPUTS[kind]
        code, expected, actual = "unsupported_version", "3 or 3.0", "2.0"
        if kind == "absent":
            actual = None
            data = prefix + "qubit q; x q;"
            assert "OPENQASM" not in data
        else:
            data = prefix + "OPENQASM 2.0;\nqubit q; x q;"
            line, column = map(int, path.split(":"))
            assert data.splitlines()[line - 1][column - 1 :] == "OPENQASM 2.0;"
    else:
        code, expected, actual = "merge_type", "fixed(16,0,signed)", 32768
        path = "blocks.b1.operations[1][2]"
        head = "OPENQASM 3;\nqubit q; bit a;\n"
        if kind == "api":
            _, graph = _loop_pair(32768)
            assert graph.blocks[-2].operations[1] == ("below", "next_round", 32768, "more")
            path = "blocks.C.operations[1][2]"
            options = {"entry_values": {"round": 0, "bit_snapshot": 0}}
            if mode == "build":
                read, data = frontend.build_graph, graph
            else:
                read, data = frontend.parse_graph_document, dump_graph(graph)
        elif kind == "limit":
            data = head + "  for int i in [0:32766] { a = measure q; }"
            result = read(data)
            graph = result if mode == "graph" else result.graph
            assert len(graph.blocks) == 3
            comparison = graph.blocks[1].operations[1]
            assert repr(comparison) == repr(("below", "next_round", 32767, "more"))
            return
        elif kind == "branch":
            data = head + "\n/*π*/  for int i in [1:32768] { a = measure q;\nif(a) x q; }"
            position, path = "4:8", "blocks.b3.operations[1][2]"
        else:
            assert kind == "bound"
            data = head + "  for int i in [0:32767] { a = measure q; }"
            position = "3:3"
        if position:
            line, column = map(int, position.split(":"))
            assert data.splitlines()[line - 1][column - 1 :].startswith("for int i")

    with pytest.raises(GraphError) as caught:
        read(data, **options)
    error = caught.value
    fields = (error.code, error.location, error.expected, error.actual)
    assert repr(fields) == repr((code, path, expected, actual))
    assert getattr(error, "source_location", None) == position
    message = f"{code} at {path}. Expected {expected!r}. Got {actual!r}."
    if position:
        message += f" Source {position}."
    assert str(error) == message


_DIAGNOSTICS = (
    "assign",
    "slot",
    "order",
    "later",
    "join",
    "empty",
    "first",
    "second",
    "scale",
    "latency",
    "extra",
    "unused",
)


def _check_diagnostic(frontend, case):
    from qaiji.core.classical_expr import BitType, FixedType
    from qaiji.core.program.call import FunctionSpec

    _, mode, kind = case.split("_")
    read = frontend.parse_graph if mode == "graph" else frontend.parse_program
    bit = FunctionSpec(129, "v2", (1, 0), BitType(), 2000)
    word = FunctionSpec(131, "v2", (0,), FixedType(16, 12), 2001)
    table = {"decode": bit}
    version = "v2"
    code = "extern_argument"
    source = _HEADER + "extern decode(bit, bit) -> bit;\n"
    if kind in ("assign", "slot", "order", "later", "join", "api"):
        source += "qubit[2] q; bit a; bit z; bit r;\na = measure q[0]; z = measure q[1];\n"
        prefix, position = {
            "assign": ("z = a;\n", "7:1"),
            "slot": ("r = measure q[1];\n", "7:1"),
            "order": ("  ", "6:3"),
            "later": ("r = decode(z, a);\n/*π*/  ", "7:8"),
            "join": ("if (z) { r = measure q[1]; }\n   ", "7:4"),
            "api": ("", None),
        }[kind]
        source += prefix
        if kind in ("order", "later", "api"):
            index = 3 if kind == "later" else 2
            path = f"blocks.b0.operations[{index}][2]"
            expected, actual = (1, 0), (0, 1)
            text = "r = decode(a, z);"
        else:
            block = "b1.operations[0]" if kind == "join" else "b0.operations[3]"
            path = f"blocks.{block}[2][0]"
            expected, actual = "current measurement", "z"
            text = "r = decode(z, a);"
        source += text
    else:
        source += (
            "extern rotate(bit) -> int[16];\n"
            "qubit[2] q; bit a; bit z; bit r; int[16] w;\n"
            "a = measure q[0]; z = measure q[1]; r = decode(z, a);"
        )
        if kind != "unused":
            source += "\nw = rotate(a);"
        position, text = "4:1", "extern rotate"
        if kind in ("first", "empty", "extra"):
            position, text = "3:1", "extern decode"
        if kind == "empty":
            version = ""
            path, expected, actual = "version", "version string", ""
        elif kind == "first":
            version = "v1"
            path, expected, actual = "functions['decode'].version", "v1", "v2"
        elif kind == "second":
            word = word._replace(version="v1")
            path, expected, actual = "functions['rotate'].version", "v2", "v1"
        elif kind == "scale":
            word = word._replace(result_type=FixedType(16, 16))
            code = "result_range"
            path = "functions['rotate'].result_type"
            expected = "bit or signed fixed with 0 <= frac < width <= 32"
            actual = FixedType(16, 16)
        elif kind == "latency":
            word = word._replace(latency_bound_ns=-1)
            path = "functions['rotate'].latency_bound_ns"
            expected, actual = "nonnegative integer", -1
        elif kind == "extra":
            table["other"] = word._replace(version="v3")
            path, expected, actual = "functions['other'].version", "v2", "v3"
        else:
            assert kind == "unused"
            position, text = "5:34", "int[16] w;"
            path, expected, actual = "w", "fixed call target", "w"
        table["rotate"] = word

    if position:
        line, column = map(int, position.split(":"))
        assert source.splitlines()[line - 1][column - 1 :].startswith(text)
        data = source
    else:
        graph = read(source.replace("(a, z)", "(z, a)"), functions=table, version=version)
        (block,) = graph.blocks
        operations = (*block.operations[:2], ("ExternCall", "decode", ("a", "z"), 2000, "r"))
        data = replace(graph, blocks=(replace(block, operations=operations),))
        read = frontend.build_graph

    with pytest.raises(GraphError) as caught:
        read(data, functions=table, version=version)
    error = caught.value
    fields = (error.code, error.location, error.expected, error.actual)
    assert repr(fields) == repr((code, path, expected, actual))
    assert getattr(error, "source_location", None) == position
    message = f"{code} at {path}. Expected {expected!r}. Got {actual!r}."
    if position:
        message += f" Source {position}."
    assert str(error) == message


_CALL_CASES = (
    "decoder_bit",
    "decoder_word",
    "no_table",
    "wrong_type",
    "overwritten",
    "two_sites",
    "loop_sites",
    "old_version",
    "wrong_order",
    "wrong_bound",
    "prior_round",
    "old_slot",
    "literal_arg",
    "no_extern",
    "wrong_width",
    "typed_arg",
    "bad_scale",
    "no_graph_table",
    "float_result",
)


def _check_extern(frontend, case):
    """独立构造有序测量的两个调用。两次调用各自读取测量位。"""
    from qaiji.core.classical_expr import BitType, FixedType
    from qaiji.core.program.call import FunctionSpec

    table = {
        "decode": FunctionSpec(129, "v2", (1, 0), BitType(), 2000),
        "rotate": FunctionSpec(131, "v2", (0,), FixedType(16, 12), 2001),
    }
    source = _HEADER + (
        "extern decode(bit, bit) -> bit;\n"
        "extern rotate(bit) -> int[16];\n"
        "qubit[2] q; bit a; bit z; bit r; int[16] w;\n"
        "a = measure q[0]; z = measure q[1];\n"
        "r = decode(z, a);\n"
        "w = rotate(a);"
    )
    read = (("measure", 0, "a"), ("measure", 1, "z"))
    decode = ("ExternCall", "decode", ("z", "a"), 2000, "r")
    rotate = ("ExternCall", "rotate", ("a",), 2001, "w")
    params = ()
    ops = (*read, decode, rotate)
    version = "v2"
    error = "extern_argument"
    at = "blocks.b0.operations[2]"
    both = False
    if case == "no_table":
        table = {}
        location = "3:1"
    elif case == "wrong_type":
        source = source.replace("-> int[16]", "-> bit")
        location = "4:1"
    elif case in ("overwritten", "old_slot"):
        overwrite = case == "overwritten"
        extra = "z = a;" if overwrite else "r = measure q[1];"
        source = source.replace("r = decode", extra + " r = decode")
        op = ("assign", "z", "a") if overwrite else ("measure", 1, "r")
        ops = (*read, op, decode, rotate)
        location = "blocks.b0.operations[3][2][0]"
        both = True
    elif case == "old_version":
        version = "v1"
        location = "functions['decode'].version"
        both = True
    elif case == "wrong_order":
        source = source.replace("(z, a)", "(a, z)")
        ops = (*read, (*decode[:2], ("a", "z"), *decode[3:]), rotate)
        location = at + "[2]"
        both = True
    elif case == "wrong_bound":
        ops = (*read, (*decode[:3], 2001, "r"), rotate)
        location = at + "[3]"
    elif case == "prior_round":
        params = ("z",)
        ops = (read[0], decode, rotate)
        location = "blocks.b0.operations[1][2][0]"
    elif case == "literal_arg":
        source = source.replace("(z, a)", "(0, a)")
        location = "7:1"
    elif case == "no_extern":
        source = source.replace("extern decode(bit, bit) -> bit;", "")
        location = "7:1"
    elif case == "wrong_width":
        source = source.replace("int[16] w", "int[15] w")
        location = "8:1"
    elif case == "typed_arg":
        source = source.replace("(bit, bit)", "(bit, int[8])")
        location = "3:1"
    elif case == "bad_scale":
        table["rotate"] = table["rotate"]._replace(result_type=FixedType(16, 16))
        error, location = "result_range", "functions['rotate'].result_type"
        both = True
    elif case == "no_graph_table":
        table = {}
        location = at + "[1]"
    elif case == "float_result":
        source = source.replace("-> int[16]", "-> float[16]")
        location = "4:1"
    else:
        location = None

    graph = ControlFlowGraph(
        "b0",
        (Region("root", None, ("b0",), ("b0",)),),
        (Block("b0", "root", params, ops, ("return", ())),),
        (),
        (("bit", "bit"), ("fixed0", "fixed(16,12,signed)")),
        (("a", "bit"), ("z", "bit"), ("r", "bit"), ("w", "fixed0")),
    )
    if case == "prior_round":
        graph = replace(
            graph,
            regions=(Region("root", None, ("b0",), ("b1",)),),
            blocks=(
                Block("b0", "root", params, (*ops, read[1]), ("branch", "r")),
                Block("b1", "root", (), (), ("return", ())),
            ),
            edges=(Edge("back", "b0", "b0", 1, ("z",)), Edge("exit", "b0", "b1", 0)),
        )
    options = {"functions": table, "version": version}
    if not table:
        del options["functions"]
    initial = dict.fromkeys(params, 0)
    if location is not None:
        if both or case not in ("wrong_bound", "prior_round", "no_graph_table"):
            with pytest.raises(GraphError) as caught:
                frontend.parse_graph(source, **options)
            assert (caught.value.code, caught.value.location) == (error, location)
        if both or case in ("wrong_bound", "prior_round", "no_graph_table"):
            with pytest.raises(GraphError) as caught:
                frontend.build_graph(graph, entry_values=initial, **options)
            assert (caught.value.code, caught.value.location) == (error, location)
        return

    if case == "loop_sites":
        loop = source.replace("a = measure", "for int k in [0:1] { a = measure") + " }"
        loop_graph = frontend.parse_graph(loop, **options)
        assert loop_graph.blocks[0].operations == ops
        assert loop_graph.edges[-1].target == "b0"
        assert [s.position for s in frontend.bind_graph_calls(loop_graph, **options)] == [
            ("b0", 2),
            ("b0", 3),
        ]
        return
    parsed = frontend.parse_graph(source, **options)
    built = frontend.build_graph(graph, **options)
    assert built is graph
    assert repr(parsed) == repr(graph)
    assert canonical_bytes(parsed) == canonical_bytes(graph)
    for item in (parsed, built):
        calls = frontend.bind_graph_calls(item, **options)
        if case == "two_sites":
            assert [site.position for site in calls] == [("b0", 2), ("b0", 3)]
            assert [site.key for site in calls] == ["b0:2", "b0:3"]
            continue
        index = int(case == "decoder_word")
        site = calls[index]
        assert repr(site.call.function_id) == ("129", "131")[index]
        assert repr(site.call.latency_bound_ns) == ("2000", "2001")[index]
        assert site.call.args == (("z", "a"), ("a",))[index]
        assert site.call.result == ("r", "w")[index]
        assert site.function == table[("decode", "rotate")[index]]


_DECISIONS = {
    "decode_direct": ("r", "r", 1),
    "decode_zero": ("r==0", ("eq", "r", 0), 0),
    "decode_one": ("r==1", ("eq", "r", 1), 1),
}
_NESTING = {
    "decode_inner": (1, "8:3"),
    "decode_else": (0, "8:3"),
    "decode_api_inner": (1, "blocks.I.terminator"),
    "decode_api_else": (0, "blocks.I.terminator"),
}
_DECODER = "extern decode(bit) -> bit;\n"


def _decision_pair(limit, expr, predicate, nested=None):
    branch = f"if ({expr}) x q;"
    call = ("ExternCall", "decode", ("m",), 2000, "r")
    step = (("increment", "round", "next_round"), ("below", "next_round", limit, "more"))
    blocks = [
        Block("E", "root", ("round",), (("measure", 0, "m"), call), ("branch", predicate)),
        Block("X", "root", (), (("X", 0),), ("jump",)),
        Block("N", "root", (), step, ("branch", "more")),
        Block("J", "root", (), (), ("return", ())),
    ]
    edges = [
        Edge("N1", "N", "E", 1, ("next_round",)),
        Edge("N0", "N", "J", 0),
        Edge("XN", "X", "N", None),
        Edge("E0", "E", "N", 0),
        Edge("E1", "E", "X", 1),
    ]
    if nested is not None:
        prefix = "if (r) " if nested else "if (r) {} else "
        branch = prefix + "{\n  if (m) x q;\n}"
        blocks.append(Block("I", "root", (), (), ("branch", "m")))
        edges[3:] = [
            Edge("E0", "E", "N" if nested else "I", 0),
            Edge("E1", "E", "I" if nested else "N", 1),
            Edge("I0", "I", "N", 0),
            Edge("I1", "I", "X", 1),
        ]
    source = (
        _HEADER
        + _DECODER
        + "qubit q; bit m; bit r;\n"
        + f"for int i in [0:{limit - 1}] {{\n"
        + "m = measure q; r = decode(m);\n"
        + branch
        + "\n}"
    )
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        tuple(blocks),
        tuple(edges),
        (("word", "fixed(16,0,signed)"), ("bit", "bit")),
        (("round", "word"), ("m", "bit"), ("r", "bit"), ("next_round", "word"), ("more", "bit")),
    )
    return source, graph


_COUNTERS = (
    *(f"equal_{limit}_{bit}" for limit in (1, 2, 3) for bit in (0, 1)),
    "renamed",
    "dead_0",
    "dead_1",
    "inverted_0",
    "inverted_1",
    "forward",
    "order",
    "replace",
    "copy",
    "swap",
    "polarity",
    "label",
    "error",
    "mask",
    "reset",
    "in_place",
)


def _counter_case(raw, kind):
    blocks = {b.id: b for b in raw.blocks}
    edges = {e.id: e for e in raw.edges}
    count = blocks["N"]
    increment, compare = count.operations
    if kind.startswith("equal_"):
        bit = int(kind[-1])
        blocks["N"] = replace(count, terminator=("branch", ("eq", "more", bit)))
        edges["N1"] = replace(edges["N1"], label=bit)
        edges["N0"] = replace(edges["N0"], label=1 - bit)
    elif kind in ("swap", "renamed"):
        blocks["E"] = replace(blocks["E"], parameters=("other", "round"))
        if kind == "swap":
            edges["N1"] = replace(edges["N1"], args=("next_round", "round"))
        else:
            edges["N1"] = replace(edges["N1"], args=("other", "next_round"))
            blocks["N"] = replace(
                count,
                id="计",
                operations=(increment, (*compare[:-1], "again")),
                terminator=("branch", "again"),
            )
            blocks = dict(reversed(tuple(blocks.items())))
            edges = {
                key: replace(
                    edge,
                    source="计" if edge.source == "N" else edge.source,
                    target="计" if edge.target == "N" else edge.target,
                )
                for key, edge in reversed(tuple(edges.items()))
            }
        raw = replace(raw, variables=(*raw.variables, ("other", "word"), ("again", "bit")))
    elif "I" in blocks:
        if kind == "forward":
            blocks["I"] = replace(
                blocks["I"], operations=count.operations, terminator=count.terminator
            )
            blocks["X"] = replace(blocks["X"], parameters=("round",))
            edges["I1"] = replace(edges["I1"], args=("next_round",))
        elif kind.startswith("inverted"):
            blocks["I"] = replace(blocks["I"], operations=(("below", "m", 1, "m"),))
            for label in (0, 1):
                key = f"I{label}"
                edges[key] = replace(edges[key], label=1 - label)
        else:
            blocks["I"] = replace(
                blocks["I"],
                operations=(("below", "round", 1, "more"), ("assign", "more", "m")),
                terminator=("branch", "more"),
            )
    elif kind == "in_place":
        blocks["N"] = replace(
            count,
            operations=(
                ("increment", "round", "round"),
                ("X", 0),
                ("below", "round", 2, "more"),
                ("assign", "r", "m"),
            ),
        )
        edges["N1"] = replace(edges["N1"], args=("round",))
    elif kind == "polarity":
        blocks["N"] = replace(count, terminator=("branch", ("eq", "more", 0)))
        blocks["J"] = replace(blocks["J"], parameters=("round",))
        edges["N0"] = replace(edges["N0"], args=("next_round",))
    else:
        copy = ("assign", "next_round", "round")
        operations = {
            "mask": (increment, compare, ("assign", "more", "m")),
            "reset": (("assign", "round", 0), increment, compare),
            "order": (copy, compare, increment),
            "replace": (increment, compare, copy),
            "copy": (copy, compare),
            "label": (increment, ("assign", "more", "m"), (*compare[:-1], "r")),
        }
        blocks["N"] = replace(count, operations=operations[kind])
    return replace(raw, blocks=tuple(blocks.values()), edges=tuple(edges.values()))


def _check_counter(frontend, kind):
    from qaiji.core.classical_expr import BitType
    from qaiji.core.program.call import FunctionSpec
    from qaiji.core.program.flow import check_values

    initial = {"round": 0}
    options = dict(
        functions={"decode": FunctionSpec(129, "版", (0,), BitType(), 2000)}, version="版"
    )
    limit = int(kind.split("_")[1]) if kind.startswith("equal_") else 2
    source, direct = _decision_pair(limit, "r", "r")
    assert canonical_bytes(frontend.parse_graph(source, **options)) == canonical_bytes(direct)
    assert frontend.build_graph(direct, entry_values=initial, **options) is direct
    inner = None
    if kind.startswith(("dead_", "inverted_")):
        inner = int(kind[-1])
    elif kind in ("forward", "error"):
        inner = 1
    if inner is not None:
        _, direct = _decision_pair(limit, "r", "r", inner)
        assert Edge(f"E{inner}", "E", "I", inner) in direct.edges
    if kind in ("swap", "renamed"):
        initial["other"] = 9
    graph = _counter_case(direct, kind)
    check_values(graph, entry_values=initial)
    if kind.startswith("equal_") or kind in ("renamed", "in_place"):
        if kind.startswith("equal_"):
            assert canonical_bytes(graph) == canonical_bytes(direct)
            assert repr(graph.blocks[2].terminator) == repr(
                ("branch", ("eq", "more", int(kind[-1])))
            )
            assert repr(graph.edges[0]) == repr(
                Edge("N1", "N", "E", int(kind[-1]), ("next_round",))
            )
        elif kind == "renamed":
            assert graph.blocks[1].id == "计"
            assert graph.edges[-1].args == ("other", "next_round")
        else:
            assert graph.edges[0].args == ("round",)
        expected = repr(graph)
        built = frontend.build_graph(graph, entry_values=initial, **options)
        assert repr(built) == expected
        return
    with pytest.raises(GraphError) as caught:
        frontend.build_graph(graph, entry_values=initial, **options)
    error = caught.value
    location = "blocks.I.terminator" if inner is not None else "blocks.E.terminator"
    assert repr((error.code, error.location, error.expected, error.actual)) == repr(
        ("unsupported_combination", location, "single condition with extern", "nested if")
    )


# 每项列出使轮号重置的返回位。空集表示两条路径均保留轮号。
_ROUND_SOURCES = {
    "header": (0, 1),
    "local": (),
    "passed": (),
    "true": (1,),
    "false": (0,),
    "both": (0, 1),
    "chain": (),
    "chain_reset": (1,),
    "middle": (0, 1),
    "second": (),
    "second_bad": (0, 1),
    "mixed": (1,),
}


def _round_graph(kind, mode):
    _, raw = _decision_pair(2, "r", "r")
    if mode == "inplace":
        raw = _counter_case(raw, "in_place")
    blocks = {b.id: b for b in raw.blocks}
    edges = {e.id: e for e in raw.edges}
    initial = {"round": 0}
    extra = []
    reset = ("assign", "round", 0)
    if kind == "header":
        blocks["E"] = replace(blocks["E"], operations=(reset, *blocks["E"].operations))
    if kind in ("local", "chain_reset"):
        blocks["X"] = replace(blocks["X"], operations=(*blocks["X"].operations, reset))

    def transfer(key, *values):
        edges[key] = replace(edges[key], args=values)

    if kind in ("passed", "true", "false", "both"):
        extra.append(("zero", "word"))
        blocks["E"] = replace(
            blocks["E"], operations=(("assign", "zero", 0), *blocks["E"].operations)
        )
        blocks["N"] = replace(blocks["N"], parameters=("round",))
        transfer("XN", "zero" if kind in ("true", "both") else "round")
        transfer("E0", "zero" if kind in ("false", "both") else "round")
    elif kind in ("second", "second_bad", "mixed"):
        extra.extend((("seed", "word"), ("spare", "word")))
        initial["seed"] = 0
        blocks["E"] = replace(blocks["E"], parameters=("round", "seed"))
        transfer("N1", *edges["N1"].args, "seed")
        blocks["N"] = replace(blocks["N"], parameters=("spare", "round"))
        for key in ("XN", "E0"):
            swap = kind == "second_bad" or (kind == "mixed" and key == "XN")
            values = ("round", "seed") if swap else ("seed", "round")
            transfer(key, *values)
    elif kind in ("chain", "chain_reset", "middle"):
        blocks["M"] = Block("M", "root", (), (reset,), ("jump",))
        edges["MN"] = Edge("MN", "M", "N", None)
        for key in ("XN", "E0"):
            edges[key] = replace(edges[key], target="M")
        if kind != "middle":
            extra.append(("temp", "word"))
            blocks["M"] = replace(blocks["M"], parameters=("temp",), operations=())
            blocks["N"] = replace(blocks["N"], parameters=("round",))
            transfer("XN", "round")
            transfer("E0", "round")
            transfer("MN", "temp")
    return replace(
        raw,
        blocks=tuple(blocks.values()),
        edges=tuple(edges.values()),
        variables=(*raw.variables, *extra),
    ), initial


def _check_round_source(frontend, case):
    from qaiji.core.classical_expr import BitType
    from qaiji.core.program.call import FunctionSpec
    from qaiji.core.program.flow import check_values

    kind, mode = case.removeprefix("round_source_").rsplit("_", 1)
    graph, initial = _round_graph(kind, mode)
    check_values(graph, entry_values=initial)
    resets = _ROUND_SOURCES[kind]
    header = graph.blocks[0]
    assert header.operations[-1] == ("ExternCall", "decode", ("m",), 2000, "r")
    assert graph.edges[0].args[0] == ("round" if mode == "inplace" else "next_round")
    for bit in (0, 1):
        operations = (*header.operations[:-1], ("assign", "r", bit))
        mirror = replace(graph, blocks=(replace(header, operations=operations), *graph.blocks[1:]))
        visits = trace_values(mirror, itertools.repeat(0), entry_values=initial)
        path = (
            "E"
            + ("X" if bit else "")
            + ("M" if kind.startswith("chain") or kind == "middle" else "")
            + "N"
        )
        expected = path * 3 if bit in resets else path * 2 + "J"
        rounds = (0, 1, 1) if bit in resets else (0, 1)
        observed = list(itertools.islice(visits, len(path) * 3))
        assert (
            "".join(v.block for v in observed),
            tuple(v.parameters[0] for v in observed if v.block == "E"),
        ) == (expected, rounds)

    options = dict(
        functions={"decode": FunctionSpec(129, "版", (0,), BitType(), 2000)},
        version="版",
        entry_values=initial,
    )
    if not resets:
        original = repr(graph)
        built = frontend.build_graph(graph, **options)
        assert repr(built) == original
        return
    with pytest.raises(GraphError) as caught:
        frontend.build_graph(graph, **options)
    error = caught.value
    assert repr((error.code, error.location, error.expected, error.actual)) == repr(
        (
            "unsupported_combination",
            "blocks.E.terminator",
            "single condition with extern",
            "nested if",
        )
    )


# 局部变量可以改名。不同路径必须从同一列取得轮号。
_ALIAS_CASES = (
    "same",
    "alias",
    "reuse",
    "flip",
    "flip_bad",
    "flip_mixed",
    "chain",
    "reset",
    "head",
    "wrong",
    "left",
    "right",
    "split",
    "split_reverse",
)


def _alias_graph(kind, mode):
    base = {
        "flip": "second",
        "flip_bad": "second_bad",
        "flip_mixed": "mixed",
        "chain": "chain",
        "reset": "chain_reset",
    }.get(kind, "passed")
    graph, initial = _round_graph(base, "separate" if kind == "reuse" else mode)
    blocks = {b.id: b for b in graph.blocks}
    edges = {e.id: e for e in graph.edges}
    extra = []
    names = {}
    if kind.startswith("flip"):
        names = {"round": "spare", "spare": "round"}
    elif kind == "reuse":
        names = {"round": "next_round"}
    elif kind != "same":
        names = {"round": "local_round"}
        extra.append(("local_round", "word"))

    count = blocks["N"]
    blocks["N"] = replace(
        count,
        parameters=tuple(names.get(v, v) for v in count.parameters),
        operations=tuple(tuple(names.get(v, v) for v in op) for op in count.operations),
    )
    back = edges["N1"]
    edges["N1"] = replace(back, args=tuple(names.get(v, v) for v in back.args))
    step = edges["N1"].args[0]
    head = blocks["E"]
    if kind == "head":
        blocks["E"] = replace(head, operations=(("assign", "round", 0), *head.operations))
    elif kind == "wrong":
        extra.append(("other", "word"))
        initial["other"] = 9
        blocks["E"] = replace(head, parameters=("other", "round"))
        edges["N1"] = replace(back, args=(step, "round"))
    elif kind in ("left", "right", "split", "split_reverse"):
        extra.append(("seed", "word"))
        initial = {"round": 7, "seed": 0} if kind == "right" else {"round": 0, "seed": 7}
        blocks["E"] = replace(head, parameters=("round", "seed"))
        edges["N1"] = replace(back, args=(step, step))
        if kind != "left":
            edges["XN"] = replace(edges["XN"], args=("seed",))
        if kind == "right":
            edges["E0"] = replace(edges["E0"], args=("seed",))
        if kind == "split_reverse":
            edges = {key: edges[key] for key in ("N1", "N0", "E0", "XN", "E1")}
    return replace(
        graph,
        blocks=tuple(blocks.values()),
        edges=tuple(edges.values()),
        variables=(*graph.variables, *extra),
    ), initial


def _alias_path(kind, bit):
    rounds = [((0,), (0,)), ((1,), (1,))]
    prefix = False
    if kind == "flip_bad" or (kind == "flip_mixed" and bit):
        rounds = [((0, 0), (0, 0)), ((1, 0), (1, 0)), ((1, 0), (1, 0))]
        prefix = True
    elif kind.startswith("flip"):
        rounds = [((0, 0), (0, 0)), ((1, 0), (0, 1))]
    elif kind == "wrong":
        rounds = [((9, 0), (0,)), ((1, 0), (0,)), ((1, 0), (0,))]
        prefix = True
    elif kind == "head" or (kind == "reset" and bit):
        rounds = [((0,), (0,)), ((1,), (0,)), ((1,), (0,))]
        prefix = True
    elif kind.startswith("split") and bit:
        rounds = [((0, 7), (7,))]
    elif kind == "left" or kind.startswith("split"):
        rounds = [((0, 7), (0,)), ((1, 1), (1,))]
    elif kind == "right":
        rounds = [((7, 0), (0,)), ((1, 1), (1,))]

    path = []
    for i, (entry, counter) in enumerate(rounds):
        path.append(("E", "N1" if i else None, entry))
        if bit:
            path.append(("X", "E1", ()))
        incoming = "XN" if bit else "E0"
        if kind in ("chain", "reset"):
            path.append(("M", incoming, counter))
            incoming = "MN"
        path.append(("N", incoming, counter))
    if not prefix:
        path.append(("J", "N0", ()))
    return path, prefix, len(rounds)


def _check_round_alias(frontend, case):
    from qaiji.core.classical_expr import BitType
    from qaiji.core.program.call import FunctionSpec
    from qaiji.core.program.flow import check_values

    kind, mode = case.removeprefix("round_alias_").rsplit("_", 1)
    graph, initial = _alias_graph(kind, mode)
    check_values(graph, entry_values=initial)
    header = graph.blocks[0]
    assert header.operations[-1] == ("ExternCall", "decode", ("m",), 2000, "r")
    for bit in (0, 1):
        expected, prefix, rounds = _alias_path(kind, bit)
        operations = (*header.operations[:-1], ("assign", "r", bit))
        mirror = replace(graph, blocks=(replace(header, operations=operations), *graph.blocks[1:]))
        visits = trace_values(mirror, itertools.repeat(0), entry_values=initial)
        observed = list(itertools.islice(visits, len(expected) if prefix else 12))
        assert [(v.block, v.incoming, v.parameters) for v in observed] == expected
        by_id = {b.id: b for b in mirror.blocks}
        pulses = sum(by_id[v.block].operations.count(("X", 0)) for v in observed)
        assert pulses == rounds * (bit + (mode == "inplace" and kind != "reuse"))

    options = dict(
        functions={"decode": FunctionSpec(129, "版", (0,), BitType(), 2000)},
        version="版",
        entry_values=initial,
    )
    if kind in ("same", "alias", "reuse", "flip", "chain", "left", "right"):
        original = repr(graph)
        built = frontend.build_graph(graph, **options)
        assert repr(built) == original
        return
    with pytest.raises(GraphError) as caught:
        frontend.build_graph(graph, **options)
    error = caught.value
    assert repr((error.code, error.location, error.expected, error.actual)) == repr(
        (
            "unsupported_combination",
            "blocks.E.terminator",
            "single condition with extern",
            "nested if",
        )
    )


def _visit_decisions(graph, sites, limit, expected_bit, names, ids):
    from qaiji.core.program.call import CallExecution, CallMeasurements
    from qaiji.core.program.flow import MeasurementSlots
    from qaiji.core.pulse._frames import result_edge

    entry, emit, count, exit_block = names
    zero, one, jump, done, back = ids
    blocks = {block.id: block for block in graph.blocks}
    edges = {edge.id: edge for edge in graph.edges}
    assert set(blocks) == set(names)
    assert set(edges) == set(ids)
    assert repr(edges[back].args) == "('next_round',)"
    assert [(site.position, site.key) for site in sites] == [((entry, 1), entry + ":1")]
    assert repr(blocks[entry].parameters) == "('round',)"
    assert repr(blocks[count].operations) == repr(
        (("increment", "round", "next_round"), ("below", "next_round", limit, "more"))
    )
    assert blocks[count].terminator == ("branch", "more")
    assert blocks[exit_block].terminator == ("return", ())

    records = tuple(itertools.product((0, 1), repeat=limit))
    for measured, returned in itertools.product(records, repeat=2):
        inputs = CallMeasurements(MeasurementSlots())
        run = CallExecution(sites, inputs)
        stream = iter((*returned, 9))
        path = []
        visits = pulses = 0
        for index, bit in enumerate(measured):
            if index:
                run.next_round()
            handle = inputs.measure(
                "m", 0, bit, acquisition="读", path=tuple(path), visit=len(path), valid_time=3
            )
            event = run.issue((entry, 1), {"m": handle}, visit=len(path), at_ns=3)
            assert event.bound.key == entry + ":1"
            assert repr(event.round_index) == repr(index)
            assert repr(event.visit) == repr(visits)
            assert repr(handle.generation) == repr(index + 1)
            result = run.consume(event, stream)
            edge = result_edge(result, graph.edges, blocks[entry].terminator[1])
            active = returned[index] == expected_bit
            expected = Edge(one if active else zero, entry, emit if active else count, int(active))
            assert repr(edge) == repr(expected), (measured, returned, index, path)
            assert repr(result.value) == repr(returned[index])
            path.append(edge.id)
            target = blocks[edge.target]
            pulses += target.operations.count(("X", 0))
            assert pulses == returned[: index + 1].count(expected_bit)
            if target.id == emit:
                assert repr(target.operations) == "(('X', 0),)"
                assert repr(edges[jump]) == repr(Edge(jump, emit, count, None))
                path.append(jump)
            last = index + 1 == limit
            step = edges[done if last else back]
            assert (step.source, step.label, step.target) == (
                count,
                int(not last),
                exit_block if last else entry,
            )
            path.append(step.id)
            visits += 2 + int(active)
        assert list(stream) == [9]


def _check_decision(frontend, case):
    from qaiji.core.classical_expr import BitType
    from qaiji.core.program.call import FunctionSpec

    spec = FunctionSpec(129, "版", (0,), BitType(), 2000)
    options = {"functions": {"decode": spec}, "version": "版"}
    initial = {"round": 0}
    if case == "unused_decoder":
        source, expected = _loop_pair(3, nested=True)
        parsed = frontend.parse_graph(source.replace(_HEADER, _HEADER + _DECODER), **options)
        assert canonical_bytes(parsed) == canonical_bytes(expected)
        return
    if case in _NESTING:
        arm, location = _NESTING[case]
        source, graph = _decision_pair(2, "r", "r", arm)
        with pytest.raises(GraphError) as caught:
            if case.startswith("decode_api_"):
                frontend.build_graph(graph, entry_values=initial, **options)
            else:
                frontend.parse_graph(source, **options)
        error = caught.value
        assert (error.code, error.location) == ("unsupported_combination", location)
        assert (error.expected, error.actual) == ("single condition with extern", "nested if")
        return
    expr, predicate, bit = _DECISIONS[case]
    for limit in (1, 2, 3):
        source, graph = _decision_pair(limit, expr, predicate)
        parsed = frontend.parse_graph(source, **options)
        built = frontend.build_graph(graph, entry_values=initial, **options)
        assert built is graph
        # 规范图以直接判断为基准。等于零时交换条件块的两条边。
        _, direct = _decision_pair(limit, "r", "r")
        if bit == 0:
            direct = replace(
                direct,
                edges=tuple(
                    replace(edge, label=1 - edge.label) if edge.source == "E" else edge
                    for edge in direct.edges
                ),
            )
        for item, names, ids in (
            (parsed, ("b0", "b2", "b1", "b3"), ("e2", "e0", "e1", "e3", "e4")),
            (built, ("E", "X", "N", "J"), ("E0", "E1", "XN", "N0", "N1")),
        ):
            assert repr(item.blocks[0].terminator) == repr(("branch", predicate))
            sites = frontend.bind_graph_calls(item, **options)
            _visit_decisions(item, sites, limit, bit, names, ids)
            assert repr(sites[0].function) == repr(spec)
            assert canonical_bytes(item) == canonical_bytes(direct)
            assert semantic_id(item) == semantic_id(direct)


_FRAME_BAD = {
    "shift_mod": ("shift_phase", "inv @ shift_phase", "unsupported_statement", "8:1"),
    "shift_time": ("(r) q", "(r)[5ns] q", "unsupported_statement", "8:1"),
    "shift_args": ("(r) q", "(r, r) q", "unsupported_statement", "8:1"),
    "shift_many": ("(r) q", "(r) q[0], q", "unsupported_statement", "8:1"),
    "shift_name": ("shift_phase", "update", "unsupported_statement", "8:1"),
    "play_mod": ("play", "inv @ play", "unsupported_statement", "9:1"),
    "play_time": ("play", "play[5ns]", "unsupported_statement", "9:1"),
    "play_args": ("play", "play(r)", "unsupported_statement", "9:1"),
    "play_many": ("play q", "play q[1], q", "unsupported_statement", "9:1"),
    "play_note": ("play", "@note\nplay", "unsupported_statement", "9:1"),
    "play_name": ("play", "x", "unsupported_statement", "9:1"),
    "play_type": ("play", "measure", "unsupported_statement", "9:1"),
    "frame_extra": ("play q[1];", "play q[1]; x q[1];", "unsupported_statement", "8:1"),
    "frame_bit": ("shift_phase(r)", "shift_phase(a)", "extern_argument", "8:1"),
    "frame_float": ("shift_phase(r)", "shift_phase(0.5)", "unsupported_statement", "8:1"),
    "frame_bare": ("shift_phase(r) q[1];\n", "", "unsupported_statement", "8:1"),
    "frame_missing": ("play q[1];", "", "unsupported_statement", "8:1"),
    "frame_other": ("play q[1];", "play q[0];", "unsupported_statement", "9:1"),
    "frame_no_call": ("r = decode(a);", "", "extern_argument", "8:1"),
}
_FRAME_SHIFT = ("ShiftPhase", "d1", ("delta_var", 2))
_FRAME_PLAY = ("Play", "d1")
_FRAME_INVALID = {
    "frame_integer": (("ShiftPhase", 1, ("delta_var", 2)), ("Play", 1)),
    "play_only": (_FRAME_PLAY,),
    "frame_api_bool": (("ShiftPhase", "d1", ("delta_var", True)), _FRAME_PLAY),
    "frame_api_negative": (("ShiftPhase", "d1", ("delta_var", -3)), _FRAME_PLAY),
    "frame_api_upper": (("ShiftPhase", "d1", ("delta_var", 5)), _FRAME_PLAY),
    "frame_api_wrong": (("ShiftPhase", "d1", ("delta_var", 1)), _FRAME_PLAY),
    "frame_api_float": (("ShiftPhase", "d1", ("delta_var", 2.0)), _FRAME_PLAY),
    "frame_api_other": (_FRAME_SHIFT, ("Play", "d0")),
    "frame_api_reverse": (_FRAME_PLAY, _FRAME_SHIFT),
    "frame_api_missing": (_FRAME_SHIFT,),
    "frame_api_literal": (("ShiftPhase", "d1", "r"), _FRAME_PLAY),
    "frame_api_name": (("ShiftPhase", "d-1", ("delta_var", 2)), ("Play", "d-1")),
    "frame_api_tag": (("ShiftPhase", "d1", ("angle", 2)), _FRAME_PLAY),
}
_FRAME_CASES = (
    "frame_first",
    "frame_arg",
    "frame_inner",
    "frame_multi",
    "bit_result",
    "frame_sparse",
    "frame_literal",
    "frame_source",
    "frame_api",
    "frame_api_late",
    "frame_api_bit",
    "frame_api_entry",
    *_FRAME_BAD,
    *_FRAME_INVALID,
)


def _frame_source(limit, pair):
    arguments, extra, names, target = (
        ("bit, bit", "bit z;", "z, a", 2) if pair else ("bit", "", "a", 1)
    )
    return (
        _HEADER
        + f"extern decode({arguments}) -> int[16];\n"
        + f"qubit[3] q; bit a; {extra} int[16] r;\n"
        + f"for int i in [0:{limit - 1}] {{\n"
        + "a = measure q[0];\n"
        + ("z = measure q[1];\n" if pair else "")
        + f"r = decode({names});\n"
        + f"shift_phase(r) q[{target}];\nplay q[{target}];\n}}"
    )


def _frame_graph(limit, pair, parsed=False):
    e, f, n, j = ("b0", "b1", "b2", "b3") if parsed else ("E", "F", "N", "J")
    names = ("e0", "e1", "e2", "e3") if parsed else ("EF", "FN", "NJ", "NE")
    arguments = ("z", "a") if pair else ("a",)
    read = (("measure", 0, "a"), ("measure", 1, "z")) if pair else (("measure", 0, "a"),)
    call = ("ExternCall", "decode", arguments, 2000, "r")
    shift = ("ShiftPhase", "d2", ("delta_var", 3)) if pair else _FRAME_SHIFT
    play = ("Play", "d2") if pair else _FRAME_PLAY
    step = (("increment", "round", "next_round"), ("below", "next_round", limit, "more"))
    variables = (("round", "word"), ("a", "bit"))
    if pair:
        variables += (("z", "bit"),)
    return ControlFlowGraph(
        e,
        (Region("root", None, (e,), (j,)),),
        (
            Block(e, "root", ("round",), (*read, call), ("jump",)),
            Block(f, "root", (), (shift, play), ("jump",)),
            Block(n, "root", (), step, ("branch", "more")),
            Block(j, "root", (), (), ("return", ())),
        ),
        (
            Edge(names[0], e, f, None),
            Edge(names[1], f, n, None),
            Edge(names[2], n, j, 0),
            Edge(names[3], n, e, 1, ("next_round",)),
        ),
        (("word", "fixed(16,0,signed)"), ("bit", "bit"), ("fixed0", "fixed(16,12,signed)")),
        (*variables, ("r", "fixed0"), ("next_round", "word"), ("more", "bit")),
    )


def _check_frame_rejection(frontend, case, options):
    from qaiji.core.classical_expr import BitType

    if case == "bit_result":
        options["functions"]["decode"] = options["functions"]["decode"]._replace(
            result_type=BitType()
        )
        source = _frame_source(1, False).replace("int[16]", "bit")
        code, location = "extern_argument", "8:1"
        with pytest.raises(GraphError) as caught:
            frontend.parse_graph(source, **options)
    elif case in _FRAME_BAD:
        old, new, code, location = _FRAME_BAD[case]
        source = _frame_source(1, False)
        assert source.count(old) == 1
        with pytest.raises(GraphError) as caught:
            frontend.parse_graph(source.replace(old, new), **options)
    else:
        code, location = "extern_argument", "blocks.F.operations"
        graph = _frame_graph(1, False)
        e, f, n, j = graph.blocks
        initial = {"round": 0}
        if case == "frame_first":
            graph = replace(
                graph,
                entry="F",
                regions=(Region("root", None, ("F",), ()),),
                blocks=(f, replace(e, parameters=())),
                edges=(graph.edges[0], Edge("FE", "F", "E", None)),
            )
            initial = {}
        elif case == "frame_arg":
            f = replace(f, parameters=("a",))
            graph = replace(
                graph,
                blocks=(e, f, n, j),
                edges=(replace(graph.edges[0], args=("a",)), *graph.edges[1:]),
            )
        elif case == "frame_inner":
            options["declarations"] = dict.fromkeys(dict(graph.variables), "root")
            f = replace(f, region="child")
            graph = replace(
                graph,
                regions=(*graph.regions, Region("child", "root", ("F",), ("FN",))),
                blocks=(e, f, n, j),
            )
        elif case == "frame_multi":
            graph = replace(
                graph,
                blocks=(e, f, n),
                regions=(Region("root", None, ("E",), ()),),
                edges=(*graph.edges[:2], Edge("NF", "N", "F", 0), graph.edges[3]),
            )
        elif case == "frame_api_bit":
            spec = options["functions"]["decode"]
            options["functions"]["decode"] = spec._replace(result_type=BitType())
            graph = replace(
                graph, variables=(*graph.variables[:2], ("r", "bit"), *graph.variables[3:])
            )
        elif case == "frame_api_late":
            e = replace(e, operations=(*e.operations, ("X", 0)))
        elif case == "frame_api_entry":
            e = replace(e, terminator=("branch", "a"))
            edges = (replace(graph.edges[0], label=1), *graph.edges[1:], Edge("EJ", "E", "J", 0))
            graph = replace(graph, blocks=(e, f, n, j), edges=edges)
        else:
            if case == "frame_api_bool":
                i, a, r, *tail = graph.variables
                graph = replace(graph, variables=(i, r, a, *tail))
            f = replace(f, operations=_FRAME_INVALID[case])
        if case not in ("frame_first", "frame_multi"):
            graph = replace(graph, blocks=(e, f, n, j))
        with pytest.raises(GraphError) as caught:
            frontend.build_graph(graph, entry_values=initial, **options)
    assert (caught.value.code, caught.value.location) == (code, location)


def _play_frames(graph, sites, limit, pair):
    from _pulse_fixtures import play
    from qaiji.core.classical_expr import FixedType
    from qaiji.core.program.call import CallExecution, CallMeasurements
    from qaiji.core.program.flow import MeasurementSlots
    from qaiji.core.pulse import ClassicalSection, ShiftPhase
    from qaiji.core.pulse._frames import FrameState

    (site,) = sites
    entry, frame, _, _ = graph.blocks
    first, second, done, back = graph.edges
    slot = 2 if pair else 1
    assert repr((site.position, site.key)) == repr(((entry.id, slot), f"{entry.id}:{slot}"))
    assert site.call.args == (("z", "a") if pair else ("a",))
    shift, emit = frame.operations
    variable = graph.variables[shift[2][1]][0]
    assert variable == site.call.result == "r"
    kind = FixedType(17, 17, False)
    section = ClassicalSection(
        vars=(("other", kind), ("phase", kind)),
        ops=(),
        tracked_frames=(("d0", "other"), (shift[1], "phase")),
        predicates=(),
    )
    assert shift[1] == emit[1] != "d0"
    instruction = ShiftPhase(frame=shift[1], at_ns=3, source=9, origin="gate", delta_var=variable)
    target, other = play(frame=emit[1], start_ns=4), play(frame="d0", start_ns=4)
    for record in itertools.product((0, 1), repeat=limit * slot):
        state = FrameState(section, {})
        state.overwrite("d0", 17)
        inputs = CallMeasurements(MeasurementSlots())
        run = CallExecution(sites, inputs)
        stream = iter((*(1, -3, -4090)[:limit], 99))
        path = []
        for i in range(limit):
            if i:
                run.next_round()
            handles = {}
            for _, q, name in entry.operations[:-1]:
                handles[name] = inputs.measure(
                    name,
                    q,
                    record[i * slot + q],
                    acquisition=name,
                    path=tuple(path),
                    visit=len(path),
                    valid_time=2,
                )
                assert repr(handles[name].generation) == repr(i + 1)
            event = run.issue(site.position, handles, visit=len(path), at_ns=2)
            assert repr((event.function_id, event.round_index, event.visit)) == repr(
                (131, i, 3 * i)
            )
            result = run.consume(event, stream)
            state.shift(instruction, result)
            assert repr(state.play(target)) == repr((32, 131008, 128)[i])
            assert repr(state.play(other)) == "17"
            path.extend((first.id, second.id, back.id if i + 1 < limit else done.id))
        assert list(stream) == [99]


def _check_frame(frontend, case):
    from qaiji.core.classical_expr import FixedType
    from qaiji.core.program.call import FunctionSpec
    from qaiji.core.program.graph_codec import dump_graph, load_graph

    for limit, pair in ((1, False), (2, False), (3, False), (3, True)):
        order = (1, 0) if pair else (0,)
        spec = FunctionSpec(131, "版", order, FixedType(16, 12), 2000)
        options = {"functions": {"decode": spec}, "version": "版"}
        if case == "frame_sparse":
            source = (
                _frame_source(1, False)
                .replace("qubit[3] q; bit a;", "qubit q; qubit[2] drive; bit[8] a;")
                .replace("a = measure", "a[7] = measure")
                .replace("decode(a)", "decode(a[7])")
                .replace("q[1]", "drive[0]")
            )
            graph = frontend.parse_graph(source, **options)
            assert graph.variables[1:3] == (("a[7]", "bit"), ("r", "fixed0"))
            assert repr(graph.blocks[1].operations) == repr((_FRAME_SHIFT, _FRAME_PLAY))
            return
        if case == "frame_literal":
            graph = _frame_graph(1, False)
            e, f, n, j = graph.blocks
            ops = (("ShiftPhase", 1, 0.25),)
            graph = replace(graph, blocks=(e, replace(f, operations=ops), n, j))
            built = frontend.build_graph(graph, entry_values={"round": 0}, **options)
            assert repr(built.blocks[1].operations) == repr(ops)
            return
        if case not in ("frame_source", "frame_api"):
            _check_frame_rejection(frontend, case, options)
            return
        expected = _frame_graph(limit, pair, case == "frame_source")
        reference = _frame_graph(limit, pair)
        if case == "frame_source":
            source = _frame_source(limit, pair)
            graph = frontend.parse_graph(source, **options)
            spaced = frontend.parse_graph("\n" + source, **options)
            assert semantic_id(spaced) == semantic_id(graph)
        else:
            original = _frame_graph(limit, pair)
            graph = frontend.build_graph(original, entry_values={"round": 0}, **options)
            assert graph is original
        assert repr(graph.blocks[1].operations) == repr(expected.blocks[1].operations)
        assert repr(graph.edges) == repr(expected.edges)
        assert repr(graph) == repr(expected)
        assert canonical_bytes(graph) == canonical_bytes(reference)
        assert semantic_id(graph) == semantic_id(reference)
        assert repr(load_graph(dump_graph(graph))) == repr(expected)
        sites = frontend.bind_graph_calls(graph, **options)
        assert repr(sites[0].function) == repr(spec)
        _play_frames(graph, sites, limit, pair)


_SHADOW_INPUTS = (
    "initial",
    "assign",
    "param",
    "local",
    "top",
    "omitted",
    "fresh",
    "stale",
    "empty",
)


def _shadow_input_graph(kind, initial):
    measure = ("measure", 2, "m")
    call = ("ExternCall", "decode", ("m",), 800, "r")
    if kind in ("fresh", "stale", "empty"):
        graph = _across_graph("loop" if kind == "fresh" else "stale", measure, call)
        if kind == "stale":
            return graph
        blocks = tuple(replace(b, operations=()) if b.id == "Z" else b for b in graph.blocks)
        return replace(graph, blocks=blocks)

    graph = _across_graph("snapshot", measure, call)
    last, yes, entry, no = graph.blocks
    ops = (("measure", 0, "n"),)
    if kind == "assign":
        ops = (("assign", "m", initial), *ops)
    if kind in ("top", "omitted"):
        ops = (*ops, measure)
    entry = replace(entry, parameters=("m",) if kind == "param" else (), operations=ops)
    if kind == "local":
        last = replace(last, operations=(measure, call))
    return replace(graph, blocks=(last, yes, entry, no))


def _check_shadow_trace(graph, kind, initial, values):
    # 用返回 m 的图观察实际读取。回访图用独立测量控制分支。
    loop = kind in ("fresh", "stale", "empty")
    blocks = []
    for block in graph.blocks:
        if block.id == "A":
            if loop:
                block = replace(
                    block, operations=(("measure", 0, "n"),), terminator=("branch", "n")
                )
            else:
                block = replace(
                    block, operations=block.operations[:-1], terminator=("return", ("m",))
                )
        elif block.id == "end":
            block = replace(block, terminator=("return", ("m",)))
        blocks.append(block)
    mirror = replace(graph, blocks=tuple(blocks), result_signature=("bit",))
    sample = 1 - initial
    for bit in (0, 1):
        if loop:
            stream = {"fresh": [initial], "stale": [sample], "empty": []}[kind] + [bit]
            path = ["Z", "B", "A"]
            result = (sample if kind == "stale" else initial,)
            if bit:
                path.extend(("B", "A"))
                stream.extend([sample, 0] if kind == "fresh" else [0])
                result = (sample,) if kind == "fresh" else ("undefined_value", "m")
            if result[0] != "undefined_value":
                path.append("end")
        else:
            path = ["Z", "NY"[bit], "A"]
            stream = [bit, sample]
            if kind in ("local", "top", "omitted"):
                stream.append(sample)
            result = (initial if kind in ("assign", "param", "initial") else sample,)
        visited = []
        try:
            for visit in trace_values(mirror, stream, entry_values=values):
                visited.append(visit.block)
            observed = visit.results
        except GraphError as error:
            observed = (error.code, error.location)
        assert repr((visited, observed)) == repr((path, result))


def _check_shadow_input(frontend, case):
    from collections import UserDict

    from qaiji.core.classical_expr import BitType
    from qaiji.core.program.call import BoundCall, ExternCall, FunctionSpec

    _, _, kind, mode, bit = case.split("_")
    initial = int(bit)
    graph = _shadow_input_graph(kind, initial)
    values = {} if kind in ("assign", "omitted") else {"n": 1 - initial, "m": initial}
    _check_shadow_trace(graph, kind, initial, values)

    reads = []

    class EntryValues(UserDict):
        def __getitem__(self, key):
            reads.append(key)
            return super().__getitem__(key)

    spec = FunctionSpec(137, "v", (2,), BitType(), 800)
    options = {"functions": {"decode": spec}, "version": "v"}
    if values:
        options["entry_values"] = EntryValues(values)
    reader = frontend.build_graph if mode == "build" else frontend.bind_graph_calls
    if kind in ("local", "top", "omitted", "fresh"):
        index = int(kind == "local")
        call = ExternCall(137, ("m",), "r", 800)
        bound = BoundCall(("A", index), f"A:{index}", call, spec)
        expected = repr(graph if mode == "build" else (bound,))
    else:
        expected = repr(
            ("extern_argument", "blocks.A.operations[0][2][0]", "current measurement", "m")
        )
    try:
        actual = repr(reader(graph, **options))
    except GraphError as error:
        actual = repr((error.code, error.location, error.expected, error.actual))
    assert reads == []
    assert actual == expected


_ACROSS = (
    "replaced",
    "direct",
    "chain",
    "parameter",
    "assign",
    "result",
    "lost",
    "wrong",
    "join",
    "refresh",
    "left",
    "right",
    "diff",
    "snapshot",
    "loop",
    "stale",
    "multi",
    "a",
    "b",
    "document",
    "parse",
    "program",
    "parse_loss",
    "program_loss",
)


def _across_graph(kind, measure, call):
    jump = ("jump",)
    entry = Block("Z", "root", (), (measure,), jump)
    last = Block("A", "root", (), (call,), ("return", ()))
    blocks = (last, entry)
    edges = (Edge("go", "Z", "A", None),)
    if kind == "replaced":
        blocks = (last, replace(entry, operations=(("assign", "m", 0), measure)))
    elif kind == "parameter":
        blocks = (replace(last, parameters=("m",)), entry)
        edges = (replace(edges[0], args=("m",)),)
    elif kind in ("chain", "assign", "result", "lost"):
        op = {
            "chain": call,
            "assign": ("assign", "m", 1),
            "result": (*call[:-1], "m"),
            "lost": ("measure", 2, "n"),
        }[kind]
        blocks = (last, Block("B", "root", (), (("X", 0), op), jump), entry)
        edges = (Edge("za", "Z", "B", None), Edge("ba", "B", "A", None))
    elif kind in ("loop", "stale"):
        operations = (measure,) if kind == "loop" else ()
        blocks = (
            replace(last, terminator=("branch", "r")),
            Block("B", "root", (), operations, jump),
            entry,
            Block("end", "root", (), (), ("return", ())),
        )
        edges = (
            Edge("head", "Z", "B", None),
            Edge("body", "B", "A", None),
            Edge("next", "A", "B", 1),
            Edge("done", "A", "end", 0),
        )
    elif kind in ("multi", "a", "b"):
        blocks = (
            Block("B", "root", (), (call,) if kind == "b" else (measure, call), ("branch", "r")),
            Block("A", "root", (), (call,) if kind == "a" else (measure, call), jump),
            replace(entry, terminator=("branch", "m")),
            Block("end", "root", (), (), ("return", ())),
        )
        edges = (
            Edge("one", "Z", "A", 1),
            Edge("zero", "Z", "B", 0),
            Edge("ab", "A", "B", None),
            Edge("ba", "B", "A", 1),
            Edge("exit", "B", "end", 0),
        )
    elif kind in ("join", "refresh", "left", "right", "diff", "snapshot"):
        yes = {"refresh": (measure,), "left": (("measure", 2, "n"),)}.get(kind, (("X", 0),))
        no = {"right": (("assign", "m", 1),), "diff": (("measure", 1, "m"),)}.get(kind, ())
        if kind == "snapshot":
            entry = replace(entry, operations=(("assign", "m", 1), ("measure", 0, "n")))
            yes = no = (measure,)
        blocks = (
            last,
            Block("Y", "root", (), yes, jump),
            replace(entry, terminator=("branch", "n" if kind == "snapshot" else "m")),
            Block("N", "root", (), no, jump),
        )
        edges = (
            Edge("yes", "Z", "Y", 1),
            Edge("no", "Z", "N", 0),
            Edge("ya", "Y", "A", None),
            Edge("na", "N", "A", None),
        )
    exit_block = next(b.id for b in blocks if b.terminator == ("return", ()))
    return ControlFlowGraph(
        "Z",
        (Region("root", None, ("Z",), (exit_block,)),),
        blocks,
        edges,
        (("bit", "bit"),),
        tuple((name, "bit") for name in "rmn"),
    )


def _check_across(frontend, kind):
    from qaiji.core.classical_expr import BitType
    from qaiji.core.program.call import BoundCall, ExternCall, FunctionSpec
    from qaiji.core.program.graph_codec import dump_graph

    measure = ("measure", 2, "m")
    call = ("ExternCall", "decode", ("m",), 800, "r")
    spec = FunctionSpec(137, "v", (1,) if kind == "wrong" else (2,), BitType(), 800)
    options = {"functions": {"decode": spec}, "version": "v"}
    reader, data, block = frontend.build_graph, _across_graph(kind, measure, call), "A"
    if kind == "document":
        with pytest.raises(GraphError) as caught:
            frontend.parse_graph_document(dump_graph(data))
        assert (caught.value.code, caught.value.location) == ("extern_argument", "version")
        return
    if kind.startswith(("parse", "program")):
        reader = frontend.parse_graph if kind.startswith("parse") else frontend.parse_program
        op = "n = measure q[2];" if kind.endswith("loss") else "x q[1];"
        data = (
            _HEADER + _DECODER + "qubit[3] q; bit m; bit r; bit n;\n"
            f"m = measure q[2]; if (m) {{ {op} }} r = decode(m);"
        )
        block = "b1"
    elif kind == "b":
        block = "B"
    if kind not in (
        "direct",
        "replaced",
        "chain",
        "join",
        "refresh",
        "loop",
        "multi",
        "parse",
        "program",
    ):
        with pytest.raises(GraphError) as caught:
            reader(data, **options)
        err = caught.value
        expected = ("", (1,), (2,)) if kind == "wrong" else ("[0]", "current measurement", "m")
        path = f"blocks.{block}.operations[0][2]" + expected[0]
        assert err.code == "extern_argument"
        assert repr((err.location, err.expected, err.actual)) == repr((path, *expected[1:]))
        return

    value = reader(data, **options)
    graph = value.graph if kind == "program" else value
    if isinstance(data, str):
        assert repr(next(b.operations for b in graph.blocks if b.id == block)) == repr((call,))
        incoming = [(e.source, e.label) for e in graph.edges if e.target == block]
        assert repr(incoming) == repr([("b2", None), ("b0", 0)])
    else:
        assert repr(graph) == repr(data)
    positions = {"chain": (("A", 0), ("B", 1)), "multi": (("B", 1), ("A", 1))}.get(
        kind, ((block, 0),)
    )
    bound = ExternCall(137, ("m",), "r", 800)
    expected = tuple(BoundCall((key, i), f"{key}:{i}", bound, spec) for key, i in positions)
    assert repr(frontend.bind_graph_calls(graph, **options)) == repr(expected)


_SLOT_CASES = (
    "slot_change",
    "slot_alias",
    "slot_blocks",
    "slot_first",
    "slot_last",
    "slot_assign",
    "slot_lost",
    "slot_document",
)


def _check_slot_bindings(frontend, case):
    """同名测量位换槽后，各调用仍须使用各自的实参顺序。"""
    from qaiji.core.classical_expr import BitType
    from qaiji.core.program.call import BoundCall, ExternCall, FunctionSpec
    from qaiji.core.program.graph_codec import dump_graph

    table = {
        "decode": FunctionSpec(129, "v", (int(case != "slot_last"),), BitType(), 2000),
        "readout": FunctionSpec(132, "v", (int(case == "slot_first"),), BitType(), 800),
    }
    options = {"functions": table, "version": "v"}
    start = (("measure", 0, "m"), ("ExternCall", "readout", ("m",), 800, "r"))
    end = (("measure", 1, "m"), ("ExternCall", "decode", ("m",), 2000, "r"))
    first = ExternCall(132, ("m",), "r", 800)
    last = ExternCall(129, ("m",), "r", 2000)
    if case == "slot_blocks":
        graph = ControlFlowGraph(
            "Z",
            (Region("root", None, ("Z",), ("A",)),),
            (Block("Z", "root", (), start, ("jump",)), Block("A", "root", (), end, ("return", ()))),
            (Edge("go", "Z", "A", None),),
            (("bit", "bit"),),
            (("m", "bit"), ("r", "bit")),
        )
        built = frontend.build_graph(graph, **options)
        expected = (
            BoundCall(("Z", 1), "Z:1", first, table["readout"]),
            BoundCall(("A", 1), "A:1", last, table["decode"]),
        )
        assert repr(frontend.bind_graph_calls(built, **options)) == repr(expected)
        return

    text, raw = _decision_pair(3, "r", "r")
    body, *rest = raw.blocks
    extra, insert = {
        "slot_assign": ((("assign", "m", "r"),), "m = r;"),
        "slot_lost": ((("measure", 1, "r"),), "r = measure q[1];"),
        "slot_alias": ((("measure", 0, "r"),), "r = measure q[0];"),
    }.get(case, ((), ""))
    operations = (*start, end[0], *extra, end[1])
    graph = replace(raw, blocks=(replace(body, operations=operations), *rest))
    source = text.replace("qubit q;", "extern readout(bit) -> bit;\nqubit[2] q;")
    source = source.replace("x q;", "x q[0];").replace(
        "m = measure q;", f"m = measure q[0]; r = readout(m); m = measure q[1]; {insert}"
    )
    assert source.count("r = readout(m);") == source.count("r = decode(m);") == 1
    initial = {"round": 0}
    if case == "slot_document":
        with pytest.raises(GraphError) as caught:
            frontend.parse_graph_document(dump_graph(graph), entry_values=initial)
        assert (caught.value.code, caught.value.location) == ("extern_argument", "version")
        return
    for read, data, kwargs, name in (
        (frontend.parse_graph, source, {}, "b0"),
        (frontend.parse_program, source, {}, "b0"),
        (frontend.build_graph, graph, {"entry_values": initial}, "E"),
    ):
        path = f"blocks.{name}.operations"
        error = {
            "slot_first": (path + "[1][2]", (1,), (0,)),
            "slot_last": (path + "[3][2]", (0,), (1,)),
            "slot_assign": (path + "[4][2][0]", "current measurement", "m"),
            "slot_lost": (path + "[4][2][0]", "current measurement", "m"),
        }.get(case)
        if error:
            with pytest.raises(GraphError) as caught:
                read(data, **options, **kwargs)
            err = caught.value
            assert err.code == "extern_argument"
            assert repr((err.location, err.expected, err.actual)) == repr(error)
            continue
        value = read(data, **options, **kwargs)
        if read is frontend.parse_program:
            intervals = [value.links[k].position for k in ("4", "7" if extra else "6")]
            assert [source.encode()[i:j] for i, j in intervals] == [
                b"r = readout(m);",
                b"r = decode(m);",
            ]
            value = value.graph
        assert canonical_bytes(value) == canonical_bytes(graph)
        assert repr(value.blocks[0].operations) == repr(operations)
        index = 4 if extra else 3
        expected = (
            BoundCall((name, 1), f"{name}:1", first, table["readout"]),
            BoundCall((name, index), f"{name}:{index}", last, table["decode"]),
        )
        assert repr(frontend.bind_graph_calls(value, **options)) == repr(expected)


@pytest.mark.parametrize(
    "case",
    [
        *_FRAME_CASES,
        *_WHILE_CASES,
        *_DECISIONS,
        *_NESTING,
        "unused_decoder",
        *_CALL_CASES,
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
        *_LOOP_ERRORS,
        "rounds",
        "resume",
        "alias",
        "fixed",
        "offset",
        "inverted_exit",
        "loop_nested",
        "late_alias",
        *_SLOT_CASES,
        *("across_" + kind for kind in _ACROSS),
        *(f"diagnostic_{mode}_{kind}" for mode in ("graph", "program") for kind in _DIAGNOSTICS),
        "diagnostic_graph_api",
        *("counter_" + kind for kind in _COUNTERS),
        *(
            f"header_{mode}_{kind}"
            for mode in ("graph", "program")
            for kind in (*_VERSION_INPUTS, "limit", "bound", "branch")
        ),
        *(
            f"round_source_{kind}_{mode}"
            for kind in _ROUND_SOURCES
            for mode in ("separate", "inplace")
        ),
        "header_build_api",
        "header_document_api",
        *(
            f"round_alias_{kind}_{mode}"
            for kind in _ALIAS_CASES
            for mode in ("separate", "inplace")
            if kind != "reuse" or mode == "inplace"
        ),
        *(
            f"shadow_input_{kind}_{mode}_{bit}"
            for kind in _SHADOW_INPUTS
            for mode in ("build", "bind")
            for bit in (0, 1)
        ),
    ],
)
def test_origin_01(case):
    from qaiji.codec import graph as frontend
    from qaiji.codec import qasm3

    parse = frontend.parse_graph
    if isinstance(case, str) and case.startswith("diagnostic_"):
        _check_diagnostic(frontend, case)
    elif isinstance(case, str) and case.startswith("shadow_input_"):
        _check_shadow_input(frontend, case)
    elif isinstance(case, str) and case.startswith("across_"):
        _check_across(frontend, case[7:])
    elif isinstance(case, str) and case.startswith("round_source_"):
        _check_round_source(frontend, case)
    elif isinstance(case, str) and case.startswith("round_alias_"):
        _check_round_alias(frontend, case)
    elif isinstance(case, str) and case.startswith("counter_"):
        _check_counter(frontend, case[8:])
    elif isinstance(case, str) and case.startswith("header_"):
        _check_header(frontend, case)
    elif case in _SLOT_CASES:
        _check_slot_bindings(frontend, case)
    elif case in _FRAME_CASES:
        _check_frame(frontend, case)
    elif case in _DECISIONS or case in _NESTING or case == "unused_decoder":
        _check_decision(frontend, case)
    elif case in _CALL_CASES:
        _check_extern(frontend, case)
    elif case in _WHILE_CASES:
        _check_measured(frontend, case)
    elif case in _LOOP_ERRORS or case in (
        "rounds",
        "resume",
        "alias",
        "fixed",
        "offset",
        "inverted_exit",
        "loop_nested",
        "late_alias",
    ):
        _check_rounds(frontend, case)
    elif case == "nested":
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


def _alternating_graph(case):
    # 声明次序与规范次序不同。首测、左臂和右臂各写自己的位。
    blocks = (
        Block("B", "pair", (), (("ShiftPhase", 1, 0.25), ("measure", 0, "b")), ("branch", "b")),
        Block("E", "root", (), (("measure", 1, "位"),), ("branch", "位")),
        Block("A", "pair", (), (("X", 0), ("measure", 0, "a")), ("branch", "a")),
        Block("J", "root", (), (("CZ", 0, 1),), ("return", ())),
    )
    edges = (
        Edge("BA", "B", "A", 1),
        Edge("EA", "E", "A", 0),
        Edge("EB", "E", "B", 1),
        Edge("AJ", "A", "J", 0),
        Edge("AB", "A", "B", 1),
        Edge("BJ", "B", "J", 0),
    )
    names = {"位": "root", "a": "pair", "b": "pair"}
    entry = "E"
    if case == "combined":
        entry = "W"
        names["r"] = "root"
        blocks += (Block("W", "root", (), (("measure", 2, "r"),), ("branch", "r")),)
        edges += (Edge("WW", "W", "W", 1), Edge("WE", "W", "E", 0))
    entries = ("B", "A") if case == "layout" else ("A", "B")
    graph = ControlFlowGraph(
        entry,
        (Region("root", None, (entry,), ("J",)), Region("pair", "root", entries, ("AJ", "BJ"))),
        blocks,
        edges,
        (("bit", "bit"),),
        tuple((name, "bit") for name in names),
    )
    return graph, names


def _check_alternating_layout(graph):
    # 按入口和 0、1 分支手列规范编号。区域出口使用边号。
    expected = {
        "version": "qaiji.cfg/1",
        "entry": 0,
        "regions": [[None, [0], [3]], [0, [1, 2], [2, 4]]],
        "types": ["bit"],
        "variables": [["位", 0], ["a", 0], ["b", 0]],
        "blocks": [
            [0, [], [["measure", 1, 0]], ["branch", 0]],
            [1, [], [["X", 0], ["measure", 0, 1]], ["branch", 1]],
            [1, [], [["ShiftPhase", 1, "3fd0000000000000"], ["measure", 0, 2]], ["branch", 2]],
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
        "result_signature": [],
    }
    actual = (
        len(graph.blocks),
        [b.id for b in graph.blocks],
        [e.id for e in graph.edges],
        graph.variables,
        graph.regions,
        canonical_bytes(graph),
    )
    layout = (
        4,
        list("BEAJ"),
        ["BA", "EA", "EB", "AJ", "AB", "BJ"],
        (("位", "bit"), ("a", "bit"), ("b", "bit")),
        (Region("root", None, ("E",), ("J",)), Region("pair", "root", ("B", "A"), ("AJ", "BJ"))),
        json.dumps(expected, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(),
    )
    assert list(map(repr, actual)) == list(map(repr, layout))


def _check_alternating_paths(graph, names, plan):
    operations = {
        "E": (("measure", 1, "位"),),
        "A": (("X", 0), ("measure", 0, "a")),
        "B": (("ShiftPhase", 1, 0.25), ("measure", 0, "b")),
        "J": (("CZ", 0, 1),),
    }
    blocks = {b.id: b for b in graph.blocks}
    paths = {bits: path for bits, labels, path in plan["paths"]}
    assert paths == {
        "00": "EAJ",
        "10": "EBJ",
        "0110": "EABAJ",
        "1110": "EBABJ",
        "11111110": "EBABABABJ",
    }
    assert plan["prefixes"] == ["E" + "BA" * 4, "E" + "BA" * 9]
    # 固定前缀还包含下一次访问。分别检查窗口终点和完整前缀。
    samples = [(bits, paths[bits]) for bits in ("10", "00", "1110", "0110", "11111110")]
    for prefix in plan["prefixes"]:
        samples.extend(("1" * len(path), path) for path in (prefix[:-1], prefix))
    for bits, path in samples:
        stream = itertools.chain(map(int, bits), itertools.repeat(1))
        visits = trace_values(graph, stream, declarations=names)
        actual = [
            (v.incoming, v.block, v.cursor, blocks[v.block].operations, blocks[v.block].terminator)
            for v in itertools.islice(visits, len(path))
        ]
        expected = [
            (
                path[i - 1 : i + 1] if i else None,
                key,
                min(i + 1, len(bits)),
                operations[key],
                ("return", ()) if key == "J" else ("branch", operations[key][-1][2]),
            )
            for i, key in enumerate(path)
        ]
        assert list(map(repr, actual)) == list(map(repr, expected)), bits


def _check_combined_loops(graph, names):
    stream = itertools.chain(map(int, "1101110"), itertools.repeat(1))
    visits = trace_values(graph, stream, declarations=names)
    actual = (
        [(e.id, e.target) for e in graph.edges],
        sorted(sorted(component) for component in graph.cyclic_components()),
        [(v.block, v.incoming, v.cursor) for v in itertools.islice(visits, 8)],
    )
    combined = (
        [(key, key[1]) for key in ("BA", "EA", "EB", "AJ", "AB", "BJ", "WW", "WE")],
        [["A", "B"], ["W"]],
        [
            ("W", None, 1),
            ("W", "WW", 2),
            ("W", "WW", 3),
            ("E", "WE", 4),
            ("B", "EB", 5),
            ("A", "BA", 6),
            ("B", "AB", 7),
            ("J", "BJ", 7),
        ],
    )
    assert list(map(repr, actual)) == list(map(repr, combined))


def _check_bindings(read, raw, names, frontend, monkeypatch):
    b, e, a, j = raw.blocks
    names.update(
        {
            "a": "root",
            "alpha": "root",
            "zero": "root",
            "p": "pair",
            "q": "pair",
            "s": "pair",
            "t": "pair",
            "i": "root",
            "k": "root",
        }
    )
    args = (("s", "t"), ("zero", "alpha"), ("alpha", "zero"), ("a", "p"), ("q", "p"), ("b", "t"))
    updated = replace(
        raw,
        blocks=(
            replace(b, parameters=("s", "t")),
            replace(e, parameters=("alpha", "zero")),
            replace(a, parameters=("p", "q")),
            replace(j, parameters=("i", "k")),
        ),
        edges=tuple(
            replace(edge, args=values) for edge, values in zip(raw.edges, args, strict=True)
        ),
        variables=tuple((key, "bit") for key in names),
    )
    assert a.region == "pair" and a.operations[-1] == ("measure", 0, "a")
    assert e.operations == (("measure", 1, "位"),)
    assert updated.edges[1].id == "EA" and args[1] == ("zero", "alpha")
    initial = {"alpha": 1, "zero": 0}
    forwarded = []
    original = frontend.check_values

    def observe(graph, *, declarations=None, entry_values=None):
        forwarded.append(repr((declarations, entry_values)))
        return original(graph, declarations=declarations, entry_values=entry_values)

    monkeypatch.setattr(frontend, "check_values", observe)
    expected = [repr((names, initial))]
    graph = read(updated, names, entry_values=initial)
    assert forwarded == expected
    with pytest.raises(GraphError) as caught:
        read(updated, names, entry_values={**initial, "bad": 1})
    assert (caught.value.code, caught.value.location) == ("undefined_value", "entry.bad")
    visits = trace_values(graph, (0, 1, 1, 0), declarations=names, entry_values=initial)
    actual = (
        [(v.block, v.incoming, v.parameters) for v in visits],
        tuple(e.args for e in graph.edges),
    )
    route = [
        ("E", None, (1, 0)),
        ("A", "EA", (0, 1)),
        ("B", "AB", (1, 0)),
        ("A", "BA", (1, 0)),
        ("J", "AJ", (0, 1)),
    ]
    assert repr(actual) == repr((route, args))


def _check_payload(read, raw, names, frontend, source):
    from dataclasses import asdict

    from qaiji.core.program.graph_codec import SourceLink

    b, e, a, j = raw.blocks
    names["flag"] = "root"
    raw = replace(raw, variables=(*raw.variables, ("flag", "bit")))
    e = replace(e, operations=(*e.operations, ("assign", "flag", 0)))
    raw = replace(
        raw, blocks=(b, e, a, j), edges=(replace(raw.edges[0], id="回边"), *raw.edges[1:])
    )
    assert [block.id for block in raw.blocks] == list("BEAJ")
    assert raw.edges[0].target == "A" and raw.edges[0].id == "回边"
    assert semantic_id(raw) == semantic_id(
        replace(raw, edges=(replace(raw.edges[0], id="BA"), *raw.edges[1:]))
    )
    document = json.loads(json.dumps(asdict(raw)))
    table, links = frontend.graph_payload(read(raw, names))
    expected = (
        ("ShiftPhase", 1, 0.25),
        ("measure", 0, "b"),
        ("measure", 1, "位"),
        ("X", 0),
        ("measure", 0, "a"),
        ("CZ", 0, 1),
    )
    assert repr(table) == repr(expected)
    with pytest.raises(TypeError):
        links["other"] = None
    # 按原表手列入边和出边。赋值不占量子操作号。
    positions = [
        ("B", (0, 1), ("EB", "AB"), ("回边", "BJ")),
        ("E", (2, None), (), ("EA", "EB")),
        ("A", (3, 4), ("回边", "EA"), ("AJ", "AB")),
        ("J", (5,), ("AJ", "BJ"), ()),
    ]
    reference = {}
    for block_index, (name, indices, incoming, outgoing) in enumerate(positions):
        for i, op in enumerate(indices):
            key = f"/blocks/{block_index}/operations/{i}"
            reference[key] = SourceLink(name, key, op, incoming)
        key = f"/blocks/{block_index}/terminator"
        reference[key] = SourceLink(name, key, None, outgoing)
    resolved = []
    for link in links.values():
        node = document
        for part in link.position.split("/")[1:]:
            node = node[int(part)] if isinstance(node, list) else node[part]
        resolved.append(node)
    targets = [
        list(expected[0]),
        list(expected[1]),
        ["branch", "b"],
        list(expected[2]),
        ["assign", "flag", 0],
        ["branch", "位"],
        ["X", 0],
        ["measure", 0, "a"],
        ["branch", "a"],
        ["CZ", 0, 1],
        ["return", []],
    ]
    assert repr((dict(links), resolved)) == repr((reference, targets))

    if source == "api":
        from qaiji.core.classical_expr import FixedType
        from qaiji.core.program.call import FunctionSpec

        spec = FunctionSpec(131, "版", (0,), FixedType(16, 12), 2000)
        graph = frontend.build_graph(
            _frame_graph(1, False),
            entry_values={"round": 0},
            functions={"decode": spec},
            version="版",
        )
        ops, sites = frontend.graph_payload(graph)
        frame = (("measure", 0, "a"), ("ShiftPhase", "d1", ("delta_var", 2)), ("Play", "d1"))
        refs = [site.operation for site in sites.values()]
        assert repr((ops, refs)) == repr(
            (frame, [0, None, None, 1, 2, None, None, None, None, None])
        )


def _check_graph_error(action, expected):
    try:
        action()
    except GraphError as error:
        observed = (error.code, error.location, error.expected, error.actual)
    else:
        observed = None
    assert repr(observed) == repr(expected)


def _check_invalid_graph(raw, names, case, source, frontend):
    from dataclasses import asdict

    # 每次只改合法图中的一处。保留原始块序。边 EB 从根区域进入 B。
    blocks = ("B", "E", "A", "J")
    root, pair = raw.regions
    edge = raw.edges[2]
    assert (edge.id, edge.source, edge.target, edge.label) == ("EB", "E", "B", 1)
    assert (raw.entry, pair.entries, raw.blocks[-1].terminator) == ("E", ("A", "B"), ("return", ()))
    if case == "bad_entry":
        patch = {"entry": "根"}
        expected = ("dangling_entry", "entry", blocks, "根")
    elif case == "bad_target":
        edges = (*raw.edges[:2], replace(edge, target="旁"), *raw.edges[3:])
        patch = {"edges": edges}
        expected = ("dangling_target", "edges.EB.target", blocks, "旁")
    elif case == "bad_crossing":
        patch = {"regions": (root, replace(pair, entries=("A",)))}
        expected = ("region_crossing", "edges.EB.target", "pair.entries", "B")
    else:
        assert case == "bad_ending"
        patch = {"blocks": (*raw.blocks[:-1], replace(raw.blocks[-1], terminator=None))}
        expected = ("missing_terminator", "blocks.J.terminator", 1, 0)

    if source == "api":
        _check_graph_error(
            lambda: frontend.build_graph(replace(raw, **patch), declarations=names), expected
        )
        return

    # 不先构造非法图。直接把改动写入原图文档。
    fields = {"version": "qaiji.cfg/1", **asdict(raw)}
    document = json.dumps({**fields, **patch}, ensure_ascii=False, default=asdict)
    _check_graph_error(
        lambda: frontend.parse_graph_document(document.encode(), declarations=names), expected
    )
    if case == "bad_target":
        # 在合法边中重复同值键。按字典读取会丢掉重复项。
        data = json.dumps(fields, ensure_ascii=False)
        key = '"target": "B"'
        assert data.count(key) == 2
        duplicate = data.replace(key, f"{key}, {key}", 1)
        _check_graph_error(
            lambda: frontend.parse_graph_document(duplicate.encode(), declarations=names),
            ("duplicate_key", "edges[2].target", 1, 2),
        )


_OPERATION_ERRORS = {
    "unknown": (("X", 0), ("UNKNOWN", 0)),
    "x_missing": (("X", 0), ("X",)),
    "x_extra": (("X", 1), ("X", 1, 2)),
    "x_bool": (("X", 2), ("X", True)),
    "x_negative": (("X", 2), ("X", -1)),
    "cz_missing": (("CZ", 1, 2), ("CZ", 1)),
    "cz_extra": (("CZ", 2, 1), ("CZ", 2, 1, 3)),
    "cz_same": (("CZ", 0, 1), ("CZ", 0, 0)),
    "cz_left": (("CZ", 1, 2), ("CZ", -1, 2)),
    "cz_right": (("CZ", 2, 1), ("CZ", 2, True)),
    "measure_missing": (("measure", 0, "a"), ("measure", 0)),
    "measure_extra": (("measure", 2, "a"), ("measure", 2, "a", 0)),
    "measure_bool": (("measure", 2, "a"), ("measure", True, "a")),
    "measure_negative": (("measure", 2, "a"), ("measure", -1, "a")),
    "phase_null": (("ShiftPhase", 0, 0.25), ("ShiftPhase", None, 0.25)),
    "phase_empty": (("ShiftPhase", "d0", 0.25), ("ShiftPhase", "", 0.25)),
    "phase_negative": (("ShiftPhase", 2, 0.25), ("ShiftPhase", -1, 0.25)),
    "phase_bool": (("ShiftPhase", 0, 0.25), ("ShiftPhase", False, 0.25)),
    "phase_name": (("ShiftPhase", "d2", 0.25), ("ShiftPhase", "d-1", 0.25)),
    "assign_missing": (("assign", "a", 1), ("assign", "a")),
    "assign_extra": (("assign", "a", 1), ("assign", "a", 1, 0)),
    "inc_missing": (("increment", "i", "i"), ("increment", "i")),
    "inc_extra": (("increment", "i", "i"), ("increment", "i", "i", 1)),
    "below_missing": (("below", "i", 2, "a"), ("below", "i", 2)),
    "below_extra": (("below", "i", 2, "a"), ("below", "i", 2, "a", 1)),
}


def _check_operation(read, raw, names, case):
    b, e, a, j = raw.blocks
    good, bad = _OPERATION_ERRORS[case]
    declarations = {**names, "i": "pair"}
    prefix = (("X", 0), ("measure", 0, "a"), ("assign", "i", 0))
    assert (a.id, a.operations) == ("A", prefix[:2])

    def apply(operation):
        block = replace(a, operations=(*prefix, operation))
        model = replace(
            raw,
            blocks=(b, e, block, j),
            variables=(*raw.variables, ("i", "word")),
            types=(*raw.types, ("word", "fixed(16,0,signed)")),
        )
        return read(model, declarations)

    assert repr(apply(good).blocks[2].operations) == repr((*prefix, good))
    _check_graph_error(
        lambda: apply(bad),
        (
            "invalid_operation",
            "blocks.A.operations[3]",
            "a supported operation with valid operands",
            bad,
        ),
    )


@pytest.mark.parametrize("source", ["api", "document"])
@pytest.mark.parametrize(
    "case",
    [
        "paths",
        "layout",
        "combined",
        "scope",
        "bindings",
        "payload",
        "bad_entry",
        "bad_target",
        "bad_crossing",
        "bad_ending",
        *_OPERATION_ERRORS,
    ],
)
def test_origin_02(case, source, monkeypatch):
    from dataclasses import asdict

    from qaiji.codec import graph as frontend

    plan = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())["programs"][
        "S8"
    ]
    raw, names = _alternating_graph(case)
    assert [b.id for b in raw.blocks[:4]] == list("BEAJ")
    assert [e.target for e in raw.edges if e.source == "E"] == plan["region"]["entries"]
    assert set(raw.regions[1].entries) == {"A", "B"}
    assert list(raw.regions[1].exits) == plan["region"]["exits"]

    def read_graph(raw, declarations, **options):
        if source == "api":
            return frontend.build_graph(raw, declarations=declarations, **options)
        # 不调用产品编码器。保留原始块、边和变量的声明顺序。
        document = json.dumps({"version": "qaiji.cfg/1", **asdict(raw)}, ensure_ascii=False)
        return frontend.parse_graph_document(
            document.encode(), declarations=declarations, **options
        )

    if case in _OPERATION_ERRORS:
        return _check_operation(read_graph, raw, names, case)
    if case == "bindings":
        return _check_bindings(read_graph, raw, names, frontend, monkeypatch)
    if case == "payload":
        return _check_payload(read_graph, raw, names, frontend, source)

    def read(declarations):
        return read_graph(raw, declarations)

    graph = read(names)
    if case.startswith("bad_"):
        assert graph == raw
        return _check_invalid_graph(raw, names, case, source, frontend)
    if case == "paths":
        _check_alternating_paths(graph, names, plan)
    elif case == "layout":
        _check_alternating_layout(graph)
    elif case == "combined":
        _check_combined_loops(graph, names)
    else:
        with pytest.raises(GraphError) as caught:
            read({"位": "root", "a": "pair"})
        assert (caught.value.code, caught.value.location) == ("scope_escape", "declarations.b")


def _origin_result(graph, data, operations, links, *, document=False):
    from qaiji.core.program.origin import index_program

    try:
        index = index_program(graph, data, operations, links, document=document)
    except GraphError as error:
        return error.code, error.location, error.expected, error.actual
    return index.file_digest, dict(sorted(index.origins.items()))


_DOCUMENT_ORIGINS = (
    "document",
    "pointer",
    "constant",
    "duplicate",
    "owner",
    "control",
    "absent",
    "renamed",
    "shape",
)


def _nested_origin(case):
    from hashlib import sha256

    from qaiji.codec.graph import build_graph, graph_payload, parse_graph, parse_graph_document
    from qaiji.core.program.graph_codec import SourceLink, dump_graph

    manual = build_graph(_diamond())
    assert tuple(b.id for b in manual.blocks) == tuple("IHLFEJ")
    if case in _DOCUMENT_ORIGINS:
        data = dump_graph(manual)
        graph = parse_graph_document(data)
        operations, original = graph_payload(graph)
        links = dict(reversed(original.items()))
        x = "/blocks/1/operations/1"
        cz = "/blocks/5/operations/0"
        assert operations == (("measure", 0, "b"), ("X", 0), ("measure", 1, "a"), ("CZ", 0, 1))
        assert links[x] == SourceLink("H", x, 1, ("I1",))
        valid = _origin_result(graph, data, operations, links, document=True)
        assert valid[0] == sha256(data).hexdigest()
        assert valid[1][x] == (x, None, 5, 1, (4,))
        if case == "document":
            links[x] = replace(links[x], operation=3)
            links[cz] = replace(links[cz], operation=1)
            expected = ("l4_reference", x, 1, 3)
        elif case == "constant":
            key = "/blocks/1/operations/0"
            links[key] = replace(links[key], position="/bad")
            expected = ("source_pointer", key, "a graph position", "/bad")
        elif case == "duplicate":
            links["other"] = links[x]
            expected = ("duplicate_position", "other", x, x)
        elif case == "owner":
            links[x] = replace(links[x], block="J")
            expected = ("l4_block", x, "H", "J")
        elif case == "control":
            key = "/blocks/1/terminator"
            links[key] = replace(links[key], operation=1)
            expected = ("l4_reference", key, None, 1)
        elif case == "absent":
            links[x] = replace(links[x], operation=None)
            expected = ("l4_reference", x, 1, None)
        elif case == "renamed":
            links["门"] = links.pop(x)
            result = _origin_result(graph, data, operations, links, document=True)
            return result[1].get("门") if len(result) == 2 else result, (x, None, 5, 1, (4,))
        elif case == "shape":
            links[x] = replace(links[x], position=(0, 1))
            expected = ("invalid_shape", x, "str", "tuple")
        else:
            links[x] = replace(links[x], position="/blocks/9/operations/1")
            expected = ("source_pointer", x, "a graph position", "/blocks/9/operations/1")
        return _origin_result(graph, data, operations, links, document=True), expected

    fixture = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())
    source = fixture["sources"][0]
    data = source["text"].encode()
    parsed = parse_graph(source["text"])
    assert data[160:167] == b"x q[0];"
    assert semantic_id(parsed) == semantic_id(manual) == source["semantic"]
    operations = (("measure", 1, "a"), ("measure", 0, "b"), ("X", 0), ("CZ", 0, 1))
    # 两份图的块名和表序不同。字节区间与操作号都按词法顺序指定。
    graph = parsed if case == "swap" else manual
    raw = ("b0", "b2", "b3", "b1", "e1") if graph is parsed else ("E", "I", "H", "J", "I1")
    links = {
        "J": SourceLink(raw[3], (214, 228), 3),
        "X": SourceLink(raw[2], (160, 167), 2, (raw[4],)),
        "H": SourceLink(raw[2], (149, 155), None),
        "I": SourceLink(raw[1], (111, 128), 1),
        "E": SourceLink(raw[0], (77, 94), 0),
    }
    valid = _origin_result(graph, data, operations, links)
    assert valid[0] == source["file"]
    assert valid[1]["X"] == (160, 167, 5, 2, (4,))
    if case == "swap":
        links["X"] = replace(links["X"], operation=3)
        links["J"] = replace(links["J"], operation=2)
        expected = ("l4_reference", "X", 2, 3)
    elif case == "block":
        links["X"] = replace(links["X"], block="F")
        expected = ("l4_block", "X", "a block with a matching operation", "F")
    else:
        assert case == "missing"
        links["I"] = replace(links["I"], operation=None)
        expected = ("l4_count", "links", 4, 3)
    return _origin_result(graph, data, operations, links), expected


_SOURCE_KEYS = ("E", "outer", "I", "inner", "H", "X", "L", "F", "J")
_KEY_ERRORS = {
    "few_keys": (("x",), ("source_count", "keys", 2, 1)),
    "extra_keys": (("x", "y", "z"), ("source_count", "keys", 2, 3)),
    "same_key": (("x", "x"), ("duplicate_key", "keys[1]", "unique", "x")),
    "key_type": (("x", 12), ("invalid_shape", "keys[1]", "str", 12)),
    "container": ("xy", ("invalid_shape", "keys", "tuple", "xy")),
}
_HEADERS = {
    "compact": "if(a == 0)",
    "multiline": "if (a /* { */ == 0)\n  /* } { */ {",
    "same_line": "if (a == 0) /* λ */ {",
    "line_comment": "if (a == 0) // {\n{",
}


def _source_example(case, parse):
    from qaiji.core.program.graph_codec import SourceLink

    if case in _KEY_ERRORS:
        keys, expected = _KEY_ERRORS[case]
        try:
            parse(_FLAT + " x q;", keys=keys)
        except GraphError as error:
            return (error.code, error.location, error.expected, error.actual), expected
        return None, expected
    if case == "join":
        text = _HEADER + "qubit[2] q; bit a; a = measure q[1]; if(a) { x q[0]; } cz q[0], q[1];"
        program = parse(text)
        assert sum(e.target == "b1" for e in program.graph.edges) == 2
        return tuple(x.edges for x in program.links.values()), ((), ("e2", "e0"), ("e0",), ())
    if case in _HEADERS:
        header = _HEADERS[case]
        prefix = _HEADER + "qubit q; bit a; a = measure q;\n"
        text = prefix + header + " x q;" + (" }" if header.endswith("{") else "")
        program = parse(text)
        start = len(prefix.encode())
        stop = start + len(header.encode())
        expected = (
            ("0", "1", "2"),
            SourceLink("b0", (start, stop), None, ("e2", "e0")),
            SourceLink("b2", (stop + 1, stop + 5), 1, ("e0",)),
            (1, 0),
        )
        links = list(program.links.values())
        return (
            tuple(program.links),
            links[1],
            links[2],
            list(program.index.origins.values())[1][-1],
        ), expected

    bundle = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())
    first, second = bundle["sources"]
    assert first["text"].replace("    x q", "      x q") == second["text"]
    assert "λ" in first["text"] and first["text"].count("d = 0;") == 2
    if case == "identities":
        before, after, padded, renamed = (
            parse(text, keys=keys).index
            for text, keys in (
                (first["text"], _SOURCE_KEYS),
                (second["text"], _SOURCE_KEYS),
                (first["text"] + "  ", _SOURCE_KEYS),
                (first["text"], (*_SOURCE_KEYS[:5], "门", *_SOURCE_KEYS[6:])),
            )
        )
        return (
            before.semantic_id == after.semantic_id,
            before.origins == padded.origins,
            before.origin_id != padded.origin_id,
            before.file_digest == renamed.file_digest,
            before.origin_id != renamed.origin_id,
        ), (True,) * 5

    source = first if case == "lexical" else second
    raw = source["text"].encode()
    assert raw.index(b"x q") == (160 if case == "lexical" else 162)
    graph_input = parse(source["text"], keys=_SOURCE_KEYS)
    index = graph_input.index
    blocks = ("b0", "b0", "b2", "b2", "b3", "b3", "b4", "b5", "b1")
    edges = {"outer": ("e5", "e0"), "inner": ("e3", "e1"), "X": ("e1",)}
    links, origins = {}, {}
    for key, block in zip(_SOURCE_KEYS, blocks, strict=True):
        start, end, number, op, ids = source["origins"][key]
        assert raw[start:end] == bundle["tokens"][key].encode()
        links[key] = SourceLink(block, (start, end), op, edges.get(key, ()))
        origins[key] = start, end, number, op, tuple(ids)
    operations = (("measure", 1, "a"), ("measure", 0, "b"), ("X", 0), ("CZ", 0, 1))
    return (
        graph_input.graph.entry,
        graph_input.operations,
        dict(graph_input.links),
        dict(index.origins),
        index.file_digest,
        index.semantic_id,
        index.origin_id,
    ), ("b0", operations, links, origins, source["file"], source["semantic"], source["origin"])


_INVALID_SPANS = {
    "bounds": (3, -1),
    "both": (3, -1),
    "start": (-1, 1),
    "end": (0, 2),
    "reverse": (1, 0),
    "empty": (0, 0),
    "left": (False, 1),
    "right": (0, 1.0),
    "partial": (0,),
    "text": "ab",
}


def _arm_origins(case):
    from qaiji.codec.graph import build_graph, graph_payload
    from qaiji.core.program.graph_codec import SourceLink, dump_graph
    from qaiji.core.program.origin import index_program

    cross = case == "boundary"
    regions = (Region("root", None, ("E",), ("J",)),)
    if cross:
        regions += (Region("inner", "root", ("F",), ("FJ",)),)
    graph = ControlFlowGraph(
        "E",
        regions,
        (
            Block("T", "root", (), (), ("jump",)),
            Block("E", "root", (), (("measure", 1, "m"),), ("branch", ("eq", "m", 0))),
            Block("J", "root", (), (("X", 0),), ("return", ())),
            Block("F", "inner" if cross else "root", (), (), ("jump",)),
        ),
        (
            Edge("FT", "E", "T", 1),
            Edge("FF", "E", "F", 0),
            Edge("FJ", "F", "J", None),
            Edge("TJ", "T", "J", None),
        ),
        (("bit", "bit"),),
        (("m", "bit"),),
    )
    raw = build_graph(graph, declarations={"m": "root"})
    ops, links = graph_payload(raw)
    t, f, x = "/blocks/0/terminator", "/blocks/3/terminator", "/blocks/2/operations/0"
    assert (links[t].block, links[f].block, links[x].edges) == ("T", "F", ("FJ", "TJ"))
    assert raw.blocks[0].region == "root" and raw.blocks[3].region == regions[-1].id
    if case.startswith("unknown_"):
        block, edge = ("?", "TJ") if case == "unknown_block" else ("T", "?")
        records = {
            "m": SourceLink("E", (0, 1), 0),
            "u": SourceLink(block, (1, 2), None, (edge,)),
            "x": SourceLink("J", (2, 3), 1),
        }
        actual = _origin_result(raw, b"abc", ops, records)
        return actual, ("unknown_origin", "u", "canonical block or edge", "?")
    try:
        index = index_program(raw, dump_graph(raw), ops, links, document=True)
    except GraphError as error:
        return error.code, "complete index"
    actual = (
        index.nodes,
        index.edges,
        tuple(index.origins.get(k) for k in (t, f, x)),
        (links[t].block, links[t].edges, links[f].block, links[f].edges, links[x].edges),
    )
    expected = (
        ("E", "J", "F") if cross else ("E", "J"),
        ("FT", "FF", "FJ") if cross else ("FT", "FF"),
        (
            (t, None, 0, None, (0,)),
            (f, None, 2, None, (2,)) if cross else (f, None, 0, None, (1,)),
            (x, None, 1, 1, (2, 0) if cross else (1, 0)),
        ),
        ("T", ("TJ",), "F", ("FJ",), ("FJ", "TJ")),
    )
    return actual, expected


def _loop_origins():
    from qaiji.codec.graph import parse_program
    from qaiji.core.program.flow import MeasurementSlots

    tokens = ("m = measure q[2];", "while (m == 0) /* } λ */ {", "x q[1];", "m = measure q[0];")
    text = _WHILE_HEADER + "\n  ".join(tokens) + "\n}"
    keys = ("首", "cond", "X", "复")
    try:
        program = parse_program(text, keys=keys)
    except GraphError as error:
        return error.code, "measured loop"
    spans = []
    for token in tokens:
        start = text.encode().index(token.encode())
        spans.append((start, start + len(token.encode())))
    # 同一 X 在首测和第一次复测均为 0 时执行两次。用实际采集的访问序号区分。
    records = {}
    original = MeasurementSlots.write
    link = program.links["X"]

    def capture(self, *args, **kwargs):
        handle = original(self, *args, **kwargs)
        if handle.acquisition.startswith(f"blocks.{link.block}."):
            records["X", handle.visit] = (link.position, handle.path[-1])
        return handle

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(MeasurementSlots, "write", capture)
        trace = list(itertools.islice(trace_values(program.graph, [0, 0, 1]), 4))
    assert [v.block for v in trace] == ["b0", "b1", "b1", "b2"]
    actual = (
        program.operations,
        tuple(program.links[k].edges for k in keys),
        tuple(program.index.origins[k] for k in keys),
        records,
    )
    expected = (
        (("measure", 2, "m"), ("X", 1), ("measure", 0, "m")),
        ((), ("e0", "e1", "e2", "e3"), ("e1", "e3"), ()),
        (
            (*spans[0], 0, 0, ()),
            (*spans[1], 0, None, (1, 0, 3, 2)),
            (*spans[2], 1, 1, (0, 2)),
            (*spans[3], 1, 2, ()),
        ),
        {("X", 1): (spans[2], "e1"), ("X", 2): (spans[2], "e3")},
    )
    return actual, expected


_SITE_CASES = ("twice", "single", "phase_site", "declaration", "symbols", "size_bit", "size_word")


def _site_input(case, limit):
    from qaiji.core.classical_expr import BitType, FixedType
    from qaiji.core.program.call import FunctionSpec

    pair = case == "phase_site"
    fixed = pair or case == "size_word"
    if fixed:
        source, graph = _frame_source(limit, pair), _frame_graph(limit, pair)
    else:
        source, graph = _decision_pair(limit, "r", "r")
    result = FixedType(16, 12) if fixed else BitType()
    specs = {
        "decode": FunctionSpec(131 if fixed else 129, "版", (1, 0) if pair else (0,), result, 2000)
    }
    if case == "symbols":
        source = source.replace(_DECODER, _DECODER + "extern spare(bit) -> bit;\n")
        specs["spare"] = FunctionSpec(132, "版", (0,), BitType(), 2000)
    if case == "twice":
        call = "r = decode(m);"
        source = source.replace(call, f"{call} {call}")
        first, *rest = graph.blocks
        first = replace(first, operations=(*first.operations, first.operations[-1]))
        graph = replace(graph, blocks=(first, *rest))
    return source.replace("for int", "// λ静态\nfor int"), graph, specs


def _site_intervals(source, case, limit):
    # 按源码顺序匹配短语。第二次调用从第一次调用的末尾开始查找。
    pair = case == "phase_site"
    header = f"for int i in [0:{limit - 1}] {{"
    if pair or case == "size_word":
        qubit = 2 if pair else 1
        params, args = ("bit, bit", "z, a") if pair else ("bit", "a")
        records = [
            (f"extern decode({params}) -> int[16];", "b0", None, ()),
            (header, "b2", None, ("e2", "e3")),
            ("a = measure q[0];", "b0", 0, ()),
        ]
        if pair:
            records.append(("z = measure q[1];", "b0", 1, ()))
        records += [
            (f"r = decode({args});", "b0", None, ()),
            (f"shift_phase(r) q[{qubit}];", "b1", qubit, ()),
            (f"play q[{qubit}];", "b1", qubit + 1, ()),
        ]
    else:
        records = [(_DECODER.strip(), "b0", None, ())]
        if case == "symbols":
            records.append(("extern spare(bit) -> bit;", "b0", None, ()))
        records += [
            (header, "b1", None, ("e3", "e4")),
            ("m = measure q;", "b0", 0, ()),
            ("r = decode(m);", "b0", None, ()),
        ]
        if case == "twice":
            records.append(("r = decode(m);", "b0", None, ()))
        records += [("if (r)", "b0", None, ("e2", "e0")), ("x q;", "b2", 1, ("e0",))]
    raw, end = source.encode(), 0
    for i, (token, block, number, edges) in enumerate(records):
        start = raw.index(token.encode(), end)
        end = start + len(token.encode())
        yield str(i), block, (start, end), number, edges


def _site_pointers(raw):
    number = 0
    for i, block in enumerate(raw.blocks):
        incoming = tuple(e.id for e in raw.edges if e.target == block.id)
        outgoing = tuple(e.id for e in raw.edges if e.source == block.id)
        for j, op in enumerate(block.operations):
            key = f"/blocks/{i}/operations/{j}"
            if op[0] in ("ExternCall", "increment", "below"):
                yield key, block.id, key, None, incoming
            else:
                yield key, block.id, key, number, incoming
                number += 1
        key = f"/blocks/{i}/terminator"
        yield key, block.id, key, None, outgoing


def _site_links(links):
    return [(k, v.block, v.position, v.operation, v.edges) for k, v in links.items()]


def _site_records(case):
    from qaiji.codec.graph import build_graph, graph_payload, parse_program

    limits = (2, 4, 8, 16, 17) if case in ("size_bit", "size_word") else (3,)
    for limit in limits:
        source, raw, specs = _site_input(case, limit)
        if case == "declaration":
            for text, table, version, location in (
                (source, None, "版", "3:1"),
                (source, specs, "错", "functions['decode'].version"),
                (source.replace("-> bit;", "-> int[16];"), specs, "版", "3:1"),
            ):
                error = None
                try:
                    parse_program(text, functions=table, version=version)
                except GraphError as exc:
                    error = exc.code, exc.location
                yield error, ("extern_argument", location)
            continue
        # 所有规模只检查静态记录。先保存手列图的操作和指针。
        operations = [b.operations for b in raw.blocks]
        pointers = list(_site_pointers(raw))
        quantum = tuple(
            op
            for block in operations
            for op in block
            if op[0] in ("measure", "X", "ShiftPhase", "Play")
        )
        try:
            program = parse_program(source, functions=specs, version="版")
        except GraphError as exc:
            yield (exc.code, exc.location), "accepted"
            continue
        yield [b.operations for b in program.graph.blocks], operations
        yield _site_links(program.links), list(_site_intervals(source, case, limit))
        yield program.operations, quantum
        graph = build_graph(raw, entry_values={"round": 0}, functions=specs, version="版")
        yield [b.operations for b in graph.blocks], operations
        table, links = graph_payload(graph)
        yield _site_links(links), pointers
        yield table, quantum
        if case in ("size_bit", "size_word"):
            yield canonical_bytes(program.graph), canonical_bytes(raw)


_LIMIT_CASES = ("measurements", "levels", "trip_counts", "rejection", "counted")


def _limit_positions(program, text, tokens):
    # 顺序查找原文。嵌套条件可重复使用同一位。
    data = text.encode()
    cursor = 0
    spans = []
    for token in tokens:
        start = data.index(token.encode(), cursor)
        cursor = start + len(token.encode())
        spans.append((start, cursor))
    actual = [link.position for link in program.links.values()]
    return actual, spans


def _threshold_graphs(levels):
    if levels:
        graph = _diamond()
        i, h, low, fallback, entry, end = graph.blocks
        graph = replace(graph, blocks=(i, h, fallback, low, entry, end))
        text = json.loads((Path(__file__).parent / "fixtures/graphs.json").read_text())["sources"][
            0
        ]["text"]
        for depth in (2, 3):
            if depth == 3:
                text = text.replace("d = 1;", "if (a == 1) { d = 1;").replace(
                    "x q[0];", "x q[0]; } else d = 0;"
                )
                i, h, *rest = graph.blocks
                graph = replace(
                    graph,
                    blocks=(
                        i,
                        replace(h, operations=(), terminator=("branch", "a")),
                        *rest,
                        replace(h, id="T"),
                        Block("Z", "root", (), (("assign", "d", 0),), ("jump",)),
                    ),
                    edges=(
                        *(e for e in graph.edges if e.id != "HJ"),
                        Edge("HT", "H", "T", 1),
                        Edge("HZ", "H", "Z", 0),
                        Edge("TJ", "T", "J", None, ("d",)),
                        Edge("ZJ", "Z", "J", None, ("d",)),
                    ),
                )
            assert text.count("if (") == depth
            yield text, graph, depth
    else:
        text, graph = _flat_pair(6)
        for count in (6, 7):
            if count == 7:
                text = (
                    text.replace("qubit[6] q;", "qubit[7] q;").replace("bit f;", "bit f; bit v;")
                    + "v = measure q[6];\nif (v) x q[3];\n"
                )
                graph = replace(
                    graph,
                    variables=(*graph.variables, ("v", "bit")),
                    regions=(Region("root", None, ("E",), ("K",)),),
                    blocks=(
                        *graph.blocks[:-1],
                        Block("J", "root", (), (("measure", 6, "v"),), ("branch", "v")),
                        Block("G", "root", (), (("X", 3),), ("jump",)),
                        Block("K", "root", (), (), ("return", ())),
                    ),
                    edges=(
                        *graph.edges,
                        Edge("J0", "J", "K", 0),
                        Edge("J1", "J", "G", 1),
                        Edge("GK", "G", "K", None),
                    ),
                )
            assert text.count("measure") == count
            yield text, graph, count


def _threshold_records(levels):
    from qaiji.codec.graph import build_graph, graph_payload, parse_program

    for text, graph, count in _threshold_graphs(levels):
        reference = canonical_bytes(graph)
        program = parse_program(text)
        built = build_graph(graph)
        ops, links = graph_payload(built)
        yield (program.index.canonical, canonical_bytes(built)), (reference, reference)
        if levels:
            tests = ["if (a == 1) {", "if (b == 1) {", "if (a == 1) {"][:count]
            positions = [link.position for link in program.links.values() if len(link.edges) == 2]
            assert graph.blocks[4].id == "E" and graph.blocks[0].id == "I"
            pointers = [f"/blocks/{i}/terminator" for i in (4, 0, 1)[:count]]
            expected = []
            start = 0
            for token in tests:
                i = text.encode().index(token.encode(), start)
                start = i + len(token)
                expected.append((i, start))
            yield (
                (positions, [links[p].position if p in links else None for p in pointers]),
                (expected, pointers),
            )
        else:
            target = ("measure", 0, "f") if count == 6 else ("measure", 6, "v")
            token = b"f = measure q[0];" if count == 6 else b"v = measure q[6];"
            start = text.encode().index(token)
            pointer = f"/blocks/{2 * count - 2}/operations/0"
            source_measurements = [op for op in program.operations if op[0] == "measure"]
            graph_measurements = [op for op in ops if op[0] == "measure"]
            yield (
                (
                    len(source_measurements),
                    source_measurements[-1],
                    list(program.links.values())[-3].position,
                ),
                (count, target, (start, start + len(token))),
            )
            yield (
                (
                    len(graph_measurements),
                    graph_measurements[-1],
                    links[pointer].position if pointer in links else None,
                ),
                (count, target, pointer),
            )


def _counted_records(case):
    from qaiji.codec.graph import build_graph, graph_payload, parse_program

    if case == "rejection":
        for name, expected in [
            ("empty_range", ("invalid_range", "4:1", "positive trip count", 0)),
            ("nested_loop", ("unsupported_loop", "5:1", "one leading loop", "for")),
        ]:
            text = _LOOP_HEADER + _LOOP_ERRORS[name][0]
            try:
                parse_program(text)
            except GraphError as err:
                result = (err.code, err.location, err.expected, err.actual)
            else:
                result = None
            yield result, expected
        return
    if case == "trip_counts":
        for limit in (0, 1, 3, 4):
            text, manual = _loop_pair(limit)
            assert manual.blocks[1].operations[1] == ("below", "next_round", limit, "more")
            built = build_graph(manual, entry_values={"round": 0, "bit_snapshot": 1})
            _, links = graph_payload(built)
            pointer = "/blocks/1/operations/1"
            yield (
                (
                    built.blocks[1].operations[1],
                    links[pointer].position if pointer in links else None,
                    links["/blocks/0/terminator"].edges,
                ),
                (("below", "next_round", limit, "more"), pointer, ("E0", "E1")),
            )
            if not limit:
                continue
            header = f"for int i in [0:{limit - 1}] {{"
            if limit == 1:
                text = text.replace(header, "for int i in [2:2] /* λ { */ {")
                header = "for int i in [2:2] /* λ { */ {"
            program = parse_program(text)
            yield program.index.canonical, canonical_bytes(manual)
            yield _limit_positions(
                program, text, (header, "m = measure q[0];", "if (m) {", "break;", "x q[0];")
            )
            yield (
                [(link.block, link.edges, link.operation) for link in program.links.values()],
                [
                    ("b1", ("e2", "e3"), None),
                    ("b0", (), 0),
                    ("b0", ("e0", "e1"), None),
                    ("b0", ("e1",), None),
                    ("b2", (), 1),
                ],
            )
        return

    head = "for int i in [2:4]"
    text = _LOOP_HEADER + head + " x q[1];"
    program = parse_program(text)
    yield _limit_positions(program, text, (head, "x q[1];"))
    text, manual = _loop_pair(3, nested=True)
    program = parse_program(text)
    yield program.index.canonical, canonical_bytes(manual)
    yield _limit_positions(
        program,
        text,
        (
            "for int i in [0:2] {",
            "m = measure q[0];",
            "if(m) {",
            "m = measure q[1];",
            "if(m) {",
            "d = 1;",
            "x q[0];",
            "d = 0;",
            "d = 0;",
            "cz q[0], q[1];",
            "if(d)",
            "break;",
            "x q[0];",
        ),
    )


@pytest.mark.parametrize(
    "case",
    [
        *_SITE_CASES,
        *_LIMIT_CASES,
        "folded",
        "boundary",
        "unknown_block",
        "unknown_edge",
        "visits",
        "lexical",
        "indented",
        "identities",
        "join",
        *_HEADERS,
        *_KEY_ERRORS,
        *_INVALID_SPANS,
        "negative",
        "limit",
        "boolean",
        "extra",
        "short",
        "payload",
        "kind",
        "swap",
        "missing",
        "block",
        *_DOCUMENT_ORIGINS,
        "order",
        "valid",
        "tie",
        "nan",
        "flat_single",
        "flat_double",
        "flat_same",
        "flat_added",
    ],
)
def test_origin_03(case):
    from hashlib import sha256

    from qaiji.codec.graph import build_graph
    from qaiji.core.program.graph_codec import SourceLink

    if case in ("flat_single", "flat_double"):
        from qaiji.codec import parse_qasm3
        from qaiji.core.semantics import annotate_circuit, build_semantic_summary

        circuit = parse_qasm3(_FLAT if case == "flat_single" else _FLAT + " x q;").circuit
        summary = build_semantic_summary(circuit=circuit, annotations=annotate_circuit(circuit))
        expected_ops = [["gate", "X", [0], []]] * (1 if case == "flat_single" else 2)
        assert summary["operations"] == expected_ops
        return
    if case in ("flat_same", "flat_added"):
        from qaiji.codec import parse_qasm3
        from qaiji.core.semantics import check_preservation

        original = parse_qasm3(_FLAT).circuit
        transformed = parse_qasm3(_FLAT if case == "flat_same" else _FLAT + " x q;").circuit
        expected_status = "passed" if case == "flat_same" else "unsupported"
        assert check_preservation(original, transformed).status == expected_status
        return
    if case in _SITE_CASES:
        for observed_site, expected_site in _site_records(case):
            assert repr(observed_site) == repr(expected_site)
        return
    if case in _LIMIT_CASES:
        observations = (
            _threshold_records(case == "levels")
            if case in ("measurements", "levels")
            else _counted_records(case)
        )
        for measured, anticipated in observations:
            assert repr(measured) == repr(anticipated)
        return
    if case in ("folded", "boundary", "unknown_block", "unknown_edge", "visits"):
        result, required = _loop_origins() if case == "visits" else _arm_origins(case)
        assert repr(result) == repr(required)
        return
    if case in ("lexical", "indented", "identities", "join", *_HEADERS, *_KEY_ERRORS):
        from qaiji.codec.graph import parse_program

        actual, wanted = _source_example(case, parse_program)
        assert repr(actual) == repr(wanted)
        return
    if case in ("swap", "missing", "block", *_DOCUMENT_ORIGINS):
        observed, expected = _nested_origin(case)
    else:
        repeat = case in ("tie", "order")
        ops = (("X", 0), ("X", 1)) if repeat else (("X", 0),)
        graph = build_graph(
            ControlFlowGraph(
                "E",
                (Region("root", None, ("E",), ("E",)),),
                (Block("E", "root", (), ops, ("return", ())),),
                (),
                (),
                (),
            )
        )
        data = b"xy" if repeat else b"x"
        links = {"X": SourceLink("E", (0, 1), 0)}
        origins = {"X": (0, 1, 0, 0, ())}
        if repeat:
            links = {"A": SourceLink("E", (1, 2), 1), **links}
            origins["A"] = (1, 2, 0, 1, ())
        valid = _origin_result(graph, data, ops, links)
        reference = (sha256(data).hexdigest(), dict(sorted(origins.items())))
        assert repr(valid) == repr(reference)
        if case in ("valid", "order"):
            return
        if case == "tie":
            links["A"] = replace(links["A"], position=(0, 2))
            expected = ("duplicate_position", "X", "A", 0)
        elif case == "nan":
            ops = (("X", float("nan")),)
            expected = ("non_finite", "X[1]", "finite", "nan")
        elif case in _INVALID_SPANS:
            pos = _INVALID_SPANS[case]
            links["X"] = SourceLink("E", pos, -1 if case == "both" else 0)
            expected = (
                ("invalid_shape", "X", "tuple", "str")
                if case == "text"
                else ("source_interval", "X", "0 <= start < end <= 1", pos)
            )
        elif case in ("negative", "limit", "boolean"):
            number = {"negative": -1, "limit": 1, "boolean": False}[case]
            links["X"] = replace(links["X"], operation=number)
            expected = ("l4_reference", "X", 0, number)
        elif case in ("short", "extra"):
            ops = ops * (0 if case == "short" else 2)
            expected = ("l4_count", "operations", 1, len(ops))
        else:
            assert case in ("payload", "kind")
            ops = (("X", 1 if case == "payload" else False),)
            expected = ("l4_payload", "X", ("X", 0), ops[0])
        observed = _origin_result(graph, data, ops, links)
    assert repr(expected) == repr(observed)
