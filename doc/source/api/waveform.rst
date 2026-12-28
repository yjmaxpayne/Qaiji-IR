L0 采样波形接口
===============

从 ``qaiji.core.waveform`` 显式导入。包根与 ``qaiji.core`` 不导出这些名称。
本包只依赖标准库、``qaiji.exceptions``、``qaiji.core._codec`` 与 L1 脉冲层。
L1 脉冲层依赖 L2 原生调度层，所以本包间接依赖 ``qaiji.core.native``。

相关页面：层的角色、规则与边界见 :doc:`/core-concepts/waveform`。可运行示例见
:doc:`/getting-started/waveform`。L1 输入见 :doc:`pulse`。

入口与异常
----------

``WaveformIR`` 的构造入口检查全部 L0 规则与通道引用，不合法的记录无法构造。
``dump_waveform(waveform)`` 返回规范字节。``load_waveform(data)`` 严格解码字节，
再经构造入口检查全部 L0 规则。``waveform_id(waveform)`` 返回内容身份
``sha256(schema + b"\0" + 规范字节)``，带 ``sha256:`` 前缀。

``sample_digests(waveform)`` 返回每个段、每个通道的样本摘要。键为
``(segment_id, channel_id)``，值为 f64le 样本字节的 SHA-256，小写十六进制，无前缀。

参考采样函数：

- ``sample_count(duration_ns, sample_rate_hz)`` 返回样本数
  N = ``duration_ns · sample_rate_hz / 1e9``。两个参数须为正整数，否则诊断码为
  ``DURATION`` 或 ``RATE``。N 须为整数，否则诊断码为 ``SAMPLE_COUNT``。
- ``sample_envelope(envelope, duration_ns, sample_rate_hz)`` 按中点规则对单位幅度包络采样，
  返回 I 与 Q 两个序列。
- ``sample_play(program, play, sample_rate_hz)`` 把一条 L1 ``Play`` 混频为实值实验室系样本。
  第 k 个样本的载波相位为 ``2π·f·t_k·1e-9 + 静态相位``，``t_k = start_ns + k·1e9 / f_s``\ （单位 ns）。
  静态相位是 ``frame_phase`` 的返回值，见 :doc:`/api/pulse`。
  ``play`` 带 ``dynamic`` 或在追踪帧上时，波形取决于运行时的变量。
  此时函数抛 ``WaveformContractError``，诊断码为 ``RUNTIME_VALUE``，路径为空。
  ``program`` 不是 ``PulseProgramIR`` 时诊断码为 ``TYPE``。``play`` 不是该程序的指令时
  诊断码为 ``PLAY_REF``。样本数不合法时，诊断码同 ``sample_count``。

``WaveformContractError`` 继承 ``QaijiIRError``，携带不可变的 ``WaveformDiagnostic`` 序列。
每条诊断含 ``category``、``code``、``path`` 与 ``message``，``category`` 为 ``INVALID_WAVEFORM``。

记录字段
--------

下列记录均不可修改、采用 ``slots``、仅接受关键字参数，且不可哈希。
采样率为整数 Hz，时间为 ns。``WaveformIR.schema`` 的默认值为 ``WAVEFORM_SCHEMA``\
（``qaiji.waveform/0.2``）。

.. list-table:: 公开记录字段（构造时均仅接受关键字参数）
   :header-rows: 1
   :widths: 25 75

   * - 类型
     - 字段
   * - ``Channel``
     - ``id``, ``kind``, ``ports``
   * - ``Segment``
     - ``id``, ``time_origin_ns``, ``branch``, ``samples``
   * - ``TransformRecord``
     - ``kind``, ``params``
   * - ``WaveformIR``
     - ``source_pulse_ref``, ``sample_rate_hz``, ``channels``, ``segments``, ``transforms``, ``schema``
   * - ``WaveformDiagnostic``
     - ``category``, ``code``, ``path``, ``message``

``Channel.kind`` 取 ``dac_real``。``channels`` 按 ``id`` 唯一且升序。
``Segment.branch`` 按事件顺序保存 ``(event_id, bit)`` 元组。
根段使用空元组。``bit`` 必须是整数 0 或 1。
分支树必须保留全部父前缀、兄弟与同深度叶段。
同层段使用相同的事件序列。单条路径不得重复事件。
三次测量形成 15 段。
构造入口不比较叶事件与 L1 Acquire。``qaiji.core.invariants`` 的 ``check_waveform_events``
与 ``check_cross_layer`` 检查树的叶事件与 L1 Acquire 顺序一致，见 :doc:`program`。
0.1 字节以 ``SCHEMA`` 拒绝。新导出的波形身份随 schema 改变。
每个段的 ``samples`` 按通道 ``id`` 升序列出，每项的样本为 f64le ``bytes``。
``time_origin_ns · sample_rate_hz`` 须为 1e9 的整数倍。
``source_pulse_ref`` 填写 ``pulse_program_id`` 的结果。
``TransformRecord.params`` 中的浮点数编码为 ``{"$f64": <十六进制>}``。
以 ``$`` 开头的其他键不合法。嵌套上限为 29 层。

布局、实发片与回放
------------------

1. ``ChannelLayout`` 记录通道与端口，每行为一个 ``LayoutRow``。
   ``PortGrid`` 声明一个端口的采样率与时基。``LayoutBinding`` 检查端口声明。
   ``layout_digest`` 返回布局规范字节的 SHA-256。
   ``dump_layout`` 和 ``load_layout`` 读写 QL1。布局错误抛出 ``LayoutError``，诊断码为 ``layout_invalid``。
2. ``dump_wire`` 和 ``load_wire`` 按布局读写 QW01。
   ``WireRecord`` 的周期相对片首。片格式错误抛出 ``WireError``，诊断码为 ``wire_invalid``。
   ``migrate_segment`` 把已有波形的一段迁移为实数切片，返回 ``MigratedSegment``。
   旧段的 f64le 样本逐位复制。已经混合的通道只保留总和，不能拆回各端口。
   旧段不存在，或缺少端口绑定依据时，诊断码为 ``legacy_binding_missing``。此时旧文档仍可读取。
3. ``dump_replay`` 和 ``load_replay`` 读写 ``qaiji.replay/1``。
   清单编码错误抛出 ``ReplayError``。
   ``load_stream`` 按独立清单检查片序与时间。片号、片数或前片摘要不符时，诊断码为 ``stream_order``。
   ``verify_replay`` 还检查根摘要、变换链与目标字摘要。
   调用方另行复算变换和量化。

自动生成的接口说明
------------------

.. autodata:: qaiji.core.waveform.WAVEFORM_SCHEMA

   ``WaveformIR`` 的格式版本。

.. automodule:: qaiji.core.waveform
   :members:
   :undoc-members:
   :show-inheritance:
