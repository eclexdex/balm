"""Round Table (balm.lanes.ask.roundtable) — pure-behavior tests of handle().

Synthetic data only. handle(rc, body, records, space) is tested with rc=None:
it must make no DB/network calls of its own (the parent owns auth, consents,
records, revision, persistence and the route). Views never mutate the space;
every non-view op validates its input, requires explicit patient decisions,
and returns the fresh workspace so the panel can refetch-free render.
"""
from __future__ import annotations

import copy
import json

import pytest

from balm.core.web import ApiError, BadRequest, NotFoundE
from balm.lanes.ask.corpus import Record
from balm.lanes.ask.roundtable import handle


def rec(ref="visit:visit:v1", card="visit", kind="Visit", title="Visit at Example Valley Clinic",
        date="2026-02-03", text="Reason for the visit: numbness and tingling in the left hand for two weeks",
        open_type="visit", open_id="v1"):
    return Record(ref=ref, card=card, kind=kind, title=title, date=date, text=text,
                  open_type=open_type, open_id=open_id)


RECORDS = [
    rec(),
    rec(ref="labs:report:l1", card="labs", kind="Lab results", title="Metabolic Panel",
        date="2026-09-08", text="Glucose: 112 mg/dL; flagged high.\nHemoglobin A1c: 6.1 %.",
        open_type="report", open_id="l1"),
    rec(ref="imaging:study:i1", card="imaging", kind="Imaging study", title="MRI of the left ankle",
        date="2026-07-01", text="MRI ordered at the visit; study performed, report pending.",
        open_type="study", open_id="i1"),
]


def view(space: dict, records=RECORDS) -> dict:
    out = handle(None, {"op": "view"}, records, space)
    json.dumps(out)                      # the parent serializes it: must be plain JSON
    return out


def act(space: dict, **body) -> dict:
    return handle(None, body, RECORDS, space)


# ---------------------------------------------------------------- view
def test_first_view_is_an_empty_workspace_not_an_error():
    out = view({})
    assert out["phase"] == "before"
    for key in ("agenda", "checklist", "notes", "questions", "proposals"):
        assert out[key] == []
    assert out["clarify"] == {"to": "", "text": ""}
    assert out["encounter_note"] == ""
    assert out["comparison"]["note_present"] is False
    assert out["brief"]["text"] == "" and out["brief"]["edited"] is False
    assert out["counts"]["agenda"] == 0
    assert isinstance(out["limits"]["agenda"], int)


def test_view_never_mutates_the_space():
    space = {}
    before = copy.deepcopy(space)
    view(space)
    assert space == before
    act(space, op="agenda_add", text="Ask about the numbness")
    before = copy.deepcopy(space)
    for _ in range(3):
        view(space)
    assert space == before


def test_bad_bodies_are_rejected():
    with pytest.raises(BadRequest):
        handle(None, "not a dict", RECORDS, {})
    with pytest.raises(BadRequest):
        handle(None, {"op": 7}, RECORDS, {})
    with pytest.raises(BadRequest):
        handle(None, {"op": "teleport"}, RECORDS, {})


# ---------------------------------------------------------------- agenda
def test_agenda_add_trims_ids_and_requires_text():
    space = {}
    out = act(space, op="agenda_add", text="  Ask about the numbness  ")
    item = out["agenda"][0]
    assert item["text"] == "Ask about the numbness"
    assert item["done"] is False
    assert out["counts"]["agenda"] == 1
    with pytest.raises(BadRequest):
        act(space, op="agenda_add", text="   ")
    with pytest.raises(BadRequest):
        act(space, op="agenda_add", text="x" * 301)


def test_agenda_no_duplicates_in_any_shape():
    space = {}
    act(space, op="agenda_add", text="Review the MRI report")
    with pytest.raises(BadRequest):
        act(space, op="agenda_add", text="  review the   MRI report ")
    assert view(space)["counts"]["agenda"] == 1


def test_agenda_order_is_the_patients_and_move_respects_edges():
    space = {}
    for text in ("first", "second", "third"):
        act(space, op="agenda_add", text=text)
    ids = [i["id"] for i in view(space)["agenda"]]
    out = act(space, op="agenda_move", id=ids[2], dir="up")
    assert [i["id"] for i in out["agenda"]] == [ids[0], ids[2], ids[1]]
    with pytest.raises(BadRequest):
        act(space, op="agenda_move", id=ids[0], dir="up")      # already at the top
    with pytest.raises(BadRequest):
        act(space, op="agenda_move", id=ids[1], dir="down")    # already at the bottom
    with pytest.raises(BadRequest):
        act(space, op="agenda_move", id=ids[1], dir="sideways")
    with pytest.raises(NotFoundE):
        act(space, op="agenda_move", id="a99", dir="up")


def test_agenda_done_edit_delete_and_membership():
    space = {}
    act(space, op="agenda_add", text="Ask about sleep")
    item_id = view(space)["agenda"][0]["id"]
    assert act(space, op="agenda_done", id=item_id, done=True)["agenda"][0]["done"] is True
    assert act(space, op="agenda_done", id=item_id, done=False)["agenda"][0]["done"] is False
    assert act(space, op="agenda_edit", id=item_id, text="Ask about sleep and splints")["agenda"][0]["text"] \
        == "Ask about sleep and splints"
    with pytest.raises(BadRequest):
        act(space, op="agenda_done", id=item_id, done="yes")
    assert act(space, op="agenda_delete", id=item_id)["counts"]["agenda"] == 0
    for op in ("agenda_done", "agenda_edit", "agenda_delete", "agenda_move"):
        with pytest.raises(NotFoundE):
            act(space, op=op, id=item_id, text="x", dir="up", done=True)


def test_agenda_cap():
    space = {}
    for i in range(60):
        act(space, op="agenda_add", text=f"Item number {i}")
    with pytest.raises(BadRequest):
        act(space, op="agenda_add", text="One item too many")


# ---------------------------------------------------------------- evidence links
def test_agenda_items_carry_links_only_to_records_that_carry_them():
    space = {}
    act(space, op="agenda_add", text="Discuss the numbness in the left hand")
    act(space, op="agenda_add", text="Plan the weekend hiking trip")
    out = view(space)
    linked, unlinked = out["agenda"][0]["evidence"], out["agenda"][1]["evidence"]
    assert any(e["ref"] == "visit:visit:v1" for e in linked)
    assert all(e["href"].startswith("/app/") for e in linked)
    assert unlinked == []                    # an unrelated item must never get links
    mri = [e for e in linked if e["ref"] == "imaging:study:i1"]
    assert mri == []                          # "numbness..." does not name the MRI record


def test_evidence_links_come_only_from_the_records_given():
    space = {}
    act(space, op="agenda_add", text="Ask about the Hemoglobin A1c result")
    out = view(space)                          # full records: the lab links
    assert any(e["ref"] == "labs:report:l1" for e in out["agenda"][0]["evidence"])
    out = view(space, records=[])              # no records given: nothing may be linked
    assert out["agenda"][0]["evidence"] == []


# ---------------------------------------------------------------- checklist / notes / questions
def test_checklist_is_independent_and_interactive():
    space = {}
    act(space, op="agenda_add", text="Bring the medication list")
    out = act(space, op="checklist_add", text="Bring the medication list")   # same words: fine here
    cid = out["checklist"][0]["id"]
    assert out["checklist"][0]["done"] is False
    assert act(space, op="checklist_done", id=cid, done=True)["checklist"][0]["done"] is True
    assert act(space, op="checklist_delete", id=cid)["counts"]["checklist"] == 0
    with pytest.raises(NotFoundE):
        act(space, op="checklist_done", id="c9", done=True)
    with pytest.raises(BadRequest):
        act(space, op="checklist_add", text="")


def test_notes_are_manual_first_and_keep_only_what_the_patient_added():
    space = {}
    out = act(space, op="note_add", text="Doctor said: splint at night.")
    assert out["notes"][0]["source"] == "manual"
    out = act(space, op="note_add", text="From the recording.", source="transcription")
    assert out["notes"][1]["source"] == "transcription"
    with pytest.raises(BadRequest):
        act(space, op="note_add", text="x", source="browser_cloud")
    with pytest.raises(BadRequest):
        act(space, op="note_add", text="")
    nid = view(space)["notes"][1]["id"]
    assert act(space, op="note_delete", id=nid)["counts"]["notes"] == 1
    with pytest.raises(NotFoundE):
        act(space, op="note_delete", id="n9")


def test_notes_multiline_is_kept_and_capped():
    space = {}
    out = act(space, op="note_add", text="line one\nline two")
    assert "line one" in out["notes"][0]["text"] and "line two" in out["notes"][0]["text"]
    with pytest.raises(BadRequest):
        act(space, op="note_add", text="x" * 4001)


def test_questions_have_lifecycle_and_answered_needs_an_answer():
    space = {}
    act(space, op="question_add", text="Is the numbness worsening?")
    qid = view(space)["questions"][0]["id"]
    assert act(space, op="question_update", id=qid, status="asked")["questions"][0]["status"] == "asked"
    with pytest.raises(BadRequest):
        act(space, op="question_update", id=qid, status="answered")
    out = act(space, op="question_update", id=qid, status="answered", answer="Yes, at night.")
    assert out["questions"][0] == {**out["questions"][0], "status": "answered", "answer": "Yes, at night."}
    with pytest.raises(BadRequest):
        act(space, op="question_update", id=qid, status="dropped")
    assert act(space, op="question_delete", id=qid)["counts"]["questions"] == 0


# ---------------------------------------------------------------- proposals
def test_proposals_review_confirm_dismiss_reopen_with_decision():
    space = {}
    out = act(space, op="proposal_add", title="Repeat the EMG in three months", due="2027-03-01")
    pid = out["proposals"][0]["id"]
    assert out["proposals"][0]["state"] == "proposed" and out["proposals"][0]["due"] == "2027-03-01"
    assert act(space, op="proposal_add", title="No due date needed", due="")["proposals"][1]["due"] == ""
    for bad in ("2026-13-01", "not-a-day", "03/01/2027", "03-01-2027"):
        with pytest.raises(BadRequest):
            act(space, op="proposal_add", title="Bad due", due=bad)
    with pytest.raises(BadRequest):
        act(space, op="proposal_confirm", id=pid)                      # no decision given
    with pytest.raises(BadRequest):
        act(space, op="proposal_confirm", id=pid, decision="maybe")
    assert act(space, op="proposal_confirm", id=pid, decision="confirm")["proposals"][0]["state"] == "confirmed"
    again = act(space, op="proposal_confirm", id=pid, decision="confirm")  # idempotent
    assert again["proposals"][0]["state"] == "confirmed"
    assert act(space, op="proposal_dismiss", id=pid, decision="dismiss")["proposals"][0]["state"] == "dismissed"
    assert act(space, op="proposal_reopen", id=pid)["proposals"][0]["state"] == "proposed"
    with pytest.raises(NotFoundE):
        act(space, op="proposal_confirm", id="p9", decision="confirm")


# ---------------------------------------------------------------- clarify / encounter note / brief / phase
def test_clarify_message_is_a_draft_the_patient_owns():
    space = {}
    act(space, op="clarify_save", to="Dr. Sample Rivera", text="Did the MRI report arrive?")
    out = view(space)
    assert out["clarify"] == {"to": "Dr. Sample Rivera", "text": "Did the MRI report arrive?"}
    assert act(space, op="clarify_clear")["clarify"] == {"to": "", "text": ""}


def test_encounter_note_comparison_covered_versus_missing():
    space = {}
    act(space, op="agenda_add", text="Discuss the numbness in the left hand")
    act(space, op="agenda_add", text="Review the Hemoglobin A1c result")
    act(space, op="question_add", text="Do I need another MRI of the ankle?")
    act(space, op="encounter_note_set",
        text="Patient discussed ongoing numbness and tingling in the left hand. Plan: continue splint.")
    out = view(space)
    assert out["comparison"]["note_present"] is True
    covered = [i["text"] for i in out["comparison"]["covered"]]
    missing = [i["text"] for i in out["comparison"]["missing"]]
    assert covered == ["Discuss the numbness in the left hand"]
    assert "Review the Hemoglobin A1c result" in missing
    assert out["comparison"]["asked_covered"] == [] and out["comparison"]["asked_missing"] == 1
    assert act(space, op="encounter_note_clear")["comparison"]["note_present"] is False


def test_brief_edits_over_the_generated_blocks():
    space = {}
    act(space, op="agenda_add", text="Ask about the numbness")
    out = view(space)
    assert out["brief"]["edited"] is False and len(out["brief"]["blocks"]) >= 1
    act(space, op="brief_edit", text="My own short brief: hand numbness, ask about splint and A1c.")
    out = view(space)
    assert out["brief"]["edited"] is True
    assert out["brief"]["text"].startswith("My own short brief")
    act(space, op="brief_reset")
    assert view(space)["brief"]["edited"] is False
    with pytest.raises(BadRequest):
        act(space, op="brief_edit", text="x" * 12001)


def test_phases_are_a_closed_set():
    space = {}
    for phase in ("during", "after", "before"):
        assert act(space, op="phase_set", phase=phase)["phase"] == phase
    with pytest.raises(BadRequest):
        act(space, op="phase_set", phase="middle")


# ---------------------------------------------------------------- clearing
def test_clear_all_needs_an_explicit_yes_and_empties_everything():
    space = {}
    act(space, op="agenda_add", text="Anything")
    act(space, op="note_add", text="A note")
    for falsy in (None, False, "yes", 1):
        with pytest.raises(BadRequest):
            act(space, op="clear_all", confirm=falsy)
    out = act(space, op="clear_all", confirm=True)
    assert out["counts"] == {"agenda": 0, "checklist": 0, "notes": 0, "questions": 0, "proposals": 0}
    assert out["encounter_note"] == "" and out["brief"]["edited"] is False
    # it works again afterwards
    assert act(space, op="agenda_add", text="Anything")["counts"]["agenda"] == 1


# ---------------------------------------------------------------- space hygiene
def test_space_stays_small_and_json_plain():
    space = {}
    act(space, op="agenda_add", text="Ask about the numbness")
    act(space, op="note_add", text="Splint at night")
    act(space, op="proposal_add", title="Repeat the EMG", due="2027-03-01")
    view(space)
    json.dumps(space)
    assert len(json.dumps(space)) < 3_000_000
    assert set(space.keys()) <= {"phase", "seq", "agenda", "checklist", "notes",
                                 "questions", "proposals", "clarify", "encounter_note", "brief_text"}


# ---------------------------------------------------------------- guardian handoff
def test_guardian_handoff_recorded_only_after_confirm_and_idempotent():
    space = {}
    out = act(space, op="proposal_add", title="Repeat the EMG in three months", due="2027-03-01")
    pid = out["proposals"][0]["id"]
    assert out["proposals"][0]["handed"] is False             # fresh steps are never handed
    with pytest.raises(BadRequest):                           # not confirmed yet: nothing to record
        act(space, op="proposal_handoff", id=pid)
    with pytest.raises(NotFoundE):
        act(space, op="proposal_handoff", id="p99")
    act(space, op="proposal_confirm", id=pid, decision="confirm")
    out = act(space, op="proposal_handoff", id=pid)
    assert out["proposals"][0]["handed"] is True
    assert out["proposals"][0]["state"] == "confirmed"
    again = act(space, op="proposal_handoff", id=pid)         # idempotent: recording again changes nothing
    assert again["proposals"][0]["handed"] is True
    # the view reports it, and a view still never mutates
    before = copy.deepcopy(space)
    assert view(space)["proposals"][0]["handed"] is True
    assert space == before
    # reopening sends it back for review: a re-send must be a fresh explicit confirm
    assert act(space, op="proposal_reopen", id=pid)["proposals"][0]["handed"] is False
    with pytest.raises(BadRequest):
        act(space, op="proposal_handoff", id=pid)
    act(space, op="proposal_confirm", id=pid, decision="confirm")
    assert act(space, op="proposal_handoff", id=pid)["proposals"][0]["handed"] is True
    act(space, op="proposal_dismiss", id=pid, decision="dismiss")
    with pytest.raises(BadRequest):
        act(space, op="proposal_handoff", id=pid)


def test_handoff_touches_only_that_proposal():
    space = {}
    act(space, op="agenda_add", text="Ask about the numbness")
    act(space, op="note_add", text="Splint at night")
    act(space, op="proposal_add", title="Referral to neurology", due="")
    pid = view(space)["proposals"][0]["id"]
    act(space, op="proposal_confirm", id=pid, decision="confirm")
    before = copy.deepcopy(space)
    act(space, op="proposal_handoff", id=pid)
    assert space["agenda"] == before["agenda"]
    assert space["notes"] == before["notes"]
    assert space["phase"] == before["phase"]
    assert space["proposals"][0]["handed"] is True            # the one intended change
