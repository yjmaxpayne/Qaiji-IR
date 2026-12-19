L3 混合控制
===========

L3 HybridControlIR 描述量子操作与经典控制之间的依赖：分支、循环、条件与反馈边。
当前包实现条件节点、经典变量、经典赋值、谓词、有界循环，以及条件与赋值的依赖。

条件节点
--------

条件节点（:class:`qaiji.Conditional`）的条件体只含门。条件有两种形式：

- 等值形式比较一个经典寄存器或其中一位与一个整数。
- 谓词形式使用一个结果为比特的表达式，表达式的值为 1 时执行条件体。

电路可以声明经典变量。经典赋值把表达式的值写入一个经典变量。
赋值与谓词的表达式可以引用寄存器、寄存器的一位与经典变量。
``LoopedCircuit`` 表示含有界循环的电路。读取平坦操作序列前，须先调用它的 ``expand``。

OpenQASM 3 编解码器按下面的方式处理条件与经典特性：

- 解析接受整寄存器相等 ``c == 1``，也接受位相等 ``c[0] == 1``。位的比较值只能是 0 或 1。
- ``else`` 分支被拒收。不是 ``==`` 的条件按比特表达式解析，产生谓词条件。
  比特表达式只允许 ``!``、``^``、``&``、``|``，操作数只允许 0、1、寄存器的一位与单比特变量。
- 解析接受对已声明单比特变量的赋值，也接受带初值的单比特声明。
  赋值目标不是已声明的 ``bit`` 变量时被拒收。
- 寄存器宽度为 1 时，序列化输出整寄存器相等，所以 ``c[0] == 1`` 往返后变为 ``c == 1``。
  多位寄存器的位条件往返后仍为 ``c[0] == 1``。
- ``to_qasm3`` 写出比特变量声明、比特赋值与谓词条件。它拒收非比特变量、没有赋值的变量、
  含列表外运算的表达式，以及读不回原电路的输出。
- ``from_qasm3`` 拒收循环。``parse_looped_qasm3`` 接受有界 ``for`` 循环，
  也接受计数器 ``while`` 循环与 ``const int`` 循环边界。``to_qasm3`` 把循环写成 ``for``。

每个顶层测量按出现顺序产生一个句柄（``m0``、``m1`` 等）。条件节点的标识是 ``cond`` 加它的
顶层位置，例如 ``cond2``。赋值节点的标识是 ``assign`` 加它的顶层位置。依赖边按下面的规则产生：

- 引用寄存器时，边来自写入该寄存器的全部测量句柄。
- 引用寄存器的一位时，边只来自写入该位的测量句柄。
- 引用经典变量时，边只来自源序中最近一次在它之前的赋值节点。没有这样的赋值时不产生边。
  这里不追踪赋值的上游。
- 赋值先读后写。在 ``a = a XOR m[0]`` 中，对 ``a`` 的读取只连到此前的赋值，不指向自身。

来自测量的边与来自变量的边使用不同的先后规则：

- 来自测量的边只是声明的依赖，不证明因果顺序。``build_dataflow_summary`` 不为这些边检查
  门序，条件位于匹配测量之前时仍产生一条边。
- 来自变量的边只取最近一次在它之前的赋值。条件体只含门，不含赋值，因此源序决定读取哪个值。

条件与赋值是否读取了最近一次测量、是否不早于输入可用的时刻，由 L2 认证，
见 :doc:`native-schedule`。

L2 携带谓词与赋值，但不携带循环。L1 的经典段描述经典操作，见 :doc:`pulse`。

依赖记录（测量句柄与经典边）属于 L4 摘要，字段定义见 :doc:`semantics`。

示例
----

下面的单比特主动重置电路有四条标注：初始门、测量、条件节点、条件体内的门。

.. testcode:: concept-reset

   from qaiji import from_qasm3, to_qasm3
   from qaiji.core.semantics import (
       MorphismType, annotate_circuit, build_dataflow_summary,
   )

   reset = from_qasm3("""OPENQASM 3.0;
   include "stdgates.inc";
   qubit[1] q;
   bit[1] c;
   x q[0];
   c[0] = measure q[0];
   if (c[0] == 1) { x q[0]; }
   """)
   labels = [(a.gate_index, a.body_offset, a.morphism) for a in annotate_circuit(reset)]
   assert labels == [
       (0, None, MorphismType.PERMUTATION),
       (1, None, MorphismType.MEASUREMENT),
       (2, None, MorphismType.CLASSICAL_CTRL),
       (2, 0, MorphismType.PERMUTATION),
   ]
   edge = build_dataflow_summary(reset)["classical_edges"][0]
   assert (edge.source_handle, edge.target) == ("m0", "cond2")
   assert "if (c == 1)" in to_qasm3(reset)

电路含条件时，依赖摘要的条件模型总是 ``REGISTER_ALU``。``FPROC_REGISTER`` 表示条件值取自
反馈处理器寄存器，当前的依赖摘要不使用它。
:class:`~qaiji.core.classical_expr.FprocRegister` 描述这类值的来源：``kind`` 为 ``measurement``
或 ``extern``，见 :doc:`/api/classical_expr`。

电路的条件节点不支持 ``else`` 分支、嵌套条件或条件内测量。
``qubic_mapping`` 拒收含经典特性的调度。本包不把 L2 降级到 L1。

内部控制流图
------------

内部控制流图允许子区域有多个入口。根区域只有一个入口。
每个块以跳转、二路分支或返回结束。回边保留原始标识。

电路入口 ``parse_qasm3`` 仍返回 ``ParsedQasm3``。上文的条件限制适用于电路。
内部入口 ``qaiji.codec.graph.parse_graph`` 把 OpenQASM 3 子集读成图。
它支持位测量、位赋值、嵌套的 ``if/else``、X 门和 CZ 门。
首个执行语句可以是单层 ``for int`` 循环。循环范围使用非负整数字面量组成的闭区间。
循环体不引用迭代变量。循环体末尾可用位条件和 ``break`` 退出。
入口形参依次为从零开始的轮号和可选的上轮条件位。
回边传递递增后的轮号。有条件退出时，回边还传递本轮的条件操作数。

图入口也支持先测量一次，再用 ``while`` 检查结果。
这个程序只含这两条执行语句。
条件可以直接读取测量位，也可以比较该位是否等于 0 或 1。
循环体先执行 X 门，再把复测结果写入同一位。
图用一条回边保留循环。退出块返回最后一次测量的结果。

同一模块的 ``build_graph`` 检查已有图中的变量取值。

图入口支持外部函数的静态绑定。源程序在执行语句前声明函数。
例如，``extern decode(bit) -> bit;`` 声明一个返回位的函数。
调用语句 ``r = decode(m);`` 把结果写入位变量 ``r``。
项目约定用 ``int[W]`` 表示有符号定点存储字。
函数和接收变量的字长必须相同。函数表指定小数位数。
字长最多为 32 位。小数位数必须小于字长。图入口不转换浮点数。

图中有调用时，两个入口都要求调用方传入函数表 ``functions`` 和版本 ``version``。
函数表将源码中的函数名或图中的调用符号映射到 ``FunctionSpec``。
每项声明给出函数编号、版本、测量顺序、返回类型和时延上界。
时延上界以纳秒为单位。两个入口均检查调用和声明是否一致。

每个实参必须直接来自同一块内本轮的测量。实参顺序必须符合声明。
同一实参名在各调用点使用同一测量槽。赋值会覆盖原测量。
再次测量同一槽会使旧测量失效。回边传递的位值不能充当新测量。
``bind_graph_calls`` 按原块和操作下标返回各调用点的绑定记录。

本包未公开导出图类型和图入口。本包未提供内部图的执行接口。
``trace_values`` 只根据给定的测量结果追踪取值。
实现位置见 :doc:`/development/code-map`。

反馈降级的设计方向
------------------

EmuPlat 中现有的反馈降级可以作为移植的起点；下面的名称不是本包的契约，移植时可能改变。

- EmuPlat 把每条经典边降级为一对指令 ``ALU_FPROC_I`` 与 ``JUMP_FPROC_I``，
  这一降级只在条件模型为 ``REGISTER_ALU`` 时执行。比较运算固定为 ``EQ``，比较值固定为 1。
- 降级结果 ``LoweredFeedbackProgram`` 只支持一次测量和至多一个条件区域，
  并记录结果就绪延迟 ``tau_ns``。
- VPPU 指令集的 ALU 运算有 ``ID0``、``ADD``、``SUB``、``EQ``、``LE``、``GE``、``ID1``、``ZERO``，
  没有不等、小于或大于。扩展谓词时，须用这些运算组合，或扩展指令集。
- 在 EmuPlat 的编译器 IR 中没有找到循环或多位寄存器谓词。

相关层：L2（:doc:`native-schedule`）、L4（:doc:`semantics`）。层间连接见 :doc:`layer-relations`。
