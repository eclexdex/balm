import json, sys
from pathlib import Path
roles = json.loads(Path(r"C:\BALM\superloop\roles.json").read_text(encoding="utf-8"))["roles"]
want = sys.argv[1:] or ["RecommendationSynthesizer", "DossierWriter"]
for r in roles:
    if r["name"] in want:
        print("=" * 70)
        print(r["name"], "| writes:", r.get("writes"), "| reads:", r.get("reads"))
        print("flags:", r.get("flags"))
        print("output_schema:", json.dumps(r.get("output_schema"), indent=2, ensure_ascii=False)[:1200])
        print("mock_output keys:", list((r.get("mock_output") or {}).keys()))
        print("mock_output:", json.dumps(r.get("mock_output"), indent=2, ensure_ascii=False)[:1500])
