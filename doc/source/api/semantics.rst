L4 操作语义接口
===============

从 ``qaiji.core.semantics`` 显式导入；包根与 ``qaiji.core`` 不导出这些名称。

本层为电路操作分类，生成规范摘要与内容哈希，并给出保持性判决。分类与判决是两个
独立的问题：例如，``RZ(2*pi)`` 分类为 ``IDENTITY``\ ，判决为 ``UP_TO_PHASE``\ 。
本层不导入 ``qaiji.codec``、OpenQASM 解析依赖或 ``numpy``，由测试检查这一点。
L4 的保持性判决不认证 L2 的展开、资源或时序；这些由 :doc:`native` 的独立认证处理。

相关页面：分类与判决的定义见 :doc:`/core-concepts/semantics`；分类、摘要与哈希的
可运行示例见 :doc:`/getting-started/semantics`。
region 标识与带 region 的标注见 :doc:`region`。

分类枚举与语义标注
------------------

.. autoclass:: qaiji.core.semantics.MorphismType
   :members:
   :undoc-members:

.. autoclass:: qaiji.core.semantics.EquivLevel
   :members:
   :undoc-members:

.. autoclass:: qaiji.core.semantics.CartanRole
   :members:
   :undoc-members:

.. autoclass:: qaiji.core.semantics.ConditionModel
   :members:
   :undoc-members:

.. autoclass:: qaiji.core.semantics.SemanticAnnotation
   :members:

操作分类
--------

.. autofunction:: qaiji.core.semantics.classify_operation

.. autofunction:: qaiji.core.semantics.annotate_circuit

数据流：测量与条件读取
----------------------

这里的边从测量或经典赋值连到条件或经典赋值。谓词与赋值表达式只为直接引用的名字连边。

- 来自测量的边不判断先后。即使条件或赋值出现在测量之前，也会形成边。
- 来自变量的边只取源序中在读取之前最近一次的赋值。

来自测量的边不证明因果顺序。读前写入与结果就绪时间由 L2 调度认证。

.. autoclass:: qaiji.core.semantics.MeasurementHandle
   :members:

.. autoclass:: qaiji.core.semantics.ClassicalEdge
   :members:

.. autofunction:: qaiji.core.semantics.build_dataflow_summary

规范摘要与内容哈希
------------------

摘要版本由电路内容决定。不含经典变量声明、经典赋值与谓词条件的电路使用
``SUMMARY_SCHEMA_VERSION``\ （``qaiji.semantic_summary.v0``），摘要中没有 ``classical_vars``。
其余电路使用 ``qaiji.semantic_summary.v1``，摘要总是含 ``classical_vars``。
v1 的常量 ``SUMMARY_SCHEMA_CLASSICAL`` 定义在 ``qaiji.core.semantics.summary``，
不在 ``qaiji.core.semantics`` 的 ``__all__`` 中。

.. autodata:: qaiji.core.semantics.SUMMARY_SCHEMA_VERSION

.. autodata:: qaiji.core.semantics.GATE_COVERAGE_TOTAL

.. autofunction:: qaiji.core.semantics.build_semantic_summary

.. autofunction:: qaiji.core.semantics.canonical_summary_hash

保持性判决与语义句柄
--------------------

.. autoclass:: qaiji.core.semantics.PreservationSummary
   :members:

.. autofunction:: qaiji.core.semantics.check_preservation

.. autoclass:: qaiji.core.semantics.SemanticIRHandle
   :members:

.. autoclass:: qaiji.core.semantics.HandleStatus
   :members:
   :undoc-members:

.. autofunction:: qaiji.core.semantics.freeze_summary

.. autodata:: qaiji.core.semantics.JSONValue
   :no-value:

参考解释器
----------

从 ``qaiji.core.semantics.interpreter`` 显式导入。``qaiji.core.semantics`` 不导出这些名称。

``observe`` 沿给定测量值选中的边执行一张 :class:`~qaiji.core.program.ControlFlowGraph`，
并返回 ``Observation``。它解释测量、赋值、条件门、外部调用与动态帧，不计算量子态。
``evaluate`` 使用相同的参数，只返回访问记录。缺少测量值时，``evaluate`` 抛出 ``GraphError``。

``Observation.status`` 有三个取值：

- ``returned``：执行到返回块。
- ``observed_prefix``：测量循环达到观察窗 ``window``。``next_edge`` 给出已选中而未访问的边。
- ``missing_input``：测量值不足。``request`` 给出未满足的请求位置。

缺少外部调用的返回值时，两个函数都抛出 ``GraphError``，代码为 ``missing_input``。

``Visit`` 记录一次块访问的实参、变量值、门与帧。只有返回块给出返回值。

.. autofunction:: qaiji.core.semantics.interpreter.observe

.. autofunction:: qaiji.core.semantics.interpreter.evaluate

.. autoclass:: qaiji.core.semantics.interpreter.Observation

.. autoclass:: qaiji.core.semantics.interpreter.Visit
