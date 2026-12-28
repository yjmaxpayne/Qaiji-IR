<p align="center">
  <img src="logo.png" alt="开济 IR 标识" width="240">
</p>

# 开济 IR · Qaiji-IR

[英文](README_EN.md) | **简体中文**

[![Python 3.12–3.14](https://img.shields.io/badge/python-3.12%E2%80%933.14-blue.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![CI](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/ci.yml/badge.svg)](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/ci.yml)
[![Documentation](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/docs.yml/badge.svg)](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/docs.yml)
[![Docs](https://img.shields.io/badge/docs-latest-blue)](https://yjmaxpayne.github.io/Qaiji-IR/)
[![codecov](https://codecov.io/gh/yjmaxpayne/Qaiji-IR/graph/badge.svg?token=M9NQqTSx08)](https://codecov.io/gh/yjmaxpayne/Qaiji-IR)
[![OpenQASM 3](https://img.shields.io/badge/OpenQASM-3.0-6929C4)](https://openqasm.com/)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.23118964.svg)](https://doi.org/10.5281/zenodo.23118964)

> **开济 IR · Qaiji-IR** —— 一个跨层的量子—经典**数字孪生**中间表示（IR）。

开济 IR · Qaiji-IR 面向混合量子—经典计算，计划以一条跨层 IR 主干承载**语义保持、反馈运行时、
脉冲波形、开放量子系统动力学和校准轨迹**。整体设计横跨八个层级
（`L5 ProgramIR → L0 WaveformIR`，外加侧层 `P DynamicsIR` 与 `T TraceIR`），并以
适配器、目标端或桥接层的身份与 OpenQASM 3、QIR、MLIR 互操作，同时保留自身的语义边界。

## 功能

- **电路模型与约定**：19 种 `GateType`、不可变的量子/经典节点和可变的 `Circuit` 容器；
  基矢与 RZ 相位约定可执行自检。
- **OpenQASM 编解码器**：读取 OpenQASM 2.0 与 3.0（版本头可省略），输出统一规范化为 3.0，
  文本往返保持电路相等。支持 14 个注册门名，另有 19 个标准门名在解析时展开为可序列化门，
  不增加 `GateType`；支持寄存器广播、多个量子寄存器的扁平化和经典寄存器单个位的下标条件。
  条件也可用比特表达式（`!`、`^`、`&`、`|`、0 与 1、位和单比特变量）；接受带初值的单比特声明
  与比特赋值。`to_qasm3` 写出它们，拒收无法写出的内容，并检查输出读回后相等。
  `parse_looped_qasm3` 解析有界 `for` 循环、计数器 `while` 循环与 `const int` 边界，
  保留为 `LoopedCircuit`。`from_qasm3` 拒收循环。
  范围外构件抛出明确的 `QaijiIRError` 子类，不会被静默忽略。展开的等价级别、`cu3` 相位差和
  广播边界见[编解码器文档](https://yjmaxpayne.github.io/Qaiji-IR/api/codec.html)。

### 八层 IR

每层都有概念页、可运行的教程页与接口页，次序自底向上。

| 层 | 内容 | 概念 | 教程 | 接口 |
|---|---|---|---|---|
| L0 采样波形 | 波形记录、参考采样、通道布局与切片 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/waveform.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/waveform.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/waveform.html) |
| L1 脉冲 | 脉冲程序、帧相位、与 L2 的一致性检查 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/pulse.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/pulse.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/pulse.html) |
| L2 原生调度 | CZ 基底调度与独立认证 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/native-schedule.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/native-schedule.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/native.html) |
| L3 混合控制 | 控制流图、外部调用与参考解释器 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/hybrid-control.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/hybrid-control.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/hybrid_control.html) |
| L4 操作语义 | 操作分类、内容哈希与保持性判决 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/semantics.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/semantics.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/semantics.html) |
| L5 程序 | 程序记录、内核引用与校验 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/program.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/program.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/program.html) |
| P 动力学 | 连续演化的交换契约与分级检查 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/physical.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/physical.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/physical.html) |
| T 轨迹与保持证书 | 轨迹日志、保持证书与证书检查 | [概念](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/trace.html) | [教程](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/trace.html) | [接口](https://yjmaxpayne.github.io/Qaiji-IR/api/trace.html) |

- **L0 采样波形**（`qaiji.core.waveform`）：记录实值 DAC 通道、分段样本与变换。`sample_play` 只给出
  静态 `Play` 的参考采样，拒收追踪帧上的 `Play` 与含动态参数的 `Play`。
  `ChannelLayout` 记录通道与端口，`load_wire` 读取按布局编码的切片，`load_replay` 读取回放清单。
- **L1 脉冲**（`qaiji.core.pulse`）：记录端口、帧与绝对时间指令（`Play`、`ShiftPhase`、`Acquire`），
  `check_pulse_program` 检查 L1 程序与生成它的 L2 调度一致。
  可选的经典段（`ClassicalSection`）声明经典变量，按时间记录 `ReadFproc` 与 `Assign`；
  `check_field_widths` 检查变量宽度能否写入目标脉冲字段。
  L1 与 L0 都有严格的编解码与内容身份，只使用标准库。
- **L2 原生调度**（`qaiji.core.native`、`qaiji.core.program_native`）：显式时长与资源配置下的
  CZ 基底展开和确定性调度、严格 JSON 往返，以及独立的来源、规则、矩阵与时序认证；
  `qubic_mapping` 输出中性操作记录，程序桥接按 L5 调用关联测量历史与最终位。Python 构造的
  RX90、RX180、ISWAP、SQISWAP 可参与原生调度，OpenQASM 编解码器不支持这四种门。
- **L3 混合控制**（`qaiji.core.program`、`qaiji.codec.graph`）：`ControlFlowGraph` 保存块、
  带标签的边与区域，支持嵌套条件、没有固定轮数的循环与多入口区域。`parse_graph` 读取 OpenQASM 3
  子集，`load_graph` 读取 `qaiji.cfg/1` 文档，错误抛出 `GraphError`。`ExternCall` 记录对外部函数的调用，
  `FunctionSpec` 声明编号、版本、返回类型与延迟上界。`observe` 按给定的测量值执行图，不计算量子态。
- **L4 操作语义**（`qaiji.core.semantics`）：把每个操作归入态射类别，提取测量与条件的数据流，
  生成用于标识结构身份的 `sha256` 内容哈希，并用 R1–R4 判决引擎判定逐位置结构对应、CNOT/CX 别名折叠
  或整圈旋转折叠是否保持算符语义（`EXACT` 或 `UP_TO_PHASE`）。给出 region 时可判定 `UP_TO_LOCAL`。该层不依赖 OpenQASM 解析器。
- **L5 程序**（`qaiji.core.program`）：有序的量子调用、实验元数据、结果输出与严格 JSON 往返；
  `compute_kernel_ref` 按固定的 L4 配方生成内核引用，`validate_program` 认证解析表中的电路并
  核对输出寄存器的测量写入，一次报告全部问题。`ProgramIRV1`（`qaiji.program.v1`）
  另外保存调用与条件的控制树。
- **P 动力学**（`qaiji.core.physical`）：提供不可变的问题、请求与结果。
  严格交换支持显式数组附件。
  内容身份覆盖物理字段与执行策略。
  分级检查覆盖结构、能力、数值条件与资源预算。
  P 层只使用标准库，不执行时间演化。
- **T 轨迹与保持证书**（`qaiji.core.trace`）：轨迹日志、保持证书与容差表的值类型和
  严格编解码。`check_certificate` 独立重算证书的每条结论，`verify_declared_limits`
  检查证书的边界声明与被引用日志一致。`dump_integer_sequence` 编码整数序列观测。
  `load_trace_log_v2` 与 `load_certificate_v2` 读取 `qaiji.trace/2` 日志与 2.0 证书，
  旧格式仍由原有入口读取。本包不产生轨迹。

**范围**：本包不执行测量采样（shots）或时间演化，也不提供反馈运行时。
本包不生成 ISA，不把整个 L1 程序物化为波形，也不声明物理保真度。
校准集与设备模型引用只做透传。
轨迹（T）层提供轨迹与证书的契约及检查，不从其他层采集轨迹。
P 层提供交换与检查契约。
消费者须自行实现求解与硬件适配。

## 安装

```bash
pip install qaiji-ir   # Python 导入名：qaiji
# main 分支上尚未发布的改动：pip install "git+https://github.com/yjmaxpayne/Qaiji-IR.git"
```

Qaiji-IR 支持 Python 3.12–3.14。开发环境的准备见[安装指南](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/installation.html)。

## 快速开始

```python
from qaiji import from_qasm3, to_qasm3

source = """OPENQASM 3.0;
include "stdgates.inc";
qubit[2] q;
h q[0];
cx q[0], q[1];
"""

circuit = from_qasm3(source)
canonical = to_qasm3(circuit)
assert from_qasm3(canonical) == circuit
print(canonical)
```

## 文档

在线文档：<https://yjmaxpayne.github.io/Qaiji-IR/>。

本地构建中文文档：

```bash
uv sync --group docs && uv run poe docs
```

生成的 HTML 位于 `doc/build/html/`。

## 论文与引用

相关预印本：[arXiv:2609.29305](https://arxiv.org/abs/2609.29305)（Jun Ye，2026）。
论文中的集成验证范围与本包的接口范围分别说明，后者见上文“范围”。
使用本软件时，请引用 [CITATION.cff](CITATION.cff) 中对应代码版本的 DOI。
讨论 IR 架构时，请同时引用该预印本。

## 许可证

Apache-2.0
