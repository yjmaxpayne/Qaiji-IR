# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""在独立进程按手列路径检查图求值。"""

import json
import subprocess
import sys
from dataclasses import asdict, replace
from hashlib import sha256
from math import tau
from pathlib import Path

import pytest
from tests.m8.test_graph import _bounded_loop, _nested_branch

from qaiji.core.program.cfg import ControlFlowGraph
from qaiji.core.program.graph_codec import dump_graph

# 绕开根包的解析器依赖。子进程只接收图、输入记录和观察窗。
_WORKER = """
import json, sys, types
from hashlib import sha256
from pathlib import Path

package = sys.modules["qaiji"] = types.ModuleType("qaiji")
package.__path__ = [sys.argv[1]]
from qaiji.core.program.call import FunctionSpec
from qaiji.core.classical_expr import BitType, FixedType
from qaiji.core.program.graph_codec import dump_graph, load_graph
from qaiji.core.program.flow import check_values
from qaiji.core.program.cfg import GraphError
import qaiji.core.semantics

document, record, window = json.load(sys.stdin)
if document is None:
    # 位型修正单独用返回记录查表。图的动态帧只接收定点字。
    from qaiji.core.program.call import BoundCall, CallResult, ExternCall, Invocation
    from qaiji.core.pulse import ClassicalSection, Envelope, Play, ShiftPhase
    from qaiji.core.pulse._frames import FrameState
    fid, version, order, bound, rows, results = record
    def declaration(v):
        return FunctionSpec(fid, v, tuple(order), BitType(), bound)
    tables = {declaration(v): (a, b) for v, a, b in rows}
    call = ExternCall(fid, ("a",), "r", bound)
    site = BoundCall(("E", 1), "E:1", call, declaration(version))
    section = ClassicalSection(vars=(("phase", FixedType(17, 17, False)),), ops=(),
                               tracked_frames=(("d1", "phase"),), predicates=())
    shift = ShiftPhase(frame="d1", at_ns=3, source=9, origin="gate", delta_var="r")
    play = Play(frame="d1", start_ns=4, duration_ns=2, envelope=Envelope(shape="constant"),
                amplitude=1.0, phase_rad=0.0, source=9)
    assert {name.partition(".")[0] for name in sys.modules} <= sys.stdlib_module_names | {"qaiji", "__main__"}
    opened = []
    sys.addaudithook(lambda event, args: opened.append(args[0]) if event == "open" else None)
    words = []
    for value in results:
        state = FrameState(section, tables)
        state.shift(shift, CallResult(Invocation(site, 0, 0, fid), value))
        words.append(state.play(play))
    assert not opened, opened
    print(json.dumps(words))
    sys.exit()

bits, initial = record["measurements"], record["entry_values"]
graph = load_graph(document.encode())
check_values(graph, entry_values=initial, declarations=record.get("declarations"))
reads = []
def stream():
    for bit in bits:
        order.append(f"m{bit}")
        reads.append(bit)
        yield bit
    if len(sys.argv) > 2:
        order.append("?")

options = {}
if "declarations" in record:
    options.update(declarations=record["declarations"], initial_frames=record["frames"])
order = []
def replies():
    for value in record["returns"]:
        order.append(f"r{value}")
        yield value

if "decode" in record:
    fid, version, slots, kind, bound = record["decode"]
    result_type = BitType() if kind == "bit" else FixedType(*kind)
    if "frames" in record:
        options["initial_frames"] = record["frames"]
        if record.get("falsy"):
            class FalsyFrames(dict):
                def __bool__(self):
                    return False

            frames = FalsyFrames(record["frames"])
            assert len(frames) == 2 and not frames
            options["initial_frames"] = frames
    spec = FunctionSpec(fid, version, tuple(slots), result_type, bound)
    options.update(functions={"decode": spec}, version=version, returns=replies())

def describe(visit):
    events = []
    for result, args in visit.calls:
        req = result.request
        copies = [result.for_core(core).source for core in (0, 1)]
        assert all(copy is result for copy in copies)
        events.append([req.bound.key, req.visit, req.round_index, req.function_id,
                       args, result.value, [copy.value for copy in copies]])
    row = [*visit[:10], events, visit.return_cursor]
    if "frames" in record:
        row.extend([dict(visit.frames), visit.plays])
    else:
        assert not visit.frames and not visit.plays
    return row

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
    if len(sys.argv) > 2:
        from qaiji.core.semantics.interpreter import observe
        result = observe(graph, stream(), window, **options)
        visits = [result.status, [describe(v) for v in result.visits], result.next_edge, result.request]
        if sys.argv[-1] == "prefix":
            visits.append(sha256(dump_graph(graph)).hexdigest())
    else:
        visits = evaluate(graph, stream(), window, entry_values=initial, **options) if initial or options else evaluate(graph, stream(), window)
        visits = [describe(v) for v in visits]
except GraphError as error:
    visits = {"code": error.code, "location": error.location}
    if record.get("diagnostic"):
        visits.update(expected=error.expected, actual=error.actual)
if "frames" in record:
    assert dump_graph(graph) == document.encode()
roots = {name.partition(".")[0] for name in sys.modules}
extra = sorted(roots - sys.stdlib_module_names - {"qaiji", "__main__"})
print(json.dumps([extra, files, visits, "".join(order) if options or len(sys.argv) > 2 else reads]))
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


# 每轮列出测量、返回、播放相位字和继续位。无关帧 d0 保持 17。
_FRAMES = {
    "default": ((16, 12), None, "m1r-1", [([1], -1, 131040, 0)]),
    "frame": ((16, 12), 0, "m0r1m1r-2", [([0], 1, 32, 1), ([1], -2, 131040, 0)]),
    "ties": ((20, 18), 0, "m1r1m0r3m1r-3", [([1], 1, 0, 1), ([0], 3, 2, 1), ([1], -3, 0, 0)]),
    "pair": (
        (20, 19),
        131071,
        "m1m0r3m0m1r1m1m1r-3",
        [([1, 0], 3, 0, 1), ([0, 1], 1, 0, 1), ([1, 1], -3, 131071, 0)],
    ),
}


def _frame_case(path: str):
    from tests.m8.test_origin import _frame_graph

    kind, start, order, rounds = _FRAMES[path]
    pair = path == "pair"
    raw = _frame_graph(len(rounds), pair)
    result_name = "r"
    if path == "default":
        result_name = "correction"
        entry, *tail = raw.blocks
        measure, call = entry.operations
        entry = replace(entry, operations=(measure, (*call[:-1], result_name)))
        variables = tuple((result_name if k == "r" else k, t) for k, t in raw.variables)
        raw = replace(raw, blocks=(entry, *tail), variables=variables)
    width, fraction = kind
    types = (*raw.types[:2], ("fixed0", f"fixed({width},{fraction},signed)"))
    encoded = dump_graph(replace(raw, types=types))
    assert (
        sha256(encoded).hexdigest()
        == {
            "default": "cb496689880de45688baa9ac63f74b4a187817ca8f9629bb74484a623ed7693d",
            "frame": "8cd4e548050652d0c370980c7d4ecba3ac3abe3c108d7b0e2386ce05e3bb25dd",
            "ties": "87e834263fa31623d85bd6683ddef1e0b84a22c83aac1519e2454a450cbd1574",
            "pair": "ec5269cfcb788ccefc1b44d5e904ca7982226a96dcd2555f7ab08bb2c80b707a",
        }[path]
    )
    frame = "d2" if pair else "d1"
    initial = {"d0": 17} if start is None else {"d0": 17, frame: start}
    record = {
        "entry_values": {"round": 0},
        "frames": initial,
        "measurements": [bit for bits, *_ in rounds for bit in bits] + [int(not pair)],
        "returns": [row[1] for row in rounds] + [55],
        "decode": [131, "版", [1, 0] if pair else [0], kind, 2000],
    }
    visits = []
    frames = initial
    for i, (bits, result, word, more) in enumerate(rounds):
        step = i + 1
        ordinal = 3 * i
        cursor = 2 * step if pair else step
        values = {"round": i, "a": bits[0], result_name: result}
        if pair:
            values["z"] = bits[1]
        call = ["E:2" if pair else "E:1", ordinal, i, 131, bits[::-1], result, [result, result]]
        measured = [[q, b] for q, b in enumerate(bits)]
        visits.append(
            [
                ordinal,
                "E",
                "NE" if i else None,
                [i],
                values,
                measured,
                cursor,
                [],
                None,
                [step] * len(bits),
                [call],
                step,
                frames,
                [],
            ]
        )
        frames = {"d0": 17, frame: word}
        gates = [["ShiftPhase", frame, ["delta_var", 3 if pair else 2]], ["Play", frame]]
        visits.append(
            [
                ordinal + 1,
                "F",
                "EF",
                [],
                values,
                [],
                cursor,
                gates,
                None,
                [],
                [],
                step,
                frames,
                [[frame, word]],
            ]
        )
        checked = dict(values, next_round=step, more=more)
        visits.append(
            [ordinal + 2, "N", "FN", [], checked, [], cursor, [], None, [], [], step, frames, []]
        )
    visits.append(
        [len(visits), "J", "NJ", [], checked, [], cursor, [], [], [], [], step, frames, []]
    )
    return encoded, record, order, visits


# 各项只改父进程中的对照记录。序号和入边指向首个差异。
_DIFFERENCES = {
    "11": (2, "H", "I1"),
    "3:001": (4, "E", "C1"),
    "frame": (4, "F", "EF"),
    "3:01": (3, "J", "E1"),
}


def _external_record(path: str, sealed: bytes) -> list:
    rows = json.loads(sealed)
    match path:
        case "11":
            rows[2][2] = "I0"
        case "3:001":
            rows[4][4]["round"] = 0
        case "frame":
            rows[4][12]["d1"] = 32
        case "3:01":
            _, longer = _counter_expected("3:001")
            rows[3:3] = [[*row, [], 0] for row in longer[3:5]]
    return rows


def _check_projection(visits: list) -> None:
    """按独立分配表投影两个入口形参。测量值不占这两个寄存器。"""
    allocation = {"round": "R11", "bit_snapshot": "R3"}
    expected = [(0, None, {"R11": 0, "R3": 1}), (2, "C1", {"R11": 1, "R3": 0})]
    for ordinal, edge, registers in expected:
        row = visits[ordinal]
        assert row[:3] == [ordinal, "E", edge]
        values = row[4]
        projected = {register: values[name] for name, register in allocation.items()}
        actual = json.dumps(projected, sort_keys=True)
        assert actual == json.dumps(registers, sort_keys=True), row[:3]


_INVALID_FRAMES = {
    "initial:float": ({"d0": 17, "d1": 0.5}, "d1"),
    "initial:bool": ({"d0": 17, "d1": True}, "d1"),
    "initial:low": ({"d0": 17, "d1": -1}, "d1"),
    "initial:high": ({"d0": 17, "d1": 131072}, "d1"),
    "initial:falsy": ({"d0": 17, "d1": 131072}, "d1"),
    "initial:idle": ({"d0": -1, "d1": 0}, "d0"),
    "initial:first": ({"d9": -1, "d1": 0.5}, "d9"),
}
_MISSING_RETURNS = {
    "missing:frame": ([1], "m0r1m1", "returns[1]", "fixed(16,12,signed)"),
    "missing:ties": ([1, 3], "m1r1m0r3m1", "returns[2]", "fixed(20,18,signed)"),
    "missing:reply": ([1], "m0r1m1", "returns[1]", "bit"),
}


@pytest.mark.parametrize(
    "path",
    [
        *_EXPECTED,
        *_ROUNDS,
        "copy:01",
        "stale:01",
        *_CALLS,
        *_FRAMES,
        "table",
        "falsy",
        *_INVALID_FRAMES,
        *_MISSING_RETURNS,
    ],
)
def test_oracle_01(path: str, tmp_path: Path) -> None:
    """按原边检查两级条件、计数循环、调用与帧。未选路径不得消费尾位。"""
    if path == "table":
        graph = None
        inputs = [129, "版", [0], 2000, [["旧", 7, 11], ["版", 3, 9]], [1, 0]]
    elif path in _INVALID_FRAMES:
        graph, inputs, _, _ = _frame_case("frame")
        frames, name = _INVALID_FRAMES[path]
        inputs.update(frames=frames, diagnostic=True, falsy=path == "initial:falsy")
        bits = ""
        expected_visits = {
            "code": "result_range",
            "location": f"initial_frames.{name}",
            "expected": [0, 131071],
            "actual": frames[name],
        }
    elif path in _MISSING_RETURNS:
        key = path.split(":")[1]
        graph, inputs, _, _ = _call_case(key) if key in _CALLS else _frame_case(key)
        returns, bits, location, kind = _MISSING_RETURNS[path]
        inputs.update(returns=returns, diagnostic=True)
        expected_visits = {
            "code": "missing_input",
            "location": location,
            "expected": kind,
            "actual": None,
        }
    elif path == "falsy":
        graph, inputs, bits, expected_visits = _frame_case("pair")
        inputs["falsy"] = True
    elif path in _FRAMES:
        graph, inputs, bits, expected_visits = _frame_case(path)
    elif path in _CALLS:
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
    if path in _EXPECTED or path in _ROUNDS or path in ("copy:01", "stale:01"):
        inputs = {"measurements": record, "entry_values": initial}
        expected_visits = [[*row, [], 0] for row in expected_visits]
    if path in _DIFFERENCES:
        sealed = json.dumps(expected_visits, sort_keys=True).encode()
        digest = sha256(sealed).digest()
        external = _external_record(path, sealed)
        location = _DIFFERENCES[path]
        index = location[0]
        assert expected_visits[index][:3] == list(location)
        assert external[:index] == expected_visits[:index]
        assert external[index] != expected_visits[index]
        (tmp_path / "comparison.json").write_text(json.dumps(external), encoding="utf-8")
    root = Path(__file__).resolve().parents[2] / "src" / "qaiji"
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-c", _WORKER, str(root)],
        cwd=tmp_path,
        input=json.dumps([graph.decode() if graph else None, inputs, 7]),
        text=True,
        capture_output=True,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    if path == "table":
        assert json.dumps(json.loads(child.stdout)) == "[9, 3]"
        return
    modules, files, visits, reads = json.loads(child.stdout)
    assert modules == []
    assert files == []
    if path == "stale:01":
        assert visits == {"code": "stale_result", "location": "slots[0]"}
        assert reads == bits
        return
    if path in _INVALID_FRAMES or path in _MISSING_RETURNS:
        assert json.dumps(visits, sort_keys=True) == json.dumps(expected_visits, sort_keys=True)
        assert reads == bits
        return
    if isinstance(expected_visits, dict):
        assert visits == expected_visits
        assert reads == bits
        return
    assert isinstance(visits, list), visits
    if path in _CALLS or path in _FRAMES:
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
        if path in _FRAMES:
            assert actual[13] == expected[13], location
            assert actual[12] == expected[12], location
        assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), location
    assert reads == bits

    if path in _DIFFERENCES:
        current = json.dumps(expected_visits, sort_keys=True).encode()
        assert sha256(current).digest() == digest, _DIFFERENCES[path]
    if path == "3:01":
        _check_projection(visits)


# 每行列出测量流、观察窗和原边序号。0、1 属于入口。2、3 属于循环体。
_MEASURED_PATHS = (
    ("0", 7, "0"),
    ("10", 7, "12"),
    ("1110", 7, "1332"),
    ("11111110", 7, "13333332"),
    ("111111111111111110", 17, "133333333333333332"),
)


def _measured_expected(source, bits, path):
    if source == "while":
        entry, body, end = "b0", "b1", "b2"
        edges = ("e0", "e1", "e2", "e3")
    else:
        entry, body, end = "E", "X", "J"
        edges = ("E0", "E1", "X0", "X1")
    incoming = [None, *(edges[int(n)] for n in path)]
    rows = []
    for i, bit in enumerate(bits):
        block = body if i else entry
        gates = [["X", 0]] if i else []
        rows.append(
            [
                i,
                block,
                incoming[i],
                [],
                {"位": bit},
                [[0, bit]],
                i + 1,
                gates,
                None,
                [i + 1],
                [],
                0,
            ]
        )
    size = len(bits)
    rows.append([size, end, incoming[size], [], {"位": 0}, [], size, [], [0], [], [], 0])
    return [[], [], rows, bits]


# 手列每次访问的原边和相位字。各行从入口测量写到汇合。
_PAIR_PATHS = (
    ("00", 7, (("EA", 0), ("AJ", 0))),
    ("10", 17, (("EB", 5), ("BJ", 5))),
    ("0110", 17, (("EA", 0), ("AB", 5), ("BA", 5), ("AJ", 5))),
    ("1110", 7, (("EB", 5), ("BA", 5), ("AB", 10), ("BJ", 10))),
)


def _pair_expected(frame, bits, path):
    initial = {"位": bits[0]}
    frames = {"d0": 17, "d1": 0}
    rows = [[0, "E", None, [], initial, [[1, bits[0]]], 1, [], None, [1], [], 0, frames, []]]
    for i, (edge, phase) in enumerate(path[:-1], 1):
        block = edge[1]
        gate = ["X", 0] if block == "A" else ["ShiftPhase", frame, 5 * tau / 131072]
        values = {**initial, block.lower(): bits[i]}
        rows.append(
            [
                i,
                block,
                edge,
                [],
                values,
                [[0, bits[i]]],
                i + 1,
                [gate],
                None,
                [i],
                [],
                0,
                {**frames, "d1": phase},
                [],
            ]
        )
    size = len(bits)
    edge, phase = path[-1]
    rows.append(
        [
            size,
            "J",
            edge,
            [],
            initial,
            [],
            size,
            [["CZ", 0, 1]],
            [],
            [],
            [],
            0,
            {**frames, "d1": phase},
            [],
        ]
    )
    return [[], [], rows, "".join(f"m{bit}" for bit in bits)]


def _pair_graph(source, frame):
    from tests.m8.test_origin import _alternating_graph

    from qaiji.codec.graph import build_graph, parse_graph_document

    raw, names = _alternating_graph("paths")
    b, *rest = raw.blocks
    b = replace(b, operations=(("ShiftPhase", frame, 5 * tau / 131072), ("measure", 0, "b")))
    raw = replace(raw, blocks=(b, *rest))
    if source == "API":
        graph = build_graph(raw, declarations=names)
    else:
        data = json.dumps({"version": "qaiji.cfg/1", **asdict(raw)}, ensure_ascii=False)
        graph = parse_graph_document(data.encode(), declarations=names)
    assert dump_graph(graph) == dump_graph(raw)
    return graph, names


def _single_entry(source, bits, path):
    from tests.m8.test_origin import _HEADER, _measured_graph

    from qaiji.codec.graph import build_graph, parse_graph
    from qaiji.core.program.graph_codec import canonical_bytes

    manual = _measured_graph()
    if source == "while":
        graph = parse_graph(
            _HEADER + "qubit q; bit 位; 位 = measure q; while(位) { x q; 位 = measure q; }"
        )
    else:
        graph = build_graph(manual)
    assert canonical_bytes(graph) == canonical_bytes(manual)
    expected = _measured_expected(source, bits, path)
    record = {"measurements": [*bits, 0], "entry_values": {}}

    return graph, record, expected


_BOUNDARIES = (
    ("exit", "11111110", "returned", None),
    ("last", "1111111", "missing_input", "measurements[7]"),
    ("continue", "11111111", "observed_prefix", None),
    ("first", "1", "missing_input", "measurements[1]"),
    ("empty", "", "missing_input", "measurements[0]"),
)


def _boundary_graph(source, frame, measurements):
    if frame is None:
        graph, record, _ = _single_entry(source, [0], "0")
    else:
        graph, names = _pair_graph(source, frame)
        record = {"entry_values": {}, "declarations": names, "frames": {"d0": 17, "d1": 0}}
    record["measurements"] = measurements
    return graph, record


def _boundary_expected(source, frame, bits, status, request):
    # 末次测量为零时走到返回。持续样例的末边只用于下一次访问。
    end = status == "returned"
    pending = status == "missing_input"
    if frame is None:
        entry, body, first, back = (
            ("b0", "b1", "e1", "e3") if source == "while" else ("E", "X", "E1", "X1")
        )
        if end:
            rows = _measured_expected(source, bits, "13333332")[2]
        else:
            rows = []
            for i, bit in enumerate(bits):
                edge = None if not i else first if i == 1 else back
                rows.append(
                    [
                        i,
                        body if i else entry,
                        edge,
                        [],
                        {"位": bit},
                        [[0, bit]],
                        i + 1,
                        [["X", 0]] if i else [],
                        None,
                        [i + 1],
                        [],
                        0,
                    ]
                )
            if pending:
                i = len(bits)
                edge = {0: None, 1: first, 7: back}[i]
                rows.append(
                    [
                        i,
                        body if i else entry,
                        edge,
                        [],
                        {"位": 1} if i else {},
                        [],
                        i,
                        [["X", 0]] if i else [],
                        None,
                        [],
                        [],
                        0,
                    ]
                )
    else:
        path = (
            ("EB", 5),
            ("BA", 5),
            ("AB", 10),
            ("BA", 10),
            ("AB", 15),
            ("BA", 15),
            ("AB", 20),
            ("BJ", 20),
        )
        back = "BA"
        if end:
            rows = _pair_expected(frame, bits, path)[2]
        else:
            rows = _pair_expected(frame, [1] * 8, path)[2][: len(bits)]
            if pending:
                i = len(bits)
                edge, phase = {0: (None, 0), 1: path[0], 7: path[6]}[i]
                gates = [["ShiftPhase", frame, 5 * tau / 131072]] if i else []
                rows.append(
                    [
                        i,
                        "B" if i else "E",
                        edge,
                        [],
                        {"位": 1} if i else {},
                        [],
                        i,
                        gates,
                        None,
                        [],
                        [],
                        0,
                        {"d0": 17, "d1": phase},
                        [],
                    ]
                )
    reads = "".join(f"m{bit}" for bit in bits) + ("?" if pending else "")
    return [[], [], [status, rows, back if status == "observed_prefix" else None, request], reads]


def _run_graph(document, record, window, mode, tmp_path):
    root = Path(__file__).resolve().parents[2] / "src" / "qaiji"
    child = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-S",
            "-c",
            _WORKER,
            str(root),
            *mode,
        ],
        cwd=tmp_path,
        input=json.dumps([document.decode(), record, window]),
        text=True,
        capture_output=True,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    return json.loads(child.stdout)


def _check_prefixes(source, frame, bits, window, tmp_path):
    # 两个窗口读取同一份原图和同一条流。入口测量单计。
    graph, record = _boundary_graph(source, frame, bits)
    document = dump_graph(graph)
    digest = sha256(document).hexdigest()
    short, long = [
        _run_graph(document, record, limit, ["prefix"], tmp_path) for limit in (7, window)
    ]
    short_digest = short[2].pop()
    long_digest = long[2].pop()
    assert short_digest == digest
    assert long_digest == digest
    expected = _boundary_expected(source, frame, bits[:8], "observed_prefix", None)
    assert json.dumps(short, sort_keys=True) == json.dumps(expected, sort_keys=True)

    # 长窗第八步的入边必须是短窗尚未执行的下一条原边。
    rows = long[2][1]
    assert short[2][2] == rows[8][2]
    for left, right in zip(short[2][1], rows[:8], strict=True):
        assert json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)

    if frame is None:
        path = "1" + "3" * 17
        visits = _measured_expected(source, bits, path)[2][:-1]
        edge = "e3" if source == "while" else "X1"
    else:
        # 每次访问 B 增加 5。末边 BA 只指向下一块。
        path = (
            ("EB", 5),
            ("BA", 5),
            ("AB", 10),
            ("BA", 10),
            ("AB", 15),
            ("BA", 15),
            ("AB", 20),
            ("BA", 20),
            ("AB", 25),
            ("BA", 25),
            ("AB", 30),
            ("BA", 30),
            ("AB", 35),
            ("BA", 35),
            ("AB", 40),
            ("BA", 40),
            ("AB", 45),
            ("BA", 45),
        )
        visits = _pair_expected(frame, bits, path)[2][:-1]
        edge = "BA"
    expected = [[], [], ["observed_prefix", visits, edge, None], "m1" * 18]
    assert json.dumps(long, sort_keys=True) == json.dumps(expected, sort_keys=True)


@pytest.mark.parametrize(
    "source,stream,window,path,frame,boundary",
    [
        pytest.param(source, stream, window, path, None, None, id=f"{name}-{source}")
        for (stream, window, path), name in zip(
            _MEASURED_PATHS, ("zero", "one", "repeat", "seven", "seventeen"), strict=True
        )
        for source in ("while", "API")
    ]
    + [
        pytest.param(source, stream, window, path, frame, None, id=f"{stream}-{frame}-{source}")
        for stream, window, path in _PAIR_PATHS
        for frame in (1, "d1")
        for source in ("API", "document")
    ]
    + [
        pytest.param(
            source, stream, 7, None, frame, (status, request), id=f"{name}-{frame}-{source}"
        )
        for name, stream, status, request in _BOUNDARIES
        for frame, sources in ((None, ("while", "API")), ("d1", ("API", "document")))
        for source in sources
    ]
    + [
        pytest.param(source, "1" * 18, 17, "prefix", frame, None, id=f"prefix-{frame}-{source}")
        for frame, sources in ((None, ("while", "API")), ("d1", ("API", "document")))
        for source in sources
    ],
)
def test_oracle_02(source, stream, window, path, frame, boundary, tmp_path):
    """按原边检查退出、测量请求与截止。流末的额外位用于检查预取。"""
    bits = list(map(int, stream))
    if path == "prefix":
        _check_prefixes(source, frame, bits, window, tmp_path)
        return
    if boundary:
        status, request = boundary
        measurements = bits if status == "missing_input" else [*bits, 0]
        graph, record = _boundary_graph(source, frame, measurements)
        expected = _boundary_expected(source, frame, bits, status, request)
    elif frame is None:
        graph, record, expected = _single_entry(source, bits, path)
    else:
        graph, names = _pair_graph(source, frame)
        record = {
            "measurements": [*bits, 1],
            "entry_values": {},
            "declarations": names,
            "frames": {"d0": 17, "d1": 0},
        }
        expected = _pair_expected(frame, bits, path)
    mode = ["observe"] if boundary else []
    observed = _run_graph(dump_graph(graph), record, window, mode, tmp_path)
    assert json.dumps(observed, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _outcome(call):
    """Return the result or the full error record, so that one comparison covers both."""
    try:
        return call()
    except Exception as error:
        fields = [getattr(error, name, None) for name in ("code", "location", "expected", "actual")]
        return (type(error).__name__, *fields)


def _unreadable():
    raise RuntimeError("a measurement was read")
    yield


@pytest.mark.parametrize("entry", ["observe", "evaluate"])
@pytest.mark.parametrize("window", [0, -1, 1.0, True], ids=repr)
def test_window_is_rejected_before_measurement(window, entry):
    """An invalid window is rejected before the first measurement is read."""
    from qaiji.core.semantics import interpreter

    graph, _ = _boundary_graph("API", None, [])
    outcome = _outcome(lambda: getattr(interpreter, entry)(graph, _unreadable(), window))
    expected = ("GraphError", "invalid_window", "window", "positive integer", window)
    # repr separates True, 1 and 1.0. Equality does not.
    assert repr(outcome) == repr(expected)


def test_window_one_is_accepted():
    """The smallest valid window stops after one visit to the loop body."""
    from qaiji.core.semantics.interpreter import observe

    graph, _ = _boundary_graph("API", None, [])
    stream = iter([1, 1, 0])
    outcome = _outcome(lambda: observe(graph, stream, 1))
    (repeat,) = [edge for edge in graph.edges if edge.source == edge.target]
    (enter,) = [e for e in graph.edges if e.source == graph.entry and e.target == repeat.source]
    assert outcome[0] == "observed_prefix", outcome
    assert [visit.block for visit in outcome.visits] == [graph.entry, repeat.source]
    assert outcome.visits[1].incoming == enter.id
    assert outcome.next_edge == repeat.id
    assert list(stream) == [0]


_OPERATIONS = "measure, ExternCall, assign, increment, below, ShiftPhase, Play, X or CZ"
_REJECTIONS = {
    "index_bool": ("extern_argument", "delta_var", "variable index", True),
    "index_low": ("extern_argument", "delta_var", "variable index", -1),
    "index_high": ("extern_argument", "delta_var", "variable index", 5),
    "no_call": ("extern_argument", "delta_var", "previous call", "r"),
    "other_name": ("extern_argument", "delta_var", "fixed call result", "a"),
    "bit_result": ("extern_argument", "delta_var", "fixed call result", "r"),
    "unknown_operation": ("invalid_operation", "blocks.F.operations[1]", _OPERATIONS, "Y"),
    "unknown_frame": ("invalid_operation", "blocks.F.operations[1]", _OPERATIONS, "Play"),
    "not_entry": ("unsupported_loop", "E", "counter back edge", "NE"),
    "no_increment": ("unsupported_loop", "E", "counter back edge", "NE"),
}


def _rejected_graph(case, graph):
    """Change one property of a graph that runs to its return block."""
    from qaiji.core.program.cfg import Block, Edge

    start, frame, step, end = graph.blocks
    enter, leave, done, back = graph.edges
    shift, play = frame.operations
    indexes = {"index_bool": True, "index_low": -1, "index_high": 5, "other_name": 1}
    if case in indexes:
        frame = replace(frame, operations=((*shift[:2], ("delta_var", indexes[case])), play))
    elif case == "no_call":
        start = replace(start, operations=(start.operations[0], ("assign", "r", 0)))
    elif case == "bit_result":
        variables = tuple((name, "bit" if name == "r" else key) for name, key in graph.variables)
        graph = replace(graph, variables=variables, types=graph.types[:2])
    elif case in ("unknown_operation", "unknown_frame"):
        other = ("Y", 0) if case == "unknown_operation" else ("Play", "d9")
        frame = replace(frame, operations=(shift, other))
    elif case == "no_increment":
        back = replace(back, args=("round",))
    blocks, edges = (start, frame, step, end), (enter, leave, done, back)
    if case != "not_entry":
        return replace(graph, blocks=blocks, edges=edges)
    # Put a block before the loop. The loop header is then not the graph entry.
    first = Block("A", "root", ("round",), (), ("jump",))
    start = replace(start, parameters=("local",))
    step = replace(step, operations=(("increment", "local", "next_round"), step.operations[1]))
    return replace(
        graph,
        entry="A",
        regions=(replace(graph.regions[0], entries=("A",)),),
        blocks=(first, start, frame, step, end),
        edges=(Edge("AE", "A", "E", None, ("round",)), *edges),
        variables=(*graph.variables, ("local", "word")),
    )


@pytest.mark.parametrize("case", _REJECTIONS)
def test_graph_rejections(case):
    """Each changed graph passes the codec. The interpreter then gives the full error record."""
    from tests.m8.test_origin import _frame_graph

    from qaiji.core.classical_expr import BitType, FixedType
    from qaiji.core.program.call import FunctionSpec
    from qaiji.core.program.graph_codec import load_graph
    from qaiji.core.semantics.interpreter import observe

    def run(graph, kind):
        spec = FunctionSpec(131, "v", (0,), kind, 2000)
        return observe(
            load_graph(dump_graph(graph)),
            [0, 1],
            7,
            entry_values={"round": 0},
            functions={"decode": spec},
            version="v",
            returns=[1, 0],
        )

    valid = _frame_graph(2, False)
    fixed = FixedType(16, 12, True)
    assert run(valid, fixed).status == "returned"
    kind = BitType() if case == "bit_result" else fixed
    outcome = _outcome(lambda: run(_rejected_graph(case, valid), kind))
    assert repr(outcome) == repr(("GraphError", *_REJECTIONS[case]))


_COMPILE_FIELDS = (
    "semantic",
    "origin",
    "device",
    "plugins",
    "compile",
    "PassTrace.steps",
    "plan",
    "PassTrace",
)
_EXECUTION_FIELDS = (
    "batch",
    "plan_sha256",
    "backend",
    "build_fingerprint",
    "input_sha256",
    "window",
    "terminal_state",
)
_MISSING = {
    **{f"C01.{name}": f"compilation.{name}" for name in _COMPILE_FIELDS},
    **{f"C02.{name}": f"execution.{name}" for name in _EXECUTION_FIELDS},
}
_INVALID = {
    "digest": ("digest", None),
    "schema": ("schema", "qaiji.t.trace_log/1.0"),
    "plan_match": ("execution.plan_sha256", "8" * 64),
    "step_type": ("compilation.PassTrace.steps", "b" * 64),
    "step_sha": ("compilation.PassTrace.steps", ["b" * 64, "z" * 64]),
    "short": ("compilation.device", "3" * 63),
    "extra": ("execution.unexpected", "x"),
    "batch_empty": ("execution.batch", ""),
    "backend_type": ("execution.backend", 1),
    "window_zero": ("execution.window", 0),
    "window_bool": ("execution.window", True),
    "terminal": ("execution.terminal_state", "success"),
}
_ACTUAL_STEPS = ("b" * 64, "a" * 64)
_PLANNED_STEPS = ("a" * 64, "b" * 64)


def _trace_record(batch="会话甲", backend="rtl", window=17, terminal="observed_prefix"):
    return {
        "schema": "qaiji.trace/2",
        "compilation": {
            "semantic": "1" * 64,
            "origin": "2" * 64,
            "device": "3" * 64,
            "plugins": "4" * 64,
            "compile": "5" * 64,
            "PassTrace": {"steps": list(_ACTUAL_STEPS)},
            "plan": "6" * 64,
        },
        "execution": {
            "batch": batch,
            "plan_sha256": "6" * 64,
            "backend": backend,
            "build_fingerprint": "build-9\n甲",
            "input_sha256": "7" * 64,
            "window": window,
            "terminal_state": terminal,
        },
    }


def _identity_digest(record):
    text = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(text.replace(r"\n", r"\u000a").encode()).hexdigest()


_VISIT_FIELDS = "batch ordinal original_block incoming_edge round values frames slot_generation"
_RETURN_FIELDS = (
    "call_site visit function_id result_type value request_cycle return_cycle bound source"
)
_SHIFT_FIELDS = "call core pc qclk latency_cycles shift_cycles sync_epoch"
_EVENT_MISSING = {
    f"{prefix}.{key}": f"{group}.{key}"
    for prefix, group, names in (
        ("C03", "visit", _VISIT_FIELDS),
        ("C04", "extern_return", _RETURN_FIELDS),
        ("C05", "clock_shift", _SHIFT_FIELDS),
    )
    for key in names.split()
}
_EVENT_BAD = {
    "core14": ("clock_shift.core", 14, "clock_shift.core"),
    "underflow": ("extern_return.return_cycle", 2**31 + 1003, "clock_shift.shift_cycles"),
    "shift_float": ("clock_shift.shift_cycles", -1.0, "clock_shift.shift_cycles"),
    "delay_float": ("clock_shift.latency_cycles", 1001.0, "clock_shift.latency_cycles"),
    "id_float": ("extern_return.function_id", 131.0, "extern_return.function_id"),
    "full_wrap": ("extern_return.return_cycle", 2 + 2**32, "extern_return.return_cycle"),
    "visit.batch.0": ("visit.batch", "乙", "visit.batch"),
    "visit.ordinal.0": ("visit.ordinal", -1, "visit.ordinal"),
    "visit.ordinal.1": ("visit.ordinal", True, "visit.ordinal"),
    "visit.round.0": ("visit.round", -1, "visit.round"),
    "visit.round.1": ("visit.round", False, "visit.round"),
    "visit.original_block.0": ("visit.original_block", "", "visit.original_block"),
    "visit.incoming_edge.0": ("visit.incoming_edge", 7, "visit.incoming_edge"),
    "visit.values.0": ("visit.values", [], "visit.values"),
    "visit.values.1": ("visit.values", {"x": False}, "visit.values"),
    "visit.values.2": ("visit.values", {"": 0}, "visit.values"),
    "visit.frames.0": ("visit.frames", [], "visit.frames"),
    "visit.frames.1": ("visit.frames", {"d": -1}, "visit.frames"),
    "visit.frames.2": ("visit.frames", {"d": 131072}, "visit.frames"),
    "visit.frames.3": ("visit.frames", {"d": True}, "visit.frames"),
    "visit.slot_generation.0": ("visit.slot_generation", {}, "visit.slot_generation"),
    "visit.slot_generation.1": ("visit.slot_generation", [-1], "visit.slot_generation"),
    "visit.slot_generation.2": ("visit.slot_generation", [True], "visit.slot_generation"),
    "extern_return.call_site.0": ("extern_return.call_site", "", "extern_return.call_site"),
    "extern_return.visit.0": ("extern_return.visit", ["甲", 2], "extern_return.visit"),
    "extern_return.visit.1": ("extern_return.visit", ["乙", 3], "extern_return.visit"),
    "extern_return.visit.2": ("extern_return.visit", ["甲", 3.0], "extern_return.visit"),
    "extern_return.function_id.0": ("extern_return.function_id", 127, "extern_return.function_id"),
    "extern_return.function_id.1": ("extern_return.function_id", 255, "extern_return.function_id"),
    "extern_return.function_id.2": ("extern_return.function_id", True, "extern_return.function_id"),
    "extern_return.result_type.0": (
        "extern_return.result_type",
        "word",
        "extern_return.result_type",
    ),
    "extern_return.result_type.1": (
        "extern_return.result_type",
        "fixed(33,1,signed)",
        "extern_return.result_type",
    ),
    "extern_return.result_type.2": (
        "extern_return.result_type",
        "fixed(3,3,signed)",
        "extern_return.result_type",
    ),
    "extern_return.result_type.3": ("extern_return.result_type", 1, "extern_return.result_type"),
    "extern_return.value.0": ("extern_return.value", -32769, "extern_return.value"),
    "extern_return.value.1": ("extern_return.value", 32768, "extern_return.value"),
    "extern_return.value.2": ("extern_return.value", True, "extern_return.value"),
    "extern_return.request_cycle.0": (
        "extern_return.request_cycle",
        -1,
        "extern_return.request_cycle",
    ),
    "extern_return.request_cycle.1": (
        "extern_return.request_cycle",
        True,
        "extern_return.request_cycle",
    ),
    "extern_return.return_cycle.0": ("extern_return.return_cycle", 1, "extern_return.return_cycle"),
    "extern_return.return_cycle.1": (
        "extern_return.return_cycle",
        False,
        "extern_return.return_cycle",
    ),
    "extern_return.bound.0": ("extern_return.bound", -1, "extern_return.bound"),
    "extern_return.bound.1": ("extern_return.bound", True, "extern_return.bound"),
    "extern_return.source.0": ("extern_return.source", "", "extern_return.source"),
    "clock_shift.call.0": ("clock_shift.call", ["甲", 2, "E:1"], "clock_shift.call"),
    "clock_shift.call.1": ("clock_shift.call", ["甲", 3, "F:1"], "clock_shift.call"),
    "clock_shift.call.2": ("clock_shift.call", ["乙", 3, "E:1"], "clock_shift.call"),
    "clock_shift.call.3": ("clock_shift.call", ["甲", 3.0, "E:1"], "clock_shift.call"),
    "clock_shift.core.0": ("clock_shift.core", -1, "clock_shift.core"),
    "clock_shift.core.1": ("clock_shift.core", True, "clock_shift.core"),
    "clock_shift.pc.0": ("clock_shift.pc", -1, "clock_shift.pc"),
    "clock_shift.pc.1": ("clock_shift.pc", 2048, "clock_shift.pc"),
    "clock_shift.pc.2": ("clock_shift.pc", False, "clock_shift.pc"),
    "clock_shift.qclk.0": ("clock_shift.qclk", -1, "clock_shift.qclk"),
    "clock_shift.qclk.1": ("clock_shift.qclk", 4294967296, "clock_shift.qclk"),
    "clock_shift.qclk.2": ("clock_shift.qclk", True, "clock_shift.qclk"),
    "clock_shift.sync_epoch.0": ("clock_shift.sync_epoch", -1, "clock_shift.sync_epoch"),
    "clock_shift.sync_epoch.1": ("clock_shift.sync_epoch", True, "clock_shift.sync_epoch"),
    "clock_shift.latency_cycles.0": (
        "clock_shift.latency_cycles",
        1000,
        "clock_shift.latency_cycles",
    ),
    "clock_shift.latency_cycles.1": (
        "clock_shift.latency_cycles",
        True,
        "clock_shift.latency_cycles",
    ),
    "clock_shift.shift_cycles.0": ("clock_shift.shift_cycles", -2, "clock_shift.shift_cycles"),
    "clock_shift.shift_cycles.1": ("clock_shift.shift_cycles", True, "clock_shift.shift_cycles"),
    "C32": ("clock_shift.shift_cycles", 0, "clock_shift.shift_cycles"),
    "no_shift": ("clock_shift", [], "clock_shift"),
    "bad_list": ("clock_shift", {}, "clock_shift"),
    "object": ("visit", [], "visit"),
    "call_object": ("extern_return", [], "extern_return"),
    "shift_object": ("clock_shift", [[]], "clock_shift"),
    "event_extra": ("visit.extra", 9, "visit.extra"),
    "event_schema": ("schema", "qaiji.trace/1", "schema"),
    "event_digest": ("digest", None, "digest"),
    "early": ("extern_return.return_cycle", 1002, "clock_shift"),
    "orphan": ("extern_return", None, "clock_shift"),
    "redundant": ("extern_return.bound", 2000, "clock_shift"),
    "bit_value": ("extern_return.result_type", "bit", "extern_return.value"),
    "duplicate": ("clock_shift", "DUP", "clock_shift.core"),
}
_EVENT_CASES = [*_EVENT_MISSING, *_EVENT_BAD, "C13", "call_key", "edges", "latency", "empty"]


def _events():
    return {
        "schema": "qaiji.trace/2",
        "visit": dict(
            batch="甲",
            ordinal=3,
            original_block="E",
            incoming_edge="N1",
            round=1,
            values={"z": 1, "a": -7},
            frames={"d1": 131071, "d0": 17},
            slot_generation=[2, 0],
        ),
        "extern_return": dict(
            call_site="E:1",
            visit=["甲", 3],
            function_id=131,
            result_type="fixed(16,12,signed)",
            value=-7,
            request_cycle=2,
            return_cycle=1003,
            bound=1000,
            source="外壳",
        ),
        "clock_shift": [
            dict(
                call=["甲", 3, "E:1"],
                core=2,
                pc=7,
                qclk=11,
                latency_cycles=1001,
                shift_cycles=-1,
                sync_epoch=5,
            )
        ],
    }


def _check_events(case):
    from qaiji.core.trace._events import read_events
    from qaiji.core.trace._identity import read_identity
    from qaiji.core.trace.model import TraceInputError

    record = _events()

    def read(backend="rtl"):
        identity = _trace_record(batch="甲", backend=backend)
        run = read_identity(identity, _identity_digest(identity)).execution
        digest = "0" * 64 if case == "event_digest" else _identity_digest(record)
        return read_events(record, digest, run)

    if case in _EVENT_MISSING or case in _EVENT_BAD:
        if case in _EVENT_MISSING:
            field = path = _EVENT_MISSING[case]
        else:
            field, bad, path = _EVENT_BAD[case]
        if field != "digest":
            group, _, name = field.rpartition(".")
            row = record[group] if group else record
            if group == "clock_shift":
                row = row[0]
            if case in _EVENT_MISSING:
                del row[name]
            elif case == "duplicate":
                row[name].append(row[name][0].copy())
            else:
                row[name] = bad
        if case == "full_wrap":
            record["extern_return"]["bound"] = 2**32 - 1
            record["clock_shift"][0]["latency_cycles"] = 2**32
        elif case == "underflow":
            record["clock_shift"][0].update(latency_cycles=2**31 + 1001, shift_cycles=-(2**31) - 1)
        with pytest.raises(TraceInputError) as caught:
            read()
        assert str(caught.value).split()[0].rstrip(".") == path
        return

    visit, result, shifts = record["visit"], record["extern_return"], record["clock_shift"]

    def check():
        expected = json.dumps(record, sort_keys=True)
        actual = read()
        assert json.dumps(actual.record, sort_keys=True) == expected

    if case == "C13":
        first = read().visit_key
        assert first == read("vppu").visit_key == ("甲", 3)
        visit.update(ordinal=6, round=2)
        result["visit"][1] = shifts[0]["call"][1] = 6
        assert read().visit_key == ("甲", 6) != first
    elif case == "call_key":
        assert read().call_key == ("甲", 3, "E:1")
    elif case == "latency":
        for delay, shift in [
            (0, 0),
            (500, 0),
            (1000, 0),
            (1001, -1),
            (2000, -1000),
            (5000, -4000),
            (2**31 + 1000, -(2**31)),
        ]:
            result["return_cycle"] = 2 + delay
            record["clock_shift"] = (
                [dict(shifts[0], latency_cycles=delay, shift_cycles=shift)] if shift else []
            )
            check()
    elif case == "edges":
        for n, fid, kind, value in [
            (0, 128, "bit", 0),
            (1, 254, "bit", 1),
            (2**65, 131, "fixed(32,31,signed)", -(2**31)),
            (2**66, 132, "fixed(32,0,signed)", 2**31 - 1),
        ]:
            visit.update(
                ordinal=n,
                round=n,
                incoming_edge=None if n == 0 else "N1",
                frames={"x": 0, "y": 131071},
                slot_generation=[0, n],
            )
            result.update(
                visit=["甲", n],
                function_id=fid,
                result_type=kind,
                value=value,
                request_cycle=n,
                return_cycle=n + min(n, 2**32 - 2) + 1,
                bound=min(n, 2**32 - 2),
            )
            record["clock_shift"] = [
                dict(
                    shifts[0],
                    call=["甲", n, "E:1"],
                    latency_cycles=min(n, 2**32 - 2) + 1,
                    core=core,
                    pc=pc,
                    qclk=qclk,
                    sync_epoch=n,
                )
                for core, pc, qclk in [(13, 2047, 2**32 - 1), (0, 0, 0)]
            ]
            check()
    else:
        result.update(request_cycle=0, return_cycle=0, bound=2**65)
        record["clock_shift"] = []
        check()
        record.update(extern_return=None, clock_shift=[])
        check()
        assert read().call_key is None


_SEGMENT_MISSING = {
    **{
        f"C06_{key}": key
        for key in (
            "schema",
            "emission_link",
            "physical",
            "emission_link.extern_return",
            "emission_link.emissions",
            "emission_link.skip_reason",
        )
    },
    **{
        f"C07_{key}": f"physical.1.{key}"
        for key in (
            "emission",
            "L0",
            "P",
            "readout_source",
            "latency",
            "cavity_assumptions",
            "JC_reference",
            "limitations",
            "L0.samples",
            "P.time_ns",
        )
    },
}
_LINK = "emission_link.emissions.1"
_PHYSICAL = "physical.1.emission"
_RETURN = "emission_link.extern_return"
_JC = "physical.1.JC_reference"
for _name, _path in (("link", _LINK), ("physical", _PHYSICAL)):
    for _key in ("visit", "operation", "core", "element", "slice"):
        _SEGMENT_MISSING[f"C06_{_name}_{_key}"] = f"{_path}.content.{_key}"
for _name, _path in (("return", _RETURN), ("early", _LINK), ("late", _PHYSICAL), ("jc", _JC)):
    for _key in ("content", "sha256"):
        _SEGMENT_MISSING[f"C15_{_name}_{_key}"] = f"{_path}.{_key}"

_SEGMENT_BAD = {
    "negative_binary_time": (
        "physical.1.P.time_ns.0",
        "bfe0000000000000",
        "physical.1.P.time_ns.0",
    ),
    "extra_link": ("emission_link.emissions", "APPEND", "emission_link.emissions"),
    "extra_physical": ("physical", "APPEND", "physical"),
    "C15_return": (
        "emission_link.extern_return.content",
        ["甲", 3, "E:2"],
        "emission_link.extern_return.sha256",
    ),
    "C15_early": (
        "emission_link.emissions.1.content.slice",
        10,
        "emission_link.emissions.1.sha256",
    ),
    "C15_late": ("physical.1.emission.content.slice", 10, "physical.1.emission.sha256"),
    "C15_jc": ("physical.1.JC_reference.content", "JC-X", "physical.1.JC_reference.sha256"),
    "C15_first_link": (
        "emission_link.emissions.0.sha256",
        "0000000000000000000000000000000000000000000000000000000000000000",
        "emission_link.emissions.0.sha256",
    ),
    "C15_first_physical": (
        "physical.0.emission.sha256",
        "0000000000000000000000000000000000000000000000000000000000000000",
        "physical.0.emission.sha256",
    ),
    "C15_first_jc": (
        "physical.0.JC_reference.sha256",
        "0000000000000000000000000000000000000000000000000000000000000000",
        "physical.0.JC_reference.sha256",
    ),
    "samples_missing0": ("physical.1.L0.samples.0", "DELETE", "physical.1.L0.samples"),
    "samples_negative0": ("physical.1.L0.samples.0", -1, "physical.1.L0.samples.0"),
    "samples_bool0": ("physical.1.L0.samples.0", True, "physical.1.L0.samples.0"),
    "samples_missing1": ("physical.1.L0.samples.1", "DELETE", "physical.1.L0.samples"),
    "samples_negative1": ("physical.1.L0.samples.1", -1, "physical.1.L0.samples.1"),
    "samples_bool1": ("physical.1.L0.samples.1", True, "physical.1.L0.samples.1"),
    "samples_empty": ("physical.1.L0.samples", [2, 2], "physical.1.L0.samples"),
    "samples_reverse": ("physical.1.L0.samples", [3, 2], "physical.1.L0.samples"),
    "samples_long": ("physical.1.L0.samples", [2, 3, 4], "physical.1.L0.samples"),
    "samples_type": ("physical.1.L0.samples", {"start": 1, "end": 2}, "physical.1.L0.samples"),
    "time_missing0": ("physical.1.P.time_ns.0", "DELETE", "physical.1.P.time_ns"),
    "time_negative0": ("physical.1.P.time_ns.0", -1, "physical.1.P.time_ns.0"),
    "time_bool0": ("physical.1.P.time_ns.0", True, "physical.1.P.time_ns.0"),
    "time_missing1": ("physical.1.P.time_ns.1", "DELETE", "physical.1.P.time_ns"),
    "time_negative1": ("physical.1.P.time_ns.1", -1, "physical.1.P.time_ns.1"),
    "time_bool1": ("physical.1.P.time_ns.1", True, "physical.1.P.time_ns.1"),
    "time_empty": ("physical.1.P.time_ns", [2, 2], "physical.1.P.time_ns"),
    "time_reverse": ("physical.1.P.time_ns", [3, 2], "physical.1.P.time_ns"),
    "time_long": ("physical.1.P.time_ns", [2, 3, 4], "physical.1.P.time_ns"),
    "time_type": ("physical.1.P.time_ns", {"start": 1, "end": 2}, "physical.1.P.time_ns"),
    "segment_other_schema": ("schema", "qaiji.trace/1", "schema"),
    "segment_no_reason": ("emission_link.skip_reason", "", "emission_link.skip_reason"),
    "segment_both": ("emission_link.skip_reason", "跳过", "emission_link.skip_reason"),
    "segment_bad_links": ("emission_link.emissions", {}, "emission_link.emissions"),
    "segment_bad_physical": ("physical", {}, "physical"),
    "segment_time_hex": ("physical.1.P.time_ns.0", "00000000000000", "physical.1.P.time_ns.0"),
    "segment_infinite": ("physical.1.P.time_ns.1", "7ff0000000000000", "physical.1.P.time_ns.1"),
    "segment_nan": ("physical.1.P.time_ns.1", "7ff8000000000000", "physical.1.P.time_ns.1"),
    "segment_time_float": ("physical.1.P.time_ns.1", 4.5, "physical.1.P.time_ns.1"),
    "segment_latency": ("physical.1.latency", -1, "physical.1.latency"),
    "segment_empty_jc": ("physical.1.JC_reference.content", "", "physical.1.JC_reference.content"),
    "segment_no_operation": (
        "emission_link.emissions.1.content.operation",
        "",
        "emission_link.emissions.1.content.operation",
    ),
    "segment_no_element": (
        "emission_link.emissions.1.content.element",
        "",
        "emission_link.emissions.1.content.element",
    ),
    "segment_bad_core": (
        "emission_link.emissions.1.content.core",
        14,
        "emission_link.emissions.1.content.core",
    ),
    "segment_negative_core": (
        "emission_link.emissions.1.content.core",
        -1,
        "emission_link.emissions.1.content.core",
    ),
    "segment_negative_slice": (
        "emission_link.emissions.1.content.slice",
        -1,
        "emission_link.emissions.1.content.slice",
    ),
    "segment_visit_type": (
        "emission_link.emissions.1.content.visit",
        "甲",
        "emission_link.emissions.1.content.visit",
    ),
    "segment_visit_length": (
        "emission_link.emissions.1.content.visit",
        ["甲"],
        "emission_link.emissions.1.content.visit",
    ),
    "segment_visit_float": (
        "emission_link.emissions.1.content.visit.1",
        8.0,
        "emission_link.emissions.1.content.visit.1",
    ),
    "segment_before": (
        "emission_link.emissions.1.content.visit.1",
        2,
        "emission_link.emissions.1.content.visit",
    ),
    "segment_foreign": (
        "emission_link.emissions.1.content.visit.0",
        "乙",
        "emission_link.emissions.1.content.visit.0",
    ),
    "segment_extra": ("emission_link.extra", 13, "emission_link.extra"),
    "segment_raw": (
        "digest",
        "0000000000000000000000000000000000000000000000000000000000000000",
        "digest",
    ),
    "empty_readout_source": ("physical.1.readout_source", "", "physical.1.readout_source"),
    "empty_cavity_assumptions": (
        "physical.1.cavity_assumptions",
        "",
        "physical.1.cavity_assumptions",
    ),
    "empty_limitations": ("physical.1.limitations", "", "physical.1.limitations"),
    "C14": (
        "emission_link.emissions.1.content.visit.1",
        3,
        "emission_link.emissions.1.content.visit",
    ),
    "C14_physical": ("physical.1.emission.content.visit.1", 3, "physical.1.emission.content.visit"),
    "C14_return": (
        "emission_link.extern_return.content.1",
        6,
        "emission_link.extern_return.content",
    ),
    "C14_same": ("emission_link.emissions.1.content.visit.1", 6, "emission_link.emissions"),
    "different_operation": ("physical.1.emission.content.operation", "X:4", "physical"),
    "missing_target": ("emission_link.emissions.1", "DELETE", "emission_link.emissions"),
    "no_physical": ("physical.1", "DELETE", "physical"),
    "duplicate_link": ("emission_link.emissions.1", "DUP", "emission_link.emissions.1"),
    "duplicate_physical": ("physical.1.emission", "DUP", "physical.1.emission"),
    "no_call": ("events", "NONE", "emission_link.extern_return"),
    "wrong_target": ("targets", "DUP", "targets.1"),
}
_SEGMENT_CASES = [*_SEGMENT_MISSING, *_SEGMENT_BAD, "delayed", "skip", "same_visit", "endpoint"]


def _segment_record(targets):
    def ref(content):
        return {"content": content, "sha256": _identity_digest(content)}

    first, second = targets
    return {
        "schema": "qaiji.trace/2",
        "emission_link": {
            "extern_return": ref(["甲", 3, "E:1"]),
            "emissions": [ref(first.copy()), ref(second.copy())],
            "skip_reason": None,
        },
        "physical": [
            dict(
                emission=ref(first.copy()),
                L0={"samples": [0, 4]},
                P={"time_ns": [0, 2]},
                readout_source="注入",
                latency=0,
                cavity_assumptions="稳态",
                JC_reference=ref("A"),
                limitations="限制 A",
            ),
            dict(
                emission=ref(second.copy()),
                L0={"samples": [3, 9]},
                P={"time_ns": ["3fe0000000000000", "4012000000000000"]},
                readout_source="adc",
                latency=3,
                cavity_assumptions="暗场",
                JC_reference=ref("B"),
                limitations="限制 B",
            ),
        ],
    }


def _change_segment(record, case, field, value):
    row = record
    keys = field.split(".")
    for name in keys[:-1]:
        row = row[int(name) if name.isdigit() else name]
    key = int(keys[-1]) if keys[-1].isdigit() else keys[-1]
    if value == "DELETE":
        del row[key]
    elif value == "APPEND":
        extra = json.loads(json.dumps(row[key][1]))
        ref = extra if field == "emission_link.emissions" else extra["emission"]
        ref["content"]["slice"] = 15
        ref["sha256"] = _identity_digest(ref["content"])
        row[key].append(extra)
    elif value == "DUP":
        row[key] = row[0] if key == 1 else record["physical"][0]["emission"]
    else:
        row[key] = value
    if ".content" in field and not case.startswith("C15_"):
        link = record["emission_link"]
        for ref in [link["extern_return"], *link["emissions"]]:
            ref["sha256"] = _identity_digest(ref["content"])
        for item in record["physical"]:
            for ref in (item["emission"], item["JC_reference"]):
                ref["sha256"] = _identity_digest(ref["content"])


def _check_segments(case):
    from qaiji.core.trace._events import read_emissions, read_events
    from qaiji.core.trace._identity import read_identity
    from qaiji.core.trace.model import TraceInputError

    identity = _trace_record(batch="甲")
    run = read_identity(identity, _identity_digest(identity)).execution
    event = _events()
    first = read_events(event, _identity_digest(event), run)
    targets = [
        dict(visit=["甲", 6], operation="E:X", core=13, element="qdrv", slice=7),
        dict(visit=["甲", 8], operation="S:玩", core=0, element="rdrv", slice=9),
    ]
    if case == "same_visit":
        targets[0]["visit"][1] = 3
    elif case == "endpoint":
        targets[1].update(slice=2**64 - 1, visit=["甲", 2**64])
    record = json.loads(json.dumps(_segment_record(targets)))
    link = record["emission_link"]
    if case in ("C14", "C14_physical"):
        event["visit"].update(ordinal=6, round=2)
        event["extern_return"]["visit"][1] = event["clock_shift"][0]["call"][1] = 6
        link["extern_return"]["content"][1] = 6
        assert event["visit"]["original_block"] == first.record["visit"]["original_block"]
        assert event["extern_return"]["value"] == first.record["extern_return"]["value"]
        assert first.visit_key == ("甲", 3)
    elif case in ("skip", "segment_no_reason"):
        targets.clear()
        link.update(emissions=[], skip_reason="条件为零")
        record["physical"] = []
    elif case == "no_call":
        event.update(extern_return=None, clock_shift=[])
    elif case == "endpoint":
        record["physical"][1]["L0"]["samples"] = [2**64 - 1, 2**64]
    source = read_events(event, _identity_digest(event), run)

    def read():
        digest = "0" * 64 if case == "segment_raw" else _identity_digest(record)
        return read_emissions(record, digest, source, targets[::-1])

    if case in _SEGMENT_BAD or case in _SEGMENT_MISSING:
        if case in _SEGMENT_MISSING:
            field = path = _SEGMENT_MISSING[case]
            value = "DELETE"
        else:
            field, value, path = _SEGMENT_BAD[case]
        if field == "targets":
            targets[0] = targets[1]
        elif field not in ("digest", "events"):
            _change_segment(record, case, field, value)
        with pytest.raises(TraceInputError) as caught:
            read()
        assert str(caught.value).split()[0] == path
        if case.startswith("C14") or case in ("segment_before", "segment_foreign"):
            assert "wrong_visit" in str(caught.value)
        elif case in ("missing_target", "no_physical", "no_call", "different_operation"):
            assert "missing_link" in str(caught.value)
        return
    expected = json.dumps(record, sort_keys=True)
    actual = read()
    record.clear()
    assert json.dumps(actual, sort_keys=True) == expected


_CERT_MISSING = {
    f"C08.{key}": key
    for key in (
        "schema",
        "quantity",
        "reference",
        "residual",
        "first_difference",
        "capabilities",
        "status",
        "reference_sha256",
    )
}
_CERT_INVALID = {
    "C08.empty_ref": ("reference", {}),
    "C08.null_ref": ("reference", None),
    "C08.null_residual": ("residual", None),
    "C08.empty_diff": ("first_difference", ""),
    "C08.unknown_state": ("status", "pending"),
    "C16.null": ("capabilities", None),
    "C16.non_text": ("capabilities", ["visits", [], "emissions"]),
    "C16.unverified": ("capabilities", ["visits", "emissions", "frames"]),
    "C17.schema": ("schema", "qaiji.t.preservation_certificate/1.1"),
    "C08.version": ("schema", "qaiji.t.preservation_certificate/2.1"),
    "C08.quantity_empty": ("quantity", ""),
    "C08.digest": ("digest", "0" * 64),
    "C08.ref_digest": ("reference_sha256", "0" * 64),
    "C08.ref_content": ("reference", {"sample": "分支乙", "values": [1.0, 0.5]}),
    "C08.bad_state": ("status", "pending"),
    "C08.false_pass": ("status", "pass"),
    "C08.bool": ("residual", True),
    "C16": ("capabilities", ["visits", "future", "emissions"]),
    "C16.before_decode": ("capabilities", ["visits", "future", "emissions"]),
    "C16.omit": ("capabilities", ["emissions"]),
    "C16.repeat": ("capabilities", ["visits", "emissions", "emissions"]),
    "C31.false_pass": ("status", "pass"),
    "C35.nan": ("residual", float("nan")),
    "C35.inf": ("residual", float("inf")),
    "C35.minus_inf": ("residual", float("-inf")),
}
_CERT_VALID = {
    "C08.read_fail": "fail",
    "C08.read_pass": "pass",
    "C08.read_unsupported": "unsupported",
    "C08.read_undetermined": "undetermined",
    "C16.subset": "pass",
}


def _check_certificate(case):
    from qaiji.core.trace._certificate import read_certificate
    from qaiji.core.trace.model import TraceInputError

    # 参照与应有能力由调用方冻结。参照第二点为 0.75。实测值为 0.5。
    reference = {"sample": "分支乙", "values": [1.0, 0.75]}
    required = frozenset({"emissions", "visits"})
    known = required | {"frames"} if case in ("C16.subset", "C16.unverified") else required
    status = "undetermined" if case == "C31.false_pass" else _CERT_VALID.get(case, "fail")
    record = {
        "schema": "qaiji.t.preservation_certificate/2.0",
        "quantity": "布居绝对差",
        "reference": {"sample": "分支乙", "values": [1.0, 0.75]},
        "residual": 0.25 if status == "fail" else 0.0,
        "first_difference": {"fail": "P[1]", "unsupported": "S2:depth"}.get(status),
        "capabilities": ["visits", "emissions"],
        "status": status,
        "reference_sha256": _identity_digest(reference),
    }

    def read():
        digest = _CERT_INVALID[case][1] if case == "C08.digest" else _identity_digest(record)
        return read_certificate(
            record,
            digest,
            reference=reference,
            required=required,
            known=known,
            expected_status=status,
        )

    if case in _CERT_VALID:
        expected = json.dumps(record, sort_keys=True)
        actual = read()
        record["reference"]["values"].clear()
        record.clear()
        assert json.dumps(actual, sort_keys=True) == expected
        return
    if case in _CERT_MISSING:
        field = _CERT_MISSING[case]
        del record[field]
    else:
        field, value = _CERT_INVALID[case]
        if field != "digest":
            record[field] = value
        if case in ("C08.null_ref", "C08.empty_ref"):
            reference = {} if case == "C08.empty_ref" else None
            record["reference_sha256"] = _identity_digest(reference)
        elif case == "C08.unknown_state":
            status = "pending"
        elif case == "C08.ref_content":
            record["reference_sha256"] = _identity_digest(value)
            assert record["reference_sha256"] != _identity_digest(reference)
        elif case == "C16.before_decode":
            record["quantity"] = ""
    with pytest.raises(TraceInputError) as caught:
        read()
    assert str(caught.value).split()[0] == field


_BOTH_CONTROLS = {"delay": "clock_shift", "swap": "wrong_visit"}
_CERT_STATES = {
    "C26.empty_inputs": ("pass", {"parameters": {}, "measurements": ()}),
    "C26.empty_ref": ("undetermined", {"reference": ""}),
    "C26.no_reason": (
        "undetermined",
        {"expected_controls": {"delay": ""}, "controls": {"delay": (True, "")}},
    ),
    "C26.no_plan": ("undetermined", {"expected_controls": {}}),
    "C26.reverse": (
        "fail",
        {"expected_controls": _BOTH_CONTROLS, "controls": {"swap": (True, None)}},
    ),
    "C30.future": ("undetermined", {"version": "2.1"}),
    "C30.terminal": ("undetermined", {"terminal_state": "pending"}),
    "C26.ok": ("pass", {}),
    "C26.both": (
        "pass",
        {
            "expected_controls": _BOTH_CONTROLS,
            "controls": {"swap": (True, "wrong_visit"), "delay": (True, "clock_shift")},
        },
    ),
    "C26.last": (
        "fail",
        {
            "expected_controls": _BOTH_CONTROLS,
            "controls": {"delay": (True, "clock_shift"), "swap": (True, "clock_shift")},
        },
    ),
    "C26.prefix": ("pass", {"terminal_state": "observed_prefix"}),
    "C26": ("undetermined", {"controls": {}}),
    "C26.partial": ("undetermined", {"expected_controls": _BOTH_CONTROLS}),
    "C26.unhit": ("undetermined", {"controls": {"delay": (False, "clock_shift")}}),
    "C26.missed": ("fail", {"controls": {"delay": (True, None)}}),
    "C26.reason": ("fail", {"controls": {"delay": (True, "wrong_visit")}}),
    "C26.reference": ("undetermined", {"reference": None}),
    "C26.parameters": ("undetermined", {"parameters": None}),
    "C26.measurements": ("undetermined", {"measurements": None}),
    "C27": ("fail", {"results": ("pass", "fail"), "controls": {}}),
    "C27.first": ("fail", {"results": ("fail", "pass")}),
    "C27.reason": ("fail", {"controls": {"delay": (True, "wrong_visit")}, "reference": None}),
    "C27.partial": (
        "fail",
        {"controls": {"delay": (True, None)}, "expected_controls": _BOTH_CONTROLS},
    ),
    "C28": ("fail", {"results": ("unsupported",), "diagnostic": "S2:depth"}),
    "C29": (
        "unsupported",
        {"in_scope": False, "results": ("unsupported",), "diagnostic": "S2:depth"},
    ),
    "C29.location": (None, {"in_scope": False, "results": ("unsupported",)}),
    "C30.empty": ("undetermined", {"results": ()}),
    "C30.old_10": ("undetermined", {"version": "1.0"}),
    "C30.old_11": ("undetermined", {"version": "1.1"}),
    "C30.incomplete": ("undetermined", {"results": ("pass", "undetermined")}),
    "C31": ("undetermined", {}),
}


def _check_certificate_status(case, tmp_path):
    from qaiji.core.trace._certificate import certificate_status
    from qaiji.core.trace.model import TraceInputError

    # 负控按变异名配对。实测值分别为注入是否命中和实际拒收原因。
    evidence = {
        "in_scope": True,
        "diagnostic": None,
        "version": "2.0",
        "terminal_state": "returned",
        "results": ("pass",),
        "parameters": {"window": 7},
        "measurements": (1, 0),
        "reference": "分支乙",
        "expected_controls": {"delay": "clock_shift"},
        "controls": {"delay": (True, "clock_shift")},
    }
    expected, changes = _CERT_STATES[case]
    evidence.update(changes)
    if case == "C31":
        graph, record = _boundary_graph("API", None, [1])
        target = _boundary_expected("API", None, [1], "missing_input", "measurements[1]")
        observed = _run_graph(dump_graph(graph), record, 7, ["observe"], tmp_path)
        assert json.dumps(observed, sort_keys=True) == json.dumps(target, sort_keys=True)
        terminal = observed[2][0]
        evidence.update(
            terminal_state=terminal,
            measurements=(1,),
            expected_controls={"truncate": "missing_input"},
            controls={"truncate": (True, terminal)},
        )
    if case == "C29.location":
        with pytest.raises(TraceInputError) as caught:
            certificate_status(**evidence)
        assert str(caught.value).split()[0] == "diagnostic"
        return
    assert certificate_status(**evidence) == expected


_LEGACY_DIGESTS = {
    "program": "877816846eb8a25a38f44d3134f6fff717766e5dcefefd14b53b9cc7c22db08e",
    "waveform": "91c69430ce271bc8e20cd9ab6b72dc711f037e4fa5b64f8a8aba5f3ed0b64f99",
    "certificate": "a600ae58a57b715efe91a054c9f4eb1dcbdd93e9b8924e23af0ca1505e52f27c",
}
_LEGACY_CASES = (
    "C17.capabilities",
    "C18.readout_chain_bypassed",
    "C18.readout_resonator_static",
    "C18.measurement_source",
    "C18.readout_model",
    "C18.adc",
    "C19.rtl",
    "C19.native",
    "C19.l0",
    "C19.declared",
    "C20.missing",
    "C20.extra",
    "C20.match",
    "C21",
    "C22.emission_cycles",
    "C22.branch_sequence",
    "C23.injected",
    "C23.rtl",
    *(
        f"{check}.{version}.{name}"
        for check in ("C24", "C25")
        for version in ("0.8.3", "0.8.4")
        for name in _LEGACY_DIGESTS
    ),
)


def _check_legacy_document(case, data):
    from qaiji.core.program import ProgramIR
    from qaiji.core.trace import TraceInputError, dump_certificate, load_certificate
    from qaiji.core.waveform import WaveformContractError, dump_waveform, load_waveform

    check, label = case.split(".", 1)
    version, name = label.rsplit(".", 1)
    # 两版写出的三个样例逐字节相同。
    assert data["tags"] == ["0.8.3", "0.8.4"]
    assert version in data["tags"]
    raw = data[name].encode()
    assert sha256(raw).hexdigest() == _LEGACY_DIGESTS[name]
    if check == "C24":
        if name == "program":
            actual = ProgramIR.from_json(raw.decode()).to_json().encode()
        elif name == "waveform":
            actual = dump_waveform(load_waveform(raw))
        else:
            cert = load_certificate(raw)
            assert cert.schema == "qaiji.t.preservation_certificate/1.1"
            assert cert.assumptions.measurement_source == "injected"
            assert cert.assumptions.readout_model == "static_photon_number"
            assert cert.declared_limits == ("readout_chain_bypassed", "readout_resonator_static")
            actual = dump_certificate(cert)
        assert actual == raw
        return
    invalid = json.dumps({**json.loads(raw), "required": ["unknown"]})
    if name == "program":
        with pytest.raises(ValueError, match="exactly keys"):
            ProgramIR.from_json(invalid)
    elif name == "waveform":
        with pytest.raises(WaveformContractError, match="INVALID_WAVEFORM/KEYS"):
            load_waveform(invalid.encode())
    else:
        with pytest.raises(TraceInputError, match=r"unknown .*required"):
            load_certificate(invalid.encode())


def _check_legacy_certificate(case):
    from base64 import b64decode

    from qaiji.core.trace import (
        TraceInputError,
        TraceLog,
        TraceSource,
        dump_certificate,
        load_certificate,
        verify_declared_limits,
    )

    tests = Path(__file__).parents[1]
    data = json.loads((tests / "m8/fixtures/legacy.json").read_bytes())
    if case.startswith(("C24.", "C25.")):
        _check_legacy_document(case, data)
        return
    if case.startswith(("C21", "C22.", "C23.")):
        archive = json.loads((tests / "trace/data/incubation_bytes.json").read_bytes())
        raw = b64decode(archive["certificate_within"]["base64"])
        assert sha256(raw).hexdigest() == (
            "8e202b12c348879462f1349654f11725e4dcd79faa90b959755633e85a7c83c9"
        )
        if case == "C21":
            cert = load_certificate(raw)
            assert cert.schema == "qaiji.t.preservation_certificate/1.0"
            assert cert.assumptions.measurement_source is None
            assert cert.assumptions.readout_model is None
            assert cert.declared_limits == ()
            assert dump_certificate(cert) == raw
            return
    else:
        raw = data["certificate"].encode()

    doc = json.loads(raw)
    if case.startswith(("C17.", "C18.", "C22.")) and case != "C18.adc":
        field = case.split(".")[1]
        if field == "capabilities":
            doc[field] = ["visits", "emissions"]
        elif case.startswith("C22."):
            doc["comparisons"][1].update(
                name=field, delta="0000000000000000", tolerance="0000000000000000"
            )
        elif field in doc["assumptions"]:
            del doc["assumptions"][field]
        else:
            doc["declared_limits"].remove(field)
        with pytest.raises(TraceInputError, match=field):
            load_certificate(json.dumps(doc).encode())
        return

    injected = "qubic_verilator_injected"
    if case == "C18.adc":
        doc["assumptions"]["measurement_source"] = "adc"
        doc["declared_limits"].remove("readout_chain_bypassed")
    if case == "C19.declared":
        doc["declared_limits"].append("sync_controller_harness")
    if case.startswith("C20."):
        doc["comparisons"][0]["evidence_refs"].append(["sha256:bb", "o:population"])
    cert = load_certificate(json.dumps(doc).encode())

    def log(digest, kind="plain", layer="l0"):
        source = TraceSource(kind=kind, digest=digest, program_ref="k-1", layer=layer)
        return TraceLog(source=source, events=())

    rtl = case in ("C19.rtl", "C19.native", "C19.declared", "C23.rtl")
    kind = injected if case in ("C18.adc", "C23.injected") else "plain"
    logs = [log("sha256:aa", kind, "rtl" if rtl else "l0")]
    if case.startswith("C23."):
        logs.append(log("sha256:bb"))
    if case in ("C20.match", "C20.extra"):
        logs.insert(0, log("sha256:bb"))
    if case == "C20.extra":
        logs.append(log("sha256:cc"))
    expected = {
        "C18.adc": ("INJECTED_SOURCE_UNDECLARED",),
        "C19.rtl": ("HARNESS_SYNC_UNDECLARED",),
        "C20.missing": ("LOG_SET_MISMATCH",),
        "C20.extra": ("LOG_SET_MISMATCH",),
        "C23.injected": ("INJECTED_SOURCE_UNDECLARED", "LEGACY_EVIDENCE_REJECTED"),
        "C23.rtl": ("LEGACY_EVIDENCE_REJECTED",),
    }
    codes = verify_declared_limits(
        cert,
        logs,
        injected_kinds=frozenset({injected}),
        harness_sync=case in ("C19.rtl", "C19.l0", "C19.declared"),
    )
    assert codes == expected.get(case, ())


_WIRE_INVALID = {
    **{"missing_" + field: field for field in _CERT_MISSING.values()},
    "extra": "future",
    "version": "schema",
    "bad_quantity": "quantity",
    "bad_diff": "first_difference",
    "bool": "residual",
    "cap": "capabilities",
    "omit": "capabilities",
    "repeat": "capabilities",
    "required": "capabilities",
    "limit": "capabilities",
    "ref": "reference",
    "inner": "reference_sha256",
    "status": "status",
    "outer": "digest",
    "empty": "reference",
    "external": "/reference/values",
    "root_type": "must",
    "surrogate": "unicode",
    "bad_key": "unicode",
    "depth33": "depth",
    "depth2002": "depth",
}
_WIRE_LOAD = {
    "root": "duplicate",
    "nested": "duplicate",
    "input": "document",
    **dict.fromkeys(("utf8", "json", "tail", "long"), "document"),
}
_WIRE_DUMP = {"key": "/reference", "tuple": "/reference/values"}
_WIRE_VALUES = {
    "low": -(2**63),
    "high": 2**63 - 1,
    "low_bad": -(2**63) - 1,
    "high_bad": 2**63,
    "nan": float("nan"),
    "inf": float("inf"),
    "minus_inf": float("-inf"),
    "overflow": 0.125,
}
for _name, _path in (("reference", "/reference/values/1"), ("residual", "/residual")):
    _WIRE_INVALID.update(
        {f"{_name}_{key}": _path for key in ("low_bad", "high_bad", "nan", "inf", "minus_inf")}
    )
    _WIRE_LOAD[f"{_name}_overflow"] = _path
_WIRE_VALID = (
    "canonical",
    "finite",
    "depth32",
    "reference_low",
    "reference_high",
    "residual_low",
    "residual_high",
)
_WIRE_CASES = [
    ("C34" if name.startswith("depth") else "C33") + f".{side}.{name}"
    for side, special in (("d", _WIRE_DUMP), ("l", _WIRE_LOAD))
    for name in (*_WIRE_VALID, *_WIRE_INVALID, *special)
]


def _wire_bytes(record):
    text = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return text.replace(r"\n", r"\u000a").encode()


def _check_wire(case):
    from qaiji.core.trace._certificate import dump_certificate_v2, load_certificate_v2
    from qaiji.core.trace.model import TraceInputError

    _, side, name = case.split(".")
    field = (_WIRE_INVALID | _WIRE_DUMP | _WIRE_LOAD).get(name)
    reference = {"sample": "分支乙", "values": [1, -0.0, None, True]}
    record = {
        "schema": "qaiji.t.preservation_certificate/2.0",
        "quantity": "布居\n差",
        "reference": {"values": [1, -0.0, None, True], "sample": "分支乙"},
        "residual": 0.125,
        "first_difference": "P[1]",
        "capabilities": ["visits", "emissions"],
        "status": "fail",
    }
    ref = record["reference"]
    known = {"visits", "emissions", "frames"}
    if name.startswith("reference_"):
        reference["values"][1] = ref["values"][1] = _WIRE_VALUES[name[10:]]
    elif name.startswith("residual_"):
        record["residual"] = _WIRE_VALUES[name[9:]]
    elif name == "finite":
        reference["values"][1] = ref["values"][1] = float.fromhex("0x1p-1074")
        record["residual"] = sys.float_info.max
    elif name.startswith("depth"):
        for item in (reference, ref):
            for _ in range(29 if name == "depth32" else 30):
                item["values"] = [item["values"]]
    elif name == "ref":
        ref["values"][0] = 1.0
        assert _identity_digest(ref) != _identity_digest(reference)
    elif name == "empty":
        reference.clear()
        ref.clear()
    elif name == "external":
        reference["values"] = tuple(reference["values"])
    elif name == "limit":
        known.remove("visits")
    record["reference_sha256"] = _identity_digest(ref)
    edits = {
        "extra": ("future", 0),
        "version": ("schema", "qaiji.t.preservation_certificate/1.1"),
        "bad_quantity": ("quantity", ""),
        "bad_diff": ("first_difference", ""),
        "bool": ("residual", True),
        "cap": ("capabilities", ["visits", "future", "emissions"]),
        "omit": ("capabilities", ["visits"]),
        "repeat": ("capabilities", ["visits", "emissions", "visits"]),
        "required": ("capabilities", ["visits", "emissions", "frames"]),
        "status": ("status", "pass"),
        "inner": ("reference_sha256", "0" * 64),
    }
    if name.startswith("missing_"):
        del record[field]
    elif name in edits:
        key, value = edits[name]
        record[key] = value
    elif name == "root_type":
        record = [record]
    raw = _wire_bytes(record)
    digest = "0" * 64 if name == "outer" else sha256(raw).hexdigest()
    data = json.dumps(record, ensure_ascii=False).encode()
    if name == "depth2002":
        for _ in range(1969):
            ref["values"] = [ref["values"]]
        data = raw.replace(b"[1,-0.0,null,true]", b"[" * 1969 + b"[1,-0.0,null,true]" + b"]" * 1969)
    elif name == "tuple":
        ref["values"] = tuple(ref["values"])
    elif name == "key":
        ref[2] = "bad"
    elif name == "bad_key":
        ref["\ud800"] = 0
        data = raw.replace(b'"sample":', b'"\\ud800":0,"sample":')
    elif name == "surrogate":
        ref["sample"] = "\ud800"
        data = raw.replace("分支乙".encode(), b"\\ud800")
    elif name == "root":
        data = b'{"schema":"qaiji.t.preservation_certificate/2.0",' + raw[1:]
    elif name == "nested":
        data = raw.replace(b'"sample":', b'"\\u0073ample":null,"sample":')
    elif name == "input":
        data = bytearray(raw)
    elif name == "utf8":
        data = b"\xff"
    elif name == "json":
        data = raw[:-1]
    elif name == "tail":
        data = raw + b"0"
    elif name == "long":
        data = raw.replace(b"0.125", b"1" * 5000)
    elif name.endswith("_overflow"):
        data = raw.replace(b"0.125", b"1e999", 1)
    evidence = dict(
        reference=reference, required={"visits", "emissions"}, known=known, expected_status="fail"
    )
    try:
        if side == "d":
            actual = dump_certificate_v2(record, digest, **evidence)
            assert type(actual) is bytes
        else:
            result = load_certificate_v2(data, digest, **evidence)
            assert type(result) is dict
            actual = _wire_bytes(result)
    except TraceInputError as error:
        actual = str(error).split()[0]
    assert actual == (field or raw)


_LOG_VALID = ("base", "edges", "window", "digits", "long")
_LOG_INVALID = {
    **({"limit": "document"} if sys.get_int_max_str_digits() else {}),
    "schema": "schema",
    "unknown": "extra",
    "identity": "identity",
    "events": "events",
    "emissions": "emissions",
    "bad_events": "events",
    "bad_emissions": "emissions",
    "identity_digest": "digest",
    "event_digest": "digest",
    "emission_digest": "digest",
    "event_digests_short": "event_digests",
    "event_digests_extra": "event_digests",
    "emission_digests_short": "emission_digests",
    "emission_digests_extra": "emission_digests",
    "targets_short": "targets",
    "targets_extra": "targets",
    "absent": "emissions",
    "orphan": "emissions",
    "wrong_target": "emission_link.emissions",
    "plan": "execution.plan_sha256",
    "batch": "visit.batch",
    "call": "extern_return.visit",
    "shift": "clock_shift.shift_cycles",
    "skip": "emission_link.skip_reason",
    "link": "emission_link.extern_return.content",
    "physical": "physical.1.L0.samples",
    "ref": "physical.1.JC_reference.sha256",
    "nested": "visit.extra",
    "lower": "execution.window",
    "core": "clock_shift.core",
    "clock": "clock_shift.qclk",
    "value": "extern_return.value",
    "frame": "visit.frames",
    "depth9": "physical.1.emission.content.visit.1",
    "deep": "depth",
    "surrogate": "unicode",
    "nan": "number",
    "infinity": "number",
    "float": "visit.ordinal",
    "boolean": "visit.ordinal",
}
_LOG_BYTES = {
    "duplicate": "duplicate",
    "utf8": "document",
    "trailing": "document",
    "type": "document",
    "overflow": "number",
}
_LOG_CASES = [
    f"log.{side}.{name}"
    for side in ("d", "l")
    for name in (*_LOG_VALID, *_LOG_INVALID, *(_LOG_BYTES if side == "l" else ()))
]


def _log_document(name):
    from copy import deepcopy

    identity = _trace_record(batch="甲", window=1 if name == "window" else 17)
    first = _events()
    last = _events()
    last["visit"].update(ordinal=5, round=2)
    last["extern_return"].update(visit=["甲", 5], request_cycle=1004, return_cycle=1004)
    last["clock_shift"] = []
    middle = _events()
    middle["visit"].update(ordinal=4, original_block="S")
    middle.update(extern_return=None, clock_shift=[])
    events = [first, middle, last]
    targets = [
        dict(visit=["甲", 3], operation="E:X", core=13, element="qdrv", slice=7),
        dict(visit=["甲", 4], operation="S:玩", core=0, element="rdrv", slice=0),
    ]
    if name == "long":
        identity["execution"].update(window=19, terminal_state="missing_input")
        for ordinal in range(6, 22):
            event = deepcopy(middle)
            event["visit"].update(ordinal=ordinal, round=ordinal - 3)
            events.append(event)
        assert len(events) == 19 and events[-1]["extern_return"] is None
    elif name == "edges":
        n = 2**64
        identity["execution"].update(window=n, terminal_state="returned")
        first["visit"].update(ordinal=0, round=0, incoming_edge=None, frames={"x": 0, "y": 131071})
        first["extern_return"].update(
            visit=["甲", 0],
            function_id=128,
            result_type="fixed(32,31,signed)",
            value=-(2**31),
            request_cycle=0,
            return_cycle=2**32 - 1,
            bound=2**31 - 1,
        )
        first["clock_shift"] = [
            dict(
                call=["甲", 0, "E:1"],
                core=core,
                pc=pc,
                qclk=qclk,
                latency_cycles=2**32 - 1,
                shift_cycles=-(2**31),
                sync_epoch=epoch,
            )
            for core, pc, qclk, epoch in [(13, 2047, 2**32 - 1, n), (0, 0, 0, 0)]
        ]
        middle["visit"].update(ordinal=n, round=n, slot_generation=[0, n])
        last["visit"].update(ordinal=n + 1, round=n + 1)
        last["extern_return"].update(
            visit=["甲", n + 1],
            function_id=254,
            result_type="fixed(32,0,signed)",
            value=2**31 - 1,
            request_cycle=2 * n,
            return_cycle=2 * n,
            bound=2**65,
        )
        targets[0]["visit"][1] = 0
        targets[1].update(visit=["甲", n], slice=n - 1)
    emitted = _segment_record(deepcopy(targets))
    if name == "edges":
        emitted["physical"][1]["L0"]["samples"] = [n - 1, n]
    emitted["emission_link"]["extern_return"] = _log_ref(first["extern_return"]["visit"] + ["E:1"])
    skipped = {
        "schema": "qaiji.trace/2",
        "emission_link": {
            "extern_return": _log_ref(last["extern_return"]["visit"] + ["E:1"]),
            "emissions": [],
            "skip_reason": "条件为零",
        },
        "physical": [],
    }
    assert targets[1]["visit"][1] == middle["visit"]["ordinal"]
    assert first["visit"]["ordinal"] != last["visit"]["ordinal"]
    assert first["extern_return"]["call_site"] == last["extern_return"]["call_site"]
    return {
        "schema": "qaiji.trace/2",
        "identity": identity,
        "events": events,
        "emissions": [emitted, skipped],
    }, [targets, []]


def _log_ref(content):
    return {"content": content, "sha256": _identity_digest(content)}


def _edit_log(record, name):
    identity = record["identity"]
    first, last = record["events"][0], record["events"][-1]
    physical = record["emissions"][0]["physical"][1]
    skip = record["emissions"][1]["emission_link"]
    if name == "schema":
        record["schema"] = "qaiji.trace/1"
    elif name == "unknown":
        record["extra"] = 0
    elif name == "bad_events":
        record["events"] = {}
    elif name == "bad_emissions":
        record["emissions"] = {}
    elif name == "absent":
        record["emissions"].pop()
    elif name == "orphan":
        last["extern_return"] = None
    elif name == "plan":
        identity["execution"]["plan_sha256"] = "a" * 64
    elif name == "batch":
        last["visit"]["batch"] = "乙"
    elif name == "call":
        last["extern_return"]["visit"][1] = 3
    elif name == "shift":
        first["clock_shift"][0]["shift_cycles"] = 0
    elif name == "skip":
        skip["skip_reason"] = None
    elif name == "link":
        skip["extern_return"] = _log_ref(["甲", 3, "E:1"])
    elif name == "physical":
        physical["L0"]["samples"] = [9, 9]
    elif name == "ref":
        physical["JC_reference"]["sha256"] = "a" * 64
    elif name == "nested":
        last["visit"]["extra"] = 0
    elif name == "lower":
        identity["execution"]["window"] = 0
    elif name == "core":
        first["clock_shift"][0]["core"] = 14
    elif name == "clock":
        first["clock_shift"][0]["qclk"] = 2**32
    elif name == "value":
        last["extern_return"]["value"] = 32768
    elif name == "frame":
        last["visit"]["frames"]["d1"] = 131072
    elif name == "depth9":
        key = physical["emission"]["content"]
        key["visit"] = ["甲", [4]]
        physical["emission"] = _log_ref(key)
    elif name == "float":
        record["events"][1]["visit"]["ordinal"] = 4.0
    elif name == "boolean":
        record["events"][1]["visit"]["ordinal"] = False
    elif name in ("digits", "limit"):
        limit = sys.get_int_max_str_digits() or 4300
        last["extern_return"].update(request_cycle=10**limit - 1, return_cycle=10**limit - 1)


def _check_log(case):
    from qaiji.core.trace._trace_log import dump_trace_log_v2, load_trace_log_v2
    from qaiji.core.trace.model import TraceInputError

    _, side, name = case.split(".")
    record, targets = _log_document(name)
    _edit_log(record, name)
    evidence = dict(
        identity_digest=_identity_digest(record["identity"]),
        event_digests=[_identity_digest(item) for item in record["events"]],
        emission_digests=[_identity_digest(item) for item in record["emissions"]],
        targets=targets,
    )
    if name in ("identity", "events", "emissions"):
        del record[name]
    elif name == "identity_digest":
        evidence[name] = "0" * 64
    elif name in ("event_digest", "emission_digest"):
        evidence[name + "s"][-1] = "0" * 64
    elif name.endswith("_short"):
        evidence[name[:-6]].pop()
    elif name.endswith("_extra"):
        items = evidence[name[:-6]]
        items.append(items[-1])
    elif name == "wrong_target":
        targets[0][1]["slice"] = 1
        assert record["emissions"][0]["physical"][1]["emission"]["content"]["slice"] == 0

    raw = _wire_bytes(record)
    data = raw
    if name in ("nan", "infinity", "overflow", "deep"):
        token, node = {
            "nan": (b"NaN", float("nan")),
            "infinity": (b"Infinity", float("inf")),
            "overflow": (b"1e9999", None),
            "deep": (b"[" * 2000 + b"1" + b"]" * 2000, 1),
        }[name]
        if name == "deep":
            for _ in range(2000):
                node = [node]
        record["events"][-1]["visit"]["values"]["a"] = node
        data = raw.replace(
            b'"round":2,"slot_generation":[2,0],"values":{"a":-7',
            b'"round":2,"slot_generation":[2,0],"values":{"a":' + token,
        )
    elif name == "limit":
        limit = sys.get_int_max_str_digits()
        record["events"][-1]["extern_return"]["return_cycle"] = 10**limit
        data = raw.replace(b'"return_cycle":' + b"9" * limit, b'"return_cycle":1' + b"0" * limit)
    elif name == "surrogate":
        record["identity"]["execution"]["build_fingerprint"] = "\ud800"
        data = raw.replace(b"build-9\\u000a" + "甲".encode(), b"\\ud800")
    elif name == "duplicate":
        data = raw.replace(b'"round":2', b'"round":9,"round":2')
    elif name == "trailing":
        data += b"[]"
    elif name == "utf8":
        data = raw.replace("外壳".encode(), b"\xff")
    elif name == "type":
        data = bytearray(raw)
    if name in (*_LOG_BYTES, "surrogate", "limit", "nan", "infinity", "deep"):
        assert type(data) is not bytes or raw != data
    error = (_LOG_INVALID | _LOG_BYTES).get(name)
    try:
        if side == "d":
            encoded = dump_trace_log_v2(record, **evidence)
            assert type(encoded) is bytes
            if not error:
                assert encoded == raw
                decoded = load_trace_log_v2(encoded, **evidence)
                assert type(decoded) is dict and _wire_bytes(decoded) == raw
        else:
            decoded = load_trace_log_v2(data, **evidence)
            assert type(decoded) is dict
            if not error:
                assert _wire_bytes(decoded) == raw
    except TraceInputError as exc:
        actual = str(exc).split()[0]
    else:
        actual = None
    assert actual == error


@pytest.mark.parametrize(
    "case",
    [
        *_LOG_CASES,
        *_WIRE_CASES,
        *_LEGACY_CASES,
        *_EVENT_CASES,
        *_CERT_MISSING,
        *_CERT_INVALID,
        *_CERT_VALID,
        *_CERT_STATES,
        *_SEGMENT_CASES,
        *_MISSING,
        *_INVALID,
        "C09",
        "C10",
        "C11",
        "C12",
        "returned",
        "missing_input",
        "observed_prefix",
    ],
)
def test_oracle_03(case, tmp_path):
    """从实调步骤读取编译身份。按执行批次和后端区分记录。"""
    from qaiji.core.trace._identity import partition, read_identity
    from qaiji.core.trace.model import TraceInputError

    if case in _LOG_CASES:
        _check_log(case)
        return
    if case in _WIRE_CASES:
        _check_wire(case)
        return
    if case in _LEGACY_CASES:
        _check_legacy_certificate(case)
        return
    if case in _CERT_STATES:
        _check_certificate_status(case, tmp_path)
        return
    if case in _CERT_MISSING or case in _CERT_INVALID or case in _CERT_VALID:
        _check_certificate(case)
        return
    if case in _SEGMENT_CASES:
        _check_segments(case)
        return
    if case in _EVENT_CASES:
        _check_events(case)
        return

    if case in _MISSING or case in _INVALID:
        record = _trace_record()
        path, bad = _INVALID[case] if case in _INVALID else (_MISSING[case], None)
        if case != "digest":
            *parts, field = path.split(".")
            row = record
            for part in parts:
                row = row[part]
            if case in _MISSING:
                del row[field]
            else:
                row[field] = bad
        digest = "0" * 64 if case == "digest" else _identity_digest(record)
        with pytest.raises(TraceInputError) as error:
            read_identity(record, digest)
        assert str(error.value).split()[0] == path
        return

    def read(**changes):
        record = _trace_record(**changes)
        return read_identity(record, _identity_digest(record))

    if case == "C09":
        assert read().compilation == read(batch="会话乙").compilation
    elif case == "C10":
        assert _ACTUAL_STEPS != _PLANNED_STEPS
        assert read().compilation.steps == _ACTUAL_STEPS
    elif case in ("C11", "C12"):
        first = read()
        key = ("会话甲", "vppu") if case == "C11" else ("会话乙", "rtl")
        second = read(batch=key[0], backend=key[1])
        groups = partition([first, second])
        assert len(groups) == 2
        assert groups == {("会话甲", "rtl"): [first], key: [second]}
    else:
        window = {"returned": 1, "missing_input": 2**65, "observed_prefix": 17}[case]
        result = read(window=window, terminal=case)
        assert tuple(result.compilation) == (
            "1" * 64,
            "2" * 64,
            "3" * 64,
            "4" * 64,
            "5" * 64,
            _ACTUAL_STEPS,
            "6" * 64,
        )
        assert type(result.execution.window) is int
        assert tuple(result.execution) == (
            "会话甲",
            "6" * 64,
            "rtl",
            "build-9\n甲",
            "7" * 64,
            window,
            case,
        )


# 两端的记录来自手列源位置和外部实发清单。图入口按原表定位 E 的测量。
def _link_paths(scene):
    if scene == "branch":
        return [
            dict(
                L5=[7, 12],
                L4=["I", 0],
                L3="I1",
                L2=[5, 9],
                L1=["X", 0],
                ISA=[2, 11],
                L0=[1, 5],
                cycle=15,
                P=[30, 34],
                emission=dict(visit=["甲", 2], operation="H:X", core=2, element="d0", slice=0),
            )
        ]
    if scene == "graph":
        return [
            dict(
                graph=["E", "/blocks/1/operations/0"],
                L4=["E", 0],
                L3="EA",
                L2=[3, 8],
                L1=["X", 0],
                ISA=[2, 9],
                L0=[2, 6],
                cycle=20,
                P=[40, 44],
                emission=dict(visit=["甲", 1], operation="A:X", core=2, element="d0", slice=0),
            )
        ]
    call, visit, op, edge = (0, 1, "F:Play", "EF") if scene == "phase" else (3, 3, "E:Play", "NE")
    return [
        dict(
            L5=[25, 32],
            L4=["E", 0],
            L3=edge,
            L2=[8, 15],
            L1=["Play", 32],
            ISA=[2, pc],
            L0=samples,
            cycle=cycle,
            P=interval,
            emission=dict(visit=["甲", visit], operation=op, core=2, element=element, slice=part),
            extern_return=["甲", call, "E:1"],
        )
        for pc, samples, cycle, interval, element, part in (
            (7, [0, 4], 1003, [2006, 2010], "d1", 0),
            (8, [4, 9], 1005, [2010, 2015], "d1", 1),
            (17, [10, 13], 1011, [2022, 2025], "d0", 0),
        )
    ]


def _link_log(scene, edit):
    from qaiji.core.trace._trace_log import load_trace_log_v2

    identity = _trace_record("甲", "vppu" if edit == "log" else "rtl", terminal="returned")
    visits = {
        "branch": [(0, "E", None), (1, "I", "E1"), (2, "H", "I1")],
        "graph": [(0, "E", None), (1, "A", "BA" if edit == "edge" else "EA")],
        "phase": [(0, "E", None), (1, "F", "EF"), (4, "F", "EF")],
        "direct": [(3, "E", "NE")],
    }[scene]
    events = []
    for ordinal, block, edge in visits:
        item = _events()
        item["visit"].update(ordinal=ordinal, original_block=block, incoming_edge=edge)
        item.update(extern_return=None, clock_shift=[])
        events.append(item)
    targets, emissions = [], []
    if scene in ("phase", "direct"):
        call, visit, op = (0, 1, "F:Play") if scene == "phase" else (3, 3, "E:Play")
        site = "E:2" if edit == "call" else "E:1"
        late = int(edit == "late")
        event = _events()
        result = event["extern_return"]
        result.update(visit=["甲", call], call_site=site, value=1, return_cycle=1003 + late)
        shift = event["clock_shift"][0]
        shift.update(call=["甲", call, site], latency_cycles=1001 + late, shift_cycles=-1 - late)
        events[0].update(extern_return=result, clock_shift=[shift])
        keys = [
            dict(visit=["甲", visit], operation=op, core=2, element=el, slice=part)
            for el, part in (("d1", 0), ("d1", 1), ("d2" if edit == "target" else "d0", 0))
        ]
        if edit == "skip":
            keys = []
        targets.append(keys)
        physical = []
        for key, samples, times in zip(
            keys,
            () if not keys else ([0, 4], [4, 9], [10, 13]),
            ()
            if not keys
            else ([2006, 2010], [2010, 2015], [2022, 2026 if edit == "physical" else 2025]),
            strict=True,
        ):
            row = _segment_record(keys[:2])["physical"][0]
            row.update(emission=_log_ref(key), L0={"samples": samples}, P={"time_ns": times})
            physical.append(row)
        link = dict(
            extern_return=_log_ref(["甲", call, site]),
            emissions=[_log_ref(key) for key in keys],
            skip_reason=None if keys else "未选中",
        )
        emissions.append(dict(schema="qaiji.trace/2", emission_link=link, physical=physical))
    record = dict(schema="qaiji.trace/2", identity=identity, events=events, emissions=emissions)
    return load_trace_log_v2(
        _wire_bytes(record),
        identity_digest=_identity_digest(identity),
        event_digests=[_identity_digest(item) for item in events],
        emission_digests=[_identity_digest(item) for item in emissions],
        targets=targets,
    )


def _link_pairs(scene, direction):
    from itertools import pairwise

    origin = "graph" if scene == "graph" else "L5"
    if direction == "forward":
        chain = [origin, "L4", "L3", "L2", "L1", "ISA", "L0", "emission", "cycle", "P"]
        call = ("extern_return", "emission")
    else:
        chain = ["emission", "L0", "ISA", "L1", "L2", "L3", "L4", origin]
        call = ("emission", "extern_return")
    pairs = list(pairwise(chain))
    if scene in ("phase", "direct"):
        pairs.append(call)
    return pairs


def _link_rows(scene, direction):
    from copy import deepcopy

    rows = []
    for path in _link_paths(scene):
        links = [
            _log_ref([[a, deepcopy(path[a])], [b, deepcopy(path[b])]])
            for a, b in _link_pairs(scene, direction)
        ]
        rows.append(dict(backend="rtl", key=path["emission"], links=links))
    return rows


_LINK_EDITS = {
    "phase.element": "wrong_endpoint element",
    "phase.kind": "wrong_type clock_shift",
    "phase.order": "wrong_order slice",
    "phase.batch": "wrong_visit batch",
    "phase.visit": "wrong_visit ordinal",
    "phase.backend": "wrong_visit backend",
    "phase.log": "wrong_visit backend",
    "graph.edge": "wrong_visit incoming_edge",
    "direct.late": "causality return_cycle",
    "phase.late": "causality return_cycle",
    "phase.digest": "digest forward",
    "graph.pointer": "wrong_endpoint graph",
    "branch.span": "wrong_endpoint L5",
    "phase.end": "wrong_endpoint P",
    "phase.float": "wrong_endpoint cycle",
    "branch.repeat": "duplicate_link forward",
    "graph.extra": "extra_link reverse",
    "phase.short": "missing_link reverse",
    "phase.extra": "extra_link forward",
    "phase.physical": "wrong_endpoint P",
    "phase.target": "wrong_endpoint element",
    "phase.call": "wrong_endpoint call_site",
}


def _edit_links(case, forward, reverse):
    scene, edit, *names = case.split(".")
    first = forward[0]["links"]
    if names:
        links = (forward if edit == "forward" else reverse)[0]["links"]
        a, b = names[0].split("-")
        index = _link_pairs(scene, edit).index((a, b))
        source, target = links.pop(index)["content"]
        assert (source[0], target[0]) == (a, b)
        return "missing_link", names[0]
    if edit == "order":
        assert [r["key"]["slice"] for r in forward] == [0, 1, 0]
        forward[0], forward[1] = forward[1], forward[0]
    elif edit == "backend":
        forward[0]["backend"] = "vppu"
    elif edit == "repeat":
        first.append(first[0])
    elif edit == "extra" and scene == "graph":
        reverse[0]["links"].append(_log_ref([["P", [40, 44]], ["cycle", 20]]))
    elif edit == "short":
        reverse.pop()
    elif edit == "extra":
        forward.append(forward[-1])
    elif edit == "digest":
        first[0]["sha256"] = "0" * 64
    elif edit in ("kind", "batch", "visit", "element", "pointer", "span", "end", "float"):
        ref = first[-1]
        if edit == "kind":
            ref["content"][1] = ["clock_shift", ["甲", 0, "E:1", 2]]
        elif edit == "batch":
            ref["content"][1][1]["visit"][0] = "乙"
        elif edit == "visit":
            ref["content"][1][1]["visit"][1] = 4
        elif edit == "element":
            other = forward[2]["key"]
            assert other == dict(forward[0]["key"], element="d0")
            ref["content"][1][1] = other.copy()
        elif edit == "pointer":
            ref = reverse[0]["links"][-1]
            ref["content"][1][1][1] = "/blocks/0/operations/0"
        elif edit == "span":
            ref = first[0]
            ref["content"][0][1][1] = 13
        elif edit == "end":
            ref = forward[-1]["links"][-2]
            ref["content"][1][1][1] = 2026
        else:
            ref = first[-3]
            ref["content"][1][1] = 1003.0
        ref["sha256"] = _identity_digest(ref["content"])
    return _LINK_EDITS[case].split()


@pytest.mark.parametrize(
    "case",
    [
        "branch.ok",
        "graph.ok",
        "phase.ok",
        "direct.ok",
        *(
            f"{scene}.{direction}.{a}-{b}"
            for scene in ("branch", "phase", "graph")
            for direction in ("forward", "reverse")
            for a, b in _link_pairs(scene, direction)
        ),
        *_LINK_EDITS,
    ],
)
def test_oracle_04(case):
    from qaiji.core.trace._links import verify_links
    from qaiji.core.trace.model import TraceInputError

    scene, edit, *_ = case.split(".")
    log = _link_log(scene, edit)
    anchors = _link_paths(scene)
    forward = _link_rows(scene, "forward")
    reverse = _link_rows(scene, "reverse")
    if scene in ("phase", "direct"):
        assert log["events"][0]["clock_shift"][0]["core"] == 2
        result = log["events"][0]["extern_return"]
        assert (result["visit"] == anchors[0]["emission"]["visit"]) == (scene == "direct")
        assert result["return_cycle"] - anchors[0]["cycle"] == int(edit == "late")
    else:
        assert log["emissions"] == []
        assert all(e["extern_return"] is None for e in log["events"])
    if edit == "ok":
        assert verify_links(log, anchors=anchors, forward=forward, reverse=reverse) is None
        return
    code, field = _edit_links(case, forward, reverse)
    with pytest.raises(TraceInputError) as caught:
        verify_links(log, anchors=anchors, forward=forward, reverse=reverse)
    assert code in str(caught.value)
    assert field in str(caught.value)


def _second_batch(value):
    return json.loads(_wire_bytes(value).decode().replace('"甲"', '"乙"'))


def _checked_batch(record):
    from qaiji.core.trace._trace_log import load_trace_log_v2

    emission = record["emissions"][0]
    link = emission["emission_link"]
    for ref in [link["extern_return"], *link["emissions"]]:
        ref["sha256"] = _identity_digest(ref["content"])
    for row in emission["physical"]:
        row["emission"] = _log_ref(row["emission"]["content"])
    return load_trace_log_v2(
        _wire_bytes(record),
        identity_digest=_identity_digest(record["identity"]),
        event_digests=[_identity_digest(event) for event in record["events"]],
        emission_digests=[_identity_digest(emission)],
        targets=[
            [
                dict(path["emission"], visit=[record["identity"]["execution"]["batch"], 1])
                for path in _link_paths("phase")
            ]
        ],
    )


def _change_partition(case, log, forward, reverse, other):
    direction, part, edit = case.split(".")
    index = int(part)
    rows = forward if direction == "forward" else reverse
    links = rows[index]["links"]
    ref = links[-1]
    if edit in ("batch", "element"):
        endpoint = int(direction == "forward")
        replacement = other[index] if edit == "batch" else rows[2 - index]["key"]
        assert replacement != ref["content"][endpoint][1]
        ref["content"][endpoint][1] = replacement
    elif edit == "site":
        ref["content"][1][1][-1] = "E:2"
    elif edit == "isa":
        ref = links[1]
        ref["content"][1][1][1] = 7
    elif edit == "l0":
        ref = links[5]
        ref["content"][1][1][0] = 9
    elif edit == "digest":
        ref["sha256"] = "0" * 64
        return
    elif edit == "key":
        rows[index]["key"]["visit"][1] = 4
        return
    elif edit == "swap":
        links[0], links[-1] = links[-1], links[0]
        return
    elif edit == "order":
        if direction == "log":
            rows = log["emissions"][0]["emission_link"]["emissions"]
        rows[0], rows[1] = rows[1], rows[0]
        return
    elif edit == "samples":
        log["emissions"][0]["physical"][index]["L0"]["samples"][1] = 14
        return
    elif edit == "missing":
        del log["events"][index]
        return
    else:
        assert edit == "duplicate"
        log["events"].append(log["events"][index])
        return
    ref["sha256"] = _identity_digest(ref["content"])


class TestLinkPartitions:
    @pytest.mark.parametrize(
        "case,reason",
        [
            *(
                (f"{direction}.{part}.{edit}", reason)
                for direction in ("forward", "reverse")
                for part in (0, 2)
                for edit, reason in (
                    ("batch", "wrong_visit batch"),
                    ("element", "wrong_endpoint element"),
                )
            ),
            ("reverse.2.digest", "digest reverse"),
            ("reverse.0.order", "wrong_order slice"),
            ("forward.2.key", "wrong_visit ordinal"),
            ("reverse.2.site", "wrong_endpoint call_site"),
            ("reverse.2.isa", "wrong_endpoint ISA"),
            ("forward.2.l0", "wrong_endpoint L0"),
            ("forward.2.swap", "wrong_order forward"),
            ("log.0.order", "wrong_order slice"),
            ("log.2.samples", "wrong_endpoint L0"),
            ("log.1.missing", "missing_link visit"),
            ("log.1.duplicate", "duplicate_link visit"),
        ],
    )
    def test_oracle_04(self, case, reason):
        from qaiji.core.trace._links import verify_links
        from qaiji.core.trace.model import TraceInputError

        log = _link_log("phase", "ok")
        anchors = _link_paths("phase")
        forward = _link_rows("phase", "forward")
        reverse = _link_rows("phase", "reverse")
        second = _checked_batch(_second_batch(log))
        other = [ref["content"] for ref in second["emissions"][0]["emission_link"]["emissions"]]
        assert [dict(key, visit=["甲", 1]) for key in other] == [row["key"] for row in forward]
        assert [key["visit"] for key in other] == [["乙", 1]] * 3
        assert [(key["element"], key["slice"]) for key in other] == [
            ("d1", 0),
            ("d1", 1),
            ("d0", 0),
        ]
        tables = _second_batch([forward, reverse])
        for table in tables:
            for row in table:
                row["links"] = [_log_ref(ref["content"]) for ref in row["links"]]
        assert (
            verify_links(
                second, anchors=_second_batch(anchors), forward=tables[0], reverse=tables[1]
            )
            is None
        )
        assert verify_links(log, anchors=anchors, forward=forward, reverse=reverse) is None
        _change_partition(case, log, forward, reverse, other)
        if case.startswith("log."):
            log = _checked_batch(log)
        with pytest.raises(TraceInputError) as caught:
            verify_links(log, anchors=anchors, forward=forward, reverse=reverse)
        for field in reason.split():
            assert field in str(caught.value)


def _wave_key(batch, key):
    ordinal, operation, core, element, part = key
    return dict(visit=[batch, ordinal], operation=operation, core=core, element=element, slice=part)


def _wave_reference(batch, values, bit, edit):
    # 按两次调用和输入列出参照。此处不读取待验日志、链接或实发清单。
    schema = "qaiji.trace/2"
    identity = dict(
        schema=schema,
        compilation=dict(
            semantic="1" * 64,
            origin="2" * 64,
            device="3" * 64,
            plugins="4" * 64,
            compile="5" * 64,
            PassTrace={"steps": ["b" * 64, "a" * 64]},
            plan="6" * 64,
        ),
        execution=dict(
            batch=batch,
            plan_sha256="6" * 64,
            backend="rtl",
            build_fingerprint="build-9\n甲",
            input_sha256=("9" if edit == "input" else "7") * 64,
            window=17,
            terminal_state="returned",
        ),
    )

    def reference(content):
        return dict(content=content, sha256=_identity_digest(content))

    def visit(index, block, result):
        position = dict(
            batch=batch,
            ordinal=index,
            original_block=block,
            incoming_edge="N1",
            round=1,
            values={"a": -7, "z": 1},
            frames={"d0": 17, "d1": 131071},
            slot_generation=[2, 0],
        )
        return _identity_digest(
            dict(schema=schema, visit=position, extern_return=result, clock_shift=[])
        )

    targets, events, emissions = [], [], []
    for call, play, value in ((0, 1, values[0]), (3, 4, values[1])):
        result = dict(
            visit=[batch, call],
            call_site="E:1",
            function_id=129 if bit else 131,
            result_type="bit" if bit else "fixed(16,12,signed)",
            value=value,
            request_cycle=2,
            return_cycle=4,
            bound=1000,
            source="外壳",
        )
        events.extend((visit(call, "E", result), visit(play, "F", None)))
        parts = ((0,) if value else ()) if bit else (1, 0)
        keys = [
            dict(
                visit=[batch, play],
                operation="F:X" if bit else "F:Play",
                core=2,
                element="d1",
                slice=part,
            )
            for part in parts
        ]
        targets.append(keys)
        link = dict(
            extern_return=reference([batch, call, "E:1"]),
            emissions=[reference(key) for key in keys],
            skip_reason="未选中" if bit and not value else None,
        )
        physical = [
            dict(
                emission=reference(key),
                L0={"samples": [0, 4]},
                P={"time_ns": [0, 2]},
                readout_source="注入",
                latency=0,
                cavity_assumptions="稳态",
                JC_reference=reference("A"),
                limitations="限制 A",
            )
            for key in keys
        ]
        emissions.append(
            _identity_digest(dict(schema=schema, emission_link=link, physical=physical))
        )
    return dict(
        identity_digest=_identity_digest(identity),
        event_digests=events,
        emission_digests=emissions,
        targets=targets,
    )


def _wave_log(batch, values, bit, edit):
    from qaiji.core.trace._trace_log import load_trace_log_v2

    # 仅刻意修改日志的比较器反例重算摘要和目标。
    altered = edit in ("other", "plan", "site", "wrong", "empty", "early", "late", "call")
    altered = altered or edit.startswith(("function_id.", "result_type."))
    reference = None if altered else _wave_reference(batch, values, bit, edit)
    identity = _trace_record(batch, "vppu" if edit == "other" else "rtl", terminal="returned")
    if edit == "plan":
        identity["compilation"]["plan"] = identity["execution"]["plan_sha256"] = "8" * 64
    if edit == "input":
        identity["execution"]["input_sha256"] = "9" * 64
    events, records, targets = [], [], []
    for ordinal, value in zip((0, 3), values, strict=True):
        site = "E:2" if edit == "site" and ordinal else "E:1"
        event = _events()
        event["visit"].update(batch=batch, ordinal=ordinal)
        result = event["extern_return"]
        result.update(visit=[batch, ordinal], call_site=site, value=value, return_cycle=4)
        if bit:
            result.update(result_type="bit", function_id=129)
        if edit in (f"function_id.{ordinal}", "function_id.all"):
            result["function_id"] = 130
        if edit in (f"result_type.{ordinal}", "result_type.all"):
            result["result_type"] = "fixed(8,0,signed)"
        event["clock_shift"] = []
        play = _events()
        play["visit"].update(batch=batch, ordinal=ordinal + 1, original_block="F")
        play.update(extern_return=None, clock_shift=[])
        events.extend((event, play))
        parts = [0] if bit else [1, 0]
        if not ordinal and edit in ("early", "late"):
            parts = [1] if edit == "early" else [0]
        if (bit and value == 0) or (not ordinal and edit == "empty"):
            parts = []
        keys = [
            dict(
                visit=[batch, ordinal + 1],
                operation="F:X" if bit else "F:Play",
                core=3 if not ordinal and edit == "wrong" else 2,
                element="d1",
                slice=part,
            )
            for part in parts
        ]
        if altered:
            targets.append(keys)
        link = dict(
            extern_return=_log_ref([batch, ordinal, site]),
            emissions=[_log_ref(key) for key in keys],
            skip_reason=None if keys else "未选中",
        )
        physical = [
            dict(_segment_record([key, key])["physical"][0], emission=_log_ref(key)) for key in keys
        ]
        records.append(dict(schema="qaiji.trace/2", emission_link=link, physical=physical))
    if edit == "call":
        events.append(events[-2])
        records.append(records[-1])
        targets.append(targets[-1])
    record = dict(schema="qaiji.trace/2", identity=identity, events=events, emissions=records)
    if reference is None:
        reference = dict(
            identity_digest=_identity_digest(identity),
            event_digests=[_identity_digest(event) for event in events],
            emission_digests=[_identity_digest(row) for row in records],
            targets=targets,
        )
    return load_trace_log_v2(_wire_bytes(record), **reference)


def _check_wave_size(key, interval, kind, count, body):
    start, end = interval
    if end - start != count:
        raise AssertionError((key, "samples", end - start, count))
    size = (0, 8, 16)[kind] * (end - start)
    if len(body) != size:
        raise AssertionError((key, "bytes", size, len(body)))


def _wave_body(key, interval, kind, samples):
    from fractions import Fraction

    from qaiji.core.waveform import ChannelLayout, LayoutRow, WireRecord, dump_wire, load_wire

    layout = ChannelLayout((LayoutRow(0, 1, 2 * 10**9, 0, 0, (0,)),))
    row = WireRecord(0, 0, kind, 0, len(samples) if kind else 2, samples)
    data = dump_wire(layout, (row,), period_ps=Fraction(2000))
    (decoded,) = load_wire(data, layout, period_ps=Fraction(2000))
    assert decoded == row
    # 每个 QW01 片单独编码一段。片头 44 字节，段头 25 字节，尾部摘要 32 字节。
    body = data[44 + 25 : -32]
    _check_wave_size(key, interval, decoded.kind, decoded.sample_count, body)
    return body


def _wave_run(batch, values, bit, edit):
    # 按控制路径列出跳过键。每段独立从零开始计样本。
    sent, skipped = [], []

    def send(key, interval, kind, samples):
        sent.append((key, _wave_body(key, interval, kind, samples)))

    for visit, value in zip((1, 4), values, strict=True):
        if bit:
            key = _wave_key(batch, (visit, "F:X", 2, "d1", 0))
            if not value:
                skipped.append(key)
            if (value and (edit != "lost" or visit == 4)) or edit == "phantom":
                send(key, (0, 4), 1, (1.0, -2.0, 0.5, 4.0))
        else:
            for part in (0, 1):
                fresh = value == 9 and edit != "empty" and (edit != "stale" or part == 1)
                key = _wave_key(batch, (visit, "F:Play", 2, "d1", part))
                iq = ((1.0, -2.0), (0.5, -4.0 if fresh else 4.0), (-1.0, 2.0), (3.0, -0.25))
                send(key, (0, 4), 2, iq)
    for part in (0, 1):
        send(_wave_key(batch, (1, "F:Play", 3, "d1", part)), (0, 2), 1, (2.0, -3.0))
    if edit == "idle":
        send(_wave_key(batch, (1, "F:Idle", 2, "d1", 0)), (0, 2), 0, ())
    last = 3.0 if edit in ("extra", "silent") else -3.0
    send(_wave_key(batch, (1, "F:Play", 2, "d0", 0)), (0, 3), 1, (1.0, 2.0, last))
    if edit == "old":
        sent.append(sent[0])
    if edit == "foreign":
        sent[-1][0]["visit"][0] = "甲"
    return _wave_log(batch, values, bit, edit), sent, skipped


class TestSkippedLinks:
    @pytest.mark.parametrize("case", ["empty", "missing", "bad"])
    def test_oracle_04(self, case):
        from qaiji.core.trace import TraceInputError, verify_links

        log = _link_log("phase", "skip")
        link = log["emissions"][0]["emission_link"]
        assert link["extern_return"]["content"] == ["甲", 0, "E:1"]
        assert link["skip_reason"] == "未选中"
        assert link["emissions"] == log["emissions"][0]["physical"] == []
        if case == "empty":
            assert verify_links(log, anchors=[], forward=[], reverse=[]) is None
            return
        anchors = _link_paths("phase")
        forward = _link_rows("phase", "forward")
        reverse = _link_rows("phase", "reverse")
        reason = "missing_link extern_return {('甲', 0, 'E:1')}."
        if case == "bad":
            del forward[0]["links"]
            reason = "Invalid link record: 'links'"
        with pytest.raises((TraceInputError, KeyError)) as caught:
            verify_links(log, anchors=anchors, forward=forward, reverse=reverse)
        assert type(caught.value) is TraceInputError
        assert str(caught.value) == reason


class TestRunPairing:
    @pytest.mark.parametrize(
        "case",
        [
            "plan",
            "input",
            "function_id.0",
            "function_id.3",
            "function_id.all",
            "result_type.0",
            "result_type.3",
            "result_type.all",
            "sample",
            "buffer",
            "repeat",
            "idle",
        ],
    )
    def test_oracle_04(self, case):
        from qaiji.core.trace import TraceInputError, verify_changes

        before = _wave_run("甲", (1, 1), True, "idle" if case == "idle" else "")
        after = _wave_run("乙", (0, 1), True, case)
        field, _, target = case.partition(".")
        for run, batch, values in ((before, "甲", (1, 1)), (after, "乙", (0, 1))):
            identity = run[0]["identity"]
            execution = identity["execution"]
            assert execution["backend"] == "rtl"
            assert execution["batch"] == batch
            plan = "8" if batch == "乙" and case == "plan" else "6"
            assert identity["compilation"]["plan"] == execution["plan_sha256"] == plan * 64
            assert (
                execution["input_sha256"]
                == ("9" if batch == "乙" and case == "input" else "7") * 64
            )
            for event, ordinal, value in zip(run[0]["events"][::2], (0, 3), values, strict=True):
                result = event["extern_return"]
                assert result["visit"] == [batch, ordinal]
                assert result["call_site"] == "E:1"
                assert result["value"] == value
                edited = batch == "乙" and target in (str(ordinal), "all")
                assert result["function_id"] == (130 if edited and field == "function_id" else 129)
                kind = "fixed(8,0,signed)" if edited and field == "result_type" else "bit"
                assert result["result_type"] == kind
            if case == "idle":
                idle, _ = run[1][-2]
                assert idle["operation"] == "F:Idle"
                assert run[1][-2][1] == b""
        if case in ("input", "idle"):
            assert verify_changes(before, after) == {(1, "F:X", 2, "d1", 0)}
            return
        if case == "sample":
            key, data = before[1][0]
            from struct import pack

            assert (key["operation"], data) == ("F:X", pack("<4d", 1, -2, 0.5, 4))
            before[1][0] = key, "X"
            reason = "sample_bytes"
        elif case == "buffer":
            key, data = after[1][-1]
            after[1][-1] = key, bytearray(data)
            reason = "sample_bytes"
        elif case == "repeat":
            assert after[2] == [_wave_key("乙", (1, "F:X", 2, "d1", 0))]
            after[2].append(dict(after[2][0]))
            reason = "duplicate_skip"
        else:
            reason = "plan_sha256" if case == "plan" else field
        with pytest.raises(TraceInputError) as caught:
            verify_changes(before, after)
        message = str(caught.value)
        assert reason in message
        if target:
            assert repr((3 if target == "3" else 0, "E:1")) in message
        if case in ("sample", "buffer", "repeat"):
            assert ("甲" if case == "sample" else "乙") in message


class TestEmissionChanges:
    @pytest.mark.parametrize(
        "case,reason",
        [
            ("fall", None),
            ("rise", None),
            ("phase", None),
            ("batch", None),
            ("tail", None),
            ("extra", "wrong_change"),
            ("stale", "wrong_change"),
            ("wrong", "wrong_change"),
            ("empty", "empty_link"),
            ("phantom", "skipped_emission"),
            ("lost", "missing_emission"),
            ("old", "duplicate_emission"),
            ("second", "multiple_returns"),
            ("site", "wrong_visit"),
            ("foreign", "wrong_visit"),
            ("late", "missing_link"),
            ("early", "missing_link"),
            ("silent", "wrong_change"),
            ("call", "duplicate_return"),
            ("other", "wrong_visit"),
        ],
        ids=lambda value: str(value),
    )
    def test_oracle_04(self, case, reason):
        from qaiji.core.trace._links import verify_changes
        from qaiji.core.trace.model import TraceInputError

        bit = case in ("fall", "rise", "phantom", "lost")
        if bit:
            left = (int(case in ("fall", "lost")), 1)
            right = (int(case in ("rise", "lost")), 1)
        else:
            left = (-7, -7)
            right = {
                "batch": left,
                "silent": left,
                "tail": (-7, 9),
                "second": (9, 9),
            }.get(case, (9, -7))
        before = _wave_run(
            "甲", left, bit, case if case in ("wrong", "empty", "phantom", "lost", "early") else ""
        )
        after = _wave_run("乙", right, bit, "" if case == "early" else case)
        for run, values in ((before, left), (after, right)):
            log = run[0]
            assert tuple(event["extern_return"]["value"] for event in log["events"][:4:2]) == values
            assert log["events"][1]["visit"]["ordinal"] == 1
            if bit and not values[0]:
                assert log["emissions"][0]["emission_link"]["skip_reason"] == "未选中"
                assert not log["emissions"][0]["physical"]
        if reason:
            with pytest.raises(TraceInputError) as caught:
                verify_changes(before, after)
            assert reason in str(caught.value)
            return
        assert sum(a != b for a, b in zip(left, right, strict=True)) == int(case != "batch")
        visit = 4 if case == "tail" else 1
        expected = {(visit, "F:Play", 2, "d1", 0), (visit, "F:Play", 2, "d1", 1)}
        if case == "batch":
            expected = set()
        if bit:
            expected = {(1, "F:X", 2, "d1", 0)}
        assert verify_changes(before, after) == expected


# 根摘要和目录来自独立手列的演练包。不能用待验清单生成封存值。
_EVIDENCE_ROOT = "59154b8c2f692f56a1fa3445d995097433570fa80e088ddb559317b89460f29e"
_EVIDENCE_AXES = ("row", "fr", "ac", "criterion", "capability")


def _evidence_hash(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256(raw.encode()).hexdigest()


def _evidence_seal():
    header = {
        "schema": "m8.evidence/1",
        "mode": "rehearsal",
        "batch": "甲二",
        "build": "989de62df4eb2fd9766c6cc33194e7fa6a72ae2933f5c755281d5dc47321f9e6",
        "plan": "ff02b2a95fe58215006fd556ce8457b9357f73be1e369275480b81bbd759f0e8",
        "steps": "9c639862b1d0fdf4f1c894a105706a504eb38fe5d56cd8994e7db86a08e70b64",
    }
    rows = [
        (
            "S2/oracle",
            "positive",
            "qaiji.cfg/1",
            "e61b9f584dbe27741cef6e9ee440831d7d94470c0871b0871541f0308916efea",
            ["S2"],
            ["FR-32"],
            ["AC-37"],
            ["branch"],
            ["evaluate"],
        ),
        (
            "S7/prefix",
            "pending",
            "qaiji.cfg/1",
            "080a9ed428559ef602668b4c00f114f1a11c3f6b02a435f0bdc154578e4d7f22",
            ["S7"],
            ["FR-40"],
            ["AC-48"],
            ["cursor"],
            ["evaluate"],
        ),
        (
            "S9/target",
            "reject",
            "qaiji.cfg/1",
            "590889dc55511f13405a5aecbfa941793c15547b3140873d030fb0a83d3144ca",
            ["S9"],
            ["FR-28", "FR-30"],
            ["AC-33", "AC-35"],
            ["target"],
            ["reject"],
        ),
        (
            "AC-44/cert",
            "control",
            "1.1",
            "39cd17163da39bd60adc455234e460940758bf1873cfc4bf5784cb18d65c1509",
            ["AC-44"],
            ["FR-38"],
            ["AC-44"],
            ["legacy"],
            ["reject"],
        ),
        (
            "AC-44/program",
            "control",
            "0.8.4",
            "035437875f0ed4a0826b8a29cec1daf6a902762cb186d7cf63a30de205bf4c49",
            ["AC-44"],
            ["FR-38"],
            ["AC-44"],
            ["legacy"],
            ["reject"],
        ),
    ]
    catalog = {
        path: [kind, version, digest, dict(zip(_EVIDENCE_AXES, axes, strict=True))]
        for path, kind, version, digest, *axes in rows
    }
    return {"header": header, "catalog": catalog, "root": _EVIDENCE_ROOT}


def _evidence_fixture():
    a, b, c, d, e = "S2/oracle", "S7/prefix", "S9/target", "AC-44/cert", "AC-44/program"
    samples = {
        a: dict(
            kind="positive",
            version="qaiji.cfg/1",
            input=[1, 1],
            expected=["E1", "I1", "HJ"],
            environment="隔离",
            first_difference=None,
        ),
        b: dict(
            kind="pending",
            version="qaiji.cfg/1",
            input=[1],
            expected="missing_input",
            environment="隔离",
            first_difference="measurements[1]",
        ),
        c: dict(
            kind="reject",
            version="qaiji.cfg/1",
            input={"E1": "Z"},
            expected="reject",
            environment="reader",
            first_difference="edges.E1.target",
            reason="dangling_target",
        ),
        d: dict(
            kind="control",
            version="1.1",
            input={"required": ["unknown"]},
            expected="reject",
            environment="reader",
            first_difference="required",
            mutation="certificate",
            hit=True,
            expected_reason="unknown required",
            actual_reason="unknown required",
        ),
        e: dict(
            kind="control",
            version="0.8.4",
            input={"required": ["new"]},
            expected="reject",
            environment="reader",
            first_difference="required",
            mutation="program",
            hit=True,
            expected_reason="exactly keys",
            actual_reason="exactly keys",
        ),
    }
    for item in samples.values():
        item["input_digest"] = _evidence_hash(item["input"])
        item["digest"] = _evidence_hash(item)

    # 分别列出两个方向。S9 有两个验收键。旧读者的两个样例共享需求。
    forward = {
        "row": {"AC-44": [d, e], "S7": [b], "S2": [a], "S9": [c]},
        "fr": {"FR-38": [d, e], "FR-32": [a], "FR-28": [c], "FR-30": [c], "FR-40": [b]},
        "ac": {"AC-37": [a], "AC-48": [b], "AC-33": [c], "AC-35": [c], "AC-44": [d, e]},
        "criterion": {"legacy": [d, e], "target": [c], "cursor": [b], "branch": [a]},
        "capability": {"evaluate": [a, b], "reject": [c, d, e]},
    }
    reverse = {
        a: dict(
            row=["S2"], fr=["FR-32"], ac=["AC-37"], criterion=["branch"], capability=["evaluate"]
        ),
        b: dict(
            row=["S7"], fr=["FR-40"], ac=["AC-48"], criterion=["cursor"], capability=["evaluate"]
        ),
        c: dict(
            row=["S9"],
            fr=["FR-28", "FR-30"],
            ac=["AC-33", "AC-35"],
            criterion=["target"],
            capability=["reject"],
        ),
        d: dict(
            row=["AC-44"], fr=["FR-38"], ac=["AC-44"], criterion=["legacy"], capability=["reject"]
        ),
        e: dict(
            row=["AC-44"], fr=["FR-38"], ac=["AC-44"], criterion=["legacy"], capability=["reject"]
        ),
    }
    manifest = dict(
        schema="m8.evidence/1",
        mode="rehearsal",
        batch="甲二",
        samples=samples,
        plan=_evidence_hash(["entry", "visit"]),
        steps=_evidence_hash(["parse", "evaluate"]),
        build=_evidence_hash("qaiji-only"),
        index=dict(by_requirement=forward, by_evidence=reverse),
    )
    return manifest, _evidence_seal()


_EVIDENCE_CHANGES = {
    "samples.S9/target.reason": "",
    "samples.AC-44/cert.hit": False,
    "samples.AC-44/program.hit": 1,
    "samples.AC-44/program.actual_reason": "other",
    "samples.AC-44/program.mutation": "certificate",
    "samples.S2/oracle.environment": "",
    "samples.S2/oracle.input": [0],
    "samples.S7/prefix.first_difference": "",
    "samples.S7/prefix.expected": "returned",
}


def _evidence_cases():
    yield "pass-root", "root"
    yield "stale-root", "root"
    yield "formal-mode", "mode"
    doc, seal = _evidence_fixture()
    for field in ("samples", "index", *seal["header"]):
        yield f"drop-{field}", field
    for field in seal["header"]:
        yield f"change-{field}", field
    for name in seal["catalog"]:
        path = f"samples.{name}"
        yield f"drop-{path}", path
        for field in doc["samples"][name]:
            yield f"drop-{path}.{field}", f"{path}.{field}"
        for field in ("kind", "version", "digest", "input_digest"):
            yield f"change-{path}.{field}", f"{path}.{field}"
    for path in _EVIDENCE_CHANGES:
        first = {
            "samples.S2/oracle.input": "samples.S2/oracle.input_digest",
            "samples.S7/prefix.expected": "root",
        }.get(path, path)
        yield f"change-{path}", first
    for side, table in doc["index"].items():
        yield f"drop-index.{side}", f"index.{side}"
        for key, row in table.items():
            path = f"index.{side}.{key}"
            yield f"drop-{path}", path
            for token, refs in row.items():
                leaf = f"{path}.{token}"
                yield f"drop-{leaf}", leaf
                for ref in refs:
                    yield f"remove-{ref}-{leaf}", leaf
    for path in ("index.by_requirement.fr.FR-38", "index.by_evidence.S9/target.ac"):
        for edit in ("extra", "duplicate", "swap"):
            yield f"{edit}-{path}", path
    yield "both-index.by_requirement.fr.FR-30", "index.by_requirement.fr.FR-30"
    for path in ("samples.S2/stray", "index.by_requirement.fr.extra", "index.by_evidence.S2/stray"):
        yield f"extra-{path}", path


def _edit_evidence(doc, seal, case):
    edit, _, path = case.partition("-")
    if edit == "pass":
        return
    if edit == "stale":
        seal["root"] = "0" * 64
        return
    if edit == "formal":
        seal["header"]["mode"] = "formal"
        return
    if edit == "remove":
        ref, path = path.split("-index.")
        path = "index." + path
    node = doc
    *keys, field = path.split(".")
    for key in keys:
        node = node[key]
    if edit == "drop":
        del node[field]
    elif edit == "change":
        values = {
            "schema": "m8.evidence/2",
            "mode": "formal",
            "batch": "乙三",
            "version": "old",
            "kind": "other",
        }
        node[field] = _EVIDENCE_CHANGES.get(path, values.get(field, "f" * 64))
    elif edit == "remove":
        node[field].remove(ref)
    elif edit == "both":
        del node[field]
        doc["index"]["by_evidence"]["S9/target"]["fr"].remove("FR-30")
    elif edit == "swap":
        node[field][-1] = "AC-48" if field == "ac" else "S7/prefix"
    elif edit == "duplicate":
        node[field].append(node[field][0])
    else:
        assert edit == "extra"
        if field == "S2/stray":
            node[field] = node["S2/oracle"].copy()
        elif field == "extra":
            node[field] = ["S2/oracle"]
        else:
            node[field].append("unknown")
    if path.startswith("samples.") and len(keys) == 2 and field != "digest":
        del node["digest"]
        node["digest"] = _evidence_hash(node)


class TestEvidenceManifest:
    @pytest.mark.parametrize(
        ("case", "first"), [pytest.param(case, first, id=case) for case, first in _evidence_cases()]
    )
    def test_oracle_04(self, case, first):
        from qaiji.core.trace._evidence import verify_evidence
        from qaiji.core.trace.model import TraceInputError

        manifest, seal = _evidence_fixture()
        assert _evidence_hash(manifest) == _EVIDENCE_ROOT
        assert manifest["index"]["by_requirement"]["fr"]["FR-38"] == ["AC-44/cert", "AC-44/program"]
        assert manifest["index"]["by_evidence"]["S9/target"]["fr"] == ["FR-28", "FR-30"]
        _edit_evidence(manifest, seal, case)
        if case == "pass-root":
            assert verify_evidence(manifest, seal) == _EVIDENCE_ROOT
            return
        assert _evidence_hash(manifest) != _EVIDENCE_ROOT or seal != _evidence_seal()
        with pytest.raises(TraceInputError) as caught:
            verify_evidence(manifest, seal)
        assert str(caught.value).split()[0] == first


class TestPublicExports:
    """按旧清单和各定义模块的约定检查公开名称。"""

    @pytest.mark.parametrize(
        ("package", "legacy", "sources"),
        [
            (
                "program",
                (
                    "PROGRAM_SCHEMA_VERSION ExperimentMetadata ProgramCall ProgramIR "
                    "ProgramIRV1 ProgramIf ProgramValidationError QuantumInvocation "
                    "ResultOutput compute_kernel_ref dump_program load_program "
                    "validate_program"
                ).split(),
                {
                    "cfg": "CFG_VERSION GraphError Region Block Edge ControlFlowGraph".split(),
                    "graph_codec": (
                        "dump_graph load_graph canonical_graph canonical_bytes semantic_id "
                        "SourceLink GraphIndex index_graph"
                    ).split(),
                    "origin": "index_program".split(),
                    "flow": "check_values reaching_definitions".split(),
                    "call": "ExternCall FunctionSpec BoundCall bind_calls".split(),
                },
            ),
            (
                "trace",
                (
                    "CERTIFICATE_SCHEMA TOLERANCES_SCHEMA TRACE_LOG_SCHEMA Assumptions "
                    "Comparison Exclusion PreservationCertificate ResultLatency "
                    "SymbolicLevel ToleranceEntry ToleranceSource ToleranceTable TraceEvent "
                    "TraceInputError TraceLog TraceSource check_certificate "
                    "dump_certificate dump_integer_sequence dump_tolerances dump_trace_log "
                    "load_certificate load_tolerances load_trace_log numerical_verdict_of "
                    "sequence_delta verify_declared_limits"
                ).split(),
                {
                    "_identity": "Compilation Execution TraceIdentity read_identity partition".split(),
                    "_events": "VisitEvents read_events read_emissions".split(),
                    "_certificate": (
                        "read_certificate certificate_status dump_certificate_v2 "
                        "load_certificate_v2"
                    ).split(),
                    "_trace_log": "dump_trace_log_v2 load_trace_log_v2".split(),
                    "_links": "verify_links verify_changes".split(),
                    "_evidence": "verify_evidence".split(),
                },
            ),
            (
                "waveform",
                (
                    "WAVEFORM_SCHEMA Channel Segment TransformRecord WaveformContractError "
                    "WaveformDiagnostic WaveformIR dump_waveform load_waveform sample_count "
                    "sample_digests sample_envelope sample_play waveform_id"
                ).split(),
                {
                    "layout": (
                        "LayoutError LayoutRow ChannelLayout dump_layout layout_digest "
                        "load_layout PortGrid LayoutBinding"
                    ).split(),
                    "wire": (
                        "WireError WireRecord dump_wire load_wire MigratedSegment migrate_segment"
                    ).split(),
                    "replay": "ReplayError dump_replay load_replay load_stream verify_replay".split(),
                },
            ),
        ],
        ids=["program", "trace", "waveform"],
    )
    def test_oracle_04(self, package, legacy, sources):
        from importlib import import_module

        import qaiji
        import qaiji.core

        module = import_module(f"qaiji.core.{package}")
        added = {name for names in sources.values() for name in names}
        exported = module.__all__
        assert set(exported) == set(legacy) | added
        assert len(exported) == len(set(exported))
        if package == "waveform":
            assert [name for name in exported if name in legacy] == legacy

        for source, names in sources.items():
            owner = import_module(f"{module.__name__}.{source}")
            for name in names:
                assert getattr(module, name, None) is getattr(owner, name), name
                assert not hasattr(qaiji, name), name
                assert not hasattr(qaiji.core, name), name


class TestInstalledPackage:
    def test_oracle_04(self, tmp_path: Path) -> None:
        """在独立环境安装 wheel。检查全部 Python 文件和子包的实际导入路径。"""
        import os
        import shutil
        import tomllib

        def digests(package: Path) -> dict[Path, str]:
            return {
                path.relative_to(package): sha256(path.read_bytes()).hexdigest()
                for path in package.rglob("*.py")
            }

        root = Path(__file__).resolve().parents[2]
        expected = digests(root / "src/qaiji")
        tree = tmp_path / "tree"
        shutil.copytree(root / "src", tree / "src", ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("pyproject.toml", "README.md"):
            shutil.copy2(root / name, tree / name)

        # 副本没有 Git 标签。沿用源码的版本占位值，避免构建改写预期字节。
        project = tomllib.loads((tree / "pyproject.toml").read_text(encoding="utf-8"))
        version = project["tool"]["poetry"]["version"]
        subprocess.run(
            ["uv", "build", "--wheel", "--python", sys.executable],
            cwd=tree,
            env={**os.environ, "POETRY_DYNAMIC_VERSIONING_BYPASS": version},
            check=True,
            timeout=90,
        )
        (wheel,) = (tree / "dist").glob("*.whl")
        env = tmp_path / "env"
        python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        subprocess.run(
            ["uv", "venv", "--python", sys.executable, env], cwd=tmp_path, check=True, timeout=30
        )
        subprocess.run(
            ["uv", "pip", "install", "--python", python, wheel],
            cwd=tmp_path,
            check=True,
            timeout=90,
        )
        (installed,) = env.glob("**/site-packages/qaiji")
        assert digests(installed) == expected, "Installed package digest mismatch"

        probe = """
import json
from qaiji.core import program, trace, waveform
print(json.dumps([program.__file__, trace.__file__, waveform.__file__]))
"""
        origins = subprocess.check_output(
            [python, "-I", "-B", "-c", probe], cwd=tmp_path, text=True, timeout=30
        )
        for name, origin in zip(("program", "trace", "waveform"), json.loads(origins), strict=True):
            assert Path(origin).resolve() == installed / "core" / name / "__init__.py"


class TestTraceLogInputs:
    @pytest.mark.parametrize(
        ("case", "expected"),
        [
            pytest.param(f"{side}.{name}", message, id=f"{side}.{name}")
            for name, sides, message in (
                ("subtype", "d", "document keys must be strings."),
                ("integer", "d", "document keys must be strings."),
                ("event_digests", "dl", "event_digests must contain 3 entries."),
                ("emission_digests", "dl", "emission_digests must contain 2 entries."),
                ("targets", "dl", "targets must contain 2 entries."),
                ("bad_emissions", "dl", "emissions must be an array."),
            )
            for side in sides
        ],
    )
    def test_oracle_03(self, case, expected):
        from qaiji.core.trace import TraceInputError, dump_trace_log_v2, load_trace_log_v2

        class Label(str):
            pass

        side, field = case.split(".")
        record, targets = _log_document("base")
        evidence = dict(
            identity_digest=_identity_digest(record["identity"]),
            event_digests=[_identity_digest(item) for item in record["events"]],
            emission_digests=[_identity_digest(item) for item in record["emissions"]],
            targets=targets,
        )
        fields = ("event_digests", "emission_digests", "targets")
        assert [len(evidence[key]) for key in fields] == [3, 2, 2]
        if field == "subtype":
            record = {Label(k) if k == "schema" else k: v for k, v in record.items()}
            assert any(type(k) is Label for k in record)
        elif field == "integer":
            record[7] = False
        elif field == "bad_emissions":
            record["emissions"] = {}
            evidence["emission_digests"] = []
        else:
            assert type(evidence[field]) is list
            evidence[field] = tuple(evidence[field])

        actual = None
        try:
            if side == "d":
                dump_trace_log_v2(record, **evidence)
            else:
                load_trace_log_v2(_wire_bytes(record), **evidence)
        except TraceInputError as exc:
            actual = str(exc)
        assert actual == expected


class TestEvidenceInputs:
    @pytest.mark.parametrize(
        ("case", "expected"),
        [
            pytest.param("empty", "catalog must contain evidence.", id="empty"),
            pytest.param(
                "badjson", "samples.S2/oracle.input must contain JSON data.", id="badjson"
            ),
            pytest.param(
                "leaf",
                "index.by_requirement.fr.FR-38 must list string references.",
                id="leaf",
            ),
        ],
    )
    def test_oracle_04(self, case, expected):
        from qaiji.core.trace import TraceInputError, verify_evidence

        manifest, seal = _evidence_fixture()
        assert verify_evidence(manifest, seal) == _EVIDENCE_ROOT
        if case == "empty":
            seal["catalog"].clear()
        elif case == "badjson":
            manifest["samples"]["S2/oracle"]["input"] = set()
        else:
            manifest["index"]["by_requirement"]["fr"]["FR-38"] = [0]

        actual = None
        try:
            verify_evidence(manifest, seal)
        except TraceInputError as exc:
            actual = str(exc)
        assert actual == expected


class TestWaveBodies:
    @pytest.mark.parametrize(
        "case,bit,left,right",
        [
            ("fall", True, (1, 1), (0, 1)),
            ("rise", True, (0, 1), (1, 1)),
            ("phase", False, (-7, -7), (9, -7)),
            ("tail", False, (-7, -7), (-7, 9)),
            ("batch", False, (-7, -7), (-7, -7)),
            ("idle", True, (1, 1), (0, 1)),
            ("input", True, (1, 1), (0, 1)),
        ],
    )
    def test_oracle_04(self, case, bit, left, right):
        from struct import pack

        for batch, values in (("甲", left), ("乙", right)):
            edit = case if batch == "乙" or case == "idle" else ""
            log, sent, skipped = _wave_run(batch, values, bit, edit)
            expected = []
            for visit, value in ((1, values[0]), (4, values[1])):
                if bit:
                    if value:
                        expected.append(((visit, "F:X", 2, "d1", 0), pack("<4d", 1, -2, 0.5, 4)))
                else:
                    q = -4 if value == 9 else 4
                    body = pack("<8d", 1, -2, 0.5, q, -1, 2, 3, -0.25)
                    expected.extend(((visit, "F:Play", 2, "d1", i), body) for i in (0, 1))
            expected.extend(((1, "F:Play", 3, "d1", i), pack("<2d", 2, -3)) for i in (0, 1))
            if case == "idle":
                expected.append(((1, "F:Idle", 2, "d1", 0), b""))
            expected.append(((1, "F:Play", 2, "d0", 0), pack("<3d", 1, 2, -3)))
            assert sent == [(_wave_key(batch, key), body) for key, body in expected]
            assert all(type(body) is bytes for _, body in sent)
            skip = [_wave_key(batch, (1, "F:X", 2, "d1", 0))] if bit and not values[0] else []
            assert skipped == skip
            for record in log["emissions"]:
                for row in record["physical"]:
                    assert row["L0"]["samples"] == [0, 4]


class TestWaveReferences:
    @pytest.mark.parametrize("batch", ["甲", "乙"])
    @pytest.mark.parametrize(
        "edit,source,reason",
        [
            ("core", "_log_ref", "emission_link.emissions missing_link:"),
            ("identity", "_trace_record", "digest differs from the trace identity digest."),
            ("event", "_events", "digest differs from the visit digest."),
            ("physical", "_segment_record", "digest differs from the emission digest."),
        ],
    )
    def test_oracle_04(self, monkeypatch, batch, edit, source, reason):
        from qaiji.core.trace import TraceInputError

        values = (-7, -7)
        log, sent, _ = _wave_run(batch, values, False, "batch")
        assert [row["emission"]["content"]["slice"] for row in log["emissions"][0]["physical"]] == [
            1,
            0,
        ]
        assert [key["slice"] for key, _ in sent if key["core"] == 3] == [0, 1]
        original = globals()[source]
        changes = []
        visits = iter((0, 1, 3, 4))

        def change(*args, **kwargs):
            if edit == "core":
                key = args[0]
                if isinstance(key, dict) and key["visit"] == [batch, 1] and key["core"] == 2:
                    key["core"] = 3
                    changes.append(key["slice"])
            row = original(*args, **kwargs)
            if edit == "identity":
                row["execution"]["window"] = 18
                changes.append(18)
            if edit == "event" and next(visits) == 3:
                row["visit"]["incoming_edge"] = "N2"
                changes.append(3)
            if edit == "physical" and not changes:
                row["physical"][0]["latency"] = 1
                changes.append(1)
            return row

        monkeypatch.setitem(globals(), source, change)
        with pytest.raises(TraceInputError) as caught:
            _wave_run(batch, values, False, "batch")
        assert changes == {"core": [1, 0], "identity": [18], "event": [3], "physical": [1]}[edit]
        if edit == "core":
            assert str(caught.value).startswith(reason)
        else:
            assert str(caught.value) == reason


class TestWaveSizes:
    @pytest.mark.parametrize(
        "batch,point,kind,count,expected,actual",
        [
            ("甲", (1, "F:X", 2, "d1", 0), 1, 4, 32, 31),
            ("乙", (4, "F:Play", 2, "d1", 1), 2, 4, 64, 63),
            ("甲", (1, "F:Idle", 2, "d1", 0), 0, 2, 0, 1),
            ("乙", (1, "F:Play", 3, "d1", 0), 1, 2, 3, 2),
        ],
    )
    def test_oracle_04(self, batch, point, kind, count, expected, actual):
        key = _wave_key(batch, point)
        bit = point[1] != "F:Play"
        values = (1, 1) if bit else (-7, -7)
        _, sent, _ = _wave_run(batch, values, bit, "idle" if bit else "batch")
        (body,) = [data for item, data in sent if item == key]
        assert len(body) == count * kind * 8
        interval = (0, count)
        _check_wave_size(key, interval, kind, count, body)
        if point[2] == 3:
            interval = (0, 3)
            field = "samples"
        else:
            body = body[:-1] if body else b"x"
            field = "bytes"
        with pytest.raises(AssertionError) as caught:
            _check_wave_size(key, interval, kind, count, body)
        assert caught.value.args[0] == (key, field, expected, actual)
