# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""检查变量定义、入边传值和测量句柄。"""

from dataclasses import replace
from functools import partial
from hashlib import sha256
from itertools import islice, product

import pytest

from _pulse_fixtures import lower_to_l1, play, program, schedule, shift
from qaiji.core.classical_expr import BitType, FixedType, FprocRegister, TimeType
from qaiji.core.program import graph_codec
from qaiji.core.program.call import (
    BoundCall,
    CallExecution,
    CallMeasurements,
    ExternCall,
    FunctionSpec,
    bind_calls,
    check_result,
)
from qaiji.core.program.cfg import Block, ControlFlowGraph, Edge, GraphError, Region
from qaiji.core.program.flow import (
    MeasurementSlots,
    check_values,
    reaching_definitions,
    trace_values,
)
from qaiji.core.pulse import (
    ClassicalSection,
    DynamicParam,
    PulseContractError,
    ReadFproc,
    ShiftPhase,
    check_pulse_program,
    dump_pulse_program,
    frame_phase,
    load_pulse_program,
)
from qaiji.core.pulse._external import CallDependency, external_read
from qaiji.core.pulse._frames import FrameState, phase_word, result_edge

_WORD = "fixed(16,0,signed)"
_TWO = "fixed(16,2,signed)"
_THREE = "fixed(16,3,signed)"
_TYPES = (("b", "bit"), ("w", _WORD), ("two", _TWO), ("three", _THREE), ("alias", "bit"))
_MEASURE = ("measure", 1, "a")
_COPY = ("assign", "d", "a")


def _branch(
    *,
    start=(_MEASURE,),
    condition="a",
    params=("p",),
    args=("d",),
    types=(),
    left=(),
    right=(),
    finish=(),
):
    """按嵌套条件列出所有入边。首个测量取零时只经过 F。"""
    variables = dict.fromkeys(("a", "b", "d", "p", "q"), "b")
    variables.update(types)
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block("E", "root", (), start, ("branch", condition)),
            Block("F", "root", (), left, ("jump",)),
            Block("I", "root", (), (("measure", 0, "b"),), ("branch", "b")),
            Block("L", "root", (), right, ("jump",)),
            Block("H", "root", (), right, ("jump",)),
            Block("J", "root", params, finish, ("return", ())),
        ),
        (
            Edge("E0", "E", "F", 0),
            Edge("E1", "E", "I", 1),
            Edge("I0", "I", "L", 0),
            Edge("I1", "I", "H", 1),
            Edge("FJ", "F", "J", None, args),
            Edge("LJ", "L", "J", None, args),
            Edge("HJ", "H", "J", None, args),
        ),
        _TYPES,
        tuple(variables.items()),
    )


def _scope(*, direct=False, write=False):
    """子区只有一个出口。它在出口前给 d 赋值 1。"""
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)), Region("inner", "root", ("C",), ("CJ",))),
        (
            Block("E", "root", (), (("assign", "a", 0),), ("jump",)),
            Block("C", "inner", (), (_COPY, ("assign", "d", 1)), ("jump",)),
            Block(
                "J",
                "root",
                ("p",),
                (("assign", "d", 0),) if write else (),
                ("return", ("d" if direct else "p",)),
            ),
        ),
        (Edge("EC", "E", "C", None), Edge("CJ", "C", "J", None, ("d",))),
        _TYPES,
        (("a", "b"), ("d", "b"), ("p", "b")),
        ("b",),
    )


def _linear(ops=(), params=(), result="a", kind="b"):
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("E",)),),
        (Block("E", "root", params, ops, ("return", (result,))),),
        (),
        _TYPES,
        (("a", "b"), ("d", kind)),
        ("b",) if result == "a" else (kind,),
    )


_LOCAL = {"a": "root", "d": "inner", "p": "root"}
_PARENT = {**_LOCAL, "d": "root"}
_DEFINED = "dominating definition"
_SITE = "blocks.E.operations[0]"
_CONDITION = "blocks.E.terminator[1]"
_ENTRY = _linear(params=("a",))
_JOIN = _branch(start=(_MEASURE, _COPY))
_DIRECT = _branch(params=(), args=(), left=(("assign", "d", 0),), finish=(("assign", "p", "d"),))
_PAIR = _branch(start=(_MEASURE, _COPY), params=("p", "d"), args=("d", "a"))
_WIDE = _branch(start=(_MEASURE, _COPY, ("assign", "q", 1)), types=(("q", "w"),))
_SECOND = replace(_PAIR, variables=_WIDE.variables, blocks=(_WIDE.blocks[0], *_PAIR.blocks[1:]))
_SCALE = _branch(start=(_MEASURE, ("assign", "d", 1)), types=(("d", "two"), ("p", "two")))


def _last(graph, *args):
    assert graph.edges[-1].id == "HJ"
    return replace(graph, edges=(*graph.edges[:-1], replace(graph.edges[-1], args=args)))


def _loop():
    graph = ControlFlowGraph(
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
        _TYPES,
        (("round", "w"), ("bit_snapshot", "b"), ("next_round", "w"), ("m", "b"), ("more", "b")),
    )
    return graph, None, {"round": 0, "bit_snapshot": 1}


def _forward():
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block(
                "E",
                "root",
                (),
                (("assign", "位", 0), ("assign", "位", 1), ("assign", "p", 0)),
                ("jump",),
            ),
            Block("A", "root", ("p", "q"), (), ("jump",)),
            Block("B", "root", ("u", "v"), (), ("jump",)),
            Block("C", "root", ("s", "t"), (), ("branch", "s")),
            Block("J", "root", (), (), ("return", ())),
        ),
        (
            Edge("CA", "C", "A", 1, ("t", "s")),
            Edge("BC", "B", "C", None, ("u", "v")),
            Edge("AB", "A", "B", None, ("p", "q")),
            Edge("EA", "E", "A", None, ("位", "seed")),
            Edge("CJ", "C", "J", 0),
        ),
        _TYPES,
        tuple(dict.fromkeys(("位", "seed", "p", "q", "u", "v", "s", "t"), "b").items()),
    )
    return graph, None, {"seed": 0}


def _dual():
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)), Region("inner", "root", ("A", "B"), ("AJ", "BJ"))),
        (
            Block(
                "B",
                "inner",
                ("q",),
                (("ShiftPhase", 1, 0.25), ("measure", 0, "b")),
                ("branch", "b"),
            ),
            Block("E", "root", (), (("measure", 1, "e"),), ("branch", "e")),
            Block("A", "inner", ("p",), (("X", 0), ("measure", 0, "a")), ("branch", "a")),
            Block("J", "root", (), (("CZ", 0, 1),), ("return", ())),
        ),
        (
            Edge("E0", "E", "A", 0, ("e",)),
            Edge("E1", "E", "B", 1, ("e",)),
            Edge("AJ", "A", "J", 0),
            Edge("A1", "A", "B", 1, ("a",)),
            Edge("BJ", "B", "J", 0),
            Edge("B1", "B", "A", 1, ("b",)),
        ),
        _TYPES,
        tuple(dict.fromkeys(("e", "a", "b", "p", "q"), "b").items()),
    )
    return graph, {"e": "root", **dict.fromkeys(("a", "b", "p", "q"), "inner")}, {}


_BOTH = {("E", 1, "位"), ("E", None, "seed")}


def _check_definitions(data, expected):
    graph, declarations, initial = data
    reordered = replace(graph, blocks=graph.blocks[::-1], edges=graph.edges[::-1])
    assert graph.blocks != reordered.blocks
    canonical = graph_codec.canonical_bytes(graph)
    for item in (graph, reordered):
        raw = graph_codec.dump_graph(item)
        if declarations:
            assert item.cyclic_components() == {frozenset(("A", "B"))}
            assert item.regions[1].entries == ("A", "B")
            positions = (2, 0) if item is graph else (1, 3)
            assert tuple(item.blocks[i].id for i in positions) == ("A", "B")
            assert all(item.blocks[i].operations[1][0] == "measure" for i in positions)
            a, b = (f"/blocks/{i}/operations/1" for i in positions)
            links = {
                "a": graph_codec.SourceLink("A", a, 1, ("E0", "B1")),
                "b": graph_codec.SourceLink("B", b, 1, ("E1", "A1")),
            }
        else:
            members = ("A", "B", "C") if "A" in expected else ("E", "C")
            assert item.cyclic_components() == {frozenset(members)}
        for _ in range(2):
            actual = reaching_definitions(item, declarations=declarations, entry_values=initial)
            assert actual == expected
            for parameters in actual.values():
                for sites in parameters.values():
                    assert isinstance(sites, frozenset)
                    for _, index, _ in sites:
                        assert index is None or type(index) is int
            assert graph_codec.dump_graph(item) == raw
            assert graph_codec.canonical_bytes(item) == canonical
            if declarations:
                result = graph_codec.index_graph(item, raw, links)
                assert result.nodes == ("E", "A", "B", "J")
                assert result.edges == ("E0", "E1", "AJ", "A1", "BJ", "B1")
                assert result.origins == {
                    "a": (a, None, 1, 1, (0, 5)),
                    "b": (b, None, 2, 1, (1, 3)),
                }


def _path(graph, bits, initial=None):
    raw = graph_codec.dump_graph(graph)
    stream = iter(map(int, bits))
    visits = list(islice(trace_values(graph, stream, entry_values=initial), 40))
    assert graph_codec.dump_graph(graph) == raw
    return visits, tuple(stream)


def _swap():
    graph = ControlFlowGraph(
        "S",
        (Region("r", None, ("S",), ("T",)),),
        (
            Block("S", "r", ("x", "y"), (), ("jump",)),
            Block("T", "r", ("x", "y"), (), ("return", ("x", "y"))),
        ),
        (Edge("st", "S", "T", None, ("y", "x")),),
        _TYPES,
        (("x", "b"), ("y", "b")),
        ("b", "b"),
    )
    assert graph.edges[0].args == graph.blocks[1].parameters[::-1]
    visits, _ = _path(graph, "", {"y": 1, "x": 0})
    assert repr([tuple(v) for v in visits]) == repr(
        [("S", None, (0, 1), 0, ()), ("T", "st", (1, 0), 0, (1, 0))]
    )


def _nested():
    base = _branch(
        start=(_MEASURE, ("assign", "d", 0), ("assign", "q", 1)),
        params=("p",),
        finish=(("CZ", 0, 1),),
    )
    graph = _last(base, "q")
    graph = replace(
        graph,
        blocks=(
            *graph.blocks[:4],
            replace(graph.blocks[4], operations=(("X", 0),)),
            graph.blocks[5],
        ),
        edges=graph.edges[::-1],
    )
    assert graph.edges[0].args == ("q",) and graph.edges[1].args == ("d",)
    for bits, ids, edges, level, count, gates, rest in (
        ("01", "EFJ", ("E0", "FJ"), 0, 1, ["CZ"], (1,)),
        ("10", "EILJ", ("E1", "I0", "LJ"), 0, 2, ["CZ"], ()),
        ("11", "EIHJ", ("E1", "I1", "HJ"), 1, 2, ["X", "CZ"], ()),
    ):
        visits, left = _path(graph, bits)
        actual = (
            "".join(v.block for v in visits),
            tuple(v.incoming for v in visits),
            visits[-1].parameters if visits else (),
            visits[-1].cursor if visits else None,
            left,
        )
        assert repr(actual) == repr((ids, (None, *edges), (level,), count, rest))
        blocks = {b.id: b for b in graph.blocks}
        assert [
            op[0] for v in visits for op in blocks[v.block].operations if op[0] in ("X", "CZ")
        ] == gates


def _flat():
    for count in range(1, 8):
        blocks = [Block("J", "r", (), (), ("return", ()))]
        edges = []
        for i in range(count):
            start, high = f"M{i}", f"X{i}"
            end = f"M{i + 1}" if i + 1 < count else "J"
            blocks.extend(
                (
                    Block(start, "r", (), (("measure", i, "m"),), ("branch", "m")),
                    Block(high, "r", (), (("X", i),), ("jump",)),
                )
            )
            edges.extend(
                (
                    Edge(f"t{i}", start, high, 1),
                    Edge(f"f{i}", start, end, 0),
                    Edge(f"e{i}", high, end, None),
                )
            )
        graph = ControlFlowGraph(
            "M0",
            (Region("r", None, ("M0",), ("J",)),),
            tuple(blocks),
            tuple(edges),
            _TYPES,
            (("m", "b"),),
        )
        assert len([b for b in blocks if b.operations and b.operations[0][0] == "measure"]) == count
        records = product((0, 1), repeat=count) if count < 7 else [(0, 0, 0, 0, 0, 0, 1)]
        for bits in records:
            visits, left = _path(graph, bits)
            expected = [
                (f"{gate}{i}", i + 1)
                for i, bit in enumerate(bits)
                for gate in ("MX" if bit else "M")
            ]
            assert repr([(v.block, v.cursor) for v in visits]) == repr([*expected, ("J", count)])
            assert not left


def _rounds():
    base, _, initial = _loop()
    e, c, j = base.blocks
    assert e.parameters == ("round", "bit_snapshot") and j.operations == (("X", 0),)
    for limit in (1, 2, 3):
        compare = ("below", "next_round", limit, "more")
        graph = replace(base, blocks=(e, replace(c, operations=(c.operations[0], compare)), j))
        for bits in ["0" * i + "1" for i in range(limit)] + ["0" * limit]:
            visits, left = _path(graph, bits + "1111", initial)
            actual = [(v.parameters, v.cursor) for v in visits if v.block == "E"]
            expected = [((0, 1), 1), ((1, 0), 2), ((2, 0), 3)][: len(bits)]
            assert repr(actual) == repr(expected)
            path = "EC" * bits.count("0") + ("E" if "1" in bits else "") + "J"
            assert "".join(v.block for v in visits) == path
            assert (visits[-1].cursor, left) == (len(bits), (1, 1, 1, 1))


def _compound():
    base, _, initial = _loop()
    e, c, j = base.blocks
    graph = replace(
        base,
        blocks=(
            e,
            c,
            j,
            Block("I", "root", (), (("measure", 1, "m"),), ("branch", "m")),
            Block("F", "root", (), (("assign", "d", 0),), ("jump",)),
            Block("L", "root", (), (("assign", "d", 0),), ("jump",)),
            Block("H", "root", (), (("assign", "d", 1), ("X", 0)), ("jump",)),
            Block("D", "root", ("d",), (("CZ", 0, 1),), ("branch", "d")),
        ),
        edges=(
            Edge("E1", "E", "I", 1),
            Edge("E0", "E", "F", 0),
            Edge("I1", "I", "H", 1),
            Edge("I0", "I", "L", 0),
            *(Edge(key + "D", key, "D", None, ("d",)) for key in ("F", "H", "L")),
            Edge("D0", "D", "C", 0),
            Edge("D1", "D", "J", 1),
            *base.edges[2:-1],
            replace(base.edges[-1], args=("next_round", "d")),
        ),
        variables=(*base.variables, ("d", "b")),
    )
    assert graph.edges[-1].args == ("next_round", "d")
    visits, left = _path(graph, "101010", initial)
    assert repr([(v.block, v.cursor) for v in visits]) == repr(
        [
            ("E", 1),
            ("I", 2),
            ("L", 2),
            ("D", 2),
            ("C", 2),
            ("E", 3),
            ("I", 4),
            ("L", 4),
            ("D", 4),
            ("C", 4),
            ("E", 5),
            ("I", 6),
            ("L", 6),
            ("D", 6),
            ("C", 6),
            ("J", 6),
        ]
    )
    assert not left


def _codes():
    def check(graph, expected, *, initial=None, bits=(), declarations=None):
        try:
            result = list(
                trace_values(graph, bits, entry_values=initial, declarations=declarations)
            )
            actual = result[-1].results if result else None
        except GraphError as error:
            actual = (error.code, error.location, error.expected, error.actual)
        assert repr(actual) == repr(expected)

    check(_linear((("assign", "a", True),)), ("merge_type", _SITE + "[2]", "bit", True))
    check(
        _branch(args=(), params=(), left=(("assign", "d", 2),)),
        ("merge_type", "blocks.F.operations[0][2]", "bit", 2),
        bits=(1, 1),
    )
    check(
        _linear(params=("a", "a")),
        ("merge_type", "blocks.E.parameters[1]", "unique parameter", "a"),
        initial={"a": 0},
    )
    check(_scope(), (1,), declarations=_LOCAL)
    check(_ENTRY, (1,), initial={"a": 1})
    check(_ENTRY, ("merge_type", "entry.a", "bit", 2), initial={"a": 2})
    check(_ENTRY, ("merge_type", "entry.a", "bit", 1.0), initial={"a": 1.0})
    check(_linear((_MEASURE,)), ("merge_type", "measurements[0]", "bit", 2), bits=(2,))
    check(_linear((_MEASURE,)), ("undefined_value", "measurements[0]", "bit", None))
    check(
        _linear((("call", 7, (), 10, "a"),)),
        ("invalid_operation", _SITE, "value operation", "call"),
    )
    check(_linear((_MEASURE, _COPY), result="d"), (1,), bits=(1,))
    graph = _branch(args=(), params=(), left=(("assign", "d", 1),), finish=(("assign", "p", "d"),))
    graph = replace(
        graph,
        blocks=(*graph.blocks[:-1], replace(graph.blocks[-1], terminator=("return", ("p",)))),
        result_signature=("b",),
    )
    check(graph, (0,), initial={"d": 0}, bits=(0,))
    for code in (-32768, 32767):
        check(_linear((("assign", "d", code),), result="d", kind="w"), (code,))
    check(
        _linear((("assign", "d", -32769),), result="d", kind="w"),
        ("merge_type", _SITE + "[2]", _WORD, -32769),
    )
    check(
        _linear((("below", "d", 32768, "a"),), kind="w"),
        ("merge_type", _SITE + "[2]", _WORD, 32768),
        initial={"d": 0},
    )
    check(_linear((("below", "d", "d", "a"),), kind="w"), (0,), initial={"d": -1})
    for kind, code, high in (
        ("time(3)", 8, 7),
        ("fixed(33,33,unsigned)", -1, 2**33 - 1),
        ("bogus", 1, None),
    ):
        item = replace(_linear(result="d", kind="w"), types=(("b", "bit"), ("w", kind)))
        check(item, ("merge_type", "entry.d", kind, code), initial={"d": code})
        if high is not None:
            check(item, (high,), initial={"d": high})


def _declaration_cases():
    """每次只修改类型描述。入口和后继块只传值。"""
    cases = (
        ("fixed", "fixed(1,0,signed)", "fixed(0,0,signed)"),
        ("clock", "time(33)", "time(0)"),
        ("bit-form", "bit", "bit(1)"),
        ("frac", "fixed(33,34,unsigned)", "fixed(33,-1,unsigned)"),
        ("sign", "fixed(8,2,signed)", "fixed(8,2,other)"),
    )
    for prefix, analyze in (
        ("bind", check_values),
        ("defs", reaching_definitions),
        ("trace", trace_values),
    ):
        for name, good, bad in cases:
            yield pytest.param(
                partial(_forward_type, analyze, good, bad), None, None, id=f"{prefix}-{name}"
            )
        yield pytest.param(partial(_other_types, analyze), None, None, id=f"{prefix}-others")


def _declared(analyze, graph, expected, initial=None):
    try:
        if analyze is trace_values:
            actual = list(analyze(graph, (1, 1), entry_values=initial))[-1].results
        else:
            actual = analyze(graph, entry_values=initial)
    except GraphError as exc:
        actual = exc.code, exc.location, exc.expected, exc.actual
    if isinstance(actual, dict):
        actual = dict(sorted(actual.items()))
    assert repr(actual) == repr(expected)


def _forward_type(analyze, good, bad):
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("K",)),),
        (
            Block("E", "root", ("m",), (), ("jump",)),
            Block("K", "root", ("p",), (), ("return", ("p",))),
        ),
        (Edge("EK", "E", "K", None, ("m",)),),
        (("word", good),),
        (("m", "word"), ("p", "word")),
        ("word",),
    )
    source = frozenset({("E", None, "m")})
    valid = {
        check_values: {"EK": (("p", "m"),)},
        reaching_definitions: {"E": {"m": source}, "K": {"p": source}},
        trace_values: (0,),
    }
    # 静态入口只读名称。即使值 2 越过位值上限，也应当接受合法声明。
    initial = {"m": 0 if analyze is trace_values else 2}
    _declared(analyze, graph, valid[analyze], initial)
    error = (
        ("merge_type", "entry.m", bad, 0)
        if analyze is trace_values
        else ("merge_type", "types.word", "classical type", bad)
    )
    _declared(analyze, replace(graph, types=(("word", bad),)), error, initial)


def _other_types(analyze):
    """检查未选分支与未引用类型。常量错误仍先于声明错误。"""
    graph = _branch(params=(), args=(), types=(("q", "left"),), left=(("call", 7, (), 10, "q"),))
    graph = replace(graph, types=(*graph.types, ("left", "time(1)"), ("spare", "bit")))
    valid = {
        check_values: dict.fromkeys(("E0", "E1", "FJ", "HJ", "I0", "I1", "LJ"), ()),
        reaching_definitions: {key: {} for key in ("E", "F", "H", "I", "J", "L")},
        trace_values: (),
    }
    _declared(analyze, graph, valid[analyze])
    for key in ("left", "spare"):
        kinds = dict(graph.types)
        kinds[key] = "time(00)"
        broken = replace(graph, types=tuple(kinds.items()))
        _declared(analyze, broken, ("merge_type", f"types.{key}", "classical type", "time(00)"))
    first = replace(graph.blocks[0], operations=(("assign", "a", 3),))
    _declared(
        analyze,
        replace(
            graph,
            blocks=(first, *graph.blocks[1:]),
            types=(*graph.types[:-1], ("spare", "time(00)")),
        ),
        ("merge_type", _SITE + "[2]", "bit", 3),
    )


def _condition_graph(condition, labels):
    return ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("B", "C")),),
        (
            Block(
                "E", "root", (), (("measure", 0, "位"), ("assign", "aux", 1)), ("branch", condition)
            ),
            Block("B", "root", ("b",), (), ("return", ("b",))),
            Block("C", "root", ("c",), (), ("return", ("c",))),
        ),
        (Edge("right", "E", "C", labels[0], ("位",)), Edge("left", "E", "B", labels[1], ("位",))),
        (("t", "bit"),),
        (("位", "t"), ("aux", "t"), ("b", "t"), ("c", "t")),
        ("t",),
    )


def _diagnostic(probe, *args, **options):
    try:
        return probe(*args, **options)
    except GraphError as exc:
        return exc.code, exc.location, exc.expected, exc.actual


def _compare_condition(probe, condition, labels):
    graph = _condition_graph(condition, labels)
    original = graph_codec.dump_graph(graph)
    assert graph_codec.semantic_id(graph) == graph_codec.semantic_id(_condition_graph("位", (1, 0)))
    assert tuple(edge.label for edge in graph.edges) == labels
    assert tuple(block.parameters for block in graph.blocks) == ((), ("b",), ("c",))
    if probe is check_values:
        expected = {"right": (("c", "位"),), "left": (("b", "位"),)}
    elif probe is reaching_definitions:
        source = frozenset({("E", 0, "位")})
        expected = {"E": {}, "B": {"b": source}, "C": {"c": source}}
    else:
        expected = [
            (("E", None, (), 1, ()), ("B", "left", (0,), 1, (0,))),
            (("E", None, (), 1, ()), ("C", "right", (1,), 1, (1,))),
        ]
    actual = _diagnostic(probe, graph)
    assert graph_codec.dump_graph(graph) == original
    if isinstance(expected, dict):
        assert actual == expected
    else:
        assert repr(actual) == repr(expected)


def _walk_both(graph, **options):
    return [
        tuple(tuple(visit) for visit in trace_values(graph, (bit, 0), **options)) for bit in (0, 1)
    ]


def _check_condition_error(condition, error=None, **options):
    graph = _branch(start=(_MEASURE, ("assign", "q", 1)), params=(), args=(), **options)
    declarations = None
    initial = None
    if error and error[0] == "scope_escape":
        graph = replace(
            graph,
            regions=(graph.regions[0], Region("inner", "root", ("L",), ("LJ",))),
            blocks=tuple(replace(b, region="inner") if b.id == "L" else b for b in graph.blocks),
        )
        declarations = {name: "inner" if name == "p" else "root" for name, _ in graph.variables}
        initial = {"p": 0}
    invalid = replace(
        graph,
        blocks=(
            replace(graph.blocks[0], terminator=("branch", condition)),
            *graph.blocks[1:],
        ),
    )
    expected = error or ("undefined_value", _CONDITION, tuple(dict(graph.variables)), condition)
    for probe in (check_values, reaching_definitions, _walk_both):
        evaluate = partial(probe, declarations=declarations, entry_values=initial)
        evaluate(graph)
        actual = _diagnostic(evaluate, invalid)
        assert repr(actual) == repr(expected)


def _predicate_cases():
    for form, condition, labels in (
        ("direct", "位", (1, 0)),
        ("zero", ("eq", "位", 0), (0, 1)),
        ("one", ("eq", "位", 1), (1, 0)),
    ):
        for name, probe in (
            ("bind", check_values),
            ("defs", reaching_definitions),
            ("walk", _walk_both),
        ):
            yield pytest.param(
                partial(_compare_condition, probe, condition, labels),
                None,
                None,
                id=f"{name}-{form}",
            )
    cases = (
        ("op", ("ne", "a", 0)),
        ("short-cond", ("eq", "a")),
        ("long-cond", ("eq", "a", 0, 0)),
        ("empty-cond", ()),
        ("bad-key", ("eq", 4, 1)),
        ("bool-cond", ("eq", "a", True)),
        ("float-cond", ("eq", "a", 0.0)),
        ("high-cond", ("eq", "a", 2)),
        ("low-cond", ("eq", "a", -1)),
        ("other-cond", 0),
        (
            "absent-cond",
            ("eq", "z", 1),
            ("undefined_value", _CONDITION, ("a", "b", "d", "p", "q"), "z"),
        ),
        ("unwritten-cond", ("eq", "d", 1), ("undefined_value", _CONDITION, _DEFINED, "d")),
        ("hidden-cond", ("eq", "p", 1), ("scope_escape", _CONDITION, "inner", "root")),
        ("fixed-cond", ("eq", "q", 1), ("merge_type", _CONDITION, "bit", _WORD)),
    )
    for name, *data in cases:
        types = (("q", "w"),) if name == "fixed-cond" else ()
        yield pytest.param(partial(_check_condition_error, *data, types=types), None, None, id=name)


def _static_operand_cases():
    """对两个静态入口分别检查合法图与单项错误。"""

    def merge(kind, value):
        return ("merge_type", _SITE + "[2]", kind, value)

    def assign(value, kind="b", dest="a"):
        return _linear((("assign", dest, value),), result=dest, kind=kind)

    def compare(limit):
        return _linear((("below", "d", limit, "a"),), kind="w")

    def join(second):
        return _branch(
            start=(("assign", "a", 1), ("assign", "d", 0)),
            params=("q", second),
            args=("a", "d"),
        )

    def unused(value):
        return _branch(
            start=(("assign", "a", 1),), params=(), args=(), left=(("assign", "d", value),)
        )

    cases = (
        ("bit", assign(1), assign(2), {}, merge("bit", 2)),
        ("bool", assign(1), assign(True), {}, merge("bit", True)),
        ("low", assign(-32768, "w", "d"), assign(-32769, "w", "d"), {}, merge(_WORD, -32769)),
        ("high", compare(32767), compare(32768), {"d": 0}, merge(_WORD, 32768)),
        ("arm", unused(0), unused(2), {}, ("merge_type", "blocks.F.operations[0][2]", "bit", 2)),
        (
            "dup",
            join("p"),
            join("q"),
            {},
            ("merge_type", "blocks.J.parameters[1]", "unique parameter", "q"),
        ),
        (
            "order",
            assign(0),
            _linear((("assign", "d", 2),)),
            {},
            ("undefined_value", "blocks.E.results[0]", _DEFINED, "a"),
        ),
        ("entry", _ENTRY, None, {"a": 2}, None),
    )
    for prefix, analyze in (("bind", check_values), ("defs", reaching_definitions)):
        for name, *data in cases:
            yield pytest.param(
                partial(_static_operand, analyze, *data), None, None, id=f"{prefix}-{name}"
            )


def _static_operand(analyze, valid, invalid, initial, error):
    """检查原始边或原始定义点。静态入口只使用入口值的名称。"""

    def inspect(graph):
        try:
            result = analyze(graph, entry_values=initial)
        except GraphError as exc:
            return exc.code, exc.location, exc.expected, exc.actual
        if analyze is check_values:
            return result.get("FJ", ())
        return result["J" if graph.edges else "E"]

    expected = () if analyze is check_values else {}
    if valid is _ENTRY and analyze is reaching_definitions:
        expected = {"a": frozenset({("E", None, "a")})}
    if valid.blocks[-1].id == "J" and valid.blocks[-1].parameters:
        assert valid.edges[-1].args == ("a", "d")
        assert valid.blocks[-1].parameters == ("q", "p")
        expected = (
            (("q", "a"), ("p", "d"))
            if analyze is check_values
            else {"q": frozenset({("E", 0, "a")}), "p": frozenset({("E", 1, "d")})}
        )
    actual = inspect(valid)
    assert repr(actual) == repr(expected)
    if invalid is not None:
        actual = inspect(invalid)
        expected = error
        assert repr(actual) == repr(expected)


def _projection(graph, expected, paths):
    canonical = graph_codec.canonical_bytes(graph)
    reordered = replace(graph, blocks=graph.blocks[::-1], edges=graph.edges[::-1])
    for item in (graph, reordered):
        raw = graph_codec.dump_graph(item)
        for bits, route, result in paths:
            visits, _, error = _observe(item, bits)
            arrivals = tuple((v.block, v.incoming) for v in visits)
            assert arrivals == ((graph.entry, None), *[(e[-1], e) for e in route.split()])
            assert visits[-1].cursor == len(bits)
            if result is None:
                assert error == ("undefined_value", "m")
            else:
                assert error is None
                assert repr((visits[-1].parameters, visits[-1].results)) == repr(
                    ((result,), (result,))
                )
                if expected["J"]:
                    assert repr(visits[-2].parameters) == repr((result,))
        actual = reaching_definitions(item)
        assert actual == expected
        for parameters in actual.values():
            for sites in parameters.values():
                assert isinstance(sites, frozenset)
                assert all(type(index) is int for _, index, _ in sites)
        assert graph_codec.dump_graph(item) == raw
        assert graph_codec.canonical_bytes(item) == canonical


def _outgoing(*blocks, **edges):
    return ControlFlowGraph(
        blocks[0].id,
        (Region("root", None, (blocks[0].id,), ("K",)),),
        (*blocks, Block("K", "root", ("p",), (), ("return", ("p",)))),
        tuple(Edge(key, key[0], key[-1], *args) for key, args in edges.items()),
        (("b", "bit"),),
        (("m", "b"), ("a", "b"), ("p", "b")),
        ("b",),
    )


_READ_M = ("measure", 0, "m")
_CHOOSE = ("measure", 1, "a")
_PASS_THROUGH = Block("J", "root", (), (), ("jump",))


def _diamond(start, update, passed, side):
    initial = _READ_M if start == "m" else ("assign", "m", 1)
    branch = _READ_M if update == "m" else ("assign", "m", 0)
    names = ("m",) if passed else ()
    graph = _outgoing(
        Block("E", "root", (), (initial, _CHOOSE), ("branch", "a")),
        Block("X", "root", (), (branch,), ("jump",)),
        replace(_PASS_THROUGH, parameters=names),
        EJ=(0, names),
        EX=(1,),
        XJ=(None, names),
        JK=(None, ("m",)),
    )
    first = "1" if start == "m" else ""
    last = "0" if update == "m" else ""
    sites = {("E", 0, "m")}
    if side == 0:
        sites.add(("X", 0, "m"))
    _projection(
        graph,
        {"E": {}, "X": {}, "J": {"m": sites} if passed else {}, "K": {"p": sites}},
        [(first + "0", "EJ JK", 1), (first + "1" + last, "EX XJ JK", side)],
    )


def _project():
    graph = _outgoing(
        Block("E", "root", (), (_READ_M,), ("branch", "m")),
        Block("X", "root", (), (("X", 0), _READ_M), ("branch", "m")),
        _PASS_THROUGH,
        EJ=(0,),
        EX=(1,),
        XJ=(0,),
        XX=(1,),
        JK=(None, ("m",)),
    )
    paths = [("0", "EJ JK", 0)]
    paths.extend(("1" * n + "0", "EX " + "XX " * (n - 1) + "XJ JK", 0) for n in (1, 7, 17))
    _projection(
        graph, {"E": {}, "X": {}, "J": {}, "K": {"p": {("E", 0, "m"), ("X", 1, "m")}}}, paths
    )


def _reset():
    graph = _outgoing(
        Block("E", "root", (), (("assign", "m", 1), _CHOOSE), ("branch", "a")),
        Block("X", "root", (), (_READ_M, _CHOOSE), ("branch", "a")),
        _PASS_THROUGH,
        EJ=(0,),
        EX=(1,),
        XJ=(0,),
        XX=(1,),
        JK=(None, ("m",)),
    )
    _projection(
        graph,
        {"E": {}, "X": {}, "J": {}, "K": {"p": {("E", 0, "m"), ("X", 0, "m")}}},
        [("0", "EJ JK", 1), ("100", "EX XJ JK", 1), ("11100", "EX XX XJ JK", 0)],
    )


def _cover():
    graph = _outgoing(
        Block("E", "root", (), (_READ_M, _CHOOSE), ("branch", "a")),
        Block("X", "root", (), (_READ_M, _READ_M, ("assign", "m", 1)), ("jump",)),
        _PASS_THROUGH,
        EJ=(0,),
        EX=(1,),
        XJ=(None,),
        JK=(None, ("m",)),
    )
    _projection(
        graph,
        {"E": {}, "X": {}, "J": {}, "K": {"p": {("E", 0, "m"), ("X", 1, "m")}}},
        [("10", "EJ JK", 1), ("1110", "EX XJ JK", 0)],
    )


def _both():
    graph = _outgoing(
        Block("E", "root", (), (_READ_M, _CHOOSE), ("branch", "a")),
        Block("X", "root", (), (_READ_M,), ("jump",)),
        Block("Y", "root", (), (_READ_M,), ("jump",)),
        _PASS_THROUGH,
        EY=(0,),
        EX=(1,),
        XJ=(None,),
        YJ=(None,),
        JK=(None, ("m",)),
    )
    _projection(
        graph,
        {"E": {}, "X": {}, "Y": {}, "J": {}, "K": {"p": {("X", 0, "m"), ("Y", 0, "m")}}},
        [("001", "EY YJ JK", 1), ("110", "EX XJ JK", 0)],
    )


def _bound():
    graph = _outgoing(
        Block("E", "root", (), (_READ_M,), ("jump",)),
        Block("P", "root", ("m",), (_CHOOSE,), ("branch", "a")),
        Block("X", "root", (), (_READ_M,), ("jump",)),
        _PASS_THROUGH,
        EP=(None, ("m",)),
        PJ=(0,),
        PX=(1,),
        XJ=(None,),
        JK=(None, ("m",)),
    )
    _projection(
        graph,
        {"E": {}, "P": {"m": {("E", 0, "m")}}, "X": {}, "J": {}, "K": {"p": {("E", 0, "m")}}},
        [("10", "EP PJ JK", 1), ("110", "EP PX XJ JK", 1)],
    )


def _back():
    graph = _outgoing(
        Block("E", "root", (), (_READ_M,), ("jump",)),
        Block("J", "root", (), (_CHOOSE,), ("branch", "a")),
        Block("X", "root", (), (_READ_M,), ("jump",)),
        EJ=(None,),
        JX=(1,),
        XJ=(None,),
        JK=(0, ("m",)),
    )
    _projection(
        graph,
        {"E": {}, "X": {}, "J": {}, "K": {"p": {("E", 0, "m")}}},
        [("10", "EJ JK", 1), ("1100", "EJ JX XJ", None)],
    )


@pytest.mark.parametrize(
    ("valid", "invalid", "diagnostic"),
    [
        pytest.param(partial(_diamond, "m", "m", False, 0), None, None, id="mm"),
        pytest.param(partial(_diamond, "m", "a", False, 1), None, None, id="ma"),
        pytest.param(partial(_diamond, "a", "m", False, 1), None, None, id="am"),
        pytest.param(partial(_diamond, "a", "a", False, 1), None, None, id="aa"),
        pytest.param(partial(_diamond, "m", "m", True, 0), None, None, id="pass-mm"),
        pytest.param(partial(_diamond, "m", "a", True, 0), None, None, id="pass-ma"),
        pytest.param(partial(_diamond, "a", "m", True, 0), None, None, id="pass-am"),
        pytest.param(partial(_diamond, "a", "a", True, 0), None, None, id="pass-aa"),
        pytest.param(_project, None, None, id="project"),
        pytest.param(_reset, None, None, id="reset"),
        pytest.param(_cover, None, None, id="cover"),
        pytest.param(_both, None, None, id="both"),
        pytest.param(_bound, None, None, id="bound"),
        pytest.param(_back, None, None, id="back"),
        *_predicate_cases(),
        *_static_operand_cases(),
        *_declaration_cases(),
        pytest.param(_swap, None, None, id="swap"),
        pytest.param(_nested, None, None, id="nested"),
        pytest.param(_flat, None, None, id="flat"),
        pytest.param(_rounds, None, None, id="rounds"),
        pytest.param(_compound, None, None, id="compound"),
        pytest.param(_codes, None, None, id="codes"),
        pytest.param(
            _linear((("assign", "d", 0), ("increment", "d", "d"), _MEASURE), kind="w"),
            _linear((("increment", "d", "d"), _MEASURE), kind="w"),
            ("undefined_value", _SITE + "[1]", _DEFINED, "d"),
            id="increment",
        ),
        pytest.param(
            _linear((("assign", "d", 0), ("below", "d", "d", "a")), kind="w"),
            _linear((("assign", "d", 0), ("below", "d", "a", "a")), kind="w"),
            ("undefined_value", "blocks.E.operations[1][2]", _DEFINED, "a"),
            id="below",
        ),
        pytest.param(
            _linear((_MEASURE, ("measure", 0, "d"), ("call", 129, ("a", "d"), 2000, "a"))),
            _linear((_MEASURE, ("call", 129, ("a", "d"), 2000, "a"))),
            ("undefined_value", "blocks.E.operations[1][2][1]", _DEFINED, "d"),
            id="call",
        ),
        pytest.param(
            _JOIN,
            _branch(start=(_MEASURE, _COPY), params=("u",)),
            ("undefined_value", "blocks.J.parameters[0]", ("a", "b", "d", "p", "q"), "u"),
            id="parameter",
        ),
        pytest.param(
            _JOIN,
            _branch(start=(_COPY, _MEASURE)),
            ("undefined_value", _SITE + "[2]", _DEFINED, "a"),
            id="order",
        ),
        pytest.param(
            _branch(params=(), args=()),
            _branch(start=(), params=(), args=()),
            ("undefined_value", _CONDITION, _DEFINED, "a"),
            id="unwritten",
        ),
        pytest.param(
            replace(_DIRECT, blocks=(_JOIN.blocks[0], *_DIRECT.blocks[1:])),
            _DIRECT,
            ("undefined_value", "blocks.J.operations[0][2]", _DEFINED, "d"),
            id="dominance",
        ),
        pytest.param(
            _scope(),
            _scope(direct=True),
            ("scope_escape", "blocks.J.results[0]", "inner", "root"),
            id="escape",
        ),
        pytest.param((_scope(), _PARENT), None, None, id="ancestor"),
        pytest.param(_scope(), None, None, id="exit"),
        pytest.param(
            _branch(start=(("assign", "a", 1),), params=(), args=()),
            _branch(start=(("assign", "a", 1),), params=(), args=(), types=(("a", "w"),)),
            ("merge_type", _CONDITION, "bit", _WORD),
            id="condition",
        ),
        pytest.param(_PAIR, _last(_PAIR, "d"), ("merge_type", "edges.HJ.args", 2, 1), id="short"),
        pytest.param(
            _JOIN, _last(_JOIN, "d", "a"), ("merge_type", "edges.HJ.args", 1, 2), id="long"
        ),
        pytest.param(
            _WIDE,
            _last(_WIDE, "q"),
            ("merge_type", "edges.HJ.args[0]", "bit", _WORD),
            id="unselected",
        ),
        pytest.param(
            _SCALE,
            replace(_SCALE, variables=tuple({**dict(_SCALE.variables), "d": "three"}.items())),
            ("merge_type", "edges.FJ.args[0]", _TWO, _THREE),
            id="fraction",
        ),
        pytest.param((_scope(direct=True), _PARENT), None, None, id="parent"),
        pytest.param(
            _scope(),
            (_scope(), {"a": "root", "p": "root"}),
            ("scope_escape", "declarations.d", ("root", "inner"), None),
            id="missing",
        ),
        pytest.param(
            _scope(),
            (_scope(), {**_LOCAL, "u": "root"}),
            ("undefined_value", "declarations.u", ("a", "d", "p"), "u"),
            id="extra",
        ),
        pytest.param(
            _scope(),
            (_scope(), {**_LOCAL, "d": "other"}),
            ("scope_escape", "declarations.d", ("root", "inner"), "other"),
            id="unknown-region",
        ),
        pytest.param(
            _scope(),
            (_scope(), None),
            ("scope_escape", "declarations.a", ("root", "inner"), None),
            id="absent",
        ),
        pytest.param(
            _scope(),
            _scope(write=True),
            ("scope_escape", "blocks.J.operations[0][1]", "inner", "root"),
            id="write",
        ),
        pytest.param(
            (_ENTRY, None, {"a": 0}),
            _ENTRY,
            ("undefined_value", "blocks.E.parameters[0]", "entry value", "a"),
            id="initial",
        ),
        pytest.param(
            (_ENTRY, None, {"a": 0}),
            (_ENTRY, None, {"a": 0, "u": 1}),
            ("undefined_value", "entry.u", ("a", "d"), "u"),
            id="extra-entry",
        ),
        pytest.param(
            _JOIN,
            _last(_JOIN, "q"),
            ("undefined_value", "edges.HJ.args[0]", _DEFINED, "q"),
            id="edge",
        ),
        pytest.param(
            _linear((_MEASURE,)),
            _linear(),
            ("undefined_value", "blocks.E.results[0]", _DEFINED, "a"),
            id="result",
        ),
        pytest.param(
            _JOIN,
            _branch(start=(_MEASURE, _COPY), condition="u"),
            ("undefined_value", _CONDITION, ("a", "b", "d", "p", "q"), "u"),
            id="undeclared",
        ),
        pytest.param(
            _linear((("measure", 1, "d"),), result="d"),
            _linear((("measure", 1, "d"),), result="d", kind="w"),
            ("merge_type", _SITE + "[2]", "bit", _WORD),
            id="measurement",
        ),
        pytest.param(
            _linear((_MEASURE, _COPY)),
            _linear((_MEASURE, _COPY), kind="w"),
            ("merge_type", "blocks.E.operations[1][2]", _WORD, "bit"),
            id="assignment",
        ),
        pytest.param(
            _SECOND,
            _last(_SECOND, "d", "q"),
            ("merge_type", "edges.HJ.args[1]", "bit", _WORD),
            id="second",
        ),
        pytest.param(
            _branch(start=(_MEASURE, _COPY), types=(("p", "alias"),)), None, None, id="alias"
        ),
        pytest.param(
            _JOIN,
            _branch(start=(_MEASURE, _COPY), types=(("d", "other"),)),
            ("merge_type", "variables.d", tuple(dict(_TYPES)), "other"),
            id="unknown-type",
        ),
        pytest.param(
            _loop(),
            None,
            {
                "E": {
                    "round": {("E", None, "round"), ("C", 0, "next_round")},
                    "bit_snapshot": {("E", None, "bit_snapshot"), ("E", 0, "m")},
                },
                "C": {},
                "J": {},
            },
            id="loop",
        ),
        pytest.param(
            _forward(),
            None,
            {
                "E": {},
                "J": {},
                "A": {"p": _BOTH, "q": _BOTH},
                "B": {"u": _BOTH, "v": _BOTH},
                "C": {"s": _BOTH, "t": _BOTH},
            },
            id="forward",
        ),
        pytest.param(
            _dual(),
            None,
            {
                "E": {},
                "J": {},
                "A": {"p": {("E", 0, "e"), ("B", 1, "b")}},
                "B": {"q": {("E", 0, "e"), ("A", 1, "a")}},
            },
            id="dual",
        ),
    ],
)
def test_values_01(valid, invalid, diagnostic):
    """检查静态定义、实际路径与首个错误的诊断。"""

    if callable(valid):
        valid()
        return

    def run(data):
        graph, declarations, *entries = (
            data if isinstance(data, tuple) else (data, _LOCAL if len(data.regions) > 1 else None)
        )
        return check_values(
            graph, declarations=declarations, entry_values=entries[0] if entries else {}
        )

    graph = valid[0] if isinstance(valid, tuple) else valid
    initial = hash(graph)
    bindings = run(valid)
    assert hash(graph) == initial
    if isinstance(diagnostic, dict):
        _check_definitions(valid, diagnostic)
    if invalid is None and valid == _scope():
        assert bindings.get("CJ") == (("p", "d"),)
    if invalid is not None:
        with pytest.raises(GraphError) as caught:
            run(invalid)
        error = caught.value
        assert (error.code, error.location, error.expected, error.actual) == diagnostic


def _result(method, *args, **kwargs):
    try:
        return method(*args, **kwargs)
    except GraphError as error:
        return error.code, error.location


def _identity():
    slots = MeasurementSlots()
    other = MeasurementSlots()
    origin = dict(acquisition="采集乙", path=(), visit=0)
    first = slots.write(0, 1, valid_time=9, **origin)
    separate = slots.write(4, 1, valid_time=13, **origin)
    unknown = _result(other.read, first, at_ns=10, **origin)
    other.write(0, 0, valid_time=9, **origin)
    foreign = _result(other.read, first, at_ns=10, **origin)
    second = slots.write(0, 0, valid_time=15, **origin)
    expired = _result(slots.read, first, at_ns=16, **origin)
    third = slots.write(0, 0, valid_time=21, **origin)
    actual = [
        tuple(first),
        tuple(separate),
        tuple(second),
        tuple(third),
        unknown,
        foreign,
        expired,
        _result(slots.read, second, at_ns=17, **origin),
        _result(slots.read, third, at_ns=22, **origin),
        _result(slots.read, separate, at_ns=22, **origin),
    ]
    stale = ("stale_result", "slots[0]")
    expected = [
        (0, "采集乙", (), 0, 1, 9),
        (4, "采集乙", (), 0, 1, 13),
        (0, "采集乙", (), 0, 2, 15),
        (0, "采集乙", (), 0, 3, 21),
        ("undefined_value", "slots[0]"),
        stale,
        stale,
        stale,
        0,
        1,
    ]
    return actual, expected


def _context():
    slots = MeasurementSlots()
    origin = dict(acquisition="采集甲", path=("Z", "A", "J"), visit=8)
    handle = slots.write(6, 1, valid_time=19, **origin)
    changes = [{}, {"acquisition": "采集乙"}, {"path": ("Z", "B", "J")}, {"visit": 7}]
    actual = [_result(slots.read, handle, at_ns=20, **(origin | change)) for change in changes]
    return [tuple(handle), *actual], [(6, "采集甲", ("Z", "A", "J"), 8, 1, 19), 1] + [
        ("stale_result", "slots[6]")
    ] * 3


def _ready():
    slots = MeasurementSlots()
    origin = dict(acquisition="测量", path=("X",), visit=1)
    actual = []
    for valid_time in (19, 2**53 + 1):
        handle = slots.write(3, 1, valid_time=valid_time, **origin)
        for instant in (valid_time - 1, valid_time, valid_time + 1):
            try:
                value = slots.read(handle, at_ns=instant, **origin)
            except GraphError as error:
                value = (error.code, error.location, error.expected, error.actual)
            actual.append(value)
    return actual, [
        ("result_not_ready", "slots[3]", 19, 18),
        1,
        1,
        ("result_not_ready", "slots[3]", 9007199254740993, 9007199254740992),
        1,
        1,
    ]


def _inputs():
    slots = MeasurementSlots()
    origin = dict(acquisition="m", path=("Z", "A"), visit=1)
    handle = slots.write(5, 1, valid_time=0, **origin)
    valid = dict(slot=5, bit=1, valid_time=0, **origin)
    changes = [
        {"slot": True},
        {"visit": -1},
        {"slot": -1},
        {"valid_time": 1.2},
        {"bit": 2},
        {"acquisition": 3},
        {"path": ["Z"]},
        {"path": ("Z", 1)},
    ]
    actual = [_result(slots.write, **(valid | change)) for change in changes]
    actual += [
        _result(slots.read, handle, at_ns=float("nan"), **origin),
        _result(slots.read, handle, at_ns=0, **(origin | {"visit": True})),
        _result(slots.read, handle._asdict(), at_ns=0, **origin),
        _result(slots.read, handle, at_ns=0, **origin),
    ]
    return actual, [
        ("invalid_shape", "slot"),
        ("invalid_shape", "visit"),
        ("invalid_shape", "slot"),
        ("invalid_shape", "valid_time"),
        ("merge_type", "bit"),
        ("invalid_shape", "acquisition"),
        ("invalid_shape", "path"),
        ("invalid_shape", "path"),
        ("invalid_shape", "at_ns"),
        ("invalid_shape", "visit"),
        ("invalid_shape", "handle"),
        1,
    ]


class _ObservedSlots(MeasurementSlots):
    def __init__(self):
        super().__init__()
        self.writes = []

    def write(self, slot, bit, **origin):
        handle = super().write(slot, bit, **origin)
        self.writes.append((bit, handle))
        return handle


def _observe(graph, bits, initial=None, regions=None, limit=64):
    raw = graph_codec.dump_graph(graph)
    slots = _ObservedSlots()
    stream = trace_values(
        graph, map(int, bits), entry_values=initial, declarations=regions, slots=slots
    )
    visits = []
    error = None
    try:
        visits.extend(islice(stream, limit))
    except GraphError as exc:
        error = exc.code, exc.location
    assert graph_codec.dump_graph(graph) == raw
    return visits, slots, error


def _return(graph, bits, initial=None):
    visits, _, error = _observe(graph, bits, initial)
    return error if error else visits[-1].results


def _copy_bit():
    rewrite = ("measure", 1, "d")
    copied = _linear((_MEASURE, _COPY, _MEASURE), result="d")
    stale = _linear((_MEASURE, rewrite))
    assert _MEASURE[1] == rewrite[1] and _MEASURE[2] != rewrite[2]
    return [_return(copied, "10"), _return(stale, "10")], [(1,), ("stale_result", "slots[1]")]


def _shadow():
    written = _linear((_MEASURE, ("assign", "a", 0)))
    measured = _linear((_MEASURE,))
    graph = ControlFlowGraph(
        "F",
        (Region("r", None, ("F",), ("K",)),),
        (
            Block("F", "r", (), (_MEASURE, ("measure", 2, "d")), ("jump",)),
            Block("K", "r", ("a",), (("measure", 2, "d"),), ("return", ("a",))),
        ),
        (Edge("FK", "F", "K", None, ("d",)),),
        _TYPES,
        written.variables,
        ("b",),
    )
    assert graph.edges[0].args == ("d",) and graph.blocks[1].parameters == ("a",)
    return [
        _return(written, "1"),
        _return(graph, "010"),
        _return(measured, "0", {"a": 1}),
        _return(_linear((_MEASURE, ("measure", 1, "d"), ("assign", "a", "a"))), "10"),
    ], [(0,), (1,), (0,), ("stale_result", "slots[1]")]


def _local():
    graph, _, initial = _loop()
    e, c, j = graph.blocks
    assert "m" not in e.parameters and graph.edges[-1].target == "E"
    actual = []
    for op in (("assign", "m", 0), ("measure", 2, "m")):
        start = replace(e, operations=(("assign", "bit_snapshot", "m"), op))
        test = replace(graph, blocks=(start, c, j))
        visits, _, error = _observe(test, "01", initial | {"m": 1})
        actual.append(("".join(v.block for v in visits), error))
    return actual, [("EC", ("undefined_value", "m"))] * 2


def _history():
    graph, _, initial = _loop()
    assert graph.edges[-1].args == ("next_round", "m")
    visits, slots, error = _observe(graph, "001", initial)
    observed = []
    for bit, h in slots.writes:
        value = _result(
            slots.read, h, acquisition=h.acquisition, path=h.path, visit=h.visit, at_ns=0
        )
        observed.append((bit, h.visit, h.path, h.generation, value))
    expired = ("stale_result", "slots[0]")
    return (error, [v.parameters for v in visits if v.block == "E"], observed), (
        None,
        [(0, 1), (1, 0), (2, 0)],
        [
            (0, 0, (), 1, expired),
            (0, 2, ("E0", "C1"), 2, expired),
            (1, 4, ("E0", "C1", "E0", "C1"), 3, 1),
        ],
    )


def _while():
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


def _walk(data, cases):
    graph, regions, initial = data
    actual, expected = [], []
    for bits, path in cases:
        assert path.startswith("E") and len(bits) == len(path.rstrip("J"))
        visits, slots, error = _observe(graph, bits, initial, regions, len(path) + 1)
        actual.append(
            (
                error,
                [(v.block, v.incoming, v.results) for v in visits],
                [(bit, tuple(h)) for bit, h in slots.writes],
            )
        )
        incoming = [None]
        writes = []
        for i, (key, bit) in enumerate(zip(path, bits, strict=False)):
            is_entry = key == "E"
            index = 0 if is_entry else 1
            slot = int(is_entry and regions is not None)
            generation = i + 1 if regions is None or is_entry else i
            writes.append(
                (
                    int(bit),
                    (
                        slot,
                        f"blocks.{key}.operations[{index}]",
                        tuple(incoming[1:]),
                        i,
                        generation,
                        0,
                    ),
                )
            )
            incoming.append(key + ("J" if regions and bit == "0" and not is_entry else bit))
        expected.append(
            (
                None,
                [
                    (k, incoming[i], (0,) if k == "J" and not regions else ())
                    for i, k in enumerate(path)
                ],
                writes,
            )
        )
    return actual, expected


def _prefix():
    graph = _while()
    assert graph.cyclic_components() == {frozenset({"X"})}
    actual, expected = [], []
    for count in (8, 17):
        visits, slots, error = _observe(graph, "1" * (count + 2), limit=count + 1)
        actual.append(
            (error, [(v.block, v.incoming) for v in visits], [h.visit for _, h in slots.writes])
        )
        expected.append(
            (None, [("E", None), ("X", "E1")] + [("X", "X1")] * (count - 1), list(range(count + 1)))
        )
    return actual, expected


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(_identity, id="identity"),
        pytest.param(_context, id="context"),
        pytest.param(_ready, id="ready"),
        pytest.param(_inputs, id="inputs"),
        pytest.param(_copy_bit, id="copy"),
        pytest.param(_shadow, id="shadow"),
        pytest.param(_local, id="local"),
        pytest.param(_history, id="rounds"),
        pytest.param(
            lambda: _walk((_while(), None, None), [("0", "EJ"), ("10", "EXJ")]), id="entry"
        ),
        pytest.param(lambda: _walk((_while(), None, None), [("110", "EXXJ")]), id="equal"),
        pytest.param(
            lambda: _walk((_while(), None, None), [("11111110", "EXXXXXXXJ")]), id="seven"
        ),
        pytest.param(
            lambda: _walk((_while(), None, None), [("1" * 17 + "0", "E" + "X" * 17 + "J")]),
            id="long",
        ),
        pytest.param(_prefix, id="prefix"),
        pytest.param(
            lambda: _walk(
                _dual(), [("00", "EAJ"), ("10", "EBJ"), ("0110", "EABAJ"), ("1110", "EBABJ")]
            ),
            id="dual",
        ),
        pytest.param(
            lambda: _walk(_dual(), [("1" * 19 + "0", "E" + "BA" * 9 + "BJ")]), id="alternate"
        ),
    ],
)
def test_values_02(case):
    """检查槽写入、句柄来源与有效时刻。"""
    actual, expected = case()
    assert repr(actual) == repr(expected)


_BIT = BitType()
_SIGNED = FixedType(16, 12)
_DECODER = FunctionSpec(129, "rev7", (1, 0), _BIT, 2000)
_CALL = ("ExternCall", 129, ("z", "a"), 2000, "r")
_LOCATION = "blocks.E.operations[2]"


def _bind(*calls, functions=None, sites=None, measurements=None, target_type="b", **options):
    """构造两个有序测量和指定的静态调用。"""
    ops = (("measure", 0, "a"), ("measure", 1, "z"), *calls)
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("E",)),),
        (Block("E", "root", (), ops, ("return", ())),),
        (),
        (("b", "bit"), ("w", "fixed(16,12,signed)")),
        (("z", "b"), ("a", "b"), ("r", target_type), ("s", "w")),
    )
    assert graph.blocks[0].operations == ops and _DECODER.measurement_order == (1, 0)
    options.setdefault("version", "rev7")
    try:
        bound = bind_calls(
            graph,
            {129: _DECODER} if functions is None else functions,
            sites={("E", 2): "K"} if sites is None else sites,
            measurements={"a": 0, "z": 1} if measurements is None else measurements,
            **options,
        )
    except GraphError as exc:
        return exc.code, exc.location
    return [(b.position, b.key, b.call, b.function) for b in bound]


def _binding():
    word = FunctionSpec(131, "rev7", (0,), _SIGNED, 0)
    other = ("call", "译码", ("a",), 0, "s")
    sites = {("E", 3): "K2", ("E", 2): "K"}
    assert _CALL[2] == ("z", "a") and _CALL[3:] == (2000, "r")
    assert _DECODER.function_id != word.function_id and _DECODER.result_type != word.result_type
    actual = _bind(_CALL, other, functions={129: _DECODER, "译码": word}, sites=sites)
    return actual, [
        (("E", 2), "K", ExternCall(129, ("z", "a"), "r", 2000), _DECODER),
        (("E", 3), "K2", ExternCall(131, ("a",), "s", 0), word),
    ]


def _table():
    class Other(FunctionSpec):
        pass

    def unused(**fields):
        return _bind(functions={129: _DECODER._replace(**fields)}, sites={})

    assert _DECODER.version == "rev7" and _DECODER.latency_bound_ns == 2000
    return [
        _bind(_CALL, schema="qaiji.call/2"),
        unused(version="rev6"),
        _bind(_CALL, functions={}),
        _bind(functions={129: tuple(_DECODER)}, sites={}),
        _bind(_CALL, version="", functions={129: _DECODER._replace(version="")}),
        _bind(functions={129: Other(*_DECODER)}, sites={}),
        unused(latency_bound_ns=-1),
        unused(latency_bound_ns=True),
        _bind(("call", 129.0, *_CALL[2:])),
        _bind(_CALL, functions={129.0: _DECODER}),
        _bind(version=7, functions={129: _DECODER._replace(version=7)}, sites={}),
    ], [
        ("extern_argument", name)
        for name in (
            "schema",
            "functions[129].version",
            _LOCATION + "[1]",
            "functions[129]",
            "version",
            "functions[129]",
            "functions[129].latency_bound_ns",
            "functions[129].latency_bound_ns",
            _LOCATION + "[1]",
            "functions[129.0]",
            "version",
        )
    ]


def _args():
    def edit(args=("z", "a"), bound=2000, target="r", **opts):
        return _bind(("ExternCall", 129, args, bound, target), **opts)

    assert _CALL == ("ExternCall", 129, ("z", "a"), 2000, "r")
    return [
        edit(("a", "z")),
        edit("za"),
        edit(("z", "s"), measurements={"z": 1, "s": 0}),
        edit(measurements={"z": 1}),
        edit(measurements={"z": 1, "a": False}),
        edit(("z",)),
        edit(("z", "a", "z")),
        edit(target="s"),
        edit(bound=1000),
        edit(bound=2000.0),
        _bind((*_CALL, "extra")),
        edit(("z", 0), measurements={"z": 1, 0: 0}),
        edit(target_type="missing"),
        edit(target=0),
    ], [
        ("extern_argument", _LOCATION + name)
        for name in (
            "[2]",
            "[2]",
            "[2][1]",
            "[2][1]",
            "[2][1]",
            "[2]",
            "[2]",
            "[4]",
            "[3]",
            "[3]",
            "",
            "[2][1]",
            "[4]",
            "[4]",
        )
    ]


def _ids():
    def unused(number=129, order=(1, 0)):
        return _bind(
            functions={"f": _DECODER._replace(function_id=number, measurement_order=order)},
            sites={},
        )

    return [
        unused(128, (0, 13)),
        unused(254),
        unused(127),
        unused(255),
        unused(129.0),
        _bind(functions={130: _DECODER}, sites={}),
        _bind(functions={129: _DECODER, "f": _DECODER}, sites={}),
        unused(order=(1, 14)),
        unused(order=(-1, 0)),
        unused(order=(True, 0)),
        unused(order=[1, 0]),
        unused(order=(1.0, 0)),
    ], [[], []] + [
        ("extern_argument", "functions[" + key + "]" + field)
        for key, field in [
            ("'f'", ".function_id"),
            ("'f'", ".function_id"),
            ("'f'", ".function_id"),
            ("130", ".function_id"),
            ("'f'", ".function_id"),
            ("'f'", ".measurement_order[1]"),
            ("'f'", ".measurement_order[0]"),
            ("'f'", ".measurement_order[0]"),
            ("'f'", ".measurement_order"),
            ("'f'", ".measurement_order[0]"),
        ]
    ]


def _sites():
    repeated = {("E", 2): "K", ("E", 3): "K"}
    assert len(repeated) == 2 and len(set(repeated.values())) == 1
    return [
        _bind(_CALL, _CALL, sites={("E", 2): "K", ("E", 3): "Q"}),
        _bind(_CALL, sites={("E", 2): ""}),
        _bind(_CALL, _CALL, sites=repeated),
        _bind(_CALL, sites={}),
        _bind(_CALL, sites=repeated),
        _bind(_CALL, sites={("E", 2): 3}),
        _bind(_CALL, sites={("E", 2.0): "K"}),
        _bind(_CALL, sites={("E",): "K"}),
        _bind(_CALL, sites={2: "K"}),
    ], [
        [
            (("E", n), key, ExternCall(129, ("z", "a"), "r", 2000), _DECODER)
            for n, key in ((2, "K"), (3, "Q"))
        ],
        ("extern_argument", _LOCATION),
    ] + [
        ("extern_argument", pos)
        for pos in (
            "blocks.E.operations[3]",
            _LOCATION,
            "sites",
            _LOCATION,
            "sites",
            "sites",
            "sites",
        )
    ]


def _call_result(kind, value):
    try:
        return check_result(kind, value)
    except GraphError as exc:
        return exc.code


def _bits():
    return [_call_result(_BIT, v) for v in (0, 1, 2, -1, False)], [0, 1] + ["result_range"] * 3


def _words():
    assert FixedType(33, 33).width == 33
    return [
        _call_result(FixedType(32, 31), 2147483647),
        _call_result(FixedType(1, 0), -1),
        _call_result(FixedType(16, 15), 1),
        _bind(functions={129: _DECODER._replace(result_type=FixedType(33, 0))}, sites={}),
        _call_result(FixedType(33, 0), 0),
        _call_result(FixedType(16, 16), 0),
        _call_result(FixedType(16, 0, False), 0),
        _call_result(TimeType(16), 0),
        *[_call_result(_SIGNED, v) for v in (-32768, 32767, -32769, 32768, 1.0)],
    ], [2147483647, -1, 1, ("result_range", "functions[129].result_type")] + [
        "result_range"
    ] * 4 + [-32768, 32767] + ["result_range"] * 3


class _RequestSlots(MeasurementSlots):
    def __init__(self):
        super().__init__()
        self.reads = []

    def read(self, handle, **kwargs):
        self.reads.append((handle.slot, kwargs["at_ns"]))
        return super().read(handle, **kwargs)


def _request_inputs(order=(1, 0)):
    slots = _RequestSlots()
    inputs = CallMeasurements(slots)
    values = {
        name: inputs.measure(
            name, slot, bit, acquisition=name, path=("X",), visit=5, valid_time=ready
        )
        for name, slot, bit, ready in (("a", order[1], 0, 19), ("z", order[0], 1, 11))
    }
    assert tuple(values) == ("a", "z") and _CALL[2] == ("z", "a")
    return slots, inputs, values


def _invoke_id(inputs, values, at=20, bound=None):
    if bound is None:
        bound = BoundCall(*_bind(_CALL)[0])
    try:
        return inputs.request(bound, values, at_ns=at)
    except GraphError as exc:
        return exc.code, exc.location


def _literal_argument():
    _, inputs, values = _request_inputs()
    return _invoke_id(inputs, dict(values, z=1)), ("extern_argument", "K.args[0]")


def _assigned_argument():
    slots, inputs, values = _request_inputs()
    copied = slots.read(values["a"], acquisition="a", path=("X",), visit=5, at_ns=20)
    assert type(copied) is int and copied == 0
    return _invoke_id(inputs, dict(values, a=copied)), ("extern_argument", "K.args[1]")


def _foreign_arguments():
    _, inputs, values = _request_inputs()
    _, _, other = _request_inputs()
    assert values["z"] == other["z"] and values["z"] is not other["z"]
    swapped = {"a": values["z"], "z": values["a"]}
    return [
        _invoke_id(inputs, dict(values, z=other["z"])),
        _invoke_id(inputs, swapped),
        _invoke_id(inputs, {"z": values["z"]}),
    ], [("extern_argument", "K.args[0]")] * 2 + [("extern_argument", "K.args[1]")]


def _previous_round():
    slots, inputs, values = _request_inputs()
    inputs.next_round()
    result = [_invoke_id(inputs, values)]
    values["z"] = inputs.measure("z", 1, 0, acquisition="m", path=("Y",), visit=6, valid_time=20)
    assert slots.read(values["a"], acquisition="a", path=("X",), visit=5, at_ns=20) == 0
    result.append(_invoke_id(inputs, values))
    return result, [("extern_argument", "K.args[0]"), ("extern_argument", "K.args[1]")]


def _expired_argument():
    _, inputs, values = _request_inputs()
    later = inputs.measure("m", 0, 1, acquisition="n", path=("X",), visit=6, valid_time=20)
    assert later.slot == values["a"].slot and later.generation == 2
    return _invoke_id(inputs, values), ("stale_result", "slots[0]")


def _argument_order():
    result = []
    for order in ((0, 1), (1, 2)):
        _, inputs, values = _request_inputs(order)
        assert order != _DECODER.measurement_order
        result.append(_invoke_id(inputs, values))
    return result, [("extern_argument", "K.args[0]"), ("extern_argument", "K.args[1]")]


def _argument_time():
    _, inputs, values = _request_inputs()
    assert (values["z"].valid_time, values["a"].valid_time) == (11, 19)
    return [_invoke_id(inputs, values, t) for t in (18, 19, 20)], [
        ("result_not_ready", "slots[0]"),
        129,
        129,
    ]


def _payload():
    slots, inputs, values = _request_inputs()
    ids = [_invoke_id(inputs, values, 88)]
    values["a"] = inputs.measure("a", 0, 1, acquisition="a", path=("X",), visit=9, valid_time=88)
    ids.append(_invoke_id(inputs, values, 88))
    word = FunctionSpec(131, "rev7", (13,), _SIGNED, 0)
    site = _bind(("call", 131, ("a",), 0, "s"), functions={131: word}, measurements={"a": 13})
    assert site[0][2] == ExternCall(131, ("a",), "s", 0)
    inputs.next_round()
    for bit in (0, 1):
        handle = inputs.measure(
            "a", 13, bit, acquisition="乙", path=("L", "J"), visit=41, valid_time=7
        )
        ids.append(_invoke_id(inputs, {"a": handle}, 8, BoundCall(*site[0])))
    value = slots.read(
        handle, acquisition=handle.acquisition, path=handle.path, visit=handle.visit, at_ns=8
    )
    return (ids, slots.reads, tuple(handle), value), (
        [129, 129, 131, 131],
        [(1, 88), (0, 88)] * 2 + [(13, 8)] * 3,
        (13, "乙", ("L", "J"), 41, 2, 7),
        1,
    )


def _call_loop(limit):
    operation = ("ExternCall", 129, ("m",), 2000, "r")
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("J",)),),
        (
            Block("E", "root", ("i",), (("measure", 0, "m"), operation), ("branch", "r")),
            Block("X", "root", (), (("X", 0),), ("jump",)),
            Block(
                "N",
                "root",
                (),
                (("increment", "i", "j"), ("below", "j", limit, "more")),
                ("branch", "more"),
            ),
            Block("J", "root", (), (), ("return", ())),
        ),
        (
            Edge("E0", "E", "N", 0),
            Edge("E1", "E", "X", 1),
            Edge("XN", "X", "N", None),
            Edge("N0", "N", "J", 0),
            Edge("N1", "N", "E", 1, ("j",)),
        ),
        _TYPES,
        (("m", "b"), ("r", "b"), ("i", "w"), ("j", "w"), ("more", "b")),
    )
    assert graph.blocks[2].operations[1][2] == limit
    assert graph.edges[-1].args == ("j",)
    check_values(graph, entry_values={"i": 0})
    return graph


def _live_sites(graph, sites):
    functions = {
        129: FunctionSpec(129, "版", (0,), BitType(), 2000),
        131: FunctionSpec(131, "版", (0,), _SIGNED, 2000),
    }
    return bind_calls(graph, functions, sites=sites, version="版", measurements={"m": 0})


def _pair_sites():
    left = ("call", 129, ("m",), 2000, "b")
    right = ("call", 131, ("m",), 2000, "s")
    graph = ControlFlowGraph(
        "E",
        (Region("root", None, ("E",), ("L", "H")),),
        (
            Block("E", "root", (), (("measure", 0, "m"),), ("branch", "m")),
            Block("L", "root", (), (left,), ("return", ())),
            Block("H", "root", (), (right,), ("return", ())),
        ),
        (Edge("E1", "E", "H", 1), Edge("E0", "E", "L", 0)),
        (("b", "bit"), ("w", "fixed(16,12,signed)")),
        (("m", "b"), ("b", "b"), ("s", "w")),
    )
    check_values(graph)
    assert [e.target for e in graph.edges] == ["H", "L"]
    return graph, _live_sites(graph, {("L", 0): "K", ("H", 0): "K2"})


_L = ("L", 0)
_H = ("H", 0)


def _live(bit=0):
    graph, sites = _pair_sites()
    assert [site.key for site in sites] == ["K", "K2"]
    inputs = CallMeasurements(MeasurementSlots())
    run = CallExecution(sites, inputs)
    handle = inputs.measure("m", 0, bit, acquisition="甲", path=(), visit=0, valid_time=19)
    return graph, run, inputs, {"m": handle}


def _diagnose(fn, *args, **kw):
    try:
        fn(*args, **kw)
    except GraphError as exc:
        return exc.code, exc.location
    return "accepted"


def _limits():
    actual = []
    for completed in (True, False):
        for pos in (_H, _L):
            _, run, _, args = _live()
            first = run.issue(_L, args, visit=5, at_ns=19)
            if completed:
                run.consume(first, iter([0]))
            actual.append(_diagnose(run.issue, pos, args, visit=6, at_ns=20))
            if not completed:
                actual.append(_diagnose(run.next_round))
    return actual, [("call_limit", key) for key in ("K2", "K", "K2", "K", "K", "K")]


def _guard_query():
    _, run, _, args = _live()
    first = run.guard()
    issued = run.issue(_L, args, visit=7, at_ns=19)
    value = run.consume(issued, iter([0])).value
    last = run.guard()
    return (
        first,
        issued.function_id,
        value,
        last,
        _diagnose(run.issue, _H, args, visit=9, at_ns=19),
    ), (255, 129, 0, 255, ("call_limit", "K2"))


def _round_calls():
    actual = []
    for count in (1, 2, 3):
        graph = _call_loop(count)
        inputs = CallMeasurements(MeasurementSlots())
        run = CallExecution(_live_sites(graph, {("E", 1): "解"}), inputs)
        stream = iter([1, 0, 1, 9])
        path = []
        for i in range(count):
            if i:
                run.next_round()
            visit = len(path)
            handle = inputs.measure(
                "m", 0, i % 2, acquisition="甲", path=tuple(path), visit=visit, valid_time=3
            )
            event = run.issue(("E", 1), {"m": handle}, visit=visit, at_ns=3)
            value = run.consume(event, stream).value
            actual.append(
                (event.bound.key, event.round_index, event.visit, value, handle.generation)
            )
            edge = next(e for e in graph.edges if e.source == "E" and e.label == value)
            path.extend([edge.id, "XN", "N1"] if edge.target == "X" else [edge.id, "N1"])
        actual.append(list(stream))
    first = ("解", 0, 0, 1, 1)
    second = ("解", 1, 3, 0, 2)
    return actual, [first, [0, 1, 9], first, second, [1, 9], first, second, ("解", 2, 5, 1, 3), [9]]


def _roll_rejections():
    for time, expected in (
        (33, ("extern_argument", "K.args[0]")),
        (18, ("result_not_ready", "slots[0]")),
    ):
        _, run, inputs, args = _live()
        run.next_round()
        visit = 1
        if time == 18:
            args["m"] = inputs.measure(
                "m", 0, 1, acquisition="乙", path=("E1",), visit=2, valid_time=19
            )
            visit = 3
        result = _diagnose(run.issue, _L, args, visit=visit, at_ns=time)
        yield (time, result), (time, expected)
        if time == 18:
            retry = run.issue(_L, args, visit=3, at_ns=19)
            yield retry.function_id, 129


def _call_roll():
    _, run, inputs, args = _live()
    run.next_round()
    old = _diagnose(run.issue, _L, args, visit=1, at_ns=33)
    args["m"] = inputs.measure("m", 0, 1, acquisition="乙", path=("E1",), visit=2, valid_time=19)
    early = _diagnose(run.issue, _L, args, visit=3, at_ns=18)
    return (old, early, run.issue(_L, args, visit=3, at_ns=19).function_id), (
        ("extern_argument", "K.args[0]"),
        ("result_not_ready", "slots[0]"),
        129,
    )


def _response_range():
    actual = []
    for pos, data in [(_H, [-7]), (_L, [2]), (_L, [])]:
        _, run, _, args = _live()
        request = run.issue(pos, args, visit=3, at_ns=20)
        try:
            actual.append(run.consume(request, iter(data)).value)
        except GraphError as exc:
            actual.append((exc.code, exc.location))
            actual.append(_diagnose(run.consume, request, iter([0])))
    closed = ("call_limit", "consume")
    return actual, [-7, ("result_range", "result"), closed, ("undefined_value", "K"), closed]


def _call_position():
    actual = []
    for pos in (("L", False), ["L", 0], ("L", 0, 1), (["L"], 0)):
        _, run, _, args = _live()
        try:
            actual.append(_diagnose(run.issue, pos, args, visit=0, at_ns=20))
        except TypeError:
            actual.append("unhashable")
    return actual, [("extern_argument", "position")] * 4


def _replicas():
    _, run, _, args = _live()
    request = run.issue(_H, args, visit=7, at_ns=19)
    stream = iter([-7, -3, 5, 6])
    result = run.consume(request, stream)
    copies = [result.for_core(i) for i in (3, 0)]
    return (
        [(x.core, x.source is result, x.source.request is request, x.source.value) for x in copies],
        list(stream),
        [_diagnose(result.for_core, n) for n in (True, -1)],
    ), ([(3, True, True, -7), (0, True, True, -7)], [-3, 5, 6], [("invalid_shape", "core")] * 2)


def _rejected_consumptions():
    for source in ("unstarted", "foreign", "duplicate", "previous"):
        _, run, inputs, args = _live()
        one = run.issue(_L, args, visit=3, at_ns=20)
        stream = iter([1, 0, 4])
        request = one
        if source == "unstarted":
            run = _live()[1]
        elif source == "foreign":
            _, other, _, values = _live()
            request = other.issue(_L, values, visit=3, at_ns=20)
            assert request == one and request is not one
        else:
            yield run.consume(one, stream).value, 1
            if source == "previous":
                run.next_round()
                args["m"] = inputs.measure(
                    "m", 0, 1, acquisition="乙", path=(), visit=6, valid_time=19
                )
                run.issue(_L, args, visit=7, at_ns=20)
        code = "call_limit" if source in ("unstarted", "duplicate") else "extern_argument"
        remaining = [1, 0, 4] if source in ("unstarted", "foreign") else [0, 4]
        result = _diagnose(run.consume, request, stream)
        yield (source, result, list(stream)), (source, (code, "consume"), remaining)


def _once():
    _, run, inputs, args = _live()
    _, other, _, values = _live()
    one = run.issue(_L, args, visit=3, at_ns=20)
    foreign = other.issue(_L, values, visit=3, at_ns=20)
    stream = iter([1, 0, 4])
    unstarted = _live()[1]
    wrong = _diagnose(unstarted.consume, one, stream)
    outside = _diagnose(run.consume, foreign, stream)
    value = run.consume(one, stream).value
    duplicate = _diagnose(run.consume, one, stream)
    run.next_round()
    args["m"] = inputs.measure("m", 0, 1, acquisition="乙", path=(), visit=6, valid_time=19)
    two = run.issue(_L, args, visit=7, at_ns=20)
    old = _diagnose(run.consume, one, stream)
    last = run.consume(two, stream).value
    return (
        one == foreign,
        one is foreign,
        wrong,
        outside,
        value,
        duplicate,
        old,
        last,
        list(stream),
    ), (
        True,
        False,
        ("call_limit", "consume"),
        ("extern_argument", "consume"),
        1,
        ("call_limit", "consume"),
        ("extern_argument", "consume"),
        0,
        [4],
    )


def _compile_calls():
    actual = []
    for count in (2, 4, 8, 16, 17):
        graph = _call_loop(count)
        sites = _live_sites(graph, {("E", 1): "解"})
        actual.append([(s.position, s.key, s.call.function_id) for s in sites])
    return actual, [[(("E", 1), "解", 129)]] * 5


def _rejected_positions():
    for bit, pos in ((1, _H), (0, _L)):
        for site, visit, error in (
            (pos, True, ("invalid_shape", "visit")),
            (pos, -1, ("invalid_shape", "visit")),
            (("E", 0), 0, ("extern_argument", "position")),
        ):
            _, run, _, args = _live(bit)
            result = _diagnose(run.issue, site, args, visit=visit, at_ns=20)
            yield (site, visit, result), (site, visit, error)


def _selected_calls():
    actual = []
    for bit in (1, 0):
        graph, run, _, args = _live(bit)
        edge = next(e for e in graph.edges if e.label == bit)
        pos = edge.target, 0
        for index in (True, -1):
            actual.append(_diagnose(run.issue, pos, args, visit=index, at_ns=20))
        actual.append(_diagnose(run.issue, ("E", 0), args, visit=0, at_ns=20))
        token = run.issue(pos, args, visit=0, at_ns=20)
        actual.append((edge.id, token.bound.position, token.function_id))
    errors = [("invalid_shape", "visit")] * 2 + [("extern_argument", "position")]
    return actual, [*errors, ("E1", _H, 131), *errors, ("E0", _L, 129)]


def _observed(case, checks=None):
    """先逐次比较独立反例，再检查连续操作。保留最早的差异。"""

    def compare():
        try:
            if checks is not None:
                for actual, expected in checks():
                    if repr(actual) != repr(expected):
                        return actual, expected
            return case()
        except GraphError as exc:
            return ("unexpected", exc.code, exc.location), "valid execution"

    return compare


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(_observed(_call_position), id="position"),
        pytest.param(_observed(_limits), id="limit"),
        pytest.param(_observed(_guard_query), id="guard"),
        pytest.param(_observed(_round_calls), id="rounds"),
        pytest.param(_observed(_call_roll, _roll_rejections), id="roll"),
        pytest.param(_observed(_response_range), id="range"),
        pytest.param(_observed(_replicas), id="replicas"),
        pytest.param(_observed(_once, _rejected_consumptions), id="consume"),
        pytest.param(_observed(_compile_calls), id="compile"),
        pytest.param(_observed(_selected_calls, _rejected_positions), id="arms"),
        pytest.param(_binding, id="binding"),
        pytest.param(_table, id="table"),
        pytest.param(_args, id="args"),
        pytest.param(_ids, id="ids"),
        pytest.param(_sites, id="sites"),
        pytest.param(_bits, id="bits"),
        pytest.param(_words, id="words"),
        pytest.param(_literal_argument, id="literal"),
        pytest.param(_assigned_argument, id="assigned"),
        pytest.param(_foreign_arguments, id="foreign"),
        pytest.param(_previous_round, id="round"),
        pytest.param(_expired_argument, id="stale"),
        pytest.param(_argument_order, id="order"),
        pytest.param(_argument_time, id="early"),
        pytest.param(_payload, id="payload"),
    ],
)
def test_values_03(case):
    """检查外部函数声明、静态调用点和返回值。"""
    actual, expected = case()
    assert repr(actual) == repr(expected)


def _pulse_bindings():
    word = FunctionSpec(131, "rev7", (0,), _SIGNED, 0)
    second = ("call", "符号", ("a",), 0, "s")
    bound = _bind(
        _CALL,
        second,
        functions={129: _DECODER, "符号": word},
        sites={("E", 3): "译码", ("E", 2): "K"},
    )
    bit, fixed = (BoundCall(*b) for b in bound)
    assert (bit.key, bit.call.function_id, bit.call.result) == ("K", 129, "r")
    assert (fixed.key, fixed.call.function_id, fixed.call.result) == ("译码", 131, "s")
    assert bit.position == ("E", 2) and fixed.position == ("E", 3)
    assert bit.function.latency_bound_ns == 2000 and fixed.function.latency_bound_ns == 0
    assert bit.function.result_type == BitType() and fixed.function.result_type == FixedType(16, 12)
    return bit, fixed


def _pulse_reads():
    bit, fixed = _pulse_bindings()
    return (
        external_read(bit, source=3, at_ns=1000),
        external_read(fixed, source=0, at_ns=17),
    )


def _pulse_dependencies():
    bit, fixed = _pulse_bindings()
    return [r.dependency for r in _pulse_reads()], [
        CallDependency(3, bit),
        CallDependency(0, fixed),
    ]


def _pulse_registers():
    return [r.operation for r in _pulse_reads()], [
        ReadFproc(at_ns=1000, dest="r", fproc=FprocRegister("extern", "K"), source=3),
        ReadFproc(at_ns=17, dest="s", fproc=FprocRegister("extern", "译码"), source=0),
    ]


def _pulse_metadata():
    return [(r.latency_bound_ns, r.result_type, r.target) for r in _pulse_reads()], [
        (2000, BitType(), "r"),
        (0, FixedType(16, 12, True), "s"),
    ]


def _pulse_missing_source():
    bit, _ = _pulse_bindings()
    expected = ("INTEGER", "/source")
    try:
        external_read(bit, source=None, at_ns=1000)
    except PulseContractError as exc:
        diagnostic = exc.diagnostics[0]
        return (diagnostic.code, diagnostic.path), expected
    return None, expected


def _phase_program(*items, extra=(), **changes):
    section = ClassicalSection(
        vars=(("r", FixedType(17, 17, False)), *extra),
        ops=(),
        tracked_frames=(("d0", "r"),),
        predicates=(),
    )
    return program(items, classical=section, schema="qaiji.pulse/0.2", **changes)


def _increment(name="r", frame="d0", **changes):
    return ShiftPhase(frame=frame, at_ns=3, source=9, origin="gate", delta_var=name, **changes)


def _phase_play(frame):
    dynamic = DynamicParam(field="amplitude", var="幅")
    emitted = play(frame=frame, start_ns=3, dynamic=dynamic)
    _phase_program(_increment(), emitted, extra=(("幅", FixedType(8, 7, True)),))
    return emitted.dynamic.var


def _old_phase(classical):
    builder = _phase_program if classical else program
    item = shift(delta_rad=-0.375, at_ns=3, source=9)
    return builder(item) if classical else builder((item,))


def _old_bytes():
    # e465e0a 的规范字节。两个版本都含非零增量和来源。
    return tuple(sha256(dump_pulse_program(_old_phase(v))).hexdigest() for v in (False, True))


def _phase_wire(classical=True, both=False):
    key = b'"delta_rad":"bfd8000000000000"'
    replacement = (key + b"," if both else b"") + b'"delta_var":"r"'
    return dump_pulse_program(_old_phase(classical)).replace(key, replacement)


def _phase_decode():
    item = load_pulse_program(_phase_wire()).instructions[0]
    return item.delta_var, item.delta_rad, item.source


def _static_phase():
    emitted = play(start_ns=5, phase_rad=0.125)
    ir = _phase_program(shift(delta_rad=-0.375), _increment(), emitted)
    return frame_phase(ir, emitted)


def _phase_schedule():
    native = schedule("rz(0.7) q[0];")
    original = lower_to_l1(native)
    item = replace(original.instructions[0], delta_rad=None, delta_var="r")
    ir = _phase_program(
        item, source_schedule_ref=original.source_schedule_ref, end_ns=native.end_ns
    )
    return check_pulse_program(ir, native)


def _phase_results(site, values):
    inputs = CallMeasurements(MeasurementSlots())
    execution = CallExecution((site,), inputs)
    stream = iter(values)
    assert site.call.args == ("m",)
    for index, value in enumerate(values):
        if index:
            execution.next_round()
        handle = inputs.measure(
            "m", 0, int(value == 0), acquisition="甲", path=(), visit=index, valid_time=2
        )
        request = execution.issue(site.position, {"m": handle}, visit=index, at_ns=2)
        result = execution.consume(request, stream)
        assert (request.round_index, handle.generation, result.value) == (index, index + 1, value)
        yield result
    assert list(stream) == []


def _shift_codes(frac, values):
    graph, (_, fixed) = _pair_sites()
    graph = replace(graph, types=(("b", "bit"), ("w", f"fixed(32,{frac},signed)")))
    spec = fixed.function._replace(result_type=FixedType(32, frac))
    sites = bind_calls(
        graph,
        {129: FunctionSpec(129, "版", (0,), BitType(), 2000), 131: spec},
        sites={_L: "K", _H: "K2"},
        version="版",
        measurements={"m": 0},
    )
    assert sites[1].function == spec
    return tuple(phase_word(result, {}) for result in _phase_results(sites[1], values))


def _bit_table(site):
    other = site.function._replace(version="旧")
    assert site.function != other
    return {other: (31, 17), site.function: (7, 23)}


def _bit_codes():
    bit, _ = _pair_sites()[1]
    return tuple(phase_word(r, _bit_table(bit)) for r in _phase_results(bit, (0, 1)))


def _table_cases(tables):
    bit, _ = _pair_sites()[1]
    (result,) = _phase_results(bit, (0,))
    if not tables:
        return _diagnose(phase_word, result, {})
    outputs = []
    for table in tables:
        try:
            outputs.append(phase_word(result, {bit.function: table}))
        except GraphError as exc:
            outputs.append((exc.code, exc.location))
    return outputs


def _frame_state(tables):
    kind = FixedType(17, 17, False)
    section = ClassicalSection(
        vars=(("a0", kind), ("a1", kind)),
        ops=(),
        tracked_frames=(("d0", "a0"), ("d1", "a1")),
        predicates=(),
    )
    return FrameState(section, tables)


def _frame_sequence():
    bit, _ = _pair_sites()[1]
    (result,) = _phase_results(bit, (0,))
    assert bit.call.result == "b"
    state = _frame_state(_bit_table(bit))
    a, b = play(start_ns=4), play(frame="d1", start_ns=4)
    assert a.frame != b.frame
    values = [state.play(a), state.play(b)]
    state.overwrite(a.frame, 131071)
    state.overwrite(b.frame, 9)
    state.shift(_increment("b"), result)
    values.extend([state.play(a), state.play(replace(a, start_ns=44)), state.play(b)])
    state.overwrite(a.frame, 4)
    values.append(state.play(a))
    state.overwrite(a.frame, 131071)
    state.shift(_increment("b"), result)
    state.reset(a.frame)
    values.extend([state.play(a), state.play(b)])
    values.append(_diagnose(state.shift, _increment("s"), result))
    return values


def _phase_edges():
    graph = _call_loop(2)
    sites = _live_sites(graph, {("E", 1): "解"})
    edges = tuple(reversed(graph.edges))
    assert edges[0].source == "N" and sites[0].position == ("E", 1)
    blocks = {block.id: block for block in graph.blocks}
    selected = []
    for result in _phase_results(sites[0], (0, 1)):
        edge = result_edge(result, edges, graph.blocks[0].terminator[1])
        emitted = tuple(op for op in blocks[edge.target].operations if op[0] == "X")
        selected.append((edge.id, emitted))
    _, fixed = _pair_sites()[1]
    (result,) = _phase_results(fixed, (1,))
    absent = _diagnose(
        result_edge, next(_phase_results(sites[0], (0,))), edges[:2], graph.blocks[0].terminator[1]
    )
    return (
        selected,
        absent,
        _diagnose(result_edge, result, (Edge("H1", "H", "X", 1),), fixed.call.result),
    )


def _phase_rounds():
    _, fixed = _pair_sites()[1]
    state = _frame_state({})
    assert fixed.call.result == "s" and fixed.function.result_type == FixedType(16, 12)
    values = []
    for index, result in enumerate(_phase_results(fixed, (1, -1, 2))):
        delta = state.shift(_increment("s"), result)
        values.append((delta, state.play(play(start_ns=4 + 40 * index))))
    return values


def _frame_bounds():
    state = _frame_state({})
    return (
        _diagnose(state.overwrite, "d2", 0),
        _diagnose(state.overwrite, "d0", 131072),
    )


def _conditional_call(condition, labels, missing=False):
    graph = _call_loop(2)
    graph = replace(
        graph,
        blocks=(replace(graph.blocks[0], terminator=("branch", condition)), *graph.blocks[1:]),
        edges=(
            replace(graph.edges[0], label=labels[0]),
            replace(graph.edges[1], label=labels[1]),
            *graph.edges[2:],
        ),
    )
    selected = []
    blocks = {block.id: block for block in graph.blocks}
    (site,) = _live_sites(graph, {("E", 1): "解"})
    assert site.position == ("E", 1) and site.call.result == "r"
    assert tuple(e.label for e in graph.edges[:2]) == labels
    edges = tuple(reversed(graph.edges))
    assert edges[0].source == "N" and edges[1].source == "N"
    for result in _phase_results(site, (0,) if missing else (0, 1)):
        edge = result_edge(result, edges[:-1] if missing else edges, graph.blocks[0].terminator[1])
        count = sum(op[0] == "X" for op in blocks[edge.target].operations)
        selected.append((edge is graph.edges[result.value], edge.id, count))
    return selected


def _conditional_calls():
    choices = [(True, "E0", 0), (True, "E1", 1)]
    for name, *data, expected in (
        ("call-direct", "r", (0, 1), choices),
        ("call-zero", ("eq", "r", 0), (1, 0), choices),
        ("call-one", ("eq", "r", 1), (0, 1), choices),
        ("call-other", ("eq", "m", 0), (1, 0), ("extern_argument", "condition", "r", "m")),
        (
            "call-op",
            ("ne", "r", 1),
            (0, 1),
            ("undefined_value", "condition", ("r",), ("ne", "r", 1)),
        ),
        (
            "call-missing",
            ("eq", "r", 0),
            (1, 0),
            True,
            (
                "undefined_value",
                "edge",
                ("E", 1),
                (*reversed(_call_loop(2).edges[2:]), Edge("E1", "E", "X", 0)),
            ),
        ),
    ):
        yield _phase_case(name, partial(_diagnostic, _conditional_call, *data), expected)


def _phase_case(name, probe, expected):
    def run():
        try:
            return probe(), expected
        except PulseContractError as exc:
            error = exc.diagnostics[0]
            return (error.code, error.path), expected

    return pytest.param(run, id=name)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(_pulse_dependencies, id="dependency"),
        pytest.param(_pulse_registers, id="register"),
        pytest.param(_pulse_metadata, id="metadata"),
        pytest.param(_pulse_missing_source, id="source"),
        _phase_case("both", lambda: _increment(delta_rad=0.0), ("DYNAMIC_PARAM", "/delta_var")),
        _phase_case("neither", lambda: _increment(None), ("DYNAMIC_PARAM", "/delta_var")),
        _phase_case(
            "untracked",
            lambda: _phase_program(_increment(frame="d1")),
            ("DYNAMIC_PARAM", "/instructions/0/delta_var"),
        ),
        _phase_case(
            "conflict",
            lambda: _phase_play("d0"),
            ("dynamic_operand_conflict", "/instructions/1/dynamic"),
        ),
        _phase_case(
            "old-bytes",
            _old_bytes,
            (
                "b90ca33eceefcccac8ab3df2e6db379fdf822ef5670488f47246385614bae824",
                "7d1f1ce6612b035df986bbc8b474a77818611501394b55a3da51f65ecd43622c",
            ),
        ),
        _phase_case(
            "variable", lambda: dump_pulse_program(_phase_program(_increment())), _phase_wire()
        ),
        _phase_case("text", lambda: _increment(""), ("TEXT", "/delta_var")),
        _phase_case(
            "missing",
            lambda: _phase_program(_increment("z")),
            ("UNDECLARED_VAR", "/instructions/0/delta_var"),
        ),
        _phase_case(
            "time",
            lambda: _phase_program(_increment("t"), extra=(("t", TimeType(16)),)),
            ("CLASSICAL_TYPE", "/instructions/0/delta_var"),
        ),
        _phase_case(
            "legacy", lambda: load_pulse_program(_phase_wire(False)), ("KEYS", "/instructions/0")
        ),
        _phase_case(
            "wire", lambda: load_pulse_program(_phase_wire(both=True)), ("KEYS", "/instructions/0")
        ),
        _phase_case("static", _static_phase, -0.25),
        _phase_case("schedule", _phase_schedule, ("SHIFT_DELTA", "/instructions/0/delta_rad")),
        _phase_case("separate", lambda: _phase_play("d1"), "幅"),
        _phase_case(
            "used",
            lambda: (
                _phase_program(_increment("位"), extra=(("位", BitType()),))
                .instructions[0]
                .delta_var
            ),
            "位",
        ),
        _phase_case("decode", _phase_decode, ("r", None, 9)),
        _phase_case("ties", lambda: _shift_codes(18, (1, 3, 5, -3, -1)), (0, 2, 2, 131070, 0)),
        _phase_case("turns", lambda: _shift_codes(12, (1, 4096, -1)), (32, 0, 131040)),
        _phase_case("bits", _bit_codes, (7, 23)),
        _phase_case(
            "size", lambda: _table_cases(((7,), (7, 23, 9))), [("result_range", "phase_table")] * 2
        ),
        _phase_case(
            "ranges",
            lambda: _table_cases(((7, True), (7, -1), (7, 131072), (7, 131071))),
            [("result_range", "phase_word")] * 3 + [7],
        ),
        _phase_case("no-table", lambda: _table_cases(()), ("result_range", "phase_table")),
        _phase_case(
            "frames", _frame_sequence, [0, 0, 6, 6, 9, 4, 0, 9, ("extern_argument", "delta_var")]
        ),
        _phase_case(
            "edges",
            _phase_edges,
            (
                [("E0", ()), ("E1", (("X", 0),))],
                ("undefined_value", "edge"),
                ("merge_type", "condition"),
            ),
        ),
        *_conditional_calls(),
        _phase_case("rounds", _phase_rounds, [(32, 32), (131040, 0), (64, 64)]),
        _phase_case(
            "bounds", _frame_bounds, (("undefined_value", "frame"), ("result_range", "phase_word"))
        ),
    ],
)
def test_values_04(case):
    """检查外部读取、相位增量和动态操作数。"""
    actual, expected = case()
    assert repr(actual) == repr(expected)
