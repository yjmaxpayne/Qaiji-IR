import QaijiProofs.Verdict

/-! FR-01 的负控。 -/

namespace Qaiji
open Complex Matrix

theorem Ang.winding_sound (a : Ang) (k : ℤ) (h : a.winding = some k) (ρ : Fin 3 → ℝ) :
    a.ev ρ = 2 * Real.pi * k := by
  unfold Ang.winding at h
  split at h
  · next e =>
    obtain ⟨h0, h1, h2, hd⟩ := e
    cases h
    have : (a.pi / 2 : ℚ) = ((a.pi / 2).num : ℚ) := (Rat.den_eq_one_iff _).mp hd |>.symm
    have hp : a.pi = 2 * ((a.pi / 2).num : ℚ) := by linarith
    have hr : (a.pi : ℝ) = 2 * (((a.pi / 2).num : ℤ) : ℝ) := by exact_mod_cast hp
    simp only [Ang.ev, h0, h1, h2]; rw [hr]; push_cast; ring
  · exact absurd h (by simp)

noncomputable def Ang.windSem (ρ : Fin 3 → ℝ) : WindSem Ang where
  ev := Ang.ev ρ
  ev_diff a b := by show Ang.ev ρ (a + -b) = _; rw [Ang.ev_add, Ang.ev_neg]; ring
  winding_sound a k h := Ang.winding_sound a k h ρ

noncomputable instance : Winding ℝ where
  diff a b := a - b
  winding a := by
    classical
    exact if h : ∃ k : ℤ, a = 2 * Real.pi * k then some h.choose else none

/-- 判决定理用于任意实参数时，采用这个解释。 -/
noncomputable def realWind : WindSem ℝ where
  ev := id
  ev_diff _ _ := rfl
  winding_sound a k h := by
    simp only [Winding.winding] at h
    split at h
    · next e => cases h; exact e.choose_spec
    · exact absurd h (by simp)

/-! 同一条件出现两次。两次之间，程序重新测量并写入该条件位。 -/

abbrev N := Node Bool Ang Unit Unit Empty
def turn : Gate Bool Ang := ⟨.RZ, [true], [.ofPi 2]⟩
def idle : Gate Bool Ang := ⟨.I, [true], []⟩
def flip : Gate Bool Ang := ⟨.X, [false], []⟩
def twice (g : Gate Bool Ang) : List N :=
  [.measure false (), .cond () [g], .gate flip, .measure false (), .cond () [g]]

def oneBit : Classical' Unit Unit Empty Bool := ⟨fun _ o _ => o, fun _ s => s, fun e _ => e.elim⟩

/-- 0.9.0 的规则报告总指数为偶数。 -/
theorem old_even : oldDiff (twice turn) (twice idle) = some 2 := by decide +kernel
/-- 0.9.1 的规则报告有条件体的指数为奇数。 -/
theorem new_odd : nodesDiff (twice turn) (twice idle) = some (0, true) := by decide +kernel

def flipM : M1 := fun i j => if i = j then 0 else 1

theorem mat_X (ρ : Fin 3 → ℝ) : mat1 ρ (sourceMat .X) = flipM := by
  ext i j; cases i <;> cases j <;> simp [mat1, sourceMat, LMat.get, bit, Poly.one, Poly.ev_mono, flipM]

/-- 路径 `(0, 1)` 的算符变号，且该算符不为 0。所以 0.9.0 的规则不可靠。
有的模型对相同条件只求值一次。同一个程序也否定这种模型。 -/
theorem old_rule_unsound (ρ : Fin 3 → ℝ) :
    pathOp (Ang.ev ρ) oneBit (twice idle) [false, true] false
      ≠ pathOp (Ang.ev ρ) oneBit (twice turn) [false, true] false := by
  have hx : gateOp (Ang.ev ρ) flip = op1 false flipM := by
    simp only [gateOp, flip, Kind.two, Bool.false_eq_true, if_false, mat_X]
  have hs : gateOp (Ang.ev ρ) idle = (-1 : ℂ) ^ (1 : ℤ) • gateOp (Ang.ev ρ) turn := by
    have h : gateDiff turn idle = some 1 := by decide +kernel
    exact gateDiff_sound (Ang.windSem ρ) turn idle 1 h
  have hi : gateOp (Ang.ev ρ) idle = 1 := by
    simp only [gateOp, idle, Kind.two, Bool.false_eq_true, if_false, mat1_I, op1_one]
  have ht : gateOp (Ang.ev ρ) turn = -1 := by
    rw [hi] at hs; rw [hs]; simp
  let m : M1 := proj true * flipM * proj false
  have h1 : pathOp (Ang.ev ρ) oneBit (twice idle) [false, true] false = op1 false m := by
    simp [twice, pathOp, oneBit, bodyOp, hi, hx, m, op1_mul, Matrix.mul_assoc]
  have h2 : pathOp (Ang.ev ρ) oneBit (twice turn) [false, true] false = -op1 false m := by
    simp [twice, pathOp, oneBit, bodyOp, ht, hx, m, op1_mul, Matrix.mul_assoc]
  have hm : m true false = 1 := by simp [m, Matrix.mul_apply, proj, flipM]
  have he : op1 false m (fun q => !q) (fun _ => false) = 1 := by
    rw [op1, if_pos (by intro r hr; cases r <;> simp_all)]; exact hm
  rw [h1, h2]
  intro h
  have := congrFun (congrFun h (fun q => !q)) (fun _ => false)
  rw [Matrix.neg_apply, he] at this
  norm_num at this

section
variable {Q A T C E D : Type} [DecidableEq Q] [DecidableEq A] [DecidableEq T] [DecidableEq C]
  [DecidableEq E] [DecidableEq D] [Winding A]

def oldVerdict (p q : Program Q A T C E D) : Option Level :=
  if p.numQubits = q.numQubits ∧ p.decl = q.decl then
    (oldDiff p.nodes q.nodes).map fun k => if k % 2 = 0 then .exact else .upToPhase
  else none

/-- 无条件门的指数。每个条件体另有一项，记录它的条件与指数。 -/
def bodyExps : List (Node Q A T C E) → List (Node Q A T C E) → Option (ℤ × List (C × ℤ))
  | [], [] => some (0, [])
  | .gate g :: ls, .gate h :: rs =>
    match gateDiff g h, bodyExps ls rs with
    | some a, some (k, cs) => some (a + k, cs)
    | _, _ => none
  | .measure q t :: ls, .measure q' t' :: rs => if q = q' ∧ t = t' then bodyExps ls rs else none
  | .assign e :: ls, .assign e' :: rs => if e = e' then bodyExps ls rs else none
  | .cond c b :: ls, .cond c' b' :: rs =>
    if c = c' then
      match bodyDiff b b', bodyExps ls rs with
      | some a, some (k, cs) => some (k, (c, a) :: cs)
      | _, _ => none
    else none
  | _, _ => none

/-- 错误模型：条件文本相同的条件体合并为一组，每组只有一个指数。 -/
def mergedVerdict (p q : Program Q A T C E D) : Option Level :=
  if p.numQubits = q.numQubits ∧ p.decl = q.decl then
    (bodyExps p.nodes q.nodes).map fun (k, cs) =>
      if k % 2 = 0 ∧ ∀ c ∈ cs.map Prod.fst,
          ((cs.filter fun e => e.1 = c).map Prod.snd).sum % 2 = 0
      then .exact else .upToPhase
  else none
end

def twiceProg (g : Gate Bool Ang) : Program Bool Ang Unit Unit Empty Unit := ⟨2, (), twice g⟩

theorem old_verdict_unsound : ∃ p q : Program Bool Ang Unit Unit Empty Unit,
    oldVerdict p q = some .exact ∧ ∀ ρ : Fin 3 → ℝ, ∃ os σ,
      pathOp (Ang.ev ρ) oneBit q.nodes os σ ≠ pathOp (Ang.ev ρ) oneBit p.nodes os σ :=
  ⟨twiceProg turn, twiceProg idle, by decide +kernel, fun ρ => ⟨_, _, old_rule_unsound ρ⟩⟩

theorem merged_verdict_unsound : ∃ p q : Program Bool Ang Unit Unit Empty Unit,
    mergedVerdict p q = some .exact ∧ ∀ ρ : Fin 3 → ℝ, ∃ os σ,
      pathOp (Ang.ev ρ) oneBit q.nodes os σ ≠ pathOp (Ang.ev ρ) oneBit p.nodes os σ :=
  ⟨twiceProg turn, twiceProg idle, by decide +kernel, fun ρ => ⟨_, _, old_rule_unsound ρ⟩⟩

/-- 正例：两个条件体之间，程序再次写入条件位。 -/
theorem twice_verdict : verdict (twiceProg turn) (twiceProg idle) = some .upToPhase := by
  decide +kernel

/-- R3 对 RX90 的轴相位不成立：轴转一整圈时，算符不变。 -/
theorem r3_wrong_for_rx90 : ∃ ρ ρ' : Fin 3 → ℝ, ρ' 0 = ρ 0 + 2 * Real.pi * (1 : ℤ) ∧
    mat1 ρ' (sourceMat .RX90) ≠ (-1 : ℂ) ^ (1 : ℤ) • mat1 ρ (sourceMat .RX90) := by
  refine ⟨fun _ => 0, fun _ => 2 * Real.pi, by simp, fun h => ?_⟩
  have e : ∀ ρ : Fin 3 → ℝ, mat1 ρ (sourceMat .RX90) = rx90R (Ang.p0.ev ρ) := fun ρ => mat1_rx90 ρ .p0
  rw [e, e] at h
  have h0 := congrFun (congrFun h false) false
  have hne : ((Real.sqrt 2 : ℝ) : ℂ) ≠ 0 := by
    exact_mod_cast (Real.sqrt_pos.mpr (by norm_num : (0:ℝ) < 2)).ne'
  simp [rx90R] at h0
  exact hne (by simpa using (self_eq_neg.mp h0))

/-- 最后一个轴相位为 0 时，RY 模板不等于 RY。角度 π 属于一般分支。 -/
theorem badRY_wrong : ∃ ρ : Fin 3 → ℝ, (∀ c ∈ badRY.conds, c.holds ρ) ∧
    prod1 ρ badRY.slots ≠ mat1 ρ (sourceMat .RY) := by
  refine ⟨fun _ => Real.pi, ?_, fun h => ?_⟩
  · have := Real.pi_pos
    simp only [badRY, List.mem_singleton, forall_eq, Cond.holds]
    refine ⟨this.ne', ?_, ?_⟩ <;> push_cast <;> intro h <;> linarith
  · rw [mat1_ry] at h
    have h0 := congrFun (congrFun h false) false
    have hs : (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) * (((Real.sqrt 2)⁻¹ : ℝ) : ℂ) = 1/2 := by
      rw [← ofReal_mul, ← mul_inv, Real.mul_self_sqrt (by norm_num)]; norm_num
    have h1 : exp (-((Real.pi : ℂ) / 2 * I)) = -I := by rw [exp_neg, exp_pi_div_two_mul_I]; simp
    have h2 : exp ((Real.pi : ℂ) / 2 * I) = I := exp_pi_div_two_mul_I
    have hp : Ang.p0.ev (fun _ => Real.pi) = Real.pi := by simp [Ang.ev, Ang.p0]
    have hc : Complex.cos ((Real.pi : ℂ) / 2) = 0 := Complex.cos_pi_div_two
    simp [badRY, prod1, slot1, rx90R, rzR, Matrix.mul_apply, hp, h1, h2, hc] at h0
    push_cast at hs
    have : I = 0 := by
      linear_combination -h0 - 2 * I * hs
        + ((Real.sqrt 2 : ℝ) : ℂ)⁻¹ * ((Real.sqrt 2 : ℝ) : ℂ)⁻¹ * I * I_mul_I
    exact I_ne_zero this

#print axioms badRY_wrong
#print axioms old_rule_unsound
#print axioms r3_wrong_for_rx90
#print axioms realWind
end Qaiji
