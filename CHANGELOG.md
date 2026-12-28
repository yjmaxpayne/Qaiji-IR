# Changelog

All notable changes to this project are documented here. The format follows
[Conventional Commits](https://www.conventionalcommits.org/) and versions are derived from
git tags via `poetry-dynamic-versioning`.

## v0.9.1 (2026-12-29)

### Fix

- **semantics**: report EXACT only when the phase holds on every branch

## v0.9.0 (2026-12-27)

### Feat

- **core**: expose program, trace and waveform APIs
- **trace**: verify sample manifests and both evidence indexes
- **trace**: check emitted samples across return changes
- **trace**: verify emission links in both directions
- **trace**: read and write version 2 trace logs
- **trace**: encode and decode version 2 preservation certificates
- **trace**: validate version 2 preservation certificates
- **trace**: validate emission links and physical intervals
- **trace**: validate external returns and clock shifts per visit
- **trace**: separate compilation and execution identities
- **semantics**: distinguish missing measurements from window limits
- **core**: evaluate alternating measurement paths and phase updates
- **semantics**: follow fresh measurements through loop exits
- **semantics**: apply fixed-point call results to logical frames
- **semantics**: consume one result per external call
- **semantics**: evaluate counted loops and track measurement generations
- **semantics**: evaluate nested branches from measurement records
- **codec**: trace external calls and frame changes to source
- **codec**: trace bounded loops and conditional exits to source
- **codec**: preserve source links for empty branches and while loops
- **codec**: trace graph operations to OpenQASM source positions
- **program**: check source positions and L4 links before indexing
- **codec**: link graph operations to their source documents
- **codec**: check variable declarations in graph documents
- **codec**: link phase shifts to fixed-point call results
- **codec**: preserve branch edges for external call results
- **codec**: bind external calls to current measurements
- **codec**: preserve measurement-controlled loops in graphs
- **codec**: preserve bounded loops and conditional exits in graphs
- **codec**: preserve nested branches and bit assignments in graphs
- **codec**: parse bit measurements and conditional X gates into graphs
- **pulse**: apply external results to tracked frames and branches
- **pulse**: support variable phase shifts on tracked frames
- **pulse**: link external reads to scheduled calls
- **program**: share one external call result across cores
- **program**: check measurement arguments before external calls
- **program**: bind external calls to declared functions
- **program**: track fresh measurement results across loop visits
- **program**: reject stale and premature measurement reads
- **program**: trace control flow values along selected edges
- **program**: trace definitions across loop entries and back edges
- **program**: check definition dominance and edge argument types
- **waveform**: migrate legacy segments to real output slices
- **waveform**: verify replay evidence against an independent root
- **waveform**: check replay slices against independent manifests
- **waveform**: encode and decode canonical replay manifests
- **waveform**: decode QW01 records after checking slice bounds
- **waveform**: encode channel records as QW01 bytes
- **waveform**: bind channel layouts to declared port grids
- **waveform**: encode and validate standalone channel layouts
- **program**: validate graph terminators and return signatures
- **program**: validate region boundaries and graph reachability
- **program**: validate graph documents and nested table fields
- **program**: index graph sources separately from semantic identity
- **program**: derive control flow graph identities from canonical bytes
- **program**: round-trip control flow graphs with original edge IDs
- **program**: preserve multi-entry control flow across regions

### Fix

- **trace**: check execution plans and call types before comparing samples
- **semantics**: validate initial phases and report declared return types
- **codec**: account for entry values when binding graph calls
- **codec**: match loop counters by parameter position
- **codec**: trace loop counter inputs across blocks
- **codec**: report the source of version and loop count errors
- **codec**: distinguish loop counters from nested conditions
- **codec**: report source positions for external call errors
- **codec**: accept valid measurements across blocks
- **codec**: bind measurement slots at each external call
- **codec**: reject invalid operations before building graph payloads
- **waveform**: integrate slice offset diagnostics
- **waveform**: report the first incorrect byte after the last record
- **program**: evaluate bit equality on original branch edges
- **program**: track measurement sources across control flow joins
- **program**: reject invalid classical type declarations
- **program**: reject invalid operands during static analysis
- **waveform**: reject overlapping replay envelopes across slices
- **program**: preserve graph diagnostics for deeply nested values
- **program**: preserve diagnostics for oversized integer labels
- **program**: preserve deeply nested graph parameters
- **program**: distinguish graph references and typed operands
- **program**: preserve graph parameters across document round trips
- **program**: check graph entry regions and root exits

### Release notes

- Control-flow graphs are public in `qaiji.core.program`: `ControlFlowGraph`, `Region`, `Block`
  and `Edge`, with the `qaiji.cfg/1` document format. A graph can have nested conditions, loops
  without a fixed number of rounds and regions with more than one entry. `qaiji.codec.graph`
  reads a subset of OpenQASM 3 into a graph.
- `ExternCall` and `FunctionSpec` describe a call of an external function with a bit or a signed
  fixed-point result and a latency bound.
- `qaiji.core.semantics.interpreter` executes a graph on given measurement results. It does not
  compute quantum states.
- `ShiftPhase` takes `delta_var` for a phase that a result gives. `delta_rad` is now optional.
  Exactly one of them is necessary. The document format stays `qaiji.pulse/0.2`. Readers of
  0.8.3 and 0.8.4 refuse a document with `delta_var` and still read the others.
- `qaiji.core.waveform` has channel layouts (QL1), slices (QW01), replay manifests
  (`qaiji.replay/1`) and `migrate_segment` for segments of the earlier format.
- `qaiji.core.trace` has `qaiji.trace/2` logs, certificates 2.0, links between returns and
  emissions, and checks of `m8.evidence/1` manifests.
- `GraphError` is a `QaijiIRError` and a `ValueError`. The page of the graph diagnostics explains
  each code.
- No public name is removed. The entries of trace logs 1.0 and certificates 1.1 do not change.
  Readers of 0.8.3 and 0.8.4 refuse the new formats. They do not drop fields silently.

## v0.8.4 (2026-12-17)

### Docs

- correct statements that the classical fusion features changed

### Release notes

- This release changes documentation only. The code, the schemas and the public names do
  not change.
- The API pages now state that `qaiji.core` exports `FprocRegister`, and that
  `ClassicalAssignTemplate` comes only from `qaiji.core.loop`.
- The pulse page lists the classical section checks and their diagnostic codes:
  `FPROC_SOURCE`, `UNUSED_VAR` and `CONDITION_PHASE`.
- The READMEs name the L1 classical section, `check_field_widths` and
  `dump_integer_sequence`.

## v0.8.3 (2026-12-15)

### Fix

- **trace**: check emission and branch sequence comparisons from integer sequence documents

### Release notes

- The cross-layer comparisons `emission_cycles` and `branch_sequence` now take their
  evidence from `integer_sequence` documents. Before this release the checker recomputed
  their events as basis populations, so no certificate with non-zero cycles could pass.
- The checker recomputes the delta from the two side documents. `emission_cycles` is the
  largest absolute per-pulse difference. `branch_sequence` is the number of positions that
  differ plus the length difference.
- Two public names are new in `qaiji.core.trace`: `dump_integer_sequence` writes the
  document, and `sequence_delta` gives the delta. Issuers call the same `sequence_delta`.
- The certificate schema, the tolerance rules, `verify_declared_limits`, `branch_weights`
  and the population observations do not change. No public name is removed.

## v0.8.2 (2026-12-05)

### Feat

- **codec**: keep source origins through loop expansion

### Release notes

- `ParsedLoopedQasm3.expand()` returns the expanded program as a `ParsedQasm3` and the
  provenance of each operation. The origins align with the expanded operations. Each loop
  body operation keeps the source position of its body statement in every iteration.
- `ParsedLoopedQasm3` has a new `origins` field. It does not take part in equality.
- A program without loops gives the same circuit and origins as `parse_qasm3`.
- This release adds or removes no public name. Existing results of `parse_qasm3`,
  `parse_looped_qasm3(...).circuit` and `LoopedCircuit.expand()` do not change.

## v0.8.1 (2026-12-03)

This release changes only the documentation and the citation metadata. The code, the
dependencies and the lock file are the same as in 0.8.0.

### Docs

- calibrate documentation against current code

### Release notes

- The README files and the concept pages describe the T layer as implemented. The T layer
  provides trace and certificate contracts with checks. It does not collect traces from other
  layers.
- The README files and the L3 pages describe the classical features of 0.8.0: bit expressions,
  one-bit variables, bit assignments, and bounded loops in `parse_looped_qasm3`.
- The API pages describe certificate schema 1.1, `qaiji.pulse/0.2`, `qaiji.looped_circuit/0.2`
  and `ProgramIRV1` (`qaiji.program.v1`).
- New pages: the API page of `qaiji.core.classical_expr` and the concept page of the T layer.
- The core API page lists `ClassicalVar`, `ClassicalAssign` and `FprocRegister`. These names
  are exported only from `qaiji.core`.

## v0.8.0 (2026-12-02)

### Feat

- **trace**: bind declared limits to referenced evidence
- **trace**: add certificate schema 1.1 with declared limits
- **codec**: accept and write bit expressions
- **pulse**: compare classical records with the schedule
- **native**: lower predicates and classical assignments
- **semantics**: encode classical features in the summary under v1
- **native**: add the tracked conditional-frame lowering
- **native**: certify schedules with tracked conditional frames
- **core**: rename loop-local classical variables per iteration
- **native**: carry predicates in L2 under qaiji.native_schedule.v1
- **core**: add classical variables, assignments and predicates to L3
- **pulse**: check classical field widths against a target
- **pulse**: encode and decode qaiji.pulse/0.2
- **pulse**: add the L1 classical section and dynamic parameters
- **pulse**: choose the L1 schema literal by feature
- **semantics**: rename the FPROC condition model and add FprocRegister
- **core**: add range analysis and capability queries
- **core**: add classical expressions with a reference evaluator

### Fix

- **codec**: reject equality on bit variables in loop bodies
- **codec**: resolve names in bit expressions by source scope
- **semantics**: link variable reads to the latest assignment
- **pulse**: check the source index of classical records
- **pulse**: keep conditional shifts out of the static frame phase
- **classical**: reject bad variables and unwritable declarations
- **native**: reject schedules that cannot be decoded
- **classical**: validate constants, loop scopes and encodings
- **core**: reject classical features in consumers that ignore them
- **semantics**: handle classical features in preservation
- **pulse**: check the condition phase only on untracked frames
- **pulse**: reject a non-modular phase field description
- **pulse**: type-check classical assignments and bit bindings
- **pulse**: bound classical constants to the interchange integer range
- **pulse**: order classical ops by time and share one visibility rule
- **pulse**: drop the register initial-value assumption from range proofs

### BREAKING CHANGE

- **semantics**: `ConditionModel.FPROC_PLACEHOLDER` is removed. Use
  `ConditionModel.FPROC_REGISTER` (value `"FPROC_REGISTER"`). `qaiji.core.FprocRegister` describes
  the source of the condition value.
- **trace**: `Assumptions` has two new required fields: `measurement_source` (`"adc"`,
  `"injected"` or `"none"`) and `readout_model` (`"static_photon_number"`). Neither has a
  default.
- **trace**: `PreservationCertificate` has a new required field `declared_limits`. It comes before
  `schema`, so positional construction from 0.7.0 fails. The values are sorted, unique names from
  `readout_chain_bypassed`, `readout_resonator_static` and `sync_controller_harness`.
- **trace**: `CERTIFICATE_SCHEMA` is now `qaiji.t.preservation_certificate/1.1`. New certificates
  use 1.1. The decoder still reads 1.0 documents. A 0.7.0 reader rejects a 1.1 document.
- **trace**: A certificate with `measurement_source="injected"` must declare
  `readout_chain_bypassed`. A certificate with `readout_model="static_photon_number"` must declare
  `readout_resonator_static`. Otherwise construction raises `TraceInputError`.
- **trace**: The decoder rejection for an unknown schema now lists all accepted schemas:
  `unknown schema X; expected 'A' or 'B'`.

### Release notes

- **trace**: `verify_declared_limits(certificate, logs, *, injected_kinds, harness_sync)`
  checks the declared limits against the trace logs that the certificate references.
- **pulse**: A program with a classical section or a dynamic parameter uses `qaiji.pulse/0.2`. A
  program without them still uses `qaiji.pulse/0.1`.
- **pulse**: `sample_play` rejects a `Play` with `dynamic` or on a tracked frame
  (`RUNTIME_VALUE`), because its waveform depends on a run-time value.

## v0.7.0 (2026-11-24)

### Feat

- **semantics**: decide local equivalence inside a region
- **semantics**: add structural regions and looped annotations
- **core**: reject looped circuits at circuit consumers
- **codec**: accept counter while loops and write looped circuits back
- **codec**: parse bounded for loops and const ints
- **core**: serialise looped circuits to canonical JSON
- **core**: add bounded-loop container and expansion

### Fix

- **semantics**: nest local-equivalence tolerances and cover multi-instance regions
- **semantics**: list regions by structure and keep headers in the parent region
- **codec**: reserve loop names and validate looped write-back
- **core**: validate looped-circuit documents and iteration bounds

### Release notes

- **core**: The new `LoopedCircuit` container keeps bounded loops. It is separate from
  `Circuit`, and `Circuit` does not change.
- **core**: A `BoundedLoop` runs over the inclusive integer range `[start:stop]`. A range with
  `stop < start` has zero iterations.
- **core**: A loop body holds `GateTemplate`, `MeasureTemplate` and `ConditionalTemplate`
  nodes. A qubit or bit index in a template can be the loop variable `LoopIndex`.
- **core**: A loop has at most `MAX_LOOP_ITERATIONS` (1024) iterations. The constant is in
  `qaiji.core.loop`. A longer `BoundedLoop` raises `LoopedCircuitError`.
- **core**: `LoopedCircuit.expand()` returns an `ExpandedCircuit`. It holds the flat `Circuit`
  and one `OperationProvenance` for each operation, with the region path and the iteration.
- **core**: Expansion renames a register that the loop body declares to `<name>__k` for
  iteration `k`.
- **core**: `LoopedCircuit.gates` always raises `LoopNotExpandedError`. Call `expand()` first.
- **core**: `LoopedCircuit.to_json()` and `LoopedCircuit.from_json()` write and read canonical
  JSON with the schema `qaiji.looped_circuit/0.1`. The JSON keeps the source span. Equality
  ignores the span.
- **codec**: The new `parse_looped_qasm3` parses bounded `for` loops, counter `while` loops and
  `const int` bounds. It returns a `ParsedLoopedQasm3` with the circuit and the declared version.
- **codec**: `from_qasm3` and `parse_qasm3` still reject loops.
- **codec**: `to_qasm3` also accepts a `LoopedCircuit` and writes each loop as a `for`
  statement. It raises `LoopedCircuitError` when `parse_looped_qasm3` would reject the text.
- **codec**: For a `Circuit` without loops, `to_qasm3` writes the same bytes as before.
- **core**: `check_invariants` raises `LoopNotExpandedError` when the L5 called kernel, the L4
  circuit or the L2 circuit is an unexpanded `LoopedCircuit`.
- **semantics**: The new `Region`, `regions_of` and `annotate_looped` describe structural
  regions. A region is a loop body or a conditional body, with an id such as `loop:0/if:3`.
- **semantics**: `annotate_looped` sets the new field `SemanticAnnotation.region_id`. The
  semantic summary does not include this field.
- **semantics**: For a circuit without loops, the semantic-summary hash does not change.
- **semantics**: `check_preservation(..., region=...)` with `requested_level=UP_TO_LOCAL`
  decides one region. It reports `EXACT`, `UP_TO_PHASE` or `UP_TO_LOCAL`, or returns
  `failed` or `unsupported`.
- **semantics**: The region verdict returns `unsupported` when the circuits differ outside the
  region. It also returns `unsupported` above 6 qubits per instance or 256 gates in total.
- **semantics**: An `UP_TO_LOCAL` request without `region` returns `unsupported`. A `region`
  with `EXACT` or `UP_TO_PHASE` also returns `unsupported`.
- **semantics**: An `ENTANGLEMENT` request still raises `UnsupportedEquivLevelError`.
- **semantics**: Without `region`, `check_preservation` raises `LoopNotExpandedError` when one
  side is a `LoopedCircuit`.
- **trace**: Preservation certificates still accept only `EXACT` and `UP_TO_PHASE`.
  `UP_TO_LOCAL` is not a certificate level.
- **native**: `NativeInputError` now inherits from `QaijiIRError` and `ValueError`.
- The package root `qaiji` exports 11 new names: the nine loop types, `LoopNotExpandedError`
  and `LoopedCircuitError`.

### Compatibility

- `check_preservation` has a new keyword-only argument `region`, default `None`. Calls without
  `region` that request `EXACT` or `UP_TO_PHASE` keep the 0.6.1 pipeline.
- `SemanticAnnotation.region_id` is the last field and defaults to `None`. Positional
  construction does not change.
- `except QaijiIRError` now also catches `NativeInputError`. `except ValueError` still catches
  it.
- In 0.6.1, an `UP_TO_LOCAL` request raised `UnsupportedEquivLevelError`. In 0.7.0 it returns
  `unsupported`. With a `region`, it returns a region verdict.
- The runtime dependencies do not change.

## v0.6.1 (2026-11-23)

### Fix

- **trace**: check log conflicts, tolerance rule and same-layer coverage

### Release notes

- **trace**: `check_certificate` reports `TRACE_LOG_CONFLICT` when two trace logs with the
  same `source.digest` have different bytes. Byte-identical copies of a log stay accepted.
- **trace**: `check_certificate` reports `TOLERANCE_SOURCE_MISMATCH` when the certificate's
  `tolerance_source.rule` differs from the `rule` of the tolerance table.
- **trace**: `check_certificate` reports `SAME_LAYER_TOLERANCE_PRESENT` when a same-layer
  comparison states a tolerance. A tolerance of `0.0` also counts.
- **trace**: `check_certificate` reports `COMPARISON_SET_MISMATCH` when the certificate has
  no same-layer comparison. The checker groups the given trace logs by
  `(layer, program_ref)` and counts each copy that the caller passes. Each group with two or
  more logs needs one same-layer comparison that cites every digest of the group. Otherwise
  the checker reports `EVIDENCE_INCOMPLETE`. The two rules apply independently.
- The two new failure codes come after the 16 released codes in the fixed order. The
  position of each released code does not change. A certificate that 0.6.0 accepted can
  fail these new checks.

## v0.6.0 (2026-11-16)

### Feat

- **core**: `Conditional` has an optional `bit_index` field. `if (c[k] == v)` on a multi-bit
  register now lowers to a bit-level condition and exports back as `c[k] == v`. A one-bit
  register keeps `bit_index=None`, so existing summary hashes, native JSON and qasm3 text
  do not change.
- **native**: `ConditionRegion` has an optional `bit_index` field with the same rules. A
  bit-level region reads one measurement event and keeps `width` equal to the register size.
  The scheduler and the layout and timing checks read `bit_index`. Native JSON writes
  `bit_index` only when it is set, so existing native JSON does not change.
- **trace**: New `qaiji.core.trace` package (T layer). It has value types for trace logs,
  preservation certificates and tolerance tables, a canonical JSON codec for the three
  documents, and `check_certificate`. The checker recomputes each statement of a certificate
  from the cited trace logs, the ideal key, the frozen tolerance file and the result
  documents. It returns failure codes without duplicates in a fixed order.
- **native**: `equiv_level_of_native(report)` returns the symbolic level that a native
  validation report supports: `None` for an invalid report, `EXACT` when every group phase
  is 0 or `None`, else `UP_TO_PHASE`.

### Fix

- The codec requires openqasm3 1.0.2 or later and parses with `ignore_version=True`.
  Qaiji still checks the header after parsing, so OPENQASM 2.0 sources stay accepted.
- A defcal measurement call such as `c[0] = measure_iq q[0];` now raises
  `Qasm3UnsupportedConstructError` for `measure`, not a bare `AttributeError`.

### Dependencies

- The lower bound of `openqasm3[parser]` rises from 1.0.1 to 1.0.2. The upper bound stays
  below 2.0.0. See Fix for the codec change that goes with this bound.

## v0.5.0 (2026-11-08)

### BREAKING CHANGE

- waveform 0.2 replaces segment condition with branch histories.

### Feat

- **core**: complete invariant conformance and physical budgets
- **pulse**: add two-body ports and independent resource maps
- **core**: add contextual invariants and waveform branch trees

### Migration and version policy

This release contains a breaking change. Under the SemVer 0.x policy, it uses a minor version increment.
The L0 `Segment` constructor replaces `condition` with ordered `branch` histories.
`qaiji.waveform/0.2` replaces waveform 0.1 exchange. The waveform checker rejects old bytes with `SCHEMA`.
Re-export old waveforms with the new producer. Changing only the schema string is insufficient.
L1 stays at `qaiji.pulse/0.1`. L1 retains its existing fields, canonical bytes, and identities.
Program v0 remains supported. Conditional programs use `qaiji.program.v1`.
The native bridge rejects conditional v1 programs.
Default physical budgets increase to dimension 128, rational operations 8388608, and wire bytes 67108864.

### Citation metadata

`CITATION.cff` records version 0.5.0 and the release date.
It also records the existing version-specific DOI for v0.4.1: `10.5281/zenodo.23920162`.
Zenodo record 23920162 identifies this DOI.

## [0.4.1] - 2026-11-03

This release changes only the documentation, one docstring and the citation metadata. The
behavior, the dependencies and the lock file are the same as in 0.4.0.

### Documentation

- Remove the statements that L1 and L0 have no public interface or no source. The start page,
  the code map and the contributing page now list the L1 pulse and L0 waveform layers. The start
  page states that the package does not lower L2 to L1 and does not materialize a whole L1
  program as L0 waveforms.
- The exception page lists `PulseContractError` and `WaveformContractError`.
- The layer relations page lists every check that `check_pulse_program` runs. It states that
  `WaveformIR` checks only the sha256 format of `source_pulse_ref` and does not compare it with
  a `pulse_program_id`.
- The L1 and L0 API pages give the full dependencies of each package and the `sha256:` prefix of
  the identities.
- Fix the sample time in the waveform page and in the `sample_play` docstring:
  `t_k = start_ns + k·1e9 / f_s` in ns.
- The scope statements say "measurement sampling (shots)", because L0 samples waveforms.

### Changed

- `CITATION.cff` lists the version-specific DOIs of v0.3.1 and v0.4.0.

## [0.4.0] - 2026-11-03

### Added

- The L1 pulse layer `qaiji.core.pulse`. It has immutable `Port`, `Frame`, `Envelope`, `Play`,
  `ShiftPhase` and `Acquire` records and a `PulseProgramIR` record that checks its invariants at
  construction. `frame_phase` and `carrier_phase` give the phases of a `Play`. `phases_equal`
  compares two phases modulo 2π. A strict codec gives canonical bytes and the `pulse_program_id`
  identity. `check_pulse_program` checks that a program agrees with the L2 schedule it comes from.
- The L0 sampled-waveform layer `qaiji.core.waveform`. It has immutable `Channel`, `Segment`,
  `TransformRecord` and `WaveformIR` records and checks the L0 rules at construction.
  `sample_envelope` samples an L1 envelope at the interval midpoints. `sample_play` mixes one
  `Play` with its frame carrier into real-valued lab-frame samples. A strict codec gives canonical
  bytes, the `waveform_id` identity and a SHA-256 digest of the samples of each channel.
- Both packages use only the standard library. The package root and `qaiji.core` do not export
  them. The required-only wheel gate now imports each of their modules and `qaiji.core._codec`
  in a fresh process that blocks numpy.
- API pages for the two layers. The core-concepts pages for L1 and L0 give their records, rules
  and boundaries.

### Changed

- **Breaking:** the native rule set is now v1. `NATIVE_RULESET_VERSION` is `qaiji.cz_basis.v1`
  and every `rule_id` starts with `cz.v1.`. `NativeScheduleIR` rejects schedules with the v0 rule
  set version, so 0.4.0 cannot read an L2 JSON document from 0.3.x. Lower the circuit again with
  `lower_to_native`.
- **Breaking:** the L2 identity changes for every program. Each L2 JSON document contains the rule
  set version, so a digest of `NativeScheduleIR.to_json()` changes even when the operations do not
  change. The operations change only for programs that use one of the templates below.
- RX, RY and U3 use short templates when the angle is bitwise ±0.0 or ±π/2. U3 omits the RZ slots
  that have a bitwise zero angle. `sx` and `sxdg` lower to one RX90. `sdg`, `tdg`, `p` and `u1`
  lower to RZ only.
- Conditional bodies have no frame changes. RZ and Z slots move into the phases of later RX90
  slots. Each qubit with a nonzero net frame F gets RX90(π), RX90(π), RX90(w), RX90(w), with
  w = remainder(F/2, 2π). The group phase of a conditional Z is −π/2.
- The encoding primitives and the strict JSON parser are in the private module
  `qaiji.core._codec`. It adds `parse_json`, `json_pointer` and `CodecFault`. The module is
  private: it is not in the `__all__` of `qaiji` or `qaiji.core`. The P-layer codec calls the
  primitives, and its canonical bytes do not change.

### Fixed

- L1 text fields reject strings with lone surrogates. The error is a `PulseContractError` with
  code `UNICODE`, as in L0. Before, such a record could be built, and canonical serialization
  then raised a raw `UnicodeEncodeError`.

## [0.3.1] - 2026-10-30

This release changes only the documentation. The code, the dependencies and the lock file are
the same as in 0.3.0.

### Documentation

- Restructure the documentation. The conventions and native-schedule pages move under
  `core-concepts/`. The core-concepts section now has a page for each layer (L0 to L5 and P),
  an architecture page, a layer relations page and an IR family topology figure. A code map is
  added for contributors.
- Update the index, getting-started, API and development pages to the new structure. The start
  page and the README feature lists give the circuit front end first, then the layers from L2
  up to L5.
- Revise the wording of `README.md`, `README_EN.md` and `doc/`: use one term for each concept
  and remove ambiguous phrases.

## [0.3.0] - 2026-10-29

### Added

- P schema 1.1. `Problem.rotation_freqs` gives the rotation frequency of each site in rad/ns,
  in `tensor_order`; it must be empty when `frame="lab"` and must cover all sites when
  `frame="rotating"`. Capability and requirement profiles carry `approximations`. A request
  matches a profile only when the frames are equal and the requested approximations are a
  subset of the allowed ones.
- The `qaiji.p.bath` extension, version `1.0`, with a public schema: coupling operator,
  spectral density (`drude_lorentz`, `one_over_f`, `tabulated`), temperature and a required
  PSD convention. A consumer must declare `("qaiji.p.bath", "1.0")` in `required_extensions`.
- `request_id`, `problem_id`, `canonical_request_bytes`, `canonical_problem_bytes` and
  `extract_requirements` accept a keyword-only `budget`. A consumer that raises the check
  budget for a large request or problem can identify it and extract its requirements. The
  budget limits resources only; it does not change the identity, the bytes or the requirements.
- The physical guide states the rotating-frame state convention:
  `psi_r(t) = U_r(t) psi(t)` with `U_r(t) = exp(+i sum_k w_k n_k t)` on the absolute problem
  time axis. Rotating-frame and bath requests are certified to the `structure` level only.

### Changed

- **Breaking:** all five P document kinds (problem, request, result, requirements,
  capabilities) use schema version `/1.1`. This release reads and writes only `/1.1`; it
  rejects `/1.0` documents, and 0.2.0 readers reject `/1.1` documents.
- The documentation site is rebuilt on `main` after a release is published.
- `CITATION.cff` lists the version-specific DOI of v0.2.0.

### Security

- Development dependencies are relocked: certifi 2026.10.23, virtualenv 21.15.1, packaging
  26.3 (required by virtualenv 21.15.1) and filelock 4.2.4. The package's runtime dependencies
  do not change.

## [0.2.0] - 2026-10-23

### Added

- P 层公开不可变记录、严格交换、内容身份与分级检查。
  新增标准库可执行教程和 API 文档。
  最小 wheel 验收检查必需依赖、安装路径与逐模块导入。
  CI 在独立环境执行该入口。

- Link the arXiv preprint (2609.29305) from both READMEs, the documentation homepage,
  package URLs, and citation metadata. Keep the software DOI as the default code citation.

- A `Publish to PyPI` workflow builds a release tag and uploads its wheel and sdist to PyPI
  through Trusted Publishing with attestations. It runs when a GitHub Release is published
  (provided the tagged commit already contains the workflow), and on manual dispatch for an
  existing tag. Before uploading it requires a `vX.Y.Z` tag on a commit reachable from `main`,
  passing metadata checks, a wheel whose installed `qaiji.__version__` equals the tag, and, when the
  Release already has package files or a `SHA256SUMS` asset, a byte-for-byte match with them; if any
  check fails, nothing is uploaded. Releases marked as pre-releases are not published. On a Release,
  the files and their `SHA256SUMS` are then attached to it.

### Changed

- Building or installing the package from a git checkout now requires a reachable tag matching the
  release pattern (`vX.Y.Z`) and full history: the build backend runs in strict mode and only reads the tag
  nearest to `HEAD`. Each case, before → after:
  - no tag reachable from `HEAD`: built as `0.0.0.postN.dev0+<commit>` → fails with
    `No tags available and fallbacks disabled by strict mode`;
  - only non-matching tags reachable: built as `0.0.0.postN.dev0+<commit>` → fails with
    `The pattern did not match the latest tag '<tag>'`;
  - a non-matching tag nearer to `HEAD` than a matching one: built as a `.postN` version of the
    older matching tag → fails with the same message;
  - shallow clone whose history contains the matching tag: built with the correct version and
    a warning → fails with `This is a shallow repository, so Dunamai may not produce the
    correct version.`;
  - shallow clone whose history does not contain a tag: built as `0.0.0.postN.dev0+<commit>` →
    fails with the same message.

  Unchanged: a matching tag on `HEAD` gives `X.Y.Z`, one `N` commits behind gives
  `X.Y.Z.postN.dev0+<commit>`, and sdists carry a fixed version and build without git.
  A new CI job re-checks the git-checkout cases above on pushes to `main` and on pull requests.

## [0.1.0] - 2026-10-02

### Feat

- Add `qaiji.codec.parse_qasm3`: one parse returns the circuit together with a source-origin
  table aligned one-to-one with `circuit.gates`, including conditional bodies. `from_qasm3`
  keeps its signature and accepts and rejects exactly the same sources (L7-01).
- Add `qaiji.codec.ParsedQasm3`, a frozen, unhashable record of `circuit`, `origins` and
  `declared_version` (header text, `None` when absent); its equality compares circuit and
  origins (L7-02).
- Add `qaiji.codec.OperationOrigin`, a frozen per-operation record: statement index, raw
  spelling, 1-based inclusive line/column span in code points, broadcast and expansion
  indices, and conditional body origins. Circuit equality, summaries, canonical form and
  `to_qasm3` never read it (L7-03).
- Ship an empty PEP 561 `py.typed` marker inside the package and every built wheel, so type
  checkers use qaiji's annotations (L7-06).

- Accept headerless OpenQASM input while retaining explicit version validation (L6-01).
- Expand 19 additional gate names into existing serializable gates, with documented
  equivalence levels and the official OQ2 interpretation of `cu3` (L6-02).
- Broadcast register-level gate operands in index order; all register operands must have
  equal width, including width-one registers (L6-03).
- Broadcast measurements between equal-width sources and targets; mixed register/indexed
  forms require the register side to have width one (L6-04).
- Flatten multiple quantum registers in declaration order (L6-05).
- Accept indexed equality conditions on one-bit classical registers for values 0 and 1;
  indexed conditions on multi-bit registers remain unsupported (L6-06).

- Add `qaiji.core.native`: explicit timing/resource configuration, CZ-basis lowering,
  deterministic native schedules, strict `qaiji.native_schedule.v0` JSON, independent
  source/rule/matrix/timing validation, and neutral `qubic_mapping` projections.
- Add `qaiji.core.program_native`: authenticate each L5 invocation and associate
  measurement histories and final-bit references with declared outputs. These records
  do not execute shots, emit hardware instructions/waveforms, or establish physical fidelity.
- Document native and bridge APIs, supported domains and integer budgets, with an
  executable synthetic-configuration JSON → validation → projection → bridge tutorial.

- Add `qaiji.core.program`: frozen L5 program records, strict JSON round trips, a fixed
  L4 kernel-reference recipe, and ordered validation of referenced circuits and output
  measurement coverage through `validate_program` and `ProgramValidationError`.
- Deliver the slice-A typed front-end model, classical core, bidirectional OpenQASM 3 codec,
  conventions self-check, golden round-trip contract, and
  `IR_SCHEMA_VERSION = "qaiji.ir.v0"` schema marker.
- Add the `qaiji.core.semantics` L4 semantic authority layer: operation classification
  (`MorphismType`/`EquivLevel`/`CartanRole`/`ConditionModel`, `classify_operation`,
  `annotate_circuit`), data-flow reads (`MeasurementHandle`, `ClassicalEdge`,
  `build_dataflow_summary`), a canonical structural-identity hash (`build_semantic_summary`,
  `canonical_summary_hash`, `SUMMARY_SCHEMA_VERSION = "qaiji.semantic_summary.v0"`), an
  R1-R4 preservation-verdict pipeline (`PreservationSummary`, `check_preservation`,
  `UnsupportedEquivLevelError`), and a frozen handshake handle (`SemanticIRHandle`,
  `HandleStatus`, `freeze_summary`, `schema_version = "qaiji.semantic_ir_handle.v0"`).
  `Circuit.canonicalize()` performs the circuit-level structural normalization the
  preservation pipeline judges against. The layer is a codec/OpenQASM/numpy-free leaf,
  enforced by a double-gated import-purity test.

### Fix

- A decimal integer literal longer than the interpreter's integer string conversion limit
  now raises `Qasm3ParseError` (`source at 1:1:` plus the interpreter's message, original
  `ValueError` as the cause) instead of a bare `ValueError`. Only the `openqasm3.parse` step
  is wrapped (L7-04).
- An integer gate parameter outside the float range now evaluates to infinity and raises
  `Qasm3UnsupportedConstructError` (`Gate parameters must be finite`) instead of a bare
  `OverflowError`, whether written alone, negated, parenthesised or inside an expression that
  stays infinite. Each of the following also used to raise that bare `OverflowError`: `1/N`
  and `pi/N` now underflow to `0.0` and are accepted; `1/(1/N)` raises `Qasm3ParseError`
  (`division by zero`); `N-N` and `N/N` are not finite and raise the error above; `N**2` and
  `N%2` raise `Qasm3UnsupportedConstructError` (`unsupported binary expression`), as they
  already did for small operands (L7-05).
- Hexadecimal, binary and octal literals no longer bypass the conversion limit. Every integer
  literal that is read (register widths, indices, condition values, parameters) and the
  running total qubit count must be convertible to decimal; otherwise `Qasm3ParseError`
  reports `<construct> at L:C:` plus the interpreter's message, with the original cause.
  Per case: an oversized qubit index was a bare `ValueError`; an oversized gate parameter
  was a bare `OverflowError`; an oversized classical bit index or bit condition value was
  `Qasm3UnsupportedConstructError` at the statement and is now `Qasm3ParseError` at the
  literal; an oversized register width (reported at `[`),
  whole-register condition value or total qubit count (reported at the crossing
  declaration) was accepted and then broke `to_qasm3`. Values within the limit keep their
  previous outcome; the total number of classical bits is not limited (L7-08).
- Reject quantum/classical register name collisions in either declaration order (L6-07).
- Wrap recursion overflow during parsing or evaluation in `Qasm3ParseError`, reporting
  `expression nesting exceeds parser limit` (L6-08).
- Reject empty, whitespace-only and comment-only input as having no qubit declaration;
  wrap other parser-call `AttributeError` failures in `Qasm3ParseError` (L6-09).
- Choose the first output quantum register name from `q`, `q0`, `q1`, … not occupied by
  a classical register, preserving the existing output when `q` is available (L6-10).

### Changed

- Rotation folding in `Gate.canonicalize()` now decides "is this a whole turn?" through the
  shared `_tau_multiple_exponent` predicate applied to the angle as authored, instead of a
  tolerance test on `theta % tau`. Angles at large whole turns (measured from `1e6 * tau`)
  previously survived as rotations because the modulo residual exceeded the tolerance; they
  now fold to `I`, which is the physically correct reading. Normalization of surviving
  rotations is unchanged.
- Pytest `addopts` now includes `-rfEs`, so skip reasons are listed next to failures in the
  short summary (the live cross-repo re-check reports why it was skipped).

### Tests

- Add cross-repo falsification of the basis conventions: ten frozen source facts from the
  optics adapter's domain layer are judged by criteria R0-R4 through an eval-free AST
  evaluator. "Falsification passed" is the expected outcome, not a no-op.
- K-1: flipping `OPTICS_INDEX_TO_PHYSICAL` and `QASM3_TO_OPTICS_BIT` together still passes
  `self_check()`; the cross-repo criteria now catch this consistent silent flip.
- The snapshot expires: once any fact is more than 180 days old the suite fails without any
  code change. The failure message lists the stale facts and the inline refresh steps.

### Contract

- Any change that breaks the golden OpenQASM round trip must bump `IR_SCHEMA_VERSION` and be
  recorded in this changelog.
- Any change to the semantic-summary hash input domain, its 14-key stable-key set, or a
  `qaiji.core.semantics.types` literal that flows into a summary key must bump
  `SUMMARY_SCHEMA_VERSION` and be recorded here.

### Docs

- Each convention constant's docstring now states its falsification status (cross-repo
  falsified / reference frame / derived), linked to the snapshot facts by rules L1-L5.
- Add a locally reproducible Chinese Sphinx documentation site and align the bilingual README
  quick start with the delivered Slice A API.
- Docstrings in five modules state their facts without milestone codes or status wording;
  code with bare strings stripped is unchanged (L7-07).
- Document the codec metadata API (`parse_qasm3`, `ParsedQasm3`, `OperationOrigin`) with an
  executable example, the integer-limit failures and their messages in the codec reference
  and troubleshooting pages, and the shipped `py.typed` marker.
