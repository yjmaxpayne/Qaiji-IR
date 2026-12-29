import QaijiProofs.Vectors
import QaijiProofs.Composition

/-! 列出本工程的每条定理与它依赖的公理。出现不允许的公理时，检查失败。 -/

namespace Qaiji.Audit
open Lean

def allowed : List Name := [``propext, ``Classical.choice, ``Quot.sound]

/-- 本工程各模块（含 `Export`）声明的全部定理、公理、定义与不透明常量。程序从环境中枚举它们，
不使用手写清单。 -/
def projectDecls (env : Environment) : Array Name := Id.run do
  let mut out := #[]
  for h : i in [0:env.header.moduleNames.size] do
    let m := env.header.moduleNames[i]
    if (`QaijiProofs).isPrefixOf m || m == `Export then
      for c in env.header.moduleData[i]!.constNames do
        match env.find? c with
        | some (.thmInfo _) | some (.axiomInfo _) => out := out.push c
        | some (.defnInfo _) | some (.opaqueInfo _) => out := out.push c
        | _ => pure ()
  return out

/-- Lean 为结构与归纳类型自动生成的引理。公理检查仍然包括它们，但输出清单不列出它们。 -/
def generated (env : Environment) (c : Name) : Bool :=
  match c with
  | .str p s => ["inj", "injEq", "sizeOf_spec", "noConfusion"].contains s && env.contains p
  | _ => true

/-- 文档与验收标准点名的定理。导出文件写入它们的命题。命题改弱时，导出文件的差异会显示这处
改动。 -/
def headline : List Name :=
  [``verdict_exact, ``verdict_passed, ``old_rule_unsound, ``r3_wrong_for_rx90, ``forms_cover,
   ``template_one, ``template_two, ``badRY_wrong, ``frameFree_prod, ``frameFree_free,
   ``frameFree_tracked, ``identity_not_free, ``short_tail_wrong, ``rx90_period, ``conditional_sound,
   ``conditional_phase_only_z, ``old_verdict_unsound, ``merged_verdict_unsound,
   ``short_tail_violates_prod, ``forms_count]

def statements : CoreM (List (String × String)) :=
  headline.mapM fun n => do
    let info ← getConstInfo n
    let f ← (Meta.ppExpr info.type).run'
    return (n.toString, f.pretty 100)

def run : CoreM (Array (Name × Array Name) × Array (Name × Name)) := do
  let env ← getEnv
  let mut rows := #[]
  let mut bad := #[]
  for c in projectDecls env do
    let ax ← collectAxioms c
    for a in ax do
      unless allowed.contains a do bad := bad.push (c, a)
    if let some (.thmInfo _) := env.find? c then
      unless c.isInternalDetail || generated env c do rows := rows.push (c, ax.qsort Name.lt)
  return (rows.qsort fun a b => a.1.lt b.1, bad)
end Qaiji.Audit
