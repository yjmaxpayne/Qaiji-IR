L3 混合控制：控制流图与外部调用
================================

本页读取两段含循环的 OpenQASM 3 源码，并用参考解释器执行。
图类型、读取入口与解释器见 :doc:`/api/hybrid_control`，诊断代码见 :doc:`/api/graph_errors`。
规则与限制见 :doc:`/core-concepts/hybrid-control`。
前置页：:doc:`native-schedule`。

只含等值条件或有界循环的程序不需要控制流图。它们用电路与 ``LoopedCircuit`` 表示，见 :doc:`/api/core`。

没有固定轮数的循环
------------------

下面的程序先测量一次。结果为 1 时执行 X 门并复测，直到结果为 0。
图用一条回边表示循环，不按轮数展开。

.. testcode:: hybrid-control

   from qaiji.codec.graph import parse_graph
   from qaiji.core.semantics.interpreter import observe

   loop = parse_graph("""OPENQASM 3.0;
   include "stdgates.inc";
   qubit q;
   bit m;
   m = measure q;
   while (m) { x q; m = measure q; }
   """)
   assert len(loop.blocks) == 3

   run = observe(loop, [1, 1, 0], window=8)
   assert run.status == "returned"
   assert [visit.gates for visit in run.visits] == [(), (("X", 0),), (("X", 0),), ()]

   # 观察窗截止时，解释器报告已选中的下一条边，不补写结果。
   cut = observe(loop, [1, 1, 1], window=2)
   assert (cut.status, cut.next_edge is not None) == ("observed_prefix", True)

测量值不足时，``observe`` 返回 ``missing_input``，并在 ``request`` 中给出未满足的请求。

外部调用
--------

外部函数读取测量结果，并返回一位或一个定点数。源码只声明函数名与类型。
函数编号、版本、实参次序与延迟上界由 ``FunctionSpec`` 给出。

.. testcode:: hybrid-control

   from qaiji.codec.graph import parse_graph
   from qaiji.core.classical_expr import BitType
   from qaiji.core.program import FunctionSpec
   from qaiji.core.semantics.interpreter import observe

   functions = {"decode": FunctionSpec(129, "v1", (0,), BitType(), 2000)}
   rounds = parse_graph("""OPENQASM 3.0;
   include "stdgates.inc";
   extern decode(bit) -> bit;
   qubit q;
   bit m;
   bit r;
   for int i in [0:1] { m = measure q; r = decode(m); if (r) x q; }
   """, functions=functions, version="v1")

   # 两轮各测量一次。函数第一次返回 1，第二次返回 0，因此只有第一轮执行 X 门。
   # 入口形参 round 是从零开始的轮号。
   run = observe(
       rounds, [1, 1], window=8, entry_values={"round": 0},
       functions=functions, version="v1", returns=[1, 0],
   )
   assert run.status == "returned"
   assert [visit.gates for visit in run.visits if visit.gates] == [(("X", 0),)]
   assert [visit.ordinal for visit in run.visits if visit.gates] == [1]

解释器不调用外部函数。返回值由调用方按执行次序提供。
延迟上界只作为契约保存，解释器不模拟时间。

相关页面：规则与限制见 :doc:`/core-concepts/hybrid-control`。完整接口见 :doc:`/api/hybrid_control`。

下一步：:doc:`semantics` 说明 L4 摘要、内容哈希与保持性判决。
