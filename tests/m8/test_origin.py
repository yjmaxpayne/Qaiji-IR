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
    ],
)
def test_origin_01(case):
    from qaiji.codec import graph as frontend
    from qaiji.codec import qasm3

    parse = frontend.parse_graph
    if case == "legacy":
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
