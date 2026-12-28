L1 脉冲接口
===========

从 ``qaiji.core.pulse`` 显式导入。包根与 ``qaiji.core`` 不导出这些名称。
公开入口导入的模块直接使用标准库和以下包外模块。

1. ``qaiji.exceptions`` 和 ``qaiji.core._codec`` 提供异常与编解码工具。
2. ``qaiji.core.classical_expr`` 定义经典表达式。
3. ``qaiji.core.native`` 及其 ``model`` 模块提供 L2 原生调度类型。

公开入口不导入以下两个私有模块。
``_frames`` 在执行时从 ``qaiji.core.program.call`` 和 ``qaiji.core.program.cfg`` 导入类型。
它还从 ``qaiji.core.program.flow`` 导入位条件解析函数。
``_external`` 只在类型检查时从 ``qaiji.core.program.call`` 导入 ``BoundCall``。

相关页面：层的角色、规则与边界见 :doc:`/core-concepts/pulse`。可运行示例见
:doc:`/getting-started/pulse`。L2 输入见 :doc:`native`。
L0 采样见 :doc:`waveform`。跨层不变量检查 ``check_invariants`` 见 :doc:`program`。

入口与异常
----------

``PulseProgramIR`` 的构造入口检查全部 L1 不变量，不合法的记录无法构造。
``check_pulse_program(program, schedule)`` 检查 L1 程序与生成它的 L2 调度一致：
引用、时间、来源、目标帧、覆盖与测量。检查项的完整列表见自动生成的接口说明。
不一致时抛出 ``PulseContractError``，诊断的 ``category`` 为 ``SCHEDULE_MISMATCH``。

L2 含经典特性时，本函数还比较测量读取的来源与时刻、L2 变量的声明，以及每个 L2 变量的写入值与时刻。
L2 没有赋值的变量可以不在 L1 中声明。无论 L2 是否含经典特性，本函数都检查经典记录的来源下标、谓词记录与追踪帧。
经典记录的 ``source`` 不为 ``None`` 时，须是 L2 操作的合法下标，否则诊断的 ``code`` 为 ``SOURCE``。
L2 含经典特性时，测量读取的来源错误仍先报告为 ``READ_SOURCE``。
谓词记录与 L2 的谓词条件一一对应。记录的变量在条件开始时等于谓词的值。
追踪帧恰好是各追踪比特的单比特驱动帧，每个帧有独占的相位变量。

L1 不能把多次测量合成一个字。所以谓词或赋值按名读取多比特寄存器时，本函数拒收该调度。
诊断的 ``code`` 为 ``SCHEDULE_CLASSICAL``，``message`` 给出该读取在 L2 调度中的路径。
1 位寄存器可以按名读取。

主要局限：

* 值的比较是结构性的。本函数拒收代数上等价但写法不同的表达式，也拒收省略了多余写入的 L1 程序。
* 不检查寄存器是否在读取前被后来的测量覆盖，也不检查 ALU 延迟。它们由目标负责。
* 不检查动态参数使用的变量与数值。动态参数可以使用任一已声明变量，包括追踪帧的相位变量。
  也不比较 ``Play`` 的相位。
* 对 ``Assign`` 与 extern 读取，只检查 ``source`` 是否在范围内，不检查它的归属。
* 相位变量在时刻 0 的值定义为 0。目标必须在首次使用前把它置为 0，本函数不能验证这一点。
* L2 没有经典特性时，不检查 L1 变量的来源与取值。
* 过深的表达式可能抛出 ``RecursionError``。

字段宽度
--------

``FieldSpec(width, modular=False)`` 描述目标的一个脉冲字段：位宽与是否取模。
``width`` 不是不小于 1 的整数，或 ``modular`` 不是布尔值时，诊断码为 ``FIELD_SPEC``。

``check_field_widths(program, fields)`` 检查经典变量能否写入目标的脉冲字段。
检查对象是带 ``dynamic`` 的 ``Play`` 与追踪帧的相位变量。每个用途依次检查：

1. ``fields`` 描述了该字段。``phase`` 字段须描述为取模字段。
2. 变量声明宽度等于字段宽度。比特的宽度为 1。
3. 取模字段不做值域检查，函数把该用途的路径记入返回值。
4. ``amplitude`` 的变量值域按小数位换算后落在 [-1, 1]。``frequency`` 与 ``envelope``
   的变量值域落在 ``table`` 的下标范围内。

函数返回取模用途的 JSON Pointer 路径元组。程序没有经典段时返回空元组。
检查失败时抛出 ``PulseContractError``，类别为 ``INVALID_PROGRAM``。
字段未描述或 ``phase`` 描述为非取模时，诊断码为 ``FIELD_SPEC``。
宽度不等时为 ``FIELD_WIDTH``。值域无法证明在范围内时为 ``FIELD_RANGE``。

``dump_pulse_program(program)`` 返回规范字节。``load_pulse_program(data)`` 严格解码字节，
再经构造入口检查全部不变量。``pulse_program_id(program)`` 返回内容身份
``sha256(schema + b"\0" + 规范字节)``。``native_schedule_ref(schedule)`` 返回 L2 调度的引用
``sha256(schema_version + b"\0" + to_json() 字节)``，用于填写 ``source_schedule_ref``。
两者都返回带 ``sha256:`` 前缀的小写十六进制摘要。

``frame_phase(program, play)`` 返回 ``play`` 的静态相位：帧初相、同一帧上
``at_ns <= play.start_ns`` 的 ``ShiftPhase`` 增量与 ``play.phase_rad`` 之和，单位 rad，不取模。
追踪帧只累加无条件常量。其他帧累加全部常量。
``carrier_phase(program, play, t_ns)`` 返回绝对时刻 ``t_ns`` 的静态载波相位
``2π·f·t·1e-9 + 静态相位``。两个函数都不读取运行时的变量。
在追踪帧上，实际发出的相位是静态相位加 2π 乘以帧变量，按 2π 取模。
``play.dynamic`` 的字段是 ``phase`` 时，实际发出的相位是静态相位加 2π 乘以该变量，按 2π 取模。
``phases_equal(a, b)`` 按 2π 取模比较两个相位，
容差为 ``PHASE_ATOL``\ （1e-10）。

``PulseContractError`` 继承 ``QaijiIRError``，携带不可变的 ``PulseDiagnostic`` 序列。
每条诊断含 ``category``、``code``、``path`` 与 ``message``。``category`` 为
``INVALID_PROGRAM``\ （记录违反 L1 规则）、``SCHEDULE_MISMATCH``\ （程序与 L2 调度不一致）
或 ``resources``\ （独立端口资源映射不一致）。
文本字段须为非空字符串，且只含 Unicode 标量值。孤立代理项的诊断码为 ``UNICODE``。

记录字段
--------

下列记录均不可修改、采用 ``slots``、仅接受关键字参数，且不可哈希。
时间为整数 ns，频率为整数 Hz，相位为 rad，幅度为无量纲值，范围 [-1, 1]。
``PulseProgramIR.schema`` 的默认值为 ``PULSE_SCHEMA``\ （``qaiji.pulse/0.1``）。
程序带经典段 ``classical``，或任一 ``Play`` 带 ``dynamic`` 时，须使用 ``qaiji.pulse/0.2``。
该字面量的常量不在 ``qaiji.core.pulse`` 的 ``__all__`` 中。
不含经典特性的程序写 ``qaiji.pulse/0.2`` 时，诊断码为 ``NON_CANONICAL``。
其他 schema 不符时，诊断码为 ``SCHEMA``。

.. list-table:: 公开记录字段（构造时均仅接受关键字参数）
   :header-rows: 1
   :widths: 25 75

   * - 类型
     - 字段
   * - ``Port``
     - ``id``, ``role``, ``targets``
   * - ``Frame``
     - ``id``, ``port``, ``frequency_hz``, ``phase_rad``
   * - ``Envelope``
     - ``shape``, ``rel_sigma``, ``beta_ns``
   * - ``Play``
     - ``frame``, ``start_ns``, ``duration_ns``, ``envelope``, ``amplitude``, ``phase_rad``, ``condition_id``, ``source``, ``dynamic``
   * - ``ShiftPhase``
     - ``frame``, ``at_ns``, ``delta_rad``, ``origin``, ``condition_id``, ``source``, ``delta_var``
   * - ``Acquire``
     - ``port``, ``start_ns``, ``duration_ns``, ``event_id``, ``condition_id``
   * - ``PulseProgramIR``
     - ``source_schedule_ref``, ``ports``, ``frames``, ``instructions``, ``conditions``, ``end_ns``,
       ``classical``, ``schema``
   * - ``DynamicParam``
     - ``field``, ``var``, ``table``
   * - ``ClassicalSection``
     - ``vars``, ``ops``, ``tracked_frames``, ``predicates``
   * - ``ReadFproc``
     - ``at_ns``, ``dest``, ``fproc``, ``source``
   * - ``Assign``
     - ``at_ns``, ``dest``, ``expr``, ``source``
   * - ``PulseDiagnostic``
     - ``category``, ``code``, ``path``, ``message``

``Port.role`` 取 ``drive``、``readout``、``acquire``、``flux``、``coupler_flux`` 或 ``two_body_drive``。
``two_body_drive`` 允许非零帧载频。只有 CZ 的 Play 接受该角色。
其 ``targets`` 必须恰为 CZ 的两个比特，顺序不限。
``flux`` 与 ``coupler_flux`` 保留目标子集规则，帧载频必须为零。
``Envelope.shape`` 取 ``constant``、``gaussian`` 或 ``drag``。
``DynamicParam.field`` 取 ``phase``、``amplitude``、``frequency`` 或 ``envelope``，
其他值的诊断码为 ``DYNAMIC_PARAM``。
``ShiftPhase.origin`` 取 ``gate``\ （来自 Z 或 RZ）或 ``correction``\ （来自 CZ）。

``ShiftPhase`` 必须指定一个增量。常量用 ``delta_rad``，单位为弧度。
只有追踪帧能用 ``delta_var`` 引用已声明的位变量或定点变量。
定点变量的单位为圈。静态 Z 或 RZ 的调度检查要求常量。
两种格式的常量记录都只写 ``delta_rad``。
``qaiji.pulse/0.2`` 的变量记录用 ``delta_var`` 替换该字段。

构造时还检查经典段的引用与条件区间的相位：

* 帧使用变量增量时，同帧的 ``Play`` 不得再带动态参数。
  冲突时，诊断码为 ``dynamic_operand_conflict``。

* ``ReadFproc`` 读取 ``measurement`` 寄存器时，``key`` 须是某条 ``Acquire`` 的 ``event_id``，
  否则诊断码为 ``FPROC_SOURCE``。
* 程序必须引用每个声明的变量。引用可以来自动态参数或变量增量。
  经典操作、追踪帧和谓词绑定也可引用变量。
  变量没有引用时，诊断码为 ``UNUSED_VAR``。
* 每个条件区间内，未追踪帧上条件 ``ShiftPhase`` 的增量之和按 2π 取模须为 0，
  否则诊断码为 ``CONDITION_PHASE``。追踪帧上的条件增量加到帧变量，不受此限。

独立端口资源映射
----------------

``PortResourceEntry(port, resources)`` 与 ``PortResourceMap(pulse_program_ref, entries, schema)``
均只接受关键字参数。记录不可修改，采用 ``slots``，不可哈希。
``resources`` 必须非空、唯一且按升序排列。``entries`` 必须按端口名升序排列，端口不得重复。
``entries`` 可以为空。映射通过 ``pulse_program_ref`` 绑定 L1 内容身份，不向 L1 增加字段。
映射 schema 为 ``PORT_RESOURCES_SCHEMA``\ （``qaiji.port_resources/0.1``）。

``dump_port_resources(mapping)`` 编码规范 UTF-8 JSON 字节。
``load_port_resources(data)`` 严格解码，拒绝重复键、未知字段与错误版本。
``port_resources_id(mapping)`` 返回 ``sha256(schema + b"\0" + 规范字节)`` 的带前缀摘要。

``check_port_resources(schedule, pulse, mapping)`` 检查每条带 ``source`` 的 Play。
端口映射的资源必须是该 Play 来源 L2 操作资源的子集。
检查器逐条检查共用同一端口的 Play。
Acquire、ShiftPhase 与无来源 Play 不参与覆盖检查。
检查器验证 L2 调度引用和来源下标。其余一致性由 ``check_pulse_program`` 检查。

映射错误抛出 ``PulseContractError``，类别为 ``resources``：

.. list-table:: 资源映射诊断
   :header-rows: 1

   * - 码
     - 条件与路径
   * - ``RESOURCE_REF``
     - L1 引用错配。路径为 ``/pulse_program_ref``。
   * - ``RESOURCE_PORT``
     - 未知端口。路径为 ``/entries/<i>/port``。
   * - ``RESOURCE_MISSING``
     - Play 端口缺少映射。路径为 ``/instructions/<i>``。
   * - ``RESOURCE_COVERAGE``
     - 映射资源超出来源资源。路径为 ``/instructions/<i>``，消息包含 Play 下标。

自动生成的接口说明
------------------

.. automodule:: qaiji.core.pulse
   :members:
   :undoc-members:
   :show-inheritance:
