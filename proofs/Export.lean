import QaijiProofs

/-! `lake exe export <输出文件>`：先检查公理，再写导出表。次序不可交换：检查失败时，输出文件保持
原样。 -/

open Lean Qaiji

def digestInputs (root : System.FilePath) : IO (Array String) := do
  let src ← root.walkDir (enter := fun p => return p.fileName != some ".lake")
  let names := ((src.map (·.toString)).filter (·.endsWith ".lean")).qsort (· < ·)
  return names.map (fun n => (n.drop (root.toString.length + 1)).toString)
    ++ #["lakefile.toml", "lake-manifest.json", "lean-toolchain"]

unsafe def main (args : List String) : IO UInt32 := do
  let [out] := args | IO.eprintln "Usage: lake exe export <output>"; return 2
  enableInitializersExecution
  initSearchPath (← findSysroot) ((← searchPathRef.get))
  let env ← importModules #[{ module := `QaijiProofs }, { module := `Export }] {} (loadExts := true)
  let ((rows, bad), _) ← (Audit.run).toIO { fileName := "", fileMap := default } { env }
  for (c, ax) in rows do IO.println s!"{c}: {ax.toList}"
  IO.println s!"theorems: {rows.size}"
  unless bad.isEmpty do
    for (c, a) in bad do IO.eprintln s!"{c} uses the axiom {a}, which is not allowed."
    return 1
  for f in ← digestInputs "." do
    if f.endsWith ".lean" then
      let m := ((f.dropEnd 5).toString.replace "/" ".").toName
      unless env.header.moduleNames.contains m do
        IO.eprintln s!"{f} is not imported by QaijiProofs.lean."; return 1
  let mut files : List (String × Json) := []
  for f in ← digestInputs "." do
    let r ← IO.Process.output { cmd := "sha256sum", args := #[f] }
    if r.exitCode != 0 then IO.eprintln s!"Cannot read {f}."; return 1
    files := files ++ [(f, Json.str ((r.stdout.splitOn " ").head!))]
  let (texts, _) ← (Audit.statements).toIO { fileName := "", fileMap := default } { env }
  let head := [("inputs", (Json.mkObj files).compress),
    ("theorems", (Json.mkObj (rows.toList.map fun (c, ax) =>
      (c.toString, Json.arr (ax.map (Json.str ·.toString))))).compress),
    ("statements", (Json.mkObj (texts.map fun (n, t) => (n, Json.str t))).pretty)]
  let body := head.map (fun (k, v) => s!"\"{k}\": {v}")
    ++ tables.map fun (k, l) =>
      s!"\"{k}\": [\n" ++ String.intercalate ",\n" (l.map (·.compress)) ++ "\n]"
  IO.FS.writeFile (out ++ ".tmp") ("{" ++ String.intercalate ",\n" body ++ "}\n")
  IO.FS.rename (out ++ ".tmp") out
  return 0
