T 轨迹与保持证书：记录与检查
============================

本页为同一个程序的两次运行构造轨迹日志，签发一份保持证书，再独立检查它。
本包不产生轨迹。真实日志由仿真或执行环境给出，本页的数值都是示例值。
前置页：:doc:`semantics`。

``PreservationCertificate`` 含两个独立的结论：降级的符号等价级别，以及数值比较的判决。
任何一个都不改变另一个。

构造轨迹日志
------------

一份 ``TraceLog`` 保存一条来源记录的事件。下例的两份日志分别来自 ``l1`` 层与 ``rtl`` 层。
每份日志含一次测量、两个分支与一个可观测量。
可观测量 ``o:emission_cycles`` 的值是序列长度，序列本身存为单独的文档，并按摘要引用。

.. testcode:: trace

   import hashlib
   from qaiji.core.trace import (
       TraceEvent, TraceLog, TraceSource,
       dump_integer_sequence, dump_trace_log, load_trace_log,
   )

   def digest(data):
       return "sha256:" + hashlib.sha256(data).hexdigest()

   PROGRAM = "sha256:" + "1" * 64  # 示例值。真实证书填写程序引用。
   documents = {}

   def record(layer, cycles):
       """返回一次运行的日志。各脉冲的发出周期存入 documents。"""
       document = dump_integer_sequence(cycles)
       documents[digest(document)] = document
       return TraceLog(
           source=TraceSource(
               kind="example.record/1", digest=digest(f"{layer}{cycles}".encode()),
               program_ref=PROGRAM, layer=layer,
           ),
           events=(
               TraceEvent(id="m0", kind="measurement", qubit=0, register="c", bit_index=0),
               TraceEvent(id="b:0", kind="branch", conditional_weight=0.25,
                          path_weight=0.25, pruned=False),
               TraceEvent(id="b:1", kind="branch", conditional_weight=0.75,
                          path_weight=0.75, pruned=False),
               TraceEvent(id="o:emission_cycles", kind="observable",
                          value=float(len(cycles)), result_digest=digest(document)),
           ),
       )

   planned = record("l1", [0, 4, 12])
   executed = record("rtl", [0, 4, 12])
   assert load_trace_log(dump_trace_log(planned)) == planned

签发并检查证书
--------------

证书至少含一项同层比较。跨层比较的名称须与容差文件一致，并引用两侧的全部证据。
发出周期的比较要求逐项相等，所以容差为 0。

.. testcode:: trace

   from qaiji.core.semantics import EquivLevel
   from qaiji.core.trace import (
       Assumptions, Comparison, PreservationCertificate, ResultLatency,
       SymbolicLevel, ToleranceEntry, ToleranceSource, ToleranceTable,
       check_certificate, dump_certificate, dump_tolerances, load_certificate,
       numerical_verdict_of,
   )

   def evidence(*events):
       return tuple(
           (log.source.digest, event) for log in (planned, executed) for event in events
       )

   tolerances = dump_tolerances(ToleranceTable(
       comparisons={
           "branch_weights": ToleranceEntry(max_abs_delta=0.0, tolerance=1e-10),
           "emission_cycles": ToleranceEntry(max_abs_delta=0.0, tolerance=0.0),
       },
       calibration_records=(planned.source.digest,),
   ))
   comparisons = (
       Comparison(name="repeat", kind="same_layer", tolerance=None, delta=0.0,
                  verdict="within", evidence_refs=((planned.source.digest, "b:1"),)),
       Comparison(name="branch_weights", kind="cross_layer", tolerance=1e-10, delta=0.0,
                  verdict="within", evidence_refs=evidence("b:0", "b:1")),
       Comparison(name="emission_cycles", kind="cross_layer", tolerance=0.0, delta=0.0,
                  verdict="within", evidence_refs=evidence("o:emission_cycles")),
   )
   certificate = PreservationCertificate(
       program_ref=PROGRAM,
       expected_key="1",
       symbolic=SymbolicLevel(level=EquivLevel.UP_TO_PHASE, stage="native_lowering",
                              ruleset_version="qaiji.cz_basis.v1"),
       comparisons=comparisons,
       exclusions=(),
       numerical_verdict=numerical_verdict_of(comparisons, ()),
       tolerance_source=ToleranceSource(rule="precision_ladder", digest=digest(tolerances)),
       assumptions=Assumptions(
           result_latency_ns=ResultLatency(value=1130, source="verilator"),
           measurement_source="injected", readout_model="static_photon_number",
       ),
       declared_limits=("readout_chain_bypassed", "readout_resonator_static"),
   )
   assert certificate.numerical_verdict == "within"
   assert load_certificate(dump_certificate(certificate)) == certificate

   codes = check_certificate(
       certificate, (planned, executed), expected_key="1",
       tolerance_document=tolerances, result_documents=documents,
   )
   assert codes == ()

``check_certificate`` 用日志与文档重算每项比较，不采信证书中的差值。
证书成立时返回空元组。日志中的一个脉冲晚发一拍时，同一份证书不再成立：

.. testcode:: trace

   from dataclasses import replace

   late = record("rtl", [0, 4, 13])
   # 沿用原来的来源摘要，模拟日志内容在签发之后发生变化。
   late = replace(late, source=executed.source)
   codes = check_certificate(
       certificate, (planned, late), expected_key="1",
       tolerance_document=tolerances, result_documents=documents,
   )
   assert "VERDICT_MISMATCH" in codes

检查边界声明
------------

证书须写明证据没有覆盖的部分。``verify_declared_limits`` 检查这些声明与日志一致。
下例中，目标经过外壳的同步控制器，而证书没有声明这一点。

.. testcode:: trace

   from qaiji.core.trace import verify_declared_limits

   injected = frozenset({"example.record/1"})
   assert verify_declared_limits(
       certificate, (planned, executed), injected_kinds=injected, harness_sync=False,
   ) == ()
   assert verify_declared_limits(
       certificate, (planned, executed), injected_kinds=injected, harness_sync=True,
   ) == ("HARNESS_SYNC_UNDECLARED",)

证书通过检查，表示它的结论与所引用的证据一致。这不是形式证明，也不表示物理保真度达标。
检查器也不判定符号级别是否由 L4 的 ``check_preservation`` 得出。

本页使用日志 1.0 与证书 1.1。``qaiji.trace/2`` 日志与 2.0 证书使用另一组入口，见 :doc:`/api/trace`。

相关页面：规则与边界见 :doc:`/core-concepts/trace`。失败码见 :doc:`/api/trace`。

下一步：检查失败或导入失败时，见 :doc:`troubleshooting`。
