<p align="center">
  <img src="logo.png" alt="Qaiji-IR logo" width="240">
</p>

# Qaiji-IR · 开济 IR

**English** | [简体中文](README.md)

[![Python 3.12–3.14](https://img.shields.io/badge/python-3.12%E2%80%933.14-blue.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![CI](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/ci.yml/badge.svg)](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/ci.yml)
[![Documentation](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/docs.yml/badge.svg)](https://github.com/yjmaxpayne/Qaiji-IR/actions/workflows/docs.yml)
[![Docs](https://img.shields.io/badge/docs-latest-blue)](https://yjmaxpayne.github.io/Qaiji-IR/)
[![codecov](https://codecov.io/gh/yjmaxpayne/Qaiji-IR/graph/badge.svg?token=M9NQqTSx08)](https://codecov.io/gh/yjmaxpayne/Qaiji-IR)
[![OpenQASM 3](https://img.shields.io/badge/OpenQASM-3.0-6929C4)](https://openqasm.com/)
[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.23118964.svg)](https://doi.org/10.5281/zenodo.23118964)

> **Qaiji-IR** — a cross-layer quantum–classical **digital-twin** intermediate representation.

Qaiji-IR is designed as a cross-layer IR spine for hybrid quantum–classical computing, with
**semantic preservation, feedback runtime, pulse waveform, open-system dynamics, and calibration
trace** as first-class concerns. The overall design spans eight layers
(`L5 ProgramIR → L0 WaveformIR`, plus side layers `P DynamicsIR` and `T TraceIR`) and interoperates
with OpenQASM 3, QIR, and MLIR as adapter / target / bridge — without borrowing semantic authority
from them.

## Features

- **Circuit model and conventions**: 19 `GateType` kinds, immutable quantum and classical nodes,
  and a mutable `Circuit` container; executable checks for basis and RZ phase conventions.
- **OpenQASM codec**: reads OpenQASM 2.0 and 3.0 (the version header is optional) and normalizes
  output to 3.0; text round trips preserve circuit equality. It supports 14 registered gate names,
  and expands 19 further standard gate names at parse time into serializable gates without adding
  `GateType` kinds. Register broadcasting, flattening of multiple quantum registers, and indexed
  conditions on single bits of classical registers are supported. A condition can also be a bit
  expression (`!`, `^`, `&`, `|`, 0 and 1, bits, and one-bit variables). The codec accepts one-bit
  declarations with an initial value and bit assignments. `to_qasm3` writes them, rejects content
  that it cannot write, and checks that the output reads back as an equal circuit.
  `parse_looped_qasm3` parses bounded `for` loops, counter `while` loops, and `const int` bounds
  into a `LoopedCircuit`. `from_qasm3` rejects loops. Out-of-scope constructs raise a
  specific `QaijiIRError` subclass instead of being silently discarded. See the
  [codec documentation](https://yjmaxpayne.github.io/Qaiji-IR/api/codec.html) for equivalence levels, the `cu3` phase
  difference, and broadcasting boundaries.

### The eight layers

Each layer has a concept page, a tutorial that you can run, and an API page. The pages are in Chinese.

| Layer | Content | Concepts | Tutorial | API |
|---|---|---|---|---|
| L0 Sampled waveforms | Waveform records, reference sampling, channel layouts, slices | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/waveform.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/waveform.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/waveform.html) |
| L1 Pulses | Pulse programs, frame phases, agreement with L2 | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/pulse.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/pulse.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/pulse.html) |
| L2 Native schedules | CZ-basis schedules and independent validation | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/native-schedule.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/native-schedule.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/native.html) |
| L3 Hybrid control | Control-flow graphs, external calls, reference interpreter | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/hybrid-control.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/hybrid-control.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/hybrid_control.html) |
| L4 Operation semantics | Operation classes, content hashes, preservation verdicts | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/semantics.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/semantics.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/semantics.html) |
| L5 Programs | Program records, kernel references, validation | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/program.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/program.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/program.html) |
| P Dynamics | Exchange contract and tiered checks for continuous evolution | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/physical.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/physical.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/physical.html) |
| T Traces and certificates | Trace logs, preservation certificates, certificate checks | [Concepts](https://yjmaxpayne.github.io/Qaiji-IR/core-concepts/trace.html) | [Tutorial](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/trace.html) | [API](https://yjmaxpayne.github.io/Qaiji-IR/api/trace.html) |

- **L0 Sampled waveforms** (`qaiji.core.waveform`): records real-valued DAC channels, segment
  samples, and transforms. `sample_play` gives reference samples for one static `Play`. It rejects
  a `Play` on a tracked frame and a `Play` with a dynamic parameter. `ChannelLayout` records
  channels and ports, `load_wire` reads slices that follow a layout, and `load_replay` reads a
  replay manifest.
- **L1 Pulses** (`qaiji.core.pulse`): records ports, frames, and absolute-time instructions (`Play`,
  `ShiftPhase`, `Acquire`). `check_pulse_program` checks that an L1 program agrees with the L2
  schedule it comes from. An optional classical section (`ClassicalSection`) declares classical
  variables and records `ReadFproc` and `Assign` in time order. `check_field_widths` checks that a
  variable width fits the target pulse field. L1 and L0 have strict codecs and content identities
  and use only the standard library.
- **L2 Native schedules** (`qaiji.core.native`, `qaiji.core.program_native`): CZ-basis expansion
  and deterministic scheduling under explicit timing and resource configuration, strict JSON
  round trips, and independent source, rule, matrix, and timing validation. `qubic_mapping`
  produces neutral operation records, and the program bridge associates measurement histories and
  final-bit references with L5 invocations. Python-built RX90, RX180, ISWAP, and SQISWAP gates take
  part in native scheduling; the OpenQASM codec does not support these four gates.
- **L3 Hybrid control** (`qaiji.core.program`, `qaiji.codec.graph`):
  `ControlFlowGraph` keeps blocks, labeled edges, and regions. It supports nested conditions,
  loops without a fixed number of rounds, and regions with more than one entry. `parse_graph`
  reads a subset of OpenQASM 3, `load_graph` reads `qaiji.cfg/1` documents, and errors raise
  `GraphError`. `ExternCall` records a call of an external function, and `FunctionSpec` declares
  its number, version, result type, and latency bound. `observe` executes a graph on given
  measurement results. It does not compute quantum states.
- **L4 Operation semantics** (`qaiji.core.semantics`): classifies every operation into a morphism category,
  extracts measurement and conditional data flow, produces a structural-identity `sha256` content
  hash, and runs an R1–R4 verdict engine that decides whether position-wise correspondence, a
  CNOT/CX alias collapse, or folding a whole-turn rotation preserves operator semantics (`EXACT`
  or `UP_TO_PHASE`). With a region, it can also decide `UP_TO_LOCAL`. The layer does not depend on the OpenQASM parser.
- **L5 Programs** (`qaiji.core.program`): ordered quantum invocations, experiment metadata, result
  outputs, and strict JSON round trips. `compute_kernel_ref` derives kernel references with a fixed
  L4 recipe; `validate_program` authenticates circuits in the supplied table, checks measurement
  writes for output registers, and reports all problems together. `ProgramIRV1`
  (`qaiji.program.v1`) also keeps a control tree of calls and conditions.
- **P Dynamics** (`qaiji.core.physical`): immutable problems, requests, and
  results; strict exchange with explicit array attachments; content identities for physical fields
  and execution policy; tiered checks for structure, capabilities, numerical conditions, and resource
  budgets. The P layer uses only the standard library and does not execute time evolution.
- **T Traces and certificates** (`qaiji.core.trace`): value types and strict codecs
  for trace logs, preservation certificates, and tolerance tables. `check_certificate`
  recomputes each claim of a certificate independently. `verify_declared_limits` checks that the
  declared limits of a certificate agree with the cited logs. `dump_integer_sequence` encodes
  integer-sequence observations. `load_trace_log_v2` and `load_certificate_v2` read
  `qaiji.trace/2` logs and 2.0 certificates. The earlier entries still read the earlier formats.
  The package does not produce traces.

**Scope**: the package does not execute shots or time evolution, provide a feedback runtime,
emit ISA, materialize a whole L1 program as waveforms, or claim physical fidelity. Calibration and device-model references are
passed through. The trace (T) layer provides trace and certificate contracts with checks. It does not collect
traces from other layers.
The P layer provides exchange and checking contracts. Consumers implement solvers and hardware
adapters themselves.

## Installation

```bash
pip install qaiji-ir   # import name: qaiji
# unreleased changes on main: pip install "git+https://github.com/yjmaxpayne/Qaiji-IR.git"
```

Qaiji-IR supports Python 3.12–3.14. See the
[installation guide](https://yjmaxpayne.github.io/Qaiji-IR/getting-started/installation.html) for a development setup.

## Quick start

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

## Documentation

Build the Chinese documentation locally:

```bash
uv sync --group docs && uv run poe docs
```

The generated HTML is written to `doc/build/html/`. The online documentation is at
<https://yjmaxpayne.github.io/Qaiji-IR/>.

## Paper and citation

Related preprint: [arXiv:2609.29305](https://arxiv.org/abs/2609.29305) (Jun Ye, 2026).
The paper's integration evidence and this package's public API have separate scopes; for the scope
of the public API, see **Scope** above. If you use the software, cite the version-specific DOI in
[CITATION.cff](CITATION.cff). If you discuss the IR architecture, also cite the preprint.

## License

Apache-2.0
