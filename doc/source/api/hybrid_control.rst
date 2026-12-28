L3 混合控制接口
===============

L3 没有单独的子包。它的接口分布在下列模块中，都须显式导入。

.. list-table:: L3 接口与导入路径
   :header-rows: 1
   :widths: 34 44 22

   * - 模块
     - 内容
     - 说明
   * - ``qaiji.core.program``
     - 控制流图、外部调用类型、图文档的读写与检查
     - 本页
   * - ``qaiji.codec.graph``
     - 从 OpenQASM 3 或图文档读取控制流图
     - 本页
   * - ``qaiji.core.semantics.interpreter``
     - 按给定测量值执行控制流图
     - 本页
   * - ``qaiji.core.classical_expr``
     - 经典类型、表达式与求值
     - :doc:`classical_expr`
   * - ``qaiji.core``
     - 电路的条件节点、经典赋值与有界循环
     - :doc:`core`
   * - ``qaiji.core.semantics``
     - 条件与赋值的依赖边
     - :doc:`semantics`

``qaiji`` 与 ``qaiji.codec`` 的 ``__all__`` 不含 ``qaiji.codec.graph`` 的名称。
``qaiji.core.semantics`` 的 ``__all__`` 不含解释器的名称。

相关页面：规则与限制见 :doc:`/core-concepts/hybrid-control`。可运行示例见
:doc:`/getting-started/hybrid-control`。图诊断代码见 :doc:`graph_errors`。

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

.. autodata:: qaiji.core.program.CFG_VERSION

   控制流图文档的格式版本。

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

参考解释器
----------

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
