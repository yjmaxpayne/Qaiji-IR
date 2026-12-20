# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""在独立进程按手列路径检查图求值。"""

import json
import subprocess
import sys
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest
from tests.m8.test_graph import _bounded_loop, _nested_branch

from qaiji.core.program.cfg import ControlFlowGraph
from qaiji.core.program.graph_codec import dump_graph

# 绕开根包的解析器依赖。子进程只接收图、输入记录和观察窗。
_WORKER = """
import json, sys, types
from pathlib import Path

package = sys.modules["qaiji"] = types.ModuleType("qaiji")
package.__path__ = [sys.argv[1]]
from qaiji.core.program.graph_codec import load_graph
from qaiji.core.program.flow import check_values
from qaiji.core.program.cfg import GraphError
import qaiji.core.semantics

document, record, window = json.load(sys.stdin)
bits, initial = record["measurements"], record["entry_values"]
graph = load_graph(document.encode())
check_values(graph, entry_values=initial)
reads = []
def stream():
    for bit in bits:
        order.append(f"m{bit}")
        reads.append(bit)
        yield bit

options = {}
order = []
def replies():
    for value in record["returns"]:
        order.append(f"r{value}")
        yield value

from qaiji.core.program.call import FunctionSpec
if "decode" in record:
    from qaiji.core.classical_expr import BitType
    fid, version, slots, kind, bound = record["decode"]
    assert kind == "bit"
    spec = FunctionSpec(fid, version, tuple(slots), BitType(), bound)
    options.update(functions={"decode": spec}, version=version, returns=replies())

def describe(visit):
    events = []
    for result, args in visit.calls:
        req = result.request
        copies = [result.for_core(core).source for core in (0, 1)]
        assert all(copy is result for copy in copies)
        events.append([req.bound.key, req.visit, req.round_index, req.function_id,
                       args, result.value, [copy.value for copy in copies]])
    return [*visit[:-2], events, visit.return_cursor]

files = []
def audit(event, args):
    if event == "open":
        files.append(str(args[0]))

sys.addaudithook(audit)
from qaiji.core.semantics.interpreter import evaluate

source = Path(sys.argv[1]) / "core" / "semantics" / "interpreter.py"
assert Path(sys.modules[evaluate.__module__].__file__) == source
files = [name for name in files if name != str(source) and
         name != sys.modules[evaluate.__module__].__cached__]
try:
    visits = evaluate(graph, stream(), window, entry_values=initial, **options) if initial else evaluate(graph, stream(), window)
    visits = [describe(v) for v in visits]
except GraphError as error:
    visits = {"code": error.code, "location": error.location}
roots = {name.partition(".")[0] for name in sys.modules}
extra = sorted(roots - sys.stdlib_module_names - {"qaiji", "__main__"})
print(json.dumps([extra, files, visits, "".join(order) if options else reads]))
"""

_CZ = [["CZ", 0, 1]]
# 每行依次列出序号、块、入边、形参、词法值、测量、游标、门和返回值。
_E = [0, "E", None, [], {"a": 1}, [[1, 1]], 1, [], None]
_EXPECTED = {
    "0": [
        [0, "E", None, [], {"a": 0}, [[1, 0]], 1, [], None],
        [1, "F", "E0", [], {"a": 0, "d": 0}, [], 1, [], None],
        [2, "J", "FJ", [0], {"a": 0, "d": 0}, [], 1, _CZ, []],
    ],
    "10": [
        _E,
        [1, "I", "E1", [], {"a": 1, "b": 0}, [[0, 0]], 2, [], None],
        [2, "L", "I0", [], {"a": 1, "b": 0, "d": 0}, [], 2, [], None],
        [3, "J", "LJ", [0], {"a": 1, "d": 0}, [], 2, _CZ, []],
    ],
    "11": [
        _E,
        [1, "I", "E1", [], {"a": 1, "b": 1}, [[0, 1]], 2, [], None],
        [2, "H", "I1", [], {"a": 1, "b": 1, "d": 1}, [], 2, [["X", 0]], None],
        [3, "J", "HJ", [1], {"a": 1, "d": 1}, [], 2, _CZ, []],
    ],
}


def _counter(kind: str) -> ControlFlowGraph:
    graph = _bounded_loop(int(kind) if kind.isdecimal() else 3)
    if kind.isdecimal():
        return graph
    start, counter, end = graph.blocks
    start = replace(start, parameters=("z", "a"))
    counter = replace(counter, operations=(("increment", "z", "next_round"), counter.operations[1]))
    variables = (("z", "word"), ("a", "bit"), *graph.variables[2:])
    edges = graph.edges
    if kind == "local":
        counter = replace(
            counter,
            parameters=("local",),
            operations=(("increment", "local", "next_round"), counter.operations[1]),
        )
        variables += (("local", "word"),)
        edges = (replace(edges[0], args=("z",)), *edges[1:])
    if kind in {"copy", "stale"}:
        # 第一位保存为快照。第二次写槽后，只能读快照。
        start = replace(
            start,
            operations=(("measure", 0, "raw"), ("assign", "saved", "raw"), ("measure", 0, "m")),
            terminator=("branch", ("eq", "raw" if kind == "stale" else "saved", 0)),
        )
        variables += (("raw", "bit"), ("saved", "bit"))
    if kind == "swap":
        # 先写 a，再写 b 会把两个形参都设为旧 b。
        start = replace(
            start,
            parameters=("z", "a", "b"),
            operations=(("measure", 1, "q"), *start.operations),
        )
        variables += (("b", "bit"), ("q", "bit"))
        edges = (*edges[:3], replace(edges[3], args=("next_round", "b", "a")))
    return replace(graph, blocks=(start, counter, end), variables=variables, edges=edges)


_COUNTER_DIGESTS = {
    "stale": "172a9f39171ce3424e4e884e4ae1c442ca94b8fa00a9c3c6b3e933c55dc09e1c",
    "copy": "14faa273d0c40f2b33766b90fbc55c362e4df2d5c80f3e5777a2e858a7e76825",
    "local": "90f9225c6bf2ad660cca2b0d95785baac7f09b53763638bc904b6f5915d86a51",
    "1": "719d25b3db927dcc53a401080457af9b90dcbaef035801b105023014c2575c79",
    "2": "a6040315cecfe1624639c04f854a24266ed2e08f0f13e0de0a7c4f67f8c9d7a4",
    "3": "13c0600d4cdcdb40c9f5d0c1b99945dac6d4a45ad0bd6183b4158bea3f52be4a",
    "rename": "9498ca11654b9399c20e14120f0c50cb0749de0163d0ccd6f3eeb41dbbe618dc",
    "swap": "d98660f54b46665a7e30f6190a99cb6b43f48baa02db5df28c32fcba5de234ff",
}


# 逐轮手列入口计数、入口快照、复测位、递增值和继续位。
_FIRST = (0, 1, 1, None, None)
_NEXT = (0, 1, 0, 1, 1)
_MIDDLE = (1, 0, 1, None, None)
_LAST = (1, 0, 0, 2, 1)
_ROUNDS = {
    "1:1": [_FIRST],
    "1:0": [(0, 1, 0, 1, 0)],
    "2:1": [_FIRST],
    "2:01": [_NEXT, _MIDDLE],
    "2:00": [_NEXT, (1, 0, 0, 2, 0)],
    "3:1": [_FIRST],
    "3:01": [_NEXT, _MIDDLE],
    "3:001": [_NEXT, _LAST, (2, 0, 1, None, None)],
    "3:000": [_NEXT, _LAST, (2, 0, 0, 3, 0)],
    "local:01": [_NEXT, _MIDDLE],
    "rename:01": [_NEXT, _MIDDLE],
    "swap:1001": [_NEXT, _MIDDLE],
}


def _counter_expected(path: str):
    kind = path.partition(":")[0]
    count, snapshot = ("round", "bit_snapshot") if kind.isdecimal() else ("z", "a")
    initial = {snapshot: 1, count: 0}
    if kind == "swap":
        initial["b"] = 0
    if kind in {"copy", "stale"}:
        values = {"z": 0, "a": 1, "raw": 0, "saved": 0, "m": 1}
        return initial, [
            [0, "E", None, [0, 1], values, [[0, 0], [0, 1]], 2, [], None, [1, 2]],
            [1, "J", "E1", [], values, [], 2, [["X", 0]], [], []],
        ]
    visits = []
    for generation, (index, old, bit, step, more) in enumerate(_ROUNDS[path], 1):
        parameters = [index, old]
        values = {count: index, snapshot: old, "m": bit}
        measured = [[0, bit]]
        cursor = generation
        if kind == "swap":
            b, q = [(0, 1), (1, 0)][generation - 1]
            parameters.append(b)
            values.update(b=b, q=q)
            measured.insert(0, [1, q])
            cursor = [2, 4][generation - 1]
        incoming = None if generation == 1 else "C1"
        visits.append(
            [
                len(visits),
                "E",
                incoming,
                parameters,
                values,
                measured,
                cursor,
                [],
                None,
                [generation] * len(measured),
            ]
        )
        if step is not None:
            checked = dict(values, next_round=step, more=more)
            arguments = []
            if kind == "local":
                arguments = [0]
                checked["local"] = 0
            visits.append([len(visits), "C", "E0", arguments, checked, [], cursor, [], None, []])
    exit_edge = "E1" if step is None else "C0"
    visits.append([len(visits), "J", exit_edge, [], values, [], cursor, [["X", 0]], [], []])
    return initial, visits


# 各行列出两条输入流、实取顺序与每次调用。轮次记录按手列原边展开。
_CALLS = {
    "one": ("11", "01", "m1r0", [(0, 1, 0, "E0", 1, 0)]),
    "bit": ("011", "101", "m0r1m1r0", [(0, 0, 1, "E1", 1, 1), (3, 1, 0, "E0", 2, 0)]),
    "zero": (
        "1011",
        "0101",
        "m1r0m0r1m1r0",
        [
            (0, 1, 0, "E1", 1, 1),
            (3, 0, 1, "E0", 2, 1),
            (5, 1, 0, "E1", 3, 0),
        ],
    ),
    "measure": ("0", "101", "m0r1", {"code": "missing_input", "location": "measurements[1]"}),
    "reply": ("011", "1", "m0r1m1", {"code": "missing_input", "location": "returns[1]"}),
    "bound": (
        "011",
        "101",
        "",
        {"code": "extern_argument", "location": "blocks.E.operations[1][3]"},
    ),
    "range": ("011", "12", "m0r1m1r2", {"code": "result_range", "location": "result"}),
}


def _call_case(path: str):
    from tests.m8.test_origin import _decision_pair

    bits, returns, order, rounds = _CALLS[path]
    limit = {"one": 1, "zero": 3}.get(path, 2)
    _, graph = _decision_pair(limit, "r", ("eq", "r", 0) if limit == 3 else "r")
    encoded = dump_graph(graph)
    assert (
        sha256(encoded).hexdigest()
        == {
            1: "2f7829d6e5961c0ae4331c0f6b81b5d0b0d6d28859fc76e0d35db9a7e4c86b04",
            2: "befcca3795fda9cbeaf67938500d3d5eee9d6e595e483be3694471fdc96a0d4a",
            3: "b65ba62dae47dcadd2d225d094eee0dfca3b53b3702527c9cafdf1d905a879bb",
        }[limit]
    )
    record = {
        "entry_values": {"round": 0},
        "measurements": list(map(int, bits)),
        "returns": list(map(int, returns)),
        "decode": [129, "版", [0], "bit", 2001 if path == "bound" else 2000],
    }
    if isinstance(rounds, dict):
        return encoded, record, order, rounds
    visits = []
    for index, (ordinal, measured, result, edge, step, more) in enumerate(rounds):
        values = {"round": index, "m": measured, "r": result}
        call = ["E:1", ordinal, index, 129, [measured], result, [result, result]]
        visits.append(
            [
                ordinal,
                "E",
                "N1" if index else None,
                [index],
                values,
                [[0, measured]],
                step,
                [],
                None,
                [step],
                [call],
                step,
            ]
        )
        if edge == "E1":
            visits.append(
                [ordinal + 1, "X", edge, [], values, [], step, [["X", 0]], None, [], [], step]
            )
            edge = "XN"
        checked = dict(values, next_round=step, more=more)
        visits.append([len(visits), "N", edge, [], checked, [], step, [], None, [], [], step])
    visits.append([len(visits), "J", "N0", [], checked, [], step, [], [], [], [], step])
    return encoded, record, order, visits


@pytest.mark.parametrize("path", [*_EXPECTED, *_ROUNDS, "copy:01", "stale:01", *_CALLS])
def test_oracle_01(path: str, tmp_path: Path) -> None:
    """按原边检查两级条件、计数循环与位调用。未选路径不得消费尾位。"""
    if path in _CALLS:
        graph, inputs, bits, expected_visits = _call_case(path)
    elif path in _EXPECTED:
        graph = dump_graph(_nested_branch())
        assert (
            sha256(graph).hexdigest()
            == "e2ab01c6109918abb35858df617f1e468a4ff52365259f40095eab5b3866cd1a"
        )
        bits = list(map(int, path))
        record = [*bits, 1] if path == "0" else bits
        initial = {}
        expected_visits = [[*row, [1] if row[5] else []] for row in _EXPECTED[path]]
    else:
        kind, digits = path.split(":")
        graph = dump_graph(_counter(kind))
        assert sha256(graph).hexdigest() == _COUNTER_DIGESTS[kind]
        bits = list(map(int, digits))
        record = [*bits, 1]
        initial, expected_visits = _counter_expected(path)
    if path not in _CALLS:
        inputs = {"measurements": record, "entry_values": initial}
        expected_visits = [[*row, [], 0] for row in expected_visits]
    root = Path(__file__).resolve().parents[2] / "src" / "qaiji"
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-c", _WORKER, str(root)],
        cwd=tmp_path,
        input=json.dumps([graph.decode(), inputs, 7]),
        text=True,
        capture_output=True,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    modules, files, visits, reads = json.loads(child.stdout)
    assert modules == []
    assert files == []
    if path == "stale:01":
        assert visits == {"code": "stale_result", "location": "slots[0]"}
        assert reads == bits
        return
    if isinstance(expected_visits, dict):
        assert visits == expected_visits
        assert reads == bits
        return
    assert isinstance(visits, list), visits
    if path in _CALLS:
        assert visits[0][11] == 1
    assert len(visits) == len(expected_visits), (expected_visits, visits)
    for expected, actual in zip(expected_visits, visits, strict=True):
        location = (expected[0], expected[1], expected[2])
        assert actual[2] == expected[2], location
        assert actual[10] == expected[10], location
        assert actual[11] == expected[11], location
        assert actual[6] == expected[6], location
        assert actual[3:5] == expected[3:5], location
        assert actual[7] == expected[7], location
        assert actual[9] == expected[9], location
        assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), location
    assert reads == bits
