import QaijiProofs.Register

/-! 条件体的无帧改写。定理（`A = ℝ`）与导出（`A = Ang`）使用同一个函数。 -/

namespace Qaiji
open Complex Matrix

/-- 改写所需的角度运算。 -/
class AngleOps (A : Type) extends Zero A, Add A, Neg A where
  half : A → A
  piA : A
  isZero : A → Bool

def Ang.beqZero (a : Ang) : Bool := a == 0
instance : AngleOps Ang where
  half := Ang.scale (1/2)
  piA := Ang.ofPi 1
  isZero := Ang.beqZero

/-- 角度类型的解释。角度的值为 0 时，`isZero` 可以返回 `false`。角度的值不为 0 时，`isZero`
不得返回 `true`。 -/
structure AngleSem (A : Type) [AngleOps A] where
  ev : A → ℝ
  ev_zero : ev 0 = 0
  ev_add : ∀ a b, ev (a + b) = ev a + ev b
  ev_neg : ∀ a, ev (-a) = -ev a
  ev_half : ∀ a, ev (AngleOps.half a) = ev a / 2
  ev_pi : ev AngleOps.piA = Real.pi
  isZero_sound : ∀ a, AngleOps.isZero a = true → ev a = 0

noncomputable def Ang.sem (ρ : Fin 3 → ℝ) : AngleSem Ang where
  ev := Ang.ev ρ
  ev_zero := Ang.ev_zero ρ
  ev_add := Ang.ev_add ρ
  ev_neg := Ang.ev_neg ρ
  ev_half a := by simp [AngleOps.half]; ring
  ev_pi := by simp [AngleOps.piA]
  isZero_sound a h := by
    have : a = 0 := by simpa [AngleOps.isZero, Ang.beqZero] using h
    rw [this]; exact Ang.ev_zero ρ

noncomputable instance : AngleOps ℝ where
  half a := a / 2
  piA := Real.pi
  isZero a := @decide (a = 0) (Classical.propDecidable _)

noncomputable def realSem : AngleSem ℝ where
  ev := id
  ev_zero := rfl
  ev_add _ _ := rfl
  ev_neg _ := rfl
  ev_half _ := rfl
  ev_pi := rfl
  isZero_sound a h := by simpa [AngleOps.isZero] using h

section Function
variable {Q A : Type} [DecidableEq Q] [AngleOps A]

def tail (qs : List Q) (F : Q → A) : List (Slot Q A) :=
  qs.flatMap fun q => if AngleOps.isZero (F q) then [] else
    [.rx90 q AngleOps.piA, .rx90 q AngleOps.piA, .rx90 q (AngleOps.half (F q)),
     .rx90 q (AngleOps.half (F q))]

def rewriteAux (tracked : Q → Bool) (qs : List Q) : (Q → A) → List (Slot Q A) → List (Slot Q A)
  | F, [] => tail qs F
  | F, .rz q a :: t =>
    if tracked q then .rz q a :: rewriteAux tracked qs F t
    else rewriteAux tracked qs (Function.update F q (F q + a)) t
  | F, .z q :: t =>
    if tracked q then .z q :: rewriteAux tracked qs F t
    else rewriteAux tracked qs (Function.update F q (F q + AngleOps.piA)) t
  | F, .rx90 q p :: t =>
    .rx90 q (if tracked q then p else p + -F q) :: rewriteAux tracked qs F t
  | F, .i q :: t => .i q :: rewriteAux tracked qs F t
  | F, .cz a b :: t => .cz a b :: rewriteAux tracked qs F t

/-- `_frame_free` 去掉模 2π 折返后的形式。结果为空时，改为一个 `RZ(0)`。 -/
def frameFree (tracked : Q → Bool) (q0 : Q) (qs : List Q) (l : List (Slot Q A)) :
    List (Slot Q A) :=
  match rewriteAux tracked (q0 :: qs) (fun _ => 0) l with
  | [] => [.rz q0 0]
  | s :: t => s :: t

/-- 未被追踪的比特上 `Z` 槽的个数。 -/
def countZ (tracked : Q → Bool) : List (Slot Q A) → ℕ
  | [] => 0
  | .z q :: t => (if tracked q then 0 else 1) + countZ tracked t
  | _ :: t => countZ tracked t

def Slot.qubits : Slot Q A → List Q
  | .i q | .z q | .rz q _ | .rx90 q _ => [q]
  | .cz a b => [a, b]
end Function

variable {Q A : Type} [Fintype Q] [DecidableEq Q] [AngleOps A]

/-! ### 槽算符之间的关系 -/

noncomputable def sgn (b : Bool) : ℝ := if b then 1/2 else -1/2

/-- 全部比特的 `RZ(F q)` 之积。 -/
noncomputable def frameOp (F : Q → ℝ) : Op Q :=
  Matrix.diagonal fun x => exp (((∑ q, sgn (x q) * F q : ℝ) : ℂ) * I)

omit [Fintype Q] in
theorem agree_iff_update (q : Q) (x y : Q → Bool) :
    AgreeOff (· = q) x y ↔ x = Function.update y q (x q) := by
  constructor
  · intro h; funext r; by_cases hr : r = q
    · subst hr; simp
    · simp [hr, h r hr]
  · intro h r hr; rw [h]; simp [show r ≠ q from hr]

theorem frameOp_zero : frameOp (fun _ : Q => 0) = 1 := by
  simp [frameOp]

theorem frameOp_update (F : Q → ℝ) (q : Q) (a : ℝ) :
    frameOp (Function.update F q (F q + a)) = op1 q (rzR a) * frameOp F := by
  classical
  have hd : op1 q (rzR a) = Matrix.diagonal fun x : Q → Bool => exp (((sgn (x q) * a : ℝ) : ℂ) * I) := by
    ext x y
    simp only [op1, rzR, Matrix.diagonal_apply, ← ite_and]
    by_cases h : x = y
    · subst h; rw [if_pos ⟨fun _ _ => rfl, rfl⟩, if_pos rfl]
      congr 3; cases x q <;> simp [sgn] <;> ring
    · rw [if_neg h, if_neg]; rintro ⟨h1, h2⟩
      exact h (by rw [(agree_iff_update q x y).mp h1, h2]; simp)
  rw [hd, frameOp, frameOp, Matrix.diagonal_mul_diagonal]
  congr 1; funext x
  rw [← exp_add, ← add_mul]; congr 2
  rw [← ofReal_add]; congr 1
  have : ∀ r, sgn (x r) * Function.update F q (F q + a) r
      = sgn (x r) * F r + if r = q then sgn (x q) * a else 0 := by
    intro r; by_cases hr : r = q
    · subst hr; simp; ring
    · simp [hr]
  simp only [this, Finset.sum_add_distrib, Finset.sum_ite_eq', Finset.mem_univ, if_true]; ring

theorem frameOp_rx90 (F : Q → ℝ) (q : Q) (p : ℝ) :
    frameOp F * op1 q (rx90R (p + -F q)) = op1 q (rx90R p) * frameOp F := by
  classical
  ext x y
  simp only [frameOp, Matrix.diagonal_mul, Matrix.mul_diagonal, op1]
  by_cases h : AgreeOff (· = q) x y
  · simp only [if_pos h]
    have hsum : (∑ r, sgn (x r) * F r) = (∑ r, sgn (y r) * F r) + (sgn (x q) - sgn (y q)) * F q := by
      rw [← sub_eq_iff_eq_add', ← Finset.sum_sub_distrib, Finset.sum_eq_single q]
      · ring
      · intro r _ hr; rw [h r hr]; ring
      · simp
    rw [hsum]
    generalize (∑ r, sgn (y r) * F r) = u
    simp only [rx90R]
    cases x q <;> cases y q <;> simp [sgn]
    · ring
    · rw [show ((u : ℂ) + (-1 / 2 - 2⁻¹) * F q) * I = u * I + -(F q * I) by ring, exp_add]
      rw [show (F q + -(p:ℂ)) * I = F q * I + -(p * I) by ring, exp_add]
      have : exp (-(F q * I : ℂ)) * exp (F q * I) = 1 := by rw [← exp_add]; simp
      linear_combination ((Real.sqrt 2 : ℂ)⁻¹ * I * exp (u * I) * exp (-(p * I : ℂ))) * this
    · rw [show ((u : ℂ) + (2⁻¹ - -1 / 2) * F q) * I = u * I + (F q * I) by ring, exp_add]
      rw [show ((p:ℂ) + -F q) * I = p * I + -(F q * I) by ring, exp_add]
      have : exp (-(F q * I : ℂ)) * exp (F q * I) = 1 := by rw [← exp_add]; simp
      linear_combination ((Real.sqrt 2 : ℂ)⁻¹ * I * exp (u * I) * exp ((p * I : ℂ))) * this
    · ring
  · simp [if_neg h]

theorem frameOp_cz (F : Q → ℝ) (a b : Q) : frameOp F * czOp a b = czOp a b * frameOp F := by
  simp only [frameOp, czOp, Matrix.diagonal_mul_diagonal]; congr 1; funext x; ring

theorem z_eq_rz : zR = I • rzR Real.pi := by
  have h1 : exp (-((Real.pi : ℂ) / 2 * I)) = -I := by rw [exp_neg, exp_pi_div_two_mul_I]; simp
  have h2 : exp ((Real.pi : ℂ) / 2 * I) = I := exp_pi_div_two_mul_I
  ext i j; cases i <;> cases j <;> simp [zR, rzR, h1, h2]

/-- `RX90(w) RX90(w)`。 -/
noncomputable def halfTurn (w : ℝ) : M1 := fun i j =>
  if i = j then 0 else -I * exp (((if i then w else -w : ℝ) : ℂ) * I)

/-- `RX90(w) RX90(w) RX90(π) RX90(π) = RZ(2w)`。 -/
theorem tail_rz (F : ℝ) :
    rx90R (F/2) * rx90R (F/2) * rx90R Real.pi * rx90R Real.pi = rzR F := by
  have hs : (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) * (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) = 1/2 := by
    rw [← ofReal_mul, ← mul_inv, Real.mul_self_sqrt (by norm_num)]; norm_num
  have h1 : exp ((Real.pi : ℂ) * I) = -1 := exp_pi_mul_I
  have h2 : exp (-((Real.pi : ℂ) * I)) = -1 := by rw [exp_neg, h1]; norm_num
  have hq : ∀ w, rx90R w * rx90R w = halfTurn w := by
    intro w
    have hc : exp ((w:ℂ) * I) * exp (-((w:ℂ) * I)) = 1 := by rw [← exp_add]; simp
    ext i j; cases i <;> cases j <;>
      simp only [rx90R, halfTurn, Matrix.mul_apply, Fintype.sum_bool, if_true, Bool.false_eq_true,
        reduceCtorEq, if_false, ofReal_neg, neg_mul]
    · linear_combination (1 - 1) * hs + hs * (1 + I * I * (exp ((w:ℂ) * I) * exp (-((w:ℂ) * I))))
        + 1/2 * I * I * hc + 1/2 * I_mul_I
    · linear_combination (-2 * I * exp (-((w:ℂ) * I))) * hs
    · linear_combination (-2 * I * exp ((w:ℂ) * I)) * hs
    · linear_combination hs * (1 + I * I * (exp ((w:ℂ) * I) * exp (-((w:ℂ) * I))))
        + 1/2 * I * I * hc + 1/2 * I_mul_I
  rw [Matrix.mul_assoc, hq, hq]
  ext i j; cases i <;> cases j <;>
    simp [Matrix.mul_apply, halfTurn, h1, h2, rzR]
  · linear_combination (-exp (-((F:ℂ) / 2 * I))) * I_mul_I
  · linear_combination (-exp ((F:ℂ) / 2 * I)) * I_mul_I

/-! ### 结论 1：乘积 -/

variable (sem : AngleSem A)

noncomputable def prodA (l : List (Slot Q A)) : Op Q := prodOp (l.map (Slot.map id sem.ev))

theorem prodA_tail (qs : List Q) (hn : qs.Nodup) (F : Q → A)
    (h0 : ∀ q, q ∉ qs → sem.ev (F q) = 0) :
    prodA sem (tail qs F) = frameOp (fun q => sem.ev (F q)) := by
  suffices h : ∀ (qs : List Q), qs.Nodup → prodA sem (tail qs F)
      = frameOp (fun q => if q ∈ qs then sem.ev (F q) else 0) by
    rw [h qs hn]; congr 1; funext q; split
    · rfl
    · next hq => exact (h0 q hq).symm
  intro qs
  induction qs with
  | nil => intro _; simp [tail, prodA, prodOp, frameOp_zero]
  | cons q t ih =>
    intro hn
    obtain ⟨hq, ht⟩ := List.nodup_cons.mp hn
    have hsplit : tail (q :: t) F = (if AngleOps.isZero (F q) then [] else
      [.rx90 q AngleOps.piA, .rx90 q AngleOps.piA, .rx90 q (AngleOps.half (F q)),
       .rx90 q (AngleOps.half (F q))]) ++ tail t F := rfl
    have hone : prodA sem ((if AngleOps.isZero (F q) then [] else
      [.rx90 q AngleOps.piA, .rx90 q AngleOps.piA, .rx90 q (AngleOps.half (F q)),
       .rx90 q (AngleOps.half (F q))]) : List (Slot Q A)) = op1 q (rzR (sem.ev (F q))) := by
      split
      · next hz =>
        rw [sem.isZero_sound _ hz]
        have : rzR 0 = 1 := by ext i j; cases i <;> cases j <;> simp [rzR]
        simp [prodA, prodOp, this, op1_one]
      · simp only [prodA, List.map_cons, List.map_nil, Slot.map, prodOp, slotOp, sem.ev_pi,
          sem.ev_half, id, Matrix.one_mul, ← op1_mul, tail_rz]
    have hcat : ∀ l r, prodA sem (l ++ r) = prodA sem r * prodA (Q := Q) sem l := by
      intro l r; simp [prodA, prodOp_append]
    rw [hsplit, hcat, hone, ih ht]
    have hup := frameOp_update (fun r => if r ∈ t then sem.ev (F r) else 0) q (sem.ev (F q))
    have hcomm : ∀ G : Q → ℝ, ∀ a, frameOp G * op1 q (rzR a) = op1 q (rzR a) * frameOp G := by
      intro G a
      have h1 := frameOp_update (fun _ : Q => (0:ℝ)) q a
      rw [frameOp_zero, Matrix.mul_one] at h1
      rw [← h1]; simp only [frameOp, Matrix.diagonal_mul_diagonal]; congr 1; funext x; ring
    rw [hcomm, ← hup]; congr 1; funext r
    by_cases hr : r = q
    · subst hr; simp [hq]
    · simp [hr]

theorem rewriteAux_prod (tracked : Q → Bool) (qs : List Q) (hn : qs.Nodup)
    (l : List (Slot Q A)) :
    ∀ F : Q → A, (∀ q, tracked q = true → sem.ev (F q) = 0) →
      (∀ q, q ∉ qs → sem.ev (F q) = 0) → (∀ s ∈ l, ∀ q ∈ s.qubits, q ∈ qs) →
      prodA sem (rewriteAux tracked qs F l)
        = (-I) ^ countZ tracked l • (prodA sem l * frameOp (fun q => sem.ev (F q))) := by
  have hcons : ∀ (s : Slot Q A) t, prodA sem (s :: t)
      = prodA sem t * slotOp (s.map id sem.ev) := fun _ _ => rfl
  have hcomm : ∀ (G : Q → ℝ) q a, frameOp G * op1 q (rzR a) = op1 q (rzR a) * frameOp G := by
    intro G q a
    have h1 := frameOp_update (fun _ : Q => (0:ℝ)) q a
    rw [frameOp_zero, Matrix.mul_one] at h1
    rw [← h1]; simp only [frameOp, Matrix.diagonal_mul_diagonal]; congr 1; funext x; ring
  have hev : ∀ (F : Q → A) q a, (fun r => sem.ev (Function.update F q (F q + a) r))
      = Function.update (fun r => sem.ev (F r)) q (sem.ev (F q) + sem.ev a) := by
    intro F q a; funext r; by_cases hr : r = q
    · subst hr; simp [sem.ev_add]
    · simp [hr]
  induction l with
  | nil =>
    intro F _ h2 _
    rw [rewriteAux, prodA_tail sem qs hn F h2]; simp [countZ, prodA, prodOp]
  | cons s t ih =>
    intro F h1 h2 h3
    have h3t : ∀ s ∈ t, ∀ q ∈ s.qubits, q ∈ qs := fun s hs => h3 s (List.mem_cons_of_mem _ hs)
    have hs := h3 s List.mem_cons_self
    have hF : ∀ q a, q ∈ qs → tracked q = false →
        (∀ r, tracked r = true → sem.ev (Function.update F q (F q + a) r) = 0) ∧
        (∀ r, r ∉ qs → sem.ev (Function.update F q (F q + a) r) = 0) := by
      intro q a hq ht
      constructor
      · intro r hr
        have : r ≠ q := fun e => by rw [e, ht] at hr; exact Bool.noConfusion hr
        simp [this, h1 r hr]
      · intro r hr
        have : r ≠ q := fun e => hr (e ▸ hq)
        simp [this, h2 r hr]
    cases s with
    | i q =>
      simp only [rewriteAux, countZ, hcons, ih F h1 h2 h3t, Slot.map, slotOp, Matrix.mul_one]
    | cz a b =>
      simp only [rewriteAux, countZ, hcons, ih F h1 h2 h3t, Slot.map, slotOp, id,
        Matrix.smul_mul, Matrix.mul_assoc, frameOp_cz]
    | rx90 q p =>
      simp only [rewriteAux, countZ, hcons, ih F h1 h2 h3t, Slot.map, slotOp, id,
        Matrix.smul_mul, Matrix.mul_assoc]
      congr 2
      by_cases ht : tracked q = true
      · rw [if_pos ht]
        have := frameOp_rx90 (fun r => sem.ev (F r)) q (sem.ev p)
        simpa [h1 q ht] using this
      · rw [if_neg ht, sem.ev_add, sem.ev_neg]
        exact frameOp_rx90 (fun r => sem.ev (F r)) q (sem.ev p)
    | rz q a =>
      by_cases ht : tracked q = true
      · simp only [rewriteAux, if_pos ht, countZ, hcons, ih F h1 h2 h3t, Slot.map, slotOp, id,
          Matrix.smul_mul, Matrix.mul_assoc, hcomm]
      · obtain ⟨g1, g2⟩ := hF q a (hs q (by simp [Slot.qubits])) (by simpa using ht)
        simp only [rewriteAux, if_neg ht, countZ, hcons, ih _ g1 g2 h3t, Slot.map, slotOp, id,
          hev, frameOp_update, Matrix.mul_assoc]
    | z q =>
      by_cases ht : tracked q = true
      · have hz : ∀ G : Q → ℝ, frameOp G * op1 q zR = op1 q zR * frameOp G := by
          intro G; rw [z_eq_rz, op1_smul, Matrix.mul_smul, hcomm, Matrix.smul_mul]
        simp only [rewriteAux, if_pos ht, countZ, hcons, ih F h1 h2 h3t, Slot.map, slotOp, id,
          Matrix.smul_mul, Matrix.mul_assoc, hz, Nat.zero_add]
      · obtain ⟨g1, g2⟩ := hF q AngleOps.piA (hs q (by simp [Slot.qubits])) (by simpa using ht)
        have hzr : op1 q zR = I • (op1 q (rzR Real.pi) : Op Q) := by rw [z_eq_rz, op1_smul]
        simp only [rewriteAux, if_neg ht, countZ, hcons, ih _ g1 g2 h3t, Slot.map, slotOp, id,
          hev, frameOp_update, sem.ev_pi, hzr, Matrix.mul_assoc, Matrix.smul_mul, Matrix.mul_smul,
          smul_smul]
        congr 1
        rw [pow_add, pow_one]; linear_combination ((-I) ^ countZ tracked t) * I_mul_I

/-- 条件体改写的结论 1：改写只使乘积多出因子 `(-I) ^ n`，`n` 是 `countZ` 的值。 -/
theorem frameFree_prod (tracked : Q → Bool) (q0 : Q) (qs : List Q) (hn : (q0 :: qs).Nodup)
    (l : List (Slot Q A)) (hl : ∀ s ∈ l, ∀ q ∈ s.qubits, q ∈ q0 :: qs) :
    prodA sem (frameFree tracked q0 qs l) = (-I) ^ countZ tracked l • prodA sem l := by
  have h := rewriteAux_prod sem tracked (q0 :: qs) hn l (fun _ => 0)
    (fun _ _ => sem.ev_zero) (fun _ _ => sem.ev_zero) hl
  simp only [sem.ev_zero, frameOp_zero, Matrix.mul_one] at h
  rw [← h]; unfold frameFree
  split
  · next he =>
    rw [he]
    have : rzR 0 = 1 := by ext i j; cases i <;> cases j <;> simp [rzR]
    simp [prodA, prodOp, Slot.map, slotOp, sem.ev_zero, this, op1_one]
  · next he => rw [he]

/-! ### 结论 2 与结论 3 -/

/-- 未被追踪的比特上没有 `Z`。这些比特上的 `RZ` 只能是 `RZ(0)`。 -/
def Slot.free (tracked : Q → Bool) : Slot Q A → Prop
  | .z q => tracked q = true
  | .rz q a => tracked q = true ∨ a = 0
  | _ => True

omit [Fintype Q] in
theorem tail_free (tracked : Q → Bool) (qs : List Q) (F : Q → A) :
    ∀ s ∈ tail qs F, s.free tracked := by
  intro s hs
  simp only [tail, List.mem_flatMap] at hs
  obtain ⟨q, _, hs⟩ := hs
  split at hs
  · simp at hs
  · simp only [List.mem_cons, List.not_mem_nil, or_false] at hs
    rcases hs with h | h | h | h <;> subst h <;> trivial

omit [Fintype Q] in
theorem rewriteAux_free (tracked : Q → Bool) (qs : List Q) (l : List (Slot Q A)) :
    ∀ F, ∀ s ∈ rewriteAux tracked qs F l, s.free tracked := by
  induction l with
  | nil => exact fun F => tail_free tracked qs F
  | cons s t ih =>
    intro F u hu
    cases s <;> simp only [rewriteAux] at hu <;> try split at hu
    all_goals first
      | exact ih _ u hu
      | (rcases List.mem_cons.mp hu with h | h
         · subst h; simp_all [Slot.free]
         · exact ih _ u h)

omit [Fintype Q] in
/-- 条件体改写的结论 2：未被追踪的比特上没有 `Z`，也没有非零的 `RZ`。 -/
theorem frameFree_free (tracked : Q → Bool) (q0 : Q) (qs : List Q) (l : List (Slot Q A)) :
    ∀ s ∈ frameFree tracked q0 qs l, s.free tracked := by
  unfold frameFree
  split
  · intro s hs; simp at hs; subst hs; exact Or.inr rfl
  · next he => intro s hs; exact rewriteAux_free tracked _ l _ s (he ▸ hs)

/-- 作用于被追踪比特的槽。CZ 只要有一个比特被追踪就计入。 -/
def Slot.onTracked (tracked : Q → Bool) : Slot Q A → Bool
  | .i q | .z q | .rz q _ | .rx90 q _ => tracked q
  | .cz a b => tracked a || tracked b

omit [Fintype Q] in
theorem rewriteAux_tracked (tracked : Q → Bool) (qs : List Q) (l : List (Slot Q A)) :
    ∀ F, (∀ q, tracked q = true → AngleOps.isZero (F q) = true) →
      (rewriteAux tracked qs F l).filter (Slot.onTracked tracked)
        = l.filter (Slot.onTracked tracked) := by
  induction l with
  | nil =>
    intro F hF
    simp only [rewriteAux, List.filter_nil, List.filter_eq_nil_iff]
    intro s hs
    simp only [tail, List.mem_flatMap] at hs
    obtain ⟨q, _, hs⟩ := hs
    split at hs
    · simp at hs
    · next hz =>
      have : tracked q ≠ true := fun h => hz (hF q h)
      simp only [List.mem_cons, List.not_mem_nil, or_false] at hs
      rcases hs with h | h | h | h <;> subst h <;> simpa [Slot.onTracked] using this
  | cons s t ih =>
    intro F hF
    have up : ∀ q a, tracked q ≠ true → ∀ r, tracked r = true →
        AngleOps.isZero (Function.update F q (F q + a) r) = true := by
      intro q a hq r hr
      have : r ≠ q := fun e => hq (e ▸ hr)
      simp [this, hF r hr]
    cases s with
    | i q => simp only [rewriteAux, List.filter_cons, ih F hF]
    | cz a b => simp only [rewriteAux, List.filter_cons, ih F hF]
    | rx90 q p => by_cases h : tracked q = true <;>
        simp [rewriteAux, ih F hF, Slot.onTracked, h]
    | rz q a => by_cases h : tracked q = true
                · simp [rewriteAux, ih F hF, Slot.onTracked, h]
                · simp [rewriteAux, ih _ (up q a h), Slot.onTracked, h]
    | z q => by_cases h : tracked q = true
             · simp [rewriteAux, ih F hF, Slot.onTracked, h]
             · simp [rewriteAux, ih _ (up q _ h), Slot.onTracked, h]

omit [Fintype Q] in
/-- 条件体改写的结论 3：作用于追踪比特的槽不变。唯一的例外是空结果的占位槽 `RZ(0)`。 -/
theorem frameFree_tracked (h0 : AngleOps.isZero (0 : A) = true) (tracked : Q → Bool) (q0 : Q)
    (qs : List Q) (l : List (Slot Q A)) :
    (frameFree tracked q0 qs l).filter (Slot.onTracked tracked)
        = l.filter (Slot.onTracked tracked)
      ∨ (frameFree tracked q0 qs l = [.rz q0 0] ∧ l.filter (Slot.onTracked tracked) = []) := by
  have h := rewriteAux_tracked tracked (q0 :: qs) l (fun _ => 0) (fun _ _ => h0)
  unfold frameFree
  split
  · next he => rw [he] at h; exact Or.inr ⟨rfl, h.symm⟩
  · next he => rw [he] at h; exact Or.inl h

/-! ### 负控 -/

/-- 恒等改写违反结论 2。 -/
theorem identity_not_free :
    ∃ (l : List (Slot Bool Ang)), ¬ ∀ s ∈ l, s.free (fun _ => false) :=
  ⟨[.rz false (.ofPi 1)], fun h => by
    have := h _ List.mem_cons_self
    simp only [Slot.free, Bool.false_eq_true, false_or] at this
    exact absurd this (by decide +kernel)⟩

/-- 省略两个 `RX90(π)` 时，尾部不等于 `RZ(F)`。 -/
theorem short_tail_wrong : ∃ F : ℝ, rx90R (F/2) * rx90R (F/2) ≠ rzR F := by
  refine ⟨2 * Real.pi, fun h => ?_⟩
  have h00 := congrFun (congrFun h false) false
  have hs : (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) * (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) = 1/2 := by
    rw [← ofReal_mul, ← mul_inv, Real.mul_self_sqrt (by norm_num)]; norm_num
  have h1 : exp ((Real.pi : ℂ) * I) = -1 := exp_pi_mul_I
  have h2 : exp (-((Real.pi : ℂ) * I)) = -1 := by rw [exp_neg, h1]; norm_num
  have e : 2 * Real.pi / 2 = Real.pi := by ring
  simp only [Matrix.mul_apply, Fintype.sum_bool, rx90R, rzR, e, if_true, if_false, reduceCtorEq,
    Bool.false_eq_true, ofReal_neg, neg_mul, h1, h2] at h00
  have : (0 : ℂ) = -1 := by
    linear_combination h00 - hs * (1 + I * I) - 1/2 * I_mul_I
  norm_num at this

/-! 短尾部的改写规则。尾部只有两个 `RX90(F/2)`，缺少两个 `RX90(π)`。 -/
def tailShort (qs : List Bool) (F : Bool → Ang) : List (Slot Bool Ang) :=
  qs.flatMap fun q => if AngleOps.isZero (F q) then [] else
    [.rx90 q (AngleOps.half (F q)), .rx90 q (AngleOps.half (F q))]
def rewriteShort (tracked : Bool → Bool) (qs : List Bool) :
    (Bool → Ang) → List (Slot Bool Ang) → List (Slot Bool Ang)
  | F, [] => tailShort qs F
  | F, .rz q a :: t =>
    if tracked q then .rz q a :: rewriteShort tracked qs F t
    else rewriteShort tracked qs (Function.update F q (F q + a)) t
  | F, .z q :: t =>
    if tracked q then .z q :: rewriteShort tracked qs F t
    else rewriteShort tracked qs (Function.update F q (F q + AngleOps.piA)) t
  | F, .rx90 q p :: t =>
    .rx90 q (if tracked q then p else p + -F q) :: rewriteShort tracked qs F t
  | F, .i q :: t => .i q :: rewriteShort tracked qs F t
  | F, .cz a b :: t => .cz a b :: rewriteShort tracked qs F t

theorem short_tail_violates_prod (ρ : Fin 3 → ℝ) : ∃ l : List (Slot Bool Ang),
    (∀ s ∈ l, ∀ q ∈ s.qubits, q ∈ [false]) ∧
    prodA (Ang.sem ρ) (rewriteShort (fun _ => false) [false] (fun _ => 0) l)
      ≠ (-I) ^ countZ (fun _ => false) l • prodA (Ang.sem ρ) l := by
  refine ⟨[.rz false (.ofPi 2)], by simp [Slot.qubits], fun h => ?_⟩
  have hr : rewriteShort (fun _ => false) [false] (fun _ => 0) [.rz false (.ofPi 2)]
      = [.rx90 false (.ofPi 1), .rx90 false (.ofPi 1)] := by decide +kernel
  rw [hr] at h
  simp only [prodA, prodOp, countZ, List.map, Slot.map, slotOp, Ang.sem, Ang.ev_ofPi, pow_zero,
    one_smul, Matrix.one_mul, id, ← op1_mul] at h
  have h00 := congrFun (congrFun h (fun _ => false)) (fun _ => false)
  have ha : ∀ m : M1, op1 (Q := Bool) false m (fun _ => false) (fun _ => false) = m false false := by
    intro m; simp [op1, AgreeOff]
  rw [ha, ha] at h00
  have hs : (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) * (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) = 1/2 := by
    rw [← ofReal_mul, ← mul_inv, Real.mul_self_sqrt (by norm_num)]; norm_num
  have h1 : exp ((Real.pi : ℂ) * I) = -1 := exp_pi_mul_I
  have h2 : exp (-((Real.pi : ℂ) * I)) = -1 := by rw [exp_neg, h1]; norm_num
  simp only [Matrix.mul_apply, Fintype.sum_bool, rx90R, rzR, if_true, if_false, reduceCtorEq,
    Bool.false_eq_true] at h00
  push_cast at h00
  simp only [one_mul, neg_mul, mul_div_cancel_left₀ (Real.pi : ℂ) two_ne_zero, h1, h2] at h00
  push_cast at hs
  have : (0 : ℂ) = -1 := by linear_combination h00 - hs * (1 + I * I) - 1/2 * I_mul_I
  norm_num at this

#print axioms frameFree_prod
#print axioms frameFree_free
#print axioms frameFree_tracked
#print axioms identity_not_free
#print axioms short_tail_wrong
end Qaiji
