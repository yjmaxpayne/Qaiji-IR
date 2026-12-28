L0 采样波形
===========

L0 WaveformIR 是最接近设备的一层：采样波形、时序网格与通道复用。
脉冲在这一层物化为 DAC 可以播放的样本序列。接口用法见 :doc:`/getting-started/waveform`，完整接口见 :doc:`/api/waveform`。

记录
----

- 通道 ``Channel`` 是一路实值 DAC 输出（``dac_real``）。``ports`` 列出该通道承载的端口。
- 段 ``Segment`` 从 ``time_origin_ns`` 开始，按通道给出 f64le 样本。
  段的 ``branch`` 按事件顺序保存 ``(event_id, bit)`` 分支历史，根段为空元组。
  全部段构成完整的分支树（模式 ``qaiji.waveform/0.2``）。
- ``TransformRecord`` 记录生成样本时用过的变换及其参数。
- ``WaveformIR`` 用 ``source_pulse_ref`` 引用生成它的 L1 程序。
- 布局 ``ChannelLayout`` 记录输出通道与端口的对应、采样率与时基，编码为 QL1。
- 切片 ``WireRecord`` 按实发顺序记录一段，编码为 QW01。一段可以是空闲、实数样本或 I/Q 样本。
- 回放清单 ``qaiji.replay/1`` 记录切片的次序、起始拍与摘要。

规则
----

1. 采样率为整数 Hz。段起点与采样网格对齐：``time_origin_ns · sample_rate_hz`` 是 1e9 的整数倍。
2. 第 k 个样本对应时刻 ``time_origin + k / f_s``。``WaveformIR`` 的样本是实验室系的实值，不是复 I/Q。
   I/Q 样本只出现在切片中。
3. 参考采样：包络按中点规则取样。载波相位先用整数按整周约简，再乘 2π。
4. 身份：波形身份为 schema 与规范字节的 SHA-256。每个段、每个通道的样本另有 SHA-256 摘要。

边界
----

- 本包提供单条 ``Play`` 的参考采样，不把整个 L1 程序物化为 ``WaveformIR``。
  后端构造 ``WaveformIR`` 并给出样本。
- 只支持内联样本，不支持外部附件。
- 本包不模拟 DAC 的非理想特性，例如滤波、量化与失真。

相关层：L1（:doc:`pulse`）、P（:doc:`physical`）。层间连接见 :doc:`layer-relations`。
