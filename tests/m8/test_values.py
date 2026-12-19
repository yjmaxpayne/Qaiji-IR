# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""检查静态定义、声明区域和入边的参数签名。"""

from dataclasses import replace

import pytest

from qaiji.core.program.cfg import Block, ControlFlowGraph, Edge, GraphError, Region
from qaiji.core.program.flow import check_values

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


@pytest.mark.parametrize(
    ("valid", "invalid", "diagnostic"),
    [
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
    ],
)
def test_values_01(valid, invalid, diagnostic):
    """先检查合法图。再检查只改变一个条件的图。"""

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
    if invalid is None and valid == _scope():
        assert bindings.get("CJ") == (("p", "d"),)
    if invalid is not None:
        with pytest.raises(GraphError) as caught:
            run(invalid)
        error = caught.value
        assert (error.code, error.location, error.expected, error.actual) == diagnostic
