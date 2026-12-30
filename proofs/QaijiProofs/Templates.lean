import QaijiProofs.Check
namespace Qaiji

/-- 清单中的每个模板都通过检查器。Lean 内核完成这项计算，不增加公理。 -/
theorem forms_ok : forms.all Form.ok = true := by decide +kernel

theorem forms_length : forms.length = 40 := by decide +kernel

/-- 展开模板的个数：U3 有 16 种形式，RX 与 RY 各有 4 种，其余每种门有 1 种。 -/
theorem forms_count (k : Kind) : (forms.filter fun f => f.kind = k).length
    = if k = .U3 then 16 else if k = .RX ∨ k = .RY then 4 else 1 := by
  cases k <;> decide +kernel

/-- 负控：RY 模板最后一个轴相位写成 0，正确值为 π。 -/
def badRY : Form :=
  ⟨.RY, [.generic 0], [.rx90 false 0, .rz false .p0, .rx90 false 0], 0⟩
theorem badRY_rejected : badRY.ok = false := by decide +kernel

theorem template_sound (ρ : Fin 3 → ℝ) (f : Form) (hf : f ∈ forms)
    (hc : ∀ c ∈ f.conds, c.holds ρ) :
    prodLoc ρ f.slots = Complex.exp ((f.phase.ev ρ : ℂ) * Complex.I) • srcLoc ρ f.kind :=
  f.ok_sound ρ (List.all_eq_true.mp forms_ok f hf) hc

/-! ### 分支覆盖全部实参数 -/

def lookup (k : Kind) (cs : List Cond) : Option Form :=
  forms.find? fun f => f.kind = k ∧ f.conds = cs

theorem lookup_spec {k : Kind} {cs : List Cond} (h : (lookup k cs).isSome = true) :
    ∃ f ∈ forms, f.kind = k ∧ f.conds = cs := by
  obtain ⟨f, hf⟩ := Option.isSome_iff_exists.mp h
  exact ⟨f, List.mem_of_find?_eq_some hf, by simpa using List.find?_some hf⟩

def turnConds (k : Fin 3) : List Cond := [.zero k, .eqPi k (1/2), .eqPi k (-1/2), .generic k]
def signConds (k : Fin 3) : List Cond := [.zero k, .nonzero k]

theorem turn_cover (ρ : Fin 3 → ℝ) (k : Fin 3) : ∃ c ∈ turnConds k, c.holds ρ := by
  by_cases h0 : ρ k = 0
  · exact ⟨.zero k, by simp [turnConds], h0⟩
  by_cases h1 : ρ k = (1/2 : ℚ) * Real.pi
  · exact ⟨.eqPi k (1/2), by simp [turnConds], h1⟩
  by_cases h2 : ρ k = (-1/2 : ℚ) * Real.pi
  · exact ⟨.eqPi k (-1/2), by simp [turnConds], h2⟩
  exact ⟨.generic k, by simp [turnConds], h0, h1, h2⟩

theorem sign_cover (ρ : Fin 3 → ℝ) (k : Fin 3) : ∃ c ∈ signConds k, c.holds ρ := by
  by_cases h0 : ρ k = 0
  · exact ⟨.zero k, by simp [signConds], h0⟩
  · exact ⟨.nonzero k, by simp [signConds], h0⟩

theorem fixed_forms : ∀ k ∈ Kind.all, k ∉ [Kind.RX, .RY, .U3] → (lookup k []).isSome = true := by
  decide +kernel
theorem turn_forms : ∀ k ∈ [Kind.RX, .RY], ∀ c ∈ turnConds 0, (lookup k [c]).isSome = true := by
  decide +kernel
theorem u3_forms : ∀ c ∈ turnConds 0, ∀ d ∈ signConds 2, ∀ e ∈ signConds 1,
    (lookup .U3 [c, d, e]).isSome = true := by decide +kernel

/-- 对每种门与全部实参数，清单中至少有一种形式适用。 -/
theorem forms_cover (k : Kind) (ρ : Fin 3 → ℝ) :
    ∃ f ∈ forms, f.kind = k ∧ ∀ c ∈ f.conds, c.holds ρ := by
  obtain ⟨c, hc, h0⟩ := turn_cover ρ 0
  obtain ⟨d, hd, h2⟩ := sign_cover ρ 2
  obtain ⟨e, he, h1⟩ := sign_cover ρ 1
  by_cases hk : k ∈ [Kind.RX, .RY, .U3]
  · by_cases hu : k = .U3
    · obtain ⟨f, hf, h, hs⟩ := lookup_spec (u3_forms c hc d hd e he)
      exact ⟨f, hf, h.trans hu.symm, by rw [hs]; simp [h0, h1, h2]⟩
    · obtain ⟨f, hf, h, hs⟩ := lookup_spec (turn_forms k (by simp_all) c hc)
      exact ⟨f, hf, h, by rw [hs]; simp [h0]⟩
  · obtain ⟨f, hf, h, hs⟩ := lookup_spec (fixed_forms k (by cases k <;> simp [Kind.all]) hk)
    exact ⟨f, hf, h, by rw [hs]; simp⟩

#print axioms forms_cover
#print axioms template_sound
end Qaiji
