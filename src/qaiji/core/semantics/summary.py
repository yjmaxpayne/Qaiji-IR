# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""电路语义内容的规范化 JSON 摘要及其内容哈希。

维护规则：凡是改动哈希输入域、14 个稳定键的集合，或 ``types.py`` 中会流入摘要键的
任一字面量（morphism/equiv-level/cartan 字符串、``GATE_COVERAGE_TOTAL``、
``operations`` 的编码形状），都必须递增 ``SUMMARY_SCHEMA_VERSION``。

含经典变量声明、经典赋值或谓词条件的电路使用 ``SUMMARY_SCHEMA_CLASSICAL``，在 14 个
稳定键之外加 ``classical_vars``。改动 ``classical_vars``、表达式或类型的编码时，必须
递增 ``SUMMARY_SCHEMA_CLASSICAL``。改动两个版本共用的内容时，两个常量都必须递增。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import operator
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from qaiji.core.circuit import Gate
from qaiji.core.classical import ClassicalAssign, Conditional, Measure
from qaiji.core.classical_expr import Binary, BitType, Const, FixedType, Not, TimeType, Var
from qaiji.core.semantics.dataflow import build_dataflow_summary

if TYPE_CHECKING:
    from qaiji.core.circuit import Circuit, GateType
    from qaiji.core.classical_expr import ClassicalExpr, ClassicalType
    from qaiji.core.semantics.annotation import SemanticAnnotation

__all__ = [
    "GATE_COVERAGE_TOTAL",
    "SUMMARY_SCHEMA_VERSION",
    "build_semantic_summary",
    "canonical_summary_hash",
]

SUMMARY_SCHEMA_VERSION = "qaiji.semantic_summary.v0"
SUMMARY_SCHEMA_CLASSICAL = "qaiji.semantic_summary.v1"
GATE_COVERAGE_TOTAL = 19


def _encode_gate_triple(gate: Gate) -> list[Any]:
    """编码一个门的结构性身份：类型、量子比特与参数。

    参数以 repr(float) 字符串形式传递 —— 这是 CPython 最短的往返表示 —— 因此哈希
    不受 JSON 数字编码差异的影响。显式的 float() 强制转换很关键：
    Gate.__post_init__ 只把 params 元组化而不强制转 float，于是手工构造的
    Gate(RZ, (0,), (0,)) 与 Gate(RZ, (0,), (0.0,)) 在 dataclass 意义上相等，但
    repr(0) != repr(0.0) —— 不做强转的话，这两个逐位相同的电路会哈希到不同值。
    """
    return [
        gate.gate_type.value,
        list(gate.qubits),
        [repr(float(param)) for param in gate.params],
    ]


def _encode_type(kind: ClassicalType) -> list[Any]:
    """编码完整的经典类型，``signed`` 统一为布尔值。"""
    if isinstance(kind, BitType):
        return ["bit"]
    if isinstance(kind, FixedType):
        width, frac_bits = operator.index(kind.width), operator.index(kind.frac_bits)
        return ["fixed", width, frac_bits, bool(kind.signed)]
    if isinstance(kind, TimeType):
        return ["time", operator.index(kind.width)]
    raise TypeError(f"Cannot encode {type(kind).__name__} as a classical type")


def _encode_expr(expr: ClassicalExpr | None) -> list[Any]:
    """将经典表达式编码为保留嵌套与操作数顺序的树。

    整数统一用 ``operator.index`` 取值：``Const(True, t)`` 与 ``Const(1, t)`` 相等，
    原样写入会让两者得到不同的哈希。
    """
    if isinstance(expr, Const):
        return ["const", operator.index(expr.value), _encode_type(expr.type)]
    if isinstance(expr, Var):
        return ["var", expr.name]
    if isinstance(expr, Not):
        return ["not", _encode_expr(expr.operand)]
    if isinstance(expr, Binary):
        return ["binary", expr.op, _encode_expr(expr.lhs), _encode_expr(expr.rhs)]
    raise TypeError(f"Cannot encode {type(expr).__name__} as a classical expression")


def _encode_operation(operation: Gate | Measure | Conditional | ClassicalAssign) -> list[Any]:
    """将一个顶层节点编码进 ``operations`` schema（ARCH §2.2）。"""
    if isinstance(operation, Gate):
        return ["gate", *_encode_gate_triple(operation)]
    if isinstance(operation, Measure):
        return ["measure", operation.qubit, operation.target.register.name, operation.target.index]
    if isinstance(operation, Conditional):
        body = [_encode_gate_triple(gate) for gate in operation.body]
        if operation.register is None:
            return ["conditional_predicate", _encode_expr(operation.predicate), body]
        encoded = ["conditional", operation.register.name, operation.value, body]
        # 只为位级条件追加比特下标，存量整寄存器条件的编码与哈希保持不变。
        if operation.bit_index is not None:
            encoded.append(operation.bit_index)
        return encoded
    if isinstance(operation, ClassicalAssign):
        return ["assign", operation.target, _encode_expr(operation.expr)]
    raise TypeError(f"Cannot encode {type(operation).__name__} into operations")


def _has_classical_features(circuit: Circuit) -> bool:
    """电路是否含经典变量声明（未使用的也算）、经典赋值或谓词条件。"""
    return bool(circuit.cvars) or any(
        isinstance(operation, ClassicalAssign)
        or (isinstance(operation, Conditional) and operation.predicate is not None)
        for operation in circuit.gates
    )


def _schema_fields(circuit: Circuit) -> dict[str, Any]:
    """同时给出摘要版本与该版本特有的键，使二者不会只出现其一。

    ``classical_vars`` 按声明顺序写名字与完整类型：只有变量类型不同的两个电路，
    其余键都相同。
    """
    if not _has_classical_features(circuit):
        return {"summary_schema_version": SUMMARY_SCHEMA_VERSION}
    return {
        "summary_schema_version": SUMMARY_SCHEMA_CLASSICAL,
        "classical_vars": [
            [variable.name, _encode_type(variable.type)] for variable in circuit.cvars
        ],
    }


def _gate_coverage(circuit: Circuit) -> dict[str, int]:
    """统计电路中出现过的不同 GateType 数量，含 Conditional 体内的门。"""
    covered: set[GateType] = set()
    for operation in circuit.gates:
        if isinstance(operation, Gate):
            covered.add(operation.gate_type)
        elif isinstance(operation, Conditional):
            covered.update(gate.gate_type for gate in operation.body)
    return {"covered": len(covered), "total_gate_types": GATE_COVERAGE_TOTAL}


def build_semantic_summary(
    *,
    circuit: Circuit,
    annotations: Sequence[SemanticAnnotation],
    status_label: str = "available",
    source_language: str | None = None,
    preservation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """构建一个电路的规范化、JSON 安全的语义摘要。

    全部 14 个稳定键都无条件输出，包括空容器和 ``None``：一个时有时无的键会让键的
    漂移只能表现为哈希差异，而不是显式的键名差异，从而变得不可见。

    ``summary_schema_version`` 与 ``classical_vars`` 由电路内容决定。不含经典变量声明、
    经典赋值与谓词条件的电路使用 ``SUMMARY_SCHEMA_VERSION``，没有 ``classical_vars``。
    其余电路使用 ``SUMMARY_SCHEMA_CLASSICAL``，并且总是含 ``classical_vars``，没有声明时
    为空列表。

    Args:
        circuit: 判别性键（num_qubits、cregs、classical_vars、operations）与
            gate_coverage 的来源。
        annotations: 该电路的语义标注，按 ``annotate_circuit`` 的顺序排列。
        status_label: 取自 ``HandleStatus`` 的值（本函数不做校验，按原样写入的
            普通 str）。
        source_language: 可选的溯源标签。生产调用方保持为 None；只有测试会传入
            具体值。
        preservation: 可选的保持性裁决载荷，给定时原样并入。

    Returns:
        一个 JSON 安全的 dict，含 14 个稳定键；含经典特性的电路另有
        ``classical_vars``；外加所有被赋值的可选键。

    Raises:
        TypeError: 电路含未知的节点、表达式或类型，或其中的整数字段不是整数。
    """
    dataflow = build_dataflow_summary(circuit)

    summary: dict[str, Any] = {
        **_schema_fields(circuit),
        "status_label": status_label,
        "num_qubits": circuit.num_qubits,
        "cregs": [[register.name, register.size] for register in circuit.cregs],
        "operations": [_encode_operation(operation) for operation in circuit.gates],
        "annotation_count": len(annotations),
        "gate_coverage": _gate_coverage(circuit),
        "morphism_counts": dict(Counter(annotation.morphism.value for annotation in annotations)),
        "equiv_level_counts": dict(
            Counter(
                annotation.equiv_level.value
                for annotation in annotations
                if annotation.equiv_level is not None
            )
        ),
        "cartan_counts": dict(Counter(annotation.cartan.value for annotation in annotations)),
        "measurement_handles": [
            dataclasses.asdict(handle) for handle in dataflow["measurement_handles"]
        ],
        "classical_edges": [dataclasses.asdict(edge) for edge in dataflow["classical_edges"]],
        "condition_model": dataflow["condition_model"],
        "unitary_segment_count": dataflow["unitary_segment_count"],
    }

    if source_language is not None:
        summary["source_language"] = source_language
    if preservation is not None:
        summary["preservation"] = preservation

    return summary


def _jsonify(value: Any) -> Any:
    """``json.dumps`` 的 ``default=`` 钩子：只处理 Mapping -> dict。

    其余所有类型一律保持 TypeError（R-C01）：除了 ``freeze_summary`` 产出的冻结树
    Mapping 这一种情况，没有任何证据支持为别的类型开特例。
    """
    if isinstance(value, Mapping):
        return dict(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def canonical_summary_hash(summary: Mapping[str, Any]) -> str:
    """将语义摘要哈希为它的规范化内容身份。

    Args:
        summary: 一份语义摘要，原始的或已冻结的（``freeze_summary`` 的输出）——
            二者经由 ``default=`` 钩子哈希出完全相同的结果。

    Returns:
        规范化 JSON 编码的 ``"sha256:" + 十六进制摘要``。

    Raises:
        ValueError: 摘要中含有 NaN 或 Infinity。
        TypeError: 摘要中含有既非 JSON 原始类型、也非 Mapping 的值。
    """
    encoded = json.dumps(
        summary,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        default=_jsonify,
    )
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()
