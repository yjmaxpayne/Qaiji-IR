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
from pathlib import Path

import pytest

import qaiji

_ROOT = Path(__file__).resolve().parents[2]
_DOCS = Path("doc/source")
# 每个公开模块的接口页。
_PAGES = {
    "qaiji.core.program": "api/program.rst",
    "qaiji.core.pulse": "api/pulse.rst",
    "qaiji.core.semantics.interpreter": "api/semantics.rst",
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


def _codes() -> set[str]:
    """从源码收集诊断代码。不从文档推导预期。"""
    found = set()
    for name in _CODED:
        for node in ast.walk(ast.parse((_ROOT / "src/qaiji" / name).read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            function = getattr(node.func, "id", getattr(node.func, "attr", ""))
            values = [item.value for item in node.keywords if item.arg == "code"]
            if function in ("GraphError", "_fail"):
                values += node.args[:1]
            found |= {
                item.value
                for item in values
                if isinstance(item, ast.Constant) and re.fullmatch(r"[a-z0-9_]+", str(item.value))
            }
    return found


def _mentions(text: str, name: str) -> bool:
    return (
        re.search(rf"(?<![\w.]){re.escape(name)}(?!\w)|\.{re.escape(name)}(?!\w)", text) is not None
    )


def _audit(root: Path) -> list[tuple[str, int, str]]:
    """返回过期语句的文件与行号，以及缺少条目的名字。缺项的行号为 0。"""
    found = []
    pages = {path.relative_to(root): path.read_text(encoding="utf-8") for path in _files(root)}
    for path, text in pages.items():
        for number, line in enumerate(text.splitlines(), 1):
            found += [(str(path), number, old) for old in _STALE if re.search(old, line)]
    for module, page in _PAGES.items():
        text = pages[_DOCS / page]
        names = importlib.import_module(module).__all__
        found += [(page, 0, name) for name in names if not _mentions(text, name)]
    whole = "\n".join(text for path, text in pages.items() if path.is_relative_to(_DOCS))
    found += [("diagnostics", 0, code) for code in sorted(_codes()) if f"``{code}``" not in whole]
    return found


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
        ("api/semantics.rst", "observe"),
        ("api/program.rst", "ExternCall"),
        ("api/waveform.rst", "migrate_segment"),
    ],
)
def test_docsq_01_lost_name(copy: Path, page: str, name: str) -> None:
    """审计报出没有条目的公开名。"""
    _replace(copy / _DOCS / page, name, "other")
    assert _audit(copy) == [(page, 0, name)]


def test_docsq_01_codes(copy: Path) -> None:
    """审计报出没有说明的诊断代码。代码取自源码。"""
    assert {"region_crossing", "l4_count", "wire_invalid", "layout_invalid"} <= _codes()
    for path in _files(copy):
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("``region_crossing``", "``other``"), encoding="utf-8")
    assert _audit(copy) == [("diagnostics", 0, "region_crossing")]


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
    text = (root / _DOCS / "getting-started/control-flow.rst").read_text(encoding="utf-8")
    blocks = re.findall(r"^\.\. testcode:: control-flow\n\n((?:   .*\n|\n)+)", text, re.M)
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
    found[name] = [module.__file__, sorted(module.__all__)]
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
    expected = {name: sorted(importlib.import_module(name).__all__) for name in _PAGES}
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
    for module in map(importlib.import_module, modules):
        values = (getattr(module, name) for name in module.__all__)
        errors |= {v for v in values if isinstance(v, type) and issubclass(v, Exception)}
    assert len(errors) > 15
    assert {
        error.__name__ for error in errors if not issubclass(error, qaiji.QaijiIRError)
    } == set()
    graph = importlib.import_module("qaiji.core.program").GraphError
    # 已有代码用 ValueError 捕获图错误。
    assert issubclass(graph, ValueError)
