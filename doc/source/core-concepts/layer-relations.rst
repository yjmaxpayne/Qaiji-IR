层间关联
========

本页列出各层之间的连接：每条连接由哪个接口实现，检查什么，不检查什么。
各层自身的语义见对应页面。层的角色与实现状态见 :doc:`architecture`。

当前实现的数据流
----------------

当前实现中，一个程序按下面的顺序经过各层：

1. :func:`qaiji.from_qasm3` 把 OpenQASM 3 源码解析为类型化电路；
   :func:`qaiji.to_qasm3` 输出规范文本。
2. L4 为电路分类并生成规范摘要；L3 的条件与赋值依赖作为经典边记录在摘要中。
3. L2 把电路展开为 CZ 基底调度，并独立认证来源、规则、矩阵与时序，
   包括条件是否读取最近一次测量、是否晚于结果就绪时刻。
4. L5 程序通过 ``kernel_ref`` 引用电路；``kernel_ref`` 就是电路 L4 规范摘要的哈希。
5. ``bridge_program_native`` 先校验 L5 程序，再认证每次调用绑定的 L2 调度，
   最后把 L2 测量事件关联到 L5 调用与输出。
6. 后端按设备校准构造 L1 程序。``check_pulse_program`` 检查该程序与 L2 调度一致。
   ``sample_play`` 只给出单条静态 ``Play`` 的 L0 参考样本，拒收追踪帧上的 ``Play`` 与
   含动态参数的 ``Play``。

P 层不在这条链上：它单独描述连续演化问题，不读取电路或调度。
T 层也不在这条链上：它检查外部提供的轨迹日志与保持证书，不从链上的对象采集轨迹。

已实现的连接
------------

.. list-table:: 已实现的层间连接
   :header-rows: 1
   :widths: 16 22 31 31

   * - 连接
     - 接口
     - 检查
     - 不检查
   * - OpenQASM 3 与电路
     - ``from_qasm3``、``to_qasm3``
     - 只接受所支持的语法子集，其余构件以明确的异常拒收；序列化输出规范文本。
     - 外部 OpenQASM 3 工具是否接受该程序；语义判断不以此为判据。
   * - 电路与 L4
     - ``annotate_circuit``、``build_semantic_summary``、``check_preservation``
     - 为每个节点分类；用 R1–R4 判决逐位置变换。
     - 规则域之外的变换（返回 ``unsupported``）；不证明等价。
   * - L4 与 L3
     - ``build_dataflow_summary``
     - 按直接引用的名字连边：寄存器或其中一位连到写入它的测量，经典变量只连到源序中在读取之前、最近一次写入它的赋值。
     - 测量与读取其结果的条件或赋值的先后顺序。
   * - L3 控制流图与 L4
     - ``index_program``、``qaiji.codec.graph.graph_payload``
     - L4 操作的个数、所属块、块内次序与内容都和图相同；每个来源指向图中的位置或源码的字节区间。
     - 图的执行结果；两张图是否等价。
   * - L3 与 L2
     - ``validate_native_schedule``
     - 条件与赋值读取的每一位都引用其最近一次测量；条件区域与赋值的时刻不早于输入可用的时刻；谓词与赋值和源电路一致。
     - 运行时反馈与真实分支执行。
   * - L4 与 L5
     - ``compute_kernel_ref``、``validate_program``
     - 重新计算每个被引用电路的规范摘要哈希；核对输出寄存器的声明与测量写入。
     - 解析表之外的对象；``calibration_set_ref`` 与 ``device_profile_ref`` 的内容。
   * - L5 与 L2
     - ``bridge_program_native``
     - 先校验 L5，再按调用逐个认证 L2 绑定；输出每次调用的测量事件与每位最后一次测量。
     - 测量比特值、概率与采样结果。
   * - L2 与 L1
     - ``check_pulse_program``、``native_schedule_ref``
     - L1 程序引用该调度。结束时刻与条件区间与调度一致。每条指令的时间、来源、目标帧与条件与 L2 操作一致。每个 Z、RZ 在本比特的每个驱动帧上各有 1 条 gate ``ShiftPhase``，增量为 −θ。correction ``ShiftPhase`` 只来自 CZ。每个 RX90、CZ、MEASURE 至少有 1 条 ``Play``。每个 MEASURE 恰有 1 条读出 ``Play``。每个测量事件有 1 条 ``Acquire``。经典段与 L2 的经典特性一致。
     - 脉冲参数是否符合设备校准；动态参数使用的变量与数值；``Play`` 的相位；ALU 延迟。其余局限见 :doc:`/api/pulse`。L2 到 L1 的降级由后端完成。
   * - L1 与 L0
     - ``sample_play``、``pulse_program_id``
     - ``WaveformIR.source_pulse_ref`` 符合 sha256 引用格式。``sample_play`` 只给出单条静态 ``Play`` 的参考样本，拒收追踪帧上的 ``Play`` 与含动态参数的 ``Play``。
     - ``source_pulse_ref`` 是否等于某个 ``pulse_program_id``。``WaveformIR`` 的样本是否等于参考采样。整段物化由后端完成。
   * - L2 与下层
     - ``qubic_mapping``
     - 重新认证调度后输出中性操作标签。
     - 指令集操作码由后端选择。DAC 样本与波形属于 L0。

约定与 P 层的连接
-----------------

.. list-table:: 约定与侧层的连接
   :header-rows: 1
   :widths: 16 22 31 31

   * - 连接
     - 接口
     - 检查
     - 不检查
   * - 约定与适配层
     - ``qaiji.core.conventions`` 中的常量、``self_check``
     - 能级标签、按能级标签的比特转换与 RZ 相位约定彼此一致。
     - 两张映射表同时翻转的情形；这类错误由跨库证伪测试检查，见 :doc:`conventions`。
   * - 约定与 P 层
     - ``Provenance.basis_mapping``
     - 结构检查：每个逻辑比特只映射一次，每个站点也只被映射一次；``zero_label`` 与 ``one_label``
       是该站点上两个不同的基矢标签。
     - 标签与 :doc:`conventions` 中常量的对应关系。
   * - P 层与 L5
     - ``Provenance.program_ref``
     - 可选字符串。
     - 是否为有效的 ``kernel_ref``，或是否指向某个 L5 程序。
   * - T 层与 L4
     - ``SymbolicLevel.level``、``check_certificate``
     - ``SymbolicLevel`` 使用 L4 的 ``EquivLevel``。检查器只判决 ``EXACT`` 与 ``UP_TO_PHASE``，
       其他级别返回失败码 ``SYMBOLIC_LEVEL_UNDECIDABLE``。
     - 证书中的符号级别是否由 L4 的 ``check_preservation`` 实际得出。

尚未实现的连接
--------------

- L3 控制流图与 L2：当前没有接口把控制流图降级到 L2 调度。后端须自行完成这一步。
- L4 与 P：架构图中的双向虚线。当前没有接口把 L4 语义投影到 P 层问题。
- T 层与 L3、L1、L0：架构图中的轨迹采集。T 层定义测量与分支事件的日志格式，
  但当前没有接口从 L3、L1、L0 对象生成这些日志。
- 跨层的保语义证明：每条连接只做上表所列的检查，不组合成端到端的证明。
