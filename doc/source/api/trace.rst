T 轨迹与保持证书接口
====================

从 ``qaiji.core.trace`` 显式导入；包根与 ``qaiji.core`` 不导出这些名称。
本层只依赖标准库与 ``qaiji``。

相关页面：层的角色、规则与边界见 :doc:`/core-concepts/trace`。可运行示例见
:doc:`/getting-started/trace`。

值类型
------

``TraceLog`` 保存一条来源记录的事件，``TraceSource`` 标识该记录；本层不解析记录格式。
``TraceEvent`` 是一个测量、分支或可观测事件。
事件按规范顺序排列：测量在前，按 id 排序；其次是分支，按（键长，键）排序；
最后是可观测量，按名称排序。id 唯一。

``PreservationCertificate`` 给出一个程序的符号级别与数值判决。
符号级别与数值判决是两个独立字段；任何判决都不改变符号级别。
证书的 ``numerical_verdict`` 必须等于 ``numerical_verdict_of`` 的结果：
任一比较超限时为 ``exceeded``；否则有层被排除时为 ``excluded``；否则为 ``within``。
``ToleranceTable`` 是冻结容差文件，每个跨层比较名一项。

证书还使用下列值类型：

- ``Comparison`` 记录一项数值比较及支撑它的事件。
- ``Exclusion`` 记录主导键与期望键不同的层。
- ``SymbolicLevel`` 记录一个降级阶段的符号等价级别。
- ``ResultLatency`` 记录测量结果的假定延迟与来源。
- ``ToleranceEntry`` 记录一个量的校准离散度与容差。``ToleranceSource`` 标识容差文件与选取规则。

``Assumptions`` 记录证书的假设，检查与引用都不使用这些假设。
``measurement_source`` 取 ``adc``、``injected`` 或 ``none``。
``readout_model`` 取 ``static_photon_number``。1.0 遗留对象的这两个字段为 ``None``。

``declared_limits`` 是证书声明的边界，规则如下：

1. 每项只取 ``readout_chain_bypassed``、``readout_resonator_static``、
   ``sync_controller_harness`` 之一。
2. 各项须按字典序升序排列，且不重复。1.0 遗留对象为空元组。
3. ``measurement_source`` 为 ``injected`` 时，须声明 ``readout_chain_bypassed``。
4. ``readout_model`` 为 ``static_photon_number`` 时，须声明 ``readout_resonator_static``。

``PreservationCertificate`` 的构造只接受模式 ``qaiji.t.preservation_certificate/1.1``。

值或编码文档违反本层契约时，抛出 ``TraceInputError``。

编解码
------

``dump_trace_log``、``dump_certificate``、``dump_tolerances`` 输出规范 JSON 字节。
三类文档中的浮点数都写为 binary64 十六进制字符串。
``load_trace_log`` 只接受 ``qaiji.t.trace_log/1.0``。
``load_tolerances`` 只接受 ``qaiji.t.tolerances/1.0``，不检查精度阶梯。
``load_certificate`` 接受 ``qaiji.t.preservation_certificate/1.1`` 与遗留的 ``/1.0``。
``dump_certificate`` 把 1.0 遗留证书按原 1.0 形式写回。

证书检查
--------

``check_certificate`` 用轨迹日志、理想主导键、冻结容差文件与结果文档，
独立重算证书中的每条结论。
它返回无重复、顺序固定的失败码；证书成立时返回值为空。
检查每个引用时，依次检查其种类、记录与事件；引用有误时，不进入后续检查。
每份文档先核对哈希，再解析。
检查器只判决 ``EXACT`` 与 ``UP_TO_PHASE`` 两个符号级别。
其他级别不抛出异常，检查器返回失败码 ``SYMBOLIC_LEVEL_UNDECIDABLE``。

整数序列观测
------------

``emission_cycles`` 与 ``branch_sequence`` 比较的证据是整数序列，不是布居。
两侧的 ``o:emission_cycles`` 或 ``o:branch_sequence`` 事件经 ``result_digest``
引用一份 ``integer_sequence`` 文档。
``dump_integer_sequence`` 输出该文档的规范 JSON 字节，
形如 ``{"kind":"integer_sequence","values":[...]}``。
元素须为 ``int``，``bool`` 与浮点数被拒收。事件值须等于序列长度。

检查器按事件 id 区分文档种类，规则如下：

1. 这两个事件须引用整数序列文档，其他可观测事件不得引用它。违反时返回 ``OBSERVATION_MISMATCH``。
2. 整数序列文档不做布居重算。
   文档无法解码、元素不是 ``int`` 或事件值不等于长度时，返回 ``OBSERVATION_MISMATCH``。
3. 两个比较的差值由两侧文档重算，算法由 ``sequence_delta`` 给出：

   - ``emission_cycles`` 取逐元素差的最大绝对值，两序列都为空时为 0。
     长度不等时差值无定义。
   - ``branch_sequence`` 取逐位置不一致的个数，加两序列的长度差。

4. 差值无法重算时返回 ``VERDICT_MISMATCH``。
   原因可以是文档缺失、文档无法解码、长度不等或差值超出 float 范围。

这两个比较的容差为 0。发证方须调用同一个 ``sequence_delta`` 计算证书中的差值。

边界声明检查
------------

``verify_declared_limits(certificate, logs, *, injected_kinds, harness_sync)``
把证书的边界声明与被引用的轨迹日志绑定。
被引用记录是全部比较项 ``evidence_refs`` 中的记录哈希。
``injected_kinds`` 是注入格式名的集合，由目标登记给出。
``harness_sync`` 表示目标是否经外壳同步控制器。

各条规则相互独立。函数求值全部规则，再按下面的顺序输出失败码：

1. ``LOG_SET_MISMATCH``：传入日志的 ``source.digest`` 集合不等于被引用记录集合。
2. ``INJECTED_SOURCE_UNDECLARED``：被引用日志来自注入格式，
   但 ``measurement_source`` 不是 ``injected``。
3. ``HARNESS_SYNC_UNDECLARED``：``harness_sync`` 为真，被引用日志含 ``rtl`` 层，
   但证书未声明 ``sync_controller_harness``。
4. ``LEGACY_EVIDENCE_REJECTED``：1.0 遗留证书引用了 ``rtl`` 层或注入格式的日志。
5. ``NEW_COMPARISON_FORM``：``emission_cycles`` 或 ``branch_sequence`` 比较
   不是跨层比较，或容差不为 0。

证书成立时返回空元组。参数类型不符时抛出 ``TraceInputError``。

符号级别的来源
--------------

:func:`qaiji.core.native.equiv_level_of_native` 从原生验证报告给出符号等价级别。
报告无效时返回 ``None``。每个组相位均为 0 或 ``None`` 时返回 ``EXACT``，
否则返回 ``UP_TO_PHASE``。参数不是 ``NativeValidationReport`` 时抛出 ``TraceInputError``。
该函数从 ``qaiji.core.native`` 导入，接口说明见 :doc:`native`。

轨迹 2 与证书 2.0
------------------

本节介绍新版字典接口。上文的值类型和读写入口保留原有版本限制。

1. ``dump_trace_log_v2`` 和 ``load_trace_log_v2`` 读写 ``qaiji.trace/2``。
   调用方须独立提供身份、访问和实发记录的摘要。
   每次返回还需要对应的实发键列表。
2. ``read_identity`` 分开编译与执行身份，返回 ``TraceIdentity``。
   它含一个 ``Compilation`` 与一个 ``Execution``。``partition`` 按批次和后端分组。
   ``read_events`` 检查访问与调用，返回 ``VisitEvents``。``read_emissions`` 检查返回影响的实发键。
3. ``verify_links`` 检查双向引用。``verify_changes`` 按共同访问和静态点比较两次执行。
   ``verify_evidence`` 用独立封存的目录检查 ``m8.evidence/1`` 清单的样例与需求索引。
4. ``dump_certificate_v2`` 和 ``load_certificate_v2`` 读写
   ``qaiji.t.preservation_certificate/2.0``。
   ``read_certificate`` 检查参照、能力、判定和摘要。读者拒收未知能力。
   ``certificate_status`` 返回 ``pass``、``fail``、``unsupported`` 或 ``undetermined``。

比较两次执行
^^^^^^^^^^^^

调用方先用 ``load_trace_log_v2`` 分别读验两份日志。
再为每次执行准备三元组 ``(日志, 实发清单, 跳过键列表)``。

1. ``verify_changes`` 要求两份日志的后端和 ``plan_sha256`` 相同。
   批次和 ``input_sha256`` 可以不同。
2. 检查器按访问号和静态调用点逐次配对。
   每对调用的 ``function_id`` 和 ``result_type`` 须相同。
   返回值未变的调用也须满足这两项条件。
3. 调用方从实际发出的段独立取得 ``(段键, 样本字节)``。
   样本须为原始 ``bytes``。检查器拒收字符串和 ``bytearray``。
4. 调用方按控制路径和分支选择独立列出全部跳过键。
   跳过键不得重复，也不得出现在同批实发清单中。
   检查器无法从实发键推断漏列的跳过键。

调用方先用 ``load_wire`` 读验实际段。再按段类型和 L0 样本区间检查字节数。
设区间 ``[start, end)`` 含 N 个样本。类型 0 的段体为空。
类型 1 和类型 2 的段体分别占 8N 和 16N 字节。
检查器只接收样本字节，无法据此推断段类型。
下例中空闲段占两个样本位置，段体仍为 ``b""``。

.. doctest::

   >>> from fractions import Fraction
   >>> from qaiji.core.waveform import ChannelLayout, LayoutRow, WireRecord, dump_wire, load_wire
   >>> layout = ChannelLayout((LayoutRow(0, 1, 10**9, 0, 0, (0,)),))
   >>> idle = WireRecord(0, 0, 0, 0, 2)
   >>> data = dump_wire(layout, (idle,), period_ps=Fraction(2000))
   >>> segment, = load_wire(data, layout, period_ps=Fraction(2000))
   >>> start, end = 0, 2
   >>> assert segment.sample_count == end - start
   >>> (segment.kind, segment.samples, 8 * segment.kind * (end - start))
   (0, (), 0)

例如，甲和乙在访问 0 和 3 都调用 ``E:1``。
甲返回 ``(1, 1)``，乙返回 ``(0, 1)``。乙在访问 1 跳过条件 X。
如果其他段不变，``verify_changes(before, after)`` 返回
``{(1, "F:X", 2, "d1", 0)}``。该键依次含访问号、操作、核、元件和片序。
如果乙只换批次，函数返回空集。

一次改值时，变化集合须等于该调用在两端的实发链接并集。并集不得为空。
检查器按段的存在性和样本字节判断变化。帧修正可以在后续播放时显现。
若所有返回都跳过实发，``verify_links`` 接受空路径和两张空表。
若两张表和路径仍把未发的段链接到调用，检查器报告 ``missing_link``。

自动生成的接口说明
------------------

.. autodata:: qaiji.core.trace.CERTIFICATE_SCHEMA

   ``PreservationCertificate`` 写出的格式版本。

.. autodata:: qaiji.core.trace.TOLERANCES_SCHEMA

   ``ToleranceTable`` 的格式版本。

.. autodata:: qaiji.core.trace.TRACE_LOG_SCHEMA

   ``TraceLog`` 的格式版本。

.. automodule:: qaiji.core.trace
   :members:
   :undoc-members:
   :show-inheritance:
