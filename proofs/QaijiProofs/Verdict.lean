import QaijiProofs.Register

/-! FR-01。程序、路径算符与判决函数。判决可以计算。定理与导出使用同一个函数。 -/

namespace Qaiji
open Complex Matrix

/-- `Q` 是比特标号，`A` 是角度类型。`T`、`C`、`E` 是不作解释的记号，依次表示测量目标、条件与
赋值。 -/
structure Gate (Q A : Type) where
  kind : Kind
  qubits : List Q
  params : List A
  deriving DecidableEq, Repr

inductive Node (Q A T C E : Type) where
  | gate (g : Gate Q A)
  | measure (q : Q) (target : T)
  | assign (e : E)
  | cond (c : C) (body : List (Gate Q A))
  deriving DecidableEq, Repr

inductive Level | exact | upToPhase
  deriving DecidableEq, Repr

/-- `D` 表示声明：经典寄存器与经典变量。 -/
structure Program (Q A T C E D : Type) where
  numQubits : ℕ
  decl : D
  nodes : List (Node Q A T C E)

/-- `winding a = some k` 表示 `a = 2πk`。 -/
class Winding (A : Type) where
  diff : A → A → A
  winding : A → Option ℤ

def Ang.winding (a : Ang) : Option ℤ :=
  if a.c0 = 0 ∧ a.c1 = 0 ∧ a.c2 = 0 ∧ (a.pi / 2).den = 1 then some (a.pi / 2).num else none
instance : Winding Ang := ⟨fun a b => a + -b, Ang.winding⟩

section Function
variable {Q A T C E D : Type} [DecidableEq Q] [DecidableEq A] [DecidableEq T] [DecidableEq C]
  [DecidableEq E] [DecidableEq D] [Winding A]

def Kind.isRotation : Kind → Bool
  | .RX | .RY | .RZ => true
  | _ => false

/-- `_gate_diff_exponent`：依次使用 R1 至 R4。 -/
def gateDiff (l r : Gate Q A) : Option ℤ :=
  if l = r then some 0
  else if ((l.kind = .CNOT ∧ r.kind = .CX) ∨ (l.kind = .CX ∧ r.kind = .CNOT))
      ∧ l.qubits = r.qubits ∧ l.params = r.params then some 0
  else match l.params, r.params with
    | [a], [b] =>
      if l.kind = r.kind ∧ l.kind.isRotation = true ∧ l.qubits = r.qubits
      then Winding.winding (Winding.diff b a) else none
    | [a], [] =>
      if l.kind.isRotation = true ∧ r.kind = .I ∧ l.qubits = r.qubits
      then Winding.winding a else none
    | [], [b] =>
      if r.kind.isRotation = true ∧ l.kind = .I ∧ l.qubits = r.qubits
      then Winding.winding b else none
    | _, _ => none

def bodyDiff : List (Gate Q A) → List (Gate Q A) → Option ℤ
  | [], [] => some 0
  | l :: ls, r :: rs =>
    match gateDiff l r, bodyDiff ls rs with
    | some a, some b => some (a + b)
    | _, _ => none
  | _, _ => none

/-- 无条件门的指数，以及是否有条件体的指数为奇数。 -/
def nodesDiff : List (Node Q A T C E) → List (Node Q A T C E) → Option (ℤ × Bool)
  | [], [] => some (0, false)
  | .gate g :: ls, .gate h :: rs =>
    match gateDiff g h, nodesDiff ls rs with
    | some a, some (k, o) => some (a + k, o)
    | _, _ => none
  | .measure q t :: ls, .measure q' t' :: rs =>
    if q = q' ∧ t = t' then nodesDiff ls rs else none
  | .assign e :: ls, .assign e' :: rs => if e = e' then nodesDiff ls rs else none
  | .cond c b :: ls, .cond c' b' :: rs =>
    if c = c' then
      match bodyDiff b b', nodesDiff ls rs with
      | some a, some (k, o) => some (k, o || a % 2 != 0)
      | _, _ => none
    else none
  | _, _ => none

/-- `check_preservation` 的判决。`none` 表示 `failed` 与 `unsupported`。 -/
def verdict (p q : Program Q A T C E D) : Option Level :=
  if p.numQubits = q.numQubits ∧ p.decl = q.decl then
    match nodesDiff p.nodes q.nodes with
    | some (k, odd) => some (if k % 2 = 0 ∧ odd = false then .exact else .upToPhase)
    | none => none
  else none

/-- 0.1.0 至 0.9.0 的汇总规则：全部指数计入同一个和。 -/
def oldDiff : List (Node Q A T C E) → List (Node Q A T C E) → Option ℤ
  | [], [] => some 0
  | .gate g :: ls, .gate h :: rs =>
    match gateDiff g h, oldDiff ls rs with
    | some a, some k => some (a + k)
    | _, _ => none
  | .measure q t :: ls, .measure q' t' :: rs => if q = q' ∧ t = t' then oldDiff ls rs else none
  | .assign e :: ls, .assign e' :: rs => if e = e' then oldDiff ls rs else none
  | .cond c b :: ls, .cond c' b' :: rs =>
    if c = c' then
      match bodyDiff b b', oldDiff ls rs with
      | some a, some k => some (a + k)
      | _, _ => none
    else none
  | _, _ => none
end Function

/-! ### 路径算符 -/

/-- 经典语义。定理对这些函数的每种取法都成立。 -/
structure Classical' (T C E S : Type) where
  write : T → Bool → S → S
  test : C → S → Bool
  assign : E → S → S

/-- 判决所用角度类型的解释。 -/
structure WindSem (A : Type) [Winding A] where
  ev : A → ℝ
  ev_diff : ∀ a b, ev (Winding.diff a b) = ev a - ev b
  winding_sound : ∀ a k, Winding.winding a = some k → ev a = 2 * Real.pi * k

variable {Q A T C E S : Type} [Fintype Q] [DecidableEq Q]

noncomputable def params (ev : A → ℝ) (l : List A) : Fin 3 → ℝ := fun k => (l.map ev).getD k 0

/-- 源门的算符。比特个数不符或两个比特相同的门，算符为 0。 -/
noncomputable def gateOp (ev : A → ℝ) (g : Gate Q A) : Op Q :=
  match g.qubits with
  | [q] => if g.kind.two then 0 else op1 q (mat1 (params ev g.params) (sourceMat g.kind))
  | [a, b] => if g.kind.two ∧ a ≠ b then op2 a b (mat2 (params ev g.params) (sourceMat g.kind))
      else 0
  | _ => 0

noncomputable def bodyOp (ev : A → ℝ) : List (Gate Q A) → Op Q
  | [] => 1
  | g :: t => bodyOp ev t * gateOp ev g

def proj (o : Bool) : M1 := fun i j => if i = o ∧ j = o then 1 else 0

/-- 一条路径的算符。`os` 按时间次序列出测量结果。结果个数不等于测量次数时，算符为 0。 -/
noncomputable def pathOp (ev : A → ℝ) (cl : Classical' T C E S) :
    List (Node Q A T C E) → List Bool → S → Op Q
  | [], [], _ => 1
  | [], _ :: _, _ => 0
  | .gate g :: t, os, σ => pathOp ev cl t os σ * gateOp ev g
  | .measure q tgt :: t, o :: os, σ => pathOp ev cl t os (cl.write tgt o σ) * op1 q (proj o)
  | .measure _ _ :: _, [], _ => 0
  | .assign e :: t, os, σ => pathOp ev cl t os (cl.assign e σ)
  | .cond c b :: t, os, σ =>
    pathOp ev cl t os σ * (if cl.test c σ then bodyOp ev b else 1)

/-! ### 规则 R1 至 R4 的算符形式 -/

theorem negOne_zpow_ne (k : ℤ) : ((-1 : ℂ) ^ k) * ((-1 : ℂ) ^ k) = 1 := by
  rw [← mul_zpow]; simp

theorem exp_wind (x : ℂ) (k : ℤ) :
    exp ((x + Real.pi * k) * I) = (-1) ^ k * exp (x * I) := by
  rw [add_mul, exp_add, show (Real.pi : ℂ) * k * I = k * (Real.pi * I) by ring, exp_int_mul,
    exp_pi_mul_I]; ring

theorem exp_wind_neg (x : ℂ) (k : ℤ) :
    exp ((x - Real.pi * k) * I) = (-1) ^ k * exp (x * I) := by
  have := exp_wind x (-k)
  rw [zpow_neg, ← inv_zpow, inv_neg_one] at this
  rw [← this]; congr 1; push_cast; ring

/-! 旋转门源矩阵的易读形式。 -/

theorem half_p0 (ρ : Fin 3 → ℝ) : (((Ang.scale (1/2) .p0).ev ρ : ℝ) : ℂ) = (ρ 0 : ℂ) / 2 := by
  rw [Ang.ev_scale]; simp only [Ang.ev, Ang.p0]; push_cast; ring

theorem quarter (ρ : Fin 3 → ℝ) : exp ((((Ang.ofPi (-1/2)).ev ρ : ℝ) : ℂ) * I) = -I := by
  rw [Ang.ev_ofPi, show (((-1/2 : ℚ) * Real.pi : ℝ) : ℂ) * I = -((Real.pi : ℂ) / 2 * I) by
    push_cast; ring, exp_neg, exp_pi_div_two_mul_I]; simp

theorem mat1_rx (ρ : Fin 3 → ℝ) : mat1 ρ (sourceMat .RX) = fun i j =>
    if i = j then Complex.cos ((ρ 0 : ℂ) / 2) else -I * Complex.sin ((ρ 0 : ℂ) / 2) := by
  ext i j; cases i <;> cases j <;>
    simp only [mat1, sourceMat, axisRot, LMat.get, bit, tw_ev, cosP_ev, sinP_ev, half_p0, quarter,
      List.getD_cons_zero, List.getD_cons_succ, Ang.ev_neg, Ang.ev_zero, if_true, if_false,
      Bool.false_eq_true, reduceCtorEq] <;> simp

theorem mat1_ry (ρ : Fin 3 → ℝ) : mat1 ρ (sourceMat .RY) = fun i j =>
    if i = j then Complex.cos ((ρ 0 : ℂ) / 2)
    else if i then Complex.sin ((ρ 0 : ℂ) / 2) else -Complex.sin ((ρ 0 : ℂ) / 2) := by
  ext i j; cases i <;> cases j <;>
    simp only [mat1, sourceMat, LMat.get, bit, tw_ev, cosP_ev, sinP_ev, half_p0,
      List.getD_cons_zero, List.getD_cons_succ, Ang.ev_zero, if_true, if_false,
      Bool.false_eq_true, reduceCtorEq] <;> simp

theorem mat1_rz0 (ρ : Fin 3 → ℝ) : mat1 ρ (sourceMat .RZ) = rzR (ρ 0) := by
  have h := mat1_rz ρ .p0
  rwa [show Ang.p0.ev ρ = ρ 0 by simp [Ang.ev, Ang.p0]] at h

/-- 旋转角增加 `2πk` 时，算符乘以 `(-1)^k`。 -/
theorem rotation_shift (K : Kind) (hK : K.isRotation = true) (ρ ρ' : Fin 3 → ℝ) (k : ℤ)
    (h : ρ' 0 = ρ 0 + 2 * Real.pi * k) :
    mat1 ρ' (sourceMat K) = (-1 : ℂ) ^ k • mat1 ρ (sourceMat K) := by
  have e1 : ((ρ' 0 : ℝ) : ℂ) / 2 = ρ 0 / 2 + Real.pi * k := by rw [h]; push_cast; ring
  have c1 : Complex.cos ((ρ' 0 : ℂ) / 2) = (-1) ^ k * Complex.cos ((ρ 0 : ℂ) / 2) := by
    have a := exp_wind ((ρ 0 : ℂ) / 2) k
    have b := exp_wind_neg (-((ρ 0 : ℂ) / 2)) k
    rw [Complex.cos, Complex.cos, e1, a,
      show -((ρ 0 : ℂ) / 2 + Real.pi * k) * I = (-((ρ 0 : ℂ) / 2) - Real.pi * k) * I by ring, b]
    ring
  have s1 : Complex.sin ((ρ' 0 : ℂ) / 2) = (-1) ^ k * Complex.sin ((ρ 0 : ℂ) / 2) := by
    have a := exp_wind ((ρ 0 : ℂ) / 2) k
    have b := exp_wind_neg (-((ρ 0 : ℂ) / 2)) k
    rw [Complex.sin, Complex.sin, e1, a,
      show -((ρ 0 : ℂ) / 2 + Real.pi * k) * I = (-((ρ 0 : ℂ) / 2) - Real.pi * k) * I by ring, b]
    ring
  cases K <;> simp [Kind.isRotation] at hK
  · ext i j
    rw [Matrix.smul_apply, mat1_rx, mat1_rx, smul_eq_mul]
    simp only [c1, s1]; split <;> ring
  · ext i j
    rw [Matrix.smul_apply, mat1_ry, mat1_ry, smul_eq_mul]
    simp only [c1, s1]; split
    · ring
    · split <;> ring
  · rw [mat1_rz0, mat1_rz0]; ext i j
    have a := exp_wind ((ρ 0 : ℂ) / 2) k
    have b := exp_wind_neg (-((ρ 0 : ℂ) / 2)) k
    cases i <;> cases j <;> simp [rzR, e1]
    · rw [neg_mul] at b; rw [← b]; congr 1; ring
    · rw [← a]

theorem rotation_zero (K : Kind) (hK : K.isRotation = true) (ρ : Fin 3 → ℝ) (h : ρ 0 = 0) :
    mat1 ρ (sourceMat K) = 1 := by
  cases K <;> simp [Kind.isRotation] at hK
  · rw [mat1_rx]; ext i j; simp [h, Matrix.one_apply]
  · rw [mat1_ry]; ext i j; simp [h, Matrix.one_apply]
  · rw [mat1_rz0]; ext i j; simp [h, rzR, Matrix.one_apply]

theorem mat1_I (ρ : Fin 3 → ℝ) : mat1 ρ (sourceMat .I) = 1 := by
  ext i j; cases i <;> cases j <;>
    simp [mat1, sourceMat, LMat.get, bit, Poly.one, Poly.ev_mono]

section Sound
variable [DecidableEq A] [DecidableEq T] [DecidableEq C] [DecidableEq E] [Winding A]
variable (sem : WindSem A)

theorem Kind.rot_one {K : Kind} (h : K.isRotation = true) : K.two = false := by
  cases K <;> simp_all [Kind.isRotation, Kind.two]

theorem gateDiff_sound (l r : Gate Q A) (k : ℤ) (h : gateDiff l r = some k) :
    gateOp sem.ev r = (-1 : ℂ) ^ k • gateOp sem.ev l := by
  obtain ⟨K, qs, ps⟩ := l
  obtain ⟨K', qs', ps'⟩ := r
  unfold gateDiff at h
  split at h
  · next e => cases h; rw [e]; simp
  split at h
  · next e =>
    cases h
    obtain ⟨hk, hq, hp⟩ := e
    simp only at hk hq hp
    subst hq; subst hp
    rcases hk with ⟨h1, h2⟩ | ⟨h1, h2⟩ <;> subst h1 <;> subst h2 <;> simp [gateOp, Kind.two, sourceMat]
  split at h
  · next a b ha hb =>
    simp only at ha hb; subst ha; subst hb
    split at h
    · next e =>
      obtain ⟨hk, hr, hq⟩ := e
      simp only at hk hr hq
      subst hk; subst hq
      have hw := sem.winding_sound _ _ h
      rw [sem.ev_diff] at hw
      have := rotation_shift K hr (params sem.ev [a]) (params sem.ev [b]) k
        (by simp [params]; linarith)
      match qs with
      | [] => simp [gateOp]
      | [q] => simp only [gateOp, Kind.rot_one hr, Bool.false_eq_true, if_false, this, op1_smul]
      | [a, b] => simp [gateOp, Kind.rot_one hr]
      | _ :: _ :: _ :: _ => simp [gateOp]
    · exact absurd h (by simp)
  · next a ha hb =>
    simp only at ha hb; subst ha; subst hb
    split at h
    · next e =>
      obtain ⟨hr, hk, hq⟩ := e
      simp only at hk hr hq
      subst hk; subst hq
      have hw := sem.winding_sound _ _ h
      have h0 := rotation_shift K hr (fun _ => 0) (params sem.ev [a]) k
        (by simp [params]; linarith)
      rw [rotation_zero K hr (fun _ => 0) rfl] at h0
      match qs with
      | [] => simp [gateOp]
      | [q] =>
        simp only [gateOp, Kind.rot_one hr, show Kind.I.two = false from rfl, Bool.false_eq_true,
          if_false, h0, op1_smul, mat1_I, smul_smul, negOne_zpow_ne, one_smul]
      | [a, b] => simp [gateOp, Kind.rot_one hr, show Kind.I.two = false from rfl]
      | _ :: _ :: _ :: _ => simp [gateOp]
    · exact absurd h (by simp)
  · next b ha hb =>
    simp only at ha hb; subst ha; subst hb
    split at h
    · next e =>
      obtain ⟨hr, hk, hq⟩ := e
      simp only at hk hr hq
      subst hk; subst hq
      have hw := sem.winding_sound _ _ h
      have h0 := rotation_shift K' hr (fun _ => 0) (params sem.ev [b]) k
        (by simp [params]; linarith)
      rw [rotation_zero K' hr (fun _ => 0) rfl] at h0
      match qs with
      | [] => simp [gateOp]
      | [q] =>
        simp only [gateOp, Kind.rot_one hr, show Kind.I.two = false from rfl, Bool.false_eq_true,
          if_false, h0, op1_smul, mat1_I]
      | [a, b] => simp [gateOp, Kind.rot_one hr, show Kind.I.two = false from rfl]
      | _ :: _ :: _ :: _ => simp [gateOp]
    · exact absurd h (by simp)
  · exact absurd h (by simp)

theorem bodyDiff_sound (l r : List (Gate Q A)) (k : ℤ) (h : bodyDiff l r = some k) :
    bodyOp sem.ev r = (-1 : ℂ) ^ k • bodyOp sem.ev l := by
  induction l generalizing r k with
  | nil => cases r <;> simp_all [bodyDiff]; subst h; simp [bodyOp]
  | cons g t ih =>
    cases r with
    | nil => simp [bodyDiff] at h
    | cons g' t' =>
      simp only [bodyDiff] at h
      split at h
      · next a b h1 h2 =>
        cases h
        rw [bodyOp, bodyOp, ih _ _ h2, gateDiff_sound sem _ _ _ h1, Matrix.smul_mul,
          Matrix.mul_smul, smul_smul, zpow_add₀ (by norm_num)]
        ring_nf
      · exact absurd h (by simp)

/-- 两个节点列表的每条路径只差一个符号。全部条件体的指数为偶数时，该符号等于无条件门的符号。 -/
theorem nodesDiff_sound (cl : Classical' T C E S) (l r : List (Node Q A T C E)) (k : ℤ) (o : Bool)
    (h : nodesDiff l r = some (k, o)) (os : List Bool) (σ : S) :
    ∃ s : ℤ, pathOp sem.ev cl r os σ = (-1 : ℂ) ^ s • pathOp sem.ev cl l os σ
      ∧ (o = false → s % 2 = k % 2) := by
  induction l generalizing r k o os σ with
  | nil =>
    cases r with
    | nil => simp [nodesDiff] at h; exact ⟨0, by simp, fun _ => by rw [← h.1]⟩
    | cons n t => simp [nodesDiff] at h
  | cons n t ih =>
    cases r with
    | nil => cases n <;> simp [nodesDiff] at h
    | cons n' t' =>
      cases n <;> cases n' <;> simp only [nodesDiff] at h <;> try (cases h; done)
      · next g g' =>
        split at h
        · next a k' o' h1 h2 =>
          simp only [Option.some.injEq, Prod.mk.injEq] at h
          obtain ⟨s, hs, hp⟩ := ih _ _ _ h2 os σ
          refine ⟨a + s, ?_, fun ho => ?_⟩
          · rw [pathOp, pathOp, hs, gateDiff_sound sem _ _ _ h1, Matrix.smul_mul, Matrix.mul_smul,
              smul_smul, zpow_add₀ (by norm_num)]; ring_nf
          · have := hp (by rw [h.2, ho]); omega
        · exact absurd h (by simp)
      · next q tg q' tg' =>
        split at h
        · next e =>
          obtain ⟨e1, e2⟩ := e; subst e1; subst e2
          cases os with
          | nil => exact ⟨k, by simp [pathOp], fun _ => rfl⟩
          | cons b os =>
            obtain ⟨s, hs, hp⟩ := ih _ _ _ h os (cl.write tg b σ)
            exact ⟨s, by rw [pathOp, pathOp, hs, Matrix.smul_mul], hp⟩
        · exact absurd h (by simp)
      · next e e' =>
        split at h
        · next he =>
          subst he
          obtain ⟨s, hs, hp⟩ := ih _ _ _ h os (cl.assign e σ)
          exact ⟨s, by rw [pathOp, pathOp, hs], hp⟩
        · exact absurd h (by simp)
      · next c b c' b' =>
        split at h
        · next hc =>
          subst hc
          split at h
          · next a k' o' h1 h2 =>
            simp only [Option.some.injEq, Prod.mk.injEq] at h
            obtain ⟨s, hs, hp⟩ := ih _ _ _ h2 os σ
            by_cases ht : cl.test c σ = true
            · refine ⟨a + s, ?_, fun ho => ?_⟩
              · rw [pathOp, pathOp, hs, if_pos ht, if_pos ht, bodyDiff_sound sem _ _ _ h1,
                  Matrix.smul_mul, Matrix.mul_smul, smul_smul, zpow_add₀ (by norm_num)]; ring_nf
              · rw [ho, Bool.or_eq_false_iff] at h
                have h3 : a % 2 = 0 := by simpa using h.2.2
                have := hp h.2.1; omega
            · refine ⟨s, ?_, fun ho => ?_⟩
              · rw [pathOp, pathOp, hs, if_neg ht, if_neg ht, Matrix.smul_mul]
              · rw [ho, Bool.or_eq_false_iff] at h
                have := hp h.2.1; omega
          · exact absurd h (by simp)
        · exact absurd h (by simp)

variable {D : Type} [DecidableEq D]

/-- FR-01 的 `EXACT`：全部路径算符相等。 -/
theorem verdict_exact (cl : Classical' T C E S) (p q : Program Q A T C E D)
    (h : verdict p q = some .exact) (os : List Bool) (σ : S) :
    pathOp sem.ev cl q.nodes os σ = pathOp sem.ev cl p.nodes os σ := by
  unfold verdict at h
  split at h
  · split at h
    · next k o hd =>
      split at h
      · next hk =>
        obtain ⟨s, hs, hp⟩ := nodesDiff_sound sem cl _ _ k o hd os σ
        have : Even s := Int.even_iff.mpr (by have := hp hk.2; omega)
        rw [hs, this.neg_one_zpow, one_smul]
      · exact absurd h (by simp)
    · exact absurd h (by simp)
  · exact absurd h (by simp)

/-- FR-01 的 `UP_TO_PHASE`：每个路径算符至多差一个符号。 -/
theorem verdict_passed (cl : Classical' T C E S) (p q : Program Q A T C E D) (v : Level)
    (h : verdict p q = some v) (os : List Bool) (σ : S) :
    pathOp sem.ev cl q.nodes os σ = pathOp sem.ev cl p.nodes os σ
      ∨ pathOp sem.ev cl q.nodes os σ = -pathOp sem.ev cl p.nodes os σ := by
  unfold verdict at h
  split at h
  · split at h
    · next k o hd =>
      obtain ⟨s, hs, _⟩ := nodesDiff_sound sem cl _ _ k o hd os σ
      rcases Int.even_or_odd s with he | ho
      · left; rw [hs, he.neg_one_zpow, one_smul]
      · right; rw [hs, ho.neg_one_zpow, neg_one_smul]
    · exact absurd h (by simp)
  · exact absurd h (by simp)
end Sound

#print axioms verdict_exact
#print axioms verdict_passed
end Qaiji
