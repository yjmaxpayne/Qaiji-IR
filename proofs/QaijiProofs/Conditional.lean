import QaijiProofs.Rewrite

/-! FR-03 用于条件体中整门的推论，以及轴相位的周期。 -/

namespace Qaiji
open Complex Matrix

/-- RX90 的轴相位以 2π 为周期，所以可以按模 2π 比较轴相位。RZ 的角度没有这个周期，见
`rotation_shift`。 -/
theorem rx90_period (φ : ℝ) (k : ℤ) : rx90R (φ + 2 * Real.pi * k) = rx90R φ := by
  have h : ∀ n : ℤ, exp (((2 * Real.pi * n : ℝ) : ℂ) * I) = 1 := fun n => by
    rw [show ((2 * Real.pi * n : ℝ) : ℂ) * I = n * (2 * Real.pi * I) by push_cast; ring]
    exact exp_int_mul_two_pi_mul_I n
  ext i j; simp only [rx90R]
  cases i <;> cases j <;> simp only [if_true, if_false, Bool.false_eq_true, reduceCtorEq]
  · have := h (-k)
    rw [show ((-(φ + 2 * Real.pi * k) : ℝ) : ℂ) * I
      = ((-φ : ℝ) : ℂ) * I + ((2 * Real.pi * (-k : ℤ) : ℝ) : ℂ) * I by push_cast; ring, exp_add, this,
      mul_one]
  · rw [show ((φ + 2 * Real.pi * k : ℝ) : ℂ) * I
      = ((φ : ℝ) : ℂ) * I + ((2 * Real.pi * k : ℝ) : ℂ) * I by push_cast; ring, exp_add, h, mul_one]

/-- 代入分支条件之后，一种形式的槽。 -/
def Form.bodySlots (f : Form) : List (Slot Bool Ang) :=
  f.slots.map (Slot.map id (Ang.subst f.conds))

/-- 条件体中一个门的槽。`tracked` 给出带运行时帧的比特。单比特门只向改写传入一个比特。 -/
def Form.conditional (f : Form) (tracked : Bool → Bool) : List (Slot Bool Ang) :=
  frameFree tracked false (if f.kind.two then [true] else []) f.bodySlots

/-- 条件体中一个门的登记相位：每改写一个 `Z`，相位增加 `-π/2`。 -/
def Form.conditionalPhase (f : Form) (tracked : Bool → Bool) : Ang :=
  f.phase + Ang.ofPi (-(countZ tracked f.bodySlots : ℚ) / 2)

variable {Q : Type} [Fintype Q] [DecidableEq Q] (ρ : Fin 3 → ℝ)

theorem negI_pow (n : ℕ) : (-I) ^ n = exp (((Ang.ofPi (-(n : ℚ) / 2)).ev ρ : ℂ) * I) := by
  have h1 : exp (-((Real.pi : ℂ) / 2 * I)) = -I := by rw [exp_neg, exp_pi_div_two_mul_I]; simp
  rw [← h1, ← exp_nat_mul]; congr 1; rw [Ang.ev_ofPi]; push_cast; ring

omit [Fintype Q] [DecidableEq Q] in
theorem map_body (f : Form) (hc : ∀ c ∈ f.conds, c.holds ρ) (g : Bool → Q) :
    f.bodySlots.map (Slot.map g (Ang.ev ρ)) = f.slots.map (Slot.map g (Ang.ev ρ)) := by
  simp only [Form.bodySlots, List.map_map]
  refine List.map_congr_left fun s _ => ?_
  cases s <;> simp [Slot.map, Ang.ev_subst ρ _ _ hc]

/-- 槽列表在两比特寄存器 `Bool` 上的算符，按时间次序相乘。 -/
noncomputable abbrev prodPair (l : List (Slot Bool Ang)) : Op Bool := prodA (Ang.sem ρ) l

theorem prodPair_eq (l : List (Slot Bool Ang)) :
    prodPair ρ l = prodOp (l.map (Slot.map id (Ang.ev ρ))) := rfl

theorem qubits_shape : forms.all (fun f => f.bodySlots.all fun s => s.qubits.all fun q =>
    f.kind.two || !q) = true := by decide +kernel

/-- FR-03 与 FR-02 的推论：每种门改写后的槽，其乘积等于源门乘以条件体的登记相位。 -/
theorem conditional_sound (f : Form) (hf : f ∈ forms) (hc : ∀ c ∈ f.conds, c.holds ρ)
    (tracked : Bool → Bool) :
    prodPair ρ (f.conditional tracked)
      = exp (((f.conditionalPhase tracked).ev ρ : ℂ) * I) •
        (if f.kind.two then op2 false true (mat2 ρ (sourceMat f.kind))
          else op1 false (mat1 ρ (sourceMat f.kind))) := by
  have hq := List.all_eq_true.mp qubits_shape f hf
  have hsub : ∀ s ∈ f.bodySlots, ∀ q ∈ s.qubits, q ∈ false :: (if f.kind.two then [true] else []) := by
    intro s hs q hqs
    have := List.all_eq_true.mp (List.all_eq_true.mp hq s hs) q hqs
    cases h : f.kind.two <;> cases q <;> simp_all
  have hn : (false :: (if f.kind.two then [true] else [])).Nodup := by split <;> simp
  have h := frameFree_prod (Ang.sem ρ) tracked false _ hn f.bodySlots hsub
  have hid : pick false true = id := by funext b; cases b <;> rfl
  have hp : prodA (Ang.sem ρ) f.bodySlots = exp ((f.phase.ev ρ : ℂ) * I) •
      (if f.kind.two then op2 false true (mat2 ρ (sourceMat f.kind))
        else op1 false (mat1 ρ (sourceMat f.kind)) : Op Bool) := by
    show prodOp (f.bodySlots.map (Slot.map id (Ang.ev ρ))) = _
    rw [map_body ρ f hc]
    by_cases h2 : f.kind.two = true
    · rw [if_pos h2, ← hid]; exact template_two ρ (by decide) f hf h2 hc
    · rw [if_neg h2]
      have h1 : f.kind.two = false := by simpa using h2
      rw [← template_one ρ false f hf h1 hc]
      congr 1
      have hs := List.all_eq_true.mp forms_shape f hf
      simp only [h1, Bool.false_or, Bool.and_eq_true] at hs
      refine List.map_congr_left fun s hs' => ?_
      have := List.all_eq_true.mp hs.2 s hs'
      cases s <;> simp_all [Slot.wire0, Slot.map]
  unfold Form.conditional prodPair
  rw [h, hp, smul_smul, negI_pow ρ, ← exp_add, Form.conditionalPhase, Ang.ev_add]
  congr 2; push_cast; ring

/-- 在条件体中，只有门 `Z` 的登记相位改变。 -/
theorem conditional_phase_only_z : ∀ f ∈ forms, ∀ t ∈ [false, true], ∀ u ∈ [false, true],
    f.conditionalPhase (fun q => if q then u else t)
      = if f.kind = .Z ∧ t = false then Ang.ofPi (-1/2) else f.phase := by decide +kernel

#print axioms rx90_period
#print axioms conditional_sound
#print axioms conditional_phase_only_z
end Qaiji
