L4 操作语义
===========

L4 SemanticIR 记录操作结构，并对一组有限的等价规则给出判决。
它回答两个不同的问题：一个操作属于哪类变换；一次变换是否保持算符关系。
L3 的条件依赖也记录在 L4 摘要中，条件本身的语义见 :doc:`hybrid-control`。
接口用法见 :doc:`/getting-started/semantics`，完整接口见 :doc:`/api/semantics`。

L4 记录
-------

.. list-table:: L4 核心记录
   :header-rows: 1
   :widths: 22 78

   * - 记录
     - 字段与含义
   * - 标注
     - ``gate_index``、``body_offset``、``morphism``、``equiv_level``、``cartan``、
       ``notes``、``region_id``。``gate_index`` 指向顶层节点；``body_offset`` 指向条件体内的门。
       条件节点和它体内的门各有一条标注。``region_id`` 是所在最内层 region 的结构路径，
       只有 ``annotate_looped`` 填写，其余入口为 ``None``；它不进入语义摘要。
   * - 测量句柄
     - ``measurement_id``、``qubit_index``、``creg_name``、``creg_index``、``source``。
       句柄保留寄存器名和位索引。
   * - 经典边
     - ``source_handle``、``target``、``edge_kind``。声明一条从测量或经典赋值到条件或
       经典赋值的依赖。谓词与赋值表达式只为直接引用的名字连边。来自测量的边
       不判断先后。来自变量的边只取源序中最近一次在它之前的赋值。
   * - 保持性判决
     - ``stage``、``status``、``diagnostic_count``、``failed_gate_indices``、
       ``equiv_level``、``original_morphism``、``lowered_morphism``、``pass_trace_ref``。
   * - L4 摘要
     - 模式版本 ``qaiji.semantic_summary.v0``；含 ``num_qubits``、``cregs``、有序的
       ``operations``、各类计数、测量句柄、经典边和 ``condition_model``。
       电路含经典变量声明、经典赋值或谓词条件时，模式版本为
       ``qaiji.semantic_summary.v1``，并增加 ``classical_vars``。它按声明顺序记录
       变量名与完整类型。

操作分类
--------

每个操作得到一个 ``MorphismType`` 标签。标签只有一个，但对应的数学类别可以重叠：
置换门和相位门同时也是酉操作。

.. list-table:: 分类注册表
   :header-rows: 1
   :widths: 25 75

   * - 标签
     - 操作
   * - ``IDENTITY``
     - I；角度在数值上为 :math:`2\pi k` 的 RZ（含 :math:`k=0`）。
   * - ``PERMUTATION``
     - X、CNOT、CX、SWAP。
   * - ``PHASE``
     - Z、S、T、CZ；角度不是整圈的 RZ。
   * - ``UNITARY``
     - H、Y、RX、RY、RX90、RX180、U3、ISWAP、SQISWAP。
   * - ``MEASUREMENT``
     - 测量节点（:class:`qaiji.Measure`）。
   * - ``CLASSICAL_CTRL``
     - 条件节点（:class:`qaiji.Conditional`）；体内的门按各自类别另行标注。
       经典赋值节点（``ClassicalAssign``）。

整圈判定使用绝对容差 :data:`qaiji.constants.DEFAULT_TOLERANCE`，即 ``1e-10``。
Cartan 角色（``K``、``A``、``MIXED``、``NONE``）只是优化提示，不作为等价判决的输入。

分类与判决是两条独立的轴。分类描述操作对测量统计的作用；判决描述算符是否相等。
例如 :math:`R_Z(2\pi)=-I`：它的分类是 ``IDENTITY``，但它与 I 只在相差全局相位的
意义下相等。

等价级别
--------

.. list-table:: 等价级别
   :header-rows: 1
   :widths: 18 32 50

   * - 级别
     - 含义
     - 依据与前提
   * - ``EXACT``
     - 两侧的算符相等，即 :math:`U=V`。
     - 整电路判决：定理 ``Qaiji.verdict_exact``。定理只对理想角度成立。
       判决允许每个参数差 :math:`10^{-10}`。误差随门数累加，定理没有给出它的上界。

       region 判决：数值残差不超过 :math:`10^{-10}`，没有对应的定理。
   * - ``UP_TO_PHASE``
     - 两侧的算符相差一个全局相位，即 :math:`U=e^{i\phi}V`。
       整电路判决中，相位只能是 :math:`\pm 1`。含条件体时，每条经典路径各有自己的 :math:`\pm 1`。
       region 判决中，相位可以是任意值。
     - 整电路判决：定理 ``Qaiji.verdict_passed``，前提与 ``EXACT`` 相同。
       规则可靠但不完备，所以这个级别不表示符号确实改变。

       region 判决：依据与 ``EXACT`` 的 region 判决相同。
   * - ``UP_TO_LOCAL``
     - 两侧的算符相差各比特上的单比特酉，即 :math:`U=(L_1\otimes\cdots\otimes L_n)V`。
       判决入口只在给出 region 时判定这个级别。证书不把它算作语义保持。
     - region 判决第 6 步的数值判据，没有证明。
   * - ``ENTANGLEMENT``
     - 为后续层预留的词汇。
     - 没有判决。判决入口拒绝这个级别，
       并抛出 :class:`qaiji.UnsupportedEquivLevelError`。

对于测量，相等是指：对每个经典结果标签，对应的量子操作相等。

表中的定理以 Lean 工程中的判决函数为对象，覆盖整电路判决的 ``passed`` 结论。
初始经典状态与测量结果序列确定一条经典路径。定理逐条路径比较两侧的算符。
定理不覆盖循环电路（``LoopedCircuit``）与 region 判决。
``unsupported`` 没有对应的定理，它不表示两侧不等价。
测试在有限取样上比对 Python 实现与 Lean 的判决函数，见 :doc:`/development/formal-proofs`。

保持性判决
----------

``check_preservation`` 先按请求的级别与 ``region`` 参数分派：

1. 请求 ``ENTANGLEMENT`` 时，抛出 :class:`qaiji.UnsupportedEquivLevelError`。
2. 给出 ``region``，或请求 ``UP_TO_LOCAL`` 时，进入 region 判决，见下一节。
3. 其他情况进入整电路判决。任一侧是未展开的循环电路时，抛出 ``qaiji.LoopNotExpandedError``。

整电路判决按下面的顺序进行，先命中的步骤决定结果：

1. 两个电路的顶层测量数量不同时，返回 ``failed``。
   ``failed_gate_indices`` 列出从第一个不匹配处开始的原电路测量位置。
2. 量子比特数、经典寄存器、经典变量声明、节点数量或逐位置的节点种类不同时，
   返回 ``unsupported``。变量声明须逐个相同：名字、类型与顺序都比较，未使用的声明也比较。
3. 逐位置比对每一对节点：

   - 每一对门必须作用于相同的量子比特，并命中下表中的一条规则。
   - 每一对测量节点的量子比特和目标位必须相同。
   - 每一对赋值节点的目标和表达式必须相同。
   - 每一对条件节点的条件和体长度必须相同。等值条件比较寄存器、比较值与比特下标，
     谓词条件比较表达式。能归一的谓词在加入电路时已换成等值条件；
     归一后仍是谓词形式的条件与等值条件总是不同。
     体内的门按下表逐个比对，并计入相位。

   表达式按结构相等比较，不做代数化简：``a ^ b`` 与 ``b ^ a`` 不同。
   所以取值总是相等的两个表达式也可能得到 ``unsupported``。region 判决用同一规则。

   任何一对不满足上述条件时，返回 ``unsupported``，并列出所有不满足的位置。
4. 汇总各对门的全局相位。条件体不一定执行，所以分开汇总：全部无条件门合为一项，
   每个条件体各为一项。每一项的相位都为 1 时级别为 ``EXACT``，任一项为 :math:`-1` 时为
   ``UP_TO_PHASE``。判决不分析条件之间的关系，所以条件相同的两个条件体也不相互抵消。
   级别为 ``UP_TO_PHASE`` 而调用方要求 ``EXACT`` 时，返回 ``unsupported``；其他情况返回 ``passed``。

.. list-table:: 逐位置规则
   :header-rows: 1
   :widths: 10 50 40

   * - 规则
     - 条件
     - 相位贡献
   * - R1
     - 两个门结构相等。
     - 无。
   * - R2
     - CNOT 与 CX 互为别名，且作用比特相同。
     - 无。
   * - R3
     - 同一种旋转门（RX、RY 或 RZ）、同一比特，角度差为 :math:`2\pi k`。
     - :math:`k` 为奇数时贡献 :math:`-1`。
   * - R4
     - 一侧是角度为 :math:`2\pi k` 的 RX、RY 或 RZ，另一侧是同一比特上的 I。
     - :math:`k` 为奇数时贡献 :math:`-1`。

region 判决
~~~~~~~~~~~

region 判决只比较一个循环体或条件体，不走上面的 4 步：

1. 只给出 ``region`` 或只请求 ``UP_TO_LOCAL`` 时，返回 ``unsupported``。
2. 两侧的电路类型、比特数、寄存器、经典变量声明或 region 划分不同时，
   返回 ``unsupported``。region 不存在时返回 ``unsupported``。
   该 region 之外的节点（含赋值）或循环边界（含循环内的变量声明）不同时，
   也返回 ``unsupported``。条件体 region 自身的条件不同时，同样返回 ``unsupported``。
   循环内的条件与赋值在展开之前比较。
3. 取 region 的实例。循环体的实例是全部迭代依次作用的合成酉。
   循环内的条件体按迭代逐个判决，结果取最弱的级别。
4. 下列情形返回 ``unsupported``：实例含测量、条件或赋值节点，比特并集超过 6 个，
   全部实例两侧门数总和超过 256 个，门没有矩阵定义，循环内条件体所在循环的迭代数为 0，
   奇异值迭代未收敛。
5. 计算 :math:`W=U_\text{after}U_\text{before}^\dagger`。
   :math:`\lVert W-cI\rVert_F/\sqrt{d}\le 10^{-10}` 时，:math:`c=1` 报 ``EXACT``，
   :math:`c` 取 :math:`\operatorname{tr}W` 的相位时报 ``UP_TO_PHASE``。
6. 否则在每个单比特切分上求 :math:`W` 的归一化第二奇异值。
   最大值不超过 :math:`10^{-10}` 时报 ``UP_TO_LOCAL``，否则返回 ``failed``。
   只有 1 个比特时，:math:`W` 本身是单比特酉，直接报 ``UP_TO_LOCAL``。

三个判决状态的含义不同：

- ``passed``：规则确立了返回的等价级别。
- ``failed``：整电路判决中测量数量不同，可以确定变换改变了测量记录。
  region 判决中第二奇异值超过 :math:`10^{-10}`，可以确定 region 内的变换不是局域等价。
- ``unsupported``：规则无法确立两者的关系。它既不证明等价，也不证明不等价，
  不得当作通过处理。

``PreservationSummary`` 的状态词表还包含 ``warning`` 与 ``planned``，
但 ``check_preservation`` 不返回这两个值。

整电路判决不覆盖一般的门融合和重排序。按 region 判定 ``UP_TO_LOCAL`` 时，
region 内的融合可以判定。下面的示例中：

- 合法的旋转融合返回 ``unsupported``。
- 丢失测量返回 ``failed``。
- 对 :math:`R_Z(2\pi)\to I` 要求 ``EXACT`` 返回 ``unsupported``。
- 不给出 region 时请求 ``UP_TO_LOCAL`` 返回 ``unsupported``，请求 ``ENTANGLEMENT`` 抛错。
- 条件体内追加一个 X 门。按该条件体判定为 ``UP_TO_LOCAL``，整电路判决返回 ``unsupported``。

.. testcode:: concept-verdicts

   import math
   from qaiji import Circuit, UnsupportedEquivLevelError, from_qasm3
   from qaiji.core.semantics import EquivLevel, check_preservation, regions_of

   fused_from = Circuit(1)
   fused_from.rx(0, 0.2)
   fused_from.rx(0, 0.3)
   fused_to = Circuit(1)
   fused_to.rx(0, 0.5)
   assert check_preservation(fused_from, fused_to).status == "unsupported"

   header = 'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[1] q;\nbit[1] c;\nh q[0];\n'
   measured = from_qasm3(header + "c[0] = measure q[0];\n")
   verdict = check_preservation(measured, from_qasm3(header))
   assert verdict.status == "failed"
   assert verdict.failed_gate_indices == (1,)

   full_turn = Circuit(1)
   full_turn.rz(0, math.tau)
   identity = full_turn.canonicalize()
   assert check_preservation(full_turn, identity).equiv_level is EquivLevel.UP_TO_PHASE
   strict = check_preservation(full_turn, identity, requested_level=EquivLevel.EXACT)
   assert strict.status == "unsupported"

   local = check_preservation(full_turn, identity, requested_level=EquivLevel.UP_TO_LOCAL)
   assert local.status == "unsupported"

   try:
       check_preservation(full_turn, identity, requested_level=EquivLevel.ENTANGLEMENT)
   except UnsupportedEquivLevelError:
       pass
   else:
       raise AssertionError("ENTANGLEMENT 必须被拒绝")

   branch = header.replace("qubit[1]", "qubit[2]") + "c[0] = measure q[0];\n"
   before = from_qasm3(branch + "if (c[0] == 1) { cz q[0], q[1]; }\n")
   after = from_qasm3(branch + "if (c[0] == 1) { cz q[0], q[1]; x q[1]; }\n")
   body = regions_of(before)[0].id
   region_verdict = check_preservation(
       before, after, requested_level=EquivLevel.UP_TO_LOCAL, region=body
   )
   assert region_verdict.equiv_level is EquivLevel.UP_TO_LOCAL
   assert check_preservation(before, after).status == "unsupported"

摘要与内容哈希
--------------

``build_semantic_summary`` 输出 JSON 安全的摘要，``canonical_summary_hash`` 对其规范
JSON 计算 SHA-256。哈希标识记录的结构，不标识等价类：两个被判为 ``EXACT`` 的电路
仍可能有不同的哈希。

.. testcode:: concept-hash

   from qaiji import Circuit
   from qaiji.core.semantics import (
       EquivLevel, annotate_circuit, build_semantic_summary,
       canonical_summary_hash, check_preservation,
   )

   def summary_hash(circuit):
       summary = build_semantic_summary(
           circuit=circuit, annotations=annotate_circuit(circuit),
       )
       return canonical_summary_hash(summary)

   with_cnot = Circuit(2)
   with_cnot.cnot(0, 1)
   with_cx = Circuit(2)
   with_cx.cx(0, 1)
   assert check_preservation(with_cnot, with_cx).equiv_level is EquivLevel.EXACT
   assert summary_hash(with_cnot) != summary_hash(with_cx)


相关层：L3（:doc:`hybrid-control`）、L5（:doc:`program`）。层间连接见 :doc:`layer-relations`。
