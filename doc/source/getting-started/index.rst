入门
====

本节用可执行的示例说明如何调用各层的接口。所有示例都在文档构建时执行。
接口为什么这样划分、每项检查能证明什么，见每页对应的概念页。

.. list-table:: 入门各页
   :header-rows: 1
   :widths: 22 12 44 22

   * - 页面
     - 层
     - 读完后能做的事
     - 概念页
   * - :doc:`installation`
     - —
     - 安装本包，并确认可以导入。
     - —
   * - :doc:`quickstart`
     - 前端、L4
     - 完成 OpenQASM 3 往返，直接构造电路，并得到一个保持性判决。
     - :doc:`/core-concepts/architecture`
   * - :doc:`waveform`
     - L0
     - 对一条脉冲做参考采样，存为波形记录，再编码为切片。
     - :doc:`/core-concepts/waveform`
   * - :doc:`pulse`
     - L1
     - 构造脉冲程序，检查它与 L2 调度一致，并读取帧相位。
     - :doc:`/core-concepts/pulse`
   * - :doc:`native-schedule`
     - L2、L5 / L2
     - 用合成配置生成并认证原生调度，再把测量事件关联到 L5 输出。
     - :doc:`/core-concepts/native-schedule`
   * - :doc:`hybrid-control`
     - L3
     - 读取含循环与外部调用的源码，并用参考解释器执行。
     - :doc:`/core-concepts/hybrid-control`
   * - :doc:`semantics`
     - L4
     - 生成标注、数据流摘要与内容哈希，并确定保持性判决的适用范围。
     - :doc:`/core-concepts/semantics`
   * - :doc:`program`
     - L5
     - 构造程序记录，计算内核引用，并校验程序。
     - :doc:`/core-concepts/program`
   * - :doc:`physical`
     - P
     - 构造并检查连续演化问题，再交换该记录。
     - :doc:`/core-concepts/physical`
   * - :doc:`trace`
     - T
     - 构造轨迹日志，签发保持证书，并独立检查它。
     - :doc:`/core-concepts/trace`
   * - :doc:`troubleshooting`
     - 全部
     - 按现象定位常见错误。
     - —

页面顺序与 :doc:`/core-concepts/index` 一致：安装与快速开始之后，按层自底向上排列，
然后是 P 与 T 两个侧层。各页相互独立，可以只读需要的层。
有界循环的入口是 :func:`qaiji.codec.parse_looped_qasm3`，循环类型见 :doc:`/api/core`。

.. toctree::
   :maxdepth: 2
   :caption: 目录

   installation
   quickstart
   waveform
   pulse
   native-schedule
   hybrid-control
   semantics
   program
   physical
   trace
   troubleshooting

跑通示例之后，接口的完整签名见 :doc:`/api/index`。参与开发见 :doc:`/development/index`。
