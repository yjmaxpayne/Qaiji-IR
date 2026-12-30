代码地图
========

本页说明每一层的源码在哪个目录、测试在哪个目录，以及参与开发时先读哪些文件。
开发环境、必跑检查与提交规范见 :doc:`contributing`。

源码与测试的对应
----------------

下表「源码」「测试」两列中的路径都相对于仓库根目录。每个子包的 ``__init__.py`` 用 ``__all__`` 列出该子包的
公开名称；先读它，再读入口函数所在的文件。

.. list-table:: 层、源码与测试
   :header-rows: 1
   :widths: 16 30 24 30

   * - 层
     - 源码
     - 测试
     - 入口函数所在的文件
   * - 包根
     - ``src/qaiji/__init__.py``、``exceptions.py``、``constants.py``、``version.py``
     - ``tests/test_public_api.py``、``tests/test_distribution.py``
     - ``__init__.py``：包根冻结导出
   * - 前端：电路模型
     - ``src/qaiji/core/circuit.py``、``classical.py``、``loop.py``、``classical_expr.py``
     - ``tests/core/``
     - ``circuit.py``：``Circuit``、``Gate``、``GateType``。``loop.py``：``LoopedCircuit``。
       ``classical_expr.py``：``evaluate``、``value_range``
   * - 前端：编解码器
     - ``src/qaiji/codec/``
     - ``tests/codec/``
     - ``qasm3.py``：``from_qasm3``、``parse_qasm3``、``to_qasm3``
   * - 约定
     - ``src/qaiji/core/conventions.py``
     - ``tests/core/test_conventions*.py``
     - ``conventions.py``：权威常量与 ``self_check``
   * - L0
     - ``src/qaiji/core/waveform/``
     - ``tests/waveform/``
     - ``model.py``：``WaveformIR``。``sampling.py``：``sample_play``。
       ``codec.py``：``load_waveform``、``waveform_id``
   * - L1
     - ``src/qaiji/core/pulse/``
     - ``tests/pulse/``
     - ``model.py``：``PulseProgramIR``。``check.py``：``check_pulse_program``。
       ``codec.py``：``load_pulse_program``、``pulse_program_id``
   * - L2
     - ``src/qaiji/core/native/``
     - ``tests/native/``
     - ``api.py``：``lower_to_native``；``validation.py``：``validate_native_schedule``；
       ``projection.py``：``qubic_mapping``
   * - L3
     - ``src/qaiji/core/program/`` 的 ``cfg.py``、``graph_codec.py``、``flow.py``、``call.py``、``origin.py``，
       ``src/qaiji/codec/graph.py``，``src/qaiji/core/semantics/interpreter.py``
     - ``tests/m8/`` 的 ``test_graph.py``、``test_origin.py``、``test_oracle.py``
     - ``cfg.py``：``ControlFlowGraph``。``codec/graph.py``：``parse_graph``、``build_graph``。
       ``interpreter.py``：``observe``
   * - L4
     - ``src/qaiji/core/semantics/``
     - ``tests/semantics/``
     - ``registry.py``：``annotate_circuit``；``dataflow.py``；``summary.py``；
       ``preservation.py``：``check_preservation``
   * - L5
     - ``src/qaiji/core/program/``
     - ``tests/program/``
     - ``validation.py``：``compute_kernel_ref``、``validate_program``
   * - L5 / L2
     - ``src/qaiji/core/program_native/``
     - ``tests/program_native/``
     - ``bridge.py``：``bridge_program_native``
   * - P
     - ``src/qaiji/core/physical/``
     - ``tests/physical/``
     - ``model.py``：记录类型；``validation.py``：``check_problem``；
       ``results.py``：``check_result``；``capabilities.py``：``match_capabilities``
   * - T
     - ``src/qaiji/core/trace/``
     - ``tests/trace/``
     - ``model.py``：值类型。``codec.py``：``load_*``、``dump_*``。
       ``check.py``：``check_certificate``、``verify_declared_limits``
   * - 规则的证明
     - ``proofs/``
     - ``tests/conformance/test_formal_rules.py``
     - ``proofs/check.sh``：构建证明并导出规则表，见 :doc:`formal-proofs`

L3 没有单独的子包。控制流图的职责按文件划分如下：

- ``core/program/cfg.py`` 定义区域、块和边，并计算规范图与语义摘要。
- ``core/program/graph_codec.py`` 读写 ``qaiji.cfg/1`` 图文档。
- ``core/program/flow.py`` 检查变量取值，并按测量结果追踪取值。
- ``core/program/call.py`` 按调用点检查实参顺序和函数声明。
- ``core/program/origin.py`` 检查来源表与 L4 引用，再创建索引。
- ``codec/graph.py`` 从 OpenQASM 3 子集或图文档读取图，并把错误定位到源码。
- ``core/semantics/interpreter.py`` 是参考解释器。

语义摘要只取决于规范图。来源摘要取决于文件摘要和来源表。各项检查的规则见
:doc:`/core-concepts/hybrid-control`。

电路的条件节点、经典变量与赋值在 ``core/classical.py`` 中定义，
有界循环在 ``core/loop.py`` 中定义，经典表达式在 ``core/classical_expr.py`` 中定义。
依赖边由 L4 的 ``dataflow.py`` 生成，读前写入与结果就绪由 L2 的 ``validation.py`` 检查。

L0 的布局、切片与回放清单分别在 ``core/waveform/`` 的 ``layout.py``、``wire.py`` 与 ``replay.py`` 中，
测试见 ``tests/m8/test_wireq.py``。
T 层的 ``qaiji.trace/2`` 与证书 2.0 在 ``core/trace/`` 的六个私有模块中：
``_trace_log.py`` 读写日志，``_identity.py`` 与 ``_events.py`` 读取身份与访问，
``_links.py`` 检查链接，``_certificate.py`` 检查证书，``_evidence.py`` 检查样例清单。

``core/program/flow.py`` 检查变量取值。它还根据测量结果追踪取值。
``codec/graph.py`` 从 OpenQASM 3 子集读取控制流图。
它也能读取原图文档。文档和已有图共用操作和取值检查。
``bind_graph_calls`` 检查每条到达路径上的本轮测量。
它按原块和操作下标记录每次调用的测量槽。
``build_graph`` 把 ``entry_values`` 传给 ``bind_graph_calls``。
绑定时，入口快照还包括形参表外的初值名。
支配块的同名测量会清除该快照。
图入口按条件的末次定义和计数回边区分循环计数与嵌套条件。
图入口还按支配块快照和各入边的实参追溯轮号来源。
各块可以使用不同的局部名。各路径必须从循环头的同一个形参读取轮号。
图入口按实参位置检查回边是否把递增结果传回该形参。
``core/program/call.py`` 按调用点检查实参顺序和函数声明。
``codec/graph.py`` 的 ``parse_program`` 提取条件头、循环头、break 和操作的字节位置。
它分别记录外部声明、每条调用语句、帧修正和播放的位置。
源码入口把函数表错误关联到声明。它把调用绑定错误关联到调用语句。
源码入口按原文定位版本头。循环计数超过 32767 时，诊断保留图内路径和循环头行列。
同一模块的 ``graph_payload`` 从原图生成 L4 操作表和来源表。
``core/program/origin.py`` 在创建索引前检查字节区间、图文档指针和 L4 引用。
同一模块将折叠的空臂关联到规范图中的条件块和条件边。
图入口测试见 ``tests/m8/test_origin.py``。

``src/qaiji/core/_codec.py`` 是 L1、L0、P、T 层与 ``core/loop.py`` 共用的私有模块，提供编码原语与严格 JSON 解析。
它不在 ``qaiji`` 或 ``qaiji.core`` 的 ``__all__`` 中。各层的编解码测试覆盖它。

``src/qaiji/core/invariants.py`` 绑定各层的检查输入与稳定的不变量诊断。
入口为 ``check_invariants``、``check_waveform_events`` 与 ``check_cross_layer``，
接口见 :doc:`/api/program`。一致性测试在 ``tests/conformance/`` 中。

``src/qaiji/core/gate_matrix.py`` 是 L2 与 L4 共用的中立模块，提供源门的矩阵定义。
L2 的原生检验与 L4 的 region 判决都用它。它不在 ``qaiji`` 或 ``qaiji.core`` 的 ``__all__`` 中。

测试共用的电路工厂在 ``tests/factories.py`` 中。``tests/conftest.py`` 在运行任何测试之前
执行约定自检 ``self_check``\ ；自检失败时，每个测试都在准备阶段报错。

入手顺序
--------

1. 读 :doc:`/core-concepts/architecture` 与 :doc:`/core-concepts/layer-relations`，
   确定要改动的层，以及该层与相邻层之间的连接检查什么、不检查什么。
2. 读 ``src/qaiji/__init__.py`` 与 ``tests/test_public_api.py``，确认包根的冻结导出。
   改动包根导出就是改动公开契约。
3. 读目标层的测试目录，再读入口函数所在的文件。测试记录了该层的契约。
4. 按 :doc:`contributing` 的「测试与 TDD」一节，先写失败的测试，再改实现。
5. 改动公开接口时，同步更新对应的概念页、入门页与接口页；
   入门页的示例由 ``make -C doc doctest`` 执行。

改动公开契约之前
----------------

下列改动影响下游适配器，须先确认范围：

- 改动 OpenQASM 3 文本往返的格式契约：提升 ``IR_SCHEMA_VERSION``，并在 ``CHANGELOG.md``
  中记录，见 :doc:`/api/constants`。
- 改动基矢或相位约定：跨库证伪测试必须仍然有效，见 :doc:`contributing` 的「跨库证伪测试」一节
  与 :doc:`/core-concepts/conventions`。
- 新增层级或扩大公开接口：先在议题或设计文档中对齐范围，见 :doc:`contributing` 的「范围提醒」一节。
