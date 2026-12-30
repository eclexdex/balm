"""Literature team: the engine defects the 2026-11-10 audit found, as tests.

The audit ran the engine in-process against the local models (the way
deploy/ai_selfcheck.py builds its instance) on four questions. What it saw is
quoted at each group below; every test here failed before the fix it names.
All questions, papers, identifiers and model replies in this file are
synthetic. No network calls.
"""
from __future__ import annotations

import copy
import json
import random
import re
import string
import time
from pathlib import Path

import pytest

from balm.core import audit, db, jobs
from balm.core import ai as ai_mod
from balm.core import lit_team
from balm.core.ai import AITimeout
from balm.core.lit_team import PREFIX
from balm.lanes.litteam import engine, privacy, store
from balm.lanes.litteam.privacy import redact_query
from balm.testing import FakeAI, FakeLit, make_harness

ROOT = Path(__file__).resolve().parents[2]
QUESTION = "What is the evidence for metformin in diabetes?"
ISSUE_A = "The excerpt does not say how the people in the study were chosen [E1]."
ISSUE_B = "Follow-up stopped at one year, so nothing is known about later results [E2]."


def hits(papers=10, *, title_only=()):
    """Passages as the literature service returns them: one per paper here."""
    out = []
    for n in range(1, papers + 1):
        title = f"Synthetic paper {n}"
        out.append(dict(doc_id=f"synthetic:{n}", title=title, journal="Journal of Synthetic Tests", year=2015 + n,
                        snippet=title if n in title_only else f"Synthetic passage {n} with a made-up result."))
    return out


def replies(*, approve=(True, True), grade="moderate", issues=((ISSUE_A,), (ISSUE_B,)), revision=None):
    """Seven accepted turns. `issues` are the refuter's and the grader's."""
    turn = {"message": "The supplied excerpt reports a made-up result [E1].", "citations": ["E1"]}
    out = [copy.deepcopy(turn) for _ in range(7)]
    for index, ok, raised in ((4, approve[0], issues[0]), (5, approve[1], issues[1])):
        out[index].update(approve=ok, challenge="Could chance explain the made-up result [E1]?",
                          issues=[{"message": text, "citations": re.findall(r"E\d", text) or ["E1"]} for text in raised])
    out[4]["attempted_refutation"] = True
    out[5]["grade"] = grade
    if revision:
        out[6].update(revision)
    return out


def run_team(scripted, *, question=QUESTION, lit=None, check=lambda: None):
    ai = FakeAI()
    for item in scripted:
        if isinstance(item, tuple):          # ("timeout" | "truncated", ) = a failed call
            ai.add_script("RAW-REPLY-NEVER-SHOWN", fail=item[0])
        else:
            ai.add_script(item if isinstance(item, str) else json.dumps(item))
    if lit is None:
        lit = FakeLit()
        lit.hits = hits()
    snapshots = []
    result = engine.TeamRunner(ai=ai, lit=lit, check_consent=check).run(
        "u_synthetic", redact_query(question), {}, lambda p: snapshots.append(copy.deepcopy(p)))
    return result, ai, lit, snapshots


def system_of(call) -> str:
    return call["messages"][0]["content"]


def data_of(call) -> dict:
    return json.loads(call["messages"][1]["content"])


@pytest.fixture
def harness():
    h = make_harness(lanes=[])
    yield h
    h.close()


def wait(c, rid):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        value = c.get(f"{PREFIX}/{rid}").json()["data"]
        if value["status"] not in store.ACTIVE:
            return value
        time.sleep(0.015)
    pytest.fail("team job did not finish")


# ---------------------------------------------------------------------------
# 1. The search. Seen: "What are the treatments for carpal tunnel syndrome?"
# was refused outright ("no supported medical concepts"): the projection knew
# 40 topics. Let through with the topic alone it searched "carpal tunnel
# syndrome" and the team wrote up ankle mechanics and misdiagnosis, not
# treatments, as a finished answer. "Heart failure" was searched as
# "cardiovascular outcomes", "prediabetes" was dropped, and "breast cancer"
# was searched as "BRCA breast cancer".
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("question,terms", [
    ("What are the treatments for carpal tunnel syndrome?", ["carpal tunnel syndrome", "treatment"]),
    ("Is surgery better than a steroid injection for carpal tunnel syndrome, and how long do the benefits last?",
     ["corticosteroid", "carpal tunnel syndrome", "surgery", "injection", "comparative effectiveness", "prognosis"]),
    ("Why does my ankle hurt at night?", ["ankle", "pain", "causes risk factors"]),
    ("What helps with eczema in children?", ["eczema", "treatment"]),
    ("knee osteoarthritis exercise", ["physical activity", "osteoarthritis", "knee"]),
    ("Is an SGLT2 inhibitor better than a GLP-1 receptor agonist for heart failure in people with type 2 diabetes?",
     ["diabetes mellitus", "GLP receptor agonists", "SGLT inhibitors", "heart failure", "comparative effectiveness"]),
    ("What does the evidence say about metformin for prediabetes and cardiovascular outcomes?",
     ["metformin", "diabetes mellitus", "prediabetes", "cardiovascular outcomes"]),
    ("Are statins safe for people with kidney disease?", ["statins", "kidney disease", "safety adverse effects"]),
    ("What causes kidney stones?", ["kidney disease", "kidney stone", "causes risk factors"]),
])
def test_a_question_is_searched_for_its_topics_and_for_what_it_asks(question, terms):
    safe = redact_query(question)
    assert safe.query.split("; ") == terms
    assert safe.domains, "a question that names a topic always seats two specialists"


def test_one_topic_is_not_searched_as_another():
    assert redact_query("How well does MRI screening find breast cancer?").query.split("; ") == [
        "cancer", "breast cancer", "magnetic resonance imaging", "diagnostic accuracy screening"]
    assert "atrial fibrillation" not in redact_query("Are blood thinners safe after a stroke?").query
    assert "EGFR" not in redact_query("lung cancer screening").query


def test_what_the_reader_wants_is_told_to_the_team_as_fixed_sentences_only():
    allowed = {wants for _p, _t, wants in privacy.INTENTS} | set(privacy._CONCEPT_FOCUS.values())
    safe = redact_query("Is surgery better than a steroid injection for carpal tunnel syndrome, "
                        "and how long do the benefits last? Name: XQPRIVATE Person; DOB: 1954-07-23")
    assert safe.focus == ("a comparison: which of the options named the excerpts favour, and for which result, "
                          "or that they do not say", "how long the effects last and what the outlook is")
    assert set(safe.focus) <= allowed
    assert redact_query(QUESTION).focus == ()
    assert redact_query("Is aspirin safe in pregnancy?").focus == ("how safe it is and what the side effects are",)


@pytest.mark.parametrize("question", [
    "What is the best treatment?", "Is surgery better than an injection?", "Why?", "How long does it last?",
    "Randomized trials of treatment", "Name: Carpal Tunnel; MRN: 123456; treatment",
])
def test_a_question_that_names_no_topic_still_searches_nothing(question):
    """A kind of answer, a test or a treatment alone is not a topic."""
    assert redact_query(question) == privacy.SafeQuery("", (), ())


def test_a_query_is_made_of_listed_terms_and_nothing_else():
    """The boundary the projection keeps, over the wider vocabulary: no word of
    the question passes as written unless it is a listed term. A medicine the
    swarm's vocabulary would recognise by the shape of its name is not taken."""
    allowed = privacy.vocabulary()
    assert len(allowed) > 500 and "carpal tunnel syndrome" in allowed and "treatment" in allowed
    rng = random.Random(20261110)
    clinical = ["carpal tunnel syndrome", "knee pain", "eczema", "gout", "ankle swelling", "sciatica",
                "breast cancer", "statins", "heart failure", "kidney stones", "migraine", "asthma"]
    asks = ["treatment for", "what causes", "is surgery better than injection for", "how long does", "how safe is"]
    for _ in range(1500):
        marker = "XQPRIVATE" + "".join(rng.choices(string.ascii_letters, k=12))
        medicine_shaped = marker.lower() + rng.choice(["mab", "pril", "olol", "azole", "cillin"])
        date = f"{rng.randint(1900, 2099):04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
        number = "".join(rng.choices(string.digits, k=rng.choice([6, 9, 12])))
        prefix = rng.choice([f"Name: {marker}; DOB: {date}; MRN: {number};",
                             f"{marker} {date} {number} {marker}@example.test",
                             f"My name is {marker.title()} and I am {rng.randint(18, 99)} years old.",
                             f"Dr {marker.title()} gave me {medicine_shaped} on {date}."])
        question = f"{prefix}\n{rng.choice(asks)} {rng.choice(clinical)} {medicine_shaped}?"
        safe = redact_query(question)
        assert safe == redact_query(question)
        assert safe.query, question
        assert set(safe.query.split("; ")) <= allowed, safe.query
        low = safe.query.lower()
        for secret in (marker.lower(), medicine_shaped, date, number):
            assert secret not in low
        assert not re.search(r"@|\d{4,}", safe.query)


def test_every_example_question_on_the_page_can_be_answered():
    page = (ROOT / "static/shell/lit_team.js").read_text(encoding="utf-8")
    block = re.search(r"export const EXAMPLES = Object\.freeze\(\[(.*?)\]\);", page, re.S).group(1)
    examples = re.findall(r"'([^']+)'", block)
    assert len(examples) == 3
    for question in examples:
        safe = redact_query(question)
        assert safe.query and safe.domains, question


# ---------------------------------------------------------------------------
# 2. What the team reads. Seen: the service returns passages, and the title of
# a paper is a passage of its own. Asking for 8 gave 7 papers every time (one
# paper took two places); 3 to 4 of the 7 were a bare title, cited in the
# answer all the same. The one review that answered the question came back cut
# to 512 characters: "the Cochrane review likely contains graded findings we
# cannot see".
# ---------------------------------------------------------------------------
def test_passages_are_grouped_by_paper_and_a_bare_title_is_not_a_passage():
    def chunk(n, text):
        return dict(doc_id=f"synthetic:{n}", title=f"Synthetic title {n}", snippet=text, journal="J", year=2020 + n)
    found = engine.evidence_from_hits([
        chunk(1, "Synthetic title 1."),                       # the title chunk ranked first
        chunk(2, "Background of paper two."),
        chunk(3, "synthetic TITLE 3"),                        # only its title came back
        chunk(1, "Results of paper one: a made-up number."),  # the same paper's abstract, further down
        chunk(2, "Results of paper two."),
        chunk(2, "Background of paper two."),                 # the same passage twice
    ])
    assert [(e["id"], e["doc_id"], e["scope"]) for e in found] == [
        ("E1", "synthetic:1", "retrieved_excerpt"), ("E2", "synthetic:2", "retrieved_excerpt"),
        ("E3", "synthetic:3", "title_only")]
    assert found[0]["snippet"] == "Results of paper one: a made-up number."
    assert found[1]["snippet"] == "Background of paper two. … Results of paper two."
    assert found[2]["snippet"] == found[2]["title"] == "Synthetic title 3"


def test_papers_with_something_to_read_fill_the_eight_places_first():
    found = engine.evidence_from_hits(hits(14, title_only={1, 2, 3, 5, 8}))
    assert len(found) == engine.MAX_HITS == 8
    assert [e["doc_id"] for e in found] == [f"synthetic:{n}" for n in (4, 6, 7, 9, 10, 11, 12, 13)]
    assert {e["scope"] for e in found} == {"retrieved_excerpt"}
    few = engine.evidence_from_hits(hits(9, title_only={1, 2, 3}))
    assert [e["scope"] for e in few] == ["retrieved_excerpt"] * 6 + ["title_only"] * 2


def test_the_search_asks_for_more_passages_than_papers_and_keeps_a_whole_abstract():
    lit = FakeLit()
    lit.hits = hits(30)
    result, _ai, lit, _ = run_team(replies(), lit=lit)
    assert lit.calls[0]["k"] == engine.LIT_K == 24 and len(lit.calls) == 1
    assert len(result["evidence"]) == 8
    long_passage = "A made-up sentence of an abstract. " * 70
    assert 2400 < len(long_passage) <= engine.SNIPPET_CAP
    kept = engine.evidence_from_hits([dict(doc_id="synthetic:1", title="Synthetic", snippet=long_passage)])[0]["snippet"]
    assert kept == long_passage.strip()


def test_the_literature_client_hands_over_more_than_the_opening_of_an_abstract():
    # balm/core/ai.py _parse_hits used to cut every passage to 512 characters
    # (LitHit.snippet), so the team read the opening of an abstract and never
    # its results.
    text = "A made-up sentence of an abstract. " * 60
    hit = ai_mod._parse_hits({"hits": [{"doc_id": "synthetic:1", "text": text,
                                        "provenance": {"pmid": "1", "title": "Synthetic", "pub_date": "2024"}}]}, 8)[0]
    assert len(hit.snippet) > 1500
    assert hit.snippet == text, "a whole abstract arrives whole"


def test_the_longest_passages_the_service_returns_reach_the_team():
    # measured on the literature service, 2026-11-10 (577 passages): the
    # longest abstract was 2,634 characters, the longest passage of full text 3,166
    for length in (2634, 3166):
        passage = ("A made-up sentence of an abstract. " * 100)[:length].strip()
        hit = ai_mod._parse_hits({"hits": [{"doc_id": "synthetic:1", "text": passage, "provenance": {
            "pmid": "1", "title": "Synthetic", "pub_date": "2024"}}]}, 8)[0]
        assert hit.snippet == passage and len(passage) <= ai_mod.LIT_PASSAGE_MAX, "the client cuts nothing off"
        kept = engine.evidence_from_hits([hit])[0]["snippet"]
        assert kept == passage[:engine.SNIPPET_CAP] and len(kept) >= 2500, "the team reads it up to its own limit"
        assert kept == passage, "whole: the team's limit is no lower than the longest passage"


def test_a_paper_is_read_up_to_the_most_one_passage_can_hold():
    # SNIPPET_CAP was 2,500: below the longest abstract (2,634) and the longest passage (3,166)
    assert engine.SNIPPET_CAP == ai_mod.LIT_PASSAGE_MAX == 4000
    whole = ("A made-up sentence of an abstract. " * 200)[:ai_mod.LIT_PASSAGE_MAX].strip()
    assert engine.evidence_from_hits([dict(doc_id="synthetic:1", title="Synthetic", snippet=whole)])[0]["snippet"] == whole
    # a paper that came back in three passages: the best-ranked one whole, then the next, to the same limit
    parts = [(f"Passage {n} of a made-up paper. " + "A made-up sentence. " * 200)[:3000].strip() for n in (1, 2, 3)]
    joined = engine.evidence_from_hits([dict(doc_id="synthetic:1", title="Synthetic", snippet=p) for p in parts])
    assert len(joined) == 1 and len(joined[0]["snippet"]) == engine.SNIPPET_CAP
    assert joined[0]["snippet"].startswith(parts[0] + " … Passage 2 of a made-up paper.")
    assert "Passage 3" not in joined[0]["snippet"]


def _filled(cap: int, key: str = "E1") -> str:
    """A statement as long as its limit allows, in whole sentences, naming a paper."""
    sentence = f"The made-up paper reports a made-up result [{key}]. "
    return (sentence * (cap // len(sentence))).strip()


def largest_review():
    """The most one review can be made to read: 24 passages at the client's
    limit, three for each of eight papers, titles and journal names at the
    client's limits, every statement at its cap, both checkers refusing the
    draft with the most issues allowed. -> (passages, the seven replies)."""
    passages = [dict(doc_id=f"synthetic:{paper}", title=(f"Synthetic paper {paper} " + "title " * 60)[:256],
                     journal=("Journal of Synthetic Tests " * 8)[:128], year=2020,
                     snippet=(f"Passage {part} of paper {paper}. " + "A made-up sentence of an abstract. " * 200)
                     [:ai_mod.LIT_PASSAGE_MAX])
                for part in range(3) for paper in range(1, 9)]
    keys = [f"E{n}" for n in range(1, 9)]
    turns = [{"message": _filled(engine.MESSAGE_CAP), "citations": keys} for _ in range(7)]
    for index in (4, 5):
        turns[index].update(approve=False, challenge=_filled(engine.CRITIC_CAP), issues=[
            {"message": _filled(engine.CRITIC_CAP, f"E{n}"), "citations": keys} for n in range(1, engine.MAX_ISSUES + 1)])
    turns[4]["attempted_refutation"] = True
    turns[5]["grade"] = "very_low"
    turns[6].update(message=_filled(engine.REVISION_CAP), not_shown=_filled(engine.CRITIC_CAP))
    return passages, turns


def test_the_largest_review_fits_its_prompts_and_the_run_budget(monkeypatch):
    """24 passages grouped into eight papers, each read up to SNIPPET_CAP by
    every one of the seven turns. Raising SNIPPET_CAP from 2,500 to 4,000 made
    the seven prompts 84,000 characters longer, so the run's input allowance
    went from 59,100 to 90,000 tokens."""
    passages, turns = largest_review()
    lit = FakeLit()
    lit.hits = passages
    result, ai, lit, _ = run_team(turns, lit=lit)
    assert lit.calls[0]["k"] == engine.LIT_K == 24 and len(passages) == 24
    assert result["status"] == "no_consensus" and len(result["transcript"]) == 7
    assert [len(e["snippet"]) for e in result["evidence"]] == [engine.SNIPPET_CAP] * engine.MAX_HITS
    assert [len(m["message"]) for m in result["transcript"]][-1] > engine.MESSAGE_CAP, "the fixture fills the caps"
    assert len(result["final"]["dissent"]) == 2 * engine.MAX_ISSUES
    # every turn reads all eight papers; one turn's papers stay bounded
    sizes = [len(system_of(call)) + len(call["messages"][1]["content"]) for call in ai.calls]
    assert len(sizes) == engine.MAX_TURNS == 7 and sizes == sorted(sizes), "each turn reads more than the one before"
    for call in ai.calls:
        shown = json.dumps(data_of(call)["evidence"])
        assert engine.MAX_HITS * engine.SNIPPET_CAP < len(shown) < engine.MAX_HITS * (engine.SNIPPET_CAP + 500)
    # the largest prompt: about 17,700 tokens beside a 32,768-token reply (the
    # same model is sent 200,000 characters of record content by the swarm)
    assert 55_000 < sizes[-1] < 64_000
    assert sizes[-1] / engine.CHARS_PER_TOKEN + ai_mod.MAX_OUTPUT_TOKENS < 51_000
    # the run budget: what the seven turns read, and a full-length reply for each
    read = sum(sizes) / engine.CHARS_PER_TOKEN
    assert 59_100 < read <= engine.RUN_INPUT_TOKENS == 90_000, "the old allowance would not hold these prompts"
    assert engine.MAX_RUN_TOKENS == engine.RUN_INPUT_TOKENS + 7 * ai_mod.MAX_OUTPUT_TOKENS == 319_376

    def run_reporting(reply_tokens):
        costly = FakeAI()
        for turn, size in zip(turns, sizes):
            costly.add_script(json.dumps(turn), tokens_in=int(size / engine.CHARS_PER_TOKEN) + 1, tokens_out=reply_tokens)
        return engine.TeamRunner(ai=costly, lit=lit).run("u_synthetic", redact_query(QUESTION), {})

    # seven replies that each use all but one token of the model's limit still finish
    assert run_reporting(ai_mod.MAX_OUTPUT_TOKENS - 1)["status"] == "no_consensus"
    # and the allowance that went with 2,500 characters a paper would have stopped the same review
    monkeypatch.setattr(engine, "MAX_RUN_TOKENS", 59_100 + 7 * ai_mod.MAX_OUTPUT_TOKENS)
    with pytest.raises(engine.TeamFailure, match="resource_budget"):
        run_reporting(ai_mod.MAX_OUTPUT_TOKENS - 1)


def test_the_team_is_told_when_only_a_title_came_back_and_never_sees_an_index_id():
    lit = FakeLit()
    lit.hits = hits(3, title_only={3})
    _result, ai, _lit, _ = run_team(replies(), lit=lit)
    for call in ai.calls:
        shown = data_of(call)["evidence"]
        assert [set(e) for e in shown] == [{"id", "title", "journal", "year", "excerpt"}] * 2 + [
            {"id", "title", "journal", "year", "excerpt", "note"}]
        assert shown[2]["excerpt"] == "" and shown[2]["note"] == (
            "Only the title was retrieved. Do not state what this paper found. Never cite it alone: a sentence "
            "that names it must also name a paper whose excerpt is given.")
        assert "synthetic:" not in call["messages"][1]["content"]


# ---------------------------------------------------------------------------
# 3. A turn that fails. Seen (deploy/ai_selfcheck.py, before the reply caps
# were fixed): one refused reply at the first turn ended every review. Nothing
# was asked again, although the swarm asks once more (ERRATA E17), and a slow
# literature search was reported as "unavailable or unconfigured".
# ---------------------------------------------------------------------------
BAD = {"message": "An invented finding [E9].", "citations": ["E9"]}   # a paper that was never supplied


@pytest.mark.parametrize("first,reason,hint", [
    (BAD, "invalid_agent_output", "it named an evidence key that was not supplied"),
    ("not json at all", "invalid_agent_output", "it was not one JSON object"),
    (("truncated",), "ai_truncated", ""), (("timeout",), "ai_timeout", "")])
@pytest.mark.parametrize("turn", [0, 3, 4, 6])
def test_a_turn_is_asked_once_more_and_the_review_finishes(turn, first, reason, hint):
    good = replies()
    result, ai, _lit, _ = run_team(good[:turn] + [first] + good[turn:])
    assert result["status"] == "complete" and len(result["transcript"]) == 7 and result["members_failed"] == []
    assert len(ai.calls) == 8
    assert [a.get("retries", 0) for a in result["roster"]] == [1 if i == turn else 0 for i in range(7)]
    again = system_of(ai.calls[turn + 1])
    assert again == system_of(ai.calls[turn]) + engine.retry_note(reason, hint)
    if hint:
        assert f"Your previous reply was not accepted: {hint}." in again
    assert "E9" not in json.dumps(result) and "RAW-REPLY" not in json.dumps(result)


@pytest.mark.parametrize("lost", [0, 1, 2])
def test_one_reader_lost_twice_is_reported_and_the_review_carries_on(lost):
    good = replies()
    result, ai, _lit, snapshots = run_team(good[:lost] + [BAD, ("timeout",)] + good[lost + 1:])
    assert result["status"] == "complete" and result["final"]["text"]
    assert len(result["transcript"]) == 6 and len(ai.calls) == 8
    member = result["roster"][lost]
    assert member["status"] == "failed" and member["retries"] == 2
    assert member["error_code"] == "ai_timeout" and member["error"] == "did not answer in time, twice"
    assert result["members_failed"] == [{"id": member["id"], "speaker": member["speaker"], "role": member["role"],
                                        "error_code": "ai_timeout", "error": "did not answer in time, twice"}]
    assert member["id"] not in [m["id"] for m in result["transcript"]]
    assert [a["status"] for i, a in enumerate(result["roster"]) if i != lost] == ["done"] * 6
    # everyone after the lost reader is told, by name, that a statement is missing
    for call in ai.calls[lost + 2:]:
        assert data_of(call)["members_missing"] == [f"{member['speaker']} did not answer in time, twice"]
    assert "members_missing" not in data_of(ai.calls[0])
    # no snapshot ever shows the lost reader as done, or the review as waiting on it
    assert all(s["roster"][lost]["status"] in ("waiting", "reading", "failed") for s in snapshots)


def test_a_member_asked_again_is_told_which_rule_its_reply_broke():
    """Seen: a checker left out a required field, was told only that its reply
    "broke a rule", left it out again, and the review was lost."""
    good = replies()
    cases = [
        (4, {k: v for k, v in good[4].items() if k != "attempted_refutation"}, '"attempted_refutation":true was missing'),
        (5, dict(good[5], grade="high"), '"grade" must be "moderate", "low" or "very_low"'),
        (5, dict(good[5], approve="yes"), '"approve" must be true or false'),
        (4, dict(good[4], issues=[good[4]["issues"][0]] * 5), '"issues" must be a list of at most 4 objects'),
        (0, dict(good[0], message="See https://example.test [E1]."), "it contained a link"),
        (0, dict(good[0], message="A long made-up sentence [E1]. " * 120), "a text was longer than its limit"),
        (1, dict(good[1], citations=[]), 'the "citations" list was missing, empty'),
        (2, dict(good[2], message="As shown [12] in the paper [E1]."), "a square bracket held something other than evidence keys"),
        (3, dict(good[3], message=""), "a required text field was missing or empty"),
    ]
    for turn, bad, hint in cases:
        result, ai, *_ = run_team(good[:turn] + [bad] + good[turn:])
        assert result["status"] == "complete", hint
        assert f"Your previous reply was not accepted: {hint}" in system_of(ai.calls[turn + 1]), hint
    # the hint is for the model only: it is fixed text, and it is not stored
    assert not hasattr(engine.TeamFailure("invalid_agent_output"), "detail")
    assert "not accepted" not in json.dumps(result)
    refuter = next(c for c in ai.calls if c["purpose"] == "lit.team_refuter")
    assert 'You MUST include "attempted_refutation":true' in system_of(refuter)


def test_a_second_lost_reader_ends_the_review_under_the_name_of_what_happened():
    good = replies()
    with pytest.raises(engine.TeamFailure, match="ai_truncated"):
        run_team([BAD, BAD, good[1], ("truncated",), ("truncated",)] + good[3:])


@pytest.mark.parametrize("turn,code", [(3, "invalid_agent_output"), (4, "invalid_agent_output"),
                                       (5, "invalid_agent_output"), (6, "invalid_agent_output")])
def test_the_summary_writer_and_the_two_checkers_are_not_optional(turn, code):
    good = replies()
    ai = FakeAI()
    for item in good[:turn] + [BAD, BAD] + good[turn + 1:]:
        ai.add_script(json.dumps(item))
    lit = FakeLit()
    lit.hits = hits()
    payload: dict = {}
    with pytest.raises(engine.TeamFailure, match=code):
        engine.TeamRunner(ai=ai, lit=lit).run("u_synthetic", redact_query(QUESTION), payload)
    assert len(ai.calls) == turn + 2, "asked once more, then nothing further"
    assert payload.get("final") is None and len(payload["transcript"]) == turn


def test_an_outage_is_not_asked_again_and_tokens_of_a_refused_reply_still_count(monkeypatch):
    ai = FakeAI()
    ai.fail_next = True
    lit = FakeLit()
    lit.hits = hits()
    with pytest.raises(engine.TeamFailure, match="gate_unavailable"):
        engine.TeamRunner(ai=ai, lit=lit).run("u_synthetic", redact_query(QUESTION), {})
    assert len(ai.calls) == 1
    # a refused reply is paid for: it counts against the run's budget
    monkeypatch.setattr(engine, "MAX_RUN_TOKENS", 100)
    spend = FakeAI()
    spend.add_script(json.dumps(BAD), tokens_in=40, tokens_out=40)
    spend.add_script(json.dumps(replies()[0]), tokens_in=40, tokens_out=40)
    with pytest.raises(engine.TeamFailure, match="resource_budget"):
        engine.TeamRunner(ai=spend, lit=lit).run("u_synthetic", redact_query(QUESTION), {})
    assert len(spend.calls) == 2


def test_a_revoked_consent_is_not_retried_around():
    state = {"checks": 0}

    def check():
        state["checks"] += 1
        if state["checks"] == 3:       # start, the first turn, then between its two attempts
            raise engine.TeamFailure("consent_revoked")
    with pytest.raises(engine.TeamFailure, match="consent_revoked"):
        run_team([BAD] + replies(), check=check)


def test_a_slow_paper_search_is_tried_once_more_and_then_named_as_slow(monkeypatch):
    lit = FakeLit()
    lit.hits = hits()
    real, calls = lit.search, []

    def slow_once(query, **kw):
        calls.append(query)
        if len(calls) == 1:
            raise AITimeout("literature took too long")
        return real(query, **kw)
    monkeypatch.setattr(lit, "search", slow_once)
    result, _ai, _lit, _ = run_team(replies(), lit=lit)
    assert result["status"] == "complete" and len(calls) == 2

    def always_slow(query, **kw):
        calls.append(query)
        raise AITimeout("literature took too long")
    calls.clear()
    monkeypatch.setattr(lit, "search", always_slow)
    with pytest.raises(engine.TeamFailure, match="litsearch_timeout"):
        run_team(replies(), lit=lit)
    assert len(calls) == 2
    assert engine.REASONS["litsearch_timeout"].startswith("The paper search took too long")
    assert "unavailable" not in engine.REASONS["litsearch_timeout"]


# ---------------------------------------------------------------------------
# 4. The answer. Seen in four of four real reviews: strength of evidence "low"
# whatever the grader said (it needed "no issues at all", and the checkers are
# told never to leave issues empty); half the listed objections were the
# second checker repeating the first almost word for word; every objection was
# shown as open although the final summary had been rewritten to answer them;
# the first checker's "statement" was the draft copied back; and the summary
# read "No dedicated metformin CVOT was identified".
# ---------------------------------------------------------------------------
def test_strength_follows_the_grader_when_both_checkers_let_the_summary_stand():
    result, *_ = run_team(replies(grade="moderate"))
    assert result["consensus"] is True and len(result["final"]["dissent"]) == 2
    assert result["final"]["confidence"] == "moderate" and result["final"]["grade"] == "moderate"
    low, *_ = run_team(replies(grade="low"))
    assert low["final"]["confidence"] == "low" and low["status"] == "complete"
    split, *_ = run_team(replies(approve=(False, True), grade="moderate"))
    assert split["status"] == "no_consensus" and split["final"]["confidence"] == "low"
    assert split["final"]["grade"] == "moderate", "the grade is reported as given; the label is capped"
    weak, *_ = run_team(replies(grade="very_low"))
    assert weak["status"] == "no_consensus" and weak["final"]["confidence"] == "low"


def test_every_objection_is_kept_and_a_repeated_one_is_marked_not_removed():
    repeat = "The excerpt does not state how the people in this study were chosen [E1]."   # ISSUE_A, reworded
    result, *_ = run_team(replies(issues=((ISSUE_A, ISSUE_B), (repeat, "A different point about dose [E2]."))))
    dissent = result["final"]["dissent"]
    assert [(d["n"], d["speaker"], d["same_as"]) for d in dissent] == [
        (1, "Thorn", None), (2, "Thorn", None), (3, "Flint", 1), (4, "Flint", None)]
    assert [d["message"] for d in dissent] == [ISSUE_A, ISSUE_B, repeat, "A different point about dose [E2]."]
    # one critic saying a thing twice is not "also raised by"
    own, *_ = run_team(replies(issues=((ISSUE_A, ISSUE_A), ())))
    assert [d["same_as"] for d in own["final"]["dissent"]] == [None, None]


def test_the_summary_writer_gets_the_objections_numbered_and_says_what_the_papers_do_not_show():
    result, ai, *_ = run_team(replies(revision={"not_shown": "The excerpts do not say how long the made-up benefit "
                                                             "lasts [E2].", "addressed": [1, 2]}))
    assert data_of(ai.calls[6])["open_issues"] == [{"n": 1, "from": "Thorn", "message": ISSUE_A},
                                                   {"n": 2, "from": "Flint", "message": ISSUE_B}]
    assert "open_issues" not in data_of(ai.calls[5])
    assert result["final"]["not_shown"] == "The excerpts do not say how long the made-up benefit lasts [E2]."
    # Whether the summary dealt with an objection is not recorded: asked, the
    # real models said "all of them" in six reviews of six. Every objection stays.
    assert [set(d) for d in result["final"]["dissent"]] == [{"speaker", "role", "message", "citations", "n", "same_as"}] * 2
    assert "addressed" not in result["transcript"][6] and '"addressed"' not in system_of(ai.calls[6])
    # the extra is optional, and a bad one is dropped rather than repaired or fatal
    plain, *_ = run_team(replies())
    assert plain["final"]["not_shown"] == "" and plain["status"] == "complete"
    for bad in ("See https://example.test/paper", "You should stop your tablets [E1].", "x" * 2000, 7, "About [E9]."):
        dropped, *_ = run_team(replies(revision={"not_shown": bad}))
        assert dropped["status"] == "complete" and dropped["final"]["not_shown"] == ""
        assert len(dropped["final"]["dissent"]) == 2


def test_a_statement_about_the_papers_names_a_paper_in_its_text():
    """Seen in two of ten real reviews once the summary was asked for in
    everyday words: a final summary with a citation list and no key in it."""
    evidence = engine.evidence_from_hits(hits(3))
    team = engine.select_team(redact_query(QUESTION))
    bare = json.dumps({"message": "The papers do not say which treatment works better.", "citations": ["E1"]})
    for index in (0, 1, 2, 3, 6):
        with pytest.raises(engine.TeamFailure, match="invalid_agent_output"):
            engine.parse_message(bare, team[index], evidence)
    # a checker's verdict on the draft needs no key of its own
    verdict = {"message": "The draft is accurate and cautious.", "citations": ["E1"], "approve": True,
               "challenge": "Could chance explain the result [E1]?", "issues": [], "attempted_refutation": True}
    assert engine.parse_message(json.dumps(verdict), team[4], evidence)["message"] == "The draft is accurate and cautious."
    # ... and a summary writer that forgets them is asked again, like any refused turn
    good = replies()
    result, ai, *_ = run_team(good[:6] + [json.loads(bare)] + good[6:])
    assert result["status"] == "complete" and result["roster"][6]["retries"] == 1 and len(ai.calls) == 8
    assert "Your previous reply was not accepted: the message named no evidence key." in system_of(ai.calls[7])
    assert re.search(r"\[E\d\]", result["final"]["text"])


def test_the_checkers_are_not_asked_for_a_summary_and_the_writers_are_asked_for_plain_words():
    _result, ai, *_ = run_team(replies(), question="What are the treatments for carpal tunnel syndrome?")
    systems = [system_of(c) for c in ai.calls]
    for index in (4, 5):
        assert 'For you, "message" is your verdict on the draft' in systems[index]
        assert "do NOT repeat or rewrite the draft" in systems[index]
    for index in (3, 6):
        assert "Write for a reader with no medical training" in systems[index]
        assert "every abbreviation spelled out" in systems[index]
    assert not any("no medical training" in systems[i] for i in (0, 1, 2, 4, 5))
    assert "no lists, no bullet marks" in systems[3] and "no lists, no bullet marks" in systems[6]
    assert "Keep the evidence keys" in systems[3] and "Keep the evidence keys" in systems[6]
    assert '"not_shown"' in systems[6] and '"open_issues"' in systems[6]
    # the revision is told the room it really has, so it does not think itself out of its budget
    assert engine.MESSAGE_TARGET < engine.REVISION_TARGET < engine.REVISION_CAP
    assert f'"message" may be up to {engine.REVISION_TARGET} characters' in systems[6]
    assert not any('"not_shown"' in systems[i] for i in range(6))
    # what the reader asked for reaches every member as a fixed sentence
    wants = "which treatments there are and how well they work"
    for call in ai.calls:
        assert f"The reader wants to know: {wants}." in system_of(call)
        assert data_of(call)["question_focus"] == [wants]
        assert data_of(call)["safe_concept_query"] == "carpal tunnel syndrome; treatment"
    _plain, ai, *_ = run_team(replies())
    assert all("The reader wants to know" not in system_of(c) for c in ai.calls)


def test_the_question_itself_still_never_reaches_a_model_or_the_literature_service(harness):
    c = harness.login()
    harness.fake_lit.hits = hits()
    for reply in replies():
        harness.fake_ai.add_script(json.dumps(reply))
    question = ("Name: XQPRIVATE-ALICE; DOB: 1954-07-23; MRN: 12344321;\n"
                "My neighbour Xqprivatebob says surgery is better than a steroid injection for carpal tunnel syndrome?")
    run = wait(c, c.post(PREFIX, json={"question": question}).json()["data"]["id"])
    assert run["status"] == "complete" and run["question"] == question
    assert harness.fake_lit.calls[0]["query"] == run["safe_query"] == (
        "corticosteroid; carpal tunnel syndrome; surgery; injection; comparative effectiveness")
    sent = json.dumps(harness.fake_lit.calls + harness.fake_ai.calls)
    for marker in ("XQPRIVATE", "Xqprivatebob", "neighbour", "1954-07-23", "12344321"):
        assert marker not in sent


# ---------------------------------------------------------------------------
# 5. Finding a review again, and stopping one. Seen: the only handle on a
# review was the address of the page. Leave while one ran and the next
# question was refused ("already running") with no way to see or stop it, for
# as long as seven model calls can take; a finished answer could not be found
# again at all.
# ---------------------------------------------------------------------------
def test_the_owner_can_list_reviews_and_find_the_one_still_running(harness):
    c = harness.login()
    assert c.get(PREFIX).json()["data"] == {"runs": [], "active": None, "more": False}
    saved = c.post(PREFIX, json={"question": "A saved question about gout", "draft_only": True}).json()["data"]["id"]
    jobs.stop()
    try:
        running = c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"]
        busy = c.post(PREFIX, json={"question": QUESTION})
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "team_busy"
        listing = c.get(PREFIX)
        assert listing.status_code == 200
        data = listing.json()["data"]
        assert data["active"] == running
        assert [(r["id"], r["status"], r["question"]) for r in data["runs"]] == [
            (running, "queued", QUESTION), (saved, "draft", "A saved question about gout")]
        assert set(data["runs"][0]) == {"id", "status", "created", "updated", "question", "reason", "consensus"}
        # another account sees none of it
        assert harness.login().get(PREFIX).json()["data"] == {"runs": [], "active": None, "more": False}
        assert harness.admin().get(PREFIX).json()["data"]["runs"] == []
    finally:
        for reply in replies():
            harness.fake_ai.add_script(json.dumps(reply))
        jobs.start(harness.app)
        wait(c, running)
    assert c.get(PREFIX).json()["data"]["active"] is None
    assert harness.client.get(PREFIX).status_code == 401


def test_a_review_can_be_stopped_before_it_starts_and_frees_the_place(harness):
    c = harness.login()
    jobs.stop()
    try:
        rid = c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"]
        assert c.post(f"{PREFIX}/{rid}/cancel", headers={"X-BALM-CSRF": ""}).status_code == 403
        stopped = c.post(f"{PREFIX}/{rid}/cancel")
        assert stopped.status_code == 200
        run = stopped.json()["data"]
        assert run["status"] == "draft" and run["reason"] == "cancelled_by_user" and run["final"] is None
        assert run["reason_message"] == "You stopped this review. No answer was produced."
        # stopping again changes nothing, and another account cannot stop it
        assert c.post(f"{PREFIX}/{rid}/cancel").json()["data"] == run
        assert harness.login().post(f"{PREFIX}/{rid}/cancel").status_code == 404
        assert c.post(PREFIX, json={"question": QUESTION, "draft_only": True}).status_code == 201
    finally:
        jobs.start(harness.app)
    time.sleep(0.2)   # the queued job finds the run closed and does nothing
    assert not harness.fake_ai.calls and not harness.fake_lit.calls
    assert c.get(f"{PREFIX}/{rid}").json()["data"] == run
    events = db.get_db().execute(
        "SELECT * FROM audit_log WHERE action='lit.team_answer' AND target_id=?", (rid,)).fetchall()
    assert len(events) == 1 and json.loads(events[0]["meta_json"])["reason"] == "cancelled_by_user"
    assert audit.verify_chain().ok


def test_a_running_review_that_is_stopped_takes_no_further_turn(harness, monkeypatch):
    c = harness.login()
    harness.fake_lit.hits = hits()
    for reply in replies():
        harness.fake_ai.add_script(json.dumps(reply))
    original, seen = harness.fake_ai.chat, {}

    def chat(*a, **kw):
        result = original(*a, **kw)
        if len(harness.fake_ai.calls) == 2:   # the owner presses Stop while the second member answers
            uid = c.user["id"]
            with db.tx():
                payload = store.get(uid, seen["rid"])
                store.save(uid, seen["rid"], lit_team._fail(payload, "cancelled_by_user"), "draft", finish=True)
        return result
    monkeypatch.setattr(harness.fake_ai, "chat", chat)
    jobs.stop()
    seen["rid"] = c.post(PREFIX, json={"question": QUESTION}).json()["data"]["id"]
    jobs.start(harness.app)
    run = wait(c, seen["rid"])
    time.sleep(0.2)
    assert run["status"] == "draft" and run["reason"] == "cancelled_by_user" and run["final"] is None
    assert len(harness.fake_ai.calls) == 2, "the reply in flight is dropped and no later member is asked"
    assert [m["id"] for m in run["transcript"]] == ["specialist_a"]
    assert c.get(f"{PREFIX}/{seen['rid']}").json()["data"] == run, "the worker's own close does not overwrite it"
    assert c.post(PREFIX, json={"question": QUESTION, "draft_only": True}).status_code == 201


# ---------------------------------------------------------------------------
# 6. The page and the engine say the same thing. Seen: the page printed role
# codes and the engine's wording ("local inference gate", "egress allowlist",
# "privacy filtering"), and nothing tied the two together.
# ---------------------------------------------------------------------------
JARGON = re.compile(r"gate\b|egress|allowlist|redact|privacy filtering|unconfigured|endpoint|token|bounded|"
                    r"background task|inference|litsearch|encrypted", re.I)


def page_object(name: str) -> dict[str, str]:
    page = (ROOT / "static/shell/lit_team.js").read_text(encoding="utf-8")
    block = re.search(r"const " + name + r" = Object\.freeze\(\{(.*?)\n\}\);", page, re.S).group(1)
    return {k: v.replace("\\'", "'").replace("’", "'")
            for k, v in re.findall(r"^\s*([a-z_]+): '((?:[^'\\]|\\.)*)',?$", block, re.M)}


def test_every_reason_a_review_can_stop_for_is_plain_and_the_page_uses_the_same_words():
    for code, sentence in engine.REASONS.items():
        if code == "none":
            continue
        assert not JARGON.search(sentence), code
        assert sentence.endswith(".") and len(sentence) > 30, code
        assert engine.TeamFailure(code).reason == code
    on_page = page_object("REASONS")
    assert set(on_page) == set(engine.REASONS) - {"none", "ai_timeout", "ai_truncated"}
    for code, sentence in on_page.items():
        assert sentence.startswith(engine.REASONS[code]), code   # the page may add a hint after the same sentence
    assert set(page_object("MEMBER_ERRORS")) == set(engine.MEMBER_ERRORS) == set(engine.RETRYABLE)
    for code, words in page_object("MEMBER_ERRORS").items():
        assert words == engine.MEMBER_ERRORS[code]


def test_the_page_has_plain_words_for_every_member_the_engine_can_seat():
    page = (ROOT / "static/shell/lit_team.js").read_text(encoding="utf-8")
    areas = re.search(r"const AREAS = Object\.freeze\(\{(.*?)\}\);", page, re.S).group(1)
    tasks = re.search(r"const TASKS = Object\.freeze\(\{(.*?)\}\);", page, re.S).group(1)
    roles = {role for pair in engine.SPECIALISTS.values() for role in pair}
    for role in roles:
        assert re.search(r"\b" + role + r":", areas), role
    team = engine.select_team(redact_query(QUESTION))
    for agent in team[2:]:
        assert re.search(r"\b" + agent.id + r":", tasks), agent.id
    assert {a.id for a in team[:3]} == set(engine.READERS)
    # every state a roster entry can be left in has words on the page
    for state in ("waiting", "reading", "done", "failed"):
        assert f"'{state}'" in page or state == "waiting", state
