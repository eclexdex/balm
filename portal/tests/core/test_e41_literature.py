"""ERRATA E41, literature group: the Literature team defects the bug hunt of
24 November 2026 found, as tests. Each test here failed on a2a8009.

All questions, papers, identifiers and model replies are synthetic. No network
calls: the harness's fake model and fake literature service only.
"""
from __future__ import annotations

import copy
import json
import threading
import time
from pathlib import Path

import pytest

from balm.core import audit, consent, db, jobs
from balm.core.lit_team import PREFIX
from balm.lanes.litteam import engine, store
from balm.lanes.litteam.privacy import redact_query
from balm.testing import FakeAI, FakeLit, LitHit, make_harness

QUESTION = "Does metformin lower the risk of heart disease in people with diabetes?"
SAVED = "SYNTHETIC saved question {n} about metformin"


def seven(claim="Metformin users in a made-up cohort had fewer heart attacks [E1].", cites=("E1",)):
    """Seven accepted turns, both checkers letting the summary stand."""
    turn = {"message": claim, "citations": list(cites)}
    out = [copy.deepcopy(turn) for _ in range(7)]
    for i in (4, 5):
        out[i].update(approve=True, challenge="Could chance explain the made-up result?", issues=[])
    out[4]["attempted_refutation"] = True
    out[5]["grade"] = "moderate"
    return out


def readable(n, **kw):
    return LitHit(pmid=f"9000000{n}", title=kw.get("title", f"Synthetic readable paper {n}"),
                  journal=kw.get("journal", "Journal of Synthetic Tests"), year=2020 + n,
                  snippet=kw.get("snippet", f"Synthetic passage {n}: a made-up cohort of 40 people."), score=0.9)


def title_only(n):
    title = f"Synthetic title only paper {n}"
    return LitHit(pmid=f"9100000{n}", title=title, journal="Journal of Synthetic Tests", year=2020 + n,
                  snippet=title, score=0.8)


@pytest.fixture
def harness():
    h = make_harness(lanes=[])
    yield h
    h.close()


def wait(c, rid, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        r = c.get(f"{PREFIX}/{rid}")
        assert r.status_code == 200, r.text
        value = r.json()["data"]
        if value["status"] not in store.ACTIVE:
            return value
        time.sleep(0.015)
    pytest.fail("team job did not finish")


def wait_job(job_id, uid, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        job = jobs.get(job_id, uid)
        if job.status in ("done", "failed"):
            return job
        time.sleep(0.015)
    pytest.fail("job did not finish")


def events(action, target_id=None):
    rows = db.get_db().execute("SELECT * FROM audit_log WHERE action=? ORDER BY seq", (action,)).fetchall()
    return [r for r in rows if target_id is None or r["target_id"] == target_id]


def stored(rid):
    return db.get_db().execute("SELECT COUNT(*) AS n FROM litteam_runs WHERE id=?", (rid,)).fetchone()["n"]


# ---------------------------------------------------------------------------
# 1. litteam-reviews-undeletable-list-capped. A review keeps the question
# exactly as typed, and there was no way to delete one (DELETE answered 405).
# The list held the newest 20 only, so older reviews could not be found.
# ---------------------------------------------------------------------------
def test_a_review_can_be_deleted_with_every_consent_off_and_is_gone_everywhere(harness):
    c = harness.login()
    for reply in seven():
        harness.fake_ai.add_script(json.dumps(reply))
    rid = c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"]
    assert wait(c, rid)["status"] == "complete"
    kept = c.post(PREFIX, json={"question": SAVED.format(n=1), "draft_only": True}).json()["data"]["id"]
    uid = c.user["id"]
    for scope in ("store", "literature", "ai_processing"):   # deleting needs no consent (ERRATA E29)
        consent.set_consent(uid, scope, False, actor_id=uid)
    assert c.delete(f"{PREFIX}/{rid}", headers={"X-BALM-CSRF": ""}).status_code == 403
    other = harness.login()
    assert other.delete(f"{PREFIX}/{rid}").status_code == 404, "another account's review is not found"
    gone = c.delete(f"{PREFIX}/{rid}")
    assert gone.status_code == 200, gone.text
    assert gone.json()["data"] == {"deleted": rid}
    assert stored(rid) == 0
    assert c.get(f"{PREFIX}/{rid}").status_code == 404
    assert c.get(f"{PREFIX}/{rid}/cite/E1").status_code == 404
    assert [r["id"] for r in c.get(PREFIX).json()["data"]["runs"]] == [kept]
    assert c.delete(f"{PREFIX}/{rid}").status_code == 404, "deleting twice finds nothing"
    row = events("lit.team_delete", rid)
    assert len(row) == 1 and row[0]["target_type"] == "litteam" and row[0]["actor_id"] == uid
    assert row[0]["meta_json"] in (None, "{}", "null")
    assert audit.verify_chain().ok


def test_a_review_still_waiting_is_deleted_and_its_job_does_nothing(harness):
    c = harness.login()
    jobs.stop()
    try:
        created = c.post(PREFIX, json={"question": QUESTION}).json()["data"]
        rid, job_id = created["id"], created["job_id"]
        assert c.delete(f"{PREFIX}/{rid}").status_code == 200
        assert c.get(PREFIX).json()["data"]["active"] is None, "the place is free again"
    finally:
        jobs.start(harness.app)
    job = wait_job(job_id, c.user["id"])
    assert job.status == "done" and job.result == {"run_id": rid, "status": "deleted"}
    assert not harness.fake_ai.calls and not harness.fake_lit.calls
    assert stored(rid) == 0 and events("lit.team_answer", rid) == []
    for reply in seven():
        harness.fake_ai.add_script(json.dumps(reply))
    assert c.post(PREFIX, json={"question": QUESTION}).status_code == 202


def test_a_review_deleted_while_a_member_answers_takes_no_further_turn_and_stays_gone(harness, monkeypatch):
    c = harness.login()
    for reply in seven():
        harness.fake_ai.add_script(json.dumps(reply))
    original = harness.fake_ai.chat
    in_flight, deleted = threading.Event(), threading.Event()

    def chat(*a, **kw):
        if len(harness.fake_ai.calls) == 1:   # the second member's call: the owner deletes the review now
            in_flight.set()
            assert deleted.wait(5)
        return original(*a, **kw)
    monkeypatch.setattr(harness.fake_ai, "chat", chat)
    created = c.post(PREFIX, json={"question": QUESTION}).json()["data"]
    rid = created["id"]
    assert in_flight.wait(5)
    try:
        assert c.delete(f"{PREFIX}/{rid}").status_code == 200
    finally:
        deleted.set()
    job = wait_job(created["job_id"], c.user["id"])
    time.sleep(0.1)
    assert job.status == "done" and job.result == {"run_id": rid, "status": "deleted"}
    assert len(harness.fake_ai.calls) == 2, "the reply in flight is dropped and no later member is asked"
    assert stored(rid) == 0 and events("lit.team_answer", rid) == []
    assert len(events("lit.team_delete", rid)) == 1


def test_every_earlier_review_can_be_reached_page_by_page(harness):
    c = harness.login()
    ids = [c.post(PREFIX, json={"question": SAVED.format(n=n), "draft_only": True}).json()["data"]["id"]
           for n in range(23)]
    first = c.get(PREFIX).json()["data"]
    assert [r["id"] for r in first["runs"]] == ids[::-1][:20] and first["more"] is True
    assert first["active"] is None
    older = c.get(PREFIX, params={"before": first["runs"][-1]["id"]}).json()["data"]
    assert [r["id"] for r in older["runs"]] == [ids[2], ids[1], ids[0]] and older["more"] is False
    assert [r["question"] for r in older["runs"]] == [SAVED.format(n=n) for n in (2, 1, 0)]
    assert c.get(PREFIX, params={"before": ids[1]}).json()["data"]["runs"][0]["id"] == ids[0]
    for bad in ("x", "../" + ids[0], ids[0] + "0", ids[0].upper()):
        assert c.get(PREFIX, params={"before": bad}).status_code == 400, bad
    assert c.get(PREFIX, params={"before": "lt_" + "0" * 24}).status_code == 404
    assert harness.login().get(PREFIX, params={"before": ids[5]}).status_code == 404, "another account's id"
    # a person with fewer than a page of reviews is told there are no more
    few = harness.login()
    few.post(PREFIX, json={"question": SAVED.format(n=99), "draft_only": True})
    assert few.get(PREFIX).json()["data"]["more"] is False


# ---------------------------------------------------------------------------
# 2. litteam-passage-html-unescaped. The literature service sends passages
# with HTML in them; the Library cleans them (lit.plain_text), the Literature
# team stored them raw, sent them raw to the model and showed them raw.
# ---------------------------------------------------------------------------
RAW = ("<h4>Background</h4>Metformin users had fewer heart attacks&nbsp;in a made-up cohort."
       "<h4>Results</h4>The difference was small, p&lt;0.05.")
CLEAN = "Background: Metformin users had fewer heart attacks in a made-up cohort. Results: The difference was small, p<0.05."


def test_passages_titles_and_journals_reach_the_team_and_the_page_as_plain_text(harness):
    harness.fake_lit.hits = [readable(1, title="<i>Synthetic</i> cohort of metformin users &amp; controls",
                                      journal="Diabetes &amp; Synthetic Medicine", snippet=RAW)]
    for reply in seven():
        harness.fake_ai.add_script(json.dumps(reply))
    c = harness.login()
    run = wait(c, c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"])
    paper = run["evidence"][0]
    assert paper["snippet"] == CLEAN and paper["scope"] == "retrieved_excerpt"
    assert paper["title"] == "Synthetic cohort of metformin users & controls"
    assert paper["journal"] == "Diabetes & Synthetic Medicine"
    for call in harness.fake_ai.calls:
        shown = json.loads(call["messages"][1]["content"])["evidence"][0]
        assert shown["excerpt"] == CLEAN and shown["title"] == paper["title"]
        assert "<h4>" not in call["messages"][1]["content"] and "&nbsp;" not in call["messages"][1]["content"]


def test_a_passage_that_is_only_the_title_in_markup_is_still_a_bare_title():
    found = engine.evidence_from_hits([
        dict(doc_id="synthetic:1", title="Synthetic title one", snippet="<h4>Synthetic title one</h4>"),
        dict(doc_id="synthetic:2", title="<b>Synthetic</b> title two", snippet="A made-up result, p&lt;0.05 and n&gt;10."),
        dict(doc_id="synthetic:3", title="Synthetic title three", snippet="<br/>"),   # nothing to read at all
    ])
    assert [(e["id"], e["doc_id"], e["scope"]) for e in found] == [
        ("E1", "synthetic:2", "retrieved_excerpt"), ("E2", "synthetic:1", "title_only")]
    assert found[0]["title"] == "Synthetic title two"
    assert found[0]["snippet"] == "A made-up result, p<0.05 and n>10."


# ---------------------------------------------------------------------------
# 3. litteam-titles-only-graded-answer. Every paper came back as a bare title
# and the review still ran to an agreed, graded answer; with one readable
# paper, a claim cited only to a title-only paper was accepted.
# ---------------------------------------------------------------------------
def test_a_review_whose_papers_all_came_back_as_titles_only_stops_before_any_model_call(harness):
    harness.fake_lit.hits = [title_only(n) for n in (1, 2, 3)]
    for reply in seven():
        harness.fake_ai.add_script(json.dumps(reply))
    c = harness.login()
    run = wait(c, c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"])
    assert run["status"] == "draft" and run["reason"] == "no_evidence" and run["final"] is None
    assert run["consensus"] is False and not harness.fake_ai.calls
    assert [e["scope"] for e in run["evidence"]] == ["title_only"] * 3, "what came back is still listed"
    assert run["reason_message"] == engine.REASONS["no_evidence"]


EVIDENCE = [{"id": "E1", "scope": "retrieved_excerpt"}, {"id": "E2", "scope": "title_only"}]


def member(index=0):
    return engine.select_team(redact_query(QUESTION))[index]


@pytest.mark.parametrize("index", [0, 1, 2, 3, 6])
@pytest.mark.parametrize("message,cites", [
    ("Metformin halved deaths from heart disease [E2].", ["E2"]),
    ("Metformin halved deaths from heart disease [E2].", ["E1", "E2"]),   # listed, but the text names only E2
    ("Paper E2 says metformin halved deaths.", ["E2"]),
])
def test_a_statement_that_names_only_title_only_papers_is_refused(index, message, cites):
    with pytest.raises(engine.TeamFailure) as caught:
        engine.parse_message(json.dumps({"message": message, "citations": cites}), member(index), EVIDENCE)
    assert caught.value.reason == "invalid_agent_output" and caught.value.hint == engine.TITLE_ONLY


def test_a_statement_that_names_a_read_paper_stands_and_the_checkers_may_point_at_a_title():
    ok = engine.parse_message(json.dumps({
        "message": "A made-up cohort of 40 people had fewer heart attacks [E1]; the other paper came back as a "
                   "title only [E2].", "citations": ["E1"]}), member(0), EVIDENCE)
    assert ok["citations"] == ["E1", "E2"]
    critic = engine.parse_message(json.dumps({
        "message": "The draft overstates what was read.", "citations": ["E2"], "approve": True,
        "attempted_refutation": True, "challenge": "Nothing is known about what [E2] found.",
        "issues": [{"message": "Only the title of [E2] came back.", "citations": ["E2"]}]}), member(4), EVIDENCE)
    assert critic["dissent"][0]["citations"] == ["E2"]
    # evidence of an older shape (no scope) reads as before
    plain = engine.parse_message(json.dumps({"message": "A made-up result [E2].", "citations": ["E2"]}),
                                 member(0), [{"id": "E1"}, {"id": "E2"}])
    assert plain["citations"] == ["E2"]


def test_a_summary_resting_only_on_a_title_only_paper_is_asked_again_and_never_stands():
    lit = FakeLit()
    lit.hits = [readable(1), title_only(2)]
    ai = FakeAI()
    for reply in seven("Metformin halved deaths from heart disease [E2].", cites=("E2",)):
        ai.add_script(json.dumps(reply))
    with pytest.raises(engine.TeamFailure) as caught:
        engine.TeamRunner(ai=ai, lit=lit).run("u_synthetic", redact_query(QUESTION), {})
    assert caught.value.reason == "invalid_agent_output"
    # the first reader is asked again with the rule named, then lost; the second one ends the review
    assert [c["purpose"] for c in ai.calls] == ["lit.team_specialist_a"] * 2 + ["lit.team_specialist_b"] * 2
    assert engine.TITLE_ONLY in ai.calls[1]["messages"][0]["content"]


def test_a_review_with_a_title_only_paper_beside_a_read_one_still_finishes():
    lit = FakeLit()
    lit.hits = [readable(1), title_only(2)]
    ai = FakeAI()
    for reply in seven("A made-up cohort had fewer heart attacks [E1]; nothing is known of [E2].", ("E1",)):
        ai.add_script(json.dumps(reply))
    result = engine.TeamRunner(ai=ai, lit=lit).run("u_synthetic", redact_query(QUESTION), {})
    assert result["status"] == "complete" and len(ai.calls) == 7
    assert [(e["id"], e["scope"]) for e in result["final"]["citations"]] == [
        ("E1", "retrieved_excerpt"), ("E2", "title_only")]


# ---------------------------------------------------------------------------
# 4. litteam-reply-after-consent-off-stored. A consent switched off while a
# model call ran stopped the review, but the reply that came back after the
# withdrawal was stored all the same (a cancel drops it).
# ---------------------------------------------------------------------------
def test_a_reply_that_arrives_after_a_consent_is_switched_off_is_not_kept(harness):
    c = harness.login()
    uid = c.user["id"]
    replies = seven()
    replies[2]["message"] = "SYNTHETIC-LATE-REPLY the methods were made up [E1]."
    for reply in replies:
        harness.fake_ai.add_script(json.dumps(reply))
    plain, seen = harness.fake_ai.chat, {"n": 0}

    def chat(messages, **kw):
        seen["n"] += 1
        if seen["n"] == 3:   # the methods reviewer's call is in flight when the consent goes
            consent.set_consent(uid, "ai_processing", False, actor_id=uid)
        return plain(messages, **kw)
    harness.fake_ai.chat = chat
    rid = c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"]
    run = wait(c, rid)
    assert run["status"] == "draft" and run["reason"] == "consent_revoked" and run["final"] is None
    assert [m["id"] for m in run["transcript"]] == ["specialist_a", "specialist_b"]
    assert [a["status"] for a in run["roster"]][:4] == ["done", "done", "failed", "waiting"]
    assert "SYNTHETIC-LATE-REPLY" not in json.dumps(store.get(uid, rid))
    assert len(events("lit.team_answer", rid)) == 1


def test_papers_found_after_the_literature_consent_is_switched_off_are_not_kept(harness):
    c = harness.login()
    uid = c.user["id"]
    plain = harness.fake_lit.search

    def search(*a, **kw):
        consent.set_consent(uid, "literature", False, actor_id=uid)   # switched off while the search runs
        return plain(*a, **kw)
    harness.fake_lit.search = search
    run = wait(c, c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"])
    assert run["reason"] == "consent_revoked" and run["evidence"] == [] and not harness.fake_ai.calls


# ---------------------------------------------------------------------------
# 9. litteam-hormone-abbrev-as-evidence-key. "estradiol (E2)", "estrone (E1)"
# and "APOE E4" were read as papers 2, 1 and 4 (or refused the reply when
# fewer papers came back).
# ---------------------------------------------------------------------------
THREE = [{"id": f"E{n}"} for n in (1, 2, 3)]


@pytest.mark.parametrize("text", [
    "Higher estradiol (E2) levels went with more breast cancer in one made-up cohort [E1].",
    "Estrone (E1) and oestradiol (E2) were both measured in a made-up cohort [E1].",
    "E2 (estradiol) was higher after treatment in a made-up cohort [E1].",
    "Carriers of APOE E4 had more dementia in a made-up cohort [E1].",
    "People with an APOE-E4 allele, and E4 carriers in general, fared worse [E1].",
    "The E4 allele and the E3/E4 genotype were more common in a made-up cohort [E1].",
    "Apolipoprotein E4 homozygotes were rare in a made-up cohort [E1].",
])
def test_a_hormone_or_an_allele_written_as_an_e_number_is_not_read_as_a_paper(text):
    msg = engine.parse_message(json.dumps({"message": text, "citations": ["E1"]}), member(), THREE)
    assert msg["citations"] == ["E1"] and msg["message"] == text
    one = engine.parse_message(json.dumps({"message": text, "citations": ["E1"]}), member(), [{"id": "E1"}])
    assert one["citations"] == ["E1"], "not refused when fewer papers came back"


def test_a_bare_paper_key_is_still_read_as_before():
    msg = engine.parse_message(json.dumps({
        "message": "E3 was available as a title only, and E2 has no outcome data [E1].", "citations": ["E1"]}),
        member(), THREE)
    assert msg["citations"] == ["E1", "E3", "E2"]
    with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
        engine.parse_message(json.dumps({"message": "As E4 shows, it works [E1].", "citations": ["E1"]}),
                             member(), THREE)


def test_the_engine_reads_the_shared_table_of_e_numbers_as_the_page_does():
    table = json.loads((Path(__file__).resolve().parents[1] / "fixtures/e41_not_a_paper.json").read_text("utf-8"))
    allowed = {f"E{n}" for n in range(1, 9)}
    for text, papers in table["cases"]:
        assert engine._keys_named(text, allowed) == papers, text


def test_the_team_is_told_to_write_hormones_and_gene_variants_in_words():
    assert "estradiol, not E2" in engine.SYSTEM and "APOE" in engine.SYSTEM


# ===========================================================================
# Second review of this group (REVIEW-literature.md, 3 December 2026). Each
# test below failed on the branch as first merged (f0116b6).
# ===========================================================================

# ---------------------------------------------------------------------------
# Review 1. Cleaning a passage dropped <sup> and kept its digits, so a number
# changed meaning: "10<sup>5</sup>" reached the team and the page as "105".
# ---------------------------------------------------------------------------
RAISED = ("Viral load stayed &gt;10<sup>5</sup> copies/mL in a made-up cohort; platelets fell below "
          "50 x 10<sup>9</sup>/L (p &lt; 10<sup>-5</sup>).")
RAISED_CLEAN = "Viral load stayed >10^5 copies/mL in a made-up cohort; platelets fell below 50 x 10^9/L (p < 10^-5)."
UNITS = ("Made-up adults with a body mass index over 30 kg/m<sup>2</sup> had a lower HbA<sub>1c</sub> and "
         "breathed out less CO<sub>2</sub>.")
UNITS_CLEAN = "Made-up adults with a body mass index over 30 kg/m^2 had a lower HbA1c and breathed out less CO2."


def test_an_exponent_in_a_passage_reaches_the_team_and_the_page_as_an_exponent(harness):
    harness.fake_lit.hits = [
        readable(1, snippet=RAISED, title="Made-up viral load above 10<sup>5</sup> copies/mL"),
        readable(2, snippet=UNITS)]
    for reply in seven():
        harness.fake_ai.add_script(json.dumps(reply))
    c = harness.login()
    run = wait(c, c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"])
    assert run["status"] == "complete" and len(harness.fake_ai.calls) == 7
    # what the page shows
    assert [e["snippet"] for e in run["evidence"]] == [RAISED_CLEAN, UNITS_CLEAN]
    assert run["evidence"][0]["title"] == "Made-up viral load above 10^5 copies/mL"
    # what every member of the team reads
    for call in harness.fake_ai.calls:
        shown = json.loads(call["messages"][1]["content"])["evidence"]
        assert [e["excerpt"] for e in shown] == [RAISED_CLEAN, UNITS_CLEAN]
        assert shown[0]["title"] == "Made-up viral load above 10^5 copies/mL"
        read = " ".join(e["excerpt"] + " " + e["title"] for e in shown)
        for wrong in ("105", "109", "10-5", "m2", "<sup", "<sub"):
            assert wrong not in read, wrong


# ---------------------------------------------------------------------------
# Review 2. The title-only rule looked at a whole statement, so a sentence
# resting only on a paper nobody read stood in an agreed answer as long as
# another sentence named a paper that was read.
# ---------------------------------------------------------------------------
READ_CLAIM = "A made-up cohort of 40 people had fewer heart attacks [E1]."
UNREAD_CLAIM = "A meta-analysis found that metformin halved deaths from heart disease [E2]."
TWO_SENTENCES = f"{READ_CLAIM} {UNREAD_CLAIM}"
HONEST = "A made-up cohort had fewer heart attacks [E1]; nothing is known of [E2]."


def test_a_sentence_resting_only_on_a_title_only_paper_never_stands_in_an_agreed_answer(harness):
    # the reviewer's case, through the real route: it ended complete, agreed, "moderate"
    harness.fake_lit.hits = [readable(1), title_only(2)]
    for reply in seven(TWO_SENTENCES, ("E1", "E2")):
        harness.fake_ai.add_script(json.dumps(reply))
    c = harness.login()
    run = wait(c, c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"])
    assert [(e["id"], e["scope"]) for e in run["evidence"]] == [("E1", "retrieved_excerpt"), ("E2", "title_only")]
    assert run["status"] == "draft" and run["reason"] == "invalid_agent_output"
    assert run["consensus"] is False and run["final"] is None
    assert "halved deaths" not in json.dumps(run["transcript"]), "the sentence is not kept anywhere"
    assert [call["purpose"] for call in harness.fake_ai.calls] == \
        ["lit.team_specialist_a"] * 2 + ["lit.team_specialist_b"] * 2
    assert engine.TITLE_ONLY in harness.fake_ai.calls[1]["messages"][0]["content"], "asked again with the rule named"


@pytest.mark.parametrize("index", [0, 1, 2, 3, 6])   # the three readers, the draft and the revision
@pytest.mark.parametrize("message", [
    TWO_SENTENCES,
    f"{UNREAD_CLAIM} {READ_CLAIM}",
    f"{READ_CLAIM} Paper E2 found that metformin halved deaths from heart disease.",
    f"{READ_CLAIM} Did metformin halve deaths? One paper says so [E2]! {READ_CLAIM}",
    # the key written after the full stop: the last one stands alone
    "A made-up cohort of 40 people had fewer heart attacks. [E1] Metformin halved deaths from heart disease. [E2]",
])
def test_each_sentence_that_names_papers_must_name_one_that_was_read(index, message):
    with pytest.raises(engine.TeamFailure) as caught:
        engine.parse_message(json.dumps({"message": message, "citations": ["E1", "E2"]}), member(index), EVIDENCE)
    assert caught.value.reason == "invalid_agent_output" and caught.value.hint == engine.TITLE_ONLY


@pytest.mark.parametrize("message", [
    HONEST,
    f"{READ_CLAIM} The evidence is thin. {HONEST}",                      # a sentence that names no paper
    f"{READ_CLAIM} Nothing is known of the second paper, unlike the first [E1, E2].",
    "The paper retrieved as a title only [E2] vs. the made-up cohort [E1] cannot be compared.",   # "vs." ends no sentence
    f"{READ_CLAIM} Higher estradiol (E2) levels were also seen [E1].",   # the hormone, not paper 2
])
def test_a_sentence_that_also_names_a_read_paper_or_names_none_still_stands(message):
    for index in (0, 3, 6):
        msg = engine.parse_message(json.dumps({"message": message, "citations": ["E1"]}), member(index), EVIDENCE)
        assert msg["message"] == message
    # the checkers may still point at a title-only paper in a sentence of its own
    critic = engine.parse_message(json.dumps({
        "message": f"{READ_CLAIM} Nothing is known of what [E2] found.", "citations": ["E1", "E2"], "approve": False,
        "attempted_refutation": True, "challenge": "The draft leans on a paper nobody read [E2].",
        "issues": [{"message": "Only the title of [E2] came back.", "citations": ["E2"]}]}), member(4), EVIDENCE)
    assert critic["dissent"][0]["citations"] == ["E2"]


def test_a_summary_with_such_a_sentence_is_asked_again_and_only_a_clean_one_stands():
    good = seven(HONEST, ("E1",))
    bad = {"message": TWO_SENTENCES, "citations": ["E1", "E2"]}

    def run(replies):
        lit, ai = FakeLit(), FakeAI()
        lit.hits = [readable(1), title_only(2)]
        for reply in replies:
            ai.add_script(json.dumps(reply))
        return ai, lambda: engine.TeamRunner(ai=ai, lit=lit).run("u_synthetic", redact_query(QUESTION), {})

    # the draft, then the revision, each write it once and are asked again
    ai, go = run(good[:3] + [bad, good[3]] + good[4:6] + [bad, good[6]])
    result = go()
    assert result["status"] == "complete" and result["consensus"] is True
    assert [c["purpose"] for c in ai.calls].count("lit.team_draft") == 2
    assert [c["purpose"] for c in ai.calls][-2:] == ["lit.team_revision"] * 2
    assert engine.TITLE_ONLY in ai.calls[4]["messages"][0]["content"]
    assert engine.TITLE_ONLY in ai.calls[-1]["messages"][0]["content"]
    assert result["final"]["text"] == HONEST
    assert "halved deaths" not in json.dumps(result["final"]) + json.dumps(result["transcript"])
    # a revision that writes it twice ends the review with no answer
    ai, go = run(good[:6] + [bad, bad])
    with pytest.raises(engine.TeamFailure) as caught:
        go()
    assert caught.value.reason == "invalid_agent_output" and len(ai.calls) == 8


def test_the_team_is_told_the_rule_beside_a_paper_of_which_only_the_title_came_back():
    lit, ai = FakeLit(), FakeAI()
    lit.hits = [readable(1), title_only(2)]
    for reply in seven(HONEST, ("E1",)):
        ai.add_script(json.dumps(reply))
    engine.TeamRunner(ai=ai, lit=lit).run("u_synthetic", redact_query(QUESTION), {})
    for call in ai.calls:
        note = json.loads(call["messages"][1]["content"])["evidence"][1]["note"]
        assert note.startswith("Only the title was retrieved. Do not state what this paper found.")
        assert "sentence" in note and "alone" in note
