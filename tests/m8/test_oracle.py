# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""在独立进程按手列路径检查图求值。"""

import json
import subprocess
import sys
from hashlib import sha256
from pathlib import Path

import pytest
from tests.m8.test_graph import _nested_branch

from qaiji.core.program.graph_codec import dump_graph

# 绕开根包的解析器依赖。子进程只接收图、输入记录和观察窗。
_WORKER = """
import json, sys, types
from pathlib import Path

package = sys.modules["qaiji"] = types.ModuleType("qaiji")
package.__path__ = [sys.argv[1]]
from qaiji.core.program.graph_codec import load_graph
from qaiji.core.program.flow import check_values
import qaiji.core.semantics

document, bits, window = json.load(sys.stdin)
graph = load_graph(document.encode())
check_values(graph)
reads = []
def stream():
    for bit in bits:
        reads.append(bit)
        yield bit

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
visits = evaluate(graph, stream(), window)
roots = {name.partition(".")[0] for name in sys.modules}
extra = sorted(roots - sys.stdlib_module_names - {"qaiji", "__main__"})
print(json.dumps([extra, files, visits, reads]))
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


@pytest.mark.parametrize("path", ["0", "10", "11"])
def test_oracle_01(path: str, tmp_path: Path) -> None:
    """用原边和逐块快照检查两级条件。跳过内层时保留尾位。"""
    graph = dump_graph(_nested_branch())
    assert (
        sha256(graph).hexdigest()
        == "e2ab01c6109918abb35858df617f1e468a4ff52365259f40095eab5b3866cd1a"
    )
    bits = list(map(int, path))
    record = [*bits, 1] if path == "0" else bits
    root = Path(__file__).resolve().parents[2] / "src" / "qaiji"
    child = subprocess.run(
        [sys.executable, "-I", "-B", "-S", "-c", _WORKER, str(root)],
        cwd=tmp_path,
        input=json.dumps([graph.decode(), record, 7]),
        text=True,
        capture_output=True,
        check=False,
    )
    assert child.returncode == 0, child.stderr
    modules, files, visits, reads = json.loads(child.stdout)
    assert modules == []
    assert files == []
    assert len(visits) == len(_EXPECTED[path])
    for expected, actual in zip(_EXPECTED[path], visits, strict=True):
        location = (expected[0], expected[1], expected[2])
        assert actual[2] == expected[2], location
        assert actual[6] == expected[6], location
        assert actual[3:5] == expected[3:5], location
        assert actual[7] == expected[7], location
        assert json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), location
    assert reads == bits
