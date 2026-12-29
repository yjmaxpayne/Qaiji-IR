import QaijiProofs.Templates

/-! 寄存器 `Q → Bool` 上的算符，以及局部乘积到寄存器的搬运。 -/

namespace Qaiji
open Complex Matrix

variable {Q : Type} [Fintype Q] [DecidableEq Q]

abbrev Op (Q : Type) := Matrix (Q → Bool) (Q → Bool) ℂ

/-- 两个标号在不满足 `p` 的每个比特上相等。 -/
def AgreeOff (p : Q → Prop) (x y : Q → Bool) : Prop := ∀ r, ¬ p r → x r = y r

open Classical in
noncomputable def op1 (q : Q) (m : M1) : Op Q :=
  fun x y => if AgreeOff (· = q) x y then m (x q) (y q) else 0

open Classical in
noncomputable def op2 (a b : Q) (m : M2) : Op Q :=
  fun x y => if AgreeOff (fun r => r = a ∨ r = b) x y then m (x a, x b) (y a, y b) else 0

omit [Fintype Q] in
theorem op1_smul (q : Q) (c : ℂ) (m : M1) : op1 q (c • m) = c • op1 q m := by
  ext x y; simp [op1]
omit [Fintype Q] in
theorem op2_smul (a b : Q) (c : ℂ) (m : M2) : op2 a b (c • m) = c • op2 a b m := by
  ext x y; simp [op2]

theorem op1_one (q : Q) : op1 q (1 : M1) = (1 : Op Q) := by
  ext x y
  simp only [op1, Matrix.one_apply, ← ite_and]
  congr 1
  refine propext ⟨fun ⟨h, hq⟩ => funext fun r => ?_, fun h => by subst h; exact ⟨fun _ _ => rfl, rfl⟩⟩
  by_cases hr : r = q
  · rw [hr]; exact hq
  · exact h r hr

theorem op2_mul {a b : Q} (hab : a ≠ b) (m m' : M2) :
    op2 a b (m * m') = op2 a b m * op2 a b m' := by
  classical
  ext x y
  let g : Bool × Bool → (Q → Bool) := fun w => Function.update (Function.update x a w.1) b w.2
  have ga : ∀ w, g w a = w.1 := fun w => by simp [g, Function.update_of_ne hab]
  have gb : ∀ w, g w b = w.2 := fun w => by simp [g]
  have gr : ∀ w r, ¬ (r = a ∨ r = b) → g w r = x r := fun w r h => by
    push Not at h; simp [g, h.1, h.2]
  have inj : Function.Injective g := fun w w' h => by
    ext
    · rw [← ga w, h, ga]
    · rw [← gb w, h, gb]
  rw [Matrix.mul_apply]
  have hs : ∑ z, op2 a b m x z * op2 a b m' z y
      = ∑ w, op2 a b m x (g w) * op2 a b m' (g w) y := by
    symm
    rw [← Finset.sum_image (f := fun z => op2 a b m x z * op2 a b m' z y)
      (s := Finset.univ) (g := g) (fun w _ w' _ h => inj h)]
    apply Finset.sum_subset (Finset.subset_univ _)
    intro z _ hz
    have : ¬ AgreeOff (fun r => r = a ∨ r = b) x z := fun hh => hz <| by
      refine Finset.mem_image.mpr ⟨(z a, z b), Finset.mem_univ _, funext fun r => ?_⟩
      by_cases h1 : r = a
      · rw [h1, ga]
      · by_cases h2 : r = b
        · rw [h2, gb]
        · rw [gr _ _ (by tauto)]; exact hh r (by tauto)
    simp [op2, this]
  rw [hs]
  by_cases h : AgreeOff (fun r => r = a ∨ r = b) x y
  · have h1 : ∀ w, AgreeOff (fun r => r = a ∨ r = b) x (g w) := fun w r hr => (gr w r hr).symm
    have h2 : ∀ w, AgreeOff (fun r => r = a ∨ r = b) (g w) y := fun w r hr => by
      rw [gr w r hr]; exact h r hr
    simp only [op2, if_pos h, if_pos (h1 _), if_pos (h2 _), ga, gb, Matrix.mul_apply]
  · have h2 : ∀ w, ¬ AgreeOff (fun r => r = a ∨ r = b) (g w) y := fun w hh => h fun r hr => by
      rw [← gr w r hr]; exact hh r hr
    simp [op2, h, h2]

omit [Fintype Q] in
theorem agree_a {a b : Q} (hab : a ≠ b) (x y : Q → Bool) :
    AgreeOff (· = a) x y ↔ AgreeOff (fun r => r = a ∨ r = b) x y ∧ x b = y b := by
  constructor
  · intro h; exact ⟨fun r hr => h r (fun e => hr (Or.inl e)), h b (Ne.symm hab)⟩
  · rintro ⟨h, hb⟩ r hr
    by_cases h2 : r = b
    · rw [h2]; exact hb
    · exact h r (fun e => e.elim hr h2)

omit [Fintype Q] in
theorem agree_b {a b : Q} (hab : a ≠ b) (x y : Q → Bool) :
    AgreeOff (· = b) x y ↔ AgreeOff (fun r => r = a ∨ r = b) x y ∧ x a = y a := by
  constructor
  · intro h; exact ⟨fun r hr => h r (fun e => hr (Or.inr e)), h a hab⟩
  · rintro ⟨h, ha⟩ r hr
    by_cases h2 : r = a
    · rw [h2]; exact ha
    · exact h r (fun e => e.elim h2 hr)

omit [Fintype Q] in
theorem op2_place {a b : Q} (hab : a ≠ b) (w : Bool) (m : M1) :
    op2 a b (place w m) = op1 (if w then b else a) m := by
  classical
  ext x y
  cases w
  · simp only [op2, op1, place, Bool.false_eq_true, if_false, agree_a hab, ite_and]
  · simp only [op2, op1, place, if_true, agree_b hab, ite_and]

theorem op2_one {a b : Q} (hab : a ≠ b) : op2 a b (1 : M2) = (1 : Op Q) := by
  have : (1 : M2) = place false 1 := by
    ext ⟨a, b⟩ ⟨c, d⟩
    cases a <;> cases b <;> cases c <;> cases d <;> simp [place, Matrix.one_apply]
  rw [this, op2_place hab]; exact op1_one _

theorem op1_mul (q : Q) (m m' : M1) : op1 q (m * m') = op1 q m * op1 q m' := by
  classical
  ext x y
  let g : Bool → (Q → Bool) := fun w => Function.update x q w
  have gq : ∀ w, g w q = w := fun w => by simp [g]
  have gr : ∀ w r, ¬ r = q → g w r = x r := fun w r h => by simp [g, h]
  rw [Matrix.mul_apply]
  have hs : ∑ z, op1 q m x z * op1 q m' z y = ∑ w, op1 q m x (g w) * op1 q m' (g w) y := by
    symm
    rw [← Finset.sum_image (f := fun z => op1 q m x z * op1 q m' z y)
      (s := Finset.univ) (g := g) (fun w _ w' _ h => by rw [← gq w, h, gq])]
    apply Finset.sum_subset (Finset.subset_univ _)
    intro z _ hz
    have : ¬ AgreeOff (· = q) x z := fun hh => hz <| by
      refine Finset.mem_image.mpr ⟨z q, Finset.mem_univ _, funext fun r => ?_⟩
      by_cases h1 : r = q
      · rw [h1, gq]
      · rw [gr _ _ h1]; exact hh r h1
    simp [op1, this]
  rw [hs]
  by_cases h : AgreeOff (· = q) x y
  · have h1 : ∀ w, AgreeOff (· = q) x (g w) := fun w r hr => (gr w r hr).symm
    have h2 : ∀ w, AgreeOff (· = q) (g w) y := fun w r hr => by rw [gr w r hr]; exact h r hr
    simp only [op1, if_pos h, if_pos (h1 _), if_pos (h2 _), gq, Matrix.mul_apply]
  · have h2 : ∀ w, ¬ AgreeOff (· = q) (g w) y := fun w hh => h fun r hr => by
      rw [← gr w r hr]; exact hh r hr
    simp [op1, h, h2]

/-! ### 寄存器上的槽，角度为实数 -/

noncomputable def rzR (θ : ℝ) : M1 := fun i j =>
  if i = j then exp (((if i then θ / 2 else -(θ / 2) : ℝ) : ℂ) * I) else 0
noncomputable def rx90R (φ : ℝ) : M1 := fun i j =>
  ((Real.sqrt 2)⁻¹ : ℝ) *
    (if i = j then 1 else -I * exp (((if i then φ else -φ : ℝ) : ℂ) * I))
def zR : M1 := fun i j => if i = j then (if i then -1 else 1) else 0

open Classical in
noncomputable def czOp (a b : Q) : Op Q :=
  Matrix.diagonal fun x => if x a = true ∧ x b = true then -1 else 1

noncomputable def slotOp : Slot Q ℝ → Op Q
  | .i _ => 1
  | .z q => op1 q zR
  | .rz q a => op1 q (rzR a)
  | .rx90 q a => op1 q (rx90R a)
  | .cz a b => czOp a b

noncomputable def prodOp : List (Slot Q ℝ) → Op Q
  | [] => 1
  | s :: t => prodOp t * slotOp s

theorem prodOp_append (l r : List (Slot Q ℝ)) : prodOp (l ++ r) = prodOp r * prodOp l := by
  induction l with
  | nil => simp [prodOp]
  | cons s t ih => simp [prodOp, ih, Matrix.mul_assoc]

/-- 改写比特标号，并解释角度。 -/
def Slot.map {Q Q' A A' : Type} (f : Q → Q') (g : A → A') : Slot Q A → Slot Q' A'
  | .i q => .i (f q)
  | .z q => .z (f q)
  | .rz q a => .rz (f q) (g a)
  | .rx90 q a => .rx90 (f q) (g a)
  | .cz a b => .cz (f a) (f b)

variable (ρ : Fin 3 → ℝ)

theorem mat1_rz (a : Ang) : mat1 ρ (rzMat a) = rzR (a.ev ρ) := by
  ext i j; cases i <;> cases j <;>
    simp [mat1, rzMat, LMat.get, bit, rzR, Poly.ev_mono] <;> congr 1 <;> push_cast <;> ring

theorem mat1_z : mat1 ρ (sourceMat .Z) = zR := by
  ext i j; cases i <;> cases j <;>
    simp [mat1, sourceMat, LMat.get, bit, zR, Poly.one, Poly.ev_mono]

theorem cosP_ev (a : Ang) : (cosP a).ev ρ = Complex.cos (a.ev ρ) := by
  simp [cosP, Term.ev, Complex.cos]; ring
theorem sinP_ev (a : Ang) : (sinP a).ev ρ = Complex.sin (a.ev ρ) := by
  have h1 : exp (-(Real.pi : ℂ) / 2 * I) = -I := by
    rw [neg_div, neg_mul, exp_neg, exp_pi_div_two_mul_I]; simp
  have h2 : exp ((Real.pi : ℂ) / 2 * I) = I := exp_pi_div_two_mul_I
  have e1 : (((a + Ang.ofPi (-1/2)).ev ρ : ℝ) : ℂ) * I = a.ev ρ * I + -(Real.pi : ℂ) / 2 * I := by
    simp; ring
  have e2 : (((-a + Ang.ofPi (1/2)).ev ρ : ℝ) : ℂ) * I = -a.ev ρ * I + (Real.pi : ℂ) / 2 * I := by
    simp; ring
  simp only [sinP, Poly.ev_cons, Poly.ev_nil, Term.ev, e1, e2, exp_add, h1, h2, Complex.sin]
  push_cast; ring

theorem mat1_rx90 (a : Ang) : mat1 ρ (rx90Mat a) = rx90R (a.ev ρ) := by
  have hc : Complex.cos (((1/4 : ℚ) * Real.pi : ℝ)) = ((Real.sqrt 2)⁻¹ : ℝ) := by
    rw [← ofReal_cos, show ((1/4 : ℚ) : ℝ) * Real.pi = Real.pi / 4 by push_cast; ring,
      Real.cos_pi_div_four]; congr 1; field_simp; norm_num
  have hs : Complex.sin (((1/4 : ℚ) * Real.pi : ℝ)) = ((Real.sqrt 2)⁻¹ : ℝ) := by
    rw [← ofReal_sin, show ((1/4 : ℚ) : ℝ) * Real.pi = Real.pi / 4 by push_cast; ring,
      Real.sin_pi_div_four]; congr 1; field_simp; norm_num
  have h1 : exp ((((-1/2 : ℚ) * Real.pi : ℝ) : ℂ) * I) = -I := by
    rw [show (((-1/2 : ℚ) * Real.pi : ℝ) : ℂ) * I = -((Real.pi : ℂ) / 2 * I) by push_cast; ring,
      exp_neg, exp_pi_div_two_mul_I]; simp
  ext i j; cases i <;> cases j <;>
    simp only [mat1, rx90Mat, axisRot, LMat.get, bit, rx90R, tw_ev, cosP_ev, sinP_ev, Ang.ev_ofPi,
      List.getD_cons_zero, List.getD_cons_succ, hc, hs, h1, Ang.ev_neg, if_true, if_false,
      Bool.false_eq_true, reduceCtorEq] <;> push_cast <;> ring

/-- 把局部的线映射到寄存器比特：`false` 对应 `a`，`true` 对应 `b`。 -/
noncomputable def pick (a b : Q) : Bool → Q := fun w => if w then b else a

theorem czOp_eq {a b : Q} (hab : a ≠ b) : op2 a b czLoc = czOp a b := by
  classical
  ext x y
  simp only [op2, czOp, czLoc, Matrix.diagonal_apply, ← ite_and]
  by_cases h : x = y
  · subst h; simp [AgreeOff]
  · rw [if_neg h, if_neg]
    rintro ⟨h', hw⟩
    refine h (funext fun r => ?_)
    by_cases h1 : r = a
    · rw [h1]; exact congrArg Prod.fst hw
    · exact (agree_a hab x y).mpr ⟨h', congrArg Prod.snd hw⟩ r h1

/-- 模板中的 `cz` 槽作用于两条不同的线。 -/
def Slot.wf : Slot Bool Ang → Bool
  | .cz a b => a != b
  | _ => true

theorem czOp_comm (a b : Q) : czOp a b = czOp b a := by
  classical
  unfold czOp; congr 1; funext x; simp [and_comm]

theorem slot_transport {a b : Q} (hab : a ≠ b) (s : Slot Bool Ang) (hs : s.wf = true) :
    slotOp (s.map (pick a b) (Ang.ev ρ)) = op2 a b (slotLoc ρ s) := by
  cases s with
  | i q => simp [Slot.map, slotOp, slotLoc, op2_one hab]
  | z q => simp only [Slot.map, slotOp, slotLoc, op2_place hab, mat1_z, pick]
  | rz q x => simp only [Slot.map, slotOp, slotLoc, op2_place hab, mat1_rz, pick]
  | rx90 q x => simp only [Slot.map, slotOp, slotLoc, op2_place hab, mat1_rx90, pick]
  | cz u v =>
    simp only [Slot.map, slotOp, slotLoc]
    rw [czOp_eq hab]
    cases u <;> cases v <;> simp [Slot.wf, pick] at hs ⊢
    exact czOp_comm b a

theorem prod_transport {a b : Q} (hab : a ≠ b) (l : List (Slot Bool Ang))
    (hl : l.all Slot.wf = true) :
    prodOp (l.map (Slot.map (pick a b) (Ang.ev ρ))) = op2 a b (prodLoc ρ l) := by
  induction l with
  | nil => simp [prodOp, prodLoc, op2_one hab]
  | cons s t ih =>
    simp only [List.all_cons, Bool.and_eq_true] at hl
    simp only [List.map_cons, prodOp, prodLoc]
    rw [ih hl.2, slot_transport ρ hab s hl.1, op2_mul hab]

/-! 单线模板不要求寄存器有第二个比特。 -/

noncomputable def slot1 : Slot Bool Ang → M1
  | .z _ => zR
  | .rz _ a => rzR (a.ev ρ)
  | .rx90 _ a => rx90R (a.ev ρ)
  | _ => 1
noncomputable def prod1 : List (Slot Bool Ang) → M1
  | [] => 1
  | s :: t => prod1 t * slot1 ρ s

def Slot.wire0 : Slot Bool Ang → Bool
  | .i q | .z q | .rz q _ | .rx90 q _ => !q
  | .cz _ _ => false

theorem place_mul (m m' : M1) : place false (m * m') = place false m * place false m' := by
  ext ⟨a, b⟩ ⟨c, d⟩
  cases b <;> cases d <;> simp [place, Matrix.mul_apply, Fintype.sum_prod_type]
theorem place_one : place false 1 = 1 := by
  ext ⟨a, b⟩ ⟨c, d⟩
  cases a <;> cases b <;> cases c <;> cases d <;> simp [place, Matrix.one_apply]
theorem place_inj {m m' : M1} (h : place false m = place false m') : m = m' := by
  ext i j; simpa [place] using congrFun (congrFun h (i, false)) (j, false)

theorem prodLoc_wire0 (l : List (Slot Bool Ang)) (hl : l.all Slot.wire0 = true) :
    prodLoc ρ l = place false (prod1 ρ l) := by
  induction l with
  | nil => simp [prodLoc, prod1, place_one]
  | cons s t ih =>
    simp only [List.all_cons, Bool.and_eq_true] at hl
    rw [prodLoc, prod1, place_mul, ih hl.2]
    congr 1
    cases s <;> simp_all [Slot.wire0, slotLoc, slot1, mat1_z, mat1_rz, mat1_rx90, place_one]

theorem prodOp_wire0 (q : Q) (l : List (Slot Bool Ang)) (hl : l.all Slot.wire0 = true) :
    prodOp (l.map (Slot.map (fun _ => q) (Ang.ev ρ))) = op1 q (prod1 ρ l) := by
  induction l with
  | nil => simp [prodOp, prod1, op1_one]
  | cons s t ih =>
    simp only [List.all_cons, Bool.and_eq_true] at hl
    simp only [List.map_cons, prodOp, prod1, op1_mul]
    rw [ih hl.2]; congr 1
    cases s <;> simp_all [Slot.wire0, Slot.map, slotOp, slot1, op1_one]

theorem forms_shape : forms.all (fun f => f.slots.all Slot.wf &&
    (f.kind.two || f.slots.all Slot.wire0)) = true := by decide +kernel

/-- FR-02 在寄存器上的形式，两比特门。 -/
theorem template_two {a b : Q} (hab : a ≠ b) (f : Form) (hf : f ∈ forms) (h2 : f.kind.two = true)
    (hc : ∀ c ∈ f.conds, c.holds ρ) :
    prodOp (f.slots.map (Slot.map (pick a b) (Ang.ev ρ)))
      = exp ((f.phase.ev ρ : ℂ) * I) • op2 a b (mat2 ρ (sourceMat f.kind)) := by
  have hs := List.all_eq_true.mp forms_shape f hf
  simp only [Bool.and_eq_true] at hs
  rw [prod_transport ρ hab _ hs.1, template_sound ρ f hf hc, op2_smul, srcLoc, if_pos h2]

/-- FR-02 在寄存器上的形式，单比特门。 -/
theorem template_one (q : Q) (f : Form) (hf : f ∈ forms) (h1 : f.kind.two = false)
    (hc : ∀ c ∈ f.conds, c.holds ρ) :
    prodOp (f.slots.map (Slot.map (fun _ => q) (Ang.ev ρ)))
      = exp ((f.phase.ev ρ : ℂ) * I) • op1 q (mat1 ρ (sourceMat f.kind)) := by
  have hs := List.all_eq_true.mp forms_shape f hf
  simp only [h1, Bool.false_or, Bool.and_eq_true] at hs
  have h := template_sound ρ f hf hc
  rw [prodLoc_wire0 ρ _ hs.2, srcLoc, h1] at h
  simp only [Bool.false_eq_true, if_false] at h
  have : exp ((f.phase.ev ρ : ℂ) * I) • place false (mat1 ρ (sourceMat f.kind))
      = place false (exp ((f.phase.ev ρ : ℂ) * I) • mat1 ρ (sourceMat f.kind)) := by
    ext i j; simp [place]
  rw [this] at h
  rw [prodOp_wire0 ρ q _ hs.2, place_inj h, op1_smul]

#print axioms template_two
#print axioms template_one
end Qaiji
