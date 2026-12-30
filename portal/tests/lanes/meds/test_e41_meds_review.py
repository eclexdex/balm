"""ERRATA E41 (meds), second pass: the five blocking findings of the review of
the first fixes (REVIEW-meds.md).

One principle runs through them: when the check cannot tell whether a piece of
text is a medicine's name, the medicine is not checked under it and the result
says so. A paper about another medicine must never count as naming the pair
(a false warning), and a paper that never names one of the two must never be
a source (a false reassurance). Invented medicines and papers only; local mode
(the mode production runs) unless a test says otherwise.
"""
from __future__ import annotations

import json

from balm.core import weblookup
from balm.lanes.meds import interactions as ix

import meds_fakes as mf
from test_e41_meds import BASE, everything_sent, paper, run_local, words

PAIR_TERMS = (["warfict"], ["aspifict"])
WARFICT_ASPIFICT = paper("Bruising in adults taking warfict with aspifict (synthetic test paper)",
                         "Synthetic abstract written for a test: people taking warfict together with aspifict "
                         "bruised more often than people taking warfict alone.")


def guard(text: str, source_text: str = "Synthetic abstract: warfict with aspifict was compared with warfict alone."):
    sources = {"S1": {"id": "S1", "kind": "paper", "title": "Warfict with aspifict (synthetic test paper)",
                      "url": "", "retrieved": "2026-12-03", "text": source_text}}
    return ix.guard_statements([{"kind": "what", "text": text, "sources": ["S1"]}], ["S1"], sources,
                               terms=PAIR_TERMS)


def the_pair(last: dict) -> dict:
    (pair,) = last["pairs"]
    return pair


# ------------------------------------------------------ 1. the "safe" guard
def test_a_statement_that_calls_the_pair_safe_is_dropped_whatever_stands_between_not_and_safe():
    for text in (
            "The source says warfict with aspifict was not less safe than warfict alone.",
            "The source says taking them together isn't any less safe.",
            "Taking warfict with aspifict doesn't seem less safe.",
            "Warfict with aspifict is not harmful and safe.",
            "Warfict with aspifict is not risky but safe.",
            "Warfict with aspifict is not dangerous and safe to take.",
            "Warfict with aspifict is not only safe but helpful.",
            "Warfict with aspifict is not just safe.",
            "Warfict with aspifict is never unsafe, always safe.",
            "The source says it is not known whether warfict with aspifict is safe.",
            "Warfict with aspifict can be taken safely.",
            # one "not safe" does not carry a second, plain "safe" through
            "It is not safe to stop warfict suddenly, and taking it with aspifict is safe."):
        kept, dropped = guard(text)
        assert kept == [] and dropped["reassuring"] == 1, text
    for text in (
            "The source says warfict with aspifict isn't safe.",
            "The source says warfict with aspifict is not safe.",
            "The source says warfict with aspifict is not always safe.",
            "The source says warfict with aspifict is not necessarily safe.",
            "The source says warfict with aspifict may not be entirely safe.",
            "The source says warfict with aspifict is not considered safe.",
            "The source says warfict with aspifict has not been shown to be safe.",
            "The source says warfict with aspifict has never been proven safe.",
            "The source says warfict with aspifict is not known to be safe.",
            "The source says taking warfict with aspifict is unsafe."):
        kept, dropped = guard(text)
        assert [s["text"] for s in kept] == [text] and dropped["reassuring"] == 0, text


# ------------------------------ 2. what a bracket or a release word may name
def test_a_bracket_is_a_name_only_when_none_of_its_words_is_a_remark_a_condition_or_a_class():
    for typed in (
            "Pravafictin (statin)", "Ibufict (NSAID)", "Prednifict (steroid)", "Furofict (diuretic)",
            "Fish oil (supplement)", "Apixafict (blood thinner)", "Aspifict (low dose)",
            "Lisinofict (high blood pressure)", "Sertrafict (anxiety and depression)",
            "Metofict (morning and night)", "Timofict (glaucoma)", "Sertrafict (antidepressant)",
            "Albufict (rescue)", "Heart pill (atrial fibrillation)", "Water pill (edema)", "Inhaler (Jake's)",
            "Eye drops (Walgreens)", "Metofict (beta-blocker)", "Omefict (stomach acid)", "Allofict (uric acid)",
            "Folifict (vitamin)", "Zestofict (lisinofict/HCTZ)", "Coumafict (warfict and aspifict)",
            "Lisinofict (Dr Okafor said)", "Lisinofict (the one Okafor gave me last spring)",
            "Blood thinner (aka warfict)", "Tablet (warfict or something like it)", "Metofict [succinate]",
            "Diclofict (sodium)", "Nitrofict (sublingual)", "Lisinofict (important)", "Lisinofict (since March)",
            "Amoxifict (allergic: penicifict)", "Coumafict (blood thinner, warfict)"):
        assert ix.read_name(typed)["brackets"] == [], typed
    for typed, names in (
            ("Coumafict (warfict)", ["warfict"]), ("Eye drops (timofict)", ["timofict"]),
            ("Insulin (Lantufict)", ["Lantufict"]), ("Coumafict (warfict 5 mg tablets)", ["warfict"]),
            ("Coumafict (warfict, blood thinner)", ["warfict"]), ("Calcifict (vitamin D3)", ["vitamin D3"]),
            ("Hyperifict (St John's wort)", ["St John's wort"]),
            ("Tumsfict (calcium carbonate)", ["calcium carbonate"])):
        assert ix.read_name(typed)["brackets"] == names, typed
    # two entries that differ only in a bracketed remark are one medicine; two that name nothing are not
    assert ix.name_key("Lisinofict (high blood pressure)") == ix.name_key("Lisinofict (morning)") == "lisinofict"
    assert ix.name_key("Heart pill (atrial fibrillation)") != ix.name_key("Heart pill (blood pressure)")


def test_a_drug_class_in_brackets_does_not_make_a_paper_on_another_medicine_name_the_pair(harness):
    """The false warning: "Pravafictin (statin)" and a paper about another statin."""
    ai = mf.EchoAI()
    ai.extra = {"P1": [{"kind": "seriousness", "text": "The source says the combination is contraindicated.",
                        "sources": ["S1"]}]}
    job, last, lit, ai = run_local(harness, ["Pravafictin (statin)", "Clarizomycin"], [
        paper("Muscle injury after clarizomycin was added to simvafictin (synthetic test paper)",
              "Synthetic abstract written for a test: clarizomycin raised statin levels and the combination is "
              "contraindicated. Simvafictin was stopped.")], ai=ai)
    assert job["status"] == "done", job
    pair = the_pair(last)
    assert pair["sources"] == [] and pair["statements"] == [] and ai.calls == []
    assert pair["state"] == "not_checked" and pair["looked"]["library"] == "unmatched"
    assert pair["unmatched"] == ["Pravafictin"]
    assert "contraindicated" not in json.dumps(last["pairs"])
    assert [words(q) for q in lit.calls] == [{"Pravafictin", "Clarizomycin"}]
    assert next(m for m in last["medicines"] if m["typed"].startswith("Pravafictin"))["checked_as"] == "Pravafictin"


def test_a_condition_in_brackets_does_not_make_a_paper_that_never_names_the_medicine_a_source(harness):
    """The false reassurance: "Lisinofict (high blood pressure)" and a paper on the condition."""
    _job, last, lit, ai = run_local(harness, ["Lisinofict (high blood pressure)", "Ibufict"], [
        paper("Ibufict in adults with high blood pressure taking amlofict (synthetic test paper)",
              "Synthetic abstract written for a test: in adults with high blood pressure, ibufict did not change "
              "blood pressure control.")])
    pair = the_pair(last)
    assert pair["sources"] == [] and pair["statements"] == [] and ai.calls == []
    assert pair["state"] == "not_checked" and pair["unmatched"] == ["Lisinofict"]
    assert [words(q) for q in lit.calls] == [{"Lisinofict", "Ibufict"}]
    assert "pressure" not in " ".join(lit.calls).casefold()


def test_a_release_word_is_never_an_ingredient_name(harness):
    for typed in ("Prolonged-release oxyfict", "Controlled-release oxyfict", "Enteric-coated aspifict",
                  "Sustained-release bupfict", "Extended-release metfict"):
        read = ix.read_name(typed)
        assert read["parts"] == [] and read["name"] == typed, typed
    for typed, other, paper_ in (
            ("Prolonged-release oxyfict", "Citalofict",
             paper("Citalofict and the heart (synthetic test paper)",
                   "Synthetic abstract: citalofict caused a prolonged QT interval.")),
            ("Controlled-release oxyfict", "Sertrafict",
             paper("A randomized controlled trial of sertrafict (synthetic test paper)",
                   "Synthetic abstract: sertrafict helped in a controlled release from hospital."))):
        _job, last, lit, ai = run_local(harness, [typed, other], [paper_])
        pair = the_pair(last)
        assert pair["sources"] == [] and ai.calls == [], typed
        assert pair["state"] == "not_checked" and pair["unmatched"] == [typed], typed
    # a paper that names the medicine as it was typed is still its paper
    _job, last, _lit, _ai = run_local(harness, ["Prolonged-release oxyfict", "Citalofict"], [
        paper("Prolonged-release oxyfict with citalofict (synthetic test paper)", "Synthetic abstract.")])
    assert the_pair(last)["state"] == "written"


# -------------------------------- 3. two medicines that share a bracket or a name
def test_two_medicines_with_the_same_bracket_remark_are_searched_together(harness):
    for remark, a, b in (("high blood pressure", "Lisinofict", "Amlofict"),
                         ("antidepressant", "Sertrafict", "Trazofict")):
        both = paper(f"{a} with {b.lower()} (synthetic test paper)",
                     f"Synthetic abstract: {a.lower()} with {b.lower()} caused swelling.")
        job, last, lit, _ai = run_local(harness, [f"{a} ({remark})", f"{b} ({remark})"], [both])
        assert job["status"] == "done", job
        pair = the_pair(last)
        assert [words(q) for q in lit.calls] == [{a, b}], remark
        assert pair["state"] == "written" and pair["looked"]["library"] == "found", (remark, pair)
        assert pair["shared"] == [] and last["status"] == "complete", remark


def test_two_medicines_that_share_one_name_and_each_have_another_are_searched_on_the_names_they_do_not_share(harness):
    job, last, lit, _ai = run_local(harness, ["Amlofict/benazefict", "Amlofict/valsafict"], [
        paper("Benazefict with valsafict (synthetic test paper)",
              "Synthetic abstract: benazefict with valsafict raised potassium."),
        # it names the shared ingredient only: not a paper about the two medicines together
        paper("Amlofict and grapefruit juice (synthetic test paper)",
              "Synthetic abstract: amlofict with grapefruit juice is contraindicated.")])
    assert job["status"] == "done", job
    pair = the_pair(last)
    assert pair["shared"] == ["Amlofict"]                 # the page still says both hold it
    assert [words(q) for q in lit.calls] == [{"benazefict", "valsafict"}]
    assert pair["state"] == "written" and pair["looked"]["library"] == "found"
    assert [last["sources"][s]["title"].split(" (")[0] for s in pair["sources"]] == ["Benazefict with valsafict"]
    assert "grapefruit" not in json.dumps(last["sources"])
    # the same generic in two brackets: searched under the two brands, matched on them alone
    _job, last, lit, ai = run_local(harness, ["Coumafict (warfict)", "Jantofict (warfict)"], [
        paper("Warfict dosing (synthetic test paper)", "Synthetic abstract: warfict doses were adjusted.")])
    pair = the_pair(last)
    assert pair["shared"] == ["warfict"] and [words(q) for q in lit.calls] == [{"Coumafict", "Jantofict"}]
    assert pair["sources"] == [] and ai.calls == []
    # one medicine's names all inside the other's: one medicine listed twice, nothing to search
    for names in (["Coumafict (warfict)", "Warfict 5 mg"], ["Amlofict/benazefict", "Benazefict"]):
        _job, last, lit, ai = run_local(harness, names, [WARFICT_ASPIFICT])
        pair = the_pair(last)
        assert pair["shared"] and pair["looked"]["library"] == "same_ingredient", names
        assert lit.calls == [] and ai.calls == [], names


# ------------------------------------------------------------ 4. salt words
def test_a_salt_word_stays_when_it_is_the_name_and_a_describing_word_is_never_left_as_the_name():
    for typed, name in (
            ("Dimethyl fumarate 240 mg", "Dimethyl fumarate"), ("Monomethyl fumarate", "Monomethyl fumarate"),
            ("Chloral hydrate", "Chloral hydrate"), ("Silver nitrate", "Silver nitrate"),
            ("Daily calcium", "Daily calcium"), ("Slow-release potassium", "Slow-release potassium"),
            ("Chelated magnesium", "Chelated magnesium"), ("Coral calcium", "Coral calcium"),
            ("Nature Made Calcium", "Nature Made Calcium"), ("Vitamin D3 Calcium", "Vitamin D3 Calcium"),
            # the salt a one-word name is sold as still comes off
            ("Warfict Sodium 5 mg tablet", "Warfict"), ("Losafict potassium 50 mg", "Losafict"),
            ("Atorvafict calcium", "Atorvafict"), ("Esomefict magnesium DR", "Esomefict"),
            ("Metofict tartrate 25 mg", "Metofict"), ("Potassium chloride ER 20 mEq", "Potassium chloride")):
        assert ix.read_name(typed)["name"] == name, typed
        assert ix.clean_typed(typed) == name, typed
    for typed in ("Daily", "Slow-release", "Extended release tablets", "ER", "Extra strength", "Vitamins",
                  "Daily vitamin", "Statin", "Blood thinner", "Antibiotic", "Cancer pill"):
        assert ix.read_name(typed)["name"] == "", typed
    assert ix.read_name("Warfict sodium 5 mg")["dropped"] == ["sodium"]
    assert ix.read_name("Losafict potassium/HCTZ")["dropped"] == ["potassium"]
    for typed in ("Vitamin D3 Calcium", "Vitamin D3 and Calcium", "Metofict tartrate", "Calcium carbonate"):
        assert ix.read_name(typed)["dropped"] == [], typed


def test_a_paper_that_shares_only_a_chemical_or_a_describing_word_with_the_entry_is_no_source(harness):
    for names, paper_, query, unmatched in (
            (["Dimethyl fumarate 240 mg", "Warfict"],
             paper("Warfict binding measured in dimethyl sulfoxide (synthetic test paper)",
                   "Synthetic abstract: warfict was dissolved in dimethyl sulfoxide before the assay."),
             {"Dimethyl", "fumarate", "Warfict"}, ["Dimethyl fumarate"]),
            (["Daily calcium", "Levofict"],
             paper("Levofict absorption (synthetic test paper)", "Synthetic abstract: levofict was taken once daily."),
             {"Daily", "calcium", "Levofict"}, ["Daily calcium"]),
            (["Slow-release potassium", "Lisinofict"],
             paper("Lisinofict in a slow-release form (synthetic test paper)",
                   "Synthetic abstract: slow-release lisinofict was compared with plain lisinofict."),
             {"Slow-release", "potassium", "Lisinofict"}, ["Slow-release potassium"])):
        _job, last, lit, ai = run_local(harness, names, [paper_])
        pair = the_pair(last)
        assert [words(q) for q in lit.calls] == [query], names
        assert pair["sources"] == [] and ai.calls == [], names
        assert pair["state"] == "not_checked" and pair["unmatched"] == unmatched, names


def test_a_mineral_word_left_out_as_a_salt_is_said(harness):
    _job, last, lit, _ai = run_local(harness, ["Warfict sodium 5 mg", "Aspifict"], [WARFICT_ASPIFICT])
    assert [words(q) for q in lit.calls] == [{"Warfict", "Aspifict"}]
    assert the_pair(last)["state"] == "written" and last["status"] == "complete"
    said = [n for n in last["notes"] if n.startswith('"Warfict sodium 5 mg" was checked as "Warfict".')]
    assert len(said) == 1 and '"sodium"' in said[0] and "left out" in said[0], last["notes"]
    # nothing is left out of a name that keeps its mineral
    _job, last, _lit, _ai = run_local(harness, ["Vitamin D3 Calcium", "Aspifict"], [WARFICT_ASPIFICT])
    assert not any("left out" in n for n in last["notes"]), last["notes"]


# ------------------------------- 5. nothing new reaches the literature service
def test_a_bracket_that_is_not_a_name_is_never_searched(harness):
    for typed, private in (("Heart pill (atrial fibrillation)", ("atrial", "fibrillation", "heart")),
                           ("Water pill (edema)", ("edema", "water")),
                           ("Inhaler (Jake's)", ("jake", "inhaler")),
                           ("Eye drops (Walgreens)", ("walgreens",))):
        job, last, lit, ai = run_local(harness, [typed, "Warfict", "Aspifict"], [WARFICT_ASPIFICT])
        assert job["status"] == "done", (typed, job)
        odd = next(m for m in last["medicines"] if m["typed"] == typed)
        assert odd["how"] == "not_sent", typed
        assert [words(q) for q in lit.calls] == [{"Warfict", "Aspifict"}], (typed, lit.calls)
        for word in private:
            assert word not in everything_sent(lit, ai), (typed, word)
        assert any(p.startswith(f'"{typed}" does not look like the name of a medicine') for p in last["problems"])


def test_after_a_comma_a_colon_or_a_dash_only_the_name_is_searched(harness):
    for typed, name, left in (
            ("Lisinofict - blood pressure", "Lisinofict", "blood pressure"),
            ("Atorvafict: cholesterol", "Atorvafict", "cholesterol"),
            ("Sertrafict, depression", "Sertrafict", "depression"),
            ("Sertrafict 50 mg, anxiety and depression", "Sertrafict", "anxiety and depression"),
            ("Metofict – morning and night", "Metofict", "morning and night"),
            ("Lisinofict/HCTZ - blood pressure", "Lisinofict HCTZ", "blood pressure")):
        read = ix.read_name(typed)
        assert (read["name"], read["left"]) == (name, left), typed
    # what is not plainly a description after a name stays where it was: two names are a
    # combination, and a description before a name may say the medicine is not taken
    assert ix.read_name("Lisinofict, HCTZ")["parts"] == ["Lisinofict", "HCTZ"]
    for typed in ("Allergy: penicifict", "Stopped: metofict", "Avoid - ibufict"):
        read = ix.read_name(typed)
        assert read["left"] == "" and len(read["name"].split()) == 2, typed
    assert ix.read_name("Lisinofict/HCTZ - blood pressure")["parts"] == ["Lisinofict", "HCTZ"]
    assert ix.read_name("Thyroid, 60 mg")["name"] == "Thyroid"
    names = ["Lisinofict - blood pressure", "Atorvafict: cholesterol", "Sertrafict, depression"]
    job, last, lit, ai = run_local(harness, names, [
        paper("Lisinofict, atorvafict and sertrafict (synthetic test paper)",
              "Synthetic abstract: lisinofict with atorvafict; atorvafict with sertrafict; sertrafict with "
              "lisinofict.")])
    assert job["status"] == "done", job
    assert sorted(sorted(words(q)) for q in lit.calls) == [
        ["Atorvafict", "Lisinofict"], ["Atorvafict", "Sertrafict"], ["Lisinofict", "Sertrafict"]]
    for word in ("blood", "pressure", "cholesterol", "depression"):
        assert word not in everything_sent(lit, ai), word
    assert {p["state"] for p in last["pairs"]} == {"written"}
    assert ('"Lisinofict - blood pressure" was checked as "Lisinofict". The words "blood pressure" were left '
            "out and not sent anywhere.") in last["notes"]


def test_a_local_check_never_reaches_the_web_lookup(harness, monkeypatch):
    def reached(*_a, **_k):
        raise AssertionError("the web lookup was reached by a local check")

    monkeypatch.setattr(weblookup, "_send", reached)          # THE outbound call of the gateway client
    for call in ("fetch", "search", "ask_pack"):
        monkeypatch.setattr(weblookup.WebLookup, call, reached)
    job, last, lit, _ai = run_local(harness, ["Coumafict (warfict)", "Eye drops (timofict)", "Aspifict"],
                                    [WARFICT_ASPIFICT])
    assert job["status"] == "done", job
    assert last["mode"] == "local" and len(lit.calls) == 3
    assert last["lookups"]["web_ok"] == last["lookups"]["web_failed"] == last["lookups"]["cached"] == 0
    assert {m["how"] for m in last["medicines"]} == {"as_typed"}


def test_the_web_name_lookup_is_never_asked_for_words_read_in_brackets(harness, monkeypatch):
    """With the web lookup on (it is off in production), only a name typed outside
    brackets may leave BALM: a bracket may hold a person's or a shop's name."""
    mf.offer_scope(monkeypatch)
    web, lit, _ai = mf.install(harness, monkeypatch)
    ac = harness.login("member", consents=BASE)
    mf.allow(ac, ix.LOOKUP_SCOPE)
    mf.add_med(ac, "Zytoquixinamine", start_day="2026-01-05")
    mf.add_med(ac, "Brandolex 5 mg (Okafor)", start_day="2026-02-01")
    mf.add_med(ac, "Blood pressure pill (Okafor)", start_day="2026-03-01")
    job, data = mf.run_check(ac)
    assert job["status"] == "done", job
    assert sorted(c["name"] for c in web.calls if c["source"] == "rxnorm.id") == ["Brandolex", "Zytoquixinamine"]
    assert "okafor" not in web.sent().casefold()
    assert "okafor" not in " ".join(c["query"] for c in lit.calls).casefold()
    odd = next(m for m in data["last"]["medicines"] if m["typed"].startswith("Blood pressure pill"))
    assert odd["how"] == "not_sent"
