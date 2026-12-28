L0 采样波形：采样、记录与切片
==============================

本页对一条脉冲做参考采样，把样本存为 L0 波形记录，再编码为按通道布局排列的切片。
L0 的输入是 L1 脉冲程序。本页只用一条 ``Play``，完整的 L1 用法见 :doc:`pulse`。
前置页：:doc:`quickstart`。

示例的频率、幅度与采样率都是教学用的\ **合成配置**\ ，不代表任何真实设备。

参考采样与波形记录
------------------

``sample_play`` 把一条静态 ``Play`` 混频为实值样本。这里的包络恒为 1，载频为采样率的四分之一，
所以样本依次约为 0.5、0、-0.5、0。
``WaveformIR`` 用 ``source_pulse_ref`` 引用生成它的 L1 程序。

.. testcode:: waveform

   import struct
   from qaiji.core.pulse import (
       Envelope, Frame, Play, Port, PulseProgramIR, pulse_program_id,
   )
   from qaiji.core.waveform import (
       Channel, Segment, WaveformIR, dump_waveform, load_waveform,
       sample_digests, sample_play, waveform_id,
   )

   RATE_HZ = 1_000_000_000
   play = Play(
       frame="d0", start_ns=0, duration_ns=8, envelope=Envelope(shape="constant"),
       amplitude=0.5, phase_rad=0.0,
   )
   pulse = PulseProgramIR(
       source_schedule_ref="sha256:" + "0" * 64,  # 示例值。真实程序引用 L2 调度。
       ports=(Port(id="d0", role="drive", targets=(0,)),),
       frames=(Frame(id="d0", port="d0", frequency_hz=250_000_000, phase_rad=0.0),),
       instructions=(play,), conditions=(), end_ns=8,
   )
   samples = sample_play(pulse, play, RATE_HZ)
   assert [round(value, 9) + 0.0 for value in samples[:4]] == [0.5, 0.0, -0.5, 0.0]

   waveform = WaveformIR(
       source_pulse_ref=pulse_program_id(pulse), sample_rate_hz=RATE_HZ,
       channels=(Channel(id="ch0", kind="dac_real", ports=("d0",)),),
       segments=(
           Segment(
               id="root", time_origin_ns=0, branch=(),
               samples=(("ch0", struct.pack(f"<{len(samples)}d", *samples)),),
           ),
       ),
       transforms=(),
   )
   restored = load_waveform(dump_waveform(waveform))
   assert restored == waveform
   assert waveform_id(restored) == waveform_id(waveform)
   assert list(sample_digests(waveform)) == [("root", "ch0")]

``load_waveform`` 严格解码字节，再检查全部 L0 规则。
本包不检查记录中的样本是否等于参考采样，也不检查 ``source_pulse_ref`` 指向的程序是否存在。
反馈程序按测量结果分支。此时每个分支占一段，``branch`` 保存分支历史，见 :doc:`/api/waveform`。

通道布局与切片
--------------

``ChannelLayout`` 记录输出通道、采样率与端口。``WireRecord`` 按实发顺序记录一段，
类型 0 为空闲段，类型 1 为实数段。``cycle`` 是该段相对片首的拍数。
下例每拍 2 ns，所以 8 个样本占 4 拍，空闲段从第 4 拍开始。

.. testcode:: waveform

   from fractions import Fraction
   from qaiji.core.waveform import (
       ChannelLayout, LayoutRow, WireError, WireRecord, dump_wire, load_wire,
   )

   layout = ChannelLayout((
       LayoutRow(channel=0, direction=1, hz=RATE_HZ, origin_ps=0, mix=0, ports=(0,)),
   ))
   records = (
       WireRecord(sequence=0, channel=0, kind=1, cycle=0, sample_count=8, samples=samples),
       WireRecord(sequence=1, channel=0, kind=0, cycle=4, sample_count=4),
   )
   period = Fraction(2000)  # 每拍的皮秒数
   data = dump_wire(layout, records, period_ps=period)
   assert load_wire(data, layout, period_ps=period) == records

   # 切片含布局摘要。用另一份布局读取时，读取失败。
   faster = ChannelLayout((
       LayoutRow(channel=0, direction=1, hz=2 * RATE_HZ, origin_ps=0, mix=0, ports=(0,)),
   ))
   try:
       load_wire(data, faster, period_ps=period)
   except WireError as error:
       assert error.diagnostics[0].code == "wire_invalid"
   else:
       raise AssertionError("布局不符的切片不能通过读取")

回放清单 ``qaiji.replay/1`` 记录多个切片的次序、起始拍与摘要，读写入口见 :doc:`/api/waveform`。

相关页面：规则与边界见 :doc:`/core-concepts/waveform`。完整接口见 :doc:`/api/waveform`。

下一步：:doc:`pulse` 说明如何构造 L1 程序，并检查它与 L2 调度一致。
