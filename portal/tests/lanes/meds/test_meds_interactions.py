"""The Medications interaction check (balm/lanes/meds/interactions.py)
through the real harness, with a fake lookup gateway, literature service and
reasoning model (meds_fakes.py). Invented medicines only.

Covers: name resolution by lookup, what may leave BALM, the citation guard,
"nothing found" wording, partial failure, the day cache, the consent gate and
the local-only fallback, and the out-of-date mark."""
from __future__ import annotations

import json
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import db as db_mod
from balm.core import weblookup
from balm.lanes.meds import LANE, interactions as ix
from balm.lanes.meds import routes as meds_routes

import meds_fakes as mf

BASE = ("store", "ai_processing", "literature")
SCOPE = ix.LOOKUP_SCOPE


@pytest.fixture()
def fakes(harness, monkeypatch):
    mf.offer_scope(monkeypatch)
    return mf.install(harness, monkeypatch)


@pytest.fixture()
def person(harness, fakes):
    """Someone who allowed everything the web check needs."""
    ac = harness.login("member", consents=BASE)
    mf.allow(ac, SCOPE)
    return ac


def two_meds(ac):
    """Brandolex (newer, so first in the list) and Zytoquixinamine."""
    mf.add_med(ac, "Zytoquixinamine", start_day="2026-01-05")
    mf.add_med(ac, "Brandolex 5 mg tablets", start_day="2026-02-01")


def last_of(ac) -> dict:
    return ac.get("/api/meds/interactions").json()["data"]["last"]


# ------------------------------------------------------- name resolution
def test_names_are_resolved_by_lookup_brand_combination_and_shared_ingredient(person, fakes):
    web, _lit, _ai = fakes
    mf.add_med(person, "Zytoquixinamine", start_day="2026-01-05")
    mf.add_med(person, "Duoflex PM (night)", start_day="2026-01-20")
    mf.add_med(person, "Brandolex 5 mg tablets", start_day="2026-02-01")
    job, data = mf.run_check(person)
    assert job["status"] == "done", job
    meds = {m["typed"]: m for m in data["last"]["medicines"]}
    assert meds["Brandolex 5 mg tablets"]["ingredients"] == ["fictamine"]          # brand -> generic
    assert meds["Duoflex PM (night)"]["ingredients"] == ["fictamine", "somnarol"]  # combination -> both
    assert meds["Zytoquixinamine"]["ingredients"] == ["zytoquixinamine"]
    assert all(m["identified"] and m["how"] == "rxnorm" for m in meds.values())
    # the strength, the form and the bracketed remark never reached the lookup
    asked = [c["name"] for c in web.calls if c["source"] == "rxnorm.id"]
    assert asked == ["Brandolex", "Duoflex PM", "Zytoquixinamine"]
    # two products that both contain fictamine: said, from the lookup
    pairs = {p["label"]: p for p in data["last"]["pairs"]}
    both = pairs["Brandolex 5 mg tablets (fictamine) with Duoflex PM (night) (fictamine + somnarol)"]
    assert both["shared"] == ["fictamine"]
    # the label search picked the single-ingredient spelling, not the combination
    assert [c["name"] for c in web.calls if c["source"] == "label"][0] == "FICTAMINE SODIUM"


def test_two_products_with_the_same_ingredient_are_flagged_not_searched_against_themselves(person, fakes):
    web, lit, ai = fakes
    mf.add_med(person, "Fictamine", start_day="2026-01-05")
    mf.add_med(person, "Brandolex", start_day="2026-02-01")
    _job, data = mf.run_check(person)
    (pair,) = data["last"]["pairs"]
    assert pair["shared"] == ["fictamine"] and pair["sources"] == [] and pair["statements"] == []
    assert pair["looked"] == {"labels": "same_ingredient", "web": "same_ingredient", "library": "same_ingredient"}
    assert pair["state"] == "not_checked"       # shown with its "both contain" line, nothing else claimed
    assert not [c for c in web.calls if c["kind"] == "search"] and lit.calls == [] and ai.calls == []
    assert pair["label"] == "Brandolex (fictamine) with Fictamine"


def test_a_name_the_lookup_does_not_know_is_said_and_never_searched(person, fakes):
    web, lit, ai = fakes
    mf.add_med(person, "Zytoquixinamine", start_day="2026-01-05")
    mf.add_med(person, "Nosuchdrugia", start_day="2026-02-01")
    _job, data = mf.run_check(person)
    last = data["last"]
    unknown = next(m for m in last["medicines"] if m["typed"] == "Nosuchdrugia")
    assert unknown["identified"] is False and unknown["how"] == "not_identified"
    assert unknown["ingredients"] == []
    assert any("\"Nosuchdrugia\" could not be identified by the name lookup" in n for n in last["notes"])
    # only the name lookup ever saw it: no label fetch, no web search
    seen = [c for c in web.calls if "nosuchdrugia" in c["wire"].casefold()]
    assert [c["source"] for c in seen] == ["rxnorm.id"]
    assert not [c for c in web.calls if c["kind"] == "search"]
    pair = last["pairs"][0]
    assert pair["looked"]["web"] == "not_identified"
    assert pair["looked"]["library"] == "none"      # the local library was still asked, as typed
    assert lit.calls[0]["query"] == "Nosuchdrugia zytoquixinamine"
    assert ai.calls == []


def test_text_that_is_not_a_medicine_name_is_not_sent_anywhere(person, fakes):
    web, lit, ai = fakes
    two_meds(person)
    mf.add_med(person, "blue pills from the visit on 2026-01-05 ask about refill", start_day="2026-03-01")
    _job, data = mf.run_check(person)
    last = data["last"]
    odd = next(m for m in last["medicines"] if m["typed"].startswith("blue pills"))
    assert odd["how"] == "not_sent" and not odd["identified"]
    # a medicine left out of the check is a problem: the check is partial (ERRATA E41)
    assert any("does not look like the name of a medicine" in n for n in last["problems"])
    assert last["status"] == "partial"
    everything = (web.sent() + " ".join(c["query"] for c in lit.calls) + ai.prompt_text()).casefold()
    for word in ("blue", "visit", "refill", "2026-01-05"):
        assert word not in everything
    assert len(last["pairs"]) == 1                  # it is in no pair


def test_a_product_with_many_ingredients_is_checked_under_its_own_name(person, fakes):
    web, _lit, _ai = fakes
    mf.add_med(person, "Zytoquixinamine", start_day="2026-01-05")
    mf.add_med(person, "Megavit", start_day="2026-02-01")
    _job, data = mf.run_check(person)
    mega = next(m for m in data["last"]["medicines"] if m["typed"] == "Megavit")
    assert mega["many_ingredients"] == 6 and mega["ingredients"] == ["Megavit"]
    assert [c["names"] for c in web.calls if c["kind"] == "search"] == [["Megavit", "zytoquixinamine"]]


# ------------------------------------------------------ what may leave BALM
def test_only_medicine_names_leave(harness, fakes):
    web, lit, ai = fakes
    ac = harness.login("member", consents=BASE, email="patricia.example@example.test")
    mf.allow(ac, SCOPE)
    mf.add_med(ac, "Zytoquixinamine", start_day="2026-01-05", dose="7 mg",
               schedule="SECRETSCHEDULE every morning", notes="SECRETNOTE for my diabetes",
               prescriber_id="dr-secret-id")
    mf.add_med(ac, "Brandolex", start_day="2026-02-01", notes="SECRETNOTE two")
    mf.add_med(ac, "Patricia", start_day="2026-03-01")     # the person's own name typed as a medicine
    job, data = mf.run_check(ac, extras=["Moonleaf"])
    assert job["status"] == "done", job
    left = web.sent()
    library = " ".join(c["query"] for c in lit.calls)
    prompt = ai.prompt_text()
    for secret in ("SECRETNOTE", "SECRETSCHEDULE", "diabetes", "dr-secret-id", "7 mg", "2026-01-05",
                   "Patricia", "patricia", "example.test", ac.user["id"], "Test member"):
        assert secret not in left, secret
        assert secret not in library, secret
        assert secret not in prompt, secret
    own = next(m for m in data["last"]["medicines"] if m["typed"] == "Patricia")
    assert own["how"] == "not_sent"
    # a web search carries confirmed names and the fixed word, nothing else
    searches = [c for c in web.calls if c["kind"] == "search"]
    assert searches
    confirmed = {"fictamine", "zytoquixinamine", "moonleaf extract"}
    for call in searches:
        assert set(call["names"]) <= confirmed and call["words"] == ["interaction"]
        assert call["wire"] == " ".join(call["names"]) + " interaction"
    # a fetch goes to a fixed public source about one medicine name
    for call in web.calls:
        if call["kind"] == "fetch":
            assert call["source"] in weblookup.FETCH_SOURCES
            assert call["wire"].startswith(("https://rxnav.nlm.nih.gov/", "https://api.fda.gov/",
                                            "https://connect.medlineplus.gov/", "https://medlineplus.gov/"))
    # the local library is asked for the two names and nothing else
    assert sorted(c["query"] for c in lit.calls) == sorted([
        "fictamine zytoquixinamine", "fictamine moonleaf extract", "zytoquixinamine moonleaf extract"])
    assert {c["purpose"] for c in lit.calls} == {"meds_interactions"} and {c["k"] for c in lit.calls} == {10}
    # the model is the reasoning model, given names and excerpts only
    assert ai.calls and all(c["role"] == "reason" and c["json_mode"] for c in ai.calls)


def test_the_engine_cannot_search_for_a_name_the_lookup_did_not_confirm(harness, fakes):
    web, _lit, _ai = fakes
    checker = ix.Checker(user_id="u", mode="web", ai=None, lit=None, web=web, cache=None, today="2026-11-10")
    typed = weblookup.candidate_name("Brandolex")
    with pytest.raises(weblookup.QueryRefused):
        checker._search(typed, weblookup.resolved_name("zytoquixinamine"))
    with pytest.raises(weblookup.QueryRefused):
        checker._search("free text about a person", "zytoquixinamine")
    assert web.calls == []


# ---------------------------------------------------------- citation guard
SOURCES = {
    "S1": {"text": "Synthetic label text. Avoid the combination or monitor closely for unusual bruising."},
    "S2": {"text": "Invented page: listed as a major interaction in 12 of 40 invented reports."},
    "S3": {"text": "An excerpt that belongs to another pair. It says contraindicated."},
}


def guard(statements, allowed=("S1", "S2")):
    return ix.guard_statements(statements, list(allowed), SOURCES)


def test_guard_drops_statements_without_a_retrieved_source():
    kept, dropped = guard([
        {"kind": "what", "text": "Cited and kept.", "sources": ["S1"]},
        {"kind": "what", "text": "No source at all.", "sources": []},
        {"kind": "watch", "text": "Source field missing."},
        {"kind": "ask", "text": "Cites something never retrieved.", "sources": ["S99"]},
        {"kind": "what", "text": "Cites another pair's excerpt.", "sources": ["S3"]},
        {"kind": "what", "text": "One good and one foreign cite.", "sources": ["S9", "[S2]"]},
        {"kind": "verdict", "text": "An unknown kind.", "sources": ["S1"]},
        {"kind": "what", "text": "", "sources": ["S1"]},
    ])
    assert [(s["text"], s["sources"]) for s in kept] == [
        ("Cited and kept.", ["S1"]), ("One good and one foreign cite.", ["S2"])]
    assert dropped == {"uncited": 2, "foreign": 2, "unsupported": 0, "malformed": 2, "reassuring": 0}


def test_guard_never_lets_a_combination_be_called_safe_even_when_a_source_does():
    sources = {"S1": {"text": "Invented blog text: Fictamine + zytoquixinamine. Safe. No documented interactions."}}
    kept, dropped = ix.guard_statements([
        {"kind": "what", "text": "One source says there are no documented interactions.", "sources": ["S1"]},
        {"kind": "seriousness", "text": "The source uses the words \"safe\" and \"no documented interactions\".",
         "sources": ["S1"]},
        {"kind": "what", "text": "The source says the two can be taken together safely.", "sources": ["S1"]},
        {"kind": "watch", "text": "The source says it is not safe to drive after taking both.", "sources": ["S1"]},
    ], ["S1"], sources)
    assert [s["text"] for s in kept] == ["One source says there are no documented interactions.",
                                         "The source says it is not safe to drive after taking both."]
    assert dropped["reassuring"] == 2


def test_guard_keeps_seriousness_only_in_the_sources_own_words():
    kept, dropped = guard([
        {"kind": "seriousness", "text": "The label says to avoid the combination or monitor closely.", "sources": ["S1"]},
        {"kind": "seriousness", "text": "This combination is contraindicated.", "sources": ["S1"]},      # S1 never says so
        {"kind": "seriousness", "text": "It is a severe, life-threatening interaction.", "sources": ["S2"]},
        {"kind": "seriousness", "text": "Risk score 8 out of 10.", "sources": ["S2"]},                 # an invented number
        {"kind": "seriousness", "text": "Listed as major in 12 of 40 reports.", "sources": ["S2"]},
        {"kind": "seriousness", "text": "The sources do not say how serious this is.", "sources": ["S1"]},
    ])
    assert [s["text"] for s in kept] == [
        "The label says to avoid the combination or monitor closely.",
        "Listed as major in 12 of 40 reports.",
        "The sources do not say how serious this is."]
    assert dropped["unsupported"] == 3
    assert not any(isinstance(v, (int, float)) and k not in ("kind",) for s in kept for k, v in s.items()), \
        "a kept statement carries no score field"


def test_guard_orders_by_kind_and_keeps_three_of_each():
    raw = [{"kind": "ask", "text": "Ask about bruising.", "sources": ["S1"]}]
    # (no digits: every statement's numbers must be in its sources, ERRATA E41)
    raw += [{"kind": "what", "text": f"Point {n}.", "sources": ["S1"]} for n in "abcde"]
    kept, _dropped = guard(raw)
    assert [s["kind"] for s in kept] == ["what", "what", "what", "ask"]
    assert ix.parse_writeup("not json at all") == {}
    assert ix.parse_writeup('```json\n{"pairs": [{"pair": "P1", "statements": [{"kind": "what"}]}]}\n```') \
        == {"P1": [{"kind": "what"}]}


def test_statements_reach_the_person_only_with_their_sources(person, fakes):
    _web, _lit, ai = fakes
    two_meds(person)
    ai.extra["P1"] = [
        {"kind": "seriousness", "text": "The page lists it as a major interaction.", "sources": ["S3"]},
        {"kind": "seriousness", "text": "It is contraindicated.", "sources": ["S3"]},
        {"kind": "watch", "text": "Watch for unusual bruising.", "sources": ["S1", "S3"]},
        {"kind": "ask", "text": "From memory: ask about your liver.", "sources": []},
        {"kind": "what", "text": "Cites an excerpt that was never retrieved.", "sources": ["S41"]},
    ]
    _job, data = mf.run_check(person)
    last = data["last"]
    pair = last["pairs"][0]
    assert pair["state"] == "written"
    assert [(s["kind"], s["sources"]) for s in pair["statements"]] == [
        ("what", ["S1"]), ("seriousness", ["S3"]), ("watch", ["S1", "S3"])]
    assert pair["dropped"] == {"uncited": 1, "foreign": 1, "unsupported": 1, "malformed": 0, "reassuring": 0}
    for st in pair["statements"]:                       # every cite is an excerpt retrieved for this pair
        assert st["sources"] and set(st["sources"]) <= set(pair["sources"])
    # each source says what it is, where it is and when it was retrieved
    s1, s2, s3 = (last["sources"][k] for k in ("S1", "S2", "S3"))
    assert s1["kind"] == "label" and s1["title"] == "Fictamine sodium label (FDA): Drug interactions"
    assert s1["url"] == "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=" + mf.SET_ID
    assert "zytoquixinamine with fictamine sodium raised fictamine levels" in s1["text"]
    assert s2["title"] == "Zytoquixinamine label (FDA): Ask a doctor or pharmacist before use"
    assert s2["url"].startswith("https://dailymed.nlm.nih.gov/dailymed/search.cfm?")
    assert s3["kind"] == "web" and s3["url"] == "https://drugs.example.test/fictamine-zytoquixinamine"
    assert {s["retrieved"] for s in last["sources"].values()} == {last["day"]}
    assert len(pair["sources"]) == 3, "the page that names only one of the two is not evidence for the pair"
    assert last["disclaimer"] == ix.DISCLAIMER and "not medical advice" in last["disclaimer"]
    # the model saw the excerpts and the pair, under the reasoning role
    prompt = ai.prompt_text()
    # the model is given the names the check used, not the words as typed (ERRATA E41)
    assert "PAIR P1: Brandolex (fictamine) with Zytoquixinamine" in prompt
    assert "5 mg tablets" not in prompt
    assert "[S1] Fictamine sodium label (FDA): Drug interactions" in prompt
    assert ix.OUTPUT_CONTRACT in prompt


# ------------------------------------------------------------ no evidence
def test_a_pair_with_no_evidence_never_reaches_the_model_and_is_not_called_safe(person, fakes):
    web, lit, ai = fakes
    mf.add_med(person, "Zytoquixinamine", start_day="2026-01-05")
    mf.add_med(person, "Calmora", start_day="2026-02-01")
    job, data = mf.run_check(person)
    assert job["status"] == "done"
    last = data["last"]
    pair = last["pairs"][0]
    assert pair["state"] == "nothing_found" and pair["statements"] == [] and pair["sources"] == []
    assert pair["looked"] == {"labels": "none", "web": "none", "library": "none"}
    assert ai.calls == [], "nothing to reason about: the model is not asked (and cannot answer from memory)"
    assert last["nothing_found_text"] == "Nothing found in the sources searched. This is not the same as safe."
    assert last["status"] == "complete" and last["model"] == ""
    text = ix.export_text(last).decode()
    assert "Nothing found in the sources searched. This is not the same as safe." in text
    assert "no interaction" not in json.dumps(last).lower()
    assert [c["kind"] for c in web.calls].count("search") == 1 and len(lit.calls) == 1


# -------------------------------------------------------- partial failure
def test_a_failed_web_search_is_named_and_the_rest_still_shows(person, fakes):
    web, lit, _ai = fakes
    two_meds(person)
    web.fail_search = True
    lit.fail = True
    job, data = mf.run_check(person)
    assert job["status"] == "done"
    last = data["last"]
    pair = last["pairs"][0]
    assert last["status"] == "partial"
    assert pair["looked"] == {"labels": "found", "web": "failed", "library": "failed"}
    assert pair["state"] == "written" and {last["sources"][s]["kind"] for s in pair["sources"]} == {"label"}
    assert "The web search did not work for Brandolex 5 mg tablets (fictamine) with Zytoquixinamine." in last["problems"]
    assert "The medical library search did not work for Brandolex 5 mg tablets (fictamine) with Zytoquixinamine." \
        in last["problems"]


def test_a_failed_label_lookup_is_named(person, fakes):
    web, _lit, _ai = fakes
    two_meds(person)
    web.fail_sources = {"label.terms"}
    _job, data = mf.run_check(person)
    last = data["last"]
    assert last["status"] == "partial"
    assert "The label lookup did not work for fictamine." in last["problems"]
    assert "The label lookup did not work for zytoquixinamine." in last["problems"]
    assert last["pairs"][0]["looked"]["labels"] == "not_read"
    assert last["pairs"][0]["state"] == "written"      # the web page still gave a source


def test_a_failed_name_lookup_falls_back_to_the_name_as_typed_without_the_web(person, fakes):
    web, _lit, _ai = fakes
    two_meds(person)
    web.fail_sources = {"rxnorm.id"}
    _job, data = mf.run_check(person)
    last = data["last"]
    assert {m["how"] for m in last["medicines"]} == {"lookup_failed"}
    assert any("The name lookup did not work for \"Zytoquixinamine\"" in p for p in last["problems"])
    assert not [c for c in web.calls if c["kind"] == "search"], "an unconfirmed name is not searched on the web"
    assert last["status"] == "partial"


def test_three_gateway_failures_in_a_row_stop_the_web_lookups(person, fakes):
    web, _lit, _ai = fakes
    two_meds(person)
    mf.add_med(person, "Calmora", start_day="2026-03-01")
    mf.add_med(person, "Moonleaf", start_day="2026-04-01")
    web.fail_all = True
    _job, data = mf.run_check(person)
    last = data["last"]
    assert len(web.calls) == 3, "the fourth name was not even tried"
    assert any("The web lookup stopped answering part-way" in p for p in last["problems"])
    assert {m["how"] for m in last["medicines"]} == {"lookup_failed"}
    assert last["status"] == "partial"                 # the local library still answered
    assert {p["looked"]["library"] for p in last["pairs"]} == {"none"}


def test_when_the_model_does_not_answer_the_sources_are_still_listed(person, fakes):
    _web, _lit, ai = fakes
    two_meds(person)
    ai.fail = "timeout"
    job, data = mf.run_check(person)
    assert job["status"] == "done"
    last = data["last"]
    pair = last["pairs"][0]
    assert len(ai.calls) == 2, "a late answer gets one more try"
    assert pair["state"] == "sources_only" and pair["statements"] == [] and len(pair["sources"]) == 3
    assert pair["writeup"] == "ai_timeout" and last["status"] == "partial"
    assert any(p.startswith("The AI did not write a summary for 1 of 1 combinations that have sources: "
                            "The AI took too long to answer.") for p in last["problems"])


def test_an_answer_with_no_usable_statement_leaves_the_sources_without_a_summary(person, fakes):
    _web, _lit, ai = fakes
    two_meds(person)
    ai.raw = json.dumps({"pairs": [{"pair": "P1", "statements": [
        {"kind": "what", "text": "Everything here is from memory.", "sources": []}]}]})
    _job, data = mf.run_check(person)
    pair = data["last"]["pairs"][0]
    assert pair["state"] == "sources_only" and pair["writeup"] == "nothing_usable"
    assert pair["dropped"]["uncited"] == 1


def test_when_no_lookup_works_the_check_fails_in_plain_words_and_saves_nothing(harness, fakes):
    _web, lit, ai = fakes
    ac = harness.login("member", consents=BASE)
    two_meds(ac)
    lit.fail = True
    job, data = mf.run_check(ac, mode="local")
    assert job["status"] == "failed"
    assert job["error_code"] == "lookups_failed"
    assert job["error"] == "None of the lookups worked, so nothing was checked. Please try again in a few minutes."
    assert data["last"] is None and data["running"] is None
    assert data["failed"]["job_id"] == job["job_id"] and data["failed"]["error"] == job["error"]
    assert ai.calls == []
    lit.fail = False                                  # "try again" works and clears the failure
    job2, data2 = mf.run_check(ac, mode="local")
    assert job2["status"] == "done" and data2["failed"] is None and data2["last"] is not None


def test_failed_job_errors_read_as_sentences():
    assert ix.failure_text("CheckFailed: consent_revoked")[0] == "consent_revoked"
    assert ix.failure_text("AITimeout: gate slow") == ("ai_timeout", "The AI took too long to answer. Please try again.")
    assert ix.failure_text("ConsentRequired: consent required: literature")[0] == "consent_revoked"
    code, words = ix.failure_text("KeyError: 'secret detail'")
    assert code == "error" and "secret detail" not in words


# ------------------------------------------------------------------ cache
def test_lookups_are_cached_for_a_day_in_the_persons_own_store(harness, person, fakes, monkeypatch):
    web, _lit, _ai = fakes
    two_meds(person)
    _job, first = mf.run_check(person)
    n = len(web.calls)
    assert n >= 7 and first["last"]["lookups"]["cached"] == 0
    _job, second = mf.run_check(person)
    assert len(web.calls) == n, "the same day: nothing is asked of the gateway again"
    assert second["last"]["lookups"]["cached"] == n and second["last"]["lookups"]["web_ok"] == 0
    assert second["last"]["pairs"][0]["sources"] == first["last"]["pairs"][0]["sources"]
    # another person's check does not read this person's cache
    other = harness.login("member", consents=BASE)
    mf.allow(other, SCOPE)
    two_meds(other)
    mf.run_check(other)
    assert len(web.calls) == 2 * n
    # a day later the answers are asked for again
    real = ix._utc_now
    monkeypatch.setattr(ix, "_utc_now", lambda: real() + timedelta(hours=25))
    mf.run_check(person)
    assert len(web.calls) == 3 * n


def test_cached_answers_and_saved_checks_are_sealed_at_rest(harness, person, fakes):
    two_meds(person)
    mf.run_check(person)
    con = db_mod.get_db()
    rows = con.execute("SELECT * FROM meds_lookups").fetchall()
    assert rows and {r["user_id"] for r in rows} == {person.user["id"]}
    assert [r["name"] for r in con.execute("PRAGMA table_info(meds_lookups)")] == \
        ["id", "user_id", "tag", "day", "body_enc"]
    assert [r["name"] for r in con.execute("PRAGMA table_info(meds_checks)")] == ["id", "user_id", "day", "body_enc"]
    for table in ("meds_lookups", "meds_checks"):
        for row in con.execute(f"SELECT * FROM {table}").fetchall():
            blob = b" ".join(v if isinstance(v, bytes) else str(v).encode() for v in tuple(row)).lower()
            for word in (b"fictamine", b"zytoquixinamine", b"brandolex", b"interaction"):
                assert word not in blob, (table, word)
            assert len(row["day"]) == 10                       # a day, nothing finer
    stages = [r["progress_stage"] for r in con.execute("SELECT progress_stage FROM jobs WHERE kind=?", (ix.JOB_KIND,))]
    assert stages == ["save"]


# ----------------------------------------------- consent gate + local-only
def test_the_web_lookup_needs_its_own_consent(harness, fakes):
    web, lit, _ai = fakes
    ac = harness.login("member", consents=BASE)            # everything else is allowed
    two_meds(ac)
    state = ac.get("/api/meds/interactions").json()["data"]
    assert state["scope"] == "meds_web_lookup"
    assert state["web"] == {"set_up": True, "reason": "", "offered": True, "consent": False}
    r = ac.post("/api/meds/interactions/check", json={"mode": "web"})
    assert r.status_code == 409
    assert r.json()["error"] == {"code": "consent_required", "message": "meds_web_lookup"}
    assert web.calls == [] and lit.calls == [], "nothing was looked up without the consent"
    mf.allow(ac, SCOPE)
    assert ac.get("/api/meds/interactions").json()["data"]["web"]["consent"] is True
    job, data = mf.run_check(ac, mode="web")
    assert job["status"] == "done" and data["last"]["mode"] == "web" and web.calls


def test_without_the_consent_a_local_check_uses_only_the_library_and_says_so(harness, fakes):
    web, lit, ai = fakes
    ac = harness.login("member", consents=BASE)
    two_meds(ac)
    lit.add("Brandolex", "Zytoquixinamine")
    job, data = mf.run_check(ac, mode="local")
    assert job["status"] == "done"
    last = data["last"]
    assert web.calls == [], "not even the name lookup: nothing leaves BALM"
    assert last["mode"] == "local" and last["lookups"]["web_ok"] == 0
    assert [c["query"] for c in lit.calls] == ["Brandolex Zytoquixinamine"]
    assert {m["how"] for m in last["medicines"]} == {"as_typed"}
    assert all(not m["identified"] and m["label"] == [] for m in last["medicines"])
    assert any(n.startswith("Nothing was sent outside BALM: only its own medical library was searched.")
               for n in last["notes"])
    pair = last["pairs"][0]
    assert pair["looked"] == {"labels": "not_used", "web": "not_used", "library": "found"}
    assert pair["state"] == "written" and last["sources"]["S1"]["kind"] == "paper"
    assert last["sources"]["S1"]["url"] == "https://pubmed.ncbi.nlm.nih.gov/70000001/"
    assert len(ai.calls) == 1


def test_a_whole_abstract_from_the_library_is_read_for_the_names_and_its_excerpt_stays_bounded(harness, fakes):
    """The literature client now hands over a whole passage (up to 4,000
    characters; it used to cut at 512). A paper counts when both medicines are
    named anywhere in it, and what goes to the model and into the saved result
    is still an excerpt of this check's own size, not the whole passage: the
    sentences around the names (ix.PAPER_CHARS for one paper), where the paper
    says what the two do together, and not its opening."""
    from balm.core import ai as ai_mod
    _web, lit, ai = fakes
    ac = harness.login("member", consents=BASE)
    two_meds(ac)
    opening = "BACKGROUND: an invented opening about Brandolex and nothing else. " * 12
    results = "RESULTS: in an invented group Brandolex taken with Zytoquixinamine changed an invented measure. "
    passage = (opening + results * 40)[:ai_mod.LIT_PASSAGE_MAX]
    assert len(passage) == 4000 and "Zytoquixinamine" not in passage[:512]
    lit.add("Brandolex", "Zytoquixinamine", title="An invented study with a plain title", snippet=passage)
    job, data = mf.run_check(ac, mode="local")
    assert job["status"] == "done", job
    last = data["last"]
    pair = last["pairs"][0]
    assert pair["looked"]["library"] == "found" and pair["state"] == "written"
    source = last["sources"]["S1"]
    assert source["kind"] == "paper" and source["text"]
    assert ix.PASSAGE_CHARS < len(source["text"]) <= ix.PAPER_CHARS == 1800
    assert source["text"] in " ".join(passage.split())
    assert "Zytoquixinamine" in source["text"] and "Brandolex" in source["text"], "both medicines are in what is kept"
    assert source["text"].startswith("RESULTS:") and "BACKGROUND" not in source["text"], "not the opening"
    assert len(ai.calls) == 1 and len(ai.prompt_text()) < ix.BATCH_CHARS
    shown = ai.prompt_text().count("RESULTS:")
    assert 10 <= shown <= ix.PAPER_CHARS // len(results) + 1 < 40, "an excerpt is handed to the model, never the whole passage"


FILLER = "An invented sentence about how the invented study was set up and nothing more. "
LONG_ABSTRACT = (
    "BACKGROUND: Brandolex is an invented medicine for an invented condition. " + FILLER * 8
    + "OBJECTIVE: To describe what Zytoquixinamine does to Brandolex in invented volunteers. " + FILLER * 9
    + "METHODS: Invented volunteers took Brandolex alone and then Brandolex with Zytoquixinamine. " + FILLER * 9
    + "RESULTS: With Zytoquixinamine the invented measure of Brandolex rose 2.3-fold. "
    + "Three volunteers reported invented dizziness. "
    + "CONCLUSIONS: Zytoquixinamine raises the invented measure of Brandolex. The authors call the combination "
      "contraindicated in the invented group and advise monitoring closely.")
A_TERMS, B_TERMS = ix.name_terms("Brandolex"), ix.name_terms("Zytoquixinamine")


def test_a_paper_excerpt_keeps_the_sentences_that_name_both_medicines_and_the_later_ones_first():
    assert ix.PAPER_CHARS < len(LONG_ABSTRACT) < 4000 and "contraindicated" not in LONG_ABSTRACT[:2000]
    kept = ix.paper_excerpt(LONG_ABSTRACT, A_TERMS, B_TERMS)
    assert len(kept) <= ix.PAPER_CHARS
    # what the paper found and concluded is there, to its last sentence
    assert "RESULTS: With Zytoquixinamine the invented measure of Brandolex rose 2.3-fold." in kept
    assert kept.endswith("contraindicated in the invented group and advise monitoring closely.")
    # the opening, which names one medicine only, is what gave way
    assert "BACKGROUND" not in kept and kept.startswith("OBJECTIVE: To describe what Zytoquixinamine does")
    assert "METHODS: Invented volunteers took Brandolex alone and then Brandolex with Zytoquixinamine." in kept
    # the paper's own words in the paper's own order, with a mark where something was left out
    parts = kept.split(" … ")
    assert len(parts) == 3 and all(part in LONG_ABSTRACT for part in parts)
    assert [LONG_ABSTRACT.index(part) for part in parts] == sorted(LONG_ABSTRACT.index(part) for part in parts)
    assert all(part.endswith(".") for part in parts), "whole sentences"
    # a tighter limit keeps the end of the paper, where it names both, and whole sentences
    tight = ix.paper_excerpt(LONG_ABSTRACT, A_TERMS, B_TERMS, limit=500)
    assert len(tight) <= 500 and tight.startswith("RESULTS:") and tight.endswith("monitoring closely.")
    assert "…" not in tight
    # sentences that name one medicine are kept only in the room the others leave
    one_only = "Brandolex alone was studied in an invented group and nothing was found. " * 30
    mixed = one_only + "Brandolex taken with Zytoquixinamine changed an invented measure. " + one_only
    assert len(mixed) > 4000
    picked = ix.paper_excerpt(mixed, A_TERMS, B_TERMS)
    assert len(picked) <= ix.PAPER_CHARS and "Brandolex taken with Zytoquixinamine changed" in picked
    assert ix.paper_excerpt(mixed, A_TERMS, B_TERMS, limit=700).count("Zytoquixinamine") == 1


def test_a_paper_excerpt_keeps_a_short_passage_whole_and_gives_the_opening_when_no_name_is_in_it():
    short = "Synthetic abstract: Brandolex with Zytoquixinamine changed an invented measure.  It was small."
    assert ix.paper_excerpt(short, A_TERMS, B_TERMS) == " ".join(short.split())
    fits = (FILLER * 22).strip()
    assert ix.PASSAGE_CHARS < len(fits) <= ix.PAPER_CHARS and ix.paper_excerpt(fits, A_TERMS, B_TERMS) == fits
    assert ix.paper_excerpt("", A_TERMS, B_TERMS) == "" and ix.paper_excerpt(None, A_TERMS, B_TERMS) == ""
    # the title named the medicines and this long passage names neither: its opening, in whole sentences
    nameless = ix.paper_excerpt(FILLER * 50, A_TERMS, B_TERMS)
    assert 0 < len(nameless) <= ix.PASSAGE_CHARS and nameless.endswith("nothing more.")
    assert (FILLER * 50).startswith(nameless)
    # a passage the client cut in the middle of a sentence does not end the excerpt on the broken piece
    cut = (LONG_ABSTRACT + " " + "Brandolex with Zytoquixinamine was then studied again in an invented way. " * 30)[:4000]
    assert not cut.endswith(".")
    assert ix.paper_excerpt(cut, A_TERMS, B_TERMS).endswith("in an invented way.")
    # label excerpts are cut as before: at most three, each ending on a full stop
    label = "Do not take with Zytoquixinamine. It may raise an invented level. Ask a doctor"
    assert ix.passages(label, B_TERMS) == ["Do not take with Zytoquixinamine. It may raise an invented level."]
    assert len(ix.passages("Zytoquixinamine is named here. " * 200, B_TERMS)) == ix.MAX_PASSAGES


def test_what_a_paper_says_past_its_opening_reaches_the_model_and_can_support_a_statement(harness, fakes):
    """The words a seriousness statement needs are in the paper's conclusion,
    2,000 characters in. They are in the excerpt, so the model is shown them
    and the citation guard can hold the statement against them."""
    _web, lit, ai = fakes
    ac = harness.login("member", consents=BASE)
    two_meds(ac)
    lit.add("Brandolex", "Zytoquixinamine", title="An invented study with a plain title", snippet=LONG_ABSTRACT)
    ai.extra["P1"] = [
        {"kind": "seriousness", "text": "The paper calls the combination contraindicated in its group.", "sources": ["S1"]},
        {"kind": "seriousness", "text": "The paper reports a 2.3-fold rise.", "sources": ["S1"]},
        {"kind": "seriousness", "text": "The paper calls it fatal in 9 of 10.", "sources": ["S1"]},   # it does not
    ]
    job, data = mf.run_check(ac, mode="local")
    assert job["status"] == "done", job
    pair = data["last"]["pairs"][0]
    text = data["last"]["sources"]["S1"]["text"]
    assert "contraindicated" in text and "2.3-fold" in text and len(text) <= ix.PAPER_CHARS
    assert "contraindicated in the invented group" in ai.prompt_text()
    assert [s["text"] for s in pair["statements"] if s["kind"] == "seriousness"] == [
        "The paper calls the combination contraindicated in its group.", "The paper reports a 2.3-fold rise."]
    assert pair["dropped"]["unsupported"] == 1


def test_three_long_papers_for_one_pair_stay_inside_one_model_call(harness, fakes):
    from balm.core import ai as ai_mod
    _web, lit, ai = fakes
    ac = harness.login("member", consents=BASE)
    two_meds(ac)
    passage = ("Brandolex taken with Zytoquixinamine changed an invented measure in an invented group. " * 60)[:4000]
    for n in range(5):
        lit.add("Brandolex", "Zytoquixinamine", pmid=f"7000001{n}", title=f"Invented study {n}", snippet=passage)
    job, data = mf.run_check(ac, mode="local")
    assert job["status"] == "done", job
    last = data["last"]
    papers = [s for s in last["sources"].values() if s["kind"] == "paper"]
    assert len(papers) == ix.MAX_PAPERS == 3
    assert all(ix.PASSAGE_CHARS < len(s["text"]) <= ix.PAPER_CHARS for s in papers)
    assert sum(len(s["text"]) for s in papers) <= ix.MAX_PAPERS * ix.PAPER_CHARS < ix.BATCH_CHARS
    assert len(ai.calls) == 1 and len(ai.prompt_text()) < ix.BATCH_CHARS
    assert len(passage) == ai_mod.LIT_PASSAGE_MAX and passage not in ai.prompt_text()


def test_a_server_without_the_web_lookup_says_so_and_falls_back_to_local(harness, fakes):
    web, _lit, _ai = fakes
    web.available = False
    ac = harness.login("member", consents=BASE)
    mf.allow(ac, SCOPE)
    two_meds(ac)
    state = ac.get("/api/meds/interactions").json()["data"]
    assert state["web"]["set_up"] is False
    assert state["web"]["reason"] == "web lookup is not set up on this server"
    r = ac.post("/api/meds/interactions/check", json={"mode": "web"})
    assert r.status_code == 503
    assert r.json()["error"] == {"code": "lookup_unavailable", "message": "web lookup is not set up on this server"}
    job, data = mf.run_check(ac, mode="local")
    assert job["status"] == "done" and data["last"]["mode"] == "local" and web.calls == []


def test_a_scope_the_server_cannot_record_is_never_treated_as_allowed(harness, fakes, monkeypatch):
    web, _lit, _ai = fakes
    monkeypatch.setattr(consent_mod, "SCOPES", tuple(s for s in consent_mod.SCOPES if s != SCOPE))
    ac = harness.login("member", consents=BASE)
    two_meds(ac)
    assert ac.get("/api/meds/interactions").json()["data"]["web"]["offered"] is False
    r = ac.post("/api/meds/interactions/check", json={"mode": "web"})
    assert r.status_code == 503 and r.json()["error"]["code"] == "lookup_unavailable"
    assert web.calls == []


def test_the_other_consents_gate_the_check_too(harness, fakes):
    web, lit, ai = fakes
    no_ai = harness.login("member", consents=("store", "literature"))
    mf.allow(no_ai, SCOPE)
    two_meds(no_ai)
    r = no_ai.post("/api/meds/interactions/check", json={"mode": "web"})
    assert r.status_code == 409 and r.json()["error"]["message"] == "ai_processing"
    no_lit = harness.login("member", consents=("store", "ai_processing"))
    two_meds(no_lit)
    r = no_lit.post("/api/meds/interactions/check", json={"mode": "local"})
    assert r.status_code == 409 and r.json()["error"]["message"] == "literature"
    assert web.calls == [] and lit.calls == [] and ai.calls == []
    # with the web consent but not the literature one, the web check runs and says the library was left out
    mf.allow(no_lit, SCOPE)
    job, data = mf.run_check(no_lit, mode="web")
    assert job["status"] == "done" and lit.calls == []
    assert "The medical library was not searched: that permission is off." in data["last"]["notes"]
    assert data["last"]["pairs"][0]["looked"]["library"] == "not_used"


def test_a_consent_withdrawn_while_the_check_runs_stops_it(harness, fakes):
    web, _lit, _ai = fakes
    allowed = {"n": 0}

    def still(scope):
        allowed["n"] += 1
        return allowed["n"] <= 2
    checker = ix.Checker(user_id="u", mode="web", ai=None, lit=None, web=web, cache=None,
                         today="2026-11-10", still_allowed=still)
    with pytest.raises(ix.CheckFailed, match="consent_revoked"):
        checker.run([{"typed": "Brandolex", "med_id": "a", "extra": False},
                     {"typed": "Zytoquixinamine", "med_id": "b", "extra": False}])
    assert len(web.calls) == 2, "nothing more was sent after the consent was withdrawn"


def test_unauthenticated_and_foreign_requests_are_refused(harness, person, fakes):
    for method, path in (("GET", "/api/meds/interactions"), ("POST", "/api/meds/interactions/check"),
                         ("GET", "/api/meds/interactions/jobs/j_x")):
        assert harness.client.request(method, path).status_code in (401, 403)
    two_meds(person)
    job, _data = mf.run_check(person)
    stranger = harness.login("member", consents=BASE)
    assert stranger.get(f"/api/meds/interactions/jobs/{job['job_id']}").status_code == 404
    assert stranger.get("/api/meds/interactions").json()["data"]["last"] is None


# ------------------------------------------------- extras, limits, running
def test_typed_in_items_are_checked_with_the_list_but_not_added_to_it(person, fakes):
    two_meds(person)
    job, data = mf.run_check(person, extras=["Moonleaf", "  moonleaf  ", "Brandolex 5 mg tablets"])
    assert job["medicines"] == ["Brandolex 5 mg tablets", "Zytoquixinamine", "Moonleaf"]
    last = data["last"]
    extra = next(m for m in last["medicines"] if m["typed"] == "Moonleaf")
    assert extra["extra"] is True and extra["med_id"] is None and extra["ingredients"] == ["moonleaf extract"]
    assert last["extras"] == ["Moonleaf"] and len(last["pairs"]) == 3
    assert len(person.get("/api/meds/meds").json()["data"]["meds"]) == 2
    assert last["out_of_date"] is False, "a typed-in item is not part of the list"
    # the fictamine label names moonleaf extract: found without any web page saying so
    moon = next(p for p in last["pairs"] if "Moonleaf" in p["label"] and "Brandolex" in p["label"])
    assert moon["looked"]["labels"] == "found"
    assert any("No official label was found for moonleaf extract." == n for n in last["notes"])


def test_bad_requests_are_refused_before_anything_runs(person, fakes):
    web, _lit, _ai = fakes
    mf.add_med(person, "Zytoquixinamine")
    for body, needle in (({"mode": "web"}, "at least two medicines"),
                         ({"mode": "cloud"}, "mode must be web or local"),
                         ({"mode": "web", "extras": "Moonleaf"}, "extras must be a list"),
                         ({"mode": "web", "extras": ["x" * 81]}, "at most 80 characters"),
                         ({"mode": "web", "extras": [f"Item{n}" for n in "abcdef"]}, "at most 5 extra items")):
        r = person.post("/api/meds/interactions/check", json=body)
        assert r.status_code == 400 and needle in r.json()["error"]["message"], body
    assert web.calls == []


def test_a_check_covers_ten_medicines_and_names_the_ones_left_out():
    meds = [{"id": f"m{n}", "name": f"Drug{chr(97 + n)}"} for n in range(9)]
    entries, left = ix.entries_for(meds, ["Extraone", "Extratwo", "Extrathree"])
    assert len(entries) == 10 and left == ["Extratwo", "Extrathree"]
    assert [e["extra"] for e in entries] == [False] * 9 + [True]


def test_a_running_check_shows_names_from_its_sealed_payload_and_only_one_runs(person, fakes):
    _web, _lit, ai = fakes
    two_meds(person)
    ai.hold = threading.Event()
    r = person.post("/api/meds/interactions/check", json={"mode": "web"})
    started = r.json()["data"]
    assert started["already_running"] is False and started["medicines"] == ["Brandolex 5 mg tablets", "Zytoquixinamine"]
    try:
        deadline = time.monotonic() + 20
        while True:
            running = person.get("/api/meds/interactions").json()["data"]["running"]
            if running and running["stage"].startswith("write:"):
                break
            assert time.monotonic() < deadline, running
            time.sleep(0.05)
        assert running["job_id"] == started["job_id"] and running["status"] == "running"
        assert running["stage"] == "write:1:1" and running["mode"] == "web"
        assert running["medicines"] == ["Brandolex 5 mg tablets", "Zytoquixinamine"]
        again = person.post("/api/meds/interactions/check", json={"mode": "web"}).json()["data"]
        assert again["already_running"] is True and again["job_id"] == started["job_id"]
        row = db_mod.get_db().execute("SELECT progress_stage, payload_enc FROM jobs WHERE id=?",
                                      (started["job_id"],)).fetchone()
        assert row["progress_stage"] == "write:1:1"
        assert b"Brandolex" not in bytes(row["payload_enc"]), "the names sit in the sealed payload only"
    finally:
        ai.hold.set()
    assert mf.wait_job(person, started["job_id"])["status"] == "done"
    assert person.get("/api/meds/interactions").json()["data"]["running"] is None


# ------------------------------------------------------------- out of date
class _RC:
    def __init__(self, harness, ac):
        from types import SimpleNamespace

        from balm.core import crypto
        self.user = SimpleNamespace(id=ac.user["id"])
        self.db = db_mod.get_db()
        self.ukey = crypto.keyring.for_user(ac.user["id"])
        self.settings = harness.settings


def tile_row(harness, ac) -> dict:
    rows = meds_routes.card_summary(_RC(harness, ac))["rows"]
    return next(r for r in rows if r["label"] == "Interaction check")


def test_a_changed_list_marks_the_last_check_out_of_date(harness, person, fakes):
    assert tile_row(harness, person) == {"label": "Interaction check", "value": "—", "hint": "not run yet"}
    two_meds(person)
    _job, data = mf.run_check(person)
    last = data["last"]
    assert last["day"] == data["last"]["day"] and len(last["day"]) == 10
    assert last["covered"] == {"brandolex": "Brandolex 5 mg tablets", "zytoquixinamine": "Zytoquixinamine"}
    assert (last["out_of_date"], last["added"], last["removed"]) == (False, [], [])
    assert tile_row(harness, person) == {"label": "Interaction check", "value": last["day"],
                                         "hint": "covers your current list"}
    added = mf.add_med(person, "Calmora", start_day="2026-03-01")
    now = last_of(person)
    assert (now["out_of_date"], now["added"], now["removed"]) == (True, ["Calmora"], [])
    assert tile_row(harness, person)["hint"] == "out of date: your list has changed"
    assert now["pairs"] == last["pairs"], "the saved result itself is unchanged"
    # stopping one changes the list too; taking the new one off again brings it back in line
    zyto = next(m for m in person.get("/api/meds/meds").json()["data"]["meds"] if m["name"] == "Zytoquixinamine")
    person._c.patch(f"/api/meds/meds/{zyto['id']}", json={"active": False}, headers=person._headers())
    now = last_of(person)
    assert (now["added"], now["removed"]) == (["Calmora"], ["Zytoquixinamine"])
    person.delete(f"/api/meds/meds/{added['id']}")
    person._c.patch(f"/api/meds/meds/{zyto['id']}", json={"active": True}, headers=person._headers())
    assert last_of(person)["out_of_date"] is False
    # a new strength of the same medicine is not a different list; a new check clears the mark
    brand = next(m for m in person.get("/api/meds/meds").json()["data"]["meds"] if m["name"].startswith("Brandolex"))
    person._c.patch(f"/api/meds/meds/{brand['id']}", json={"name": "Brandolex 10 mg"}, headers=person._headers())
    assert last_of(person)["out_of_date"] is False
    mf.add_med(person, "Moonleaf", start_day="2026-04-01")
    assert last_of(person)["out_of_date"] is True
    _job, data = mf.run_check(person)
    assert data["last"]["out_of_date"] is False and len(data["last"]["medicines"]) == 3


def test_only_the_newest_checks_are_kept(harness, person, fakes):
    two_meds(person)
    for _ in range(ix.KEEP_CHECKS + 2):
        mf.run_check(person)
    n = db_mod.get_db().execute("SELECT COUNT(*) AS n FROM meds_checks WHERE user_id=?",
                                (person.user["id"],)).fetchone()["n"]
    assert n == ix.KEEP_CHECKS


# ------------------------------------------------------ export, delete, audit
def test_the_saved_check_is_exported_as_text_and_deleted_with_the_account(harness, person, fakes):
    two_meds(person)
    rc = _RC(harness, person)
    assert set(meds_routes.account_export(rc)) == {"medications.json", "adherence.csv", "notes.txt"}
    mf.run_check(person)
    files = meds_routes.account_export(rc)
    assert set(files) == {"medications.json", "adherence.csv", "notes.txt", "interaction-check.txt"}
    text = files["interaction-check.txt"].decode()
    assert ix.DISCLAIMER in text and "Synthetic summary for P1." in text
    assert "https://drugs.example.test/fictamine-zytoquixinamine" in text
    # other cards read this lane's JSON files as record content: the AI summary is in none of them
    assert all(b"Synthetic summary" not in data for name, data in files.items() if name.endswith(".json"))
    LANE.on_user_delete(person.user["id"])
    con = db_mod.get_db()
    for table in ("meds_checks", "meds_lookups", "meds_list"):
        assert con.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] == 0


def test_a_check_is_audited_with_counts_only(harness, person, fakes):
    two_meds(person)
    mf.run_check(person)
    rows = {e["action"]: e for e in audit_mod.for_subject(person.user["id"], limit=100)}
    assert rows["meds.interactions_start"]["meta"] == {"mode": "web", "medicines": 2, "extras": 0}
    done = rows["meds.interactions"]["meta"]
    assert {k: done[k] for k in ("mode", "medicines", "pairs", "written", "status")} == {
        "mode": "web", "medicines": 2, "pairs": 1, "written": 1, "status": "complete"}
    assert rows["meds.interactions"]["target_id"] == last_of(person)["id"]


# ------------------------------------------------------- reading the label
def test_label_sections_are_read_whole_or_as_far_as_the_text_goes():
    whole = ix.parse_label(mf.label_json(mf.FICTAMINE_LABEL))
    assert whole["cut"] is False and whole["set_id"] == mf.SET_ID
    assert list(whole["sections"]) == ["boxed_warning", "contraindications", "drug_interactions"]
    text = mf.label_json(mf.FICTAMINE_LABEL)
    cut = ix.parse_label(text[: text.index("monitor closely") + 30])
    assert cut["cut"] is True and cut["set_id"] == ""
    assert cut["sections"]["contraindications"] == whole["sections"]["contraindications"]
    assert cut["sections"]["drug_interactions"].endswith("raised fictamine levels.")   # up to its last whole sentence
    assert "Moonleaf" not in cut["sections"]["drug_interactions"]
    assert ix.parse_label(mf.NOT_FOUND) is None and ix.parse_label("") is None
    assert ix.parse_label('{"results": [{"indications_and_usage": ["none of the sections read"]}]}')["sections"] == {}


def test_a_label_too_long_to_read_whole_is_said_and_medlineplus_is_asked(person, fakes):
    web, _lit, _ai = fakes
    two_meds(person)
    web.cut_label = True
    _job, data = mf.run_check(person)
    last = data["last"]
    assert "The official label for fictamine is longer than one lookup can read; only its first part was read." \
        in last["notes"]
    brand = next(m for m in last["medicines"] if m["typed"].startswith("Brandolex"))
    assert brand["label"][0]["cut"] is True
    assert brand["label"][0]["url"].startswith("https://dailymed.nlm.nih.gov/dailymed/search.cfm?")
    assert [c["number"] for c in web.calls if c["source"] == "medlineplus.link"] == ["900011"]
    assert last["status"] == "complete", "a long label is a stated limit, not a failed lookup"


def test_medlineplus_stands_in_when_an_ingredient_has_no_label(person, fakes):
    web, _lit, _ai = fakes
    mf.add_med(person, "Zytoquixinamine", start_day="2026-01-05")
    mf.add_med(person, "Duoflex PM", start_day="2026-02-01")
    _job, data = mf.run_check(person)
    last = data["last"]
    kinds = {s["kind"]: s for s in last["sources"].values()}
    assert kinds["leaflet"]["title"] == "MedlinePlus drug information: somnarol"
    assert kinds["leaflet"]["url"] == "https://medlineplus.gov/druginfo/meds/a000013.html"
    assert "tell your doctor and pharmacist if you are taking zytoquixinamine" in kinds["leaflet"]["text"]
    assert "No official label was found for somnarol." in last["notes"]
    page = next(c for c in web.calls if c["source"] == "medlineplus.page")
    assert page["page"] == "https://medlineplus.gov/druginfo/meds/a000013.html" and page["about"] == "somnarol"


def test_generic_term_choice_and_excerpts():
    rows = json.dumps({"results": mf.LABEL_TERMS["fictamine"]})
    assert ix.pick_generic_term(rows, "fictamine") == "FICTAMINE SODIUM"
    assert ix.pick_generic_term(json.dumps({"results": [{"term": "FICTAMINEX", "count": 9}]}), "fictamine") is None
    assert ix.pick_generic_term(mf.NOT_FOUND, "fictamine") is None
    text = "First sentence. " + "Filler words here. " * 40 + "Do not take with Moonleaf Extract at night. " \
        + "More filler follows. " * 40
    (piece,) = ix.passages(text, ix.name_terms("moonleaf extract"))
    assert "Do not take with Moonleaf Extract at night." in piece and len(piece) <= ix.PASSAGE_CHARS
    assert piece[0].isupper() and piece.endswith(".")
    assert ix.passages("Nothing relevant.", ["moonleaf"]) == []
    assert ix.mentions("Take MOONLEAF daily", ["moonleaf"]) and not ix.mentions("moonleafy", ["moonleaf"])
    assert "st johns wort" in ix.name_terms("St. John's wort extract")
    assert ix.clean_typed("Coolvita D3 1,000 IU softgels (bedtime)") == "Coolvita D3"
    assert ix.name_key("BRANDOLEX 10 mg") == ix.name_key("Brandolex 5 mg tablets") == "brandolex"
    assert ix.label_address("nonsense", "FICTAMINE SODIUM").endswith("query=FICTAMINE%20SODIUM")


def test_no_interaction_fact_or_score_is_written_into_the_lane():
    source = Path(ix.__file__).read_text() + Path(meds_routes.__file__).read_text()
    assert "severity" not in source.lower().replace("seriousness", "")
    assert "SEVERITY_RANK" not in source and "dev_interactions" not in source
    assert not (Path(ix.__file__).parent / "dev_interactions.json").exists()
