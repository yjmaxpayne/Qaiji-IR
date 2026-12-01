基矢与相位约定
==============

量子软件栈跨越 OpenQASM、电路 IR 和物理仿真器时，同一个计算基下标可能带有不同的
能级标签。Qaiji-IR 把这条边界上的约定写成可导入常量，并用 :func:`qaiji.core.conventions.self_check`
验证这些常量彼此一致。适配器不应自行推断或复制这些约定。

计算基与能级标签
----------------

计算基下标由 :math:`\sigma_z` 的本征值确定。OpenQASM 与光学适配器的下标相同：
下标 0 是 :math:`\sigma_z` 的 :math:`+1` 本征态，下标 1 是 :math:`-1` 本征态。

能级标签由哈密顿量确定。下表两个定义的哈密顿量符号相反，因此同一个下标的能级标签相反。
下表中 :math:`\omega > 0`：

.. list-table:: 计算基下标与能级标签
   :header-rows: 1
   :widths: 16 20 32 32

   * - 计算基下标
     - :math:`\sigma_z` 本征值
     - OpenQASM 能级标签，:math:`H=-(\omega/2)\sigma_z`
     - 光学能级标签，:math:`H=+(\omega/2)\sigma_z`
   * - ``0``
     - :math:`+1`
     - ``ground``
     - ``excited``
   * - ``1``
     - :math:`-1`
     - ``excited``
     - ``ground``

光学能级标签由表中的哈密顿量定义。光学适配器中各模型的哈密顿量符号可以不同，
使用前须检查模型的哈密顿量。符号与表中的定义不同时，
不得使用表中的标签与 ``QASM3_TO_OPTICS_BIT``。

两种转换
--------

跨边界前，先确定按哪一种含义转换：

- **按计算基转换**：保持 :math:`\sigma_z` 的本征值。比特不变，两侧的 RZ 矩阵也相同。
- **按能级标签转换**：保持能级标签。``ground`` 在 OpenQASM 一侧是比特 0，在光学一侧是下标 1。
  ``excited`` 在 OpenQASM 一侧是比特 1，在光学一侧是下标 0。
  比特要翻转，并且 :math:`R_Z^{\mathrm{optics}}(\theta) \equiv R_Z^{\mathrm{qasm}}(-\theta)`。

按能级标签转换等于在每个比特上用 :math:`X` 换基。门、初态与读出须一致地变换：
初态与读出的比特要翻转，每个门矩阵 :math:`U` 要换成 :math:`X^{\otimes n} U X^{\otimes n}`，
其中 :math:`n` 是该门作用的比特数。

.. warning::

   门矩阵不变而只翻转比特时，结果会出错。例如，CX 作用于 :math:`\lvert 00\rangle`
   （控制比特在前），正确的读出是 ``00``。只翻转比特时，初态变为 :math:`\lvert 11\rangle`，
   CX 给出 :math:`\lvert 10\rangle`，翻转读出后得到 ``01``。

转换时须检查初态。光学适配器的 ``NativeBackend`` 默认从全 :math:`\lvert 1\rangle` 开始。
如果电路假定从全 :math:`\lvert 0\rangle` 开始，按计算基转换时须显式设置初态。
光学适配器自带的 OpenQASM 加载路径默认从全 :math:`\lvert 0\rangle` 开始。

对应的权威常量如下：

- :data:`qaiji.core.conventions.QASM3_INDEX_TO_PHYSICAL`：OpenQASM 一侧的能级标签。
- :data:`qaiji.core.conventions.OPTICS_INDEX_TO_PHYSICAL`：光学一侧的能级标签。
- :data:`qaiji.core.conventions.QASM3_TO_OPTICS_BIT`：只用于按能级标签转换。

RZ 相位
-------

Qaiji-IR 采用如下 Z 轴旋转定义：

.. math::

   R_Z(\theta) = \exp\!\left(-\frac{i\theta Z}{2}\right)
               = \begin{pmatrix}
                   e^{-i\theta/2} & 0 \\
                   0 & e^{i\theta/2}
                 \end{pmatrix}.

因此 :math:`R_Z(\pi)=\operatorname{diag}(-i,+i)`，而
:math:`R_Z(2\pi)=-I`。字符串常量
:data:`qaiji.core.conventions.RZ_PHASE_CONVENTION` 保存同一约定，供适配层检查和记录。

在计算基下，两侧的 RZ 矩阵都是上式。只有按能级标签转换时，转动角才反号，因为
:math:`X R_Z(\theta) X = R_Z(-\theta)`。

运行自检
--------

应用启动或适配器初始化时可以显式运行自检：

.. doctest::

   >>> from qaiji.core.conventions import self_check
   >>> self_check()

自检成功时返回 ``None``；映射缺项、标签冲突或 RZ 符号不一致时抛出
:class:`qaiji.ConventionViolationError`。容差默认取
:data:`qaiji.constants.DEFAULT_TOLERANCE`，即 ``1e-10``。

证伪状态
--------

自检只能证明这些约定彼此一致：如果把光学一侧的能级标签与 ``QASM3_TO_OPTICS_BIT`` 同时翻转，
``self_check`` 依然通过。为此，每个常量的文档字符串都标注了一个证伪状态，取值只有三种：

.. list-table:: 证伪状态词表
   :header-rows: 1
   :widths: 20 55 25

   * - 状态
     - 含义
     - 适用常量
   * - 已跨库证伪
     - 有外部事实能使其失败，且已设判据；文档字符串引用对应的快照事实 ``XR-*``
     - ``OPTICS_INDEX_TO_PHYSICAL``、``RZ_PHASE_CONVENTION``
   * - 参照系定义
     - 本仓库定义的比较参照系，语义权威在本仓库；外部实现另有解释时出具差异报告，不据此改写
     - ``QASM3_INDEX_TO_PHYSICAL``
   * - 推导成立
     - 由其他约定经 ``self_check`` 推出
     - ``QASM3_TO_OPTICS_BIT``

对于 ``OPTICS_INDEX_TO_PHYSICAL``，判据证伪的是下标与 :math:`\sigma_z` 本征值的对应。
能级标签由光学哈密顿量定义，不由快照事实给出。

跨库证伪的对象是光学适配器领域层的源码事实：测试把相关源码片段逐字冻结成快照，
再用判据 R0–R4 核对本仓库约定。契约范围只覆盖光学适配器的门层、电路层与原生后端层；
适配器自带的 OpenQASM 加载路径与其他后端不在范围内。

快照带有提取日期；距提取日期超过 180 天时，测试就会失败，即使代码没有任何改动。失败消息列出过期的事实与
刷新步骤；刷新方法见 :doc:`/development/contributing` 的「跨库证伪测试」一节。
