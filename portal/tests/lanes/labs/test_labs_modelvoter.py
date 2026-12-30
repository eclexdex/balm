"""Voter B's reply shapes (modelvoter): the text path and the picture path.

The text path runs in JSON-object mode, where the gate makes the model answer
with one JSON object. Asked for a bare array there, the real model returned a
single row object and every PDF was stored as "degraded". The prompt now asks
for {"rows": [...]}; the reader takes that, a bare array and one bare row, and
it is the same reader for the picture path. Reply shapes below are the ones
the real models produced, with invented content. FakeAI, no network.
"""
from __future__ import annotations

import json

import pytest

from balm.core.ai import AIUnavailable
from balm.lanes.labs.engine import modelvoter
from balm.testing import FakeAI

from .conftest import model_script_from_gold, wait_job

ROWS = [  # every value invented
    {"name": "Glucose", "value": "112", "unit": "mg/dL", "reference_range": "70-99", "flag": "H",
     "panel": "METABOLIC PANEL", "collected": "2026-09-08", "note": None},
    {"name": "Sodium", "value": "140", "unit": "mmol/L", "reference_range": "135-145", "flag": None,
     "panel": "METABOLIC PANEL", "collected": "2026-09-08", "note": None},
    {"name": "Potassium", "value": "4.2", "unit": "mmol/L", "reference_range": "3.5-5.1", "flag": None,
     "panel": "METABOLIC PANEL", "collected": "2026-09-08", "note": None},
]
REPORT_TEXT = "SYNTHETIC LABORATORY\nGlucose 112 H 70-99 mg/dL\nSodium 140 135-145 mmol/L\nPotassium 4.2 3.5-5.1 mmol/L"

# name -> (reply text, number of rows it holds)
SHAPES = {
    "object_with_rows": (json.dumps({"rows": ROWS}), 3),
    "object_pretty_printed": (json.dumps({"rows": ROWS}, indent=2), 3),
    "bare_array": (json.dumps(ROWS, indent=2), 3),
    "one_bare_row": (json.dumps(ROWS[0]), 1),
    "fenced_object": ("```json\n" + json.dumps({"rows": ROWS}, indent=2) + "\n```", 3),
    "fenced_array": ("```json\n" + json.dumps(ROWS, indent=2) + "\n```", 3),
    "fenced_bare_row": ("```\n" + json.dumps(ROWS[0]) + "\n```", 1),
    "object_after_a_line_of_prose": ("Here are the rows:\n" + json.dumps({"rows": ROWS}), 3),
    "array_after_a_line_of_prose": ("Here are the rows:\n" + json.dumps(ROWS), 3),
    "object_between_two_lines_of_prose": ("Here you go:\n" + json.dumps({"rows": ROWS}) + "\nThat is every row.", 3),
    "array_between_two_lines_of_prose": ("Here you go:\n" + json.dumps(ROWS) + "\nThat is every row.", 3),
    "bare_row_after_a_line_of_prose": ("The only result:\n" + json.dumps(ROWS[0]), 1),
    "rows_object_missing_its_last_brace": (json.dumps({"rows": ROWS})[:-1], 3),
    "rows_holding_one_row_object": (json.dumps({"rows": ROWS[0]}), 1),
    "another_list_key": (json.dumps({"results": ROWS}), 3),
    "no_rows_found": (json.dumps({"rows": []}), 0),
    "empty_array": ("[]", 0),
}


def _chat(reply: str):
    fake = FakeAI().add_script(reply)
    return modelvoter.chat_rows(fake, REPORT_TEXT, purpose="labs.extraction", user_id="u_synthetic"), fake


def _vision(reply: str, which: int = 0):
    fake = FakeAI().add_script(reply)
    return modelvoter.vision_rows(fake, b"synthetic picture bytes", purpose="labs.extraction",
                                  user_id="u_synthetic", which=which), fake


def test_text_voter_asks_for_an_object_with_rows_in_json_object_mode():
    rows, fake = _chat(SHAPES["object_with_rows"][0])
    call = fake.calls[0]
    assert call["method"] == "chat" and call["json_mode"] is True and call["role"] == "chat"
    prompt = call["messages"][0]["content"]
    assert prompt == modelvoter._CHAT_PROMPT + REPORT_TEXT
    # JSON-object mode returns ONE object: the prompt must ask for one, never for a bare array
    assert '{"rows": [' in modelvoter._CHAT_PROMPT and "JSON object" in modelvoter._CHAT_PROMPT
    assert "JSON array" not in modelvoter._CHAT_PROMPT
    assert '{"rows": []}' in modelvoter._CHAT_PROMPT, "an empty report has a way to be said"
    assert [(r.name_raw, r.value_raw, r.unit_raw, r.range_raw, r.flag_raw) for r in rows] == [
        ("Glucose", "112", "mg/dL", "70-99", "H"),
        ("Sodium", "140", "mmol/L", "135-145", None),
        ("Potassium", "4.2", "mmol/L", "3.5-5.1", None)]
    assert {r.collected for r in rows} == {"2026-09-08"} and {r.panel_hint for r in rows} == {"METABOLIC PANEL"}


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_every_reply_shape_reads_the_same_on_the_text_path_and_the_picture_path(shape):
    reply, count = SHAPES[shape]
    from_text, _ = _chat(reply)
    from_picture_a, _ = _vision(reply, 0)
    from_picture_b, _ = _vision(reply, 1)
    assert len(from_text) == count
    assert from_text == from_picture_a == from_picture_b, "one reader: the two paths cannot drift apart"
    assert [r.name_raw for r in from_text] == [r["name"] for r in ROWS[:count]]
    assert [r.value_raw for r in from_text] == [r["value"] for r in ROWS[:count]]


def test_both_paths_go_through_the_one_reader(monkeypatch):
    seen = []

    def reader(text):
        seen.append(text)
        return []
    monkeypatch.setattr(modelvoter, "_rows_from_model_text", reader)
    _chat("reply to the text voter")
    _vision("reply to the picture voter", 0)
    _vision("reply to the second picture voter", 1)
    assert seen == ["reply to the text voter", "reply to the picture voter", "reply to the second picture voter"]


@pytest.mark.parametrize("reply", [
    "", "   \n", "I could not find a results table in this text.",
    json.dumps({"error": "no table found"}), json.dumps({"note": "nothing to transcribe"}),
    json.dumps({"rows": "none"}), json.dumps({"rows": None}), json.dumps({"rows": {"count": 0}}),
    "null", "42", '"Glucose 112"',
    # cut off mid-way: no row is picked out of the remains
    '{"rows": [{"name": "Glucose", "value": "112"}', '{"rows": [{"name": "Glucose", "value": "112"}, {"name": "Sod',
    '[{"name": "Glucose", "value": "112"}, {"na', '[{"name": "Glucose", "value": "112"}',
    '{"name": "Glucose", "value": "11', "```json\n[{\"name\": \"Glucose\", \"value\": \"112\"}, {\"na\n```",
])
def test_a_reply_that_holds_no_rows_shape_is_refused_on_both_paths(reply):
    """Not rows, so not a vote: the pipeline stores the report as degraded
    (text) or needs_review (picture) instead of inventing data."""
    with pytest.raises(AIUnavailable):
        _chat(reply)
    with pytest.raises(AIUnavailable):
        _vision(reply)


def test_real_shapes_of_cell_values_are_read_as_printed():
    reply = json.dumps({"rows": [
        {"name": "Glucose", "value": "112", "unit": "mg/dL", "reference_range": "70-99", "flag": "h",
         "panel": "", "collected": "09/08/2026", "note": ""},          # date not ISO, empty strings
        {"name": "Troponin", "value": "<0.01", "unit": "ng/mL", "reference_range": None, "flag": "",
         "panel": None, "collected": None, "note": None},              # comparator kept as printed
        {"name": "Basophils", "value": 0, "unit": "%"},                # a number typed as a number: 0 is a result
        {"name": "Calcium", "value": 9.4, "unit": "mg/dL"},
        {"name": "Sodium", "value": None}, {"name": "", "value": "7"},  # no value / no name: not a row
        {"name": "Chloride", "value": True}, "a stray string", 17, None,
    ]})
    rows, _ = _chat(reply)
    assert [(r.name_raw, r.value_raw) for r in rows] == [
        ("Glucose", "112"), ("Troponin", "<0.01"), ("Basophils", "0"), ("Calcium", "9.4")]
    assert rows[0].flag_raw == "H" and rows[0].collected is None and rows[0].panel_hint is None
    assert rows[0].note is None and rows[1].flag_raw is None


# ------------------------------------------------- through the intake job
def _upload(ac, path):
    return ac.upload("/api/labs/upload", files=[("files", (path.name, path.read_bytes(), "application/pdf"))])


def _ingest(harness, corpus_dir, reply: str):
    ac = harness.login("member")
    harness.fake_ai.script.clear()
    harness.fake_ai.add_script(reply)
    out = _upload(ac, corpus_dir / "A-portal-cmp.pdf").json()["data"][0]
    job = wait_job(ac, out["job_id"])
    assert job["status"] == "done", job
    call = [c for c in harness.fake_ai.calls if c["user_id"] == ac.user["id"]]
    assert len(call) == 1 and call[0]["method"] == "chat" and call[0]["json_mode"] is True
    body = ac.get(f"/api/labs/reports/{out['report_id']}").json()["data"]
    return job["result"], body


def _outcome(body):
    return sorted((f["group"], f["value_raw"], f["needs_confirm"], tuple(sorted(f["confirm_reasons"])))
                  for f in body["facts"])


def test_pdf_with_the_object_reply_is_a_full_two_voter_read(harness, key, corpus_dir):
    """The reply the real model gives in JSON-object mode once it is asked for
    an object: read exactly as the bare array was."""
    script = model_script_from_gold(key["files"]["A-portal-cmp.pdf"]["rows"])
    result, body = _ingest(harness, corpus_dir, json.dumps({"rows": script}, indent=2))
    assert result["status"] == "done" and result["degraded"] is False and result["facts"] == 6
    assert body["report"]["degraded_voter"] is False
    reasons = {r for f in body["facts"] for r in f["confirm_reasons"]}
    assert not reasons & {"single_voter", "ai_unavailable_single_voter", "voter_disagreement", "voter_row_mismatch"}
    assert sum(1 for f in body["facts"] if not f["needs_confirm"]) == 5, "both voters saw and agreed on them"
    as_array, array_body = _ingest(harness, corpus_dir, json.dumps(script))
    assert {k: v for k, v in as_array.items() if k != "report_id"} == \
        {k: v for k, v in result.items() if k != "report_id"}
    assert _outcome(array_body) == _outcome(body)


def test_pdf_with_one_bare_row_is_read_and_the_other_rows_wait_for_the_person(harness, key, corpus_dir):
    """What the model sent when asked for an array in JSON-object mode: one row
    object. It is a vote on that row only. Nothing is accepted on one voter's
    word: every other row goes to the person to check."""
    script = model_script_from_gold(key["files"]["A-portal-cmp.pdf"]["rows"])
    glucose = next(r for r in script if r["name"].lower().startswith("glucose"))
    result, body = _ingest(harness, corpus_dir, json.dumps(glucose))
    assert result["status"] == "done" and result["degraded"] is False and result["facts"] == 6
    assert result["needs_confirm"] == 5
    assert [f["group"] for f in body["facts"] if not f["needs_confirm"]] == ["glu_serum"]
    for fact in body["facts"]:
        if fact["needs_confirm"]:
            assert "single_voter" in fact["confirm_reasons"], fact["group"]


def test_pdf_with_a_reply_that_is_not_rows_is_stored_degraded(harness, corpus_dir):
    result, body = _ingest(harness, corpus_dir, json.dumps({"note": "no result table found"}))
    assert result["status"] == "degraded" and result["degraded"] is True and result["facts"] == 6
    assert body["report"]["degraded_voter"] is True
    assert all(f["needs_confirm"] and "ai_unavailable_single_voter" in f["confirm_reasons"] for f in body["facts"])
