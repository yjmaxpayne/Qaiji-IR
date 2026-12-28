L3 图诊断代码
=============

:class:`qaiji.core.program.GraphError` 报告控制流图、外部调用与来源表中的首个错误。
它有四个字段：``code`` 为诊断代码，``location`` 为位置，``expected`` 与 ``actual`` 为期望值和实值。
它同时继承 :class:`qaiji.QaijiIRError` 与 ``ValueError``。

图类型与读写入口见 :doc:`program`。参考解释器见 :doc:`semantics`。
动态帧的检查也使用 ``GraphError``，见 :doc:`pulse`。

文档与格式
------------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 代码
     - 含义
   * - ``invalid_document``
     - 图文档不是 UTF-8、不是合法 JSON，或嵌套过深。
   * - ``unsupported_version``
     - 图文档的版本不是 ``qaiji.cfg/1``，或源码的版本头不是 3 或 3.0。
   * - ``missing_field``
     - 图文档缺少必需字段。
   * - ``unknown_field``
     - 图文档含未知字段。
   * - ``duplicate_key``
     - JSON 对象或来源键重复。
   * - ``invalid_text``
     - 文本不能编码为 UTF-8。
   * - ``non_finite``
     - 数值为 NaN 或无穷大。
   * - ``invalid_shape``
     - 值的类型或结构不符合要求。
   * - ``unknown_origin``
     - 来源索引引用的块或边不在规范图中。

块、边与终结指令
------------------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 代码
     - 含义
   * - ``duplicate_id``
     - 同一张表中的标识重复，或源码重复声明同一名字。
   * - ``missing_terminator``
     - 块没有终结指令。
   * - ``multiple_terminators``
     - 块有多条终结指令。
   * - ``misplaced_terminator``
     - 终结指令写在操作表中，而块的 ``terminator`` 字段为空。
   * - ``invalid_terminator``
     - 终结指令的名称或参数个数不合法。
   * - ``invalid_outdegree``
     - 出边数与终结指令不符。
   * - ``invalid_label``
     - 边的标签不是 0 或 1，或无条件边带有标签。
   * - ``invalid_labels``
     - 二路分支的两条出边没有恰好使用标签 0 和 1。
   * - ``dangling_source``
     - 边的起点块不存在。
   * - ``dangling_target``
     - 边的终点块不存在。
   * - ``unreachable_block``
     - 从入口不能到达该块。

区域
------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 代码
     - 含义
   * - ``invalid_region``
     - 根区域不唯一，或块与区域引用了不合法的父区域。
   * - ``invalid_entry``
     - 根区域的入口个数或入口块不符，或入口块不属于该区域。
   * - ``invalid_exit``
     - 出口不离开该区域，或根区域的出口不是返回块。
   * - ``dangling_entry``
     - 入口引用的块不存在。
   * - ``dangling_exit``
     - 出口引用的块或边不存在。
   * - ``region_crossing``
     - 边进入区域时没有经过已声明的入口，或离开时没有经过已声明的出口。
       程序入口所在的子区没有声明该入口时，也使用此代码。

变量与取值
------------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 代码
     - 含义
   * - ``undefined_value``
     - 使用前没有定义该值，或引用了未声明的名字。追踪取值时缺少测量值，取回调用时缺少返回值，
       帧不在追踪帧表中，或找不到分支选中的边，也使用此代码。
   * - ``unknown_type``
     - 返回签名使用了未知类型，或规范化时变量的类型未知。
   * - ``merge_type``
     - 实参与形参的类型或个数不同，形参重复，变量的类型未知，操作数不是所需的类型，
       或取值超出类型的范围。
   * - ``return_arity``
     - 返回值的个数与签名不符。
   * - ``return_type``
     - 返回值的类型与签名不符。
   * - ``scope_escape``
     - 在声明区域之外使用变量，或多区域图没有给出变量的声明区域。
   * - ``stale_result``
     - 读取了旧一轮测量的结果。
   * - ``result_not_ready``
     - 读取时刻早于测量结果的有效时刻。
   * - ``invalid_operation``
     - 操作未知，或参数、槽号不合法。参考解释器播放没有相位字的帧时也使用此代码。

源码子集
----------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 代码
     - 含义
   * - ``invalid_syntax``
     - 源码不是合法的 OpenQASM 3。
   * - ``unsupported_statement``
     - 语句不在图入口接受的子集中。
   * - ``unsupported_loop``
     - 循环的位置或形状不在接受的子集中。参考解释器也用它拒收不是计数循环的回边。
   * - ``unsupported_combination``
     - 外部调用与嵌套条件同时出现。
   * - ``invalid_range``
     - 循环次数不是正数。
   * - ``invalid_condition``
     - 条件是二元表达式，但不是位与 0 或 1 的等值比较，或次序不是位在左、0 或 1 在右。
       例如，``m == 1`` 被接受，``1 == m`` 被拒收。
   * - ``invalid_reference``
     - 操作数不是标量或带下标的名字。
   * - ``index_range``
     - 下标越界，多位寄存器没有给出下标，或对标量位使用下标。
       带宽度声明的经典寄存器（例如 ``bit[1]``）没有给出下标时，也使用此代码。
       ``qubit[1]`` 可以省略下标。
   * - ``invalid_size``
     - 寄存器宽度不是正整数字面量。
   * - ``duplicate_qubit``
     - 双比特门的两个操作数相同。

外部调用与执行
----------------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 代码
     - 含义
   * - ``extern_argument``
     - 函数声明、实参、结果或触发表与调用不符，或没有给出函数表。
   * - ``call_limit``
     - 同一轮发出第二次调用，或没有按「请求一次、取回一次」的顺序执行。
   * - ``result_range``
     - 返回值、相位字或类型宽度超出范围，或位型函数的相位表不是两项。
   * - ``missing_input``
     - 测量值或返回值不足。
   * - ``invalid_window``
     - 观察窗不是正整数。

来源与 L4 对应
--------------------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - 代码
     - 含义
   * - ``source_count``
     - 来源键的个数与操作数不同。
   * - ``source_interval``
     - 字节区间为空、反向或越过源码末尾。
   * - ``source_pointer``
     - 指针没有指向图中的操作或终结指令。
   * - ``duplicate_position``
     - 两个来源键指向同一位置。
   * - ``l4_count``
     - L4 操作数或链接数与图不同。
   * - ``l4_reference``
     - L4 操作号与图中的次序不符。
   * - ``l4_block``
     - 来源所属的块与操作所在的块不同。
   * - ``l4_payload``
     - L4 操作的内容与图中的操作不同。
