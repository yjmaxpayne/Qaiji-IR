import QaijiProofs.Verdict

/-! FR-07。L4 至 L0 的检查全部通过时应当成立的命题。本文件只陈述该命题，不证明它。

命题有 3 条具名假设：`NativeSound`、`PulseRealizes`、`SamplingFaithful`。3 条假设都没有证明。
各层使用同一初态 `ψ`。`Lower` 的概率函数不含初态参数，所以命题不检查这项约定。 -/

namespace Qaiji
open Matrix

variable {Q A T C E S D : Type} [Fintype Q] [DecidableEq Q] [DecidableEq A] [DecidableEq T]
  [DecidableEq C] [DecidableEq E] [DecidableEq D] [Winding A]

/-- 初态为 `ψ` 时一条路径的概率。 -/
noncomputable def born (K : Op Q) (ψ : (Q → Bool) → ℂ) : ℝ := ∑ x, ‖(K *ᵥ ψ) x‖ ^ 2

/-- 下层的抽象：各层的程序、各层给测量结果序列的概率、各层检查所报告的关系。
三个概率函数须对应同一初态。 -/
structure Lower (Source Outcomes : Type) where
  L2 : Type
  L1 : Type
  L0 : Type
  native : L2 → Outcomes → ℝ
  pulse : L1 → Outcomes → ℝ
  wave : L0 → Outcomes → ℝ
  nativeChecked : Source → L2 → Prop   -- 对应 `validate_native_schedule`
  pulseChecked : L2 → L1 → Prop        -- 对应 `check_pulse_program`
  waveChecked : L1 → L0 → Prop         -- 对应 `check_waveform_events`

variable (low : Lower (Program Q A T C E D) (List Bool))

/-- 假设：原生调度通过检查时，每条路径的概率误差不超过 `ε`。本工程没有证明它。 -/
def NativeSound (ideal : Program Q A T C E D → List Bool → ℝ) (ε : ℝ) : Prop :=
  ∀ p n, low.nativeChecked p n → ∀ os, |ideal p os - low.native n os| ≤ ε
/-- 假设：每个脉冲实现对应的原生操作，概率误差不超过 `ε`。这是物理前提，没有检查能证明它。 -/
def PulseRealizes (ε : ℝ) : Prop :=
  ∀ n l, low.pulseChecked n l → ∀ os, |low.native n os - low.pulse l os| ≤ ε
/-- 假设：采样与量化保持脉冲，概率误差不超过 `ε`。本工程没有证明它。 -/
def SamplingFaithful (ε : ℝ) : Prop :=
  ∀ l w, low.waveChecked l w → ∀ os, |low.pulse l os - low.wave w os| ≤ ε

def CompositionStatement (sem : WindSem A) (cl : Classical' T C E S) (σ : S)
    (ψ : (Q → Bool) → ℂ) : Prop :=
  let ideal := fun (p : Program Q A T C E D) os => born (pathOp sem.ev cl p.nodes os σ) ψ
  ∀ e1 e2 e3 : ℝ, NativeSound low ideal e1 → PulseRealizes low e2 → SamplingFaithful low e3 →
    ∀ p q v n l w, verdict p q = some v → low.nativeChecked q n → low.pulseChecked n l →
      low.waveChecked l w → ∀ os, |ideal p os - low.wave w os| ≤ e1 + e2 + e3
end Qaiji
