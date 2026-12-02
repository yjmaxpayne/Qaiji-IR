# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""Fixed-schema native JSON with bounded parsing and normalized library errors.

The host's integer-to-string limit may be lower than the schema's 4096 digit
budget. Such reads and writes fail as json_parse and json_encode respectively;
this module never changes process-wide interpreter limits.
"""

from __future__ import annotations

import json
from typing import Any, cast

from qaiji.core.classical import ClassicalVar
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, Not, TimeType, Var

from .errors import NativeInputError
from .model import (
    NATIVE_SCHEDULE_SCHEMA_CLASSICAL,
    ClassicalAssignment,
    ConditionRead,
    ConditionRegion,
    MeasurementEvent,
    NativeOperation,
    NativeScheduleIR,
    RegisterDecl,
    SourceGroup,
    SourceLocation,
    _copy,
)

# 带 kind 标签的经典类型与表达式联合：描述符为「标签 → 记录类」的字典。
_TYPE: dict[str, type] = {"bit": BitType, "fixed": FixedType, "time": TimeType}
_EXPR: dict[str, type] = {"const": Const, "var": Var, "not": Not, "binary": Binary}

# None denotes a scalar validated by the value constructor; a one-item tuple
# denotes an array. Object descriptors always name the declared base class.
_SCHEMA: dict[type, dict[str, Any]] = {
    SourceLocation: {"gate_index": None, "body_offset": None},
    RegisterDecl: {"name": None, "size": None},
    NativeOperation: {
        "kind": None,
        "qubits": (None,),
        "params": (None,),
        "source": SourceLocation,
        "ordinal": None,
        "start_ns": None,
        "duration_ns": None,
        "resources": (None,),
        "condition_id": None,
    },
    SourceGroup: {
        "source": SourceLocation,
        "rule_id": None,
        "op_start": None,
        "op_stop": None,
        "phase_rad": None,
    },
    MeasurementEvent: {
        "event_id": None,
        "source": SourceLocation,
        "operation_index": None,
        "qubit": None,
        "register_name": None,
        "bit_index": None,
        "end_ns": None,
        "ready_ns": None,
    },
    ConditionRead: {"bit_index": None, "event_id": None},
    ConditionRegion: {
        "condition_id": None,
        "gate_index": None,
        "register_name": None,
        "width": None,
        "value": None,
        "reads": (ConditionRead,),
        "op_start": None,
        "op_stop": None,
        "start_ns": None,
        "end_ns": None,
        "bit_index": None,
        "predicate": _EXPR,
    },
    NativeScheduleIR: {
        "schema_version": None,
        "source_kernel_ref": None,
        "num_qubits": None,
        "registers": (RegisterDecl,),
        "ruleset_version": None,
        "operations": (NativeOperation,),
        "groups": (SourceGroup,),
        "events": (MeasurementEvent,),
        "conditions": (ConditionRegion,),
        "end_ns": None,
        "classical_vars": (ClassicalVar,),
        "assignments": (ClassicalAssignment,),
        "tracked_qubits": None,
    },
}
# 经典记录的字段表；类型与表达式按标签选记录，标签与字段名同 L1 经典段。
_CLASSICAL_SCHEMA: dict[type, dict[str, Any]] = {
    BitType: {},
    FixedType: {"width": None, "frac_bits": None, "signed": None},
    TimeType: {"width": None},
    Const: {"value": None, "type": _TYPE},
    Var: {"name": None},
    Not: {"operand": _EXPR},
    Binary: {"op": None, "lhs": _EXPR, "rhs": _EXPR},
    ClassicalVar: {"name": None, "type": _TYPE},
    ClassicalAssignment: {
        "gate_index": None,
        "target": None,
        "expr": _EXPR,
        "reads": (ConditionRead,),
        "at_ns": None,
    },
}
_TAGS = {cls: tag for union in (_TYPE, _EXPR) for tag, cls in union.items()}
# 旧字面量文档没有这些键；新字面量文档的字段集是完整的 _SCHEMA。
_CLASSICAL_KEYS: dict[type, frozenset[str]] = {
    ConditionRegion: frozenset({"predicate"}),
    NativeScheduleIR: frozenset({"classical_vars", "assignments", "tracked_qubits"}),
}

# Keys written only when the value is not None; an explicit null is rejected.
_OPTIONAL: dict[type, frozenset[str]] = {ConditionRegion: frozenset({"bit_index"})}
# 新字面量中谓词条件省去寄存器字段，等值条件省去谓词。
_OPTIONAL_CLASSICAL: dict[type, frozenset[str]] = {
    ConditionRegion: frozenset({"bit_index", "register_name", "width", "value", "predicate"})
}


def _depth(text: str) -> None:
    depth = 0
    quoted = False
    escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > 32:
                raise NativeInputError("json_depth", "$", "JSON nesting exceeds 32 containers.")
        elif char in "]}":
            depth -= 1


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise NativeInputError("json_duplicate", "$", "Duplicate JSON object key.")
        result[key] = value
    return result


def _integer(text: str) -> int:
    if len(text.lstrip("-")) > 4096:
        raise NativeInputError("json_integer_limit", "$", "Integer exceeds 4096 digits.")
    return int(text)


def _constant(text: str) -> Any:
    raise NativeInputError("json_number", "$", "Nonfinite JSON numeric constant.")


def _fields(cls: type, classical: bool) -> tuple[dict[str, Any], frozenset[str]]:
    """返回记录在给定字面量下的字段表与可选键；旧字面量去掉经典键。"""
    if cls in _CLASSICAL_SCHEMA:
        return _CLASSICAL_SCHEMA[cls], frozenset()
    if classical:
        return _SCHEMA[cls], _OPTIONAL_CLASSICAL.get(cls, frozenset())
    omitted = _CLASSICAL_KEYS.get(cls, frozenset())
    schema = {name: child for name, child in _SCHEMA[cls].items() if name not in omitted}
    return schema, _OPTIONAL.get(cls, frozenset())


def _construct(value: Any, descriptor: Any, path: str, classical: bool) -> Any:
    if descriptor is None:
        return value
    if isinstance(descriptor, tuple):
        if type(value) is not list:
            raise NativeInputError("container", path, "Expected a JSON array.")
        return tuple(
            _construct(item, descriptor[0], f"{path}[{index}]", classical)
            for index, item in enumerate(value)
        )
    if type(value) is not dict:
        raise NativeInputError("container", path, "Expected a JSON object.")
    if isinstance(descriptor, dict):
        tag = value.get("kind")
        if type(tag) is not str or tag not in descriptor:
            raise NativeInputError("enum", path + ".kind", "Unknown classical record kind.")
        value = {name: item for name, item in value.items() if name != "kind"}
        descriptor = descriptor[tag]
    schema, optional = _fields(descriptor, classical)
    present = {name for name in optional if value.get(name) is not None}
    if value.keys() != schema.keys() - optional | present:
        raise NativeInputError("keys", path, "JSON object fields differ from the schema.")
    kwargs = {
        name: _construct(value[name], child, f"{path}.{name}", classical) if name in value else None
        for name, child in schema.items()
    }
    try:
        return descriptor(**kwargs)
    except NativeInputError as error:
        raise NativeInputError(error.code, path + error.path[1:], str(error)) from error
    except (TypeError, ValueError) as error:
        if descriptor not in _CLASSICAL_SCHEMA:
            raise
        raise NativeInputError("classical_value", path, str(error)) from error


def _project(value: Any, descriptor: Any, classical: bool) -> Any:
    if descriptor is None:
        return value
    if isinstance(descriptor, tuple):
        return [_project(item, descriptor[0], classical) for item in value]
    cls = type(value) if isinstance(descriptor, dict) else descriptor
    schema, optional = _fields(cls, classical)
    result = {
        name: _project(getattr(value, name), child, classical)
        for name, child in schema.items()
        if name not in optional or getattr(value, name) is not None
    }
    return {"kind": _TAGS[cls], **result} if isinstance(descriptor, dict) else result


def from_json(text: str) -> NativeScheduleIR:
    """Parse an independently complete schedule without assuming an instance shape."""
    if type(text) is not str:
        raise NativeInputError("json_text", "$", "Expected JSON text.")
    _depth(text)
    try:
        value = json.loads(
            text, object_pairs_hook=_pairs, parse_int=_integer, parse_constant=_constant
        )
    except NativeInputError:
        raise
    except RecursionError as error:
        raise NativeInputError("json_depth", "$", "JSON parser recursion limit reached.") from error
    except (ValueError, OverflowError) as error:
        raise NativeInputError(
            "json_parse", "$", "Invalid JSON or parser limit reached."
        ) from error
    # 字段集由文档的字面量决定；字面量与经典特性是否相符由构造器检查。
    classical = type(value) is dict and value.get("schema_version") == (
        NATIVE_SCHEDULE_SCHEMA_CLASSICAL
    )
    return cast(NativeScheduleIR, _construct(value, NativeScheduleIR, "$", classical))


def to_json(schedule: NativeScheduleIR) -> str:
    """Revalidate declared fields and serialize with stable, lossless numeric encoding."""
    try:
        value = _copy(schedule, NativeScheduleIR, "$")
        classical = value.schema_version == NATIVE_SCHEDULE_SCHEMA_CLASSICAL
        text = json.dumps(
            _project(value, NativeScheduleIR, classical),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
        # 表达式可以超过解码器的嵌套上限，所以先确认输出可以解码。
        if classical:
            from_json(text)
        return text
    except NativeInputError:
        raise
    except RecursionError as error:
        raise NativeInputError(
            "json_depth", "$", "JSON encoder recursion limit reached."
        ) from error
    except (ValueError, OverflowError) as error:
        raise NativeInputError(
            "json_encode", "$", "JSON encoding failed or reached a limit."
        ) from error
