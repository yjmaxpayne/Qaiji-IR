import QaijiProofs.Controls
import QaijiProofs.Conditional
import Lean.Data.Json

/-! 导出的数据。每张表都由定理所用的定义计算得到。 -/

namespace Qaiji
open Lean (Json ToJson toJson)

def ratJ (q : ℚ) : Json := if q.den = 1 then toJson q.num else toJson s!"{q.num}/{q.den}"
def angJ (a : Ang) : Json := .arr #[ratJ a.pi, ratJ a.c0, ratJ a.c1, ratJ a.c2]
def polyJ (p : Poly) : Json := .arr <| (p.map fun t => Json.arr #[ratJ t.coef, angJ t.ang]).toArray
def matJ (m : LMat) : Json := .arr <| (m.map fun r => Json.arr (r.map polyJ).toArray).toArray
def kindJ (k : Kind) : Json := .str ((reprStr k).splitOn "." |>.getLast!)
def qJ (b : Bool) : Json := toJson (bit b)
def slotJ : Slot Bool Ang → Json
  | .i q => .arr #["I", .arr #[qJ q]]
  | .z q => .arr #["Z", .arr #[qJ q]]
  | .rz q a => .arr #["RZ", .arr #[qJ q], angJ a]
  | .rx90 q a => .arr #["RX90", .arr #[qJ q], angJ a]
  | .cz a b => .arr #["CZ", .arr #[qJ a, qJ b]]
def condJ : Cond → Json
  | .zero k => .arr #["zero", toJson k.val]
  | .eqPi k q => .arr #["eq_pi", toJson k.val, ratJ q]
  | .generic k => .arr #["generic", toJson k.val]
  | .nonzero k => .arr #["nonzero", toJson k.val]
def listJ {α} (f : α → Json) (l : List α) : Json := .arr (l.map f).toArray

def formJ (f : Form) : Json := .mkObj
  [("gate", kindJ f.kind), ("when", listJ condJ f.conds), ("slots", listJ slotJ f.slots),
   ("phase", angJ f.phase)]

/-! ### 序列改写的取样。位置 `i` 的槽使用独立参数 `p_i`。 -/

def param (i : ℕ) : Ang := [Ang.p0, .p1, .p2].getD i 0
def slotKinds (i : ℕ) : List (Slot Bool Ang) :=
  [false, true].flatMap (fun q => [.i q, .z q, .rz q (param i), .rx90 q (param i)])
    ++ [.cz false true]
def sequences : ℕ → List (List (Slot Bool Ang))
  | 0 => [[]]
  | n + 1 => (sequences n).flatMap fun l => (slotKinds n).map fun s => l ++ [s]
/-- 帧相消的序列。只枚举槽的种类得不到这个分支。 -/
def cancelling : List (List (Slot Bool Ang)) :=
  let a := param 0; let b := param 1
  [ [.rz false a, .rz false (-a)], [.rz false a, .rx90 false b, .rz false (-a)],
    [.z false, .rz false (.ofPi (-1))], [.rz false 0], [.rz false 0, .rx90 false a],
    [.rz true a, .rz true (-a)], [.rz true a, .cz false true, .rz true (-a)] ]
def trackSets : List (Bool → Bool) := [fun _ => false, fun q => !q, fun q => q, fun _ => true]
def rewriteRows : List (List (Slot Bool Ang) × (Bool → Bool)) :=
  (([1, 2, 3].flatMap sequences) ++ cancelling).flatMap fun l => trackSets.map fun t => (l, t)
def rewriteJ (r : List (Slot Bool Ang) × (Bool → Bool)) : Json :=
  .arr #[listJ slotJ r.1, listJ qJ ([false, true].filter r.2),
    listJ slotJ (frameFree r.2 false [true] r.1)]

/-! ### 条件体中的整门：每种形式配上其比特的每个追踪集合 -/

def conditionalRows : List (Form × (Bool → Bool)) :=
  forms.flatMap fun f => (if f.kind.two then trackSets else trackSets.take 2).map fun t => (f, t)
def conditionalJ (r : Form × (Bool → Bool)) : Json := .mkObj
  [("gate", kindJ r.1.kind), ("when", listJ condJ r.1.conds),
   ("tracked", listJ qJ ([false, true].filter r.2)), ("slots", listJ slotJ (r.1.conditional r.2)),
   ("phase", angJ (r.1.conditionalPhase r.2))]

/-! ### 判决的取样。每行是一对程序。 -/

abbrev P := Program Bool Ang ℕ ℕ ℕ ℕ
def pool : List (Gate Bool Ang) :=
  let one : List Kind := [.I, .X, .Y, .Z, .H, .S, .T]
  let two : List Kind := [.CNOT, .CX, .CZ, .SWAP, .ISWAP, .SQISWAP]
  let par : List Kind := [.RX, .RY, .RZ, .RX90, .RX180]
  one.map (⟨·, [false], []⟩) ++ two.map (⟨·, [false, true], []⟩)
    ++ par.flatMap (fun k => [0, 1, 2, 4, -2].map fun q => ⟨k, [false], [.ofPi q]⟩)
    ++ [⟨.U3, [false], [0, 0, 0]⟩, ⟨.U3, [false], [.ofPi 2, 0, 0]⟩, ⟨.I, [true], []⟩,
        ⟨.RZ, [true], [.ofPi 2]⟩, ⟨.CX, [true, false], []⟩, ⟨.CNOT, [true, false], []⟩]
def prog (l : List (Node Bool Ang ℕ ℕ ℕ)) : P := ⟨2, 0, l⟩
def pairRows : List (P × P) :=
  pool.flatMap fun a => pool.map fun b => (prog [.gate a], prog [.gate b])
def rzT (k : ℚ) : Gate Bool Ang := ⟨.RZ, [true], [.ofPi (2 * k)]⟩
def parities : ℕ → List (List Bool)
  | 0 => [[]]
  | n + 1 => (parities n).flatMap fun l => [false, true].map fun b => l ++ [b]
/-- 无条件门的奇偶与各条件体的奇偶。条件体 `i` 判断记号 `i`，它之前有一次写入比特 `i` 的测量。 -/
def parityRow (o : Bool) (bs : List Bool) : P × P :=
  let side (f : Bool → Gate Bool Ang) : List (Node Bool Ang ℕ ℕ ℕ) :=
    .gate (f o) :: (bs.zipIdx.flatMap fun (b, i) => [.measure false i, .cond i [f b]])
  (prog (side fun b => if b then rzT 1 else rzT 0), prog (side fun _ => rzT 0))
def parityRows : List (P × P) :=
  [0, 1, 2, 3].flatMap fun n => (parities n).flatMap fun bs =>
    [parityRow false bs, parityRow true bs]
def t1 := rzT 1
def t0 : Gate Bool Ang := ⟨.I, [true], []⟩
def shapeRows : List (P × P) :=
  let m := Node.measure (A := Ang) (C := ℕ) (E := ℕ) false (0 : ℕ)
  let c b : Node Bool Ang ℕ ℕ ℕ := .cond 0 b
  let x : Gate Bool Ang := ⟨.X, [true], []⟩
  [ (prog [m, c [t1], m, c [t1]], prog [m, c [t0], m, c [t0]]),     -- 条件相同，测量两次
    (prog [m, c [t1, t1]], prog [m, c [t0, t0]]),                   -- 条件体的指数为偶数
    (prog [m, c [t1, t1, t1]], prog [m, c [t0, t0, t0]]),           -- 3 个整圈，指数为奇数
    (prog [m, c [t1]], prog [m, .cond 1 [t1]]),                     -- 条件不同
    (prog [m, c [t1]], prog [m, c [t1, t0]]),                       -- 条件体长度不同
    (prog [m, c [x]], prog [m, c [t0]]),                            -- 条件体内有不合 R1 至 R4 的门对
    (prog [m, c [t1, x]], prog [m, c [t0, t0]]),
    (prog [m], prog [.measure true 0]), (prog [m], prog [.measure false 1]),
    (prog [m], prog []), (prog [.gate t1], prog [m]),
    (prog [.assign 0], prog [.assign 0]), (prog [.assign 0], prog [.assign 1]),
    (prog [], prog []), (prog [], ⟨3, 0, []⟩), (prog [], ⟨2, 1, []⟩), (prog [], ⟨2, 2, []⟩),
    (prog [.gate t1, .gate t1], prog [.gate t0, .gate t0]) ]
/-- 全部记号对。Python 解码器把每个记号解码为不同的条件、赋值或测量目标。 -/
def tokenRows : List (P × P) :=
  let pairs (n : ℕ) (f : ℕ → Node Bool Ang ℕ ℕ ℕ) :=
    (List.range n).flatMap fun a => (List.range n).map fun b => (prog [f a], prog [f b])
  pairs 7 (.cond · [t0]) ++ pairs 3 .assign ++ pairs 3 (.measure false ·)
def verdictRows := pairRows ++ parityRows ++ shapeRows ++ tokenRows

def gateJ (g : Gate Bool Ang) : Json := .arr #[kindJ g.kind, listJ qJ g.qubits, listJ angJ g.params]
def nodeJ : Node Bool Ang ℕ ℕ ℕ → Json
  | .gate g => .arr #["gate", gateJ g]
  | .measure q t => .arr #["measure", qJ q, toJson t]
  | .assign e => .arr #["assign", toJson e]
  | .cond c b => .arr #["cond", toJson c, listJ gateJ b]
def progJ (p : P) : Json := .arr #[toJson p.numQubits, toJson p.decl, listJ nodeJ p.nodes]
def levelJ : Option Level → Json
  | some .exact => "exact"
  | some .upToPhase => "up_to_phase"
  | none => .null
def verdictJ (r : P × P) : Json := .arr #[progJ r.1, progJ r.2, levelJ (verdict r.1 r.2)]

def tables : List (String × List Json) :=
  [ ("sources", Kind.all.map fun k => .mkObj [("gate", kindJ k), ("matrix", matJ (sourceMat k))]),
    ("templates", forms.map formJ),
    ("rewrites", rewriteRows.map rewriteJ),
    ("conditionals", conditionalRows.map conditionalJ),
    ("verdicts", verdictRows.map verdictJ) ]
end Qaiji
