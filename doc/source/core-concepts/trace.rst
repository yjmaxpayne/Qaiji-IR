T 轨迹与保持证书
================

T TraceIR 是侧层。它记录执行轨迹，并检查一个程序在降级后是否保持含义。
本包提供两组读写接口。接口用法见 :doc:`/getting-started/trace`，完整接口见 :doc:`/api/trace`。

- 值类型接口读写 1.0 轨迹日志、1.0 容差表与 1.0、1.1 保持证书。
  下文的记录、规则与检查适用于这组接口。
- 字典接口读写 ``qaiji.trace/2`` 日志与 ``qaiji.t.preservation_certificate/2.0`` 证书。
  读者使用调用方独立提供的摘要与参照。证书按能力集和四态判定检查。

记录
----

- 轨迹日志 ``TraceLog`` 保存一条来源记录的事件。``TraceSource`` 给出记录的格式名、
  哈希、程序引用与产生记录的层。本层不解析来源记录的格式。
- 事件 ``TraceEvent`` 有三种：测量 ``m<i>``、分支 ``b:<bit key>`` 与可观测量 ``o:<name>``。
  分支事件带条件权重、路径权重与剪枝标记。
- 容差表 ``ToleranceTable`` 是冻结容差文件。每个跨层比较名一项，
  每项记录校准离散度与选定的容差。选取规则只接受 ``precision_ladder``。
- 保持证书 ``PreservationCertificate`` 记录一个程序的两个结论：
  符号级别 ``SymbolicLevel`` 与数值判决 ``numerical_verdict``。
  证书还记录比较项、排除层、容差来源、假设与边界声明。

规则
----

1. 符号级别与数值判决是两个独立字段。任何数值判决都不改变符号级别。
2. 任一比较超限时，数值判决为 ``exceeded``。否则有层被排除时为 ``excluded``。
   其余情形为 ``within``。
3. 同层比较要求差值为 0。跨层比较要求 ``|delta| <= tolerance``。
4. 三类文档都使用规范 JSON。浮点数写为 binary64 十六进制字符串。
5. ``dump_certificate`` 将新构造的 ``PreservationCertificate`` 写为模式 ``/1.1``。
   ``load_certificate`` 还兼容遗留的 ``/1.0``。写端按原形式写回遗留证书。

检查
----

``check_certificate`` 用轨迹日志、理想主导键、冻结容差文件与结果文档，
独立重算证书中的每条结论。``verify_declared_limits`` 检查证书的边界声明
是否与被引用的轨迹日志一致。两者都返回顺序固定的失败码。证书成立时返回空元组。

符号级别使用 L4 的 ``EquivLevel``。检查器只判决 ``EXACT`` 与 ``UP_TO_PHASE``。
L2 的 :func:`qaiji.core.native.equiv_level_of_native` 可从原生验证报告给出符号级别。

边界
----

- 本包不产生轨迹。日志由外部仿真或执行环境提供。
  本包没有接口从 L3、L1、L0 对象采集轨迹。
- ``PreservationCertificate`` 记录符号级别与数值判决。两组接口都不提供形式证明。
- 检查器不判定证书中的符号级别是否由 L4 的 ``check_preservation`` 实际得出。
- 包根与 ``qaiji.core`` 不导出 T 层名称。须从 ``qaiji.core.trace`` 显式导入。
