"""BALM CLI.
  python -m balm.cli classify rs113993960 [--no-llm] [--gene CFTR]
  python -m balm.cli eval data/testset.jsonl [--no-llm] [--min-stars 1] [--limit N]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .attending import classify
from . import evaluate
from . import evaluate_dms


def _print_case(res) -> None:
    v = res.variant
    print(f"\nVariant: {v.query_id}   gene: {v.gene or '?'}")
    print(f"Evidence atoms retrieved: {len(res.evidence)}")
    if res.moderator:
        print(f"\nCountable criteria (grounded + spine-verified):")
        for c in res.moderator.applied:
            print(f"  • {c.code:<16} {c.direction.value}/{c.strength.value}  — {c.rationale}")
        if not res.moderator.applied:
            print("  (none)")
        print(f"\nModerator: {res.moderator.classification.value}  [{res.moderator.rule_trace}]")
    if res.spine and res.spine.notes:
        print("\nSpine notes (surfaced, not counted):")
        for n in res.spine.notes:
            print(f"  - {n}")
    if res.spine and (res.spine.orphan_citations or res.spine.unsupported_calls):
        print("\nSpine — DROPPED:")
        for n in res.spine.unsupported_calls:
            print(f"  ✗ {n}")
    if res.arbiter:
        print(f"\n>>> ARBITER: {res.arbiter.decision.value.upper()}"
              f"  (competence_ok={res.arbiter.competence_ok})")
        for r in res.arbiter.reasons:
            print(f"    - {r}")
    print(f"\nEmitted to user: {res.emitted}")
    if res.clinvar_truth:
        print(f"[eval only — ClinVar: {res.clinvar_truth.get('clinical_significance')} "
              f"({res.clinvar_truth.get('gold_stars')}★, {res.clinvar_truth.get('review_status')})]")
    print()


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="balm")
    sub = p.add_subparsers(dest="cmd", required=True)

    pc = sub.add_parser("classify", help="classify one variant")
    pc.add_argument("variant")
    pc.add_argument("--gene", default=None)
    pc.add_argument("--no-llm", action="store_true")
    pc.add_argument("--hub", action="store_true", help="enable Hub-tier grounded criteria (e.g. PP2)")

    pe = sub.add_parser("eval", help="run the evaluation harness over a testset")
    pe.add_argument("testset")
    pe.add_argument("--no-llm", action="store_true")
    pe.add_argument("--hub", action="store_true", help="enable Hub-tier grounded criteria")
    pe.add_argument("--min-stars", type=int, default=1)
    pe.add_argument("--limit", type=int, default=None)
    pe.add_argument("--json", action="store_true", help="emit raw JSON report")

    pd = sub.add_parser("dms-eval", help="NON-CIRCULAR eval vs DMS functional truth (scores PS1)")
    pd.add_argument("truthset", help="JSONL from scripts/build_dms_truthset.py")
    pd.add_argument("--no-llm", action="store_true")
    pd.add_argument("--no-hub", action="store_true", help="disable Hub tier (PS1 lives in Hub; default ON)")
    pd.add_argument("--limit", type=int, default=None)
    pd.add_argument("--json", action="store_true", help="emit raw JSON report")

    pi = sub.add_parser("ingest", help="ingest a DNA-pipeline VCF (hg38) -> interpret each variant")
    pi.add_argument("vcf", help="VCF from the secondary-analysis pipeline (bcftools norm -f hg38.fa -m- first)")
    pi.add_argument("--no-llm", action="store_true")
    pi.add_argument("--no-hub", action="store_true", help="disable Hub tier (default ON)")
    pi.add_argument("--limit", type=int, default=None)
    pi.add_argument("--all-filters", action="store_true", help="ingest non-PASS records too")
    pi.add_argument("--json", action="store_true", help="emit raw JSON report")

    args = p.parse_args(argv)

    if args.cmd == "classify":
        res = classify(args.variant, gene_hint=args.gene, use_llm=not args.no_llm, hub=args.hub)
        _print_case(res)
        return 0

    if args.cmd == "eval":
        items = [json.loads(line) for line in Path(args.testset).read_text(encoding="utf-8").splitlines() if line.strip()]
        rep = evaluate.run(items, use_llm=not args.no_llm, min_stars=args.min_stars, limit=args.limit, hub=args.hub)
        if args.json:
            print(json.dumps(rep, indent=2, default=str))
        else:
            print(evaluate.format_report(rep))
        return 0

    if args.cmd == "dms-eval":
        items = [json.loads(line) for line in Path(args.truthset).read_text(encoding="utf-8").splitlines() if line.strip()]
        rep = evaluate_dms.run(items, use_llm=not args.no_llm, hub=not args.no_hub, limit=args.limit)
        if args.json:
            print(json.dumps(rep, indent=2, default=str))
        else:
            print(evaluate_dms.format_report(rep))
        return 0

    if args.cmd == "ingest":
        from . import ingest_vcf
        rep = ingest_vcf.run(args.vcf, use_llm=not args.no_llm, hub=not args.no_hub,
                             limit=args.limit, pass_only=not args.all_filters)
        if args.json:
            print(json.dumps(rep, indent=2, default=str))
        else:
            print(ingest_vcf.format_report(rep))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
