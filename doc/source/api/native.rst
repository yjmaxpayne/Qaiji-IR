L2 原生调度接口
===============

从 ``qaiji.core.native`` 显式导入；包根与 ``qaiji.core`` 不导出这些名称。

相关页面：数值范围与不支持的情形见 :doc:`/core-concepts/native-schedule`；
完整往返示例见 :doc:`/getting-started/native-schedule`。

入口与异常
----------

``lower_to_native(circuit, config, *, conditional_frame="physical")`` 返回已独立认证的
``NativeScheduleIR``。``conditional_frame`` 只能用关键字传入，取值为 ``"physical"`` 或
``"tracked"``；其他取值抛出 ``NativeInputError``。``"physical"`` 在条件体内用 RX90 补偿净帧。
``"tracked"`` 保留净帧非零的比特上的 RZ 与 Z，并把这些比特列入 ``tracked_qubits``。
``validate_native_schedule(circuit, schedule, config)`` 返回 ``NativeValidationReport``；
语义失败由报告表达，结构或输入类型错误仍可能抛出异常。
``qubic_mapping(circuit, schedule, config)`` 重新认证后返回 ``NativeProjection``。
投影不支持经典特性。认证通过后，它仍拒收含经典变量、经典赋值、谓词或追踪比特的调度，
并抛出 ``NativeInputError``。异常的 ``path`` 指向首个经典特性。检查次序为 ``tracked_qubits``、
``assignments``、谓词、``classical_vars``。
配置始终由调用者提供，没有设备默认值。

``NativeInputError`` 继承 ``QaijiIRError`` 与 ``ValueError``，含 ``code``、``path``；构造记录时，
以及 JSON、来源或配置中出现的结构错误，使用此异常。``NativeValidationError`` 继承
``QaijiIRError``，含 ``report`` 与展平的 ``issues``；生成调度或投影
遇到认证失败时抛出。调用方应分别捕获输入错误与认证失败；JSON 解码成功不表示认证成功。

报告按 ``source``、``rules``、``hp``、``schedule`` 分层，组证据另见 ``groups``。
``CheckResult.status`` 的取值为 ``pass``、``fail``、``not_run``、
``not_applicable``；仅 ``fail`` 状态包含 ``issues``。
``valid`` 要求来源层与时序层通过，规则层与矩阵层通过或不适用；未运行不算通过。
失败报告的 ``all_results_ready_ns`` 为 ``None``。

记录字段
--------

下列记录均不可修改、采用 ``slots``、仅接受关键字参数，且不可哈希；
列表或元组输入会复制为元组。
``NativeScheduleIR`` 的两个版本字段、``classical_vars``、``assignments`` 与 ``tracked_qubits``
有默认值，后三项默认为空。``ConditionRegion`` 的 ``bit_index`` 与 ``predicate`` 默认为 ``None``。
其余字段均显式提供。
``source_kernel_ref`` 使用现有 L5 固定配方的 ``sha256:`` 引用。
``SourceLocation.gate_index`` 为顶层索引；顶层操作为 ``body_offset=None``，条件体内操作的 ``body_offset`` 为体内索引。
``SourceGroup`` 的 ``[op_start, op_stop)`` 连续覆盖操作，每组的 ``ordinal`` 从零开始。
测量 ``event_id`` 按事件列表顺序为 ``m0``、``m1``……；条件标识为 ``c`` 加顶层索引。
``ConditionRead`` 按寄存器位序关联最新事件。
``ConditionRegion.predicate`` 是结果为 ``BitType`` 的表达式。给出谓词时，``register_name``、``width``、
``value`` 与 ``bit_index`` 都为 ``None``。``bit_index`` 给出时，条件只检测寄存器的这一位。
``ClassicalAssignment`` 记录源序第 ``gate_index`` 个节点，它把 ``expr`` 的值写入经典变量 ``target``。
``reads`` 按比特序列出表达式引用的每个寄存器比特所读的测量事件，``at_ns`` 是值可用的时刻。

.. list-table:: 公开记录字段（构造时均仅接受关键字参数）
   :header-rows: 1
   :widths: 25 75

   * - 类型
     - 字段
   * - ``CheckResult``
     - ``status``, ``issues``
   * - ``ClassicalAssignment``
     - ``gate_index``, ``target``, ``expr``, ``reads``, ``at_ns``
   * - ``ConditionRead``
     - ``bit_index``, ``event_id``
   * - ``ConditionRegion``
     - ``condition_id``, ``gate_index``, ``register_name``, ``width``, ``value``, ``reads``, ``op_start``, ``op_stop``, ``start_ns``, ``end_ns``, ``bit_index``, ``predicate``
   * - ``GroupEvidence``
     - ``source``, ``rule_id``, ``rule``, ``hp``, ``expected_phase_rad``, ``max_abs_residual``
   * - ``MeasurementEvent``
     - ``event_id``, ``source``, ``operation_index``, ``qubit``, ``register_name``, ``bit_index``, ``end_ns``, ``ready_ns``
   * - ``NativeIssue``
     - ``code``, ``path``, ``source``, ``operation_index``, ``message``
   * - ``NativeOperation``
     - ``kind``, ``qubits``, ``params``, ``source``, ``ordinal``, ``start_ns``, ``duration_ns``, ``resources``, ``condition_id``
   * - ``NativeProjection``
     - ``source_kernel_ref``, ``operations``, ``conditions``, ``events``, ``end_ns``, ``all_results_ready_ns``
   * - ``NativeScheduleIR``
     - ``source_kernel_ref``, ``num_qubits``, ``registers``, ``operations``, ``groups``, ``events``, ``conditions``, ``end_ns``, ``schema_version``, ``ruleset_version``, ``classical_vars``, ``assignments``, ``tracked_qubits``
   * - ``NativeValidationReport``
     - ``source``, ``rules``, ``hp``, ``schedule``, ``groups``, ``all_results_ready_ns``
   * - ``OperationSpec``
     - ``kind``, ``qubits``, ``duration_ns``, ``resources``, ``result_latency_ns``
   * - ``ProjectedOperation``
     - ``operation_index``, ``operation``, ``labels``, ``event_id``, ``result_ready_ns``
   * - ``QubitResource``
     - ``qubit``, ``resource``
   * - ``RegisterDecl``
     - ``name``, ``size``
   * - ``ScheduleConfig``
     - ``qubit_resources``, ``operation_specs``, ``cz_couplings``
   * - ``SourceGroup``
     - ``source``, ``rule_id``, ``op_start``, ``op_stop``, ``phase_rad``
   * - ``SourceLocation``
     - ``gate_index``, ``body_offset``

``ProjectedOperation.labels`` 为中性消费标签，测量项同时带 ``event_id`` 与
``result_ready_ns``。``NativeProjection.events`` 和 ``conditions`` 保留完整关联。
``NativeScheduleIR.to_json()`` 先重新检查声明字段，再序列化这些字段；
``NativeScheduleIR.from_json(text)`` 恢复完整调度记录，不保存配置或认证报告；
读回记录后，须再次调用 ``validate_native_schedule`` 认证。

自动生成的接口说明
------------------

.. automodule:: qaiji.core.native
   :members:
   :undoc-members:
   :show-inheritance:
