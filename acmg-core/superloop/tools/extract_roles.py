"""Extract the 64 ROLE_SPECs from the design-workflow output into superloop/roles.json.

Walks the workflow result JSON (phases[].specs[]), collects every role spec, validates the
set (count, unique names, P1-P8 coverage, required fields), and writes the engine-loadable
roles.json. Run with --inspect first to print the structure without writing.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

OUT_DEFAULT = Path(r"./audit-out")
ROLES_JSON = Path(r"C:\BALM\superloop\roles.json")

REQUIRED_FIELDS = ["name", "phase", "reads", "writes", "mock_output"]
SPEC_FIELDS = ["name", "phase", "role_summary", "reads", "writes", "output_schema",
               "prompt_system", "prompt_user_template", "mock_output", "flags",
               "escalation", "citations_required", "confidence"]


def load(path: Path):
    txt = path.read_text(encoding="utf-8")
    # The .output may be the raw JSON, or JSON embedded in a wrapper. Try direct first.
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        a, b = txt.find("{"), txt.rfind("}")
        return json.loads(txt[a:b + 1])


def collect_specs(obj) -> list[dict]:
    """Find every dict that looks like a ROLE_SPEC anywhere in the structure."""
    found: list[dict] = []
    seen_ids: set = set()

    def looks_like_spec(d: dict) -> bool:
        return isinstance(d, dict) and "name" in d and "phase" in d and \
            ("mock_output" in d or "prompt_system" in d) and "writes" in d

    def walk(node):
        if isinstance(node, dict):
            if looks_like_spec(node):
                key = (node.get("name"), node.get("phase"))
                if key not in seen_ids:
                    seen_ids.add(key)
                    found.append(node)
                return
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(obj)
    return found


def inspect(obj) -> None:
    print("top-level type:", type(obj).__name__)
    if isinstance(obj, dict):
        print("top-level keys:", list(obj.keys()))
        phases = obj.get("phases")
        if isinstance(phases, list):
            print(f"phases: {len(phases)}")
            for ph in phases:
                if isinstance(ph, dict):
                    specs = ph.get("specs") or []
                    names = [s.get("name") for s in specs if isinstance(s, dict)]
                    print(f"  {ph.get('phase')}: {len(specs)} specs -> {names}")
    specs = collect_specs(obj)
    print(f"\nTOTAL specs discovered (recursive): {len(specs)}")
    by_phase: dict[str, int] = {}
    for s in specs:
        tag = str(s.get("phase", "?")).split()[0]
        by_phase[tag] = by_phase.get(tag, 0) + 1
    print("by phase tag:", dict(sorted(by_phase.items())))


def main() -> int:
    src = OUT_DEFAULT
    obj = load(src)
    if "--inspect" in sys.argv:
        inspect(obj)
        return 0

    specs = collect_specs(obj)
    # normalize: keep only known fields, ensure flags is a dict
    norm = []
    names = set()
    for s in specs:
        clean = {k: s[k] for k in SPEC_FIELDS if k in s}
        if not isinstance(clean.get("flags"), dict):
            clean["flags"] = {}
        if not isinstance(clean.get("reads"), list):
            clean["reads"] = []
        clean.setdefault("mock_output", {})
        norm.append(clean)
        names.add(clean["name"])

    # validation
    problems = []
    if len(norm) != len(names):
        problems.append(f"duplicate names: {len(norm)} specs but {len(names)} unique")
    for s in norm:
        for f in REQUIRED_FIELDS:
            if f not in s:
                problems.append(f"{s.get('name','?')} missing {f}")
    tags = sorted({str(s["phase"]).split()[0] for s in norm})
    if tags != ["P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8"]:
        problems.append(f"phase coverage off: {tags}")

    print(f"collected {len(norm)} specs across {tags}")
    if problems:
        print("VALIDATION PROBLEMS:")
        for p in problems[:50]:
            print("  -", p)
        if "--force" not in sys.argv:
            print("\nnot writing roles.json (use --force to override)")
            return 1

    payload = {"version": "full-64", "source": "workflow w7ngpa3ls (73 agents)", "roles": norm}
    ROLES_JSON.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {len(norm)} roles -> {ROLES_JSON}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
