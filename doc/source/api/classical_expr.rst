L3 经典表达式接口
==================

从 ``qaiji.core.classical_expr`` 显式导入。包根不导出这些名称。
``qaiji.core`` 只导出其中的 ``FprocRegister``。
本模块只依赖标准库与 ``qaiji.exceptions``。

本模块定义 L3 经典表达式的类型、节点、类型推导、参照求值、区间分析与能力查询。
条件、经典变量与赋值节点见 :doc:`core`。概念说明见 :doc:`/core-concepts/hybrid-control`。

类型
----

``ClassicalType`` 是下面三个类型的联合：

- ``BitType``：单个比特，取值 0 或 1。
- ``FixedType(width, frac_bits, signed=True)``：定点字。``width`` 是总位宽，
  ``frac_bits`` 是其中的小数位数。
- ``TimeType(width)``：无符号时间字，单位为整数 ns。

值是声明类型的存储码，即整数。有符号类型的负值直接写为负整数。
取值范围只由宽度与有无符号决定。``frac_bits`` 只记录小数位数，不改变范围。

节点
----

``ClassicalExpr`` 是 ``Const``、``Var``、``Not``、``Binary`` 四种节点的联合。

- ``Const``：常量。构造时检查存储码是否在声明类型的范围内。
- ``Var``：按名引用的变量。类型由 ``types`` 映射给出，取值由 ``env`` 映射给出。
- ``Not``：按位取反。对比特即逻辑非。
- ``Binary``：二元运算。两个操作数的类型须完全相等。``BinaryOp`` 列出 12 个运算：
  ``ADD``、``SUB``、``MUL``、``AND``、``OR``、``XOR``，以及比较
  ``EQ``、``NE``、``LT``、``LE``、``GT``、``GE``。

``FprocRegister(kind, key)`` 描述反馈处理器寄存器中一个值的来源。
``kind`` 取 ``measurement`` 或 ``extern``。``kind`` 为 ``measurement`` 时，
``key`` 是产生该值的测量事件 id。

求值与分析
----------

- ``type_of`` 推导表达式的类型。比较运算的结果类型为 ``BitType``。
- ``evaluate`` 是参照求值器。字运算按声明宽度做补码回绕，比较运算按数学值求值。
- ``value_range`` 给出表达式在给定变量区间下不回绕的数学闭区间。
  结果越出声明范围时原样返回，调用方据此判定字运算是否溢出。
- ``required_capabilities`` 列出表达式用到的运算与操作数类型，供目标判定能否降级。
  本模块不按目标能力拒收运算。

存储码直接相乘不等于定点乘积。因此 ``frac_bits`` 大于 0 的 ``MUL`` 被拒收。

操作数类型不一致、变量未声明，或值超出声明类型的范围时，抛出 ``ClassicalTypeError``。
该异常同时继承 ``QaijiIRError`` 与 ``TypeError``。

自动生成的接口说明
------------------

.. automodule:: qaiji.core.classical_expr
   :members:
   :undoc-members:
   :show-inheritance:
