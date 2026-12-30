import json, sys
from pathlib import Path
src = Path(r"./audit-out")
obj = json.loads(src.read_text(encoding="utf-8"))
res = obj.get("result", obj)
if isinstance(res, str):
    res = json.loads(res)

mode = sys.argv[1] if len(sys.argv) > 1 else "summary"
SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3}
seams = res.get("confirmed_seams", [])
seams.sort(key=lambda s: SEV.get(s.get("severity"), 9))

if mode == "plan":
    print(res.get("fix_plan", "(no plan)"))
elif mode == "seams":
    for s in seams:
        print(f"\n[{s.get('severity','?').upper()}] {s.get('id')}  (mock={s.get('affects_mock')}, live={s.get('affects_live')})")
        print("  FIX:", (s.get("minimal_fix") or "")[:600])
elif mode == "ids":
    for s in seams:
        print(f"{s.get('severity','?'):8} {s.get('id')}")
    print(f"\ntotals: confirmed={res.get('confirmed')} refuted={res.get('refuted')}")
    bysev = {}
    for s in seams:
        bysev[s.get("severity")] = bysev.get(s.get("severity"), 0) + 1
    print("by severity:", bysev)
