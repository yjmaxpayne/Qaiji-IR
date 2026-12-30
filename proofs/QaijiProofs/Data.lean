import Mathlib.Data.Rat.Floor
import Mathlib.Data.Fin.VecNotation

/-! 可计算的数据：角度、相位多项式、槽、模板与源门。
本文件不含 `noncomputable`。定理与导出读取同一份定义。 -/

namespace Qaiji

/-- `pi * π + c0 * p0 + c1 * p1 + c2 * p2`。 -/
structure Ang where
  pi : ℚ := 0
  c0 : ℚ := 0
  c1 : ℚ := 0
  c2 : ℚ := 0
  deriving DecidableEq, Repr

namespace Ang
instance : Zero Ang := ⟨{}⟩
instance : Add Ang := ⟨fun a b => ⟨a.pi + b.pi, a.c0 + b.c0, a.c1 + b.c1, a.c2 + b.c2⟩⟩
instance : Neg Ang := ⟨fun a => ⟨-a.pi, -a.c0, -a.c1, -a.c2⟩⟩
def scale (r : ℚ) (a : Ang) : Ang := ⟨r * a.pi, r * a.c0, r * a.c1, r * a.c2⟩
def ofPi (q : ℚ) : Ang := { pi := q }
def p0 : Ang := { c0 := 1 }
def p1 : Ang := { c1 := 1 }
def p2 : Ang := { c2 := 1 }
end Ang

/-- `coef * exp (i * ang)`。 -/
structure Term where
  coef : ℚ
  ang : Ang
  deriving DecidableEq, Repr

/-- 有限个项之和。每种门的每个矩阵元都有这种形式。 -/
abbrev Poly := List Term

namespace Poly
/-- 把 π 的系数移入 `[0, 1)`，并把符号并入 `coef`。 -/
def reduce (t : Term) : Term :=
  let k := ⌊t.ang.pi⌋
  { coef := if k % 2 = 0 then t.coef else -t.coef, ang := { t.ang with pi := t.ang.pi - k } }

def insert (t : Term) : Poly → Poly
  | [] => if t.coef = 0 then [] else [t]
  | u :: p =>
    if u.ang = t.ang then
      (if u.coef + t.coef = 0 then p else { u with coef := u.coef + t.coef } :: p)
    else u :: insert t p

def add (p q : Poly) : Poly := p.foldr insert q
def mulTerm (t u : Term) : Term := reduce ⟨t.coef * u.coef, t.ang + u.ang⟩
def mul (p q : Poly) : Poly := p.foldr (fun t acc => add (q.map (mulTerm t)) acc) []
def norm (p : Poly) : Poly := add (p.map reduce) []
def neg (p : Poly) : Poly := p.map fun t => { t with coef := -t.coef }
def mono (c : ℚ) (a : Ang) : Poly := [⟨c, a⟩]
def one : Poly := mono 1 0
def isZero (p : Poly) : Bool := (norm p).isEmpty
end Poly

/-! ### 用行列表表示的矩阵 -/

abbrev LMat := List (List Poly)

namespace LMat
def dot (r c : List Poly) : Poly := (List.zipWith Poly.mul r c).foldr Poly.add []
end LMat

/-! ### 语法 -/

inductive Kind
  | I | X | Y | Z | H | S | T | RX | RY | RZ | U3 | CNOT | CX | CZ | SWAP | RX90 | RX180
  | ISWAP | SQISWAP
  deriving DecidableEq, Repr

def Kind.all : List Kind :=
  [.I, .X, .Y, .Z, .H, .S, .T, .RX, .RY, .RZ, .U3, .CNOT, .CX, .CZ, .SWAP, .RX90, .RX180,
   .ISWAP, .SQISWAP]

/-- 原生槽。`A` 是角度类型：导出用 `Ang`，定理用 `ℝ`。 -/
inductive Slot (Q A : Type) where
  | i (q : Q)
  | z (q : Q)
  | rz (q : Q) (a : A)
  | rx90 (q : Q) (a : A)
  | cz (a b : Q)
  deriving DecidableEq, Repr

/-- 对一个源参数的条件。它选择模板的分支。 -/
inductive Cond where
  | zero (k : Fin 3)
  | eqPi (k : Fin 3) (q : ℚ)
  | generic (k : Fin 3)
  /-- 只要求该参数不为 0。 -/
  | nonzero (k : Fin 3)
  deriving DecidableEq, Repr

structure Form where
  kind : Kind
  conds : List Cond
  slots : List (Slot Bool Ang)   -- `false` 是 `qubits[0]`，`true` 是 `qubits[1]`
  phase : Ang
  deriving DecidableEq, Repr

open Ang Slot in
def hSlots (q : Bool) : List (Slot Bool Ang) := [rz q (ofPi (1/2)), rx90 q 0, rz q (ofPi (1/2))]

open Ang Slot in
def cxSlots (c t : Bool) : List (Slot Bool Ang) := hSlots t ++ [cz c t] ++ hSlots t

open Ang Slot in
def swapLike (a : Ang) : List (Slot Bool Ang) :=
  let rzz := cxSlots false true ++ [rz true a] ++ cxSlots false true
  let basis := hSlots false ++ hSlots true
  basis ++ rzz ++ basis ++ [rx90 false (ofPi 1), rx90 true (ofPi 1)] ++ rzz
    ++ [rx90 false 0, rx90 true 0]

/-- RX 或 RY 对角度参数 `k` 的 4 个分支。 -/
def rotBranches (isX : Bool) (k : Fin 3) (a : Ang) :
    List (Cond × List (Slot Bool Ang)) :=
  let h : ℚ := 1/2
  let ax (q : ℚ) : List (Slot Bool Ang) := [.rx90 false (.ofPi q)]
  [ (.zero k, [.rz false a]),
    (.eqPi k h, if isX then ax 0 else ax h),
    (.eqPi k (-h), if isX then ax 1 else ax (-h)),
    (.generic k,
      [.rx90 false (.ofPi (if isX then -h else 0)), .rz false a,
       .rx90 false (.ofPi (if isX then h else 1))]) ]

def u3Forms : List Form :=
  (rotBranches false 0 .p0).flatMap fun (c, core) =>
    [(Cond.zero 2, false), (.nonzero 2, true)].flatMap fun (cl, kl) =>
      [(Cond.zero 1, false), (.nonzero 1, true)].map fun (cp, kp) =>
        let core := if c = .zero 0 then [] else core
        let s := (if kl then [.rz false .p2] else []) ++ core ++ (if kp then [.rz false .p1] else [])
        { kind := .U3, conds := [c, cl, cp], slots := if s.isEmpty then [.rz false .p2] else s,
          phase := Ang.scale (-1/2) (.p1 + .p2) }

open Ang Slot in
def forms : List Form :=
  let f k s (p : ℚ) : Form := ⟨k, [], s, ofPi p⟩
  [ f .I [i false] 0, f .Z [z false] 0, f .RZ [rz false p0] 0, f .RX90 [rx90 false p0] 0,
    f .CZ [cz false true] 0,
    f .X [rx90 false 0, rx90 false 0] (-1/2),
    f .Y [rx90 false (ofPi (1/2)), rx90 false (ofPi (1/2))] (-1/2),
    f .RX180 [rx90 false p0, rx90 false p0] 0,
    f .H (hSlots false) (-1/2), f .S [rz false (ofPi (1/2))] (-1/4),
    f .T [rz false (ofPi (1/4))] (-1/8),
    f .CNOT (cxSlots false true) (-1), f .CX (cxSlots false true) (-1),
    f .SWAP (cxSlots false true ++ cxSlots true false ++ cxSlots false true) (-3),
    f .ISWAP (swapLike (ofPi (-1/2))) (-6), f .SQISWAP (swapLike (ofPi (-1/4))) (-6) ]
  ++ (rotBranches true 0 p0).map (fun (c, s) => ⟨.RX, [c], s, 0⟩)
  ++ (rotBranches false 0 p0).map (fun (c, s) => ⟨.RY, [c], s, 0⟩)
  ++ u3Forms

/-! ### 用数据表示的矩阵 -/

open Ang Poly in
/-- `cos a`、`sin a` 与 `√½` 的相位多项式。 -/
def cosP (a : Ang) : Poly := [⟨1/2, a⟩, ⟨1/2, -a⟩]
open Ang in
def sinP (a : Ang) : Poly := [⟨1/2, a + ofPi (-1/2)⟩, ⟨1/2, -a + ofPi (1/2)⟩]
def rtHalf : Poly := cosP (.ofPi (1/4))
/-- `c * exp(i a) * p`。 -/
def tw (c : ℚ) (a : Ang) (p : Poly) : Poly := p.map fun t => ⟨c * t.coef, a + t.ang⟩

open Ang in
def axisRot (half phi : Ang) : LMat :=
  let c := cosP half
  let s := tw 1 (ofPi (-1/2)) (sinP half)
  [[c, tw 1 (-phi) s], [tw 1 phi s, c]]

open Ang Poly in
def rzMat (a : Ang) : LMat := [[mono 1 (scale (-1/2) a), []], [[], mono 1 (scale (1/2) a)]]

open Ang Poly in
/-- 源门在参数 `p0 p1 p2` 下的直接矩阵。行下标以 `qubits[0]` 为高位。它对应 `gate_matrix.py` 的
`source_operator`。 -/
def sourceMat : Kind → LMat
  | .I => [[one, []], [[], one]]
  | .X => [[[], one], [one, []]]
  | .Y => [[[], mono 1 (ofPi (-1/2))], [mono 1 (ofPi (1/2)), []]]
  | .Z => [[one, []], [[], mono (-1) 0]]
  | .H => [[rtHalf, rtHalf], [rtHalf, tw (-1) 0 rtHalf]]
  | .S => [[one, []], [[], mono 1 (ofPi (1/2))]]
  | .T => [[one, []], [[], mono 1 (ofPi (1/4))]]
  | .RX => axisRot (scale (1/2) p0) 0
  | .RY => let a := scale (1/2) p0; [[cosP a, tw (-1) 0 (sinP a)], [sinP a, cosP a]]
  | .RZ => rzMat p0
  | .RX90 => axisRot (ofPi (1/4)) p0
  | .RX180 => axisRot (ofPi (1/2)) p0
  | .U3 => let a := scale (1/2) p0
    [[cosP a, tw (-1) p2 (sinP a)], [tw 1 p1 (sinP a), tw 1 (p1 + p2) (cosP a)]]
  | .CX | .CNOT => [[one, [], [], []], [[], one, [], []], [[], [], [], one], [[], [], one, []]]
  | .CZ => [[one, [], [], []], [[], one, [], []], [[], [], one, []], [[], [], [], mono (-1) 0]]
  | .SWAP => [[one, [], [], []], [[], [], one, []], [[], one, [], []], [[], [], [], one]]
  | .ISWAP => let i := mono 1 (ofPi (1/2))
    [[one, [], [], []], [[], [], i, []], [[], i, [], []], [[], [], [], one]]
  | .SQISWAP => let i := tw 1 (ofPi (1/2)) rtHalf
    [[one, [], [], []], [[], rtHalf, i, []], [[], i, rtHalf, []], [[], [], [], one]]

end Qaiji
