# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""按独立封存的目录和根摘要检查样例清单。"""

from __future__ import annotations

import json
from hashlib import sha256
from typing import Any

from qaiji.core.trace.model import TraceInputError, _text

_AXES = ("row", "fr", "ac", "criterion", "capability")


def _digest(path: str, value: Any) -> str:
    try:
        data = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        )
        return sha256(data.encode()).hexdigest()
    except (TypeError, ValueError) as exc:
        raise TraceInputError(f"{path} must contain JSON data.") from exc


def _object(path: str, value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TraceInputError(f"{path} must be an object.")
    return value


def _match(path: str, actual: Any, expected: Any) -> None:
    if actual != expected:
        raise TraceInputError(f"{path} differs from the reference.")


def _keys(path: str, data: dict[str, Any], expected: set[str]) -> None:
    for key in sorted(expected - data.keys()):
        raise TraceInputError(f"{path}.{key} is missing.")
    for key in data.keys() - expected:
        raise TraceInputError(f"{path}.{key} is unexpected.")


def _header(manifest: dict[str, Any], header: dict[str, Any]) -> None:
    _match("schema", manifest.get("schema"), "m8.evidence/1")
    for field in ("schema", "mode", "batch", "plan", "steps", "build"):
        _text(field, manifest.get(field))
        _match(field, manifest[field], header.get(field))


def _control(path: str, item: dict[str, Any], mutations: set[str]) -> None:
    for field in ("mutation", "expected_reason", "actual_reason"):
        _text(f"{path}.{field}", item.get(field))
    if item["mutation"] in mutations:
        raise TraceInputError(f"{path}.mutation repeats a previous edit.")
    mutations.add(item["mutation"])
    if item.get("hit") is not True:
        raise TraceInputError(f"{path}.hit must be true.")
    _match(f"{path}.actual_reason", item["actual_reason"], item["expected_reason"])


def _samples(manifest: dict[str, Any], catalog: dict[str, Any]) -> None:
    samples = _object("samples", manifest.get("samples"))
    _keys("samples", samples, set(catalog))
    mutations: set[str] = set()
    for name, (kind, version, digest, _) in catalog.items():
        path = f"samples.{name}"
        item = _object(path, samples[name])
        _match(f"{path}.kind", item.get("kind"), kind)
        _match(f"{path}.version", item.get("version"), version)
        for field in ("input", "expected", "first_difference"):
            if field not in item:
                raise TraceInputError(f"{path}.{field} is missing.")
        _text(f"{path}.environment", item.get("environment"))
        if kind != "positive":
            _text(f"{path}.first_difference", item["first_difference"])
        if kind == "reject":
            _text(f"{path}.reason", item.get("reason"))
        if kind == "control":
            _control(path, item, mutations)
        _match(f"{path}.input_digest", item.get("input_digest"), digest)
        _match(f"{path}.input_digest", _digest(f"{path}.input", item["input"]), digest)
        content = {k: v for k, v in item.items() if k != "digest"}
        _match(f"{path}.digest", item.get("digest"), _digest(path, content))


def _references(path: str, table: Any, expected: dict[str, dict[str, list[str]]]) -> None:
    actual = _object(path, table)
    _keys(path, actual, set(expected))
    for key, entries in expected.items():
        row = _object(f"{path}.{key}", actual[key])
        _keys(f"{path}.{key}", row, set(entries))
        for token, refs in entries.items():
            leaf = f"{path}.{key}.{token}"
            values = row[token]
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise TraceInputError(f"{leaf} must list string references.")
            _match(leaf, sorted(values), sorted(refs))


def _index(manifest: dict[str, Any], catalog: dict[str, Any]) -> None:
    index = _object("index", manifest.get("index"))
    _keys("index", index, {"by_requirement", "by_evidence"})
    forward: dict[str, dict[str, list[str]]] = {axis: {} for axis in _AXES}
    reverse = {}
    for name, (_, _, _, axes) in catalog.items():
        _keys(f"catalog.{name}", axes, set(_AXES))
        reverse[name] = axes
        for axis in _AXES:
            for token in axes[axis]:
                forward[axis].setdefault(token, []).append(name)
    _references("index.by_requirement", index["by_requirement"], forward)
    _references("index.by_evidence", index["by_evidence"], reverse)


def verify_evidence(manifest: dict[str, Any], seal: dict[str, Any]) -> str:
    """逐项检查清单。调用者须提供独立封存的可信目录、批次头和根摘要。

    Args:
        manifest: 样例与需求索引清单。
        seal: 可信记录。含 header、catalog 和 root。

    Returns:
        清单的根摘要。

    Raises:
        TraceInputError: 目录为空或清单与封存依据不符。
        KeyError: 封存记录缺少必需的键。
    """
    _header(manifest, seal["header"])
    catalog = seal["catalog"]
    if not catalog:
        raise TraceInputError("catalog must contain evidence.")
    _samples(manifest, catalog)
    _index(manifest, catalog)
    root = _digest("root", manifest)
    _match("root", root, seal["root"])
    return root
