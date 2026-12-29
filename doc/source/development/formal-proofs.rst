判决规则与展开模板的证明
========================

``proofs/`` 是一个 Lean 4 工程。它证明 L4 整电路判决与 L2 源门展开所用的规则。
判决规则见 :doc:`/core-concepts/semantics`，源门展开见 :doc:`/core-concepts/native-schedule`。
定理以 Lean 中的定义为对象。测试用同一份定义导出的表比对 Python 实现。
运行测试不需要安装 Lean。

证明覆盖的内容
--------------

证明覆盖 3 部分：整电路的判决规则、源门的 40 种展开形式、条件体中的改写。
定理只使用 Lean 的 3 条标准公理：``propext``、``Classical.choice`` 与 ``Quot.sound``。
导出程序检查这一点。下表列出全部主定理，其中的反例说明某种错误写法为什么不成立。

.. list-table:: 主定理
   :header-rows: 1
   :widths: 38 62

   * - 定理
     - 结论
   * - ``Qaiji.verdict_exact``
     - 判决为 ``EXACT`` 时，每条经典路径上两侧的算符相等。
   * - ``Qaiji.verdict_passed``
     - 判决通过时，每条经典路径上两侧的算符相等，或只差一个负号。
   * - ``Qaiji.r3_wrong_for_rx90``
     - 反例：规则 R3 不适用于 RX90 的轴相位。
   * - ``Qaiji.old_rule_unsound``
     - 两个具体的程序在某条经典路径上的算符不相等。两者只差条件体内的门，即 I 与 :math:`RZ(2\pi)`。
       该定理不涉及判决规则。下面两行的反例使用这两个程序。
   * - ``Qaiji.old_verdict_unsound``
     - 反例：0.1.0 至 0.9.0 的规则把全部相位计入同一个和。
       它把一对程序判为 ``EXACT``，而两侧在某条经典路径上的算符不相等。
   * - ``Qaiji.merged_verdict_unsound``
     - 反例：合并条件相同的条件体后，规则把一对程序判为 ``EXACT``，
       而两侧在某条经典路径上的算符不相等。
   * - ``Qaiji.forms_count``
     - U3 有 16 种展开形式，RX 与 RY 各有 4 种，其余每种门有 1 种。
   * - ``Qaiji.forms_cover``
     - 对每种门与每组实参数，至少有一种形式适用。
   * - ``Qaiji.template_one``
     - 单比特门的每种形式，其乘积都等于源门乘以登记的相位。前提：参数满足该形式的条件。
   * - ``Qaiji.template_two``
     - 两比特门的每种形式，其乘积都等于源门乘以登记的相位。
       前提：参数满足该形式的条件，两个比特不同。
   * - ``Qaiji.badRY_wrong``
     - 反例：RY 形式的最后一个轴相位写成 0 时，乘积不等于 RY。
   * - ``Qaiji.frameFree_prod``
     - 改写后的乘积等于原乘积乘以 :math:`(-i)^n`。:math:`n` 是未追踪比特上 Z 槽的个数。
       前提：比特列表没有重复，槽只作用于列表中的比特。
   * - ``Qaiji.frameFree_free``
     - 改写后，未追踪的比特上没有 Z，也没有非零的 RZ。
   * - ``Qaiji.frameFree_tracked``
     - 改写不改变作用于追踪比特的槽。唯一的例外是空结果的占位槽 ``RZ(0)``。
       前提：判零函数把角度 0 判为零。
   * - ``Qaiji.conditional_sound``
     - 条件体中每种形式改写后，其乘积等于源门乘以登记的相位。前提：参数满足该形式的条件。
   * - ``Qaiji.conditional_phase_only_z``
     - 改写只改变一种门的登记相位，即未追踪比特上的 Z。
   * - ``Qaiji.rx90_period``
     - RX90 的轴相位以 :math:`2\pi` 为周期。
       Python 的改写把轴相位折返到 :math:`[-\pi, \pi]`，Lean 的改写没有这一步。
       由本定理，折返不改变 RX90 的矩阵。所以比对测试对改写后的轴相位按 :math:`2\pi` 取模比较。
   * - ``Qaiji.identity_not_free``
     - 反例：不作改写时，``frameFree_free`` 的结论不成立。
   * - ``Qaiji.short_tail_wrong``
     - 存在角度 F，使两个 ``RX90(F/2)`` 的乘积不等于 ``RZ(F)``。该定理不涉及改写函数。
   * - ``Qaiji.short_tail_violates_prod``
     - 反例：尾部省略两个 ``RX90(π)`` 时，存在一个槽序列使 ``frameFree_prod`` 的等式不成立。
       该序列满足 ``frameFree_prod`` 的前提。

证明不覆盖的内容
----------------

- 浮点误差。定理只对理想角度成立，不给出浮点误差与 :math:`10^{-10}` 容差的影响。
- ``src/qaiji/core/native/recognition.py`` 中的识别器。
- 跨层命题。``proofs/QaijiProofs/Composition.lean`` 只写出 L4 至 L0 的命题，没有证明它。
  该命题有 3 条具名假设：``NativeSound``、``PulseRealizes`` 与 ``SamplingFaithful``。
  这 3 条假设也没有证明。
- ``UP_TO_LOCAL`` 与 region 判决。
- 循环电路（``LoopedCircuit``）。

``conditional_sound`` 只针对 2 比特寄存器与符号角度。符号角度是 π 与 3 个参数的有理系数组合。
``frameFree_prod``、``template_one`` 与 ``template_two`` 覆盖任意寄存器与实数角度。
没有一条定理把它们合成为任意寄存器上的结论。

比对测试
--------

``proofs/rules.json`` 是导出文件。它含源文件的摘要、定理清单、主定理的命题与 5 张规则表。
``tests/conformance/test_formal_rules.py`` 用它检查：

- 源门矩阵、展开形式、条件体改写与判决都和表一致。
- 证明源文件的摘要与导出时相同。
- 本页与语义页只引用主定理。

表是有限取样，所以测试通过不证明 Python 与 Lean 处处相同。
判决表的程序至多含 3 个条件体。判决表只含理想角度，不检查 :math:`10^{-10}` 的容差。

运行检查脚本
------------

.. code-block:: bash

   bash proofs/check.sh

该脚本构建全部证明，检查公理，再写 ``proofs/rules.json``。检查失败时，脚本不改动该文件。
运行前须满足下列条件：

- 已安装 ``elan``。它按 ``proofs/lean-toolchain`` 选择 Lean 的版本。
- 首次运行时，能访问 GitHub 与 Mathlib 的缓存服务器。
- 有约 9 GB 磁盘空间。``proofs/.lake`` 约 7.7 GB，用户目录中的 Mathlib 下载缓存约 1.2 GB。
- 系统有 ``sha256sum`` 命令。

已有下载缓存时，首次运行约需 4 至 6 分钟。没有下载缓存时，还须加上下载时间。

重新导出
--------

改动下列任一文件后，须重新运行检查脚本：

- ``proofs/`` 中的任何 Lean 源码。只改注释也会改变摘要。
- 工具链文件 ``lean-toolchain``。
- 工程文件 ``lakefile.toml`` 与锁定文件 ``lake-manifest.json``。

把 ``rules.json`` 与源码放进同一次提交。

发布前的检查
------------

打发布标签之前，依次运行下列命令：

.. code-block:: bash

   bash proofs/check.sh
   git diff --exit-code proofs/rules.json

两条命令的退出码都须为 0。持续集成不运行 Lean，所以它不能发现手工改动的表。

审阅命题的改动
--------------

``rules.json`` 的 ``statements`` 记录主定理的命题。它有差异时，审阅者须确认命题没有变弱。
``statements`` 不显示定义的改动。命题的文字不变时，定义的改动也可能使命题变弱。
所以审阅者还须检查 Lean 定义的差异。
