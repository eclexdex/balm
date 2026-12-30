"""Insights API tests through the real harness (CONTRACT §11): auth,
ownership 404s, consent, audit, timeline, degraded AI, staleness, card,
E1 export hook, privacy at rest."""
from __future__ import annotations

import json

from balm.core import ai as ai_mod
from balm.core import audit as audit_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod

from balm.lanes.insights import LANE


# ------------------------------------------------------ synthetic seeding
def seed_labs_series(u, points, *, name="Hemoglobin", unit="g/dL",
                     rng="13.0-17.0"):
    """POST one manual labs report per (day, value) tuple. All synthetic."""
    for day, value in points:
        r = u.post("/api/labs/manual", json={
            "collected_at": day,
            "rows": [{"name": name, "value": str(value), "unit": unit,
                      "range": rng}],
        })
        assert r.status_code == 201, r.text


def seed_med(u, name="Syntheticamine", code="123456",
             start_day="2026-06-15", end_day=None):
    r = u.post("/api/meds/meds", json={"name": name, "code": code,
                                       "start_day": start_day,
                                       **({"end_day": end_day}
                                          if end_day else {})})
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]["med"]


def seed_problem(u, code, display, effective_dt, status="active"):
    r = u.post("/api/records/items", json={
        "kind": "problem", "code": code, "code_system": "snomed",
        "display": display, "status": status,
        "effective_dt": effective_dt})
    assert r.status_code in (200, 201), r.text
    return r.json()["data"]["item"]


def run_insights(u):
    r = u.post("/api/insights/run", json={})
    assert r.status_code == 200, r.text
    return r.json()["data"]


# stable-then-jump hemoglobin: 13.5,13.6,13.4,13.5 then 17.9 (z >> +2)
HGB_STABLE = [("2026-05-01", 13.5), ("2026-06-01", 13.6),
              ("2026-07-01", 13.4), ("2026-08-01", 13.5)]
HGB_JUMP = HGB_STABLE + [("2026-09-01", 17.9)]


def data(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


# ------------------------------------------------------------------- auth
def test_auth_required(harness):
    r = harness.client.get("/api/insights/overview")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_csrf_enforced(harness, member):
    r = harness.client.post(
        "/api/insights/run", json={},
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


# ----------------------------------------------------------- overview/run
def test_overview_empty_member(harness, member):
    d = data(member.get("/api/insights/overview"))
    assert d["sources"]["labs"]["available"] is True
    assert d["analytes"] == [] and d["open_flags"] == 0
    assert d["latest_run"] is None and d["stale"] is False


def test_run_creates_flags_and_audits_and_timeline(harness, member):
    seed_labs_series(member, HGB_JUMP)
    d = data(member.post("/api/insights/run", json={}))
    assert d["new_flags"] == 1 and d["open_flags"] == 1
    assert d["flags"][0]["kind"] == "sigma"
    rows = audit_mod.for_subject(member.user["id"], limit=20)
    assert any(r["action"] == "insights.run" for r in rows)
    evs = timeline_mod.list(member.user["id"], cards=["insights"])
    assert any(e["kind"] == "analysis" and "flag" in e["title"] for e in evs)
    # overview now reports the flag + fresh run
    ov = data(member.get("/api/insights/overview"))
    hgb = next(a for a in ov["analytes"] if a["group"] == "hgb")
    assert hgb["open_flags"] == 1
    assert ov["stale"] is False
    assert ov["open_flags"] == 1


def test_run_dedups_and_autoresolves(harness, member):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    d2 = run_insights(member)  # same inputs -> nothing new, nothing resolved
    assert d2["new_flags"] == 0 and d2["resolved"] == 0
    # a normal follow-up value makes the sigma condition vanish
    seed_labs_series(member, [("2026-10-01", 13.6)])
    d3 = run_insights(member)
    assert d3["resolved"] == 1 and d3["open_flags"] == 0
    flags = data(member.get("/api/insights/flags"))["flags"]
    assert flags[0]["state"] == "resolved"


def test_run_meta_carries_hash_and_counts(harness, member):
    seed_labs_series(member, HGB_STABLE)
    run_insights(member)
    rows = audit_mod.for_subject(member.user["id"], limit=20)
    run_rows = [r for r in rows if r["action"] == "insights.run"]
    assert run_rows and len(run_rows[0]["meta"]["hash"]) == 16
    assert run_rows[0]["meta"]["labs"] == len(HGB_STABLE)


# ------------------------------------------------------------- staleness
def test_staleness_flips_when_inputs_change(harness, member):
    seed_labs_series(member, HGB_STABLE)
    run_insights(member)
    ov = data(member.get("/api/insights/overview"))
    assert ov["stale"] is False
    seed_labs_series(member, [("2026-10-01", 13.9)])
    ov2 = data(member.get("/api/insights/overview"))
    assert ov2["stale"] is True
    assert ov2["current_input_hash"] != ov2["latest_run"]["input_hash"]
    run_insights(member)
    ov3 = data(member.get("/api/insights/overview"))
    assert ov3["stale"] is False
    fl = data(member.get("/api/insights/flags"))
    assert fl["stale"] is False


def test_flag_payload_carries_input_hash_and_computed_at(harness, member):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    f = data(member.get("/api/insights/flags"))["flags"][0]
    assert len(f["input_hash"]) == 64
    assert f["computed_at"].startswith("20")
    assert f["dedup"].startswith("sigma:hgb:")


# ---------------------------------------------------------- analyte view
def test_analyte_detail_series_and_stats(harness, member):
    seed_labs_series(member, HGB_JUMP)
    d = data(member.get("/api/insights/analytes/hgb"))
    assert len(d["points"]) == 5
    assert d["points"][0]["date"] == "2026-05-01"
    assert d["stats"]["n"] == 5
    assert d["stats"]["range"] == [13.0, 17.0]
    assert d["banner"].startswith("AI-generated")
    r = member.get("/api/insights/analytes/nope_unknown")
    assert r.status_code == 404
    r = member.get("/api/insights/analytes/Bad%20Group")
    assert r.status_code == 400


# -------------------------------------------------------------- ownership
def test_flags_isolated_between_members(harness, member, other, admin):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    fid = data(member.get("/api/insights/flags"))["flags"][0]["id"]
    # other member: nothing visible, no cross-resolve
    assert data(other.get("/api/insights/flags"))["flags"] == []
    r = other.post(f"/api/insights/flags/{fid}/resolve", json={})
    assert r.status_code == 404
    r = admin.post(f"/api/insights/flags/{fid}/resolve", json={})
    assert r.status_code == 404
    # owner still can
    r = member.post(f"/api/insights/flags/{fid}/resolve", json={})
    assert r.status_code == 200
    assert r.json()["data"]["flag"]["state"] == "resolved"
    rows = audit_mod.for_subject(member.user["id"], limit=20)
    assert any(r_["action"] == "insights.resolve" for r_ in rows)
    # reopen -> open again
    r = member.post(f"/api/insights/flags/{fid}/reopen", json={})
    assert r.status_code == 200
    assert r.json()["data"]["flag"]["state"] == "open"
    r = member.post("/api/insights/flags/deadbeef/reopen", json={})
    assert r.status_code == 404


def test_explains_isolated_between_members(harness, member, other):
    seed_labs_series(member, HGB_JUMP)
    harness.fake_ai.add_script("Synthetic annotation about the trend.")
    member.post("/api/insights/explain", json={"group": "hgb"})
    assert data(other.get("/api/insights/explains/hgb"))["explains"] == []
    got = data(member.get("/api/insights/explains/hgb"))["explains"]
    assert len(got) == 1 and got[0]["banner"].startswith("AI-generated")


# ---------------------------------------------------------------- consent
def _revoke(u, scope):
    r = u.put("/api/account/consents", json={"consents": {scope: False}})
    assert r.status_code == 200, r.text


def test_run_needs_store_consent(harness, member):
    _revoke(member, "store")
    r = member.post("/api/insights/run", json={})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "store"


def test_explain_needs_ai_consent(harness, member):
    seed_labs_series(member, HGB_JUMP)
    _revoke(member, "ai_processing")
    r = member.post("/api/insights/explain", json={"group": "hgb"})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "ai_processing"
    # nothing was stored by the refused call
    assert data(member.get("/api/insights/explains/hgb"))["explains"] == []
    assert not harness.fake_ai.calls


def test_explain_foreign_group_404_before_consent(harness, member, admin):
    # CARETEAM-C class fix: the analyte resolves in the CALLER'S own data
    # FIRST — a foreign/unknown group is a uniform 404 even though the
    # caller (admin) lacks ai_processing consent (409 must not leak a
    # consent-shaped answer for a probe of another member's data).
    seed_labs_series(member, HGB_JUMP)
    r = admin.post("/api/insights/explain", json={"group": "hgb"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
    assert not harness.fake_ai.calls


def test_resolve_needs_store_consent(harness, member):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    fid = data(member.get("/api/insights/flags"))["flags"][0]["id"]
    _revoke(member, "store")
    r = member.post(f"/api/insights/flags/{fid}/resolve", json={})
    assert r.status_code == 409


# ------------------------------------------------------------ AI explain
def test_explain_happy_path_stores_annotation_with_banner(harness, member):
    seed_labs_series(member, HGB_JUMP)
    d = data(member.post("/api/insights/explain",
                         json={"group": "hgb"}))
    ex = d["explain"]
    assert ex["text"] == "FAKE-AI-REPLY"
    assert ex["banner"] == "AI-generated — verify with your clinician"
    assert ex["n_points"] == 5 and len(ex["series_hash"]) == 64
    # the DATA in the response comes from the engine, never from the model
    assert [p["value"] for p in d["series"]] == [13.5, 13.6, 13.4, 13.5,
                                                 17.9]
    assert d["stats"]["n"] == 5
    calls = harness.fake_ai.calls
    assert calls and calls[-1]["method"] == "chat"
    assert calls[-1]["purpose"] == "insights.explain"
    assert calls[-1]["user_id"] == member.user["id"]
    # ERRATA E17: no output limit of its own (was 800, which now ends as ai_truncated)
    assert calls[-1]["max_tokens"] == ai_mod.MAX_OUTPUT_TOKENS
    # prompt carries the values and the no-new-numbers instruction
    msgs = calls[-1]["messages"]
    assert "17.9" in msgs[1]["content"]
    assert "never" in msgs[0]["content"] and "invent" in msgs[0]["content"]
    rows = audit_mod.for_subject(member.user["id"], limit=20)
    assert any(r["action"] == "insights.explain" for r in rows)
    evs = timeline_mod.list(member.user["id"], cards=["insights"])
    assert any(e["kind"] == "ai_note" for e in evs)


def test_a_note_dropped_to_make_room_leaves_the_timeline_with_it(harness, member, other, monkeypatch):
    """An analyte keeps a fixed number of AI notes; the oldest is dropped when
    a new one is written. Its timeline entry used to stay, pointing at a note
    that no longer exists."""
    from balm.lanes.insights import engine, routes

    monkeypatch.setattr(engine, "MAX_EXPLAINS_PER_GROUP", 2)
    ticks = iter(range(1, 60))          # one second apart: "oldest" is by time written
    monkeypatch.setattr(routes, "_now", lambda: f"2026-09-10T10:00:{next(ticks):02d}+00:00")
    uid = member.user["id"]
    seed_labs_series(member, HGB_JUMP)
    seed_labs_series(other, HGB_JUMP)
    theirs = data(other.post("/api/insights/explain", json={"group": "hgb"}))["explain"]["id"]

    def notes(user_id):
        return [e["ref_id"] for e in timeline_mod.list(user_id, cards=["insights"])
                if e["kind"] == "ai_note" and e["ref_type"] == "insights_explain"]

    def stored():
        return {x["id"] for x in data(member.get("/api/insights/explains/hgb"))["explains"]}

    made = [data(member.post("/api/insights/explain", json={"group": "hgb"}))["explain"]["id"] for _ in range(2)]
    assert sorted(notes(uid)) == sorted(made) and stored() == set(made), "nothing is dropped below the limit"

    third = data(member.post("/api/insights/explain", json={"group": "hgb"}))["explain"]["id"]
    assert stored() == {made[1], third}, "the oldest note made room"
    assert sorted(notes(uid)) == sorted([made[1], third]), "and its timeline entry went with it"
    fourth = data(member.post("/api/insights/explain", json={"group": "hgb"}))["explain"]["id"]
    assert sorted(notes(uid)) == sorted([third, fourth]) == sorted(stored())
    assert notes(other.user["id"]) == [theirs], "another person's notes and entries are not touched"
    # the audit log keeps every note that was written
    written = [r for r in audit_mod.for_subject(uid, limit=50) if r["action"] == "insights.explain"]
    assert len(written) == 4


def test_explain_degrades_visibly_when_ai_down(harness, member):
    seed_labs_series(member, HGB_JUMP)
    harness.fake_ai.fail_next = True
    r = member.post("/api/insights/explain", json={"group": "hgb"})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "ai_unavailable"
    assert data(member.get("/api/insights/explains/hgb"))["explains"] == []


def test_explain_input_validation(harness, member):
    seed_labs_series(member, HGB_JUMP)
    for body, code in (({}, 400), ({"group": "NOPE"}, 400),
                       ({"group": "missing_analyte"}, 404)):
        r = member.post("/api/insights/explain", json=body)
        assert r.status_code == code, (body, r.status_code, r.text)
    # a single-point analyte (glucose, canonicalized to mg/dL) -> 400
    seed_labs_series(member, [("2026-11-01", 5.2)], name="Glucose",
                     unit="mmol/L", rng="4.0-6.0")
    r = member.post("/api/insights/explain", json={"group": "glu_serum"})
    assert r.status_code == 400


def test_explain_needs_two_points(harness, member):
    seed_labs_series(member, [("2026-05-01", 13.5)])
    r = member.post("/api/insights/explain", json={"group": "hgb"})
    assert r.status_code == 400


# --------------------------------------------------------- co-occurrence
def test_cooccurrence_rows_and_note(harness, member):
    seed_med(member, start_day="2026-06-15")
    seed_problem(member, "12345678", "Synthetic fatigue syndrome",
                 "2026-07-05")
    seed_problem(member, "23456789", "Old synthetic eczema", "2020-01-05",
                 status="resolved")
    d = data(member.get("/api/insights/cooccurrence"))
    pairs = {(r["med"], r["problem"]) for r in d["rows"]}
    assert pairs == {("Syntheticamine", "Synthetic fatigue syndrome")}
    assert "not imply" in d["note"] or "does not imply" in d["note"]
    assert d["by_med"]["Syntheticamine"] == 1


# ------------------------------------------------------------ degraded
def test_solo_lane_degrades_honestly():
    """Subprocess: without the source lanes every read degrades honestly
    (in-process would hit anyio's process-global threadpool recycling
    connections from the earlier schema-complete harnesses)."""
    import os
    import subprocess

    alpha = os.path.abspath(os.path.join(os.path.dirname(__file__),
                                         "..", "..", ".."))
    r = subprocess.run(
        [os.path.join(alpha, ".venv", "bin", "python"),
         os.path.join(os.path.dirname(__file__), "solo_probe.py")],
        cwd=alpha, capture_output=True, text=True, timeout=300,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "SOLO_OK" in r.stdout


# ------------------------------------------------------------------ card
def test_card_summary_rows_and_badge(harness, member):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    r = member.get("/api/home/cards")
    tile = next(c for c in r.json()["data"]["cards"]
                if c["kind"] == "insights")
    labels = {row["label"]: row["value"] for row in tile["rows"]}
    assert labels["Open flags"] == "1"
    assert labels["Analytes tracked"] == "1"
    assert tile["badge"] == {"text": "1 flag to look at", "tone": "hold"}
    assert tile["as_of"].startswith("20")
    assert any("own history" in (row.get("hint") or "")
               for row in tile["rows"])


def test_card_degraded_in_solo_lane():
    """Covered by solo_probe.py (fresh process, honest tile rows)."""
    import os
    import subprocess

    alpha = os.path.abspath(os.path.join(os.path.dirname(__file__),
                                         "..", "..", ".."))
    r = subprocess.run(
        [os.path.join(alpha, ".venv", "bin", "python"),
         os.path.join(os.path.dirname(__file__), "solo_probe.py")],
        cwd=alpha, capture_output=True, text=True, timeout=300,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0 and "SOLO_OK" in r.stdout, (r.stdout, r.stderr)


# ---------------------------------------------------------- E1 export
class _FakeRc:
    """Minimal duck-typed RequestContext for the E1 hook."""

    def __init__(self, member):
        self.user = type("U", (), {"id": member.user["id"]})()
        self._db = db_mod.get_db()
        self._ukey = crypto_mod.keyring.for_user(member.user["id"])

    @property
    def db(self):
        return self._db

    @property
    def ukey(self):
        return self._ukey


def test_e1_export_hook_files(harness, member):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    harness.fake_ai.add_script("Synthetic annotation.")
    member.post("/api/insights/explain", json={"group": "hgb"})
    files = LANE.export(_FakeRc(member))
    assert set(files) == {"flags.json", "explains.json"}
    flags = json.loads(files["flags.json"])
    assert flags["flags"][0]["kind"] == "sigma"
    assert flags["runs"][0]["n_flags"] == 1
    explains = json.loads(files["explains.json"])
    assert explains[0]["banner"].startswith("AI-generated")
    assert explains[0]["group"] == "hgb"


# ------------------------------------------------------ privacy at rest
def test_no_plaintext_insight_columns_in_db(harness, member, other):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    harness.fake_ai.add_script("DistinctSyntheticAnnotationMarker")
    member.post("/api/insights/explain", json={"group": "hgb"})
    con = db_mod.get_db()
    for table in ("insights_flags", "insights_explains", "insights_runs"):
        rows = con.execute(
            f"SELECT * FROM {table} WHERE user_id=?",
            (member.user["id"],)).fetchall()
        assert rows, table
        blob = json.dumps([dict(r) for r in rows], default=lambda b:
                          b.hex() if isinstance(b, bytes) else str(b))
        assert "DistinctSyntheticAnnotationMarker" not in blob
        assert "Hemoglobin" not in blob
        # only structural columns are plaintext
        cols = set(dict(rows[0]).keys())
        allowed = {"id", "user_id", "kind", "state", "created", "updated",
                   "payload_enc", "computed_at", "input_hash", "n_flags",
                   "group_key", "model", "facts_enc", "group_tag"}
        assert cols <= allowed, (table, cols - allowed)
        # security review H5: which test, which rule and the hash of the
        # inputs are sealed (facts_enc / group_tag); their old columns are empty
        for r in rows:
            for old_plain in ("kind", "input_hash", "group_key"):
                assert dict(r).get(old_plain, "") == "", (table, old_plain)
            assert r["facts_enc"] is not None
        assert '"hgb"' not in blob and "sigma" not in blob
    # input_hash is a sha256 over structure, not a value oracle
    h = data(member.get("/api/insights/overview"))["current_input_hash"]
    assert "13.5" not in h


def test_aad_forge_fails_closed(harness, member):
    seed_labs_series(member, HGB_JUMP)
    run_insights(member)
    con = db_mod.get_db()
    row = con.execute(
        "SELECT id, payload_enc FROM insights_flags WHERE user_id=?",
        (member.user["id"],)).fetchone()
    ukey = crypto_mod.keyring.for_user(member.user["id"])
    try:
        ukey.open_json(row["payload_enc"], f"insights:flag:other:{row['id']}")
        raised = False
    except Exception:
        raised = True
    assert raised, "wrong-AAD decrypt must fail closed"


def test_flag_rows_are_aad_bound_to_their_row(harness, member):
    """Swapping two flag ciphertexts between rows must not decrypt:
    the AAD binds row id + owner (kills an AAD-dropping mutant)."""
    seed_labs_series(member, HGB_JUMP)  # sigma flag on hgb
    for day, v in [("2026-05-01", 5.0), ("2026-06-01", 9.0),
                   ("2026-07-01", 9.5)]:
        seed_labs_series(member, [(day, v)], name="Glucose",
                         unit="mmol/L", rng="4.0-6.0")  # range_persist H
    run_insights(member)
    con = db_mod.get_db()
    rows = con.execute(
        "SELECT id, payload_enc FROM insights_flags WHERE user_id=?"
        " ORDER BY id", (member.user["id"],)).fetchall()
    assert len(rows) == 2
    ukey = crypto_mod.keyring.for_user(member.user["id"])
    kinds = set()
    for i, r in enumerate(rows):
        other = rows[1 - i]
        payload = ukey.open_json(r["payload_enc"],
                                 f"insights:flag:{member.user['id']}:{r['id']}")
        kinds.add(payload["kind"])
        try:  # other row's ciphertext under this row's AAD must fail
            ukey.open_json(other["payload_enc"],
                           f"insights:flag:{member.user['id']}:{r['id']}")
            raised = False
        except Exception:
            raised = True
        assert raised, "cross-row ciphertext must not decrypt"
    assert kinds == {"sigma", "range_persist"}
