L5 程序接口
===========

从 ``qaiji.core.program`` 显式导入；包根与 ``qaiji.core`` 不导出这些名称。

本模块描述有序的量子调用、实验元数据和结果输出。调用通过 ``kernel_ref`` 引用电路；
``kernel_ref`` 是电路 L4 规范摘要的哈希。校验时，调用方提供解析表；
校验逐个重新计算引用，并核对每个输出寄存器只声明一次、每一位都曾由测量写入。
判决针对调用时刻的解析表内容；电路之后改变时，需要重新校验。

``calibration_set_ref`` 与 ``device_profile_ref`` 是不透明引用，仅用于保存和透传；
本模块不读取它们指向的内容，不检查它们是否存在，它们也不改变校验判决。
本层不执行采样、调度或反馈。

相关页面：程序记录与校验规则见 :doc:`/core-concepts/program`；从 OpenQASM 电路到程序校验的
完整示例见 :doc:`/getting-started/program`；按调用关联原生调度测量事件的示例见
:doc:`/getting-started/native-schedule`。

JSON 契约
---------

``ProgramIR`` 采用冻结数据类，序列保存为元组；输出顺序与重复调用均保留。
写端使用固定格式字段、键排序、紧凑分隔符与 ASCII 转义；读端接受非规范空白
和键顺序，但拒绝未知或缺失字段、任意层重复键、类型错误的值与不合法构造值。
格式版本不匹配会抛出 ``ValueError``。Python 子类的额外字段不属于持久化身份。
JSON 往返只承载程序描述，L4 解析表由调用方另行提供。

模型与版本
----------

.. autodata:: qaiji.core.program.PROGRAM_SCHEMA_VERSION

.. autoclass:: qaiji.core.program.QuantumInvocation
   :members:

.. autoclass:: qaiji.core.program.ExperimentMetadata
   :members:

.. autoclass:: qaiji.core.program.ResultOutput
   :members:

.. autoclass:: qaiji.core.program.ProgramIR
   :members:

引用与校验
----------

问题按调用顺序、再按输出声明顺序汇总；未通过引用认证的调用不再检查输出。
未被引用的表项不参与校验，由测量写入但未声明为结果输出的寄存器合法。
寄存器按名字解析；损坏电路触发的 L4 ``TypeError`` 原样传播。

.. autofunction:: qaiji.core.program.compute_kernel_ref

.. autofunction:: qaiji.core.program.validate_program

专属异常
--------

该异常定义在程序子包，继承 :class:`qaiji.QaijiIRError`，从
``qaiji.core.program`` 导入；包根、``qaiji.core`` 与 ``qaiji.exceptions``
不导出它。``problems`` 为按报告顺序排列的不可修改字符串元组。
``code`` 为诊断码，未指定时为 ``None``。``path`` 为问题位置，未指定时为空字符串。

.. autoclass:: qaiji.core.program.ProgramValidationError
   :show-inheritance:
   :members:

权威控制树
----------

``ProgramIR`` 保持 ``qaiji.program.v0`` 的构造与字节契约。
``ProgramIRV1`` 使用独立的 ``qaiji.program.v1``。
v1 保存 ``control_flow``，节点为 ``ProgramCall`` 或 ``ProgramIf``。
调用节点引用 ``quantum_invocations`` 的下标。
条件节点读取先前调用的测量寄存器。
条件值使用低位在前的整数约定。
每个调用须在树中出现一次。深度优先顺序须与调用表一致。
条件读取的结果须在所有到达路径上可用。
最终输出也须在全部路径上可用。
分支内部的结果可以供该分支读取。

``validate_program`` 检查两种程序版本。
它报告控制结构问题，诊断码为 ``CONTROL_FLOW``。
不变量检查器单独检查 v1 的条件深度。
根深度为 0。每层 ``ProgramIf`` 增加 1。
深度 4 通过。深度 5 报 ``DEPTH``。
v0 缺少权威控制树，不能认证该深度不变量。
原生桥接接受 v1 的无条件调用序列。
原生桥接拒绝条件 v1，抛出 ``ProgramValidationError``。
该异常的 ``code`` 为 ``CONTROL_FLOW_UNSUPPORTED``，``path`` 为 ``/control_flow``。

.. autoclass:: qaiji.core.program.ProgramCall
   :members:

.. autoclass:: qaiji.core.program.ProgramIf
   :members:

.. autoclass:: qaiji.core.program.ProgramIRV1
   :members:

.. autofunction:: qaiji.core.program.dump_program

.. autofunction:: qaiji.core.program.load_program

控制流图与静态调用
------------------

``ControlFlowGraph`` 保存原始块、边和区域。图版本为 ``qaiji.cfg/1``。
``dump_graph`` 保留原始标识和声明顺序。``load_graph`` 从文档恢复原图。
``canonical_graph`` 生成规范投影。``semantic_id`` 对规范字节计算摘要。
``index_graph`` 在规范编号与原始标识之间生成索引。
``index_program`` 还检查 L4 载荷和来源。
``check_values`` 和 ``reaching_definitions`` 检查变量与形参。
``bind_calls`` 按静态调用点匹配函数声明。调用方另行检查动态测量代次。
错误抛出 ``GraphError``。全部诊断代码见 :doc:`graph_errors`。
从 OpenQASM 源码读取图的入口在 ``qaiji.codec.graph`` 模块中，没有从 ``qaiji`` 或 ``qaiji.codec`` 再导出。
执行图的参考解释器见 :doc:`semantics`。

.. autodata:: qaiji.core.program.CFG_VERSION

.. autoclass:: qaiji.core.program.GraphError

.. autoclass:: qaiji.core.program.Region

.. autoclass:: qaiji.core.program.Block

.. autoclass:: qaiji.core.program.Edge

.. autoclass:: qaiji.core.program.ControlFlowGraph

.. autofunction:: qaiji.core.program.dump_graph

.. autofunction:: qaiji.core.program.load_graph

.. autofunction:: qaiji.core.program.canonical_graph

.. autofunction:: qaiji.core.program.canonical_bytes

.. autofunction:: qaiji.core.program.semantic_id

.. autoclass:: qaiji.core.program.SourceLink

.. autoclass:: qaiji.core.program.GraphIndex

.. autofunction:: qaiji.core.program.index_graph

.. autofunction:: qaiji.core.program.index_program

.. autofunction:: qaiji.core.program.check_values

.. autofunction:: qaiji.core.program.reaching_definitions

.. autoclass:: qaiji.core.program.ExternCall

.. autoclass:: qaiji.core.program.FunctionSpec

.. autoclass:: qaiji.core.program.BoundCall

.. autofunction:: qaiji.core.program.bind_calls

读取与检查图
------------

以下函数从 ``qaiji.codec.graph`` 导入。

``parse_graph`` 读取源码并返回图。``parse_program`` 另外返回 L4 操作表、来源表与索引。
``parse_graph_document`` 读取 ``qaiji.cfg/1`` 文档，``build_graph`` 检查已有的图。
``parse_graph_document`` 没有函数表参数，因此拒收含外部调用的文档。
读取这种文档时，先调用 ``load_graph``，再把函数表与版本交给 ``build_graph``。
入口块有形参时，还须给出 ``entry_values``。
文档含多个区域时，还须用 ``declarations`` 给出各变量的声明区域。
``graph_payload`` 由图生成 L4 操作表。``bind_graph_calls`` 绑定图中的外部调用。

.. autofunction:: qaiji.codec.graph.parse_graph

.. autofunction:: qaiji.codec.graph.parse_program

.. autofunction:: qaiji.codec.graph.parse_graph_document

.. autofunction:: qaiji.codec.graph.build_graph

.. autofunction:: qaiji.codec.graph.graph_payload

.. autofunction:: qaiji.codec.graph.bind_graph_calls

不变量输入绑定
--------------

``qaiji.core.invariants`` 提供稳定 ID、诊断绑定与 JSON Pointer。
当前检查入口支持 L5、L4、L2、L1、L0 与 P。
层对象缺少上下文时，检查器返回失败报告。
对象类型与层不符时，检查器抛出 ``TypeError``。
未登记的诊断产生 ``UNREGISTERED`` 失败。
现有检查器在首错后停止时，后续项不得报告通过。

L5 使用 ``ProgramInvariantInput(program, kernels)``。
L4 使用 ``L4InvariantInput(circuit, recorded_summary_hash)``。
L4 摘要须来自冻结输入或先前记录。
L4 检查不得从当前电路生成比较右值。
L2 使用 ``L2InvariantInput(circuit, schedule, config)``。
L1 使用 ``L1InvariantInput(pulse, schedule)``。
L0 接受 ``WaveformIR`` 或 waveform JSON 字节。
P 使用 ``PInvariantInput(request, result=None, budget=CheckBudget())``。
P 字段接受记录对象或自包含的内联 JSON 字节。
P 始终运行 ``physical`` 检查。有结果时，请求与结果共用预算。
结果诊断增加 ``/result`` 前缀。解码诊断增加对应字段前缀。
未完成的物理检查不得报告通过。

``check_cross_layer(schedule=..., pulse=..., port_resources=..., waveform=...)``
检查端口资源覆盖与叶路径事件。四个输入均接受记录对象或既有 JSON 字节。
``check_waveform_events`` 逐叶比较 L0 与 L1 的事件顺序。
该入口只认证 I-X.2，不认证资源覆盖。

登记表包含 12 条 ``checked`` 与 1 条 ``convention``。
I-L2.8 只登记硬件对齐约定，不生成数值检查结果。

上述载体只接受关键字参数。
载体不改变既有 L1 字节或内容身份。
载体不从外部文件或注册表解析缺失输入。

.. autofunction:: qaiji.core.invariants.invariant_registry

.. autofunction:: qaiji.core.invariants.check_invariants

.. autofunction:: qaiji.core.invariants.check_waveform_events


.. autoclass:: qaiji.core.invariants.PInvariantInput
   :members:

.. autofunction:: qaiji.core.invariants.check_cross_layer
