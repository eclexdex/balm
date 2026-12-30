"""LIT-TEAM-A privacy, evidence policy, authenticated replay and outages.

All questions, identifiers, references and model replies below are synthetic.
No network calls; real core middleware, DB encryption, audit chain and workers.
"""
from __future__ import annotations

import copy
import json
import random
import re
import string
import time

import pytest

from balm.core import audit, consent, crypto, db, jobs
from balm.core.ai import AIUnavailable, EgressRefused
from balm.core import lit_team
from balm.core.lit_team import JOB_KIND, PREFIX
from balm.lanes.litteam import engine, store
from balm.lanes.litteam.privacy import CONCEPTS, MAX_QUESTION, redact_query
from balm.testing import FakeAI, FakeLit, make_harness

QUESTION = "What is the evidence for metformin in diabetes?"


def scripted(*, dissent=True, grade="low"):
    ordinary = {"message": "The supplied excerpt describes an association, not a patient-specific conclusion [E1].", "citations": ["E1"]}
    replies = [copy.deepcopy(ordinary) for _ in range(7)]
    for index in (4, 5):
        replies[index].update(approve=not dissent, challenge="Could confounding and indirect outcomes explain the finding?",
                              issues=[{"message": "The excerpt alone does not establish the applicability of the result [E1].", "citations": ["E1"]}] if dissent else [])
    replies[4]["attempted_refutation"] = True
    replies[5]["grade"] = grade
    return replies


def script_ai(ai, **kwargs):
    for obj in scripted(**kwargs):
        ai.add_script(json.dumps(obj))


@pytest.fixture
def harness():
    h = make_harness(lanes=[])
    yield h
    h.close()


def start(h, client=None, **script_kw):
    c = client or h.login()
    script_ai(h.fake_ai, **script_kw)
    response = c.post(PREFIX, json={"question": QUESTION})
    assert response.status_code == 202, response.text
    return c, response.json()["data"]["id"]


def wait(c, rid):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        response = c.get(f"{PREFIX}/{rid}")
        assert response.status_code == 200, response.text
        value = response.json()["data"]
        if value["status"] not in store.ACTIVE:
            return value
        time.sleep(0.015)
    pytest.fail("team job did not finish")


def team_events():
    return db.get_db().execute("SELECT * FROM audit_log WHERE action='lit.team_answer' ORDER BY seq").fetchall()


@pytest.mark.parametrize("identifiers", [
    "Name: Ada Placeholder; DOB: 1954-07-23; MRN: CASE-998877;",
    "Patient: Rowan Metformin; date of birth: 07/23/1954;",
    "email: fake.person@example.test; phone: +1 (212) 555-0199;",
    "Address: 431 Fictional Avenue; SSN: 123-45-6789;",
    "Name：Ａｄａ Ｐｌａｃｅｈｏｌｄｅｒ; DOB：１９５４－０７－２３;",
    "Contact: clinic@example.test; Insurance ID: ZID998877;",
    "Dr Placeholder invented visit on January 23, 1954;",
    "unlabelled-XQPRIVATE-998877 1954.07.23 +1-212-555-0199",
])
def test_redactor_only_canonical_concepts(identifiers):
    safe = redact_query(identifiers + "\n" + QUESTION)
    assert safe.query == "metformin; diabetes mellitus"
    assert safe.domains == ("endocrinology",)
    assert safe.policy == "clinical_concepts_only_v1"


def test_redactor_deterministic_generated_phi_fuzz():
    rng = random.Random(47109)
    allowed = {canonical for _, canonical, _ in CONCEPTS}
    for _ in range(2000):
        marker = "XQPRIVATE" + "".join(rng.choices(string.ascii_letters, k=18))
        date = f"{rng.randint(1900, 2099):04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        identifier = "".join(rng.choices(string.digits, k=12))
        prefix = rng.choice([f"Name: {marker}; DOB: {date}; MRN: {identifier};",
                             f"{marker} {date} {identifier} {marker}@example.test",
                             f"Patient：{marker}; date of birth：{date}; contact: {identifier};"])
        question = prefix + "\nMetformin diabetes evidence safety " + rng.choice(["\u200b", "\x00", "", "\u202e"])
        safe = redact_query(question)
        assert safe == redact_query(question)
        assert safe.query == "metformin; diabetes mellitus; safety adverse effects"
        assert marker not in safe.query and date not in safe.query and identifier not in safe.query
        assert set(safe.query.split("; ")) <= allowed
        assert not re.search(r"[@\d]", safe.query)


@pytest.mark.parametrize("question", ["Name: Metformin; MRN: 123456; randomized trial", "Alice Placeholder 01/02/2000", "Randomized trials", "xyz unknowntherapy"])
def test_no_clinical_concepts_means_no_query(question):
    assert redact_query(question).query == ""


@pytest.mark.parametrize("value", [None, 7, "", "  ", "x" * (MAX_QUESTION + 1)])
def test_redactor_rejects_bad_input(value):
    with pytest.raises(ValueError):
        redact_query(value)


@pytest.mark.parametrize("q,roles", [
    ("metformin diabetes", ("endocrinology", "pharmacology")),
    ("BRCA cancer", ("oncology", "genomics")),
    ("MRI screening", ("imaging", "diagnostic_accuracy")),
    ("vaccination infection", ("infectious_disease", "public_health")),
    ("stroke metformin", ("endocrinology", "neuroscience")),
    ("hypertension statin", ("cardiology", "outcomes")),
])
def test_domain_specialists_and_mandatory_critics(q, roles):
    team = engine.select_team(redact_query(q))
    assert tuple(a.role for a in team[:2]) == roles
    assert len(team) == engine.MAX_TURNS == 7
    assert {a.role for a in team} >= {"methods", "adversarial_refuter", "evidence_grader", "coordinator_revision"}


@pytest.fixture
def evidence():
    return engine.evidence_from_hits(FakeLit().hits)


@pytest.mark.parametrize("docid", [" 123", "123 ", "../123", "http://bad", "Evil/123", "é123", "x" * 97])
def test_invalid_source_identifier_is_not_repaired(docid):
    assert engine.evidence_from_hits([{"pmid": docid, "title": "Test", "snippet": "Excerpt"}]) == []


def test_source_metadata_only_and_dedupe():
    hits = [dict(pmid="12345", title="Fixture trial", snippet="Excerpt", year=2026),
            dict(pmid="12345", title="Duplicate", snippet="Other"),
            dict(doc_id="pubmed:45678", title="Other trial", abstract="Abstract excerpt", year="2020")]
    found = engine.evidence_from_hits(hits)
    assert [x["id"] for x in found] == ["E1", "E2"]
    assert found[1]["doc_id"] == "pubmed:45678" and found[1]["year"] is None
    assert all(x["source"] == "litsearch" for x in found)


@pytest.mark.parametrize("patch", [
    {"citations": []}, {"citations": ["E8"]}, {"citations": ["pmid:99999"]},
    {"message": "An unsupported plain statement.", "citations": ["E8"]},
    {"message": "A citation [99999]"}, {"message": "Invented finding [E8]"},
    {"message": "See https://cloud.example/fiction"}, {"message": "PMID 999999"},
    {"message": "You should take this drug [E1]."}, {"message": "Start your medication [E1]."},
    {"message": "x" * (engine.MESSAGE_CAP + 1)}, {"message": "Too long by far [E1]. " * 110},
    {"message": ""}, {"message": {"text": "not text"}},
])
def test_agent_guard_rejects_unsupported_messages(patch, evidence):
    message = scripted()[0] | patch
    agent = engine.select_team(redact_query(QUESTION))[0]
    with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
        engine.parse_message(json.dumps(message), agent, evidence)


@pytest.mark.parametrize("index,patch", [(4, {"attempted_refutation": False}), (4, {"approve": "true"}),
                                         (4, {"challenge": ""}), (4, {"approve": False, "issues": []}),
                                         (5, {"grade": "high"}), (5, {"issues": [{"message": "Issue", "citations": ["E8"]}]})])
def test_critics_cannot_be_omitted_or_rubber_stamped(index, patch, evidence):
    agent = engine.select_team(redact_query(QUESTION))[index]
    with pytest.raises(engine.TeamFailure):
        engine.parse_message(json.dumps(scripted()[index] | patch), agent, evidence)


@pytest.mark.parametrize("raw", ["not json", "{} trailing prose", "[]", "null", "```json\n{}\n```"])
def test_malformed_model_json_fails_closed(raw, evidence):
    with pytest.raises(engine.TeamFailure):
        engine.parse_message(raw, engine.select_team(redact_query(QUESTION))[0], evidence)


def test_runner_seven_actual_turns_and_preserves_dissent():
    ai, lit = FakeAI(), FakeLit()
    script_ai(ai)
    snapshots = []
    payload = {"transcript": [], "evidence": [], "roster": []}
    result = engine.TeamRunner(ai=ai, lit=lit).run("synthetic", redact_query(QUESTION), payload,
                                                lambda p: snapshots.append(copy.deepcopy(p)))
    assert result["status"] == "no_consensus" and result["final"]["confidence"] == "low"
    assert len(result["final"]["dissent"]) == 2
    assert result["final"]["dissent"][0]["message"] == scripted()[4]["issues"][0]["message"]
    assert len(ai.calls) == 7 and len(lit.calls) == 1
    assert [c["purpose"] for c in ai.calls][-3:] == ["lit.team_refuter", "lit.team_grader", "lit.team_revision"]
    assert any(len(s["transcript"]) == 1 for s in snapshots)
    assert all(len(s["transcript"]) <= 7 for s in snapshots)


def test_runner_consensus_confidence_is_capped():
    ai, lit = FakeAI(), FakeLit()
    script_ai(ai, dissent=False, grade="moderate")
    result = engine.TeamRunner(ai=ai, lit=lit).run("synthetic", redact_query(QUESTION), {})
    assert result["status"] == "complete" and result["consensus"]
    assert result["final"]["confidence"] == "moderate" and result["final"]["dissent"] == []


def test_very_low_grade_prevents_consensus():
    ai = FakeAI()
    script_ai(ai, dissent=False, grade="very_low")
    result = engine.TeamRunner(ai=ai, lit=FakeLit()).run("synthetic", redact_query(QUESTION), {})
    assert result["status"] == "no_consensus" and result["final"]["confidence"] == "low"


def test_auth_csrf_origin_panel_and_replay(harness):
    h = harness
    assert h.client.get(PREFIX + "/panel").status_code == 401
    assert h.client.get(PREFIX + "/lt_" + "0" * 24).status_code == 401
    c = h.login()
    assert c.post(PREFIX, json={"question": QUESTION}, headers={"X-BALM-CSRF": ""}).status_code == 403
    assert c.post(PREFIX, json={"question": QUESTION}, headers={"Origin": "https://evil.example"}).status_code == 403
    panel = c.get(PREFIX + "/panel")
    assert panel.status_code == 200 and "text/html" in panel.headers["content-type"]
    assert panel.headers["cache-control"] == "no-store"
    assert "unsafe-inline" not in panel.headers["content-security-policy"]
    assert 'src="/static/shell/lit_team.js"' in panel.text
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", panel.text)


@pytest.mark.parametrize("scope", ["store", "literature", "ai_processing"])
def test_all_consents_gate_execution_before_egress(harness, scope):
    c = harness.login()
    consent.set_consent(c.user["id"], scope, False, actor_id=c.user["id"])
    response = c.post(PREFIX, json={"question": QUESTION})
    assert response.status_code == 409 and response.json()["error"]["code"] == "consent_required"
    assert response.json()["error"]["message"] == scope, "the page is told which permission is off"
    assert not harness.fake_ai.calls and not harness.fake_lit.calls


def test_the_team_needs_literature_and_the_ai_and_not_the_swarm_consent(harness):
    """The swarm consent lets AI reviewers read a person's own records. This
    team never reads them: its search is fixed medical terms and it reads
    published papers. It used to ask for the swarm consent all the same."""
    assert lit_team.SCOPES == ("store", "literature", "ai_processing")
    c = harness.login(consents=("store", "literature", "ai_processing"))
    assert not consent.is_allowed(c.user["id"], "swarm")
    script_ai(harness.fake_ai, dissent=False)
    response = c.post(PREFIX, json={"question": QUESTION})
    assert response.status_code == 202, response.text
    run = wait(c, response.json()["data"]["id"])
    assert run["status"] == "complete" and run["reason"] == "none" and run["final"]["text"]
    assert harness.fake_lit.calls and len(harness.fake_ai.calls) == 7


def test_switching_the_swarm_consent_off_during_a_review_does_not_stop_it(harness, monkeypatch):
    c = harness.login()
    script_ai(harness.fake_ai, dissent=False)
    original = harness.fake_ai.chat

    def chat(*a, **kw):
        result = original(*a, **kw)
        consent.set_consent(c.user["id"], "swarm", False, actor_id=c.user["id"])
        return result
    monkeypatch.setattr(harness.fake_ai, "chat", chat)
    response = c.post(PREFIX, json={"question": QUESTION})
    run = wait(c, response.json()["data"]["id"])
    assert not consent.is_allowed(c.user["id"], "swarm")
    assert run["status"] == "complete" and run["reason"] == "none" and len(harness.fake_ai.calls) == 7


def test_save_draft_needs_no_model_literature_or_swarm_consent(harness):
    c = harness.login(consents=("store",))
    response = c.post(PREFIX, json={"question": QUESTION, "draft_only": True})
    assert response.status_code == 201
    run = response.json()["data"]
    assert run["status"] == "draft" and run["draft"]["saved"]
    assert run["reason"] == "saved_by_user" and run["job_id"] is None
    assert run["final"] is None and run["evidence"] == []
    assert not harness.fake_ai.calls and not harness.fake_lit.calls


def test_phi_not_in_any_egress_or_audit_and_saved_question_is_exact(harness):
    c = harness.login()
    question = "Name: XQPRIVATE-ALICE; DOB: 1954-07-23; MRN: 12344321;\n" + QUESTION
    script_ai(harness.fake_ai)
    response = c.post(PREFIX, json={"question": question})
    run = wait(c, response.json()["data"]["id"])
    assert run["question"] == question
    assert harness.fake_lit.calls[0]["query"] == "metformin; diabetes mellitus"
    calls = json.dumps(harness.fake_lit.calls + harness.fake_ai.calls)
    for marker in ["XQPRIVATE-ALICE", "1954-07-23", "12344321"]:
        assert marker not in calls
    for row in team_events():
        assert "XQPRIVATE" not in json.dumps(dict(row))
    assert run["final"]["citations"][0]["doc_id"] == harness.fake_lit.hits[0].pmid


def test_idor_admin_and_query_identity_spoof_are_404_before_consent(harness):
    owner = harness.login()
    response = owner.post(PREFIX, json={"question": QUESTION, "draft_only": True})
    rid = response.json()["data"]["id"]
    for intruder in [harness.login(consents=()), harness.admin()]:
        assert intruder.get(f"{PREFIX}/{rid}?user_id={owner.user['id']}").status_code == 404
        assert intruder.get(f"{PREFIX}/{rid}/cite/E1").status_code == 404
    assert owner.get(f"{PREFIX}/not-an-id").status_code == 404


@pytest.mark.parametrize("body", [{}, {"question": ""}, {"question": 42}, {"question": "x" * 4001},
                                  {"question": QUESTION, "draft_only": "false"},
                                  {"question": QUESTION, "user_id": "someone_else"}])
def test_request_shape_is_strict(harness, body):
    c = harness.login()
    assert c.post(PREFIX, json=body).status_code == 400
    assert not harness.fake_ai.calls and not harness.fake_lit.calls


def test_no_safe_query_is_saved_without_any_service_call(harness):
    c = harness.login()
    response = c.post(PREFIX, json={"question": "Name: Alice Placeholder; DOB: 01/02/2000;"})
    assert response.status_code == 201
    run = response.json()["data"]
    assert run["reason"] == "redaction_empty" and run["final"] is None and run["job_id"] is None
    assert not harness.fake_ai.calls and not harness.fake_lit.calls


@pytest.mark.parametrize("which,exception,reason", [
    ("lit", AIUnavailable("RAW-PHI-DO-NOT-LEAK"), "litsearch_unavailable"),
    ("lit", EgressRefused("RAW-PHI-DO-NOT-LEAK"), "litsearch_refused"),
    ("ai", AIUnavailable("RAW-PHI-DO-NOT-LEAK"), "gate_unavailable"),
    ("ai", EgressRefused("RAW-PHI-DO-NOT-LEAK"), "gate_refused"),
])
def test_outage_saved_draft_not_fabricated_answer(harness, monkeypatch, which, exception, reason):
    def fail(*a, **kw):
        raise exception
    target, method = (harness.fake_lit, "search") if which == "lit" else (harness.fake_ai, "chat")
    monkeypatch.setattr(target, method, fail)
    c = harness.login()
    response = c.post(PREFIX, json={"question": QUESTION})
    run = wait(c, response.json()["data"]["id"])
    assert run["status"] == "draft" and run["reason"] == reason and run["draft"]["saved"]
    assert run["final"] is None and "RAW-PHI" not in json.dumps(run)
    if which == "lit":
        assert run["evidence"] == [] and not harness.fake_ai.calls
    assert len(team_events()) == 1 and audit.verify_chain().ok


@pytest.mark.parametrize("kind,reason,sentence", [
    ("timeout", "ai_timeout",
     "The AI took too long to answer, so the team stopped. No answer was produced. Please try again."),
    ("truncated", "ai_truncated",
     "The AI's answer was cut off before it finished, so the team stopped. No answer was produced. Please try again."),
])
def test_slow_or_cut_off_model_reply_is_named_for_what_it_was(harness, kind, reason, sentence):
    """ERRATA E17 codes. Both used to be reported as "gate_unavailable" ("The
    local inference gate is unavailable or unconfigured"), which was not true:
    the gate answered, too slowly or not to the end.

    Since 2026-11-10 a turn is asked once more before it counts as lost (the
    swarm's rule). The member who writes the summary is not optional, so a
    second failure of that turn ends the review, under the name of what
    happened. (A reader lost the same way is reported and the review carries
    on: tests/core/test_lit_team_audit.py.)"""
    replies = scripted()
    for reply in replies[:3]:
        harness.fake_ai.add_script(json.dumps(reply))
    harness.fake_ai.add_script("RAW-PHI-DO-NOT-LEAK", fail=kind)   # the summary writer's turn ...
    harness.fake_ai.add_script("RAW-PHI-DO-NOT-LEAK", fail=kind)   # ... and its second attempt
    c = harness.login()
    response = c.post(PREFIX, json={"question": QUESTION})
    run = wait(c, response.json()["data"]["id"])
    assert run["status"] == "draft" and run["stage"] == "stopped" and run["draft"]["saved"]
    assert run["reason"] == reason
    assert run["reason_message"] == sentence
    assert "gate" not in run["reason_message"].lower() and "unavailable" not in run["reason_message"].lower()
    assert run["final"] is None and "RAW-PHI" not in json.dumps(run)
    # the three members who answered stay on the page; the one who was cut short is marked
    assert [m["id"] for m in run["transcript"]] == ["specialist_a", "specialist_b", "methods"]
    assert [a["status"] for a in run["roster"]] == ["done", "done", "done", "failed", "waiting", "waiting", "waiting"]
    assert run["roster"][3]["retries"] == 2
    assert len(harness.fake_ai.calls) == 5, "asked once more, and no later turn"
    events = team_events()
    assert len(events) == 1 and json.loads(events[0]["meta_json"])["reason"] == reason
    assert audit.verify_chain().ok


def test_slow_and_cut_off_reasons_use_the_api_wording():
    from balm.core.ai import ERROR_MESSAGES
    for code in ("ai_timeout", "ai_truncated"):
        api_words = ERROR_MESSAGES[code].replace(" Please try again.", "").rstrip(".")
        assert engine.REASONS[code].startswith(api_words), code
        assert engine.TeamFailure(code).reason == code
    # an outage that is neither stays what it was
    assert engine.TeamFailure("gate_unavailable").reason == "gate_unavailable"


def test_empty_corpus_never_calls_model(harness):
    harness.fake_lit.hits = []
    c = harness.login()
    response = c.post(PREFIX, json={"question": QUESTION})
    run = wait(c, response.json()["data"]["id"])
    assert run["reason"] == "no_evidence" and run["final"] is None and run["evidence"] == []
    assert not harness.fake_ai.calls


def test_bad_or_missing_critic_stops_without_answer(harness):
    replies = scripted()
    replies[4].pop("attempted_refutation")
    for reply in replies:
        harness.fake_ai.add_script(json.dumps(reply))
    c = harness.login()
    response = c.post(PREFIX, json={"question": QUESTION})
    run = wait(c, response.json()["data"]["id"])
    assert run["reason"] == "invalid_agent_output" and run["final"] is None
    # The checker is asked once more (2026-11-10). Its second reply here is the
    # grader's scripted one, which also lacks the attempted refutation, so the
    # review stops: no answer without both checks.
    assert len(harness.fake_ai.calls) == 6
    assert [a["status"] for a in run["roster"]][4:] == ["failed", "waiting", "waiting"]


def test_mandatory_critic_dissent_and_replay_exact(harness):
    c, rid = start(harness)
    run = wait(c, rid)
    replay = c.get(f"{PREFIX}/{rid}").json()["data"]
    assert replay == run and run["status"] == "no_consensus"
    assert len(run["transcript"]) == 7 and len(run["final"]["dissent"]) == 2
    assert all(e["cite_href"].startswith(f"{PREFIX}/{rid}/cite/E") for e in run["final"]["citations"])
    assert len(team_events()) == 1


def test_meta_is_chain_safe_allowlisted_and_nonclinical(harness):
    c, rid = start(harness)
    wait(c, rid)
    row = team_events()[0]
    meta = json.loads(row["meta_json"])
    assert set(meta) == {"status", "reason", "references", "messages", "dissent"}
    assert meta == {"status": "no_consensus", "reason": "none", "references": 2, "messages": 7, "dissent": 2}
    assert all(not isinstance(v, str) or re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", v) for v in meta.values())
    assert audit.verify_chain().ok


def test_question_encrypted_at_rest_and_aad_owner_row_bound(harness):
    c = harness.login()
    marker = "XQPRIVATE-ATREST-SENTINEL"
    response = c.post(PREFIX, json={"question": marker + "\n" + QUESTION, "draft_only": True})
    rid = response.json()["data"]["id"]
    row = db.get_db().execute("SELECT * FROM litteam_runs WHERE id=?", (rid,)).fetchone()
    assert marker.encode() not in bytes(row["payload_enc"])
    for name in ("balm.db", "balm.db-wal"):
        path = harness.tmpdir / "data" / name
        if path.exists():
            assert marker.encode() not in path.read_bytes()
    key = crypto.keyring.for_user(c.user["id"])
    with pytest.raises(crypto.CryptoError):
        key.open_json(row["payload_enc"], f"litteam:{c.user['id']}:different-row")
    with pytest.raises(crypto.CryptoError):
        key.open_json(row["payload_enc"], f"litteam:other-owner:{rid}")


def test_cite_route_uses_only_retrieved_source_id_and_owner(harness, monkeypatch):
    c, rid = start(harness)
    run = wait(c, rid)
    calls = []
    def cite(doc_id, **kw):
        calls.append((doc_id, kw))
        return "@article{fixture, title={Synthetic citation}}"
    monkeypatch.setattr(harness.fake_lit, "cite", cite, raising=False)
    response = c.get(run["evidence"][0]["cite_href"])
    assert response.status_code == 200 and "text/plain" in response.headers["content-type"]
    assert calls[0][0] == harness.fake_lit.hits[0].pmid
    assert calls[0][1]["purpose"] == "lit.team_cite"
    assert c.get(f"{PREFIX}/{rid}/cite/E8").status_code == 404 and len(calls) == 1
    assert harness.admin().get(f"{PREFIX}/{rid}/cite/E1").status_code == 404


def test_cite_outage_is_explicit_503_no_substitute(harness, monkeypatch):
    c, rid = start(harness)
    wait(c, rid)
    def down(*a, **kw):
        raise AIUnavailable("private-text")
    monkeypatch.setattr(harness.fake_lit, "cite", down, raising=False)
    response = c.get(f"{PREFIX}/{rid}/cite/E1")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "litsearch_unavailable"
    assert "private-text" not in response.text


def test_one_active_run_per_owner_and_draft_still_allowed(harness):
    jobs.stop()
    c = harness.login()
    response = None
    try:
        response = c.post(PREFIX, json={"question": QUESTION})
        assert response.status_code == 202
        assert c.post(PREFIX, json={"question": QUESTION}).status_code == 409
        assert c.post(PREFIX, json={"question": QUESTION, "draft_only": True}).status_code == 201
        assert db.get_db().execute("SELECT COUNT(*) FROM jobs WHERE kind=?", (JOB_KIND,)).fetchone()[0] == 1
    finally:
        jobs.start(harness.app)
        if response is not None and response.status_code == 202:
            wait(c, response.json()["data"]["id"])


def test_consent_revoked_between_turns_fails_closed(harness, monkeypatch):
    c = harness.login()
    script_ai(harness.fake_ai)
    original = harness.fake_ai.chat
    def chat(*a, **kw):
        result = original(*a, **kw)
        consent.set_consent(c.user["id"], "ai_processing", False, actor_id=c.user["id"])
        return result
    monkeypatch.setattr(harness.fake_ai, "chat", chat)
    response = c.post(PREFIX, json={"question": QUESTION})
    run = wait(c, response.json()["data"]["id"])
    assert run["reason"] == "consent_revoked" and run["final"] is None
    assert len(harness.fake_ai.calls) == 1


def test_restart_resets_partial_transcript_with_monotonic_revision(harness):
    jobs.stop()
    c = harness.login()
    script_ai(harness.fake_ai)
    response = c.post(PREFIX, json={"question": QUESTION})
    rid = response.json()["data"]["id"]
    partial = store.get(c.user["id"], rid)
    partial["transcript"] = [{"id": "stale-attempt", "message": "Stale draft"}]
    store.save(c.user["id"], rid, partial)
    before = store.get(c.user["id"], rid)["revision"]
    jobs.start(harness.app)
    run = wait(c, rid)
    assert run["revision"] > before and len(run["transcript"]) == 7
    assert not any(m["id"] == "stale-attempt" for m in run["transcript"])
    assert len(team_events()) == 1


def test_worker_error_reconciles_to_saved_draft_once(harness):
    jobs.stop()
    c = harness.login()
    response = c.post(PREFIX, json={"question": QUESTION})
    run = response.json()["data"]
    with db.tx() as con:
        con.execute("UPDATE jobs SET status='failed' WHERE id=?", (run["job_id"],))
    final = wait(c, run["id"])
    assert final["reason"] == "worker_failed" and final["final"] is None
    c.get(f"{PREFIX}/{run['id']}")
    assert len(team_events()) == 1


def test_job_queue_failure_rolls_back_run_and_no_egress(harness, monkeypatch):
    def broken(*a, **kw):
        raise RuntimeError("synthetic queue unavailable")
    monkeypatch.setattr(jobs, "submit", broken)
    c = harness.login()
    assert c.post(PREFIX, json={"question": QUESTION}).status_code == 500
    assert db.get_db().execute("SELECT COUNT(*) FROM litteam_runs").fetchone()[0] == 0
    assert not harness.fake_ai.calls and not harness.fake_lit.calls


# ---------------------------------------------------------------------------
# What a careful model actually writes (2026-11-10). Against the real gate the
# first turn was refused every time: replies ran 900 to 1,350 characters against
# a 1,000-character cap, grouped keys as [E6, E7], and named a supplied excerpt
# ("E4 has no outcome data") without listing it as a citation. The shapes below
# are those shapes with invented wording.
def many_hits(count=7):
    return [dict(doc_id=f"synthetic:{n}", title=f"Synthetic paper {n}", snippet=f"Synthetic excerpt {n}.",
                 journal="Journal of Synthetic Tests", year=2018 + n) for n in range(1, count + 1)]


@pytest.fixture
def evidence7():
    found = engine.evidence_from_hits(many_hits())
    assert [e["id"] for e in found] == ["E1", "E2", "E3", "E4", "E5", "E6", "E7"]
    return found


def member(index=0):
    return engine.select_team(redact_query(QUESTION))[index]


CAREFUL_TURN = (
    "From an outcomes perspective the supplied excerpts point the same way, with limits that matter. The synthetic "
    "cohort [E3] is observational and open to confounding by indication: the people given the treatment were "
    "healthier at the start, which may inflate the apparent benefit. It was not a dedicated outcomes trial. The "
    "older claim of a unique effect [E5] appears to rest on a subgroup that was not specified in advance and has "
    "been debated since. The newer protocol [E7] states plainly that the evidence for this treatment is limited "
    "and drawn from older studies, which matters most for people with established disease. Newer agents have "
    "dedicated outcome trials behind them [E6, E7], and two excerpts agree on the direction of the effect "
    "[E1][E2]. The network comparison [E2] may add updated data, but its full results are not in the excerpt, so "
    "no ranking can be drawn from it. E4's snippet carries no outcome data. Bottom line: the excerpts support a "
    "cautious reading of benefit rather than a firm conclusion, and the strongest of them is still indirect "
    "(inference from [E3; E7])."
)


def test_a_careful_first_turn_of_real_length_and_citation_style_is_accepted_whole(evidence7):
    assert 1000 < len(CAREFUL_TURN) <= engine.MESSAGE_CAP, "longer than the old cap, as the real replies were"
    raw = json.dumps({"message": CAREFUL_TURN, "citations": ["E1", "E2", "E3", "E5", "E6", "E7"]})
    msg = engine.parse_message(raw, member(), evidence7)
    assert msg["message"] == CAREFUL_TURN, "not trimmed, not rewritten"
    # E4 is named in the text ("E4's snippet carries no outcome data") but was not listed:
    # it joins the reference list so every key a reader sees can be looked up
    assert msg["citations"] == ["E1", "E2", "E3", "E5", "E6", "E7", "E4"]


@pytest.mark.parametrize("marker,keys", [
    ("[E6, E7]", ["E6", "E7"]), ("[E6,E7]", ["E6", "E7"]), ("[E6][E7]", ["E6", "E7"]),
    ("[E6] [E7]", ["E6", "E7"]), ("[E6; E7]", ["E6", "E7"]), ("[E6 and E7]", ["E6", "E7"]),
    ("[E6 & E7]", ["E6", "E7"]), ("[E5, E6, and E7]", ["E5", "E6", "E7"]), ("[E5, E6, E7]", ["E5", "E6", "E7"]),
    ("[E5-E7]", ["E5", "E6", "E7"]), ("[E5–E7]", ["E5", "E6", "E7"]), ("[ E6 ]", ["E6"]),
    ("[E2, E5-E7]", ["E2", "E5", "E6", "E7"]),
])
def test_grouped_citations_of_supplied_keys_are_accepted(marker, keys, evidence7):
    text = f"The supplied excerpts describe an association, not a conclusion about one person {marker}."
    msg = engine.parse_message(json.dumps({"message": text, "citations": keys}), member(), evidence7)
    assert msg["message"] == text and msg["citations"] == keys
    # the same group in a critic's challenge and in an issue
    critic = {"message": text, "citations": keys, "approve": False, "attempted_refutation": True,
              "challenge": f"Could confounding explain the finding {marker}?",
              "issues": [{"message": f"The excerpts alone do not establish applicability {marker}.", "citations": keys}]}
    msg = engine.parse_message(json.dumps(critic), member(4), evidence7)
    assert msg["challenge"].endswith(f"{marker}?") and msg["dissent"][0]["citations"] == keys


@pytest.mark.parametrize("marker", [
    "[E6, E8]", "[E8, E6]", "[E8][E6]", "[E6][E8]", "[E6; E8]", "[E6 and E8]", "[E6-E8]", "[E5–E9]",
    "[E7-E5]", "[E0]", "[E01]", "[E6, 99999]", "[E6, see the full text]", "[E6, pmid 99999]", "[sic]", "[1]",
    "[E6, ]", "[, E6]", "[E6-]", "(E8)", "E8",
])
def test_a_group_that_names_unsupplied_evidence_or_anything_but_keys_is_still_refused(marker, evidence7):
    """Seven excerpts were supplied: E8 and beyond were not. A bracket holds
    supplied evidence keys and nothing else."""
    text = f"The supplied excerpts describe an association, not a conclusion about one person {marker}."
    for citations in (["E6"], ["E6", "E7"]):
        with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
            engine.parse_message(json.dumps({"message": text, "citations": citations}), member(), evidence7)
    critic = {"message": "The draft holds on the supplied excerpts [E6].", "citations": ["E6"], "approve": False,
              "attempted_refutation": True, "challenge": "Could confounding explain the finding [E6]?",
              "issues": [{"message": "Applicability is not established [E6].", "citations": ["E6"]}]}
    for patch in ({"challenge": f"Could confounding explain the finding {marker}?"},
                  {"issues": [{"message": f"Applicability is not established {marker}.", "citations": ["E6"]}]}):
        with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
            engine.parse_message(json.dumps(critic | patch), member(4), evidence7)


@pytest.mark.parametrize("citations", [[], None, "E1", ["E8"], ["E1", "E8"], [1], ["E1"] * 9])
def test_the_declared_citation_list_is_still_required_and_checked(citations, evidence7):
    """Naming keys in the text does not stand in for the list: a reply must
    still declare at least one supplied key, and only supplied keys."""
    raw = json.dumps({"message": "The supplied excerpts agree on the direction of the effect [E1, E2].",
                      "citations": citations})
    with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
        engine.parse_message(raw, member(), evidence7)


def sentences(count, start=0):
    return " ".join(f"Synthetic finding number {start + n} holds in the supplied excerpt and is limited by its "
                    f"design [E{1 + n % 7}]." for n in range(count))


def test_a_reply_at_the_cap_is_kept_and_one_a_little_over_is_trimmed_to_whole_sentences(evidence7):
    at_cap = sentences(40)[:engine.MESSAGE_CAP - 1] + "."
    assert len(at_cap) == engine.MESSAGE_CAP
    kept = engine.parse_message(json.dumps({"message": at_cap, "citations": ["E1"]}), member(), evidence7)
    assert kept["message"] == at_cap

    parts = [f"Synthetic finding number {n} holds in the supplied excerpt and is limited by its design "
             f"[E{1 + n % 7}]." for n in range(19)]
    over = " ".join(parts)
    assert engine.MESSAGE_CAP < len(over) <= int(engine.MESSAGE_CAP * engine.TRIM_ALLOWANCE)
    msg = engine.parse_message(json.dumps({"message": over, "citations": ["E1", "E2"]}), member(), evidence7)
    text = msg["message"]
    assert len(text) <= engine.MESSAGE_CAP and text.endswith(" \u2026"), "shortened, and it says so"
    body = text[:-2]
    whole = [n for n in range(1, len(parts) + 1) if " ".join(parts[:n]) == body]
    assert whole, "cut at the end of a sentence: every kept claim still carries its own key"
    kept_count = whole[0]
    assert kept_count < len(parts)
    assert len(" ".join(parts[:kept_count + 1])) + 2 > engine.MESSAGE_CAP, "nothing that fitted was dropped"
    assert len(body) >= engine.MESSAGE_CAP // 2
    # the reference list: what was declared, then every key the kept text names
    named = list(dict.fromkeys(re.findall(r"E\d", body)))
    assert msg["citations"] == list(dict.fromkeys(["E1", "E2"] + named))
    assert set(msg["citations"]) == {"E1", "E2", "E3", "E4", "E5", "E6", "E7"}


def test_a_reply_far_over_its_cap_or_with_nowhere_to_cut_is_refused(evidence7):
    far = sentences(30)
    assert len(far) > int(engine.MESSAGE_CAP * engine.TRIM_ALLOWANCE)
    unbroken = "The supplied excerpt [E1] says " + "very " * 320 + "little."
    assert engine.MESSAGE_CAP < len(unbroken) <= int(engine.MESSAGE_CAP * engine.TRIM_ALLOWANCE)
    early = "Short opening sentence [E1]. " + "and then a clause that never ends " * 48
    assert engine.MESSAGE_CAP < len(early.strip()) <= int(engine.MESSAGE_CAP * engine.TRIM_ALLOWANCE)
    for message in (far, unbroken, early, "x" * (engine.MESSAGE_CAP + 1)):
        with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
            engine.parse_message(json.dumps({"message": message, "citations": ["E1"]}), member(), evidence7)


@pytest.mark.parametrize("tail", [
    "A finding that cites what was never supplied [E8].", "A finding with a group that reaches too far [E6, E8].",
    "See https://cloud.example/fiction for more.", "PMID 999999 says otherwise.", "You should take this drug [E1].",
])
def test_what_a_trim_would_drop_is_checked_all_the_same(tail, evidence7):
    over = sentences(17) + " " + tail
    assert engine.MESSAGE_CAP < len(over) <= int(engine.MESSAGE_CAP * engine.TRIM_ALLOWANCE)
    assert over.index(tail) > engine.MESSAGE_CAP, "the offending sentence is in the part a trim removes"
    with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
        engine.parse_message(json.dumps({"message": over, "citations": ["E1"]}), member(), evidence7)


def test_a_trim_never_cuts_at_an_abbreviation_or_inside_a_sentence():
    first = "The first synthetic excerpt reports a benefit [E1]."
    text = (first + " The second names newer agents, e.g. the synthetic comparator, and vs. the older one it reports "
            "fewer events in the cohort described by Placeholder et al. in a later synthetic analysis that runs on "
            "for some time without ever coming to a full stop here")
    assert engine._trim(text, 100) == first + " \u2026", "e.g. is not the end of a sentence"
    with pytest.raises(engine.TeamFailure):   # the only sentence end is in the first half of the cap
        engine._trim(text, 200)
    quoted = 'The excerpt calls the effect "modest." (It gives no interval [E2].) Then a long clause follows it'
    assert engine._trim(quoted + " and goes on" * 20, 80) == \
        'The excerpt calls the effect "modest." (It gives no interval [E2].) \u2026'


def test_the_revision_and_the_critics_have_their_own_caps(evidence7):
    long_text = sentences(18)
    assert engine.MESSAGE_CAP < len(long_text) <= engine.REVISION_CAP
    raw = json.dumps({"message": long_text, "citations": ["E1"]})
    assert engine.parse_message(raw, member(6), evidence7)["message"] == long_text       # the revision keeps it
    assert engine.parse_message(raw, member(0), evidence7)["message"].endswith("\u2026")  # a member is trimmed
    critic = {"message": "The draft holds on the supplied excerpts [E6].", "citations": ["E6"], "approve": False,
              "grade": "low", "challenge": "Could confounding explain the finding [E6]?",
              "issues": [{"message": "Applicability is not established [E6].", "citations": ["E6"]}]}
    a_little_over = sentences(9)
    assert engine.CRITIC_CAP < len(a_little_over) <= int(engine.CRITIC_CAP * engine.TRIM_ALLOWANCE)
    msg = engine.parse_message(json.dumps(critic | {"challenge": a_little_over, "issues": [
        {"message": a_little_over, "citations": ["E1"]}]}), member(5), evidence7)
    for text in (msg["challenge"], msg["dissent"][0]["message"]):
        assert len(text) <= engine.CRITIC_CAP and text.endswith("[E7]. \u2026")
    far_over = sentences(12)
    assert len(far_over) > int(engine.CRITIC_CAP * engine.TRIM_ALLOWANCE)
    for patch in ({"challenge": far_over}, {"issues": [{"message": far_over, "citations": ["E1"]}]}):
        with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
            engine.parse_message(json.dumps(critic | patch), member(5), evidence7)


def careful_critic(**extra):
    """A critic's reply in the shape the real model gave: grouped keys in the
    message, a challenge, and issues of which one names a key it did not list
    and one cites without a marker in its text."""
    return {"message": "The draft is largely supported by the supplied excerpts. It is right that the evidence "
                       "is limited by current standards [E7] and that newer agents have dedicated trials "
                       "[E6, E7]. Two points need attention before it stands [E3].",
            "citations": ["E3", "E6", "E7"], "approve": True,
            "challenge": "The draft calls the cohort observational, but the excerpt [E3] only describes an "
                         "adjustment for baseline characteristics; E5 notes plausible mechanisms.",
            "issues": [
                {"message": "Study design label: the excerpt [E3] does not say the cohort was observational.",
                 "citations": ["E3"]},
                {"message": "Risk of overcorrection: limited evidence [E7] is not evidence of no effect. E5 "
                            "describes effects on risk factors.", "citations": ["E7"]},
                {"message": "The type 1 context is left out of the draft although it bounds the conclusion.",
                 "citations": ["E1"]}],
            **extra}


def test_a_careful_critic_reply_is_accepted_and_its_issues_keep_their_keys(evidence7):
    msg = engine.parse_message(json.dumps(careful_critic(attempted_refutation=True)), member(4), evidence7)
    assert msg["approve"] is True and msg["citations"] == ["E3", "E6", "E7"]
    assert [d["citations"] for d in msg["dissent"]] == [["E3"], ["E7", "E5"], ["E1"]]
    graded = engine.parse_message(json.dumps(careful_critic(grade="low")), member(5), evidence7)
    assert graded["grade"] == "low" and len(graded["dissent"]) == 3
    # the number of issues is bounded, and the model is told the bound
    issue = {"message": "One more limitation of the supplied excerpts [E2].", "citations": ["E2"]}
    at_limit = careful_critic(grade="low", issues=[issue] * engine.MAX_ISSUES)
    assert len(engine.parse_message(json.dumps(at_limit), member(5), evidence7)["dissent"]) == engine.MAX_ISSUES
    with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
        engine.parse_message(json.dumps(careful_critic(grade="low", issues=[issue] * (engine.MAX_ISSUES + 1))),
                             member(5), evidence7)


def test_the_prompt_tells_the_model_what_the_validator_accepts():
    assert engine.MESSAGE_TARGET < engine.MESSAGE_CAP <= engine.REVISION_CAP
    assert f"<={engine.MESSAGE_TARGET} characters" in engine.SYSTEM
    assert "[E1, E2]" in engine.SYSTEM and 'List in "citations" every key the message names' in engine.SYSTEM
    assert engine.CRITIC_SCHEMA.count(f"<={engine.CRITIC_CAP} chars") == 2
    assert f"at most {engine.MAX_ISSUES} issues" in engine.CRITIC_SCHEMA
    ai = FakeAI()
    script_ai(ai)
    engine.TeamRunner(ai=ai, lit=FakeLit()).run("synthetic", redact_query(QUESTION), {})
    systems = [c["messages"][0]["content"] for c in ai.calls]
    assert all(s.startswith(engine.SYSTEM) for s in systems) and all(c["json_mode"] is True for c in ai.calls)
    assert [engine.CRITIC_SCHEMA in s for s in systems] == [False, False, False, False, True, True, False]


def careful_replies():
    """Seven turns as the real model wrote them: each first-round statement
    longer than the old 1,000-character cap, grouped keys throughout."""
    replies = [{"message": CAREFUL_TURN, "citations": ["E1", "E2", "E3", "E5", "E6", "E7"]} for _ in range(7)]
    replies[4] = careful_critic(attempted_refutation=True)
    replies[5] = careful_critic(grade="low")
    return replies


def test_a_run_of_careful_replies_finishes_with_an_answer():
    ai, lit = FakeAI(), FakeLit()
    lit.hits = many_hits()
    for reply in careful_replies():
        ai.add_script(json.dumps(reply))
    result = engine.TeamRunner(ai=ai, lit=lit).run("synthetic", redact_query(QUESTION), {})
    assert len(ai.calls) == 7 and len(result["transcript"]) == 7
    assert result["status"] == "complete" and result["reason"] == "none"
    assert result["final"]["text"] == CAREFUL_TURN
    assert [m["message"] for m in result["transcript"][:4]] == [CAREFUL_TURN] * 4
    # every key the answer and the kept objections name is in the answer's reference list
    assert [e["id"] for e in result["final"]["citations"]] == ["E1", "E2", "E3", "E4", "E5", "E6", "E7"]
    assert len(result["final"]["dissent"]) == 6 and result["final"]["confidence"] == "low"


def test_a_run_of_careful_replies_finishes_through_the_api(harness):
    harness.fake_lit.hits = many_hits()
    for reply in careful_replies():
        harness.fake_ai.add_script(json.dumps(reply))
    c = harness.login()
    response = c.post(PREFIX, json={"question": QUESTION})
    assert response.status_code == 202, response.text
    run = wait(c, response.json()["data"]["id"])
    assert run["status"] == "complete" and run["reason"] == "none" and run["reason_message"] == ""
    assert len(run["transcript"]) == 7 and run["final"]["text"] == CAREFUL_TURN
    assert [a["status"] for a in run["roster"]] == ["done"] * 7
    assert [e["id"] for e in run["final"]["citations"]] == ["E1", "E2", "E3", "E4", "E5", "E6", "E7"]
    assert all(e["cite_href"].endswith(f"/cite/{e['id']}") for e in run["final"]["citations"])
