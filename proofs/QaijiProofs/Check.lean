import QaijiProofs.Data
import Mathlib.Analysis.SpecialFunctions.Trigonometric.Basic
import Mathlib.Analysis.SpecialFunctions.Complex.Circle
import Mathlib.Data.Matrix.Mul
import Mathlib.LinearAlgebra.Matrix.Kronecker

/-! 模板检查器与它的可靠性证明。检查器用 `Poly` 计算。可靠性只证明一次。此后，每个模板的检查都是
一次内核计算。 -/

namespace Qaiji
open Complex Matrix

/-! ### 解释 -/

noncomputable def Ang.ev (ρ : Fin 3 → ℝ) (a : Ang) : ℝ :=
  a.pi * Real.pi + a.c0 * ρ 0 + a.c1 * ρ 1 + a.c2 * ρ 2

noncomputable def Term.ev (ρ : Fin 3 → ℝ) (t : Term) : ℂ :=
  (t.coef : ℂ) * exp ((t.ang.ev ρ : ℂ) * I)

noncomputable def Poly.ev (ρ : Fin 3 → ℝ) (p : Poly) : ℂ := (p.map (Term.ev ρ)).sum

variable (ρ : Fin 3 → ℝ)

@[simp] theorem Ang.ev_add (a b : Ang) : (a + b).ev ρ = a.ev ρ + b.ev ρ := by
  show Ang.ev ρ ⟨_, _, _, _⟩ = _; simp [Ang.ev]; ring
@[simp] theorem Ang.ev_neg (a : Ang) : (-a).ev ρ = -a.ev ρ := by
  show Ang.ev ρ ⟨_, _, _, _⟩ = _; simp [Ang.ev]; ring
@[simp] theorem Ang.ev_zero : (0 : Ang).ev ρ = 0 := by
  show Ang.ev ρ ⟨_, _, _, _⟩ = _; simp [Ang.ev]
@[simp] theorem Ang.ev_ofPi (q : ℚ) : (Ang.ofPi q).ev ρ = q * Real.pi := by
  simp [Ang.ev, Ang.ofPi]
@[simp] theorem Ang.ev_scale (q : ℚ) (a : Ang) : (a.scale q).ev ρ = q * a.ev ρ := by
  simp [Ang.ev, Ang.scale]; ring

theorem exp_int_pi (k : ℤ) : exp ((k * Real.pi : ℂ) * I) = if k % 2 = 0 then 1 else -1 := by
  have h : exp ((k * Real.pi : ℂ) * I) = (-1) ^ k := by
    rw [mul_assoc, exp_int_mul, exp_pi_mul_I]
  rw [h]
  split
  · exact Even.neg_one_zpow (Int.even_iff.mpr ‹_›)
  · exact Odd.neg_one_zpow (Int.odd_iff.mpr (by omega))

namespace Poly

@[simp] theorem ev_nil : ev ρ [] = 0 := rfl
@[simp] theorem ev_cons (t : Term) (p : Poly) : ev ρ (t :: p) = t.ev ρ + ev ρ p := by simp [ev]

theorem ev_reduce (t : Term) : (reduce t).ev ρ = t.ev ρ := by
  have h : t.ang.ev ρ = ({ t.ang with pi := t.ang.pi - ⌊t.ang.pi⌋ } : Ang).ev ρ
      + ⌊t.ang.pi⌋ * Real.pi := by simp only [Ang.ev]; push_cast; ring
  have e := exp_int_pi ⌊t.ang.pi⌋
  unfold Term.ev reduce
  rw [h]; push_cast
  rw [add_mul, exp_add, e]
  split <;> simp

theorem ev_insert (t : Term) (p : Poly) : ev ρ (insert t p) = t.ev ρ + ev ρ p := by
  induction p with
  | nil => unfold insert; split <;> simp_all [Term.ev]
  | cons u p ih =>
    unfold insert
    split
    · next h =>
      split
      · next h0 =>
        have : (t.coef : ℂ) = -u.coef := by
          have : t.coef = -u.coef := by linarith
          rw [this]; push_cast; ring
        simp [Term.ev, h, this]
      · simp [Term.ev, h]; ring
    · simp [ih]; ring

theorem ev_add (p q : Poly) : ev ρ (add p q) = ev ρ p + ev ρ q := by
  induction p with
  | nil => simp [add]
  | cons t p ih =>
    have : add (t :: p) q = insert t (add p q) := rfl
    rw [this, ev_insert, ih, ev_cons]; ring

theorem ev_mulTerm (t u : Term) : (mulTerm t u).ev ρ = t.ev ρ * u.ev ρ := by
  unfold mulTerm; rw [ev_reduce]; simp [Term.ev, add_mul, exp_add]; ring

theorem ev_mul (p q : Poly) : ev ρ (mul p q) = ev ρ p * ev ρ q := by
  induction p with
  | nil => simp [mul]
  | cons t p ih =>
    have h : mul (t :: p) q = add (q.map (mulTerm t)) (mul p q) := rfl
    have h' : ev ρ (q.map (mulTerm t)) = t.ev ρ * ev ρ q := by
      clear ih h
      induction q with
      | nil => simp
      | cons u q ihq => simp [ihq, ev_mulTerm]; ring
    rw [h, ev_add, h', ih, ev_cons]; ring

theorem ev_norm (p : Poly) : ev ρ (norm p) = ev ρ p := by
  unfold norm; rw [ev_add]
  induction p with
  | nil => simp
  | cons t p ih => simp only [List.map_cons, ev_cons, ev_reduce, ev_nil, add_zero] at *; rw [ih]

theorem ev_neg (p : Poly) : ev ρ (neg p) = -ev ρ p := by
  induction p with
  | nil => simp [neg]
  | cons t p ih =>
    have : neg (t :: p) = { t with coef := -t.coef } :: neg p := rfl
    rw [this, ev_cons, ih, ev_cons]; simp [Term.ev]; ring

theorem ev_mono (c : ℚ) (a : Ang) : ev ρ (mono c a) = c * exp ((a.ev ρ : ℂ) * I) := by
  simp [mono, Term.ev]

theorem ev_eq_of_check {p q : Poly} (h : isZero (add p (neg q)) = true) : ev ρ p = ev ρ q := by
  have h0 : norm (add p (neg q)) = [] := by simpa [isZero] using h
  have := ev_norm ρ (add p (neg q))
  rw [h0, ev_add, ev_neg, ev_nil] at this
  linear_combination -this

end Poly

/-! ### 两条线上的局部算符，下标为 `(qubits[0], qubits[1])` -/

abbrev W := Bool × Bool
abbrev M1 := Matrix Bool Bool ℂ
abbrev M2 := Matrix W W ℂ

def bit (b : Bool) : ℕ := if b then 1 else 0

/-- 列表矩阵的矩阵元。 -/
def LMat.get (m : LMat) (i j : ℕ) : Poly := (m.getD i []).getD j []

noncomputable def mat1 (m : LMat) : M1 := fun i j => (m.get (bit i) (bit j)).ev ρ
noncomputable def mat2 (m : LMat) : M2 :=
  fun i j => (m.get (2 * bit i.1 + bit i.2) (2 * bit j.1 + bit j.2)).ev ρ

/-- 单比特 RX90 槽的数据矩阵。 -/
def rx90Mat (a : Ang) : LMat := axisRot (.ofPi (1/4)) a

/-- 局部比特对中，线 `q` 上的单比特算符。 -/
def place (q : Bool) (m : M1) : M2 :=
  fun i j => if q then (if i.1 = j.1 then m i.2 j.2 else 0)
    else (if i.2 = j.2 then m i.1 j.1 else 0)

def czLoc : M2 := fun i j => if i = j then (if i = (true, true) then -1 else 1) else 0

noncomputable def slotLoc : Slot Bool Ang → M2
  | .i _ => 1
  | .z q => place q (mat1 ρ (sourceMat .Z))
  | .rz q a => place q (mat1 ρ (rzMat a))
  | .rx90 q a => place q (mat1 ρ (rx90Mat a))
  | .cz _ _ => czLoc

/-- 按时间次序相乘：后面的槽从左侧作用。 -/
noncomputable def prodLoc : List (Slot Bool Ang) → M2
  | [] => 1
  | s :: t => prodLoc t * slotLoc ρ s

/-! ### 检查器 -/

structure V4 where
  ff : Poly
  ft : Poly
  tf : Poly
  tt : Poly

noncomputable def V4.ev (v : V4) : W → ℂ
  | (false, false) => v.ff.ev ρ
  | (false, true) => v.ft.ev ρ
  | (true, false) => v.tf.ev ρ
  | (true, true) => v.tt.ev ρ

def lin2 (m : LMat) (i : ℕ) (x y : Poly) : Poly :=
  Poly.add (Poly.mul (m.get i 0) x) (Poly.mul (m.get i 1) y)

def apply1 (q : Bool) (m : LMat) (v : V4) : V4 :=
  if q then ⟨lin2 m 0 v.ff v.ft, lin2 m 1 v.ff v.ft, lin2 m 0 v.tf v.tt, lin2 m 1 v.tf v.tt⟩
  else ⟨lin2 m 0 v.ff v.tf, lin2 m 0 v.ft v.tt, lin2 m 1 v.ff v.tf, lin2 m 1 v.ft v.tt⟩

def step (v : V4) : Slot Bool Ang → V4
  | .i _ => v
  | .z q => apply1 q (sourceMat .Z) v
  | .rz q a => apply1 q (rzMat a) v
  | .rx90 q a => apply1 q (rx90Mat a) v
  | .cz _ _ => ⟨v.ff, v.ft, v.tf, v.tt.neg⟩

def basis : W → V4
  | (false, false) => ⟨Poly.one, [], [], []⟩
  | (false, true) => ⟨[], Poly.one, [], []⟩
  | (true, false) => ⟨[], [], Poly.one, []⟩
  | (true, true) => ⟨[], [], [], Poly.one⟩

def runSlots (l : List (Slot Bool Ang)) (v : V4) : V4 := l.foldl step v

theorem lin2_ev (m : LMat) (i : ℕ) (x y : Poly) :
    (lin2 m i x y).ev ρ = (m.get i 0).ev ρ * x.ev ρ + (m.get i 1).ev ρ * y.ev ρ := by
  simp [lin2, Poly.ev_add, Poly.ev_mul]

theorem apply1_ev (q : Bool) (m : LMat) (v : V4) :
    (apply1 q m v).ev ρ = place q (mat1 ρ m) *ᵥ v.ev ρ := by
  funext ⟨a, b⟩
  cases q <;> cases a <;> cases b <;>
    simp [apply1, V4.ev, place, mat1, bit, Matrix.mulVec, dotProduct, Fintype.sum_prod_type,
      lin2_ev, add_comm]

theorem step_ev (v : V4) (s : Slot Bool Ang) : (step v s).ev ρ = slotLoc ρ s *ᵥ v.ev ρ := by
  cases s with
  | i q => simp [step, slotLoc]
  | z q => exact apply1_ev ρ q _ v
  | rz q a => exact apply1_ev ρ q _ v
  | rx90 q a => exact apply1_ev ρ q _ v
  | cz a b =>
    funext ⟨a, b⟩
    cases a <;> cases b <;>
      simp [step, slotLoc, czLoc, V4.ev, Matrix.mulVec, dotProduct, Fintype.sum_prod_type,
        Poly.ev_neg]

theorem runSlots_ev (l : List (Slot Bool Ang)) (v : V4) :
    (runSlots l v).ev ρ = prodLoc ρ l *ᵥ v.ev ρ := by
  induction l generalizing v with
  | nil => simp [runSlots, prodLoc]
  | cons s t ih =>
    have : runSlots (s :: t) v = runSlots t (step v s) := rfl
    rw [this, ih, step_ev, prodLoc, Matrix.mulVec_mulVec]

theorem basis_ev (w : W) : (basis w).ev ρ = Pi.single w 1 := by
  obtain ⟨a, b⟩ := w
  funext ⟨c, d⟩
  cases a <;> cases b <;> cases c <;> cases d <;>
    simp [basis, V4.ev, Poly.one, Poly.ev_mono, Pi.single_apply]

/-! ### 代入分支条件 -/

def Ang.sub1 (a : Ang) : Cond → Ang
  | .zero 0 => { a with c0 := 0 }
  | .zero 1 => { a with c1 := 0 }
  | .zero 2 => { a with c2 := 0 }
  | .eqPi 0 q => { a with c0 := 0, pi := a.pi + a.c0 * q }
  | .eqPi 1 q => { a with c1 := 0, pi := a.pi + a.c1 * q }
  | .eqPi 2 q => { a with c2 := 0, pi := a.pi + a.c2 * q }
  | _ => a

def Cond.holds : Cond → Prop
  | .zero k => ρ k = 0
  | .eqPi k q => ρ k = q * Real.pi
  | .nonzero k => ρ k ≠ 0
  | .generic k => ρ k ≠ 0 ∧ ρ k ≠ (1/2 : ℚ) * Real.pi ∧ ρ k ≠ (-1/2 : ℚ) * Real.pi

def Ang.subst (cs : List Cond) (a : Ang) : Ang := cs.foldl Ang.sub1 a

theorem Ang.ev_sub1 (a : Ang) (c : Cond) (h : c.holds ρ) : (a.sub1 c).ev ρ = a.ev ρ := by
  unfold Ang.sub1; split <;> simp_all [Cond.holds, Ang.ev] <;> ring

theorem Ang.ev_subst (cs : List Cond) (a : Ang) (h : ∀ c ∈ cs, c.holds ρ) :
    (a.subst cs).ev ρ = a.ev ρ := by
  induction cs generalizing a with
  | nil => rfl
  | cons c cs ih =>
    have : Ang.subst (c :: cs) a = Ang.subst cs (a.sub1 c) := rfl
    rw [this, ih _ (fun d hd => h d (by simp [hd])), Ang.ev_sub1 ρ a c (h c (by simp))]

def Poly.subst (cs : List Cond) (p : Poly) : Poly := p.map fun t => { t with ang := t.ang.subst cs }

theorem Poly.ev_subst (cs : List Cond) (p : Poly) (h : ∀ c ∈ cs, c.holds ρ) :
    (p.subst cs).ev ρ = p.ev ρ := by
  induction p with
  | nil => rfl
  | cons t p ih =>
    have : Poly.subst cs (t :: p) = { t with ang := t.ang.subst cs } :: Poly.subst cs p := rfl
    rw [this, Poly.ev_cons, ih, Poly.ev_cons]; simp [Term.ev, Ang.ev_subst ρ cs t.ang h]

/-! ### 检查一种形式 -/

def Kind.two : Kind → Bool
  | .CNOT | .CX | .CZ | .SWAP | .ISWAP | .SQISWAP => true
  | _ => false

def ix (w : W) : ℕ := 2 * bit w.1 + bit w.2

/-- 源门在局部比特对上的矩阵元。单比特门作用于 `qubits[0]`。 -/
def srcEntry (k : Kind) (i j : W) : Poly :=
  if k.two then (sourceMat k).get (ix i) (ix j)
  else if i.2 = j.2 then (sourceMat k).get (bit i.1) (bit j.1) else []

noncomputable def srcLoc (k : Kind) : M2 :=
  if k.two then mat2 ρ (sourceMat k) else place false (mat1 ρ (sourceMat k))

theorem srcEntry_ev (k : Kind) (i j : W) : (srcEntry k i j).ev ρ = srcLoc ρ k i j := by
  unfold srcEntry srcLoc
  split
  · rfl
  · simp only [place, mat1]; split <;> simp_all

def entryOk (cs : List Cond) (δ : Ang) (src out : Poly) : Bool :=
  Poly.isZero (Poly.add ((tw 1 δ src).subst cs) (out.subst cs).neg)

def colOk (f : Form) (j : W) : Bool :=
  let v := runSlots f.slots (basis j)
  entryOk f.conds f.phase (srcEntry f.kind (false, false) j) v.ff &&
  entryOk f.conds f.phase (srcEntry f.kind (false, true) j) v.ft &&
  entryOk f.conds f.phase (srcEntry f.kind (true, false) j) v.tf &&
  entryOk f.conds f.phase (srcEntry f.kind (true, true) j) v.tt

def Form.ok (f : Form) : Bool :=
  colOk f (false, false) && colOk f (false, true) && colOk f (true, false) && colOk f (true, true)

theorem tw_ev (c : ℚ) (a : Ang) (p : Poly) :
    (tw c a p).ev ρ = c * exp ((a.ev ρ : ℂ) * I) * p.ev ρ := by
  induction p with
  | nil => simp [tw]
  | cons t p ih =>
    have : tw c a (t :: p) = ⟨c * t.coef, a + t.ang⟩ :: tw c a p := rfl
    rw [this, Poly.ev_cons, ih, Poly.ev_cons]; simp [Term.ev, add_mul, exp_add]; ring

theorem entryOk_ev {cs : List Cond} {δ : Ang} {src out : Poly} (hc : ∀ c ∈ cs, c.holds ρ)
    (h : entryOk cs δ src out = true) :
    out.ev ρ = exp ((δ.ev ρ : ℂ) * I) * src.ev ρ := by
  have := Poly.ev_eq_of_check ρ h
  rw [Poly.ev_subst ρ cs _ hc, Poly.ev_subst ρ cs _ hc, tw_ev] at this
  simpa using this.symm

/-- 检查器的可靠性：对满足分支条件的全部实参数，槽的乘积等于源门乘以登记相位。 -/
theorem Form.ok_sound (f : Form) (h : f.ok = true) (hc : ∀ c ∈ f.conds, c.holds ρ) :
    prodLoc ρ f.slots = exp ((f.phase.ev ρ : ℂ) * I) • srcLoc ρ f.kind := by
  have col : ∀ j, colOk f j = true := by
    simp only [Form.ok, Bool.and_eq_true] at h
    rintro ⟨a, b⟩; cases a <;> cases b <;> tauto
  ext i j
  have hv := congrFun (runSlots_ev ρ f.slots (basis j)) i
  rw [basis_ev, Matrix.mulVec_single_one] at hv
  have hj := col j
  simp only [colOk, Bool.and_eq_true] at hj
  simp only [Matrix.col_apply] at hv
  rw [← hv, Matrix.smul_apply, ← srcEntry_ev, smul_eq_mul]
  obtain ⟨a, b⟩ := i
  cases a <;> cases b
  · exact entryOk_ev ρ hc hj.1.1.1
  · exact entryOk_ev ρ hc hj.1.1.2
  · exact entryOk_ev ρ hc hj.1.2
  · exact entryOk_ev ρ hc hj.2

end Qaiji
