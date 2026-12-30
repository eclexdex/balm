"""A label is put in words only where it is a label (bug scan of 22 November 2026, S2).

The wording pass of the sheets (engine/sheet.py plain()) took every "D3", "I10"
or "Q1" for a row, issue or question label and every list of small numbers for
claim numbers, so real medical text was rewritten: "vitamin D3" was printed as
"vitamin explanation 3", "D50.9 and I10" as "explanation 50.9 and an issue",
"ferritin fell: 14, 11, 9" as "3 statements from ...". The rule now:

  - a label is one only when it names a row, issue or question of THIS review,
    stands in text a reviewer wrote with the table in view, and the review's
    own records do not use the same id for something else;
  - numbers are claims only after the word "claim", and only when every one of
    them is a claim of this review; a list with no word before it is data;
  - the person's question, a record's title, a quotation, a first read and the
    name of an explanation are never searched for labels;
  - where the two cannot be told apart, the text stays as the reviewer wrote it.

The cases and the list of fields are in fixtures/plain_words_cases.json, which
tests/js/swarm/plain_words.test.mjs reads too: the page (plainText) and the
sheets cannot drift apart. Synthetic data only."""
from __future__ import annotations

import copy
import html as html_mod
import json
import re
from pathlib import Path

import pytest
from balm.core import timeline as tl
from balm.testing import make_harness

from balm.lanes.swarm import LANE
from balm.lanes.swarm.engine import sheet as S
from balm.lanes.swarm.engine import store

from swarmhelpers import content_lanes, create_run, referee_json, script_rounds, wait_run

TABLE = json.loads((Path(__file__).parent / "fixtures" / "plain_words_cases.json").read_text(encoding="utf-8"))
PROBE = TABLE["probe"]
TAG = "Fieldmark"


def set_path(run: dict, path: str, value) -> None:
    """run["a"]["0"]["b"] = value for the path "a.0.b" (a number is a place in a list)."""
    node = run
    keys = path.split(".")
    for key in keys[:-1]:
        node = node[int(key)] if isinstance(node, list) else node[key]
    if isinstance(node, list):
        node[int(keys[-1])] = value
    else:
        node[keys[-1]] = value


def review(variant: str | None = None) -> dict:
    run = copy.deepcopy(TABLE["run"])
    for path, value in (TABLE["runs"][variant] if variant else {}).items():
        set_path(run, path, value)
    return run


def shown(sheet: str) -> str:
    """What a person reads of an HTML sheet: no markup, no break marks."""
    text = re.sub(r"<style>.*?</style>", "", sheet.replace("<wbr>", ""), flags=re.S)
    return html_mod.unescape(re.sub(r"<[^>]+>", " ", text))


@pytest.mark.parametrize("case", TABLE["cases"], ids=[c["text"][:48] for c in TABLE["cases"]])
def test_a_label_or_a_claim_number_is_put_in_words_only_where_it_is_one(case):
    run = review(case.get("run"))
    assert S.plain(case["text"], run, hint=case.get("hint")) == case["reads"], case["why"]
    # the same words in a first read (written before there was a table) hold no label at all
    assert S.first_read(case["text"], run) == case.get("first", case["text"]), case["why"]


def test_the_table_of_cases_holds_the_sentences_of_the_scan_and_real_labels():
    texts = [c["text"] for c in TABLE["cases"]]
    same = [c["text"] for c in TABLE["cases"] if c["reads"] == c["text"]]
    for said in ("You take vitamin D3 2000 IU daily and vitamin D2 was stopped.",
                 "The visit note codes this as D50.9 (iron deficiency anaemia) and I10 (hypertension).",
                 "A compression fracture of D12 was reported on the spine film.",
                 "Your ferritin fell over three tests: 14, 11, 9.", "Pain was rated 3, 5, 7 on the three visits.",
                 "Platelets were low twice (12, 16) before recovering.",
                 "Radioactive iodine I131 was given in 2019; review in Q1 2027."):
        assert said in same, said
    assert len(texts) - len(same) >= 12, "and the labels that are labels are still put in words"
    # the review of the table is one in which the old pass would have rewritten them: it has rows D1 to D3,
    # issues I1 to I10, questions Q1 to Q10, 30 claims, and records 12 and 16
    rows, ids = S.known_labels(review())
    assert rows == {"D1": 1, "D2": 2, "D3": 3} and {"I1", "I10", "Q1", "Q10"} <= ids and len(review()["claims"]) == 30
    # an id the review's own records use (a title, a quoted line, a first read) names nothing
    rows, ids = S.known_labels(review("records_use_labels"))
    assert rows == {"D1": 1, "D2": 2} and "Q2" not in ids and "I5" not in ids and {"Q1", "I1"} <= ids


def test_the_word_lists_are_the_same_in_the_sheet_the_page_and_the_table():
    """The lists that tell a label or a reference from the record's own words
    are named in one place in each file; the table holds them too, and the page
    test holds the page's to the same table."""
    words = TABLE["words"]
    assert list(S.MEDICAL_BEFORE) == words["medical_before"] and list(S.MEDICAL_AFTER) == words["medical_after"]
    assert list(S.PERSON_BEFORE) == words["person_before"] and list(S.VERB_MAKER_BEFORE) == words["verb_maker_before"]
    assert list(S.NOUN_BEFORE) == words["noun_before"] and list(S.SAID_OF_CLAIMS) == words["said_of_claims"]
    assert len(words["medical_before"]) + len(words["medical_after"]) <= 60, "the lists of medicine's terms stay small"
    for word in ("receptor", "gastrectomy", "of the duodenum", "of cycle"):
        assert word in words["medical_after"]
    for word in ("vitamin", "vertebra", "level", "fracture of", "at", "dopamine", "duodenal", "cycle"):
        assert word in words["medical_before"]


DATA = ["14, 11, 9", "(12, 16)", "[3]", "3, 5, 7", "(3, 7, 12)", "scores; 4, 6, 19", "4,6,19", "1 and 2", "(1) and (2)", "0-3", "7 of 10",
        "2026-07-08", "2.6 mg/dL", "(60-120)", "120/80", "12:30", "pH 7.4", "x2", "#12", "stage 3", "grade 2", "D50.9", "D12",
        "I131", "I25.10", "Q1 2027", "Q4h", "vitamin D3", "vitamin D2", "T12-L1", "C3, C4, C5", "HbA1c 6, 7, 8", "ferritin", "fell",
        "over", "three", "tests", "was", "rated", "pain", "the", "and", "then", "to", "of", "at", "twice", "before", "after"]


def test_text_with_no_label_no_claim_and_no_record_in_it_comes_out_as_written():
    """Whatever is added to the pass later: numbers, dates, doses, codes and
    words that name no row, issue, question, claim or record of the review are
    data, in any order (2,000 sentences made from such pieces, the same every run)."""
    import random
    rng = random.Random(20261122)
    run = review()
    for _ in range(2000):
        text = " ".join(rng.choices(DATA, k=rng.randint(2, 9))) + rng.choice([".", "", "?", ";"])
        assert S.plain(text, run) == text and S.first_read(text, run) == text, text
        assert S.plain(text, run, hint=[0, 1, 2]) == text, text


@pytest.mark.parametrize("field", TABLE["fields"], ids=[f["path"] for f in TABLE["fields"]])
def test_each_field_of_a_review_is_searched_for_labels_only_if_a_reviewer_wrote_it_with_the_table_in_view(field):
    """One field at a time holds a sentence with a real row label and a real list
    of claims. Both sheets show it in words where the table says "words", as
    written where it says "as_written", and not at all where it says ""."""
    run = review()
    set_path(run, field["path"], f"{TAG} {PROBE['text']}")
    before = copy.deepcopy(run)
    for name, sheet in (("text sheet", S.build_sheet_text(run)), ("HTML sheet", shown(S.build_sheet_html(run)))):
        after = [sheet[m.end():m.end() + 80] for m in re.finditer(TAG + " ", sheet)]
        if not field["sheet"]:
            assert after == [], (name, field["path"], "is drawn: say in the table what the sheet does with it")
            continue
        assert after, (name, field["path"], "is not on the sheet")
        for said in after:
            assert said.startswith(PROBE[field["sheet"]]), (name, field["path"], field["who"], said)
    assert run == before, "building a sheet changes nothing in the review it is built from"


STORED = Path(__file__).parent / "fixtures" / "stored_run_missing_record.json"   # a review as the engine stored it
# what is not a reviewer's, the planner's or the person's text: ids, codes, days, names of seats and of models
NOT_TEXT = re.compile(
    r"^(id|status|error|job_id|job\.(id|status)|created|updated|released_at|lit_query|"
    r"records\.0\.(id|card|kind|occurred_at|ref_type|ref_id)|unused_records\.0\.(id|card)|"
    r"plan\.(source|model|error|seats\.0\.role)|sits_out\.0\.(role|label)|roster\.0\.(role|stage|model|error)|"
    r"rounds\.0\.(id|label|status|steps\.0\.(id|label|status))|memos\.0\.(role|round)|reading\.(algorithm|subsets\.0\.(sha256|seats\.0))|"
    r"claims\.0\.(cites\.0|stance|agent|kind|round|about|grade|quote_check|check|position|answers)|groups\.0\..*|"
    r"differential\.(rows\.0\.(id|standing|urgency_if_true|change)|changes\.0\.(row|change|fields\.0))|"
    r"issues\.0\.(id|seats\.0|status|positions\.0\.(seat|cites\.0))|minds\.0\.seat|advocate\.verdict|"
    r"seat_questions\.asked\.0\.(id|from|to|status|about)|sweep\.records\.0|"
    r"tournament\.(status|top|leading|runner_up|judge_model|table_model|entrants\.0|rows\.0\.id|judgements\.0\.(a|b|prefer|winner))|"
    r"synthesis\.(model|urgency|urgency_words|urgency_settled|verification|clinical_status|leading\.id|follow_up\.seat|"
    r"agreement\.(note|(leading|urgency)\.values\.0\.(value|words))|drafts\.0\.(leading|urgency|model)))$")


def test_no_field_is_missing_from_the_table():
    """Every text the person, the planner or a reviewer wrote into a review is
    in the list of fields with what the page and the sheets do with it: in the
    review of the table and in a review as the engine stored it. A field the
    engine stores later has to be given its rule here before this passes."""
    listed = {re.sub(r"\.\d+", ".0", f["path"]) for f in TABLE["fields"]}
    found: set[str] = set()

    def walk(node, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{path}.{key}" if path else key)
        elif isinstance(node, list):
            for value in node:
                walk(value, f"{path}.0")
        elif isinstance(node, str) and node:
            found.add(path)

    walk(TABLE["run"], "")
    walk(json.loads(STORED.read_text(encoding="utf-8"))["run"], "")
    unlisted = sorted(p for p in found if p not in listed and not NOT_TEXT.match(p))
    assert unlisted == [], unlisted
    assert all(not NOT_TEXT.match(p) for p in listed), "a field is either text with a rule or not text"


def test_a_review_with_the_scans_sentences_is_printed_as_stored():
    """The sentences of the scan in the answer, the points, a first read and a
    title: the two sheets carry each as stored, and the real labels in the same
    review are still put in words."""
    run = review()
    said = [c["text"] for c in TABLE["cases"] if c["reads"] == c["text"] and "run" not in c and "hint" not in c]
    run["question"] = "Is my vitamin D3 dose right, given ferritin 14, 11, 9 this year?"
    run["records"][1]["title"] = "Started Vitamin D3 2000 IU"
    run["synthesis"]["text"] = "Not resolved — AI draft. " + " ".join(said[:9]) + " D1 leads (claims 0 and 1)."
    run["synthesis"]["points"] = said[9:]
    run["claims"][3]["text"] = "Vitamin D3 2000 IU daily is on the medicine list; a D2 biopsy was normal (claims 3, 4)."
    for name, sheet in (("text sheet", S.build_sheet_text(run)), ("HTML sheet", shown(S.build_sheet_html(run)))):
        for sentence in said + [run["question"], run["records"][1]["title"], run["claims"][3]["text"]]:
            assert sentence in sheet, (name, sentence)
        for wrong in ("vitamin explanation", "explanation 50", "explanation 12", "an issue (hypertension)", "a question 2027"):
            assert wrong not in sheet, (name, wrong)
        assert 'explanation 1 leads (2 statements from "Lab report" (3 October 2026))' in sheet, name
        assert "Argued for: Slow blood loss" in sheet


# ------------------------------------------------- a whole review, through the API
MEDS = {"meds": {"meds.json": {"meds": [{"id": "m_1", "name": "Vitamin D3", "dose": "2000 IU",
                                         "notes": "Synthetic record: taken daily since September."}]}}}
ANSWER = ("You take vitamin D3 2000 IU every day. Your pain was rated 2, 4, 6 at the three visits. "
          "The visit note codes this as D50.9 and I10.")


def test_a_released_review_is_exported_as_it_is_stored_and_the_stored_review_is_never_rewritten():
    h = make_harness(lanes=[LANE, *content_lanes(MEDS)])
    try:
        ac = h.login(consents=("store", "ai_processing", "swarm"))
        uid = ac.user["id"]
        rid = str(tl.emit(uid, card="meds", kind="start", occurred_at="2026-09-01", title="Started Vitamin D3 2000 IU",
                          ref_type="med", ref_id="m_1"))
        script_rounds(h.fake_ai, rid, readers=("historian", "meds"), lit=False, referee=referee_json(text=ANSWER),
                      referee_final=referee_json(text=ANSWER))
        question = "Is my vitamin D3 dose still right for me?"
        run_id = create_run(ac, question, [rid]).json()["data"]["run_id"]
        held = wait_run(ac, run_id)
        assert held["status"] == "held", held.get("error")
        assert ANSWER in held["synthesis"]["text"], "the stored answer is the referee's own words"
        assert len(held["differential"]["rows"]) >= 2, "a review with rows that could be mistaken for the text"
        assert ac.post(f"/api/swarm/runs/{run_id}/release").status_code == 200
        stored = store.get(uid, run_id)
        text = ac.get(f"/api/swarm/runs/{run_id}/export?format=txt").text
        html = shown(ac.get(f"/api/swarm/runs/{run_id}/export?format=html").text)
        for name, sheet in (("text sheet", text), ("HTML sheet", html)):
            for sentence in ("You take vitamin D3 2000 IU every day.", "Your pain was rated 2, 4, 6 at the three visits.",
                             "The visit note codes this as D50.9 and I10.", question, "Started Vitamin D3 2000 IU"):
                assert sentence in sheet, (name, sentence)
            assert "vitamin explanation" not in sheet and "explanation 50" not in sheet and "and an issue" not in sheet, name
            assert not re.search(r"\d statements? from [^.]* at the three visits", sheet), name
        # the sheets are made when they are asked for: what is stored, and so what Ask and Case read, is unchanged
        assert store.get(uid, run_id) == stored
        assert ac.get(f"/api/swarm/runs/{run_id}").json()["data"]["synthesis"]["text"] == stored["synthesis"]["text"]
        exported = json.loads(store.export_json(uid))["runs"][0]
        assert exported["synthesis"]["text"] == stored["synthesis"]["text"] and exported["question"] == question
        assert exported["records"][0]["title"] == "Started Vitamin D3 2000 IU"
    finally:
        h.close()
