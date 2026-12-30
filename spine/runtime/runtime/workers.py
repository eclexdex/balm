"""Phase workers P0..P7 for the spine runtime.

Interface: worker(ctx: WorkerCtx) -> dict of artifacts merged into vendor CaseState (the l4
contract: keys read by vendor/fsm.py GATES). Workers never fake success: a real-tool failure is
recorded as an explicit error artifact and the declarative gate decides.

P0 intake      HTTP GET consent /gate/intake_complete?subject_ref=... (LEAD-CONSENT, :18910)
P1 omics QC    deterministic checks over the synthetic case bundle
P2 subtract    BALM core ingest validator + evidence fetch (public variants, ~/BALM .venv subprocess)
P3 interpret   BALM core classify (deterministic tier + LIVE deliberation via the fleet gate)
P4 hypothesize POST :8090/search (literature) + deterministic falsifiable hypothesis list
P5 wetlab      stub artifact (stage 1 has no wetlab)
P6 update      fixpoint convergence over the hypothesis set (l4 recursion semantics)
P7 synthesize  adversary replay + attestation (lane chain + core scribe logs verify)
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import httpx

from vendor.fsm import GATES, CaseState, Phase

from . import covenant
from .casestore import RE_MEDPLUM_UUID, subject_mode
from .chainlog import LaneChain
from .settings import Settings

DRIVER = Path(__file__).resolve().parent.parent / "driver" / "balm_driver.py"
RE_RSID = re.compile(r"^rs\d{1,12}$")
RE_GHGVS = re.compile(r"^(chr)?([0-9]{1,2}|X|Y|M|MT):g\.\d+[A-Za-z0-9_>.\-]*$")
RE_SYNVAR = re.compile(r"^SYN-VAR-[A-Za-z0-9\-]{1,48}$")
RE_GSUB = re.compile(r"g\.\d+([ACGTNacgtn])>([ACGTNacgtn])$")
MIN_PURITY, MIN_COVERAGE = 0.20, 30.0
ARBITER_RANK = {"refuse": 0, "escalate": 1, "resolve": 2}


@dataclass
class WorkerCtx:
    settings: Settings
    case: dict
    bundle: dict
    state: CaseState
    run_dir: Path
    chain: LaneChain
    log: Callable[[str, dict], dict]

    @property
    def case_id(self) -> str:
        return self.case["case_id"]

    def variants(self) -> list:
        return list(self.bundle.get("variants") or [])


# ----------------------------------------------------------------------------- helpers
def http_json(method: str, base: str, path: str, uds: Optional[str] = None, *, params=None,
              body=None, headers=None, timeout: float = 10.0):
    """-> (status|None, json|None, error|None). Never raises."""
    try:
        transport = httpx.HTTPTransport(uds=uds) if uds else None
        with httpx.Client(transport=transport, timeout=timeout) as c:
            r = c.request(method, base.rstrip("/") + path, params=params, json=body, headers=headers)
        try:
            data = r.json()
        except ValueError:
            data = None
        return r.status_code, data, None
    except Exception as e:  # noqa: BLE001
        return None, None, f"{type(e).__name__}: {e}"


def write_json(path: Path, obj: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    data = json.dumps(obj, indent=1, default=str)
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, path)
    return hashlib.sha256(data.encode()).hexdigest()


def validate_bundle(bundle: dict, mode: str = "synthetic") -> list[str]:
    """mode=synthetic (default): rail 1 unchanged - bundle.synthetic must be true.
    mode=real (ANKLE-GATE): bundle.synthetic must be FALSE (explicit, no accidental mixing) and
    every variant must be a public/rsID-or-HGVS variant - SYN-VAR fixtures cannot ride a real case."""
    errs = []
    if not isinstance(bundle, dict):
        return ["bundle must be an object"]
    if mode == "real":
        if bundle.get("synthetic") is not False:
            errs.append("bundle.synthetic must be false for a real-subject case (ANKLE-GATE)")
    elif bundle.get("synthetic") is not True:
        errs.append("bundle.synthetic must be true (rail 1)")
    vs = bundle.get("variants")
    if not isinstance(vs, list) or not vs:
        errs.append("bundle.variants must be a non-empty list")
        return errs
    for v in vs:
        if not isinstance(v, dict):
            errs.append("variant entries must be objects")
            continue
        vid, src = str(v.get("id", "")), v.get("source")
        if src == "public":
            if not (RE_RSID.match(vid) or RE_GHGVS.match(vid)):
                errs.append(f"public variant id {vid!r} must be an rsID or genomic HGVS")
            m = RE_GSUB.search(vid)
            if m and m.group(1).upper() == m.group(2).upper():
                # ERRATA-1 #4: the core ingest validator still accepts ref==alt no-ops; the runtime
                # refuses them itself instead of treating validator-pass as proof of change.
                errs.append(f"public variant {vid!r} is a no-op substitution (ref == alt)")
        elif src == "synthetic":
            if not RE_SYNVAR.match(vid):
                errs.append(f"synthetic variant id {vid!r} must match SYN-VAR-*")
            if mode == "real":
                errs.append(f"synthetic fixture variant {vid!r} cannot ride a real-subject case "
                            f"(real cases carry public/real variants only)")
        else:
            errs.append(f"variant {vid!r}: source must be public|synthetic")
    return errs


def _consent_gate(ctx: WorkerCtx) -> dict:
    s = ctx.settings
    sm = subject_mode(ctx.case)
    params = {"subject_ref": ctx.case["patient_ref"]}
    if sm == "real":
        # ANKLE-GATE: the consent service applies the real-subject predicate (real_self + all
        # analysis scopes). Synthetic cases send exactly the old query string - byte-identical.
        params["subject_mode"] = "real"
    st, data, err = http_json("GET", s.consent_url, "/gate/intake_complete", s.consent_uds,
                              params=params, timeout=s.consent_timeout_s)
    resp = None
    if isinstance(data, dict):
        resp = {k: data.get(k) for k in ("intake_complete", "reason", "consent_id", "status",
                                         "subject_ref") if k in data}
    ok = st == 200 and isinstance(data, dict) and data.get("intake_complete") is True
    out = {"endpoint": "GET /gate/intake_complete", "http_status": st, "response": resp,
           "error": err, "intake_complete": ok, "consent_status": None, "subject_mode": sm}
    if sm == "real" and ok:
        # Defense in depth (brief: "runtime P0 checks it"): never trust one boolean from another
        # service. Fetch the subject's operative consent and verify the allowed scopes ourselves.
        st2, recs, err2 = http_json("GET", s.consent_url, "/consent", s.consent_uds,
                                    params={"subject_ref": ctx.case["patient_ref"]},
                                    timeout=s.consent_timeout_s)
        out["scope_check"] = {"http_status": st2, "error": err2, "missing": None}
        if st2 == 200 and isinstance(recs, list):
            active = [r for r in recs if isinstance(r, dict) and r.get("status") == "active"
                      and r.get("subject_ref") == ctx.case["patient_ref"]]
            if not active:
                out["intake_complete"] = False
                out["scope_check"]["missing"] = list(covenant.REAL_REQUIRED_SCOPES)
                out["response"] = dict(out["response"] or {},
                                       reason="runtime scope check: no active consent record visible")
            else:
                op = sorted(active, key=lambda r: r.get("signed_ts") or "")[-1]
                allowed = set(op.get("allowed") or [])
                missing = [x for x in covenant.REAL_REQUIRED_SCOPES if x not in allowed]
                out["scope_check"]["consent_id"] = op.get("consent_id")
                out["scope_check"]["missing"] = missing
                if missing:
                    out["intake_complete"] = False
                    out["response"] = dict(out["response"] or {},
                                           reason=f"runtime scope check: consent {op.get('consent_id')} "
                                                  f"does not allow {','.join(missing)}")
        else:
            out["intake_complete"] = False
            out["response"] = dict(out["response"] or {},
                                   reason="runtime scope check: consent records unavailable (fail-closed)")
    if not ok and not out["intake_complete"]:
        cid = ctx.case.get("consent_id") or (resp or {}).get("consent_id")
        if cid:
            st2, d2, _ = http_json("GET", s.consent_url, f"/consent/{cid}", s.consent_uds,
                                   timeout=s.consent_timeout_s)
            if st2 == 200 and isinstance(d2, dict):
                out["consent_status"] = d2.get("status")
        if (resp or {}).get("status") == "revoked":
            out["consent_status"] = "revoked"
    return out


def consent_recheck(ctx: WorkerCtx) -> dict:
    """Used by the engine before genome-touching phases and before the human gate."""
    return _consent_gate(ctx)


# ----------------------------------------------------------------------------- P0..P7
def p0_intake(ctx: WorkerCtx) -> dict:
    sm = subject_mode(ctx.case)
    berrs = validate_bundle(ctx.bundle, sm)
    # ERRATA-2 §3: a door-provisioned case declares requires_interview; its runner inputs include the
    # completed intake interview, so intake is complete only once the interview hook attached
    # interview_id + >=1 QuestionnaireResponse ref (the vendored l4 gate reads bundle_loaded AND
    # consent_recorded; bundle_errors names the missing interview explicitly).
    need_iv = ctx.bundle.get("requires_interview") is True
    iv_ready = bool(ctx.case.get("interview_id")) and bool(ctx.case.get("questionnaire_response_refs"))
    if need_iv and not iv_ready:
        berrs = berrs + [f"interview not complete (requires_interview): interview_id="
                         f"{ctx.case.get('interview_id')} qr_refs={len(ctx.case.get('questionnaire_response_refs') or [])}"]
    gate = _consent_gate(ctx)
    art = {"intake": {"bundle_loaded": not berrs, "bundle_errors": berrs,
                      "interview_required": need_iv, "interview_ready": iv_ready,
                      "consent_recorded": gate["intake_complete"], "consent_gate": gate,
                      "case_consent_id": ctx.case.get("consent_id"),
                      "subject_mode": sm, "synthetic": sm == "synthetic"}}
    if gate.get("consent_status") == "revoked":
        art["flags"] = ["consent_revoked"]
    return art


def p1_qc(ctx: WorkerCtx) -> dict:
    b, case = ctx.bundle, ctx.case
    sm = subject_mode(case)
    qc_in = b.get("qc") or {}
    purity, cov = qc_in.get("tumor_purity"), qc_in.get("mean_coverage")
    checks = []

    def chk(name, ok, detail):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    if sm == "real":
        # ANKLE-GATE: a real bundle must declare synthetic=false; the synthetic marker check is
        # the same gate with the polarity a real case requires.
        chk("bundle_synthetic_marker", b.get("synthetic") is False,
            f"subject_mode=real: synthetic={b.get('synthetic')} (must be false)")
    else:
        chk("bundle_synthetic_marker", b.get("synthetic") is True, f"synthetic={b.get('synthetic')}")
    pid = case["patient_ref"].split("/", 1)[1]
    att = str(b.get("subject_synthetic_id") or "")
    if sm == "real":
        # ERRATA-2 §2 real reading: identity IS the Medplum UUID; a SYN marker would be a mislabel.
        syn_ok = bool(RE_MEDPLUM_UUID.match(pid)) and not pid.startswith("SYN-")
        chk("patient_ref_real_uuid", syn_ok,
            case["patient_ref"] + " (subject_mode=real: Medplum UUID required)")
    else:
        syn_ok = pid.startswith("SYN-") or (bool(RE_MEDPLUM_UUID.match(pid)) and att.startswith("SYN-"))
        chk("patient_ref_synthetic", syn_ok, case["patient_ref"] + (f" (attested {att})" if att else ""))
    berrs = validate_bundle(b, sm)
    chk("bundle_schema", not berrs, berrs or "ok")
    ids = [str(v.get("id")) for v in ctx.variants() if isinstance(v, dict)]
    chk("variants_unique", len(ids) == len(set(ids)) and ids, f"n={len(ids)}")
    structural = all(c["ok"] for c in checks)
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    purity_ok = structural and num(purity) and MIN_PURITY <= float(purity) <= 1.0
    coverage_ok = structural and num(cov) and float(cov) >= MIN_COVERAGE
    return {"qc": {"purity_ok": purity_ok, "coverage_ok": coverage_ok, "tumor_purity": purity,
                   "mean_coverage": cov, "structural_ok": structural, "checks": checks,
                   "thresholds": {"min_purity": MIN_PURITY, "min_mean_coverage": MIN_COVERAGE},
                   "deterministic": True, "synthetic_metrics": True},
            "raw_variants": ids}


def p2_subtract(ctx: WorkerCtx) -> dict:
    ev = []
    for v in ctx.variants():
        vid, src = str(v.get("id")), v.get("source")
        if src == "public":
            if not ctx.settings.balm_enabled:
                ev.append({"id": vid, "source": src, "read_support": False,
                           "error": "BALM core disabled in this instance (fail-closed)"})
                continue
            r = run_balm(ctx, "validate", vid, phase="P2")
            res = r.get("result") or {}
            ev.append({"id": vid, "source": src,
                       "read_support": bool(r["ok"] and res.get("read_support")),
                       "n_evidence": res.get("n_evidence"), "ingest": res.get("ingest"),
                       "core_chain_ok": res.get("core_chain_ok"),
                       "subtracted": None,
                       "subtraction": "n/a: public germline variant, no matched normal in stage 1",
                       "artifact": r.get("artifact"), "audit": r.get("audit"),
                       "error": r.get("error")})
        else:
            ev.append({"id": vid, "source": "synthetic", "synthetic": True,
                       "read_support": bool(v.get("read_support", True)), "subtracted": True})
    return {"variant_evidence": ev}


def _gate_reachable(s: Settings) -> dict:
    key = os.environ.get("GATE_API_KEY")
    if not key:
        return {"reachable": False, "error": "GATE_API_KEY not in env"}
    st, data, err = http_json("GET", s.gate_base_url, "/models", None,
                              headers={"Authorization": f"Bearer {key}"}, timeout=10)
    ids = [m.get("id") for m in (data or {}).get("data", [])] if isinstance(data, dict) else []
    return {"reachable": st == 200, "http_status": st, "error": err,
            "has_chat_model": "chat-model" in ids}


def p3_interpret(ctx: WorkerCtx) -> dict:
    s = ctx.settings
    interps, errors, gate_info = [], [], None
    want_llm = bool(ctx.bundle.get("llm", s.balm_llm_default))
    real = subject_mode(ctx.case) == "real"
    for v in ctx.variants():
        vid, src = str(v.get("id")), v.get("source")
        if src == "public":
            if not s.balm_enabled:
                errors.append({"id": vid, "error": "BALM core disabled (fail-closed)"})
                continue
            use_llm = False
            if want_llm and real:
                # ANKLE-GATE: assert BEFORE the reachability probe - the probe itself is an
                # HTTP call to the endpoint; a violation must not even open that socket.
                covenant.assert_endpoint("llm_gate", s.gate_base_url, s.local_allowlist)
            if want_llm:
                if gate_info is None:
                    gate_info = _gate_reachable(s)
                use_llm = bool(gate_info.get("reachable") and gate_info.get("has_chat_model"))
            r = run_balm(ctx, "classify", vid, phase="P3", llm=use_llm)
            res = r.get("result") or {}
            if r["ok"] and res.get("arbiter"):
                interps.append({
                    "id": vid, "source": "public", "gene": res.get("gene"),
                    "acmg_class": res.get("classification"), "arbiter": res.get("arbiter"),
                    "criteria": res.get("criteria"), "n_evidence": res.get("n_evidence"),
                    "evidence_linked": (res.get("n_evidence") or 0) > 0,
                    "core_emitted": res.get("emitted"), "core_chain_ok": res.get("core_chain_ok"),
                    "llm_requested": want_llm, "llm_used": use_llm, "llm": res.get("llm"),
                    "llm_headers": res.get("llm_headers"),
                    "spine_notes": res.get("spine_notes"), "artifact": r.get("artifact"),
                    "core_fingerprint": (res.get("core_fingerprint") or {}).get("sha256"),
                    "core_result_dump": res.get("core_result_dump"), "audit": r.get("audit")})
            else:
                errors.append({"id": vid, "error": r.get("error") or res.get("error"),
                               "artifact": r.get("artifact"), "audit": r.get("audit")})
        else:
            interps.append({"id": vid, "source": "synthetic", "synthetic": True,
                            "acmg_class": v.get("synthetic_class", "VUS"),
                            "arbiter": "not_classified_synthetic", "evidence_linked": True,
                            "note": "synthetic variant: NOT classified by the BALM core"})
    return {"interpretations": interps, "interpretation_errors": errors,
            "gate_probe": gate_info, "llm_deliberation_requested": want_llm}


def _lit_query(ctx: WorkerCtx) -> str:
    q = ctx.bundle.get("lit_query")
    if q:
        return str(q)[:300]
    parts = []
    for it in ctx.state.art("interpretations", []):
        parts.append(" ".join(x for x in (it.get("gene"), it.get("id"), it.get("acmg_class")) if x))
    return (" ; ".join(parts) or "variant interpretation evidence")[:300]


def p4_hypothesize(ctx: WorkerCtx) -> dict:
    s = ctx.settings
    cache = ctx.run_dir / "p4_lit.json"
    if cache.exists():
        lit = json.loads(cache.read_text())
        lit["cached_from_round"] = lit.get("round", 1)
    else:
        q = _lit_query(ctx)
        # ANKLE-GATE: P4 queries carry subject-derived content; a real case may only send them
        # to an allowlisted host (or over a Unix socket, which is local by construction).
        if subject_mode(ctx.case) == "real" and not s.lit_uds:
            covenant.assert_endpoint("lit_search", s.lit_url, s.local_allowlist)
        t0 = time.time()
        st, data, err = http_json("POST", s.lit_url, "/search", s.lit_uds,
                                  body={"query": q, "k": s.lit_k}, timeout=s.lit_timeout_s)
        hits = (data or {}).get("hits") or (data or {}).get("results") or [] if isinstance(data, dict) else []
        refs = []
        for i, h in enumerate(hits if isinstance(hits, list) else []):
            if isinstance(h, dict):
                refs.append({"id": h.get("doc_id") or h.get("id") or h.get("pmid") or f"hit{i}",
                             "chunk_id": h.get("chunk_id"),
                             "snippet": (h.get("title") or h.get("text") or "")[:200],
                             "score": h.get("score")})
        lit = {"ok": st == 200 and bool(refs), "http_status": st, "error": err, "query": q,
               "k": s.lit_k, "n_hits": len(refs), "refs": refs, "latency_s": round(time.time() - t0, 2),
               "round": ctx.state.art("_wetlab_rounds", 0) + 1,
               "endpoint": "POST /search", "uds": bool(s.lit_uds)}
        write_json(cache, lit)
    refs = lit.get("refs", [])
    interps = sorted(ctx.state.art("interpretations", []),
                     key=lambda it: (ARBITER_RANK.get(str(it.get("arbiter")), 3), str(it.get("id"))))
    hyps = []
    for rank, it in enumerate(interps, 1):
        hyps.append({
            "rank": rank, "variant": it.get("id"),
            "statement": (f"{it.get('id')} ({it.get('gene') or 'gene n/a'}) is "
                          f"{it.get('acmg_class') or 'unclassified'} with arbiter="
                          f"{it.get('arbiter')}; an orthogonal assay disagreeing with this call "
                          f"falsifies it"),
            "falsifiable": True,
            "falsifier": "orthogonal confirmation assay (stage 1: wetlab stub only)",
            "lit_refs": [r["id"] for r in refs[:3]]})
    out = {"hypotheses": hyps, "lit_service": {k: v for k, v in lit.items() if k != "refs"}}
    out["lit_service"]["ref_ids"] = [r["id"] for r in refs]
    if not lit.get("ok"):
        out["lit_service"]["note"] = "lit_service_unavailable_or_empty (enrichment only; P4 gate is hypothesis-based)"
    return out


def p5_wetlab(ctx: WorkerCtx) -> dict:
    r = int(ctx.state.art("_wetlab_rounds", 0))
    results = [{"hyp_rank": h.get("rank"), "variant": h.get("variant"), "round": r,
                "result": "not_run", "status": "stub", "synthetic": True,
                "note": "stage 1: no wetlab exists; stub artifact only"}
               for h in ctx.state.art("hypotheses", [])]
    path = ctx.run_dir / f"p5_wetlab_round{r}.json"
    sha = write_json(path, {"case_id": ctx.case_id, "round": r, "results": results})
    return {"wetlab_results": results, "wetlab_artifacts": (ctx.state.art("wetlab_artifacts", []) +
                                                             [{"path": str(path), "sha256": sha}])}


def _hyp_digest(hyps: list) -> str:
    core = [{"rank": h.get("rank"), "variant": h.get("variant"), "statement": h.get("statement"),
             "lit_refs": sorted(h.get("lit_refs") or [])} for h in hyps]
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()


def p6_update(ctx: WorkerCtx) -> dict:
    if ctx.settings.test_hooks and ctx.bundle.get("test_never_converge"):
        return {"converged": False, "update_note": "test hook: never converge"}
    d = _hyp_digest(ctx.state.art("hypotheses", []))
    prev = ctx.state.art("_hyp_digest")
    converged = prev is not None and prev == d
    return {"converged": converged, "_hyp_digest": d,
            "update_note": ("fixpoint: hypothesis set unchanged after wetlab round "
                            f"{ctx.state.art('_wetlab_rounds')}" if converged else
                            "first/changed hypothesis set -> another round (bounded by loop_guard)")}


def p7_synthesize(ctx: WorkerCtx) -> dict:
    st = ctx.state
    attacks = []
    for g in ("intake_complete", "qc_purity_coverage_pass", "variant_read_evidence_pass",
              "interpretation_recorded", "ranked_falsifiable_list_nonempty", "wetlab_results_recorded"):
        ok, detail = GATES[g](st)
        attacks.append({"attack": f"replay_gate:{g}", "survived": bool(ok), "detail": detail})
    pub = [i for i in st.art("interpretations", []) if i.get("source") == "public"]
    for it in pub:
        attacks.append({"attack": f"core_arbiter_present:{it['id']}",
                        "survived": it.get("arbiter") in ARBITER_RANK, "detail": it.get("arbiter")})
        fab = [n for n in (it.get("spine_notes") or []) if "fabricated" in n.lower()]
        attacks.append({"attack": f"fabricated_citation_screen:{it['id']}", "survived": True,
                        "detail": (fab[0] if fab else "no fabricated LLM citations reported by spine")})
    errs = st.art("interpretation_errors", [])
    attacks.append({"attack": "no_silent_core_errors", "survived": not errs,
                    "detail": f"{len(errs)} core error(s)"})
    adversary_survived = all(a["survived"] for a in attacks)
    lane = LaneChain.verify(ctx.chain.path)
    core_ok = all(bool(i.get("core_chain_ok")) for i in pub)
    attested = bool(lane["ok"]) and core_ok
    arb = [{"variant": i.get("id"), "source": i.get("source"), "arbiter": i.get("arbiter"),
            "acmg_class": i.get("acmg_class"), "core_emitted": i.get("core_emitted"),
            "llm_tokens": (i.get("llm") or {}).get("total_tokens")} for i in st.art("interpretations", [])]
    lit = st.art("lit_service", {}) or {}
    synthesis = (f"[SYNTHETIC research package, not a clinical result] {len(arb)} variant(s): " +
                 "; ".join(f"{a['variant']} arbiter={a['arbiter']} class={a['acmg_class']}" for a in arb) +
                 f". Literature hits: {lit.get('n_hits', 0)}. Wetlab: stub only "
                 f"({st.art('_wetlab_rounds')} round(s)). Nothing emitted; human decides.")
    path = ctx.run_dir / "p7_synthesis.json"
    sha = write_json(path, {"case_id": ctx.case_id, "synthesis": synthesis, "arbiter_summary": arb,
                            "attack_log": attacks, "attestation": {"lane_chain": lane,
                                                                   "core_logs_ok": core_ok}})
    return {"synthesis": synthesis, "adversary_survived": adversary_survived, "attested": attested,
            "attack_log": attacks, "arbiter_summary": arb,
            "attestation": {"lane_chain_ok": lane["ok"], "lane_chain_n": lane["n"], "core_logs_ok": core_ok},
            "synthesis_artifact": {"path": str(path), "sha256": sha}}


def default_workers() -> Dict[Phase, Callable[[WorkerCtx], dict]]:
    return {Phase.P0_INTAKE: p0_intake, Phase.P1_OMICS: p1_qc, Phase.P2_SUBTRACT: p2_subtract,
            Phase.P3_INTERPRET: p3_interpret, Phase.P4_HYPOTHESIZE: p4_hypothesize,
            Phase.P5_WETLAB: p5_wetlab, Phase.P6_UPDATE: p6_update, Phase.P7_SYNTHESIZE: p7_synthesize}


# ----------------------------------------------------------------------------- BALM subprocess
_CHILDREN: set = set()     # Popen objects WE started (own process group each)


def _killpg(proc, sig) -> None:
    try:
        os.killpg(proc.pid, sig)       # pgid == pid: start_new_session=True; only our own child group
    except (ProcessLookupError, PermissionError):
        pass


def kill_children() -> int:
    """Terminate BALM subprocesses this process started (used on shutdown). Never touches others."""
    n = 0
    for p in list(_CHILDREN):
        if p.poll() is None:
            _killpg(p, signal.SIGTERM)
            n += 1
    return n


_MUTATING = {"mkdir", "mkdirat", "rename", "renameat", "renameat2", "unlink", "unlinkat", "rmdir",
             "link", "linkat", "symlink", "symlinkat", "truncate", "chmod", "fchmodat", "chown",
             "lchown", "fchownat", "utimensat", "utime", "utimes", "mknod", "mknodat",
             "setxattr", "lsetxattr", "removexattr", "lremovexattr"}
_OPEN = {"open", "openat", "openat2", "creat"}
_WFLAGS = ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND")
_LINE = re.compile(r"^(?:\d+\s+)?(\w+)\((.*)\)\s+=\s+(-?\d+|\?)")
_QSTR = re.compile(r'"((?:[^"\\]|\\.)*)"')


def audit_strace(prefix: Path, cwd: Path, allowed: list[str]) -> dict:
    files = sorted(prefix.parent.glob(prefix.name + ".*"))
    writes, outside, unresolved, n = set(), set(), set(), 0
    for fp in files:
        cur = str(cwd)
        for line in fp.read_text(errors="replace").splitlines():
            m = _LINE.match(line)
            if not m:
                continue
            name, args, ret = m.groups()
            if ret == "?" or int(ret) < 0:
                continue
            paths = _QSTR.findall(args)
            if name == "chdir" and paths:
                cur = os.path.normpath(os.path.join(cur, paths[0]))
                continue
            if name in _OPEN:
                if not (name == "creat" or any(f in args for f in _WFLAGS)):
                    continue
            elif name not in _MUTATING:
                continue
            n += 1
            at_cwd = not name.endswith("at") or args.startswith("AT_FDCWD") or name in ("rename",)
            for p in paths[:2]:
                if p.startswith("/"):
                    rp = os.path.normpath(p)
                elif at_cwd:
                    rp = os.path.normpath(os.path.join(cur, p))
                else:
                    unresolved.add(f"{name}:{p}")
                    continue
                writes.add(rp)
                if not any(rp == a or rp.startswith(a.rstrip("/") + "/") for a in allowed):
                    outside.add(rp)
    for fp in files:  # keep evidence, compressed
        with fp.open("rb") as src, gzip.open(str(fp) + ".gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
        fp.unlink()
    return {"strace": True, "trace_files": len(files), "mutating_syscalls": n,
            "writes": sorted(writes)[:60], "n_write_paths": len(writes),
            "outside_lane": sorted(outside), "unresolved": sorted(unresolved),
            "clean": not outside and not unresolved}


def run_balm(ctx: WorkerCtx, mode: str, variant: str, phase: str, llm: bool = False) -> dict:
    s = ctx.settings
    if subject_mode(ctx.case) == "real":
        # ANKLE-GATE: assert before the BALM child is even spawned - the child env carries
        # BALM_LLM_BASE_URL, so a non-local gate must never reach a subprocess of a real case.
        covenant.assert_endpoint("llm_gate", s.gate_base_url, s.local_allowlist)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", variant)
    tag = f"{phase}-{mode}-{safe}"
    core_cache = s.home / "balm-core" / "cache"          # public evidence cache (lane-wide)
    core_logs = ctx.run_dir / "balm-core-logs"           # per-case core scribe logs
    out_json = ctx.run_dir / f"{tag}.json"
    tmpdir = s.home / "tmp"
    for d in (core_cache, core_logs, tmpdir):
        d.mkdir(parents=True, exist_ok=True)
    cmd = [str(s.balm_python), "-B", str(DRIVER), "--mode", mode, "--variant", variant,
           "--cache", str(core_cache), "--logs", str(core_logs), "--out", str(out_json)]
    if llm:
        cmd.append("--llm")
    env = {"PATH": "/usr/bin:/bin", "HOME": os.environ.get("HOME", "~"),
           "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1",
           "TMPDIR": str(tmpdir), "BALM_LLM_BASE_URL": s.gate_base_url, "BALM_OFFLINE": "0",
           "BALM_LLM_TIMEOUT": "240"}
    if os.environ.get("GATE_API_KEY"):
        env["BALM_LLM_API_KEY"] = os.environ["GATE_API_KEY"]  # by name; never logged
    audit: dict = {"strace": False}
    prefix = None
    if s.strace_audit and shutil.which("strace"):
        prefix = s.audit_dir / "strace" / f"{ctx.case_id}-{tag}-{int(time.time())}"
        prefix.parent.mkdir(parents=True, exist_ok=True)
        cmd = ["strace", "-f", "-ff", "-qq", "-s", "4096", "-e", "trace=%file", "-o", str(prefix)] + cmd
    ctx.log("balm_core_start", {"phase": phase, "mode": mode, "variant": variant, "llm": llm,
                                "strace": prefix is not None})
    t0 = time.time()
    err = None
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                cwd=str(s.home), env=env, start_new_session=True)
    except FileNotFoundError as e:
        proc = None
        rc, stderr_tail, err = -2, "", f"core python/strace not found: {e}"
    if proc is not None:
        _CHILDREN.add(proc)
        try:
            _, stderr = proc.communicate(timeout=s.balm_timeout_s)
            rc, stderr_tail = proc.returncode, (stderr or "")[-800:]
        except subprocess.TimeoutExpired:
            _killpg(proc, signal.SIGKILL)
            proc.communicate()
            rc, stderr_tail, err = -9, "", f"timeout after {s.balm_timeout_s}s"
        finally:
            _CHILDREN.discard(proc)
    if prefix is not None:
        allowed = [str(s.home), str(s.lane), "/dev/null", "/dev/tty"]
        try:
            audit = audit_strace(prefix, s.home, allowed)
        except Exception as e:  # noqa: BLE001
            audit = {"strace": True, "clean": False, "error": f"audit parse failed: {e}"}
        if "Operation not permitted" in stderr_tail and "ptrace" in stderr_tail.lower():
            audit = {"strace": False, "reason": "ptrace not permitted"}
    result = None
    if out_json.exists():
        try:
            result = json.loads(out_json.read_text())
        except ValueError:
            result = None
    ok = rc == 0 and bool(result and result.get("ok"))
    if not ok and err is None:
        err = (result or {}).get("error") or f"driver rc={rc}: {stderr_tail[-300:]}"
    sha = hashlib.sha256(out_json.read_bytes()).hexdigest() if out_json.exists() else None
    ctx.log("balm_core_result", {"phase": phase, "mode": mode, "variant": variant, "ok": ok,
                                 "rc": rc, "elapsed_s": round(time.time() - t0, 2),
                                 "artifact": str(out_json), "artifact_sha256": sha,
                                 "arbiter": (result or {}).get("arbiter"),
                                 "classification": (result or {}).get("classification"),
                                 "llm_total_tokens": ((result or {}).get("llm") or {}).get("total_tokens"),
                                 "core_fingerprint": ((result or {}).get("core_fingerprint") or {}).get("sha256"),
                                 "audit_clean": audit.get("clean"), "error": err})
    return {"ok": ok, "result": result, "artifact": str(out_json), "artifact_sha256": sha,
            "audit": audit, "error": err if not ok else None}
