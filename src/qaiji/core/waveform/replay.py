# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""回放清单的规范字节和基础字段。包外的验证方负责提供可信根。"""

from __future__ import annotations

import json
import re
from fractions import Fraction
from hashlib import sha256
from typing import Any

from qaiji.core._codec import canonical_json, json_pointer
from qaiji.core.waveform.errors import _fail
from qaiji.core.waveform.layout import ChannelLayout, layout_digest
from qaiji.core.waveform.wire import WireError, WireRecord, load_wire

_FIELDS = frozenset(
    {
        "schema",
        "program",
        "execution",
        "slice",
        "previous_sha256",
        "absolute_base_cycle",
        "period_ps",
        "terminal_state",
        "slice_sha256",
        "binding",
        "ports",
        "sequence_emission_bijection",
        "origins",
        "adapter_version",
        "quantization",
        "carrier",
        "resets",
        "ordered_transforms",
        "sampling_transforms",
        "step_input_output_sha256",
        "sample_sha256",
        "target_word_sha256",
        "external_root_sha256",
    }
)
_ESCAPES = {
    r"\b": r"\u0008",
    r"\f": r"\u000c",
    r"\n": r"\u000a",
    r"\r": r"\u000d",
    r"\t": r"\u0009",
}


class ReplayError(WireError):
    """field 指出错误字段。根错误用空串。字节偏移从零开始。"""

    def __init__(self, message: str, field: str = "", offset: int = 0) -> None:
        self.field = field
        super().__init__(f"{message} Field=/{field}.", offset)


def _check_value(value: object, path: str) -> None:
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ReplayError("Expected a string key.", path[1:])
            _check_value(item, json_pointer(path, key))
    elif type(value) is list:
        for index, item in enumerate(value):
            _check_value(item, json_pointer(path, index))
    elif type(value) not in (int, str, bool, type(None)):
        raise ReplayError("Expected a JSON value without floating-point numbers.", path[1:])


def _check_manifest(doc: object) -> None:
    if type(doc) is not dict:
        raise ReplayError("Expected a manifest object.")
    _check_value(doc, "")
    if missing := _FIELDS - doc.keys():
        raise ReplayError("Missing a required field.", min(missing))
    if extra := doc.keys() - _FIELDS:
        raise ReplayError("Unexpected field.", min(extra))
    if doc["schema"] != "qaiji.replay/1":
        raise ReplayError("Unsupported manifest version.", "schema")
    index = doc["slice"]
    if type(index) is not int or index < 0:
        raise ReplayError("Expected a nonnegative slice number.", "slice")
    base = doc["absolute_base_cycle"]
    if type(base) is not str or not re.fullmatch(r"0|[1-9][0-9]*", base):
        raise ReplayError("Expected an unsigned decimal string.", "absolute_base_cycle")
    period = doc["period_ps"]
    if type(period) is not list or len(period) != 2:
        raise ReplayError("Expected a rational pair.", "period_ps")
    if any(type(x) is not int or x <= 0 for x in period):
        raise ReplayError("Expected two positive integers.", "period_ps")


def dump_replay(manifest: object) -> bytes:
    """将 qaiji.replay/1 字典写成规范 UTF-8 字节。

    absolute_base_cycle 使用任意精度十进制串。
    period_ps 依次给出皮秒数的分子和分母。
    字段集合、基础字段或 JSON 值无效时抛出 ReplayError。
    """
    try:
        _check_manifest(manifest)
        text = canonical_json(manifest).decode()
    except (RecursionError, ValueError) as exc:
        raise ReplayError("Invalid JSON value.") from exc
    # 一次匹配一个转义序列，保留字符串中的字面反斜线。
    return re.sub(r"\\.", lambda m: _ESCAPES.get(m[0], m[0]), text).encode()


def _first_difference(left: bytes, right: bytes) -> int:
    for index, (a, b) in enumerate(zip(left, right, strict=False)):
        if a != b:
            return index
    return min(len(left), len(right))


def load_replay(data: bytes) -> dict[str, object]:
    """从规范字节读取清单字典。格式或基础字段无效时抛出 ReplayError。"""
    if type(data) is not bytes:
        raise ReplayError("Expected manifest bytes.")
    try:
        text = data.decode()
        manifest: dict[str, object] = json.loads(text)
    except UnicodeDecodeError as exc:
        raise ReplayError("Expected UTF-8.", offset=exc.start) from exc
    except json.JSONDecodeError as exc:
        offset = len(text[: exc.pos].encode())
        raise ReplayError("Invalid JSON.", offset=offset) from exc
    except (RecursionError, ValueError) as exc:
        raise ReplayError("Invalid JSON value.") from exc
    # 规范编码中每个键只出现一次。逐字节比较也能发现重复键。
    canonical = dump_replay(manifest)
    if canonical != data:
        raise ReplayError("Expected canonical JSON.", offset=_first_difference(canonical, data))
    return manifest


_LINKS = "sequence_emission_bijection"


def _check_links(doc: dict[str, Any], expected: dict[str, Any], count: int) -> None:
    """按段序检查每个实发键和来源。"""
    index = doc["slice"]
    for field in (_LINKS, "origins"):
        path = f"/{index}/{field}"
        values = doc[field]
        if type(values) is not list:
            _fail("wire_invalid", path, "Expected a list of entries.")
        if len(values) != count:
            _fail(
                "wire_invalid",
                f"{path}/{min(count, len(values))}",
                "Expected one entry per record.",
            )
        reference = expected[field]
        if type(reference) is not list:
            _fail("wire_invalid", path, "Expected a list of reference entries.")
        if len(reference) != count:
            _fail(
                "wire_invalid",
                f"{path}/{min(count, len(reference))}",
                "Expected one reference per record.",
            )
        seen: set[bytes] = set()
        for sequence, value in enumerate(values):
            item = f"{path}/{sequence}"
            if field == _LINKS:
                _check_key(value, item, sequence, index, seen)
            if canonical_json(value) != canonical_json(reference[sequence]):
                _fail("wire_invalid", item, "The entry differs from the reference.")


def _check_key(value: Any, path: str, sequence: int, index: int, seen: set[bytes]) -> None:
    """键包含访问、操作、核、元件和片号。"""
    match value:
        case [number, [_, _, _, _, part] as key] if type(number) is int and number == sequence:
            if type(part) is not int or part != index:
                _fail("wire_invalid", path, "The key refers to a different slice.")
            token = canonical_json(key)
            if token in seen:
                _fail("wire_invalid", path, "Duplicate emission key.")
            seen.add(token)
        case _:
            _fail("wire_invalid", path, "Expected a sequence number and a key with five fields.")


def _check_identity(
    doc: dict[str, Any], expected: dict[str, Any], layout: ChannelLayout, raw: bytes
) -> None:
    index = doc["slice"]
    grids = sorted([port, row.hz, row.origin_ps] for row in layout.rows for port in row.ports)
    if canonical_json(doc["ports"]) != canonical_json(grids):
        _fail("wire_invalid", f"/{index}/ports", "The port table differs from the layout.")
    match doc["binding"]:
        case [_, _, _]:
            pass
        case _:
            _fail("wire_invalid", f"/{index}/binding", "Expected three digests.")
    if doc["binding"][:2] != [
        layout_digest(layout).hex(),
        sha256(canonical_json(grids)).hexdigest(),
    ]:
        _fail("wire_invalid", f"/{index}/binding", "The layout or port digest differs.")
    if sha256(raw).hexdigest() != doc["slice_sha256"]:
        _fail("wire_invalid", f"/{index}/slice_sha256", "The slice digest differs.")
    for field in (
        "program",
        "execution",
        "terminal_state",
        "absolute_base_cycle",
        "period_ps",
        "ordered_transforms",
        "binding",
        "slice_sha256",
    ):
        if canonical_json(doc[field]) != canonical_json(expected[field]):
            _fail("wire_invalid", f"/{index}/{field}", "The field differs from the reference.")


def _base_cycle(digits: str) -> int:
    """逐块读取十进制串。保留超过解释器十进制转换上限的拍数。"""
    total = 0
    for i in range(0, len(digits), 18):
        block = digits[i : i + 18]
        total = total * 10 ** len(block) + int(block)
    return total


def _read_manifest(data: bytes, index: int, previous: str | None) -> dict[str, Any]:
    doc = load_replay(data)
    if doc["slice"] != index:
        _fail("stream_order", f"/{index}/slice", "Unexpected slice number.")
    if doc["previous_sha256"] != previous:
        _fail("stream_order", f"/{index}/previous_sha256", "The previous digest differs.")
    return doc


class _Timeline:
    """按绝对皮秒检查一条流。各通道保留各自的半开区间末点。"""

    def __init__(self, layout: ChannelLayout) -> None:
        self.layout = layout
        self.last = Fraction(-1)
        self.ends: dict[int, Fraction] = {}

    def check(self, row: WireRecord, start: Fraction, path: str) -> None:
        if start < self.last:
            _fail("wire_invalid", path, "The emission time moves backward.")
        if start < self.ends.get(row.channel, Fraction(0)):
            _fail("wire_invalid", path, "The records overlap across slices.")
        self.last = start
        hz = self.layout.rows[row.channel].hz
        self.ends[row.channel] = start + Fraction(row.sample_count * 10**12, hz)


def load_stream(
    packets: tuple[tuple[bytes, bytes], ...], layout: ChannelLayout, *, expected: tuple[bytes, ...]
) -> tuple[tuple[WireRecord, ...], ...]:
    """按独立预期检查片序、实发键和时间。按片返回绝对拍记录。

    packets 中每项依次给出规范清单和 QW01 字节。首片前驱为 null。
    后片引用上一片规范清单原始字节的 SHA-256 小写十六进制串。
    端口表按号列出端口号、赫兹数和皮秒时基。
    expected 给出独立封存的规范清单序列。调用者负责验证其可信根。
    本函数不检查变换链与目标字。格式错误抛出 WireError。
    片序、身份或跨片时间错误抛出 WaveformContractError。
    """
    previous = reference_previous = None
    timeline = _Timeline(layout)
    result = []
    for index, ((manifest, raw), reference) in enumerate(zip(packets, expected, strict=False)):
        doc = _read_manifest(manifest, index, previous)
        target = _read_manifest(reference, index, reference_previous)
        previous = sha256(manifest).hexdigest()
        reference_previous = sha256(reference).hexdigest()
        base = _base_cycle(doc["absolute_base_cycle"])
        period = Fraction(*doc["period_ps"])
        rows = load_wire(raw, layout, period_ps=period, base_cycle=base)
        _check_identity(doc, target, layout, raw)
        _check_links(doc, target, len(rows))
        absolute = tuple(row._replace(cycle=base + row.cycle) for row in rows)
        for row in absolute:
            timeline.check(row, row.cycle * period, f"/{index}/{row.sequence}")
        result.append(absolute)
    if len(packets) != len(expected):
        _fail("stream_order", f"/{len(result)}/slice", "The slice count differs.")
    return tuple(result)


_CONFIGURATION = (
    "adapter_version",
    "quantization",
    "carrier",
    "resets",
    "ordered_transforms",
    "sampling_transforms",
)
_STEPS = "step_input_output_sha256"


def _check_root(expected: tuple[tuple[bytes, str | None], ...], root: bytes) -> None:
    leaves = []
    for entry in expected:
        match entry:
            case [data, (None | str()) as iq]:
                pass
            case _:
                _fail("wire_invalid", "/external_root_sha256", "Invalid reference entry.")
        doc = load_replay(data)
        doc["previous_sha256"] = doc["external_root_sha256"] = None
        leaves.append([sha256(dump_replay(doc)).hexdigest(), iq])
    if type(root) is not bytes or sha256(canonical_json(leaves)).digest() != root:
        _fail("wire_invalid", "/external_root_sha256", "The reference root differs.")


def _check_envelope(
    raw: bytes | None, digest: str | None, doc: dict[str, Any], timeline: _Timeline
) -> None:
    path = f"/{doc['slice']}/envelope"
    if digest is None:
        if raw is not None:
            _fail("wire_invalid", path, "Unexpected envelope.")
        return
    if type(raw) is not bytes:
        _fail("wire_invalid", path, "Expected envelope bytes.")
    if sha256(raw).hexdigest() != digest:
        _fail("wire_invalid", path, "The envelope digest differs.")
    period = Fraction(*doc["period_ps"])
    base = _base_cycle(doc["absolute_base_cycle"])
    rows = load_wire(raw, timeline.layout, period_ps=period, base_cycle=base)
    for row in rows:
        if row.kind == 1:
            _fail("wire_invalid", f"{path}/{row.sequence}", "Expected an IQ or idle record.")
        timeline.check(row, (base + row.cycle) * period, f"{path}/{row.sequence}")
    if not any(row.kind == 2 for row in rows):
        _fail("wire_invalid", path, "The envelope has no IQ record.")


def _check_steps(doc: dict[str, Any], reference: dict[str, Any], source: str) -> None:
    path = f"/{doc['slice']}"
    for field in ("ordered_transforms", "sampling_transforms"):
        if type(doc[field]) is not list:
            _fail("wire_invalid", f"{path}/{field}", "Expected a list of transforms.")
    config = canonical_json([doc[field] for field in _CONFIGURATION]).decode()
    config_bytes = re.sub(r"\\.", lambda m: _ESCAPES.get(m[0], m[0]), config).encode()
    if sha256(config_bytes).hexdigest() != doc["binding"][2]:
        _fail("wire_invalid", f"{path}/binding/2", "The transform digest differs.")
    chain = doc[_STEPS]
    path = f"{path}/{_STEPS}"
    if type(chain) is not list or len(chain) != len(doc["ordered_transforms"]):
        _fail("wire_invalid", path, "Expected one digest pair per transform.")
    if type(reference[_STEPS]) is not list or len(reference[_STEPS]) != len(chain):
        _fail("wire_invalid", path, "Expected one reference pair per transform.")
    for i, pair in enumerate(chain):
        match pair:
            case [before, str(after)]:
                if before != source:
                    _fail("wire_invalid", f"{path}/{i}/0", "The transform input differs.")
                if not re.fullmatch("[0-9a-f]{64}", after):
                    _fail("wire_invalid", f"{path}/{i}/1", "Invalid output digest.")
                match reference[_STEPS][i]:
                    case [start, end]:
                        if start != before:
                            _fail(
                                "wire_invalid",
                                f"{path}/{i}/0",
                                "The input differs from the reference.",
                            )
                        if end != after:
                            _fail(
                                "wire_invalid",
                                f"{path}/{i}/1",
                                "The output differs from the reference.",
                            )
                    case _:
                        _fail("wire_invalid", f"{path}/{i}", "Expected two reference digests.")
                source = after
            case _:
                _fail("wire_invalid", f"{path}/{i}", "Expected input and output digests.")
    if source != doc["target_word_sha256"]:
        endpoint = f"{path}/{len(chain) - 1}/1" if chain else path
        _fail("wire_invalid", endpoint, "The final output differs.")


def _check_delivery(
    doc: dict[str, Any], reference: dict[str, Any], root: bytes, raw: bytes, words: bytes
) -> None:
    path = f"/{doc['slice']}"
    if doc["external_root_sha256"] != root.hex() or reference["external_root_sha256"] != root.hex():
        _fail("wire_invalid", f"{path}/external_root_sha256", "The root reference differs.")
    for field in (
        "ports",
        *_CONFIGURATION[:4],
        "sampling_transforms",
        "sample_sha256",
        "target_word_sha256",
    ):
        if canonical_json(doc[field]) != canonical_json(reference[field]):
            _fail("wire_invalid", f"{path}/{field}", "The field differs from the reference.")
    if sha256(memoryview(raw)[44:-32]).hexdigest() != doc["sample_sha256"]:
        _fail("wire_invalid", f"{path}/sample_sha256", "The sample digest differs.")
    if type(words) is not bytes or sha256(words).hexdigest() != doc["target_word_sha256"]:
        _fail("wire_invalid", f"{path}/target_word_sha256", "The target words differ.")


def verify_replay(
    packets: tuple[tuple[bytes, bytes, bytes | None, bytes], ...],
    layout: ChannelLayout,
    *,
    expected: tuple[tuple[bytes, str | None], ...],
    root_sha256: bytes,
) -> tuple[tuple[WireRecord, ...], ...]:
    """按独立封存的预期检查回放。返回按片分组的绝对拍记录。

    packets 每片含规范清单、QW01、独立 IQ 片或 None、目标字原始字节。
    expected 每片含独立清单与 IQ 片的 SHA-256 小写十六进制串或 None。
    root_sha256 是包外取得的原始摘要。按片序对规范数组取 SHA-256。
    每项为独立清单摘要的小写十六进制串和 IQ 摘要或 null。
    计算清单摘要时将前片摘要和根引用置为 null。另查两条片链。

    样本摘要覆盖 QW01 字节 [44:-32]。它包含段头和样本。
    变换摘要覆盖适配器版本、量化、载波、复位点、变换顺序与采样变换的规范数组。
    首步从 IQ 片摘要或样本摘要开始。末步输出指向目标字摘要。
    调用者另行复算变换和量化。检查失败时抛出 WaveformContractError。
    """
    _check_root(expected, root_sha256)
    for i, packet in enumerate(packets):
        match packet:
            case [_, bytes(), _, _]:
                pass
            case _:
                _fail("wire_invalid", f"/{i}/wire", "Expected a packet with QW01 bytes.")
    rows = load_stream(
        tuple((m, r) for m, r, _, _ in packets), layout, expected=tuple(m for m, _ in expected)
    )
    envelope_timeline = _Timeline(layout)
    for (manifest, raw, envelope, words), (data, iq) in zip(packets, expected, strict=True):
        doc = load_replay(manifest)
        ref = load_replay(data)
        _check_delivery(doc, ref, root_sha256, raw, words)
        _check_envelope(envelope, iq, doc, envelope_timeline)
        _check_steps(doc, ref, iq if iq is not None else str(doc["sample_sha256"]))
    return rows
