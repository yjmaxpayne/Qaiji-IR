# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""把发布文档与公开名、诊断代码和现有能力逐项比较。"""

from __future__ import annotations

import ast
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import qaiji
from qaiji.codec.graph import build_graph, parse_graph, parse_graph_document
from qaiji.core.classical_expr import BitType
from qaiji.core.program import (
    Block,
    Edge,
    FunctionSpec,
    GraphError,
    Region,
    canonical_bytes,
    dump_graph,
    load_graph,
)
from qaiji.core.pulse._frames import FrameState, phase_word
from qaiji.core.semantics.interpreter import observe

_ROOT = Path(__file__).resolve().parents[2]
_DOCS = Path("doc/source")
# 每个公开模块的接口页。
_L3_PAGE = "api/hybrid_control.rst"
_PAGES = {
    "qaiji.codec.graph": _L3_PAGE,
    "qaiji.core.program": "api/program.rst",
    "qaiji.core.pulse": "api/pulse.rst",
    "qaiji.core.semantics.interpreter": _L3_PAGE,
    "qaiji.core.trace": "api/trace.rst",
    "qaiji.core.waveform": "api/waveform.rst",
}
# 抛出诊断代码的模块。代码是 GraphError 或 _fail 的首个参数，或关键字参数 code。
_CODED = (
    "codec/graph.py",
    "core/program/call.py",
    "core/program/cfg.py",
    "core/program/flow.py",
    "core/program/graph_codec.py",
    "core/program/origin.py",
    "core/pulse/_frames.py",
    "core/semantics/interpreter.py",
    "core/waveform/layout.py",
    "core/waveform/replay.py",
    "core/waveform/wire.py",
)
# 现有能力已否定的旧说法。
_STALE = (
    r"未公开导出图类型",
    r"未提供内部图的执行接口",
    r"内部控制流图",
    r"不支持外部调用",
    r"编译器 IR 中没有找到循环",
    r"does not support external calls",
)


def _codes() -> tuple[set[str], set[str]]:
    """从源码收集 GraphError 的代码与其余代码。不从文档推导预期。"""
    graph: set[str] = set()
    others: set[str] = set()
    for name in _CODED:
        for node in ast.walk(ast.parse((_ROOT / "src/qaiji" / name).read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            function = getattr(node.func, "id", getattr(node.func, "attr", ""))
            values = [item.value for item in node.keywords if item.arg == "code"]
            if function in ("GraphError", "_fail"):
                values += node.args[:1]
            target = graph if function == "GraphError" else others
            target |= {
                item.value
                for item in values
                if isinstance(item, ast.Constant) and re.fullmatch(r"[a-z0-9_]+", str(item.value))
            }
    return graph, others


def _mentions(text: str, name: str) -> bool:
    return (
        re.search(rf"(?<![\w.]){re.escape(name)}(?!\w)|\.{re.escape(name)}(?!\w)", text) is not None
    )


def _audit(root: Path) -> list[tuple[str, int, str]]:
    """返回过期语句的文件与行号，以及缺少条目的名字。缺项的行号为 0。"""
    found = []
    pages = {path.relative_to(root): path.read_text(encoding="utf-8") for path in _files(root)}
    for path, text in pages.items():
        lines = [*text.splitlines(), ""]
        for number, (line, after) in enumerate(pairwise(lines), 1):
            # 一条语句可以跨两行。中文在换行处没有空格，英文有一个空格。
            joined = f"{line}{after.strip()}\n{line} {after.strip()}"
            found += [
                (str(path), number, old)
                for old in _STALE
                if re.search(old, line) or (re.search(old, joined) and not re.search(old, after))
            ]
    for module, page in _PAGES.items():
        text = pages[_DOCS / page]
        if module == "qaiji.core.program":
            # 该模块同时导出 L5 程序与 L3 控制流图。图类型的条目在 L3 页。
            text += pages[_DOCS / _L3_PAGE]
        entries = set(re.findall(rf"^ *\.\. auto\w+:: {re.escape(module)}\.(\w+)$", text, re.M))
        if re.search(rf"^ *\.\. automodule:: {re.escape(module)}$", text, re.M):
            entries |= set(_names(module))
        # 自动条目没有说明用途，因此正文也须写出每个名字。
        found += [
            (page, 0, name)
            for name in _names(module)
            if name not in entries or not _mentions(text, name)
        ]
    graph, others = _codes()
    rows = re.findall(r"^   \* - ``(\w+)``$", pages[_DOCS / "api/graph_errors.rst"], re.M)
    found += [("api/graph_errors.rst", 0, code) for code in sorted(graph ^ set(rows))]
    text = pages[_DOCS / "api/waveform.rst"]
    found += [("api/waveform.rst", 0, code) for code in sorted(others) if f"``{code}``" not in text]
    return found


def _names(module: str) -> list[str]:
    """返回模块声明的公开名。没有声明时，返回模块自己定义的公开函数。"""
    values = importlib.import_module(module)
    if hasattr(values, "__all__"):
        return list(values.__all__)
    return [
        name
        for name, value in vars(values).items()
        if not name.startswith("_") and callable(value) and value.__module__ == module
    ]


def _files(root: Path) -> list[Path]:
    return [root / "README.md", root / "README_EN.md", *sorted((root / _DOCS).rglob("*.rst"))]


@pytest.fixture
def copy(tmp_path: Path) -> Path:
    """复制文档。负控只改副本。"""
    shutil.copytree(_ROOT / _DOCS, tmp_path / _DOCS)
    for name in ("README.md", "README_EN.md"):
        shutil.copy2(_ROOT / name, tmp_path / name)
    return tmp_path


def _replace(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_docsq_01() -> None:
    """文档没有过期语句，并写出每个公开名和诊断代码。"""
    assert _audit(_ROOT) == []


@pytest.mark.parametrize("old", ["本包不支持外部调用。", "It does not support external calls."])
def test_docsq_01_old_claim(copy: Path, old: str) -> None:
    """审计报出旧能力声明的文件与行号。"""
    page = copy / _DOCS / "core-concepts/hybrid-control.rst"
    lines = page.read_text(encoding="utf-8").splitlines()
    page.write_text("\n".join([*lines[:9], old, *lines[9:]]) + "\n", encoding="utf-8")
    found = _audit(copy)
    assert [item[:2] for item in found] == [(str(_DOCS / "core-concepts/hybrid-control.rst"), 10)]


@pytest.mark.parametrize(
    ("page", "name"),
    [
        (_L3_PAGE, "observe"),
        ("api/program.rst", "validate_program"),
        ("api/waveform.rst", "migrate_segment"),
    ],
)
def test_docsq_01_lost_name(copy: Path, page: str, name: str) -> None:
    """审计报出没有条目的公开名。"""
    _replace(copy / _DOCS / page, name, "other")
    assert _audit(copy) == [(page, 0, name)]


def test_docsq_01_codes(copy: Path) -> None:
    """审计报出没有说明的诊断代码。代码取自源码。"""
    graph, others = _codes()
    assert {"region_crossing", "l4_count", "missing_input"} <= graph
    assert others == {"layout_invalid", "legacy_binding_missing", "stream_order", "wire_invalid"}
    # 其他页面仍写有 missing_input。它不能代替诊断页中的条目。
    page = copy / _DOCS / "api/graph_errors.rst"
    text = page.read_text(encoding="utf-8")
    start = text.index("   * - ``missing_input``")
    page.write_text(text[:start] + text[text.index("   * - ", start + 9) :], encoding="utf-8")
    _replace(copy / _DOCS / "api/waveform.rst", "``stream_order``", "``other``")
    assert _audit(copy) == [
        ("api/graph_errors.rst", 0, "missing_input"),
        ("api/waveform.rst", 0, "stream_order"),
    ]


def test_docsq_01_extra_code(copy: Path) -> None:
    """审计报出源码中没有的诊断代码。"""
    row = "   * - ``no_such_code``\n     - 含义。\n"
    page = copy / _DOCS / "api/graph_errors.rst"
    page.write_text(page.read_text(encoding="utf-8").rstrip("\n") + "\n" + row, encoding="utf-8")
    assert _audit(copy) == [("api/graph_errors.rst", 0, "no_such_code")]


_SOURCE = 'OPENQASM 3.0;\ninclude "stdgates.inc";\n'
_WIDE = _SOURCE + "qubit[1] q;\nbit[1] m;\nm = measure q;\n"
_LOOP = _SOURCE + "qubit q;\nbit m;\nm = measure q;\nwhile (m) { x q; m = measure q; }\n"
_CALL = (
    _SOURCE + "extern decode(bit) -> bit;\nqubit q;\nbit m;\nbit r;\n"
    "for int i in [0:1] { m = measure q; r = decode(m); if (r) x q; }\n"
)


@pytest.mark.parametrize(
    ("case", "code", "text"),
    [
        ("value", "merge_type", "取值超出类型的范围"),
        ("frame", "invalid_operation", "播放没有相位字的帧"),
        ("return", "missing_input", "返回值不足"),
        ("document", "extern_argument", "没有给出函数表"),
        ("second", "call_limit", "同一轮发出第二次调用"),
        ("untracked", "undefined_value", "帧不在追踪帧表中"),
        ("phases", "result_range", "相位表不是两项"),
        ("index", "index_range", "多位寄存器没有给出下标"),
        ("bit", "index_range", "带宽度声明的经典寄存器（例如 ``bit[1]``）没有给出下标"),
        ("width", "invalid_size", "不是正整数字面量"),
        ("condition", "invalid_condition", "不是位与 0 或 1 的等值比较"),
        ("reversed-if", "invalid_condition", "次序不是位在左、0 或 1 在右"),
        ("reversed-while", "invalid_condition", "次序不是位在左、0 或 1 在右"),
        ("terminator", "misplaced_terminator", "终结指令写在操作表中"),
        ("entry", "region_crossing", "程序入口所在的子区没有声明该入口"),
        ("type", "unknown_type", "规范化时变量的类型未知"),
    ],
)
def test_docsq_01_meaning(case: str, code: str, text: str) -> None:
    """诊断页写明的情形实际得到该代码，并写在该代码的一行中。"""
    functions = {"decode": FunctionSpec(129, "v1", (0,), BitType(), 2000)}
    table: dict[str, Any] = {"functions": functions, "version": "v1"}
    loop, call = parse_graph(_LOOP), parse_graph(_CALL, **table)
    first = loop.blocks[[block.id for block in loop.blocks].index(loop.entry)]
    play = replace(first, operations=(*first.operations, ("Play", "d0")))
    played = replace(loop, blocks=tuple(play if b is first else b for b in loop.blocks))
    entry = {"round": 0}
    twice = _SOURCE + "extern decode(bit) -> bit;\nqubit q;\nbit m;\nbit r;\nbit s;\n"
    twice += "m = measure q;\nr = decode(m);\ns = decode(m);\n"
    end = ("return", ())
    root, inner = Region("root", None, ("b",), ("c",)), Region("s", "root", (), ("e",))
    blocks = (Block("b", "s", (), (), ("jump",)), Block("c", "root", (), (), end))
    only = (Region("root", None, ("c",), ("c",)),)
    # 图在构造时受检，因此须一次给出全部字段。
    empty: dict[str, Any] = {"edges": (), "variables": (), "result_signature": ()}
    simple = replace(loop, entry="c", regions=only, blocks=blocks[1:], **empty)
    function = SimpleNamespace(function=functions["decode"])
    result: Any = SimpleNamespace(request=SimpleNamespace(bound=function), value=1)
    section: Any = SimpleNamespace(tracked_frames=(("d0", "r"),))
    run = {
        "second": lambda: observe(parse_graph(twice, **table), [1], window=4, returns=[1], **table),
        "untracked": lambda: FrameState(section, {}).reset("d9"),
        "phases": lambda: phase_word(result, {}),
        "index": lambda: parse_graph(_SOURCE + "qubit[2] q;\nx q;\n"),
        "bit": lambda: parse_graph(_WIDE),
        "width": lambda: parse_graph(_SOURCE + "qubit[1+1] q;\n"),
        "condition": lambda: parse_graph(_LOOP.replace("(m)", "(m == 2)")),
        "reversed-if": lambda: parse_graph(_LOOP.partition("while")[0] + "if (1 == m) x q;\n"),
        "reversed-while": lambda: parse_graph(_LOOP.replace("(m)", "(1 == m)")),
        "terminator": lambda: replace(simple, blocks=(Block("c", "root", (), (end,), None),)),
        "entry": lambda: replace(
            simple,
            entry="b",
            regions=(root, inner),
            blocks=blocks,
            edges=(Edge("e", "b", "c", None),),
        ),
        "type": lambda: canonical_bytes(replace(simple, variables=(("v", "other"),))),
        "value": lambda: observe(loop, [2], window=4),
        "frame": lambda: observe(played, [0], window=4),
        "return": lambda: observe(call, [1, 1], window=4, entry_values=entry, **table),
        "document": lambda: parse_graph_document(dump_graph(call), entry_values=entry),
    }[case]
    with pytest.raises(GraphError) as error:
        run()
    page = (_ROOT / _DOCS / "api/graph_errors.rst").read_text(encoding="utf-8")
    row = page.partition(f"   * - ``{code}``\n")[2].partition("   * - ")[0]
    # 该情形只写在这一行。写在其他代码下也是错误。
    assert (error.value.code, text in row, page.count(text)) == (code, True, 1)
    # 同一输入补上缺少的内容后可以执行。
    FrameState(section, {}).reset("d0")
    assert canonical_bytes(simple)
    assert observe(played, [0], window=4, initial_frames={"d0": 5}).status == "returned"
    build_graph(load_graph(dump_graph(call)), entry_values=entry, **table)


def test_docsq_01_accepted() -> None:
    """给出经典寄存器的下标，或把位写在左侧，图入口就接受。单比特量子寄存器可以省略下标。"""
    graph = parse_graph(_WIDE.replace("m = ", "m[0] = "))
    assert graph.variables == (("m[0]", "bit"),)
    for bit in (0, 1):
        loop = parse_graph(_LOOP.replace("(m)", f"(m == {bit})"))
        conditions = {b.terminator[1] for b in loop.blocks if b.terminator[0] == "branch"}
        assert conditions == {("eq", "m", bit)}
    page = (_ROOT / _DOCS / "api/graph_errors.rst").read_text(encoding="utf-8")
    row = page.partition("   * - ``index_range``\n")[2].partition("   * - ")[0]
    assert "``qubit[1]`` 可以省略下标" in row


def test_docsq_03_declarations() -> None:
    """含外部调用的两区域文档须给出变量的声明区域，程序页写明此要求。"""
    table: dict[str, Any] = {
        "functions": {"decode": FunctionSpec(129, "v1", (0,), BitType(), 2000)},
        "version": "v1",
    }
    source = _SOURCE + "extern decode(bit) -> bit;\nqubit q;\nbit m;\nbit r;\n"
    graph = parse_graph(source + "m = measure q;\nr = decode(m);\nif (r) x q;\n", **table)
    entering = next(edge for edge in graph.edges if edge.label == 1)
    leaving = next(edge for edge in graph.edges if edge.source == entering.target)
    # 把条件体移入子区。
    inner = Region("s", "root", (entering.target,), (leaving.id,))
    blocks = tuple(
        replace(block, region="s") if block.id == entering.target else block
        for block in graph.blocks
    )
    nested = replace(graph, regions=(*graph.regions, inner), blocks=blocks)
    document = dump_graph(nested)
    with pytest.raises(GraphError) as error:
        build_graph(load_graph(document), **table)
    assert (error.value.code, error.value.location) == ("scope_escape", "declarations.m")
    declarations = {"m": "root", "r": "root"}
    assert build_graph(load_graph(document), declarations=declarations, **table) == nested
    page = (_ROOT / _DOCS / _L3_PAGE).read_text(encoding="utf-8")
    section = page.partition("\n读取与检查图\n")[2].partition("\n参考解释器\n")[0]
    text = "文档含多个区域时，还须用 ``declarations`` 给出各变量的声明区域。"
    assert (section.count(text), page.count(text)) == (1, 1)


@pytest.mark.parametrize(
    "lines", [("本包不支持", "外部调用。"), ("It does not support", "external calls.")]
)
def test_docsq_01_split_claim(copy: Path, lines: tuple[str, str]) -> None:
    """审计报出跨两行的旧能力声明，并给出首行。"""
    page = copy / "README.md"
    text = page.read_text(encoding="utf-8")
    page.write_text("\n".join([*lines, text]), encoding="utf-8")
    assert [item[:2] for item in _audit(copy)] == [("README.md", 1)]


def test_docsq_01_lost_entry(copy: Path) -> None:
    """正文提到一个名字，不能代替它的接口条目。"""
    page = copy / _DOCS / _L3_PAGE
    _replace(page, ".. autofunction:: qaiji.core.semantics.interpreter.observe\n", "")
    assert "``observe``" in page.read_text(encoding="utf-8")
    assert _audit(copy) == [(_L3_PAGE, 0, "observe")]


# 八层 IR：概念页与入门页的文件名、接口页与统一名称。顺序与核心概念一致。
_LAYERS = (
    ("waveform", "api/waveform.rst", "L0 采样波形"),
    ("pulse", "api/pulse.rst", "L1 脉冲"),
    ("native-schedule", "api/native.rst", "L2 原生调度"),
    ("hybrid-control", _L3_PAGE, "L3 混合控制"),
    ("semantics", "api/semantics.rst", "L4 操作语义"),
    ("program", "api/program.rst", "L5 程序"),
    ("physical", "api/physical.rst", "P 动力学"),
    ("trace", "api/trace.rst", "T 轨迹与保持证书"),
)
_SITE = "https://yjmaxpayne.github.io/Qaiji-IR/"


def _page_problems(docs: Path) -> list[tuple[str, str]]:
    """返回缺页、标题不统一，以及目录缺层或次序不符的页面。"""
    found = []
    for name, api, title in _LAYERS:
        starts = {
            f"core-concepts/{name}.rst": title,
            f"getting-started/{name}.rst": f"{title}：",
            api: f"{title}接口",
        }
        for page, start in starts.items():
            path = docs / page
            first = path.read_text(encoding="utf-8").splitlines()[0] if path.is_file() else ""
            if not first.startswith(start):
                found.append((page, first))
    stems = [row[0] for row in _LAYERS]
    trees = {
        "core-concepts/index.rst": stems,
        "getting-started/index.rst": stems,
        "api/index.rst": [Path(row[1]).stem for row in _LAYERS],
    }
    for page, names in trees.items():
        tree = (docs / page).read_text(encoding="utf-8").rpartition(".. toctree::")[2]
        if [line.strip() for line in tree.splitlines() if line.strip() in names] != names:
            found.append((page, "order"))
    return found


def _link_problems(root: Path) -> list[tuple[str, str]]:
    """返回 README 中的相对文档链接、没有源文件的在线链接，以及不完整的教程列表。"""
    found = []
    for name in ("README.md", "README_EN.md"):
        text = (root / name).read_text(encoding="utf-8")
        # PyPI 页面不解析仓库内的相对链接。
        found += [(name, link) for link in re.findall(r"\]\((doc/[^)]*)\)", text)]
        links = list(dict.fromkeys(re.findall(rf"{re.escape(_SITE)}([\w/-]+)\.html", text)))
        found += [(name, link) for link in links if not (root / _DOCS / f"{link}.rst").is_file()]
        tutorials = [
            link.partition("/")[2] for link in links if link.startswith("getting-started/")
        ]
        if [link for link in tutorials if link != "installation"] != [row[0] for row in _LAYERS]:
            found.append((name, "tutorials"))
    return found


def test_docsq_04_layers() -> None:
    """每层都有概念、入门与接口页，名称与顺序统一。README 链接到在线文档。"""
    assert _page_problems(_ROOT / _DOCS) == []
    assert _link_problems(_ROOT) == []


@pytest.mark.parametrize(
    ("page", "old", "new", "expected"),
    [
        (
            "doc/source/getting-started/trace.rst",
            "T 轨迹与保持证书：",
            "轨迹：",
            ("getting-started/trace.rst", "轨迹：记录与检查"),
        ),
        (
            "doc/source/getting-started/index.rst",
            "   quickstart\n   waveform\n",
            "   quickstart\n",
            ("getting-started/index.rst", "order"),
        ),
        ("README.md", f"{_SITE}core-concepts/pulse.html", "doc/x.rst", ("README.md", "doc/x.rst")),
        (
            "README_EN.md",
            f"{_SITE}core-concepts/trace.html",
            f"{_SITE}no.html",
            ("README_EN.md", "no"),
        ),
        ("README.md", f"{_SITE}getting-started/trace.html", _SITE, ("README.md", "tutorials")),
    ],
)
def test_docsq_04_control(
    copy: Path, page: str, old: str, new: str, expected: tuple[str, str]
) -> None:
    """改名、漏层、相对链接、断链与缺教程各自只报出一项。"""
    _replace(copy / page, old, new)
    assert [*_page_problems(copy / _DOCS), *_link_problems(copy)] == [expected]


# 格式的限制，以及写明它们的页面。
_LIMITS = {
    "api/waveform.rst": (
        "旧段的 f64le 样本逐位复制",
        "不能拆回各端口",
        "旧文档仍可读取",
    ),
    "api/trace.rst": ("上文的值类型和读写入口保留原有版本限制", "读者拒收未知能力"),
}


def _missing_limits(root: Path) -> list[tuple[str, str]]:
    pages = {page: (root / _DOCS / page).read_text(encoding="utf-8") for page in _LIMITS}
    return [
        (page, text) for page, texts in _LIMITS.items() for text in texts if text not in pages[page]
    ]


@pytest.mark.parametrize("text", [None, "不能拆回各端口", "读者拒收未知能力"])
def test_docsq_02(copy: Path, text: str | None) -> None:
    """接口页写明旧格式的限制。缺少任何一条时报出该页。"""
    if text is None:
        assert _missing_limits(_ROOT) == []
        return
    (page,) = [page for page, texts in _LIMITS.items() if text in texts]
    _replace(copy / _DOCS / page, text, "")
    assert _missing_limits(copy) == [(page, text)]


def _named(path: Path) -> set[str]:
    """返回功能一节中用反引号标出的标识符与格式名。"""
    text = path.read_text(encoding="utf-8")
    section = re.split(r"^## ", text, flags=re.M)[1]
    return set(re.findall(r"`([A-Za-z_][\w./]*)`", section))


def test_docsq_02_readme(copy: Path) -> None:
    """两份 README 列出相同的名字，并包含控制流图、外部调用与新格式。"""
    chinese, english = _ROOT / "README.md", copy / "README_EN.md"
    necessary = {"ControlFlowGraph", "ExternCall", "observe", "ChannelLayout", "load_replay"}
    necessary |= {"load_trace_log_v2", "load_certificate_v2", "qaiji.codec.graph"}
    assert necessary - _named(chinese) == set()
    assert _named(chinese) ^ _named(english) == set()
    _replace(english, "`ExternCall`", "an external call")
    assert _named(chinese) - _named(english) == {"ExternCall"}


def _examples(root: Path) -> str:
    """返回控制流入门页中全部可执行的代码。"""
    text = (root / _DOCS / "getting-started/hybrid-control.rst").read_text(encoding="utf-8")
    blocks = re.findall(r"^\.\. testcode:: hybrid-control\n\n((?:   .*\n|\n)+)", text, re.M)
    assert len(blocks) == 2
    return "\n".join(re.sub(r"^   ", "", block, flags=re.M) for block in blocks)


def test_docsq_02_example(copy: Path) -> None:
    """循环与外部调用的示例可以执行，其断言能发现不同的结果。"""
    code = _examples(_ROOT)
    exec(compile(code, "control-flow", "exec"), {})
    for old, new in (("[1, 1, 0]", "[1, 0]"), ("returns=[1, 0]", "returns=[0, 1]")):
        assert code.count(old) == 1
        with pytest.raises(AssertionError):
            exec(compile(code.replace(old, new), "control-flow", "exec"), {})


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """在副本中先构建源码包，再由它构建安装包，并返回解压后的目录。"""
    uv = shutil.which("uv")
    if uv is None:
        pytest.fail("uv is required to build the package")
    folder = tmp_path_factory.mktemp("package")
    tree = folder / "tree"
    shutil.copytree(_ROOT / "src", tree / "src", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(_ROOT / name, tree / name)
    env = os.environ | {"POETRY_DYNAMIC_VERSIONING_BYPASS": "0.0.0"}
    command = [uv, "build", "--python", sys.executable, "--out-dir", str(folder / "dist")]
    done = subprocess.run(command, cwd=tree, env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    (archive,) = (folder / "dist").glob("*.whl")
    assert len(list((folder / "dist").glob("*.tar.gz"))) == 1
    with zipfile.ZipFile(archive) as content:
        content.extractall(folder / "content")
    return folder / "content"


# 在独立进程中只从给定目录导入，并报告每个模块的来源与公开名。
_IMPORT = """
import importlib, json, sys
sys.path.insert(0, sys.argv[1])
found = {}
for name in sys.argv[2:]:
    module = importlib.import_module(name)
    values = getattr(module, "__all__", None) or [
        key
        for key, value in vars(module).items()
        if key[0] != "_" and callable(value) and value.__module__ == name
    ]
    found[name] = [module.__file__, sorted(values)]
print(json.dumps(found))
"""


def _imported(folder: Path) -> tuple[dict[str, list[str]], str]:
    """返回从该目录导入的公开名，以及导入失败的原因。"""
    command = [sys.executable, "-I", "-B", "-c", _IMPORT, str(folder), *_PAGES]
    done = subprocess.run(command, capture_output=True, text=True, cwd=folder)
    if done.returncode:
        return {}, done.stderr.strip().splitlines()[-1]
    names = {}
    for module, (file, exported) in json.loads(done.stdout).items():
        # 工作树也在解释器的路径上，因此须检查来源。
        assert Path(file).is_relative_to(folder), file
        names[module] = exported
    return names, ""


def test_docsq_03(package: Path, tmp_path: Path) -> None:
    """安装包可以独立导入。缺少外部调用模块时，导入失败并给出该模块。"""
    names, error = _imported(package)
    assert error == ""
    assert "ExternCall" in names["qaiji.core.program"]
    shutil.copytree(package, tmp_path / "broken")
    (tmp_path / "broken/qaiji/core/program/call.py").unlink()
    names, error = _imported(tmp_path / "broken")
    assert (names, "qaiji.core.program.call" in error) == ({}, True)


def test_docsq_03_names(package: Path) -> None:
    """安装包与源码有相同的文件和公开名。"""
    names, _ = _imported(package)
    expected = {name: sorted(_names(name)) for name in _PAGES}
    assert names == expected
    files = {
        str(path.relative_to(root)): path.read_bytes()
        for root in (package, _ROOT / "src")
        for path in root.rglob("*")
        if path.is_file() and path.suffix in (".py", ".typed") and path.name != "version.py"
    }
    for name, data in files.items():
        assert (name, (package / name).read_bytes()) == (name, data)
        assert (_ROOT / "src" / name).is_file(), name


def test_docsq_01_errors() -> None:
    """各子包导出的异常都继承 QaijiIRError，因此捕获基类就能处理全部错误。"""
    modules = [*_PAGES, "qaiji", "qaiji.core.classical_expr", "qaiji.core.native"]
    modules += ["qaiji.core.physical", "qaiji.core.program_native"]
    errors = set()
    for module in modules:
        values = (getattr(importlib.import_module(module), name) for name in _names(module))
        errors |= {v for v in values if isinstance(v, type) and issubclass(v, Exception)}
    assert len(errors) > 15
    assert {
        error.__name__ for error in errors if not issubclass(error, qaiji.QaijiIRError)
    } == set()
    graph = importlib.import_module("qaiji.core.program").GraphError
    # 已有代码用 ValueError 捕获图错误。
    assert issubclass(graph, ValueError)
