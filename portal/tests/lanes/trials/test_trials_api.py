"""API tests through the harness: auth, roles, consent, isolation 404s,
audit rows, timeline emits, degraded AI, honesty rails, exports, card."""
from __future__ import annotations

import json

from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import timeline as timeline_mod
from balm.core.web import RequestContext, User
from balm.lanes.trials import LANE

from .conftest import sample_rows


def _patch(u, path, json):
    """AuthedClient has no .patch; send its cookie/CSRF/Origin manually."""
    return u._c.patch(path, json=json, headers=u._headers())


def audit_rows(action: str) -> list:
    con = db_mod.get_db()
    rows = con.execute(
        "SELECT * FROM audit_log WHERE action=? ORDER BY seq",
        (action,),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["meta"] = json.loads(d["meta_json"]) if d["meta_json"] else {}
        out.append(d)
    return out


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()["data"]


# ------------------------------------------------------------- catalog
def test_requires_auth(harness):
    r = harness.client.get("/api/trials/search")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_ingest_admin_only_and_validation(harness, member, loaded):
    # member cannot load
    r = member.post("/api/trials/catalog", json={"trials": []})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden"
    # bad row -> 400, catalog untouched (all-or-nothing)
    r = member.get("/api/trials/search")
    assert ok(r)["total"] == 60
    admin = harness.login("admin")
    r = admin.post("/api/trials/catalog",
                   json={"trails": "nope", "source": "x"})
    assert r.status_code == 400
    r = admin.post("/api/trials/catalog",
                   json={"trials": [{"nct_id": "BAD"}], "source": "x"})
    assert r.status_code == 400
    assert ok(admin.get("/api/trials/search"))["total"] == 60
    # re-ingest same source is an idempotent refresh
    d = ok(admin.post("/api/trials/catalog",
                      json={"trials": sample_rows(), "source": "refresh"}))
    assert (d["inserted"], d["updated"], d["total"]) == (0, 60, 60)
    assert len(audit_rows("trials.ingest")) == 2


def test_search_and_honesty_rails(harness, member, loaded):
    d = ok(member.get("/api/trials/search?limit=5"))
    assert d["total"] == 60 and len(d["trials"]) == 5
    assert d["informational"] == \
        "Informational only — ask your oncology team"
    assert d["as_of"] and d["as_of"].startswith("20")
    d = ok(member.get("/api/trials/search?q=zzznothingzzz"))
    assert d["total"] == 0 and d["trials"] == []
    d = ok(member.get("/api/trials/search?phase=PHASE2&status=RECRUITING"))
    assert 0 < d["total"] < 60
    r = member.get("/api/trials/search?limit=0")
    assert r.status_code == 400


def test_facets_meta_detail(harness, member, loaded):
    f = ok(member.get("/api/trials/facets"))["facets"]
    assert {p["value"] for p in f["phase"]} == \
        {"PHASE1", "PHASE2", "PHASE3", "NA"}
    m = ok(member.get("/api/trials/meta"))
    assert m["meta"]["count"] == 60 and m["meta"]["source"]
    assert m["no_eligibility"].startswith("No eligibility criteria")
    assert m["stale"] is False

    d = ok(member.get("/api/trials/trial/NCT07749586"))
    t = d["trial"]
    src = next(r for r in sample_rows() if r["nct_id"] == "NCT07749586")
    assert t["title"] == src["title"]          # verbatim, zero invention
    assert t["enrollment"] == src["enrollment"]
    assert d["saved"] is None and d["cases"] == []
    assert any("Conditions:" in g for g in d["gist"])
    assert d["no_eligibility"] in d["gist"]

    r = member.get("/api/trials/trial/NCT99999999")
    assert r.status_code == 404
    r = member.get("/api/trials/trial/garbage")
    assert r.status_code == 400


# ------------------------------------------------------------- saved
def _save(ac, nct, note=""):
    return ok(ac.post("/api/trials/saved",
                      json={"nct_id": nct, "note": note}))["saved"]


def test_save_flow_audit_timeline(harness, member, loaded):
    item = _save(member, "NCT07749586", "ask about the HPK1 angle")
    assert item["nct_id"] == "NCT07749586"
    assert item["note"] == "ask about the HPK1 angle"

    # the audit row points at the person's own saved entry and never names the
    # trial (security review H6: the trail outlives the account)
    arows = audit_rows("trials.save")
    assert len(arows) == 1 and arows[0]["target_id"] == item["id"]
    assert arows[0]["target_type"] == "saved" and arows[0]["meta"] == {"note": True}
    assert arows[0]["subject_user_id"] == member.user["id"]
    assert "NCT07749586" not in json.dumps(arows[0], default=str)

    ev = timeline_mod.list(member.user["id"], cards=["trials"])
    assert any(e["kind"] == "saved" and e["ref_id"] == "NCT07749586"
               and "Saved trial" in e["title"] for e in ev)

    d = ok(member.get("/api/trials/saved"))
    assert d["count"] == 1
    row = d["saved"][0]
    assert row["trial"]["status"] == "RECRUITING"
    assert row["in_catalog"] is True
    assert d["informational"]

    # duplicate -> honest 400
    r = member.post("/api/trials/saved", json={"nct_id": "NCT07749586"})
    assert r.status_code == 400
    # unknown trial -> 404 (nothing invented)
    r = member.post("/api/trials/saved", json={"nct_id": "NCT99999999"})
    assert r.status_code == 404
    # note update + unsave
    d = ok(_patch(member, f"/api/trials/saved/{item['id']}",
                  {"note": "updated"}))
    assert d["saved"]["note"] == "updated"
    assert ok(member.delete(f"/api/trials/saved/{item['id']}"))["nct_id"] \
        == "NCT07749586"
    assert ok(member.get("/api/trials/saved"))["count"] == 0


def test_isolation_404_never_403(harness, member, other, loaded):
    item = _save(member, "NCT07749586", "private note")
    link = ok(member.post(f"/api/trials/saved/{item['id']}/case",
                          json={"case_id": "case-member"}))["case_link"]
    assert ok(other.get("/api/trials/saved"))["count"] == 0
    # other member cannot read/update/delete member's row
    r = _patch(other, f"/api/trials/saved/{item['id']}", {"note": "stolen"})
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
    r = other.delete(f"/api/trials/saved/{item['id']}")
    assert r.status_code == 404
    r = other.post(f"/api/trials/saved/{item['id']}/case",
                   json={"case_id": "case-x"})
    assert r.status_code == 404
    # ...nor delete member's case link
    r = other.delete(f"/api/trials/cases/{link['id']}")
    assert r.status_code == 404
    # case links are sealed per owner: other sees none of member's
    assert ok(other.get("/api/trials/cases"))["case_links"] == []


def test_case_link_flow(harness, member, loaded):
    item = _save(member, "NCT02977780", "")
    d = ok(member.post(f"/api/trials/saved/{item['id']}/case",
                       json={"case_id": "case-2026.07", "label": "2nd opinion"}))
    link = d["case_link"]
    assert link["case_id"] == "case-2026.07"
    assert link["nct_id"] == "NCT02977780"
    r = member.post(f"/api/trials/saved/{item['id']}/case",
                    json={"case_id": "case-2026.07"})
    assert r.status_code == 400  # duplicate attach
    r = member.post(f"/api/trials/saved/{item['id']}/case",
                    json={"case_id": "../evil"})
    assert r.status_code == 400
    # the audit row points at the link (an id minted here), not at the case
    # reference the person typed and not at the trial
    arows = audit_rows("trials.case_link")
    assert (arows[-1]["target_type"], arows[-1]["target_id"]) == ("case_link", link["id"])
    assert "case-2026.07" not in json.dumps(arows[-1], default=str)
    assert "NCT02977780" not in json.dumps(arows[-1], default=str)
    ev = timeline_mod.list(member.user["id"], cards=["trials"])
    assert any(e["kind"] == "case_link" and e["ref_id"] == "case-2026.07"
               for e in ev)
    assert link["id"] in [l["id"] for l in
                          ok(member.get("/api/trials/cases"))["case_links"]]
    assert ok(member.delete(f"/api/trials/cases/{link['id']}"))["deleted"] \
        == link["id"]
    assert ok(member.get("/api/trials/cases"))["case_links"] == []


# ------------------------------------------------------------- consent
def test_store_consent_required(harness, member, loaded):
    consent_mod.set_consent(member.user["id"], "store", False,
                            actor_id=member.user["id"])
    r = member.post("/api/trials/saved", json={"nct_id": "NCT07749586"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "store"
    # reads stay open (it is the member's own data)
    assert ok(member.get("/api/trials/saved"))["count"] == 0


def test_ai_consent_and_gist(harness, member, loaded):
    consent_mod.set_consent(member.user["id"], "ai_processing", False,
                            actor_id=member.user["id"])
    r = member.post("/api/trials/gist", json={"nct_id": "NCT07749586"})
    assert r.status_code == 409
    consent_mod.set_consent(member.user["id"], "ai_processing", True,
                            actor_id=member.user["id"])
    harness.fake_ai.add_script("This synthetic study tests ARV-6723.")
    d = ok(member.post("/api/trials/gist", json={"nct_id": "NCT07749586"}))
    assert d["gist"] == "This synthetic study tests ARV-6723."
    assert d["informational"]
    # prompt carries ONLY stored fields (no invented context)
    call = harness.fake_ai.calls[-1]
    prompt = call["messages"][0]["content"]
    assert "NCT07749586" in prompt and "Advanced Solid Tumor" in prompt
    assert "eligibility" in prompt.lower()
    assert call["purpose"] == "trials.gist"


def test_gist_degrades_visibly(harness, member, loaded):
    harness.fake_ai.fail_next = True
    r = member.post("/api/trials/gist", json={"nct_id": "NCT07749586"})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "ai_unavailable"
    arows = audit_rows("trials.gist")
    assert arows[-1]["meta"]["ok"] == 0  # honest failure recorded
    r = member.post("/api/trials/gist", json={"nct_id": "NCT99999999"})
    assert r.status_code == 404


# ------------------------------------------------------- exports + card
def test_export_formats_audited(harness, member, loaded):
    _save(member, "NCT07749586", "=SUM(evil)")
    r = member.get("/api/trials/export?format=csv")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert "'=SUM(evil)" in r.text
    assert "Informational only" in r.text
    assert "attachment" in r.headers.get("content-disposition", "")
    body = member.get("/api/trials/export?format=json").content
    d = json.loads(body)
    assert d["saved"][0]["nct_id"] == "NCT07749586"
    assert d["informational"]
    txt = member.get("/api/trials/export?format=txt").text
    assert "My note: =SUM(evil)" in txt
    r = member.get("/api/trials/export?format=bibtex")
    assert r.status_code == 400
    assert len(audit_rows("trials.export")) == 3


def test_summary_route(harness, member, loaded):
    _save(member, "NCT02977780", "")
    d = ok(member.get("/api/trials/summary"))
    assert d["saved"] == 1
    assert d["recruiting_matching"] >= 1
    assert d["catalog"]["count"] == 60
    assert d["informational"]


def test_home_card_tile(harness, member, loaded):
    _save(member, "NCT02977780", "")
    tiles = ok(member.get("/api/home/cards"))["cards"]
    tile = next(t for t in tiles if t["kind"] == "trials")
    assert tile["title"] == "Trials"
    labels = {r["label"]: r["value"] for r in tile["rows"]}
    assert labels["Saved trials"] == "1"
    assert int(labels["Recruiting now"]) >= 1
    assert labels["Trials listed"] == "60"
    assert tile["as_of"] and tile["source"]
    assert tile["error"] is None


def test_home_card_empty_catalog(harness, member):
    tiles = ok(member.get("/api/home/cards"))["cards"]
    tile = next(t for t in tiles if t["kind"] == "trials")
    labels = {r["label"]: r["value"] for r in tile["rows"]}
    assert labels["Saved trials"] == "0"
    assert labels["Recruiting now"] == "0"
    assert labels["Trials listed"] == "0"
    # QA 2026-11-09: the home tile speaks plainly (no "catalog empty")
    assert tile["badge"]["text"] == "trial list not loaded yet"
    assert "catalog" not in " ".join(
        [tile["badge"]["text"]] + [r["label"] + " " + (r.get("hint") or "") for r in tile["rows"]]).lower()


def test_lane_export_hook_e1(harness, member, loaded):
    _save(member, "NCT07749586", "note for export")
    rc = RequestContext(None, settings=harness.settings, app=harness.app,
                        user=User(member.user["id"], "m@example.test", "M",
                                  "member"))
    files = LANE.export(rc)
    assert set(files) == {"saved.json", "saved.csv", "cases.csv", "saved.txt"}
    d = json.loads(files["saved.json"])
    assert d["saved"][0]["nct_id"] == "NCT07749586"
    assert "note for export" in files["saved.txt"].decode()


def test_csrf_required(harness, member, loaded):
    r = member.raw_post("/api/trials/saved",
                        headers={
                            "Cookie": f"__Host-balm_s={member.sid}",
                            "Origin": harness.settings.public_origin,
                        },
                        json={"nct_id": "NCT07749586"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def test_an_unsaved_trial_leaves_the_timeline(harness, member, loaded):
    """A trial taken off the list is no longer offered (e.g. by the swarm's record picker)."""
    uid = member.user["id"]
    gone = _save(member, "NCT07749586")
    nct_kept = next(r["nct_id"] for r in sample_rows() if r["nct_id"] != "NCT07749586")
    _save(member, nct_kept)
    refs = sorted(e["ref_id"] for e in timeline_mod.list(uid, cards=["trials"]) if e["kind"] == "saved")
    assert refs == sorted(["NCT07749586", nct_kept])
    ok(member.delete(f"/api/trials/saved/{gone['id']}"))
    left = [e["ref_id"] for e in timeline_mod.list(uid, cards=["trials"]) if e["kind"] == "saved"]
    assert left == [nct_kept]
    assert len(audit_rows("trials.save")) == 2 and len(audit_rows("trials.unsave")) == 1


# ---------------------------------------- SECFIX-B2: security review H6 and M4
def _withdraw_every_consent(ac):
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def test_removing_a_saved_trial_or_a_case_link_needs_no_consent(harness, member, loaded):
    """Review M4: withdrawing consent must never block cleanup."""
    kept = _save(member, "NCT07749586")
    gone = _save(member, "NCT02977780")
    link = ok(member.post(f"/api/trials/saved/{kept['id']}/case",
                          json={"case_id": "case-zz9"}))["case_link"]
    _withdraw_every_consent(member)
    r = member.post("/api/trials/saved", json={"nct_id": "NCT07085767"})   # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert ok(member.delete(f"/api/trials/cases/{link['id']}"))["deleted"] == link["id"]
    assert ok(member.delete(f"/api/trials/saved/{gone['id']}"))["deleted"] == gone["id"]
    assert ok(member.delete(f"/api/trials/saved/{kept['id']}"))["deleted"] == kept["id"]
    assert ok(member.get("/api/trials/saved"))["count"] == 0


def test_the_audit_trail_never_names_a_trial_or_a_case(harness, member, loaded):
    """Review H6: which study a person read about or saved says what they
    are treated for, and audit rows outlive the account."""
    item = _save(member, "NCT07749586", "ask about the HPK1 angle")
    ok(member.post(f"/api/trials/saved/{item['id']}/case", json={"case_id": "case-zz9"}))
    assert member.post("/api/trials/gist", json={"nct_id": "NCT07749586"}).status_code == 200
    r = member._c.patch(f"/api/trials/saved/{item['id']}", json={"note": "second note"},
                        headers=member._headers())
    assert r.status_code == 200, r.text
    ok(member.delete(f"/api/trials/saved/{item['id']}"))
    con = db_mod.get_db()
    rows = [dict(r) for r in con.execute(
        "SELECT action, target_type, target_id, meta_json FROM audit_log"
        " WHERE action LIKE 'trials.%' AND action != 'trials.ingest' ORDER BY seq")]
    assert {r["action"] for r in rows} >= {"trials.save", "trials.case_link", "trials.gist",
                                           "trials.note", "trials.unsave"}
    text = json.dumps(rows)
    for secret in ("NCT0", "case-zz9", "HPK1", "second note"):
        assert secret not in text, secret
    by = {r["action"]: r for r in rows}
    assert by["trials.gist"]["target_id"] is None and json.loads(by["trials.gist"]["meta_json"]) == {"ok": True}
    assert by["trials.unsave"]["target_id"] == item["id"]
