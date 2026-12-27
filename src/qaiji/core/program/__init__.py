# Copyright 2026 Qaiji-IR core developer: Ye Jun <yjmaxpayne@hotmail.com>
# SPDX-License-Identifier: Apache-2.0
"""L5 程序表达面，以及 L3 控制流图、外部调用与来源索引。本仓不解释实验元数据中的不透明引用。

程序专用错误类型由本子包导出而非包根，以免包根为构建异常公开面而加载
L5 及其 L4 依赖；包根异常与 exceptions 模块保持双射。
"""

from qaiji.core.program.call import BoundCall, ExternCall, FunctionSpec, bind_calls
from qaiji.core.program.cfg import CFG_VERSION, Block, ControlFlowGraph, Edge, GraphError, Region
from qaiji.core.program.flow import check_values, reaching_definitions
from qaiji.core.program.graph_codec import (
    GraphIndex,
    SourceLink,
    canonical_bytes,
    canonical_graph,
    dump_graph,
    index_graph,
    load_graph,
    semantic_id,
)
from qaiji.core.program.model import (
    PROGRAM_SCHEMA_VERSION,
    ExperimentMetadata,
    ProgramIR,
    QuantumInvocation,
    ResultOutput,
)
from qaiji.core.program.origin import index_program
from qaiji.core.program.structured import (
    ProgramCall,
    ProgramIf,
    ProgramIRV1,
    dump_program,
    load_program,
)
from qaiji.core.program.validation import (
    ProgramValidationError,
    compute_kernel_ref,
    validate_program,
)

__all__ = [
    "CFG_VERSION",
    "PROGRAM_SCHEMA_VERSION",
    "Block",
    "BoundCall",
    "ControlFlowGraph",
    "Edge",
    "ExperimentMetadata",
    "ExternCall",
    "FunctionSpec",
    "GraphError",
    "GraphIndex",
    "ProgramCall",
    "ProgramIR",
    "ProgramIRV1",
    "ProgramIf",
    "ProgramValidationError",
    "QuantumInvocation",
    "Region",
    "ResultOutput",
    "SourceLink",
    "bind_calls",
    "canonical_bytes",
    "canonical_graph",
    "check_values",
    "compute_kernel_ref",
    "dump_graph",
    "dump_program",
    "index_graph",
    "index_program",
    "load_graph",
    "load_program",
    "reaching_definitions",
    "semantic_id",
    "validate_program",
]
