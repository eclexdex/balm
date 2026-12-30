"""API tests through the harness: auth, consent, isolation, guards, gates,
audit + timeline + card summary (CONTRACT §11)."""
from __future__ import annotations

import json

import pytest

from balm.core import jobs as jobs_mod
from balm.core import ai as ai_mod
from balm.core import timeline as tl
from balm.core.consent import SCOPES

from swarmhelpers import (create_run, plan_json, referee_json, run_full,
                                seed_timeline, script_full_run, wait_run,
                                ROLES, SEATED, agent_json, claim)


def test_runs_require_auth(harness):
    assert harness.client.get("/api/swarm/runs").status_code == 401
    assert harness.client.post(
        "/api/swarm/runs", json={"question": "x" * 20, "records": ["1"]},
        headers={"Origin": harness.settings.public_origin},
    ).status_code == 401


def test_create_requires_swarm_consent(harness):
    ac = harness.login("member", consents=("store", "ai_processing"))
    r = create_run(ac, "Is the synthetic nodule stable?", ["1"])
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "swarm"


def test_create_requires_ai_processing_consent(harness):
    ac = harness.login("member", consents=("store", "swarm"))
    r = create_run(ac, "Is the synthetic nodule stable?", ["1"])
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "ai_processing"


def test_create_validates_question(harness):
    ac = harness.login()
    ids = seed_timeline(ac.user["id"], 1)
    assert create_run(ac, "short", ids).status_code == 400
    assert create_run(ac, "q" * 1001, ids).status_code == 400


def test_create_validates_records(harness):
    ac = harness.login()
    ids = seed_timeline(ac.user["id"], 1)
    assert create_run(ac, "Is the synthetic nodule stable?", []).status_code == 400
    r = create_run(ac, "Is the synthetic nodule stable?", ["424242"])
    assert r.status_code == 400 and "424242" in r.json()["error"]["message"]
    assert create_run(ac, "Is the synthetic nodule stable?",
                      [ids[0], ids[0]]).status_code == 400  # duplicates
    assert create_run(ac, "Is the synthetic nodule stable?",
                      [str(i) for i in range(21)]).status_code == 400  # >20


def test_create_audits_and_emits_timeline(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    r = ac.get("/api/swarm/audit").json()["data"]
    assert r["counts"].get("swarm.create") == 1
    evs = [e for e in tl.list(ac.user["id"]) if e["card"] == "swarm"]
    kinds = {e["kind"] for e in evs}
    assert "run" in kinds
    assert any(e["ref_id"] == run_id for e in evs)


def test_run_completes_to_held_with_roster(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert d["status"] == "held"
    # 4 readers + the integrator and the advocate (always with a record) + skeptic + grader
    assert [e["role"] for e in d["roster"]] == list(SEATED)
    assert [e["stage"] for e in d["roster"]] == ["done"] * 8
    assert all(e["doing"] == "" for e in d["roster"]), "nobody is still doing anything in a held run"
    models = {e["role"]: e["model"] for e in d["roster"]}
    assert models["radiology"] == ai_mod.MODELS["chat"]
    assert models["skeptic"] == models["grader"] == ai_mod.MODELS["reason"]  # critics reason
    assert models["integrator"] == models["advocate"] == ai_mod.MODELS["reason"]
    assert [r["status"] for r in d["rounds"]] == ["done"] * 4
    assert d["synthesis"]["model"] == "reasoning-model"  # referee = reason role
    assert d["job"]["status"] == "done" and d["job"]["progress"] == 100
    assert d["question"] == "Is the synthetic lung nodule stable compared to last year?"


def test_citation_guard_counts_asserted(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    # fixture: 4 uncited claims (historian/radiology/labs/skeptic second claims)
    # and 4 foreign-cited claims (3x record:999999 + 1 bad pmid), all dropped
    assert d["dropped"]["uncited"] == 4
    assert d["dropped"]["foreign"] == 4
    assert d["dropped"]["foreign_cites"] == 4
    assert all(c["cites"] for c in d["claims"])
    # per-agent numbers visible on the roster
    rad = [e for e in d["roster"] if e["role"] == "radiology"][0]
    assert rad["dropped_uncited"] == 1 and rad["dropped_foreign"] == 1
    lit = [e for e in d["roster"] if e["role"] == "literature"][0]
    assert lit["dropped_foreign"] == 1  # the never-searched pmid


def test_disagreement_score_hand_checked(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    big = max(d["groups"], key=lambda g: len(g["claims"]))
    # fixture group: historian+radiology+labs+literature support (4 distinct
    # agents), skeptic dissents (1) -> 1/(4+1) = 0.20
    assert set(big["support_agents"]) == {"historian", "radiology", "labs",
                                          "literature"}
    assert big["dissent_agents"] == ["skeptic"]
    assert big["disagreement"] == 0.2
    for c in d["claims"]:
        if c["group"] == big["id"]:
            assert c["disagreement"] == 0.2  # score shown per claim


def test_export_held_is_refused(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert d["status"] == "held"
    r = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "run_held"


def test_release_then_export(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    r = ac.post(f"/api/swarm/runs/{run_id}/release")
    assert r.status_code == 200 and r.json()["data"]["status"] == "released"
    # audited + timeline event
    assert ac.get("/api/swarm/audit").json()["data"]["counts"][
        "swarm.release"] == 1
    evs = [e for e in tl.list(ac.user["id"])
           if e["card"] == "swarm" and e["kind"] == "release"]
    assert evs and evs[0]["ref_id"] == run_id
    # text sheet
    r = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert "attachment" in r.headers.get("content-disposition", "")
    body = r.text
    assert "Is the synthetic lung nodule stable" in body
    assert f'from "{d["records"][0]["title"]}"' in body  # every claim keeps its source, by title
    assert f"record:{d['records'][0]['id']}" not in body and run_id not in body, "no record number and no run id"
    assert "AI-generated synthesis" in body
    # html sheet
    r = ac.get(f"/api/swarm/runs/{run_id}/export?format=html")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    low = r.text.lower()
    assert low.count("<style>") == 1 and "style=" not in low and "<script" not in low and "http" not in low
    # export audited with format meta
    assert ac.get("/api/swarm/audit").json()["data"]["counts"][
        "swarm.export"] == 2


def test_the_sheet_is_dated_by_the_zone_the_download_carries(harness):
    """A plain download link sends no zone, so the sheet's day was the UTC day. The page now fetches the
    sheet with the header every other request carries; the route dates the sheet by it."""
    import re

    ac = harness.login()
    run_id, _d = run_full(ac, harness.fake_ai)
    assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200

    def released_on(fmt, zone=None):
        r = ac.get(f"/api/swarm/runs/{run_id}/export?format={fmt}", headers={"X-BALM-TZ": zone} if zone else {})
        assert r.status_code == 200
        return re.search(r"Human-released: (\d+ \w+ \d{4})", r.text).group(1)

    for fmt in ("txt", "html"):
        # two zones 26 hours apart are never on the same calendar day
        far_east, far_west = released_on(fmt, "Pacific/Kiritimati"), released_on(fmt, "Etc/GMT+12")
        assert far_east != far_west, "the day follows the zone of the request"
        assert released_on(fmt) == released_on(fmt, "UTC"), "no zone sent: the UTC day, as before"
        assert released_on(fmt, "Not/AZone") == released_on(fmt, "UTC")


def test_export_bad_format_rejected(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    ac.post(f"/api/swarm/runs/{run_id}/release")
    assert ac.get(f"/api/swarm/runs/{run_id}/export?format=pdf"
                  ).status_code == 400


def test_release_twice_rejected(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200
    r = ac.post(f"/api/swarm/runs/{run_id}/release")
    assert r.status_code == 409 and r.json()["error"]["code"] == "run_state"


def test_running_run_cannot_be_released_or_exported(harness):
    """Deterministic running state: stop the job workers so the queued job
    cannot finish, then restart them to complete the run."""
    ac = harness.login()
    uid = ac.user["id"]
    ids = seed_timeline(uid, 2)
    script_full_run(harness.fake_ai, ids[0])
    jobs_mod.stop()
    try:
        r = create_run(ac, "Is the synthetic lung nodule stable?", ids)
        assert r.status_code == 201
        run_id = r.json()["data"]["run_id"]
        d = ac.get(f"/api/swarm/runs/{run_id}").json()["data"]
        assert d["status"] == "running"
        assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 409
        r = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt")
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "run_state"
        # detail shows live job status while running
        assert d["job"]["status"] in ("queued", "running")
    finally:
        jobs_mod.start(harness.app)
    d = wait_run(ac, run_id, timeout=20)
    assert d["status"] == "held"  # restarted worker finished the job


def test_discard_flow(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert ac.post(f"/api/swarm/runs/{run_id}/discard").status_code == 200
    d = ac.get(f"/api/swarm/runs/{run_id}").json()["data"]
    assert d["status"] == "discarded"
    r = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt")
    assert r.status_code == 409 and r.json()["error"]["code"] == "run_state"
    assert ac.post(f"/api/swarm/runs/{run_id}/discard").status_code == 409
    assert ac.get("/api/swarm/audit").json()["data"]["counts"][
        "swarm.discard"] == 1


def test_wrong_user_isolation_404(harness):
    a = harness.login()
    run_id, d = run_full(a, harness.fake_ai)
    b = harness.login()
    assert b.get(f"/api/swarm/runs/{run_id}").status_code == 404
    assert b.post(f"/api/swarm/runs/{run_id}/release").status_code == 404
    assert b.get(f"/api/swarm/runs/{run_id}/export?format=txt"
                 ).status_code == 404
    assert b.get(f"/api/swarm/runs/{run_id}/discard".replace(
        "/discard", "")).status_code == 404
    runs = b.get("/api/swarm/runs").json()["data"]["runs"]
    assert runs == []  # list shows only own runs
    # other user's timeline records cannot be used either
    ids = seed_timeline(a.user["id"], 1)
    assert create_run(b, "Is the synthetic nodule stable?", ids
                      ).status_code == 400


def test_referee_failure_fails_run_visibly(harness, monkeypatch):
    ac = harness.login()
    uid = ac.user["id"]
    ids = seed_timeline(uid, 2)
    fake = harness.fake_ai
    script_full_run(fake, ids[0], extra_literature_bad_pmid=False)
    fake_chat = fake.chat

    def failing_chat(messages, *, role="chat", **kw):
        if role == "reason":
            from balm.core.ai import AIUnavailable
            raise AIUnavailable("gate down at referee")
        return fake_chat(messages, role=role, **kw)

    monkeypatch.setattr(fake, "chat", failing_chat)  # teardown restores
    r = create_run(ac, "Is the synthetic lung nodule stable?", ids)
    run_id = r.json()["data"]["run_id"]
    d = wait_run(ac, run_id)
    assert d["status"] == "failed"
    assert "referee" in (d["error"] or "")
    assert d["job"]["status"] == "failed"
    # E17: a failed run never leaves a round "running" or "waiting" in what the page reads
    assert {r["id"]: r["status"] for r in d["rounds"]} == {
        "read": "done", "respond": "done", "critique": "done", "referee": "failed"}
    assert d["synthesis"] is None
    # readers finished (chat model); critics share the failing reason model and failed softly
    assert d["roster"] and all(e["stage"] == "done" for e in d["roster"] if e["role"] in ROLES[:4])
    # failed runs can never be released or exported
    assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 409
    assert ac.get(f"/api/swarm/runs/{run_id}/export?format=txt"
                  ).status_code == 409


def test_degraded_agent_visible_but_run_holds(harness):
    ac = harness.login()
    uid = ac.user["id"]
    ids = seed_timeline(uid, 2)
    fake = harness.fake_ai
    # the planner seats all four readers; the historian's read is a scripted failure
    fake.add_script(plan_json(ROLES[:4]), purpose="swarm.plan")
    fake.add_script("synthetic gate failure", fail=True, purpose="swarm.agent.historian")
    script_full_run(fake, ids[0], readers=("radiology", "labs", "literature"),
                    extra_literature_bad_pmid=False, plan=False)
    r = create_run(ac, "Is the synthetic lung nodule stable?", ids)
    run_id = r.json()["data"]["run_id"]
    d = wait_run(ac, run_id)
    assert d["status"] == "held"  # degraded, not failed
    hist = [e for e in d["roster"] if e["role"] == "historian"][0]
    assert hist["stage"] == "failed"
    assert hist["error"] == "The AI service did not give a usable answer."
    assert hist["error_code"] == "ai_unavailable"
    # 3 readers + integrator + advocate + 2 critics
    assert sum(1 for e in d["roster"] if e["stage"] == "done") == 7
    # E17: the detail says how many seats sat and how many could not answer
    assert (d["seats_seated"], d["seats_failed"]) == (8, 1)


def test_run_that_loses_most_first_round_reviewers_fails_with_a_plain_reason(harness):
    """E17: today such a run was "held" with a normal-looking answer."""
    ac = harness.login()
    ids = seed_timeline(ac.user["id"], 2)
    fake = harness.fake_ai
    fake.add_script(plan_json(ROLES[:4]), purpose="swarm.plan")  # historian, radiology, labs, literature
    fake.add_script("historian cut off", fail="truncated", purpose="swarm.agent.historian")
    fake.add_script("historian cut off again", fail="truncated", purpose="swarm.agent.historian")
    fake.add_script("radiology timed out", fail="timeout", purpose="swarm.agent.radiology")
    fake.add_script("radiology timed out again", fail="timeout", purpose="swarm.agent.radiology")
    fake.add_script("labs gate error", fail=True, purpose="swarm.agent.labs")
    fake.add_script(agent_json([claim("one synthetic cited claim", [f"record:{ids[0]}", "pmid:00000001"])]),
                    purpose="swarm.agent.literature")
    fake.add_script(referee_json("An answer that must not be presented."), purpose="swarm.referee")
    r = create_run(ac, "Is the synthetic lung nodule stable?", ids)
    run_id = r.json()["data"]["run_id"]
    d = wait_run(ac, run_id)
    assert d["status"] == "failed" and d["error"] == "not enough reviewers answered"
    assert d["synthesis"] is None, "no answer is presented"
    assert (d["seats_seated"], d["seats_failed"]) == (8, 3)
    reasons = {e["role"]: e["error"] for e in d["roster"] if e["stage"] == "failed"}
    assert reasons == {
        "historian": "The model's answer was cut off before it finished (tried twice).",
        "radiology": "The model took too long to answer (tried twice).",
        "labs": "The AI service did not give a usable answer."}
    assert not any(r["status"] in ("running", "waiting") for r in d["rounds"])
    assert [r["status"] for r in d["rounds"]] == ["done", "not_reached", "not_reached", "not_reached"]
    assert d["job"]["status"] == "failed"
    assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 409
    listed = [x for x in ac.get("/api/swarm/runs").json()["data"]["runs"] if x["id"] == run_id][0]
    assert listed["status"] == "failed" and listed["error"] == "not enough reviewers answered"
    assert fake.script and "must not be presented" in fake.script[-1]["text"], "the referee was never called"
    fake.script.clear()


def test_held_run_reports_zero_failed_seats(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert d["status"] == "held" and (d["seats_seated"], d["seats_failed"]) == (8, 0)
    by_role = {e["role"]: e for e in d["roster"]}
    assert by_role["skeptic"]["responded"] == 1 and by_role["grader"]["responded"] == 10
    assert by_role["skeptic"]["checked"] == 9, "every claim on the board was checked against the records"


def test_literature_consent_skip_visible(harness):
    ac = harness.login(consents=tuple(s for s in SCOPES if s != "literature"))
    uid = ac.user["id"]
    ids = seed_timeline(uid, 2)
    fake = harness.fake_ai
    n_lit_before = len(harness.fake_lit.calls)
    # the scout sits out: script the three readers, their responses, critics, referee
    script_full_run(fake, ids[0], lit=False)
    r = create_run(ac, "Is the synthetic lung nodule stable?", ids)
    run_id = r.json()["data"]["run_id"]
    d = wait_run(ac, run_id)
    # E13: a scout without consent is an empty chair, not a skipped roster row
    assert all(e["role"] != "literature" for e in d["roster"])
    lit = [s for s in d["sits_out"] if s["role"] == "literature"][0]
    assert "literature scope" in lit["reason"]
    new_lit = harness.fake_lit.calls[n_lit_before:]
    assert new_lit == []  # no literature search happened in this run
    # a pmid cite from another agent is now invalid (no hits in this run)
    assert all("pmid:" not in c for cl in d["claims"] for c in cl["cites"])


def test_records_route_lists_timeline_events(harness):
    ac = harness.login()
    ids = seed_timeline(ac.user["id"], 3)
    r = ac.get("/api/swarm/records").json()["data"]["events"]
    # timeline.list orders occurred_at DESC: labs(10-03), imaging(10-01),
    # genomics(09-20)
    assert [str(e["id"]) for e in r] == [str(ids[1]), str(ids[0]), str(ids[2])]
    assert all(e["title"] for e in r)
    only_labs = ac.get("/api/swarm/records?cards=labs").json()["data"]["events"]
    assert [e["card"] for e in only_labs] == ["labs"]


def test_summary_and_home_card(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)  # held
    s = ac.get("/api/swarm/summary").json()["data"]
    assert s["runs"] == 1 and s["held"] == 1 and s["last"]["id"] == run_id
    cards = ac.get("/api/home/cards").json()["data"]["cards"]
    tile = [c for c in cards if c["kind"] == "swarm"][0]
    labels = {row["label"]: row["value"] for row in tile["rows"]}
    assert labels["Runs"] == "1" and labels["Held"] == "1"
    assert tile["badge"]["tone"] == "hold"
    assert tile["source"] == "balm/lanes/swarm"


def test_audit_route_counts_only(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    ac.post(f"/api/swarm/runs/{run_id}/release")
    ac.get(f"/api/swarm/runs/{run_id}/export?format=txt")
    data = ac.get("/api/swarm/audit").json()["data"]
    assert set(data.keys()) == {"counts", "total"}
    assert all(isinstance(v, int) for v in data["counts"].values())
    assert data["counts"]["swarm.create"] == 1
    assert data["counts"]["swarm.release"] == 1
    assert data["counts"]["swarm.export"] == 1
    assert data["total"] == 3


def test_export_hook_keeps_swarm_json_to_released_runs_and_says_the_rest_as_text(harness):
    """swarm.json (which other cards read as records) holds released runs only.
    Every other review BALM holds is exported too, as text and marked as what
    it is (bug scan 2026-11-22, S5: a discarded or unreleased review used to be
    in no file). This test asserted `set(files) == {"swarm.json"}` before."""
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    ac.post(f"/api/swarm/runs/{run_id}/release")
    # second run stays held
    run2, d2 = run_full(ac, harness.fake_ai,
                        question="Second synthetic question about labs?")
    # third run is released, then discarded
    run3, d3 = run_full(ac, harness.fake_ai, question="Third synthetic question, later discarded?")
    ac.post(f"/api/swarm/runs/{run3}/release")
    assert ac.post(f"/api/swarm/runs/{run3}/discard").status_code == 200
    from balm.lanes.swarm import LANE
    rc = type("RC", (), {})()
    rc.user = type("U", (), {"id": ac.user["id"]})()
    files = LANE.export(rc)
    assert set(files.keys()) == {"swarm.json", "reviews-not-released.txt"}
    doc = json.loads(files["swarm.json"])
    assert doc["count"] == 1
    assert doc["runs"][0]["id"] == run_id
    assert doc["runs"][0]["question"] == \
        "Is the synthetic lung nodule stable compared to last year?"
    # the rest: a function (only the account export asks for it), text, each review marked
    assert callable(files["reviews-not-released.txt"])
    text = files["reviews-not-released.txt"]().decode("utf-8")
    assert f"Review {run2}: WAITING FOR YOUR DECISION" in text
    assert f"Review {run3}: DISCARDED" in text and "Released before it was discarded" in text
    assert "Second synthetic question about labs?" in text and "Third synthetic question, later discarded?" in text
    assert run_id not in text, "a released review is in swarm.json only"
    assert "None of them is part of your medical record." in text
    # another user's export hook sees nothing
    rc2 = type("RC", (), {})()
    other = harness.login()
    rc2.user = type("U", (), {"id": other.user["id"]})()
    theirs = LANE.export(rc2)
    assert set(theirs) == {"swarm.json"} and json.loads(theirs["swarm.json"])["count"] == 0


def test_csrf_enforced(harness):
    ac = harness.login()
    r = harness.client.post(
        "/api/swarm/runs", json={"question": "x" * 20, "records": ["1"]},
        headers={"Cookie": f"__Host-balm_s={ac.sid}",
                 "Origin": harness.settings.public_origin})  # cookie, no CSRF
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


def test_list_shows_decrypted_question_for_owner(harness):
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    runs = ac.get("/api/swarm/runs").json()["data"]["runs"]
    assert runs[0]["question"].startswith("Is the synthetic lung nodule")
    assert runs[0]["status"] == "held"
    assert runs[0]["n_claims"] == len(d["claims"])


def test_roster_reasons_and_empty_chairs_on_the_run(harness):
    """E13: every seat says why it sat; genetics sits out with a reason even
    when a genomic record is selected, because the engine is not serving."""
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai, n_records=3)  # imaging, labs, genomics
    assert d["status"] == "held"
    assert [e["role"] for e in d["roster"]] == ["historian", "radiology", "labs", "integrator",
                                                "literature", "advocate", "skeptic", "grader"]
    assert all(e["reason"] for e in d["roster"])
    hist = [e for e in d["roster"] if e["role"] == "historian"][0]
    assert hist["reason"] == "synthetic reason for historian"  # the planner's why
    assert "3 selected records" in hist["rules_reason"]        # the rules' why, kept alongside
    by_role = {s["role"]: s for s in d["sits_out"]}
    assert set(by_role) == {"genetics", "meds", "visit", "coordinator"}
    assert "genomics engine is not serving" in by_role["genetics"]["reason"]
    assert by_role["coordinator"]["reason"] == "not chosen by the planner for this question"
    assert d["plan"]["source"] == "planner" and len(d["plan"]["seats"]) == 8
    assert d["plan"]["rounds"] == 1 and d["plan"]["focus"] == ["whether the nodule changed"]
    # the doctor sheet carries both the seat reasons and the empty chair
    ac.post(f"/api/swarm/runs/{run_id}/release")
    txt = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt").text
    assert "Seated because:" in txt
    assert "Genetics reviewer sat out: the genomics engine is not serving" in txt


def test_rounds_grades_and_gaps_reach_the_detail_and_the_sheet(harness):
    """E15: the detail carries rounds, response links, grades and the referee's gaps."""
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert d["status"] == "held"
    assert [r["id"] for r in d["rounds"]] == ["read", "respond", "critique", "referee"]
    # read: 4 readers. deliberation: the first table, 4 responses + the advocate, the update.
    # the read of the record nobody cited, check, dissent and grade, and the two explanations compared
    # in both orders: 6. write-up: 3 independent ones and the final answer.
    assert [r["calls"] for r in d["rounds"]] == [4, 7, 6, 4]
    assert [s["id"] for s in d["rounds"][2]["steps"]] == ["sweep", "check", "dissent", "grade", "tournament"]
    assert [[s["id"] for s in r["steps"]] for r in d["rounds"]] == [
        ["read"], ["integrate:0", "respond:1", "integrate:1"],
        ["sweep", "check", "dissent", "grade", "tournament"], ["drafts", "final"]]
    assert all(s["status"] == "done" for r in d["rounds"] for s in r["steps"])
    rounds = {c["round"] for c in d["claims"]}
    assert rounds == {"read", "respond", "advocate", "critique"}
    responses = [c for c in d["claims"] if c["round"] == "respond"]
    assert len(responses) == 4 and all(c["about"] and c["about"] != c["agent"] for c in responses)
    assert all(c["grade"] == "moderate" for c in d["claims"])
    assert d["synthesis"]["gaps"] == ["a recent imaging report would settle the size question"]
    readers = [e for e in d["roster"] if e["role"] in ROLES[:4]]
    assert all(e["engaged"] for e in readers)
    ac.post(f"/api/swarm/runs/{run_id}/release")
    txt = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt").text
    assert "THE ROUNDS" in txt and "Deliberation: finished" in txt
    assert "The team was chosen by the planner." in txt and "Gap noted before the review:" in txt
    assert "WHAT THE RECORDS COULD NOT SETTLE" in txt and txt.index("WHAT THE RECORDS COULD NOT SETTLE") < txt.index("APPENDIX")
    assert "evidence grade moderate" in txt and "agrees with another reviewer" in txt


def test_a_live_snapshot_that_cannot_be_written_is_skipped_and_the_run_still_holds(harness, monkeypatch):
    """Calls in flight write audit rows while a snapshot is stored; a busy
    database must cost a progress update, not the review."""
    import sqlite3
    from balm.lanes.swarm.engine import store
    real = store.update_payload
    seen = {"n": 0, "skipped": 0}

    def sometimes_busy(user_id, run_id, payload, **kw):
        seen["n"] += 1
        if payload.get("synthesis") is None and seen["n"] % 3 == 0:  # every third live snapshot
            seen["skipped"] += 1
            raise sqlite3.OperationalError("database is locked")
        return real(user_id, run_id, payload, **kw)

    monkeypatch.setattr(store, "update_payload", sometimes_busy)
    ac = harness.login()
    run_id, d = run_full(ac, harness.fake_ai)
    assert d["status"] == "held" and d["synthesis"]["text"].startswith("Not resolved")
    assert seen["skipped"] >= 5 and len(d["claims"]) == 10, "the final payload is whole"
    assert [r["status"] for r in d["rounds"]] == ["done"] * 4
