L1 脉冲：记录、一致性检查与相位
================================

本页为一段单比特电路构造 L1 脉冲程序，检查它与 L2 调度一致，再读取帧相位。
L2 调度在这里只作为检查的依据，它的用法见 :doc:`native-schedule`。
前置页：:doc:`waveform`。

本包不实现 L2 到 L1 的降级。真实程序由后端按设备校准构造，再交给本包检查。
示例的频率、幅度与时长都是教学用的\ **合成配置**\ 。

构造并检查脉冲程序
------------------

电路依次执行 ``sx``、``rz(0.5)``、``sx`` 与测量。L1 程序按下面的规则对应：

1. 每个 RX90 与 MEASURE 至少有一条 ``Play``。
2. ``rz(θ)`` 不发脉冲。它在驱动帧上产生一条增量为 ``-θ`` 的 ``ShiftPhase``。
3. 测量另有一条 ``Acquire``，它引用 L2 的测量事件。

``source`` 是指令所对应的 L2 操作下标。

.. testcode:: pulse

   from qaiji import from_qasm3
   from qaiji.core.native import (
       OperationSpec, QubitResource, ScheduleConfig, lower_to_native,
   )
   from qaiji.core.pulse import (
       Acquire, Envelope, Frame, Play, Port, PulseProgramIR, ShiftPhase,
       check_pulse_program, dump_pulse_program, load_pulse_program,
       native_schedule_ref, pulse_program_id,
   )

   circuit = from_qasm3("""OPENQASM 3.0;
   include "stdgates.inc";
   qubit[1] q;
   bit[1] c;
   sx q[0];
   rz(0.5) q[0];
   sx q[0];
   c[0] = measure q[0];
   """)
   config = ScheduleConfig(
       qubit_resources=(QubitResource(qubit=0, resource="q0"),),
       operation_specs=(
           OperationSpec(kind="RZ", qubits=(0,), duration_ns=0,
                         resources=("q0",), result_latency_ns=0),
           OperationSpec(kind="RX90", qubits=(0,), duration_ns=8,
                         resources=("q0",), result_latency_ns=0),
           OperationSpec(kind="MEASURE", qubits=(0,), duration_ns=16,
                         resources=("q0",), result_latency_ns=4),
       ),
       cz_couplings=(),
   )
   schedule = lower_to_native(circuit, config)

   gaussian = Envelope(shape="gaussian", rel_sigma=5.0)
   first = Play(frame="d0", start_ns=0, duration_ns=8, envelope=gaussian,
                amplitude=0.4, phase_rad=0.0, source=0)
   shift = ShiftPhase(frame="d0", at_ns=8, delta_rad=-0.5, origin="gate", source=1)
   second = Play(frame="d0", start_ns=8, duration_ns=8, envelope=gaussian,
                 amplitude=0.4, phase_rad=0.0, source=2)
   acquire = Acquire(port="a0", start_ns=16, duration_ns=16, event_id="m0")
   readout = Play(frame="r0", start_ns=16, duration_ns=16,
                  envelope=Envelope(shape="constant"),
                  amplitude=0.2, phase_rad=0.0, source=3)
   program = PulseProgramIR(
       source_schedule_ref=native_schedule_ref(schedule),
       ports=(
           Port(id="a0", role="acquire", targets=(0,)),
           Port(id="d0", role="drive", targets=(0,)),
           Port(id="r0", role="readout", targets=(0,)),
       ),
       frames=(
           Frame(id="d0", port="d0", frequency_hz=5_000_000_000, phase_rad=0.0),
           Frame(id="r0", port="r0", frequency_hz=7_000_000_000, phase_rad=0.0),
       ),
       instructions=(first, shift, second, acquire, readout),
       conditions=(), end_ns=schedule.end_ns,
   )
   check_pulse_program(program, schedule)

   restored = load_pulse_program(dump_pulse_program(program))
   assert restored == program
   assert pulse_program_id(restored) == pulse_program_id(program)

检查通过时，``check_pulse_program`` 没有返回值。不一致时，它抛出 ``PulseContractError``。
下例把 ``ShiftPhase`` 的符号写反，诊断指出出错的指令。

.. testcode:: pulse

   from dataclasses import replace
   from qaiji.core.pulse import PulseContractError

   flipped = replace(shift, delta_rad=0.5)
   wrong = replace(program, instructions=(first, flipped, second, acquire, readout))
   try:
       check_pulse_program(wrong, schedule)
   except PulseContractError as error:
       (diagnostic,) = error.diagnostics
       assert diagnostic.code == "SHIFT_DELTA"
       assert diagnostic.path == "/instructions/1/delta_rad"
   else:
       raise AssertionError("相位符号写反的程序不能通过检查")

该检查不比较 ``Play`` 的相位、幅度与包络。检查项与局限的完整列表见 :doc:`/api/pulse`。

读取帧相位
----------

``frame_phase`` 返回一条 ``Play`` 的静态相位，它含同一帧上此前的全部常量增量。
``rz(0.5)`` 之后的脉冲因此落后 0.5 rad。这就是虚拟 Z：时长为零，不发脉冲。

.. testcode:: pulse

   from qaiji.core.pulse import frame_phase, phases_equal

   assert frame_phase(program, first) == 0.0
   assert phases_equal(frame_phase(program, second), -0.5)

带反馈的程序另有经典段、追踪帧与动态参数。它们的规则见 :doc:`/core-concepts/pulse`。

相关页面：规则与边界见 :doc:`/core-concepts/pulse`。字段与诊断码见 :doc:`/api/pulse`。

下一步：:doc:`native-schedule` 说明本页用到的 L2 调度如何生成与认证。
