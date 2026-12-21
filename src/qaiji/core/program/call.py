# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""绑定外部函数声明，检查返回值的整数存储码。"""

from collections.abc import Callable as _Callable
from collections.abc import Iterator, Mapping
from typing import Any, NamedTuple

from qaiji.core.classical_expr import BitType, FixedType
from qaiji.core.program.cfg import ControlFlowGraph, GraphError
from qaiji.core.program.flow import MeasurementSlots, ResultHandle, _natural

type Position = tuple[str, int]


class ExternCall(NamedTuple):
    """调用记录函数编号、实参名、目标名和纳秒上界。"""

    function_id: int
    args: tuple[str, ...]
    result: str
    latency_bound_ns: int


class FunctionSpec(NamedTuple):
    """函数声明固定编号、版本、实参的测量顺序、返回类型和纳秒上界。"""

    function_id: int
    version: str
    measurement_order: tuple[int, ...]
    result_type: BitType | FixedType
    latency_bound_ns: int


class BoundCall(NamedTuple):
    """每个静态点保留原始位置、唯一名称、调用和声明。"""

    position: Position
    key: str
    call: ExternCall
    function: FunctionSpec


def _result_type(kind: BitType | FixedType, path: str) -> tuple[str, int, int]:
    if type(kind) is BitType:
        return "bit", 0, 1
    if type(kind) is FixedType and kind.signed and kind.width <= 32 and kind.frac_bits < kind.width:
        half = 1 << (kind.width - 1)
        return f"fixed({kind.width},{kind.frac_bits},signed)", -half, half - 1
    raise GraphError("result_range", path, "bit or signed fixed with 0 <= frac < width <= 32", kind)


def check_result(kind: BitType | FixedType, value: int) -> int:
    """检查声明范围，原样返回整数存储码。

    Args:
        kind: 声明的位或有符号定点类型。
        value: 外部函数返回的整数。定点字已按小数位缩放。

    Raises:
        GraphError: 类型不受支持，或值不在声明范围内。
    """
    _, low, high = _result_type(kind, "result_type")
    if type(value) is not int or not low <= value <= high:
        raise GraphError("result_range", "result", (low, high), value)
    return value


def _require(valid: bool, path: str, expected: object, actual: object) -> None:
    if not valid:
        raise GraphError("extern_argument", path, expected, actual)


def _check_table(functions: Mapping[str | int, FunctionSpec], version: str) -> dict[str | int, str]:
    _require(type(version) is str and bool(version), "version", "version string", version)
    used = set()
    types = {}
    for symbol, spec in functions.items():
        pos = f"functions[{symbol!r}]"
        _require(type(symbol) in (str, int), pos, "symbol or ID", symbol)
        _require(type(spec) is FunctionSpec, pos, "FunctionSpec", spec)
        _require(spec.version == version, pos + ".version", version, spec.version)
        fid = spec.function_id
        path = pos + ".function_id"
        _require(type(fid) is int and 128 <= fid <= 254, path, "128..254", fid)
        if type(symbol) is int:
            _require(symbol == fid, path, symbol, fid)
        _require(fid not in used, path, "unique function ID", fid)
        used.add(fid)
        order = spec.measurement_order
        _require(type(order) is tuple, pos + ".measurement_order", "tuple", order)
        for i, slot in enumerate(order):
            _require(
                type(slot) is int and 0 <= slot <= 13,
                f"{pos}.measurement_order[{i}]",
                "0..13",
                slot,
            )
        bound = spec.latency_bound_ns
        _require(
            type(bound) is int and bound >= 0,
            pos + ".latency_bound_ns",
            "nonnegative integer",
            bound,
        )
        types[symbol] = _result_type(spec.result_type, pos + ".result_type")[0]
    return types


def _bind_call(
    op: tuple[Any, ...],
    pos: str,
    functions: Mapping[str | int, FunctionSpec],
    result_types: Mapping[str | int, str],
    variables: Mapping[str, str | None],
    measurements: Mapping[str, int],
) -> tuple[ExternCall, FunctionSpec]:
    _require(len(op) == 5, pos, "five fields", op)
    _, symbol, args, bound, target = op
    _require(
        type(symbol) in (int, str) and symbol in functions,
        pos + "[1]",
        "declared function",
        symbol,
    )
    spec = functions[symbol]
    order = spec.measurement_order
    _require(type(args) is tuple, pos + "[2]", "tuple", args)
    _require(len(args) == len(order), pos + "[2]", len(order), len(args))
    slots = []
    for i, arg in enumerate(args):
        field = f"{pos}[2][{i}]"
        _require(type(arg) is str and variables.get(arg) == "bit", field, "bit variable", arg)
        slot = measurements.get(arg)
        _require(type(slot) is int, field, "measurement ID", slot)
        slots.append(slot)
    _require(tuple(slots) == order, pos + "[2]", order, tuple(slots))
    _require(
        type(bound) is int and bound == spec.latency_bound_ns,
        pos + "[3]",
        spec.latency_bound_ns,
        bound,
    )
    expected = result_types[symbol]
    _require(
        type(target) is str and variables.get(target) == expected,
        pos + "[4]",
        expected,
        target,
    )
    return ExternCall(spec.function_id, args, target, bound), spec


def bind_calls(
    graph: ControlFlowGraph,
    functions: Mapping[str | int, FunctionSpec],
    *,
    version: str,
    measurements: Mapping[str, int],
    sites: Mapping[Position, str],
    schema: str = "qaiji.call/1",
) -> tuple[BoundCall, ...]:
    """按原图的块序和操作序返回静态调用。此处不检查动态测量代次。

    Args:
        graph: 通过结构检查的控制流图。
        functions: 符号或编号到函数声明的映射。
        version: 调用方要求的函数表版本。
        measurements: 实参名对应的测量编号。
        sites: 原块标识和操作下标对应的静态调用点名。
        schema: 调用接口版本。

    Returns:
        每个静态调用点及其匹配的函数声明。

    Raises:
        GraphError: 函数声明、静态调用或调用点有误。
    """
    return _bind_sites(
        graph,
        functions,
        version=version,
        measurements_at=lambda _: measurements,
        sites=sites,
        schema=schema,
    )


def _bind_sites(
    graph: ControlFlowGraph,
    functions: Mapping[str | int, FunctionSpec],
    *,
    version: str,
    measurements_at: _Callable[[Position], Mapping[str, int]],
    sites: Mapping[Position, str],
    schema: str = "qaiji.call/1",
) -> tuple[BoundCall, ...]:
    """按静态位置取得实参对应的测量编号。"""
    _require(schema == "qaiji.call/1", "schema", "qaiji.call/1", schema)
    result_types = _check_table(functions, version)
    types = dict(graph.types)
    variables = {v: types.get(k) for v, k in graph.variables}
    for position in sites:
        _require(
            type(position) is tuple and len(position) == 2 and type(position[1]) is int,
            "sites",
            "block and index",
            position,
        )
    found = []
    used: set[str] = set()
    for block in graph.blocks:
        for index, op in enumerate(block.operations):
            if op[0] not in ("ExternCall", "call"):
                continue
            pos = f"blocks.{block.id}.operations[{index}]"
            position = block.id, index
            call, spec = _bind_call(
                op, pos, functions, result_types, variables, measurements_at(position)
            )
            key = sites.get(position)
            if type(key) is not str or not key or key in used:
                raise GraphError("extern_argument", pos, "unique call site", key)
            used.add(key)
            found.append(BoundCall(position, key, call, spec))
    _require(len(sites) == len(found), "sites", len(found), len(sites))
    return tuple(found)


class CallMeasurements:
    """在一次执行中记录外部调用可用的测量。每轮开始时调用 next_round。"""

    def __init__(self, slots: MeasurementSlots) -> None:
        self._slots = slots
        self._current: dict[str, ResultHandle] = {}

    def next_round(self) -> None:
        """清除上一轮的实参来源。保留槽表的代次。"""
        self._current.clear()

    def measure(
        self,
        name: str,
        slot: int,
        bit: int,
        *,
        acquisition: str,
        path: tuple[str, ...],
        visit: int,
        valid_time: int,
    ) -> ResultHandle:
        """写入测量位。按变量名保存本轮的原句柄。

        Args:
            name: 该测量写入的变量名。
            slot: 声明中的测量编号。
            bit: 测量值。
            acquisition: 采集标识。
            path: 到达采集点的原始边序列。
            visit: 采集点的访问序号。
            valid_time: 结果开始有效的时刻，单位为 ns。
        """
        handle = self._slots.write(
            slot, bit, acquisition=acquisition, path=path, visit=visit, valid_time=valid_time
        )
        self._current[name] = handle
        return handle

    def request(self, bound: BoundCall, arguments: Mapping[str, object], *, at_ns: int) -> int:
        """检查实参来源和有效时刻。只返回请求中的函数编号。

        Args:
            bound: bind_calls 返回的静态调用。
            arguments: 当前作用域内的变量值。直接测量保留原句柄。赋值只保留整数。
            at_ns: 发出请求的时刻，单位为 ns。

        Raises:
            GraphError: 来源或顺序不符、句柄过期或读取过早。
        """
        for index, name in enumerate(bound.call.args):
            location = f"{bound.key}.args[{index}]"
            handle = self._current.get(name)
            if handle is None:
                raise GraphError("extern_argument", location, "current measurement", name)
            value = arguments.get(name)
            _require(value is handle, location, handle, value)
            slot = bound.function.measurement_order[index]
            _require(handle.slot == slot, location, slot, handle.slot)
            self._slots.read(
                handle,
                acquisition=handle.acquisition,
                path=handle.path,
                visit=handle.visit,
                at_ns=at_ns,
            )
        return bound.call.function_id


class Invocation(NamedTuple):
    """本地请求记录。只发送 function_id。轮号从零开始。"""

    bound: BoundCall
    round_index: int
    visit: int
    function_id: int


class CallResult(NamedTuple):
    """动态调用只从返回流中读取一个整数。所有核引用同一结果。"""

    request: Invocation
    value: int

    def for_core(self, core: int) -> "CoreResult":
        """返回指定核的副本。核号不是非负整数时抛出 GraphError。"""
        _natural("core", core)
        return CoreResult(core, self)


class CoreResult(NamedTuple):
    """核号与该核引用的调用结果。"""

    core: int
    source: CallResult


class CallExecution:
    """沿一次实际执行处理已绑定的调用。初始状态为第零轮。"""

    def __init__(self, sites: tuple[BoundCall, ...], measurements: CallMeasurements):
        """使用 bind_calls 的静态点和本次执行的测量来源。"""
        self._sites = {site.position: site for site in sites}
        self._measurements = measurements
        self._round = 0
        self._issued = False
        self._pending: Invocation | None = None

    def next_round(self) -> None:
        """开始下一轮。仍有未消费的请求时抛出 GraphError。"""
        if self._pending is not None:
            raise GraphError("call_limit", self._pending.bound.key, "consumed result", "pending")
        self._measurements.next_round()
        self._issued = False
        self._round += 1

    @staticmethod
    def guard() -> int:
        """返回仿真守卫的查询编号。守卫不占用本轮的用户调用。"""
        return 255

    def issue(
        self,
        position: Position,
        arguments: Mapping[str, object],
        *,
        visit: int,
        at_ns: int,
    ) -> Invocation:
        """按实际访问的原图位置创建一次请求。只发送请求的函数编号。

        Args:
            position: 原块标识和操作下标。
            arguments: 当前变量表。测量实参须保留本轮的原句柄。
            visit: 执行中的访问序号。
            at_ns: 请求时刻，单位为 ns。

        Raises:
            GraphError: 位置或访问序号无效、同轮重复调用或实参无效。
        """
        _natural("visit", visit)
        match position:
            case (str() as block, index) if type(position) is tuple and type(index) is int:
                bound = self._sites.get((block, index))
            case _:
                bound = None
        if bound is None:
            raise GraphError("extern_argument", "position", "bound call site", position)
        if self._issued:
            raise GraphError("call_limit", bound.key, 1, 2)
        fid = self._measurements.request(bound, arguments, at_ns=at_ns)
        self._issued = True
        self._pending = Invocation(bound, self._round, visit, fid)
        return self._pending

    def consume(self, request: Invocation, results: Iterator[int]) -> CallResult:
        """为本轮请求消费一次返回流。缺失或越界时不得重读。

        Args:
            request: issue 返回的原请求。
            results: 按实际调用顺序提供整数存储码的迭代器。

        Returns:
            所有核共用的调用结果。

        Raises:
            GraphError: 无待处理请求、来源不符、记录缺失或结果越界。
        """
        if self._pending is None:
            raise GraphError("call_limit", "consume", "pending request", None)
        if request is not self._pending:
            raise GraphError("extern_argument", "consume", self._pending, request)
        self._pending = None
        try:
            value = next(results)
        except StopIteration as exc:
            raise GraphError("undefined_value", request.bound.key, "return value", None) from exc
        return CallResult(request, check_result(request.bound.function.result_type, value))
