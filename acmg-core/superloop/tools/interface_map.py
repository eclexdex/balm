"""Emit a compact per-role interface map (no prompts) for auditing: name, phase, reads,
writes, output_schema keys, mock_output keys, flags, citations_required. Also splits the
full specs into per-phase files so audit agents can read one phase cheaply."""
import json
from pathlib import Path

ROOT = Path(r"C:\BALM\superloop")
roles = json.loads((ROOT / "roles.json").read_text(encoding="utf-8"))["roles"]
AUD = ROOT / "audit"
AUD.mkdir(exist_ok=True)
(AUD / "phases").mkdir(exist_ok=True)

compact = []
by_phase = {}
for r in roles:
    tag = str(r.get("phase", "?")).split()[0]
    entry = {
        "name": r["name"], "phase": r.get("phase"), "tag": tag,
        "reads": r.get("reads", []), "writes": r.get("writes"),
        "schema_keys": list(r.get("output_schema", {}).keys()) if isinstance(r.get("output_schema"), dict) else r.get("output_schema"),
        "mock_keys": list((r.get("mock_output") or {}).keys()),
        "flags": r.get("flags", {}),
        "citations_required": r.get("citations_required"),
        "escalation": (r.get("escalation") or "")[:300],
    }
    compact.append(entry)
    by_phase.setdefault(tag, []).append(r)

(AUD / "interface_map.json").write_text(json.dumps(compact, indent=2, ensure_ascii=False), encoding="utf-8")
for tag, specs in by_phase.items():
    (AUD / "phases" / f"{tag}.json").write_text(json.dumps(specs, indent=2, ensure_ascii=False), encoding="utf-8")

print(f"wrote interface_map.json ({len(compact)} roles) + {len(by_phase)} per-phase files -> {AUD}")
# quick local DAG check: any read not produced by some role and not a known engine/case key
produced = {e["writes"] for e in compact if e["writes"]}
engine_keys = {"case", "balm", "robin_ranking", "_gate_p6", "_gate_p7", "_gate_consent", "intake_summary"}
all_reads = {rk for e in compact for rk in e["reads"]}
orphan_reads = sorted(all_reads - produced - engine_keys)
print("reads with no producing role (candidate seams):", orphan_reads)
