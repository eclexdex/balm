"""Build a NON-CIRCULAR truth set for BALM from deep mutational scanning (DMS / MAVE).

WHY: PS1 (same-aa pathogenic from ClinVar) and PM5 cannot be scored on a ClinVar
benchmark without circularity (ClinVar evidence vs ClinVar truth). DMS gives an
*experimental* functional label that is independent of ClinVar, so it can score PS1's
REAL value and its false-positive risk. The classifier never sees the DMS label.

SOURCE: BRCA1 SGE — Findlay 2018, Nature 562:217 (PMID 30209399, CC0). The authoritative
per-variant table with the categorical func.class IS the Nature Supplementary Table 1
(MOESM3, verified). It carries GENOMIC hg19 coords with PLUS-STRAND reference/alt
(transcript_ref/alt are the minus-strand complement — do NOT use those), and func.class =
FUNC / INT / LOF (thresholds: functional > -0.748, non-functional < -1.328, intermediate
between -> EXCLUDED). We lift only the coordinate hg19->hg38 (alleles unchanged) to build
BALM's chrN:g. MyVariant id. (We use the supplement rather than the MaveDB CSV because the
CSV carries only raw scores + transcript HGVS that does not resolve in MyVariant.)

  curl -L -o data/dms/findlay_brca1.xlsx \\
    'https://static-content.springer.com/esm/art%3A10.1038%2Fs41586-018-0461-z/MediaObjects/41586_2018_461_MOESM3_ESM.xlsx'
  python scripts/build_dms_truthset.py --per-group 120 --seed 42
"""
from __future__ import annotations

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

import openpyxl
from pyliftover import LiftOver

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xlsx", default=str(ROOT / "data" / "dms" / "findlay_brca1.xlsx"))
    ap.add_argument("--out", default=str(ROOT / "data" / "dms" / "dms_brca1.jsonl"))
    ap.add_argument("--per-group", type=int, default=120,
                    help="max variants per (missense|other)x(LOF|FUNC) stratum; 0 = all")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    wb = openpyxl.load_workbook(a.xlsx, read_only=True, data_only=True)
    ws = wb[wb.sheetnames[0]]
    data = list(ws.iter_rows(min_row=3, values_only=True))  # header on row 3
    hdr = [str(c).strip() if c is not None else "" for c in data[0]]
    idx = {name: i for i, name in enumerate(hdr)}

    def col(r, name):
        i = idx.get(name)
        return r[i] if (i is not None and i < len(r)) else None

    lo = LiftOver("hg19", "hg38")
    recs, unmapped = [], 0
    for r in data[1:]:
        if col(r, "gene") != "BRCA1":
            continue
        pos, ref, alt = col(r, "position (hg19)"), col(r, "reference"), col(r, "alt")
        fc, cons, pv = col(r, "func.class"), col(r, "consequence"), col(r, "protein_variant")
        if not (pos and ref and alt and fc) or fc not in ("FUNC", "LOF"):
            continue  # INT excluded (ambiguous)
        try:
            pos = int(pos)
        except (TypeError, ValueError):
            continue
        lifted = lo.convert_coordinate("chr17", pos - 1)  # pyliftover is 0-based
        if not lifted:
            unmapped += 1
            continue
        hg38 = lifted[0][1] + 1
        recs.append({
            "query_id": f"chr17:g.{hg38}{ref}>{alt}", "gene": "BRCA1",
            "func_class": fc, "dms_truth": "PATH" if fc == "LOF" else "BENIGN",
            "consequence": str(cons).lower(), "protein_variant": str(pv),
        })

    rng = random.Random(a.seed)
    buckets = defaultdict(list)
    for rc in recs:
        kind = "missense" if "missense" in rc["consequence"] else "other"
        buckets[(kind, rc["func_class"])].append(rc)
    out = []
    for v in buckets.values():
        rng.shuffle(v)
        out.extend(v if a.per_group == 0 else v[: a.per_group])
    rng.shuffle(out)

    Path(a.out).write_text("\n".join(json.dumps(x) for x in out) + "\n", encoding="utf-8")
    print(f"parsed {len(recs)} FUNC/LOF SNVs ({unmapped} liftover-unmapped) -> sampled {len(out)}")
    for k in sorted(buckets):
        print(f"  {k}: pool {len(buckets[k])}")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
