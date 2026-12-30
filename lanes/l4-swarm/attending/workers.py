"""Pluggable phase workers.

Interface: a worker is callable(state: CaseState) -> dict of artifacts.
The Attending spawns workers only; it never analyzes (spec section 4).

Default stub workers produce SYNTHETIC artifacts so the FSM can be exercised.
Two real, read-only workers are wired where cheap (per the lane spec):
  BalmCoreP3Worker  - enriches P3 by classifying a known PUBLIC ClinVar variant
                      through the BALM core at l5-bench/BALM-copy (its .venv),
                      run as a subprocess with a CUSTOM Config whose
                      log_dir/cache_dir are redirected INTO this lane dir
                      (balm/attending.classify takes cfg: Config -> safe seam;
                      ~/BALM is never touched).
  LitSearchP4Worker - enriches P4 with the literature service
                      POST http://127.0.0.1:8090/search {"query":...,"k":5}
                      (read-only; 45s timeout -- a :8090 search measures ~14 s on CPU; graceful degradation with an
                      explicit lit_service_unavailable flag when the index is
                      busy — e.g. during its full-text merge).
"""
from __future__ import annotations

import json
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

LANE = Path(__file__).resolve().parent.parent
CORE_ROOT = Path(__file__).resolve().parents[3] / "acmg-core"
CORE_PY = CORE_ROOT / ".venv" / "bin" / "python"
DRIVER = LANE / "scripts" / "p3_balm_core_driver.py"
LIT_URL = "http://127.0.0.1:8090/search"


def default_stub_workers() -> dict:
    from .fsm import Phase

    def p0(s):
        return {"intake": {"bundle_loaded": True, "consent_recorded": True,
                           "synthetic": True}}

    def p1(s):
        return {"qc": {"purity_ok": True, "coverage_ok": True,
                       "tumor_purity": 0.42, "mean_coverage": 120.0},
                "raw_variants": ["SYN-VAR-1", "SYN-VAR-2"]}

    def p2(s):
        return {"variant_evidence": [
            {"id": "SYN-VAR-1", "read_support": True, "subtracted": True},
            {"id": "SYN-VAR-2", "read_support": True, "subtracted": True}]}

    def p3(s):
        return {"interpretations": [
            {"id": "SYN-VAR-1", "acmg_class": "VUS", "evidence_linked": True,
             "note": "stub interpretation (synthetic)"}]}

    def p4(s):
        return {"hypotheses": [
            {"rank": 1, "statement": "synthetic hyp H1: synthetic target is actionable",
             "falsifiable": True, "lit_refs": []}]}

    def p5(s):
        r = s.data.get("_wetlab_rounds", 0) + 1
        return {"wetlab_results": [
            {"hyp_rank": 1, "round": r, "result": "round %d: supports_h1" % r,
             "synthetic": True}]}

    def p6(s):
        r = s.data.get("_wetlab_rounds", 0)
        return {"converged": r >= 2, "update_note": "stub update, round %d" % r}

    def p7(s):
        return {"synthesis": "synthetic package: 2 rounds, H1 supported (stub)",
                "adversary_survived": True, "attested": True,
                "attack_log": ["skeptic attack 1: survived", "skeptic attack 2: survived"]}

    return {Phase.P0_INTAKE: p0, Phase.P1_OMICS: p1, Phase.P2_SUBTRACT: p2,
            Phase.P3_INTERPRET: p3, Phase.P4_HYPOTHESIZE: p4, Phase.P5_WETLAB: p5,
            Phase.P6_UPDATE: p6, Phase.P7_SYNTHESIZE: p7}


class BalmCoreP3Worker:
    """P3 worker: stub interpretation + real, read-only BALM-core call."""

    def __init__(self, variant: str = "rs113993960", timeout_s: int = 150):
        self.variant = variant
        self.timeout_s = timeout_s

    def __call__(self, state):
        from .fsm import Phase
        art = dict(default_stub_workers()[Phase.P3_INTERPRET](state))
        cache = LANE / "cache"
        logs = LANE / "logs" / "core"
        try:
            cp = subprocess.run(
                [str(CORE_PY), str(DRIVER), self.variant, str(cache), str(logs)],
                capture_output=True, text=True, timeout=self.timeout_s)
            if cp.returncode == 0 and cp.stdout.strip():
                art["balm_core"] = json.loads(cp.stdout.strip().splitlines()[-1])
            else:
                art["balm_core"] = {"error": (cp.stderr or cp.stdout)[-500:]}
        except FileNotFoundError:
            art["balm_core"] = {"error": f"core python not found: {CORE_PY}"}
        except subprocess.TimeoutExpired:
            art["balm_core"] = {"error": f"timeout after {self.timeout_s}s"}
        except Exception as e:  # graceful: real-tool failure never fakes success
            art["balm_core"] = {"error": f"{type(e).__name__}: {e}"}
        return art


class LitSearchP4Worker:
    """P4 worker: stub ranked hypotheses + real read-only :8090 literature hits."""

    def __init__(self, query: str = "KRAS G12D colorectal actionable resistance",
                 k: int = 5, timeout_s: float = 45.0, url: str = LIT_URL):
        self.query = query
        self.k = k
        self.timeout_s = timeout_s
        self.url = url

    def __call__(self, state):
        from .fsm import Phase
        art = dict(default_stub_workers()[Phase.P4_HYPOTHESIZE](state))
        try:
            req = urllib.request.Request(
                self.url, data=json.dumps({"query": self.query, "k": self.k}).encode(),
                headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                data = json.loads(resp.read().decode())
            hits = data.get("results") or data.get("hits") or []
            refs = [{"id": h.get("id") or h.get("pmid") or h.get("doc_id") or i,
                     "title": (h.get("title") or h.get("text") or "")[:160]}
                    for i, h in enumerate(hits if isinstance(hits, list) else [])]
            art["lit_service"] = {"ok": True, "n_hits": len(refs), "refs": refs[:self.k]}
            if art["hypotheses"]:
                art["hypotheses"][0]["lit_refs"] = refs[:self.k]
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            art["lit_service"] = {"ok": False, "error": f"{type(e).__name__}: {e}",
                                  "note": "lit_service_unavailable (e.g. full-text merge busy)"}
        return art
