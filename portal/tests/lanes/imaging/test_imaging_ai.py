"""AI read + concordance: consent gate, FakeAI scripting, degraded paths.

The read itself (what is looked at, the frozen verdict, the reconciliation, job
behaviour) is covered in test_imaging_threaded.py; this file keeps the
route-level behaviour."""
from __future__ import annotations

import json

import pytest

import imaging_synthetic as synth
from balm.core import audit as audit_mod
from balm.core import ai as ai_mod
from imaging_conftest import first_study, upload_files, wait_job

# One CT series, the threaded read (ERRATA E19): the marker search, one look, the
# verdict from the pictures alone, then the reconciliation with the record.
MARKER = json.dumps({"marker_pictures": [2], "where_in_picture": "at the edge"})
LOOK = "Synthetic 9 mm nodule under the marker, sharp margins."
VERDICT = json.dumps({
    "abnormal": "yes", "where": "right upper lobe, under the marker",
    "features_sure": [{"feature": "Synthetic 9 mm nodule, sharp margins", "series": 1, "pictures": [2]},
                      {"feature": "Synthetic enlarged node next to it", "series": 1, "pictures": [1]}],
    "most_likely": "a synthetic benign nodule", "alternatives": ["a synthetic scar", "a synthetic cyst"],
    "could_not_determine": ["whether it has grown"]})
RECONCILE = json.dumps({"fits": [], "conflicts": [], "how_soon": "routine, weeks to months",
                        "why_that_soon": "Nothing in the record makes it urgent."})


@pytest.fixture(autouse=True)
def one_read(request):
    """These tests are about the routes: one read per draft (the install's
    imaging_picture_reads setting) keeps their scripts short. Drafts built from
    three reads are covered in test_imaging_threaded.py."""
    if "harness" not in request.fixturenames:
        yield
        return
    request.getfixturevalue("harness")
    from balm.core import jobs as jobs_mod
    settings = jobs_mod._APP.state.settings
    before = settings.imaging_picture_reads
    object.__setattr__(settings, "imaging_picture_reads", 1)      # Settings is frozen
    yield
    object.__setattr__(settings, "imaging_picture_reads", before)


def _script_read(harness, verdict=VERDICT):
    for text in (MARKER, LOOK, verdict, RECONCILE):
        harness.fake_ai.add_script(text)


def _read(ac, study_id):
    r = ac.post(f"/api/imaging/studies/{study_id}/ai-read")
    assert r.status_code == 200, r.text
    return wait_job(ac, r.json()["data"]["job_id"])


# ------------------------------------------------------------------ consent
def test_ai_read_requires_ai_processing_consent(harness, ct_study, ac):
    limited = harness.login("member", consents=("store",))
    r = limited.post(f"/api/imaging/studies/{ct_study['id']}/ai-read")
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    assert r.json()["error"]["message"] == "ai_processing"
    # and the vision model was never called
    assert not [c for c in harness.fake_ai.calls if c["method"] == "vision"]


def test_concordance_requires_ai_processing_consent(harness, ct_study, ac):
    limited = harness.login("member", consents=("store",))
    r = limited.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                     json={"report_text": "Synthetic report with findings."})
    assert r.status_code == 409
    assert r.json()["error"]["message"] == "ai_processing"


def test_ai_read_unknown_study_404_even_without_consent(harness, ct_study):
    limited = harness.login("member", consents=("store",))
    r = limited.post("/api/imaging/studies/st_missing/ai-read")
    assert r.status_code == 409  # consent checked first per contract


# ------------------------------------------------------------------ AI read
def test_ai_read_draft_flow_with_fake_vision(harness, ac, ct_study):
    _script_read(harness)
    job = _read(ac, ct_study["id"])
    assert job["status"] == "done", job.get("error")
    assert job["result"]["findings"] == 2
    assert job["stage"] == "done"
    detail = ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]
    draft = detail["ai_drafts"][0]
    assert draft["draft"]["label"] == "aiDraft"
    assert draft["draft"]["note"].startswith("AI draft")
    assert draft["draft"]["version"] == 3 and draft["draft"]["pictures_only"]["frozen"]["before_record"] is True
    f0, f1 = draft["draft"]["findings"]
    assert f0["finding"] == "Synthetic 9 mm nodule, sharp margins" and f0["slices"] == [2]
    assert "confidence" not in f0 and "basis" not in f0, "no percentages are asked for or stored"
    assert f0["frame_ref"]["instance"] == ct_study["series"][0]["instances"][1]["id"]  # frame reference kept
    assert draft["draft"]["reconciliation"]["how_soon"] == "routine, weeks to months"
    # the consented AI calls went through the fake: the marker search, then one conversation
    vis = [c for c in harness.fake_ai.calls if c["method"] == "vision"]
    assert [c["purpose"] for c in vis] == ["imaging_read_locate", "imaging_read_look", "imaging_read_verdict",
                                           "imaging_read_record"]
    assert [c["png_len"] for c in vis] == [3, 3, 0, 0]  # FakeAI records len(png): the pictures of that turn
    assert all(c["max_tokens"] == ai_mod.MAX_OUTPUT_TOKENS for c in vis)  # ERRATA E17: no smaller limit
    assert draft["model"] == ai_mod.MODELS["vision"]


def test_ai_read_multiframe_series_sends_every_frame(harness, ac, us_study):
    for text in (LOOK, VERDICT, RECONCILE):     # an ultrasound loop: no skin marker to look for
        harness.fake_ai.add_script(text)
    job = _read(ac, us_study["id"])
    assert job["status"] == "done"
    assert job["result"]["pictures_read"] == job["result"]["pictures_total"] == 5
    assert [c["png_len"] for c in harness.fake_ai.calls if c["method"] == "vision"] == [5, 0, 0]


def test_ai_read_malformed_reply_degrades_to_labelled_status(harness, ac, ct_study):
    for text in (MARKER, LOOK, "I am unable to view images.", "I am unable to view images."):  # not JSON
        harness.fake_ai.add_script(text)
    job = _read(ac, ct_study["id"])
    assert job["status"] == "done"
    detail = ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]
    draft = detail["ai_drafts"][0]
    assert draft["status"] == "draft"
    assert draft["draft"]["status"] == "empty"
    assert draft["draft"]["findings"] == []
    verdict = draft["draft"]["pictures_only"]
    assert verdict["status"] == "failed" and "not in a form BALM could read" in verdict["reason"]
    # there was no verdict from the pictures, so the record was not brought in
    assert [c["purpose"] for c in harness.fake_ai.calls if c["method"] == "vision"] == [
        "imaging_read_locate", "imaging_read_look", "imaging_read_verdict", "imaging_read_verdict"]


def test_ai_read_gate_down_fails_visibly(harness, ac, ct_study):
    for _ in range(4):      # the gate stays down for every call the read tries
        harness.fake_ai.add_script("fake gate down", fail=True)
    job = _read(ac, ct_study["id"])
    assert job["status"] == "failed"
    assert "AIUnavailable" in (job["error"] or "")
    # no draft was persisted for the failed run
    detail = ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]
    assert detail["ai_drafts"] == []


def test_draft_reviewed_clears_pending_count(harness, ac, ct_study):
    _script_read(harness)
    job = _read(ac, ct_study["id"])
    draft_id = job["result"]["draft_id"]
    s = ac.get("/api/imaging/summary").json()["data"]
    rows = {x["label"]: x["value"] for x in s["rows"]}
    assert rows["Pending AI drafts"] == "1"
    assert s["badge"]["tone"] == "hold"
    r = ac.post(f"/api/imaging/drafts/{draft_id}/reviewed")
    assert r.status_code == 200
    s2 = ac.get("/api/imaging/summary").json()["data"]
    rows2 = {x["label"]: x["value"] for x in s2["rows"]}
    assert rows2["Pending AI drafts"] == "0"
    assert "badge" not in s2


def test_draft_review_owner_only(harness, ac, ct_study):
    _script_read(harness)
    job = _read(ac, ct_study["id"])
    draft_id = job["result"]["draft_id"]
    other = harness.login("member")
    assert other.post(f"/api/imaging/drafts/{draft_id}/reviewed").status_code == 404


def test_ai_read_audits_and_timelines(harness, ac, ct_study):
    from balm.core import timeline as timeline_mod
    _script_read(harness)
    _read(ac, ct_study["id"])
    evs = audit_mod.for_subject(ac.user["id"], limit=100)
    assert any(e["action"] == "imaging.ai_read" for e in evs)
    tl = timeline_mod.list(ac.user["id"], cards=["imaging"], limit=50)
    assert any(e["kind"] == "ai_draft" for e in tl)


# ------------------------------------------------------------------ concordance
GOOD_CONCORD = json.dumps({
    "agreements": [{"item": "right upper lobe nodule",
                    "report_quote": "9 mm nodule right upper lobe",
                    "draft_quote": "Synthetic 9 mm nodule"}],
    "disagreements": [{"item": "margin description",
                       "report_quote": "smooth margins",
                       "draft_quote": "sharp margins",
                       "note": "wording differs"}],
    "missed": [{"item": "follow-up recommendation",
                "report_quote": "re-image in 12 months"}],
})


def test_concordance_flow_cites_both_texts(harness, ac, ct_study):
    _script_read(harness)
    _read(ac, ct_study["id"])
    harness.fake_ai.add_script(GOOD_CONCORD)
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                json={"report_text":
                      "Synthetic report: 9 mm nodule right upper lobe with smooth "
                      "margins. Re-image in 12 months."})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["status"] == "ok"
    assert len(data["agreements"]) == 1
    assert len(data["disagreements"]) == 1
    assert len(data["missed"]) == 1
    a = data["agreements"][0]
    assert "report_quote" in a and "draft_quote" in a  # cites BOTH texts
    chats = [c for c in harness.fake_ai.calls if c["method"] == "chat"]
    assert len(chats) == 1
    assert chats[0]["role"] == "reason"
    assert chats[0]["purpose"] == "imaging_concordance"
    assert chats[0]["max_tokens"] == ai_mod.MAX_OUTPUT_TOKENS  # ERRATA E17: was 4,000
    prompt = chats[0]["messages"][1]["content"]
    assert "9 mm nodule" in prompt and "right upper lobe" in prompt


def test_concordance_stored_on_study(harness, ac, ct_study):
    _script_read(harness)
    _read(ac, ct_study["id"])
    harness.fake_ai.add_script(GOOD_CONCORD)
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                json={"report_text": "Synthetic report: " + "finding. " * 5})
    assert r.status_code == 200
    detail = ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]
    assert len(detail["concordances"]) == 1
    assert detail["concordances"][0]["result"]["status"] == "ok"


def _export(harness, ac):
    from balm.core.web import RequestContext
    from balm.lanes.imaging import LANE
    rc = RequestContext(None, settings=harness.settings, app=harness.app,
                        user=type("U", (), {"id": ac.user["id"], "email": "",
                                            "display_name": "", "role": "member"})())
    return LANE, {path: json.loads(data) for path, data in LANE.export(rc).items()}


LONG_REPORT = ("Synthetic radiology report. Findings: " + "The synthetic lung fields are clear. " * 30
               + "Impression: a 9 mm synthetic nodule in the right upper lobe, unchanged. END-OF-REPORT")


def test_the_whole_pasted_report_is_kept_sealed_and_lists_carry_its_opening(harness, ac, ct_study):
    from balm.core import crypto, db
    from balm.lanes.imaging.engine import store
    assert len(LONG_REPORT) > 1000
    sid = ct_study["id"]
    _script_read(harness)
    _read(ac, sid)
    harness.fake_ai.add_script(GOOD_CONCORD)
    r = ac.post(f"/api/imaging/studies/{sid}/concordance", json={"report_text": "  " + LONG_REPORT + "\n"})
    assert r.status_code == 200, r.text
    reply = r.json()["data"]
    # the reply and the study's own lists carry the first 300 characters only
    assert reply["report_excerpt"] == LONG_REPORT[:300] and "report_text" not in reply
    listed = ac.get(f"/api/imaging/studies/{sid}").json()["data"]["concordances"][0]["result"]
    assert listed["report_excerpt"] == LONG_REPORT[:300] and "report_text" not in listed
    assert "END-OF-REPORT" not in json.dumps(listed)
    # stored whole, inside the sealed result: nothing of it is in the row as written
    row = db.get_db().execute("SELECT * FROM imaging_concordance WHERE id=?", (reply["id"],)).fetchone()
    raw = bytes(row["result_enc"]) if not isinstance(row["result_enc"], str) else row["result_enc"].encode()
    assert b"END-OF-REPORT" not in raw and b"Synthetic radiology report" not in raw
    key = crypto.keyring.for_user(ac.user["id"])
    whole = store.study_detail(ac.user["id"], key, sid, whole_reports=True)["concordances"][0]["result"]
    assert whole["report_text"] == LONG_REPORT and whole["report_excerpt"] == LONG_REPORT[:300]
    assert "report_text" not in store.study_detail(ac.user["id"], key, sid)["concordances"][0]["result"]


def test_the_export_hook_hands_the_whole_report_to_the_cards_that_read_it(harness, ac, ct_study):
    from balm.lanes.swarm.engine import sources as swarm_sources
    sid = ct_study["id"]
    _script_read(harness)
    _read(ac, sid)
    harness.fake_ai.add_script(GOOD_CONCORD)
    cid = ac.post(f"/api/imaging/studies/{sid}/concordance",
                  json={"report_text": LONG_REPORT}).json()["data"]["id"]
    lane, files = _export(harness, ac)
    own, = [c for c in files[f"imaging/{sid}/study.json"]["concordances"] if c["id"] == cid]
    assert own == files[f"imaging/{sid}/concordance-{cid}.json"]
    assert own["report_text"] == LONG_REPORT
    assert own["result"]["report_excerpt"] == LONG_REPORT[:300] and "report_text" not in own["result"]
    assert own["result"]["status"] == "ok" and len(own["result"]["agreements"]) == 1
    # a card that reads lane exports (the Swarm's content source) finds the text on the check's own row
    source = swarm_sources.LaneContentSource([lane], lambda lane_id: _export_context(harness, ac),
                                             swarm_sources.ContentLimits(field=120_000, item=160_000,
                                                                         items=400, block=240_000))
    record = swarm_sources.RecordSummary(id="1", card="imaging", kind="study", title="CT study uploaded",
                                         occurred_at="2026-03-01", ref_type="study", ref_id=sid)
    block = source.blocks([record])["1"]
    assert block.count("END-OF-REPORT") == 1, "in study.json and in its own file: listed once"
    assert "report_text: Synthetic radiology report." in block


def _export_context(harness, ac):
    from balm.core.web import RequestContext
    return RequestContext(None, settings=harness.settings, app=harness.app,
                          user=type("U", (), {"id": ac.user["id"], "email": "",
                                              "display_name": "", "role": "member"})())


def test_a_check_stored_with_the_opening_only_still_reads_and_exports_as_before(harness, ac, ct_study):
    from balm.core import crypto
    from balm.lanes.imaging.engine import store
    sid = ct_study["id"]
    key = crypto.keyring.for_user(ac.user["id"])
    old_result = {"status": "ok", "agreements": [], "disagreements": [], "missed": [], "draft_id": "ad_old",
                  "report_excerpt": "Synthetic report: only the first part was kept"}
    cid = store.save_concordance(ac.user["id"], key, sid, dict(old_result), "synthetic")["id"]
    for whole in (False, True):
        got, = store.study_detail(ac.user["id"], key, sid, whole_reports=whole)["concordances"]
        assert got["result"] == old_result
    assert ac.get(f"/api/imaging/studies/{sid}").json()["data"]["concordances"][0]["result"] == old_result
    _lane, files = _export(harness, ac)
    assert files[f"imaging/{sid}/concordance-{cid}.json"] == {
        "id": cid, "model": "synthetic", "created": files[f"imaging/{sid}/concordance-{cid}.json"]["created"],
        "result": old_result}
    assert files[f"imaging/{sid}/study.json"]["concordances"][0]["result"] == old_result
    assert store.report_fields("  short report text ") == {"report_excerpt": "short report text",
                                                           "report_text": "short report text"}


def test_concordance_without_draft_is_bad_request(harness, ac, ct_study):
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                json={"report_text": "Synthetic report with findings."})
    assert r.status_code == 400
    assert "draft" in r.json()["error"]["message"]


def test_concordance_short_report_rejected(harness, ac, ct_study):
    _script_read(harness)
    _read(ac, ct_study["id"])
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                json={"report_text": "too short"})
    assert r.status_code == 400


def test_concordance_gate_down_is_503(harness, ac, ct_study):
    _script_read(harness)
    _read(ac, ct_study["id"])
    harness.fake_ai.fail_next = True
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                json={"report_text": "Synthetic report with several findings."})
    assert r.status_code == 503
    assert r.json()["error"]["code"] == "ai_unavailable"


@pytest.mark.parametrize("kind,code,words", [
    ("timeout", "ai_timeout", "too long"), ("truncated", "ai_truncated", "cut off")])
def test_concordance_slow_or_cut_off_model_says_so_not_unreachable(harness, ac, ct_study, kind, code, words):
    """ERRATA E17: the report check used to blame reachability for a timeout."""
    _script_read(harness)
    _read(ac, ct_study["id"])
    harness.fake_ai.add_script("synthetic slow reasoning model", fail=kind)
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                json={"report_text": "Synthetic report with several findings."})
    assert r.status_code == 503
    error = r.json()["error"]
    assert error["code"] == code and words in error["message"]
    assert "reachable" not in error["message"] and "synthetic" not in error["message"]


def test_concordance_malformed_json_labelled(harness, ac, ct_study):
    _script_read(harness)
    _read(ac, ct_study["id"])
    harness.fake_ai.add_script("REFUSED: not JSON")
    r = ac.post(f"/api/imaging/studies/{ct_study['id']}/concordance",
                json={"report_text": "Synthetic report with several findings."})
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["status"] == "parse_error"
    assert data["agreements"] == []


# ------------------------------------------------------------------ parsers
def test_parse_read_ignores_a_confidence_the_model_volunteers():
    from balm.lanes.imaging.engine.airead import parse_read
    out = parse_read('{"findings":[{"finding":"x","confidence":82,"slices":[1]}]}')
    assert out["status"] == "ok"
    assert out["findings"] == [{"region": "unspecified", "finding": "x", "slices": [1]}]


def test_parse_findings_tolerates_fences_and_prose():
    from balm.lanes.imaging.engine.airead import parse_findings
    out = parse_findings('Sure! ```json\n{"findings":[{"finding":"y"}]}\n```')
    assert out["status"] == "ok" and out["findings"][0]["finding"] == "y"


def test_parse_concordance_requires_some_content():
    from balm.lanes.imaging.engine.airead import parse_concordance
    out = parse_concordance('{"agreements":[],"disagreements":[],"missed":[]}')
    assert out["status"] == "parse_error"
