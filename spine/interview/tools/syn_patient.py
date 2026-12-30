#!/usr/bin/env python3
"""Create (idempotently) an obviously-synthetic test Patient in the l1 Medplum and print its ref.

usage: python tools/syn_patient.py SYN-IV-TEST-0001
Conditional create on identifier urn:balm:synthetic-id|<label>; label must start with "SYN-".
No real names, no addresses, tagged urn:balm:synthetic|synthetic.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from interview.fhir import Medplum, TAGS  # noqa: E402


def main() -> int:
    label = sys.argv[1] if len(sys.argv) > 1 else "SYN-IV-TEST-0001"
    if not label.startswith("SYN-"):
        print("label must start with SYN-", file=sys.stderr)
        return 2
    mp = Medplum()
    pat = {"resourceType": "Patient", "meta": {"tag": TAGS},
           "identifier": [{"system": "urn:balm:synthetic-id", "value": label}],
           "name": [{"family": "SYN-Testpatient", "given": ["SYN"], "text": f"{label} (synthetic)"}],
           "gender": "unknown"}
    st, res = mp.create(pat, if_none_exist=f"identifier=urn:balm:synthetic-id|{label}")
    if st not in (200, 201) or not isinstance(res, dict) or not res.get("id"):
        print(json.dumps({"error": "create failed", "http": st}), file=sys.stderr)
        return 1
    print(f"Patient/{res['id']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
