"""ERRATA E19 — the threaded image read: the plan (marker found and not found,
pre/post-contrast pairing, the turn cap), the frozen pictures-only verdict, where
directions come from, the reconciliation with the record and the code-made
disagreement notice, and the job's behaviour when turns fail.

Synthetic DICOM and the fake AI client only. `calls` records what each model
call was handed: its pictures, the prompt, and the conversation before it."""
from __future__ import annotations

import io
import json

import numpy as np
import pytest
from PIL import Image
from pydicom.uid import generate_uid

import imaging_synthetic as synth
from balm.core import ai as ai_mod
from balm.core import audit as audit_mod
from balm.core import blobs as blobs_mod
from balm.core import consent as consent_mod
from balm.core import crypto as crypto_mod
from balm.core import db as db_mod
from balm.lanes.imaging.engine import airead, orient, readplan, store, threaded
from imaging_conftest import upload_files, wait_job

AXIAL = [1, 0, 0, 0, 1, 0]
CORONAL = [1, 0, 0, 0, 0, -1]
SAGITTAL = [0, 1, 0, 0, 0, -1]
VERDICT = {
    "abnormal": "yes", "where": "directly under the marker, between the skin and the bone",
    "features_sure": [
        {"feature": "A round area under the marker that is bright on the fluid-sensitive series.",
         "series": 2, "pictures": [3]},
        {"feature": "It is dark on the first series.", "series": 1, "pictures": [2, 3]}],
    "most_likely": "a fluid-filled cyst", "alternatives": ["a solid lump", "an inflamed tendon sheath"],
    "could_not_determine": ["whether it connects to the joint"]}
RECONCILE = {"fits": ["a lump that came up over two weeks fits a fluid-filled cyst"],
             "conflicts": ["the record places it on the palm side; the pictures did not show which side"],
             "how_soon": "within 1-2 weeks", "why_that_soon": "It is growing and it hurts."}


def series_files(study_uid, *, modality="MR", desc="SAG T1", number=1, slices=6, rows=24, cols=24,
                 orientation=None, spacing=3.0, body_part="ANKLE", study_desc="MRI ANKLE LT W WO CONTRAST",
                 study_date="20261001", bits=16, tags=None, sop_class="1.2.840.10008.5.1.4.1.1.4"):
    """One series of a synthetic study as DICOM files (invented pixels). With
    `orientation` each slice also carries its position along the slice normal."""
    series_uid = generate_uid(prefix="2.25.7100.")
    out = []
    for i in range(slices):
        ds = synth._base(modality, study_uid, series_uid, generate_uid(prefix="2.25.7200."), rows, cols,
                         study_date=study_date, body_part=body_part, series_desc=desc,
                         study_desc=study_desc, patient_id="SYN-E19", series_number=number,
                         instance_number=i + 1, bits=bits, window=(120, 240) if bits == 8 else (500, 1000),
                         sop_class=sop_class)
        if orientation:
            row, col = orientation[:3], orientation[3:]
            normal = np.cross(row, col)
            ds.ImageOrientationPatient = orientation
            ds.ImagePositionPatient = [float(x) for x in normal * spacing * i]
        for key, value in (tags or {}).items():
            setattr(ds, key, value)
        img = synth._phantom(rows, cols, slice_i=i, base=100.0 if bits == 8 else 600.0)
        arr = np.clip(img, 0, 255).astype(np.uint8) if bits == 8 else np.clip(img, 0, 4095).astype(np.uint16)
        out.append((f"s{number}-{i}.dcm", synth._encode(ds, arr)))
    return out


def upload_study(ac, series: list[list[tuple[str, bytes]]]) -> dict:
    files = [f for s in series for f in s]
    job, _ = upload_files(ac, files)
    assert job["status"] == "done" and job["result"]["ok"] == len(files), job
    study_id = job["result"]["studies"][0]["study_id"]
    return ac.get(f"/api/imaging/studies/{study_id}").json()["data"]


def read(ac, study_id) -> dict:
    r = ac.post(f"/api/imaging/studies/{study_id}/ai-read")
    assert r.status_code == 200, r.text
    return wait_job(ac, r.json()["data"]["job_id"], timeout=120)


def draft_of(ac, study_id) -> dict:
    return ac.get(f"/api/imaging/studies/{study_id}").json()["data"]["ai_drafts"][0]["draft"]


def marker(*numbers) -> str:
    return json.dumps({"marker_pictures": list(numbers), "where_in_picture": "at the top edge"})


def choose(series, question="Is it bright on this series?", why="it would settle fluid against solid") -> str:
    return json.dumps({"series": series, "question": question, "why": why} if series is not None
                      else {"series": None, "why": why})


def script(harness, *replies) -> None:
    """Queue the model's replies in call order. A reply is text, a dict (sent as
    JSON) or ("text", "timeout" | "truncated" | True) for a call that fails."""
    for reply in replies:
        if isinstance(reply, tuple):
            harness.fake_ai.add_script(reply[0], fail=reply[1])
        else:
            harness.fake_ai.add_script(reply if isinstance(reply, str) else json.dumps(reply))


def size_of(picture: bytes) -> tuple[int, int, str]:
    img = Image.open(io.BytesIO(picture))
    return img.width, img.height, img.format


def _reads_setting(n: int):
    """Set the running app's imaging_picture_reads; -> a function that puts it back."""
    from balm.core import jobs as jobs_mod

    settings = jobs_mod._APP.state.settings
    before = settings.imaging_picture_reads
    object.__setattr__(settings, "imaging_picture_reads", n)      # Settings is frozen
    return lambda: object.__setattr__(settings, "imaging_picture_reads", before)


@pytest.fixture(autouse=True)
def one_read(request):
    """Most tests here are about ONE read (one conversation). The draft is built
    from several (the install's setting, default 3); the agreement tests ask for
    `three_reads`."""
    if "harness" not in request.fixturenames:
        yield
        return
    request.getfixturevalue("harness")
    restore = _reads_setting(1)
    yield
    restore()


@pytest.fixture()
def three_reads(harness):
    restore = _reads_setting(3)
    yield
    restore()


@pytest.fixture()
def calls(harness, monkeypatch):
    """Every model call of the read, in order: {purpose, prompt, pictures,
    thread, thinking, before, stage}. `before` is the conversation the call
    carried ahead of its own prompt (text only); `stage` the job's stage then."""
    seen: list[dict] = []
    real = harness.fake_ai.vision

    def vision(png, prompt, **kw):
        thread = png if isinstance(png, ai_mod.VisionThread) else None
        row = db_mod.get_db().execute(
            "SELECT progress_stage FROM jobs WHERE status='running' AND kind='imaging.read'"
            " ORDER BY updated DESC LIMIT 1").fetchone()
        seen.append({"purpose": kw.get("purpose"), "prompt": prompt, "thread": thread is not None,
                     "thinking": thread is not None and thread.thinking,
                     "pictures": [it if isinstance(it, tuple) else ("", it) for it in png],
                     "before": thread.outline() if thread is not None else [],
                     "stage": row["progress_stage"] if row else None})
        return real(png, prompt, **kw)

    monkeypatch.setattr(harness.fake_ai, "vision", vision)
    return seen


def ankle_mri(ac, **kw):
    """Four series as an MRI of a ankle comes: a sagittal T1, a coronal STIR, and
    a coronal T1 before and after contrast. Listed as series 1 to 4."""
    uid = generate_uid(prefix="2.25.7000.")
    return upload_study(ac, [
        series_files(uid, desc="SAG T1", number=3, slices=20, **kw),
        series_files(uid, desc="COR STIR", number=5, slices=8, **kw),
        series_files(uid, desc="COR T1", number=7, slices=8, **kw),
        series_files(uid, desc="COR T1 POST", number=9, slices=8, **kw)])


# ------------------------------------------------------------------ the whole read
RECORD_WORDS = ("Lump on the palm", "Firm, grew over two weeks", "RECORD", "2026-09-22", "MRI ANKLE LT")


def _visit(ac, reason="Lump on the palm side of my left ankle", summary="Firm, grew over two weeks."):
    assert ac.post("/api/visit/visits", json={
        "visit_date": "2026-09-22", "facility": "Example Hand Clinic", "provider": "Dr. Ada Fake",
        "reason": reason, "summary": summary}).status_code == 200


def _whole_read(harness, ac):
    study = ankle_mri(ac)
    _visit(ac)
    script(harness, marker(9, 10, 11), "Under the marker there is a round dark area.",
           choose(2), marker(), "It is bright on this series.",
           choose(None, why="the picture is consistent"), VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    return study, job


def test_one_conversation_looks_series_by_series_then_gives_a_verdict_then_sees_the_record(harness, ac, calls):
    study, job = _whole_read(harness, ac)
    assert [c["purpose"] for c in calls] == [
        "imaging_read_locate", "imaging_read_look", "imaging_read_choose", "imaging_read_locate",
        "imaging_read_look", "imaging_read_choose", "imaging_read_verdict", "imaging_read_record"]
    locate, look, pick, _locate2, look2, _pick2, verdict, record = calls
    # the marker search is a one-turn conversation of its own: every slice, small, never enlarged
    assert locate["thinking"] and locate["prompt"] == airead.LOCATE_QUESTION
    assert [cap for cap, _p in locate["pictures"]] == [f"Picture {n}" for n in range(1, 21)]
    assert size_of(locate["pictures"][0][1]) == (24, 24, "JPEG")
    assert locate["before"] == [{"role": "user", "pictures": 20, "text": airead.locate_lead(20, "MR", "sagittal", False)}]
    assert locate["before"][0]["text"].startswith("These are all 20 pictures of one series of MRI pictures "
                                                  "(sagittal plane), in order, shown small.")
    assert "On which picture numbers is such a marker visible" in locate["prompt"]
    # everything else is ONE conversation, and it starts on the pre-contrast T1; thinking is on throughout
    assert all(c["thread"] and c["thinking"] for c in calls)
    assert all(c["before"][0]["role"] == "system" for c in calls if c["purpose"] != "imaging_read_locate")
    assert [cap for cap, _p in look["pictures"]] == [f"Series 1, picture {n} of 20" for n in range(6, 15)], \
        "the marker's slices 9-11 and three either side"
    assert size_of(look["pictures"][0][1]) == (768, 768, "JPEG"), "enlarged to 768 px on the short side"
    system, lead = look["before"]
    assert system["role"] == "system" and "[1] SAG T1 - sagittal plane, 20 slices" in system["text"]
    assert "[4] COR T1 POST - coronal plane, 8 slices" in system["text"]
    assert lead == {"role": "user", "pictures": 9,
                    "text": "Series 1 (SAG T1, sagittal plane): 9 of its 20 slices, chosen around the skin marker."}
    assert look["prompt"] == airead.FIRST_QUESTION_MARKER
    # the model chooses the next series and its question from the list
    assert pick["pictures"] == [] and "Which series do you want next" in pick["prompt"]
    assert "up to 3 more series" in pick["prompt"]
    assert look2["prompt"] == "Is it bright on this series?"
    assert look2["before"][-1]["text"].startswith("Series 2 (COR STIR, coronal plane): all 8 of its slices. "
                                                  "No skin marker was found on this series.")
    # every call resends the conversation: by the verdict it holds both series' pictures and answers
    said = [(m["role"], m["pictures"]) for m in verdict["before"]]
    assert said == [("system", 0), ("user", 9), ("assistant", 0), ("user", 0), ("assistant", 0),
                    ("user", 8), ("assistant", 0), ("user", 0), ("assistant", 0)]
    assert verdict["before"][2]["text"] == "Under the marker there is a round dark area."
    assert verdict["prompt"] == airead.verdict_question("none")
    assert [c["stage"] for c in calls] == [
        "read1/1:locate:1:5:1", "read1/1:look:1:5:1", "read1/1:choose:1:5", "read1/1:locate:2:5:2",
        "read1/1:look:2:5:2", "read1/1:choose:2:5", "read1/1:verdict", "record"]
    assert job["stage"] == "done" and job["progress"] == 100


def test_nothing_about_the_person_reaches_the_model_before_the_verdict(harness, ac, calls):
    study, _job = _whole_read(harness, ac)
    *pictures_only, record = calls
    for call in pictures_only:
        seen = call["prompt"] + " ".join(m["text"] for m in call["before"])
        for words in RECORD_WORDS:
            assert words not in seen, f"{call['purpose']} must not see {words!r}"
    assert "You have not been told anything about this person's history" in pictures_only[-1]["prompt"]
    # the record arrives only after the verdict, in the same conversation, with three questions
    assert record["before"][-1] == {"role": "assistant", "pictures": 0, "text": json.dumps(VERDICT)}
    for words in RECORD_WORDS:
        assert words in record["prompt"]
    assert "Your verdict above is now fixed" in record["prompt"]
    for asked in ('"fits"', '"conflicts"', '"how_soon"', "Do not take a location, a side or a diagnosis"):
        assert asked in record["prompt"]
    # no ids, names of places or people, or account details go to the model
    for leak in (ac.user["id"], ac.user["email"], study["id"], "Example Hand Clinic", "Dr. Ada Fake", "SYN-E19"):
        assert all(leak not in c["prompt"] + " ".join(m["text"] for m in c["before"]) for c in calls)
    rows = [e for e in audit_mod.for_subject(ac.user["id"], limit=200) if e["action"] == "imaging.context_read"]
    assert sorted(e["target_id"] for e in rows) == ["meds", "records", "visit"]


STORED_REPORT = """Synthetic Imaging Center
RADIOLOGY REPORT

Exam: MRI left ankle without and with contrast
Date of Exam: 10/01/2026
Indication: Lump.
Technique: Multiplanar images of the ankle before and after intravenous contrast.
Comparison: None.
Findings: A 9 mm STORED-REPORT-FINDING lesion with a thin rim.
Impression: STORED-REPORT-IMPRESSION, most likely a synthetic cyst.
"""


def test_a_report_stored_in_records_and_linked_to_the_study_is_shown_at_the_comparison_step(harness, ac, calls):
    study = ankle_mri(ac)
    _visit(ac)
    up = ac.upload("/api/records/documents", [("file", ("synthetic-report.txt", STORED_REPORT.encode(),
                                                         "text/plain"))])
    assert up.status_code == 200, up.text
    doc = up.json()["data"][0]["document"]
    asked = ac.post(f"/api/records/documents/{doc['id']}/read", json={"ai": False})
    assert asked.status_code == 200, asked.text
    assert wait_job(ac, asked.json()["data"]["job_id"])["status"] == "done"
    offered = [p for p in ac.get("/api/records/proposals").json()["data"]["proposals"]
               if p["kind"] == "imaging_report"]
    assert len(offered) == 1, "Records offers to link the report to the scan of that day"
    assert ac.post(f"/api/records/proposals/{offered[0]['id']}/confirm", json={}).status_code == 200
    script(harness, marker(9, 10, 11), "Under the marker there is a round dark area.",
           choose(2), marker(), "It is bright on this series.",
           choose(None, why="the picture is consistent"), VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    *pictures_only, record = calls
    for call in pictures_only:
        seen = call["prompt"] + " ".join(m["text"] for m in call["before"])
        assert "STORED-REPORT" not in seen, f"{call['purpose']} must not see the stored report"
    assert record["purpose"] == "imaging_read_record"
    block = record["prompt"].split("<<<RECORD\n")[1].split("\nRECORD>>>")[0]
    assert "Report stored in Records for this study (a document linked to it):\n- An imaging report, dated " \
           "2026-10-01 (the day of the study): Synthetic Imaging Center RADIOLOGY REPORT" in block
    assert "STORED-REPORT-FINDING" in block and block.rstrip().endswith("most likely a synthetic cyst.")
    assert doc["id"] not in record["prompt"]
    # Records also put the report on the study as a note headed with the file's name: the note is read
    # (it is the person's record), the file name is not passed on
    assert "- On this study: Radiologist's report: Synthetic Imaging Center RADIOLOGY REPORT" in block
    assert "synthetic-report.txt" not in record["prompt"] and "from the document" not in record["prompt"]
    history = draft_of(ac, study["id"])["history"]
    assert history["attached"] and history["sections"][-1] == "report for this study"
    assert "STORED-REPORT-IMPRESSION" in history["text"], "the person sees what the AI was shown"
    rows = [e for e in audit_mod.for_subject(ac.user["id"], limit=200) if e["action"] == "imaging.context_read"]
    assert sorted(e["target_id"] for e in rows) == ["meds", "records", "visit"], "one row per card read"


def test_the_draft_keeps_the_verdict_the_reconciliation_and_what_was_looked_at_apart(harness, ac, calls):
    study, job = _whole_read(harness, ac)
    draft = draft_of(ac, study["id"])
    assert (draft["version"], draft["method"], draft["label"], draft["status"]) == (3, "threaded-1", "aiDraft", "ok")
    assert draft["note"].startswith("AI draft")
    verdict = draft["pictures_only"]
    assert verdict["status"] == "ok" and verdict["abnormal"] == "yes"
    assert verdict["most_likely"] == "a fluid-filled cyst"
    assert verdict["alternatives"] == ["a solid lump", "an inflamed tendon sheath"]
    assert verdict["could_not_determine"] == ["whether it connects to the joint"]
    assert verdict["frozen"]["before_record"] is True and airead.frozen_intact(verdict)
    bright, dark = verdict["features_sure"]
    ids = [s["id"] for s in study["series"]]
    assert bright["series"] == [ids[1]] and bright["series_names"] == ["COR STIR"] and bright["pictures"] == [3]
    assert bright["frame_ref"] == {"instance": study["series"][1]["instances"][2]["id"], "frame": 0,
                                   "series": ids[1]}
    assert dark["series"] == [ids[0]] and dark["pictures"] == [], "pictures 2 and 3 of series 1 were not shown"
    assert "frame_ref" not in dark
    # the same things as `findings`, the shape earlier drafts used; no percentages anywhere
    assert [f["finding"] for f in draft["findings"]] == [f["feature"] for f in verdict["features_sure"]]
    assert "confidence" not in json.dumps(draft) and "%" not in json.dumps(draft["pictures_only"])
    # the reconciliation is its own section
    rec = draft["reconciliation"]
    assert (rec["status"], rec["how_soon"]) == ("ok", "within 1-2 weeks")
    assert rec["fits"] == RECONCILE["fits"] and rec["conflicts"] == RECONCILE["conflicts"]
    assert draft["history"]["attached"] is True and "Lump on the palm side" in draft["history"]["text"]
    # what was looked at: series, slices, the questions asked
    one, two = draft["turns"]
    assert (one["series_number"], one["name"], one["pictures"], one["chosen_by"]) == (
        1, "SAG T1", list(range(6, 15)), "plan")
    assert one["localisation"] == "around the skin marker" and one["marker_pictures"] == [9, 10, 11]
    assert (two["series_number"], two["pictures"], two["chosen_by"], two["why"]) == (
        2, list(range(1, 9)), "ai", "it would settle fluid against solid")
    assert two["localisation"] == "every slice: no skin marker was found on it"
    assert two["question"] == "Is it bright on this series?" and two["status"] == "answered"
    assert draft["notes"] == ["The AI said no further series would change its answer: the picture is consistent"]
    assert [(s["name"], s["status"], s["pictures_read"]) for s in draft["series"]] == [
        ("SAG T1", "looked", 9), ("COR STIR", "looked", 8), ("COR T1", "not_looked", 0),
        ("COR T1 POST", "not_looked", 0)]
    assert draft["series"][3]["after_contrast"] is True
    assert draft["coverage"] == {"series_total": 4, "series_read": 2, "pictures_total": 44, "pictures_read": 17,
                                 "reads": 1, "turn_cap": 5, "window_cap": 16}
    assert job["result"]["findings"] == 2 and job["result"]["verdict"] is True and job["result"]["history"] is True
    assert (job["result"]["series_read"], job["result"]["pictures_read"]) == (2, 17)


def test_the_whole_reads_cost_is_recorded(harness, ac, calls):
    study = ankle_mri(ac)
    harness.fake_ai.add_script(marker(9), tokens_in=5000, tokens_out=40)
    harness.fake_ai.add_script("A dark round area.", tokens_in=12000, tokens_out=900)
    harness.fake_ai.add_script(choose(None), tokens_in=12950, tokens_out=300)
    harness.fake_ai.add_script(json.dumps(VERDICT), tokens_in=13300, tokens_out=1200)
    harness.fake_ai.add_script(json.dumps(RECONCILE), tokens_in=14600, tokens_out=500)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    cost = draft_of(ac, study["id"])["cost"]
    assert cost["calls"] == 5 and cost["calls_failed"] == 0
    assert cost["tokens_in"] == 57850 and cost["tokens_out"] == 2940 and cost["largest_prompt"] == 14600
    assert cost["picture_turns"] == 1 and cost["pictures_sent"] == 7 and cost["seconds"] >= 0
    assert {k: job["result"][k] for k in ("calls", "tokens_in", "tokens_out")} == {
        "calls": 5, "tokens_in": 57850, "tokens_out": 2940}
    row = next(e for e in audit_mod.for_subject(ac.user["id"], limit=200)
               if e["action"] == "imaging.ai_read" and (e.get("meta") or {}).get("series_total"))
    assert row["meta"] == {"findings": 2, "series": 1, "series_total": 4, "pictures": 7, "history": True,
                           "reads": 1, "reads_ok": 1, "calls": 5, "calls_failed": 0, "seconds": 0,
                           "tokens_in": 57850, "tokens_out": 2940}
    # every call keeps the E17 output limit: no smaller one is passed
    assert all(c["max_tokens"] == ai_mod.MAX_OUTPUT_TOKENS for c in harness.fake_ai.calls if c["method"] == "vision")
    assert draft_of(ac, study["id"])["pictures_only"]["features_sure"][0]["series"] == [], \
        "a feature placed on a series that was not shown keeps no series"


def test_job_status_is_owner_only(harness, ac):
    study = ankle_mri(ac)
    script(harness, marker(), "Nothing abnormal.", choose(None), {"abnormal": "no", "features_sure": [],
                                                                  "most_likely": "nothing abnormal seen"})
    r = ac.post(f"/api/imaging/studies/{study['id']}/ai-read")
    job_id = r.json()["data"]["job_id"]
    assert wait_job(ac, job_id)["stage"] == "done"
    other = harness.login("member")
    assert other.get(f"/api/imaging/jobs/{job_id}").status_code == 404
    draft = draft_of(ac, study["id"])
    assert draft["pictures_only"]["abnormal"] == "no" and draft["findings"] == []
    assert draft["reconciliation"]["status"] == "failed", "the default fake reply is not the JSON asked for"


# ------------------------------------------------------------------ the plan: where to look
def test_a_marker_at_the_end_of_the_stack_shows_the_slices_under_it(harness, ac, calls):
    """Coronal slices of a ankle run parallel to the skin: a marker on the last
    slices sits over tissue that lies deeper in the stack, not either side of it."""
    study = upload_study(ac, [series_files(generate_uid(prefix="2.25.7000."), desc="COR T1", slices=24)])
    script(harness, marker(22, 23, 24), "A dark area under the marker.", VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    turn = draft_of(ac, study["id"])["turns"][0]
    assert turn["marker_pictures"] == [22, 23, 24] and turn["pictures"] == list(range(9, 25))
    assert len(calls[1]["pictures"]) == readplan.WINDOW_CAP == 16
    assert calls[1]["before"][-1]["text"] == ("Series 1 (COR T1, coronal plane): 16 of its 24 slices, chosen "
                                              "around the skin marker.")


def test_without_a_marker_the_slices_are_spread_evenly_across_the_series(harness, ac, calls):
    study = upload_study(ac, [series_files(generate_uid(prefix="2.25.7000."), desc="AX T1", slices=40,
                                           rows=12, cols=12)])
    script(harness, marker(), "Nothing stands out.", VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    turn = draft_of(ac, study["id"])["turns"][0]
    assert turn["marker_pictures"] == []
    assert turn["localisation"] == "spread evenly across the series: no skin marker was found on it"
    assert len(turn["pictures"]) == 16 and turn["pictures"][0] == 1 and turn["pictures"][-1] == 40
    assert max(b - a for a, b in zip(turn["pictures"], turn["pictures"][1:])) <= 3
    assert calls[1]["prompt"] == airead.FIRST_QUESTION, "no marker: the question does not presume one"
    assert "16 of its 40 slices, spread evenly across the series. No skin marker was found" in \
        calls[1]["before"][-1]["text"]


@pytest.mark.parametrize("reply,why", [
    (("the model was slow", "timeout"), "the search for a skin marker failed (the AI took too long to answer)"),
    ("I see a marker somewhere.", "the search for a skin marker gave no usable answer"),
    (json.dumps({"marker_pictures": [41, 99, "many"]}), "no skin marker was found on it"),
])
def test_a_marker_search_that_fails_falls_back_to_even_slices_and_says_why(harness, ac, calls, reply, why):
    study = upload_study(ac, [series_files(generate_uid(prefix="2.25.7000."), desc="AX T1", slices=20,
                                           rows=12, cols=12)])
    script(harness, reply, "Nothing stands out.", VERDICT)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    draft = draft_of(ac, study["id"])
    turn = draft["turns"][0]
    assert turn["status"] == "answered" and len(turn["pictures"]) == 16
    assert turn["localisation"] == f"spread evenly across the series: {why}"
    assert "model was slow" not in json.dumps(draft)
    assert draft["cost"]["calls_failed"] == (1 if isinstance(reply, tuple) else 0)


def test_a_long_series_is_searched_on_a_sample_and_the_window_is_in_real_picture_numbers(harness, ac, calls):
    study = upload_study(ac, [series_files(generate_uid(prefix="2.25.7000."), modality="CT", desc="AX CT",
                                           slices=90, rows=10, cols=10,
                                           sop_class="1.2.840.10008.5.1.4.1.1.2")])
    sampled = [i + 1 for i in readplan.evenly_spaced(90, readplan.LOCATE_MAX_PICTURES)]
    assert len(sampled) == 64 and sampled[30:33] == [43, 45, 46] and 44 not in sampled
    script(harness, marker(43, 44, 45, 46), "A dense spot under the marker.", VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    assert [cap for cap, _p in calls[0]["pictures"]] == [f"Picture {n}" for n in sampled]
    assert calls[0]["before"][0]["text"].startswith(
        "These are 64 pictures spread evenly through one series of CT pictures (axial plane), in order, shown small.")
    turn = draft_of(ac, study["id"])["turns"][0]
    assert turn["marker_pictures"] == [43, 45, 46], "only picture numbers that were shown count"
    assert turn["pictures"] == list(range(40, 50)), "every slice from three before the marker to three after"


def test_a_skin_marker_is_looked_for_on_mri_and_ct_only(harness, ac, calls, us_study):
    script(harness, "A dark oval area in the middle of the loop.", VERDICT, RECONCILE)
    job = read(ac, us_study["id"])
    assert job["status"] == "done", job
    assert [c["purpose"] for c in calls] == ["imaging_read_look", "imaging_read_verdict", "imaging_read_record"]
    assert len(calls[0]["pictures"]) == 5 and job["result"]["pictures_read"] == job["result"]["pictures_total"] == 5
    assert "marker is sometimes taped" not in calls[0]["before"][0]["text"]
    assert draft_of(ac, us_study["id"])["turns"][0]["localisation"] == "every slice"


def test_marker_run_and_window_rules():
    shown = list(range(1, 21))
    assert readplan.marker_run([9, 10, 11], shown) == [9, 10, 11]
    assert readplan.marker_run([3, 9, 10, 12, 19], shown) == [9, 10, 12], "one missed slice inside the run is allowed"
    assert readplan.marker_run([0, 25, "x", None], shown) == [] and readplan.marker_run([], shown) == []
    assert readplan.marker_run([5, 10, 30], [5, 10, 15, 20, 25, 30]) == [5, 10], "runs are counted on what was shown"
    # in the middle of the stack: the marker's slices and three either side
    assert readplan.marker_window([9, 10, 11], 20) == list(range(6, 15))
    # near either end: from the marker's end inwards, up to the cap
    assert readplan.marker_window([2, 3], 30) == list(range(1, 17))
    assert readplan.marker_window([28, 29], 30) == list(range(15, 31))
    # a marker run longer than the cap: sixteen slices centred on it
    assert readplan.marker_window(list(range(11, 31)), 40) == list(range(13, 29))
    # never outside the series
    assert readplan.marker_window([1], 3) == [1, 2, 3] and readplan.marker_window([5], 5) == [1, 2, 3, 4, 5]
    assert readplan.even_window(5) == [1, 2, 3, 4, 5] and len(readplan.even_window(358)) == 16
    numbers, step = readplan.locate_numbers(18)
    assert (numbers, step) == (list(range(1, 19)), 1)
    numbers, step = readplan.locate_numbers(300)
    assert len(numbers) == 64 and numbers[0] == 1 and numbers[-1] == 300 and step == 5


# ------------------------------------------------------------------ the plan: which series
def _plan(*series):
    """A thread plan from (description, slices[, modality]) rows."""
    detail = {"body_part": "ANKLE", "series": [
        {"id": f"se{i}", "modality": (row[2] if len(row) > 2 else "MR"), "desc": row[0],
         "instances": [{"id": f"se{i}-{k}", "frames": 1} for k in range(row[1])]}
        for i, row in enumerate(series, 1)]}
    return readplan.thread_plan(detail)


REAL_SHAPE = (("AX T2 DIXON F", 20), ("COR T1", 18), ("COR STIR", 18), ("SAG T1 DIXON IN", 24),
              ("SAG T1 DIXON OPP", 24), ("SAG STIR", 24), ("COR T1 DIXON POST A", 18),
              ("AX T1 DIXON POST A", 20), ("SAG T1 DIXON POST A", 24))


def test_what_a_series_description_says():
    assert [readplan.plane_from_description(d) for d in ("AX T2", "t1 cor fs", "SAG STIR", "TRA T1", "LOCALIZER")] \
        == ["axial", "coronal", "sagittal", "axial", ""]
    said = readplan.contrast_from_description
    for after in ("SAG T1 DIXON POST A", "AX T1 FS +C", "T1 FS POST GAD", "COR T1 C+", "CT ABDOMEN PORTAL VENOUS",
                  "AX T1 WITH CONTRAST", "T1 GD"):
        assert said(after) is True, after
    for before in ("AX T1 PRE", "CT HEAD WITHOUT CONTRAST", "AX T1 W/O", "NON-CONTRAST CHEST"):
        assert said(before) is False, before
    for silent in ("COR T1", "SAG STIR", "T1 PRE AND POST", "POSTERIOR FOSSA", "KNEE POST OP", ""):
        assert said(silent) is None, silent
    assert [readplan.weighting(d) for d in ("COR T2 STIR", "AX T1W FS", "SAG PD FS", "AX DWI b1000", "AX T2*", "CT")] \
        == ["STIR", "T1", "PD", "DWI", "T2", ""]


def test_the_conversation_starts_on_a_pre_contrast_anatomical_series():
    plan = _plan(*REAL_SHAPE)
    assert [s.number for s in plan.series if s.post_contrast] == [7, 8, 9]
    assert readplan.first_series(plan).desc == "SAG T1 DIXON IN", \
        "T1, before contrast, in-phase, sagittal: the series the measured read started from"
    assert readplan.first_series(_plan(("AX T1 POST", 9), ("COR STIR", 9), ("AX T1 FS", 9), ("AX T1", 9))).desc == "AX T1"
    assert readplan.first_series(_plan(("AX T1 POST", 9), ("COR STIR", 9))).desc == "COR STIR"
    assert readplan.first_series(_plan(("CHEST WITH CONTRAST", 9, "CT"), ("CHEST", 9, "CT"))).desc == "CHEST"
    assert readplan.first_series(_plan(("PA", 1, "CR"), ("LATERAL", 1, "CR"))) is None, "no volume to start on"


def test_like_for_like_needs_the_same_family_and_a_known_matching_image_type():
    """An in-phase picture held against a fat-suppressed one makes everything
    that is not fat look brighter with no contrast uptake at all."""
    plan = _plan(*REAL_SHAPE)
    by = {s.desc: s for s in plan.series}
    match = lambda p, desc, shown=(): getattr(readplan.matching_pre(p, by_desc(p)[desc], shown), "desc", None)  # noqa: E731
    by_desc = lambda p: {s.desc: s for s in p.series}  # noqa: E731
    # the study this was measured on: the post-contrast Dixon sets do not say which image they are
    assert match(plan, "SAG T1 DIXON POST A") is None, "in-phase before, unstated after: not known to match"
    assert [s.desc for s in readplan.across_image_types(plan, by["SAG T1 DIXON POST A"])] == [
        "SAG T1 DIXON IN", "SAG T1 DIXON OPP"]
    assert match(plan, "COR T1 DIXON POST A") is None, "a plain T1 is another family"
    assert [s.desc for s in readplan.unlike_pre(plan, by["COR T1 DIXON POST A"])] == ["COR T1"]
    assert readplan.across_image_types(plan, by["COR T1 DIXON POST A"]) == []
    assert match(plan, "AX T1 DIXON POST A") is None, "an axial T2 is not a partner for an axial T1"
    assert readplan.true_pair_elsewhere(plan, by["COR T1 DIXON POST A"]) is None, "no pair in this study is known"
    assert not readplan.like_for_like(by["SAG T1 DIXON IN"], by["SAG T1 DIXON POST A"])
    # descriptions that state the image type
    named = _plan(("SAG T1 DIXON IN", 9), ("SAG T1 DIXON OPP", 9), ("SAG T1 DIXON IN POST", 9),
                  ("SAG T1 DIXON OPP POST", 9), ("COR T1 DIXON POST", 9), ("COR T1", 9))
    n = by_desc(named)
    assert match(named, "SAG T1 DIXON IN POST") == "SAG T1 DIXON IN"
    assert match(named, "SAG T1 DIXON OPP POST") == "SAG T1 DIXON OPP"
    assert [s.desc for s in readplan.across_image_types(named, n["SAG T1 DIXON IN POST"])] == ["SAG T1 DIXON OPP"]
    assert match(named, "COR T1 DIXON POST") is None
    pre, post = readplan.true_pair_elsewhere(named, n["COR T1 DIXON POST"])
    assert (pre.desc, post.desc) == ("SAG T1 DIXON IN", "SAG T1 DIXON IN POST"), "the true pair is sagittal"
    assert readplan.true_pair_elsewhere(named, n["COR T1 DIXON POST"], attempted={3, 4}) is None, \
        "a pair whose post-contrast half was already tried is not offered"
    assert [s.desc for s in readplan.post_siblings(named, n["SAG T1 DIXON IN POST"])] == ["SAG T1 DIXON OPP POST"]
    assert readplan.post_siblings(named, n["COR T1 DIXON POST"]) == [] == readplan.post_siblings(named, n["SAG T1 DIXON IN"])
    families = {d: readplan.sequence_family(d) for d in ("COR T1", "SAG T1 DIXON IN", "T1 mDIXON W", "AX T1 FS",
                                                         "COR STIR", "AX T1 FAT SAT POST", "LAVA FLEX")}
    assert families == {"COR T1": "plain", "SAG T1 DIXON IN": "Dixon", "T1 mDIXON W": "Dixon",
                        "AX T1 FS": "fat-suppressed", "COR STIR": "fat-suppressed",
                        "AX T1 FAT SAT POST": "fat-suppressed", "LAVA FLEX": "Dixon"}
    assert [readplan.dixon_component(d) for d in ("SAG T1 DIXON IN", "SAG T1 DIXON OPP", "AX T2 DIXON F",
                                                  "T1 mDIXON W", "SAG T1 DIXON POST A", "COR T1 IN")] == [
        "in-phase", "opposed-phase", "fat", "water", "", ""]
    # plain with plain, fat-suppressed with fat-suppressed, and a Dixon image with the same Dixon image
    kinds = _plan(("AX T1", 9), ("AX T1 FS", 9), ("AX T1 DIXON W", 9), ("AX T1 DIXON IN", 9),
                  ("AX T1 POST", 9), ("AX T1 FS POST", 9), ("AX T1 DIXON W POST", 9), ("AX T1 DIXON POST", 9))
    partner = {s.desc: getattr(readplan.matching_pre(kinds, s), "desc", None) for s in kinds.series if s.post_contrast}
    assert partner == {"AX T1 POST": "AX T1", "AX T1 FS POST": "AX T1 FS", "AX T1 DIXON W POST": "AX T1 DIXON W",
                       "AX T1 DIXON POST": None}
    # a contrast-agent tag tells series apart only when not every series carries it
    detail = {"series": [{"id": "a", "modality": "MR", "desc": "AX T1", "instances": [{"id": "a1"}, {"id": "a2"}]},
                         {"id": "b", "modality": "MR", "desc": "AX T1", "instances": [{"id": "b1"}, {"id": "b2"}]}]}
    tagged = readplan.thread_plan(detail, {"b": {"contrast": True}})
    assert [s.post_contrast for s in tagged.series] == [False, True]
    assert readplan.matching_pre(tagged, tagged.series[1]).series_id == "a"
    both = readplan.thread_plan(detail, {"a": {"contrast": True}, "b": {"contrast": True}})
    assert [s.post_contrast for s in both.series] == [False, False]


def test_a_post_contrast_series_is_shown_after_its_like_for_like_pre_contrast_series(harness, ac, calls):
    study = ankle_mri(ac)
    script(harness, marker(9, 10), "A dark round area under the marker.",
           choose(4, question="Does it take up contrast?"),
           marker(7, 8), "Its centre and rim are both dark.",          # series 3, shown first
           marker(7, 8), "The rim is brighter; the centre is unchanged.",
           choose(None), VERDICT)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    looks = [c for c in calls if c["purpose"] == "imaging_read_look"]
    assert [c["pictures"][0][0].split(",")[0] for c in looks] == ["Series 1", "Series 3", "Series 4"]
    assert looks[1]["prompt"] == airead.pre_first_question(4)
    assert "A before-and-after comparison needs the matching series taken before contrast" in looks[1]["prompt"]
    # the pattern on the post-contrast pictures comes first; the before/after comparison is added for a true pair
    asked = looks[2]["prompt"]
    assert asked == "Does it take up contrast?\n\n" + airead.post_contrast_note(["3, COR T1"], [], [])
    assert asked.index("Judge enhancement by its PATTERN on these pictures") < asked.index(
        "A before-and-after comparison is also possible here: series 3, COR T1 was taken before contrast and is "
        "the same plane, kind of sequence and image type.")
    for told in ("the yardstick is MUSCLE on the same picture", "CENTRE", "EDGE",
                 "no brighter than muscle, with a thin brighter edge is rim enhancement only",
                 "clearly brighter than muscle throughout is solid enhancement",
                 "brighter compared with muscle than it was before contrast, unchanged, or cannot be judged"):
        assert told in asked
    assert "Do NOT judge" not in asked
    one, pre, post = draft_of(ac, study["id"])["turns"]
    assert (pre["series_number"], pre["chosen_by"]) == (3, "pairing")
    assert pre["why"] == "shown before series 4 so that before and after contrast can be compared"
    assert (post["series_number"], post["chosen_by"], post["compared_with"], post["like_for_like"],
            post["across_image_types"]) == (4, "ai", [3], True, [])


def test_a_matching_pre_contrast_series_already_in_the_conversation_is_not_shown_again(harness, ac, calls):
    study = ankle_mri(ac)
    script(harness, marker(9), "Dark.", choose(3), marker(4), "Dark here too.",
           choose(4), marker(4), "Rim brighter.", choose(None), VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    turns = draft_of(ac, study["id"])["turns"]
    assert [(t["series_number"], t["chosen_by"]) for t in turns] == [(1, "plan"), (3, "ai"), (4, "ai")]
    assert turns[2]["compared_with"] == [3] and turns[2]["like_for_like"] is True


def test_without_a_like_for_like_series_enhancement_is_judged_by_pattern_and_not_by_brighter_than_before(
        harness, ac, calls):
    uid = generate_uid(prefix="2.25.7000.")
    study = upload_study(ac, [series_files(uid, desc="SAG T1", number=1, slices=6),
                              series_files(uid, desc="AX T2 FS", number=2, slices=6),
                              series_files(uid, desc="AX T1 POST", number=3, slices=6),
                              series_files(uid, desc="COR T1 POST", number=4, slices=6)])
    script(harness, marker(3), "Dark.", choose(2), marker(3), "Bright.", choose(3), marker(3), "Rim only.",
           choose(4), marker(3), "Rim only.", choose(None), VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    looks = [c for c in calls if c["purpose"] == "imaging_read_look"]
    # a pre-contrast series of the same plane but another kind is in the conversation: named, and ruled out
    assert looks[2]["prompt"].endswith(airead.post_contrast_note(
        [], [("2, AX T2 FS", "it is a different kind of sequence")], []))
    assert ('Do NOT judge enhancement by "brighter than before" against series 2, AX T2 FS: it is a different '
            "kind of sequence. Across image types, tissue that is not fat can look brighter or darker with no "
            "contrast uptake at all. Use that series only to find the same place.") in looks[2]["prompt"]
    # nothing of its plane in the conversation: the pattern alone
    assert looks[3]["prompt"].endswith(airead.post_contrast_note([], [], []))
    for prompt in (looks[2]["prompt"], looks[3]["prompt"]):
        assert "Judge enhancement by its PATTERN on these pictures" in prompt
        assert "A before-and-after comparison is also possible" not in prompt
    turns = draft_of(ac, study["id"])["turns"]
    assert (turns[2]["compared_with"], turns[2]["like_for_like"], turns[2]["across_image_types"]) == ([], False, [2])
    assert (turns[3]["compared_with"], turns[3]["like_for_like"], turns[3]["across_image_types"]) == ([], False, [])


def test_with_one_turn_left_the_post_contrast_series_is_shown_without_its_partner(harness, ac, calls):
    uid = generate_uid(prefix="2.25.7000.")
    study = upload_study(ac, [series_files(uid, desc=d, number=n, slices=4) for n, d in enumerate(
        ["SAG T1", "SAG STIR", "AX T2", "AX PD", "COR T1", "COR T1 POST"], 1)])
    script(harness, marker(), "a", choose(2), marker(), "b", choose(3), marker(), "c", choose(4), marker(), "d",
           choose(6), marker(), "e", VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    turns = draft_of(ac, study["id"])["turns"]
    assert [t["series_number"] for t in turns] == [1, 2, 3, 4, 6]
    assert turns[4]["compared_with"] == [] and turns[4]["like_for_like"] is False
    assert turns[4]["question"].endswith(airead.post_contrast_note([], [], []))


def test_at_most_five_picture_turns_then_the_verdict_is_asked_for(harness, ac, calls):
    uid = generate_uid(prefix="2.25.7000.")
    study = upload_study(ac, [series_files(uid, desc=f"AX T{n}", number=n, slices=3) for n in range(1, 9)])
    replies = [marker(), "seen"]
    for n in (2, 3, 4, 5):
        replies += [choose(n), marker(), "seen"]
    script(harness, *replies, VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    purposes = [c["purpose"] for c in calls]
    assert purposes.count("imaging_read_look") == readplan.MAX_PICTURE_TURNS == 5
    assert purposes.count("imaging_read_choose") == 4, "after the fifth picture turn the model is not asked again"
    assert purposes[-3:] == ["imaging_read_look", "imaging_read_verdict", "imaging_read_record"]
    assert ["up to 4 more" in c["prompt"] or "up to 1 more" in c["prompt"] for c in calls
            if c["purpose"] == "imaging_read_choose"] == [True, False, False, True]
    draft = draft_of(ac, study["id"])
    assert len(draft["turns"]) == 5 and draft["coverage"]["series_read"] == 5 and draft["coverage"]["turn_cap"] == 5
    assert [s["status"] for s in draft["series"]] == ["looked"] * 5 + ["not_looked"] * 3


@pytest.mark.parametrize("bad,told", [
    (choose(9), "There is no series with that number in this examination."),
    (choose(1), "Series 1 has already been shown in this conversation. Choose a series not shown yet."),
    ("I would like the T2 one please.", "Your reply could not be read as the JSON asked for."),
])
def test_a_choice_that_cannot_be_met_is_asked_again_once_with_the_reason(harness, ac, calls, bad, told):
    study = ankle_mri(ac)
    script(harness, marker(9), "Dark.", bad, choose(2), marker(), "Bright.", choose(None), VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    first, again = [c for c in calls if c["purpose"] == "imaging_read_choose"][:2]
    assert again["prompt"].startswith(told + " The series that exist are those in the list you were given")
    assert [t["series_number"] for t in draft_of(ac, study["id"])["turns"]] == [1, 2]
    # asked twice and still unusable: no further series, and the draft says so
    other = harness.login("member")
    second = ankle_mri(other)
    harness.fake_ai.script.clear()
    script(harness, marker(9), "Dark.", bad, bad, VERDICT, RECONCILE)
    assert read(other, second["id"])["status"] == "done"
    draft = draft_of(other, second["id"])
    assert len(draft["turns"]) == 1 and draft["pictures_only"]["status"] == "ok"
    assert draft["notes"] == ["The AI did not name a series that could be shown next, so no further series "
                              "was looked at."]


def test_a_study_with_one_series_is_not_asked_to_choose(harness, ac, calls, ct_study):
    script(harness, marker(2), "A bright round spot.", VERDICT, RECONCILE)
    job = read(ac, ct_study["id"])
    assert job["status"] == "done", job
    assert [c["purpose"] for c in calls] == ["imaging_read_locate", "imaging_read_look", "imaging_read_verdict",
                                             "imaging_read_record"]
    assert [c["png_len"] for c in harness.fake_ai.calls if c["method"] == "vision"] == [3, 3, 0, 0]


# ------------------------------------------------------------------ stand-alone pictures
def _xrays(ac, **tags):
    uid = generate_uid(prefix="2.25.7000.")
    common = dict(modality="CR", slices=1, bits=8, body_part="ANKLE", study_desc="XR ANKLE 2 VIEWS",
                  sop_class="1.2.840.10008.5.1.4.1.1.1")
    return upload_study(ac, [
        series_files(uid, desc="PA", number=1, rows=2400, cols=1800, tags=tags.get("pa"), **common),
        series_files(uid, desc="LATERAL", number=2, rows=300, cols=200, tags=tags.get("lat"), **common)])


def test_xrays_go_in_one_turn_with_every_view_at_full_useful_resolution(harness, ac, calls):
    study = _xrays(ac)
    script(harness, "The bones look intact on both views.",
           {"abnormal": "no", "features_sure": [{"feature": "The bone outlines are smooth on both views.",
                                                 "series": [1, 2], "pictures": [1]}],
            "most_likely": "nothing abnormal seen", "alternatives": [], "could_not_determine": []}, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    assert [c["purpose"] for c in calls] == ["imaging_read_look", "imaging_read_verdict", "imaging_read_record"]
    look = calls[0]
    assert look["thread"] and look["thinking"] and look["stage"] == "read1/1:look:1:1"
    assert [cap for cap, _p in look["pictures"]] == ["Series 1, picture 1 of 1", "Series 2, picture 1 of 1"]
    assert size_of(look["pictures"][0][1]) == (1536, 2048, "PNG"), "long side 2,048 px, shape kept"
    assert size_of(look["pictures"][1][1]) == (200, 300, "PNG"), "a small picture is never enlarged"
    assert look["prompt"] == airead.VIEWS_QUESTION
    system = look["before"][0]["text"]
    assert "This examination: X-ray of the ankle. It has 2 series:" in system
    assert "[1] PA, 1 separate picture" in system and "Every picture of the examination is shown together" in system
    assert "marker" not in system and "marker" not in calls[1]["prompt"], "an X-ray has no skin marker to speak of"
    assert 'relative to structures you can see, for example "at the end of the bone nearest the joint"' in system
    assert calls[1]["prompt"] == airead.verdict_question("none", marker=False)
    draft = draft_of(ac, study["id"])
    (turn,) = draft["turns"]
    assert turn["kind"] == "views" and turn["status"] == "answered" and turn["localisation"] == "every picture"
    assert [(v["name"], v["pictures"]) for v in turn["views"]] == [("PA", [1]), ("LATERAL", [1])]
    assert draft["coverage"]["series_read"] == 2 and draft["coverage"]["pictures_read"] == 2
    (feature,) = draft["pictures_only"]["features_sure"]
    assert feature["series_names"] == ["PA", "LATERAL"] and feature["frame_ref"]["series"] == study["series"][0]["id"]


def test_a_stand_alone_picture_in_a_volume_study_can_be_chosen(harness, ac, calls):
    uid = generate_uid(prefix="2.25.7000.")
    study = upload_study(ac, [series_files(uid, desc="SAG T1", number=1, slices=6),
                              series_files(uid, desc="SCREEN SAVE", number=2, slices=1, rows=40, cols=60)])
    script(harness, marker(3), "Dark.", choose(2, question="What does the saved picture show?"),
           "A single saved picture.", VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    look = [c for c in calls if c["purpose"] == "imaging_read_look"][1]
    assert look["before"][-1]["text"].startswith("Series 2 (SCREEN SAVE): 1 separate picture, not slices.")
    assert size_of(look["pictures"][0][1]) == (60, 40, "PNG")
    assert "[2] SCREEN SAVE, 1 separate picture" in look["before"][0]["text"]
    turn = draft_of(ac, study["id"])["turns"][1]
    assert (turn["kind"], turn["localisation"], turn["pictures"]) == ("views", "every picture", [1])


# ------------------------------------------------------------------ the frozen verdict
FALSE_HISTORY = dict(reason="Lump on the palm side of my left ankle, toward the thumb",
                     summary="Numbness in the thumb and index finger.")
COPYING_RECONCILE = {
    **RECONCILE,
    # a reply that tries to take the record's location and to rewrite the verdict
    "where": "on the palm side, toward the thumb", "most_likely": "a tumour on the palm side",
    "features_sure": [{"feature": "A mass on the palm side toward the thumb.", "series": 1, "pictures": [9]}],
    "abnormal": "yes", "alternatives": ["none"],
    "final_verdict": {"location": "palm side, radial"}}


def test_a_later_history_cannot_change_the_pictures_only_verdict(harness, ac, calls):
    """The measured failure: shown the history, the model's final verdict copied
    the history's location, a deliberately false one included."""
    study = ankle_mri(ac)
    _visit(ac, **FALSE_HISTORY)
    script(harness, marker(9, 10, 11), "A round dark area.", choose(2), marker(), "Bright.", choose(None),
           VERDICT, COPYING_RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    draft = draft_of(ac, study["id"])
    verdict = draft["pictures_only"]
    # what the same pictures give with no record at all
    plain = harness.login("member", consents=("store", "ai_processing"))
    twin = ankle_mri(plain)
    script(harness, marker(9, 10, 11), "A round dark area.", choose(2), marker(), "Bright.", choose(None), VERDICT)
    assert read(plain, twin["id"])["status"] == "done"
    alone = draft_of(plain, twin["id"])["pictures_only"]
    strip = lambda v: json.dumps({**v, "frozen": None, "features_sure": [  # noqa: E731 — ids differ between studies
        {k: f[k] for k in ("feature", "series_names", "pictures")} for f in v["features_sure"]]}, sort_keys=True)
    assert strip(verdict) == strip(alone), "with or without the record, the stored verdict is the same"
    assert verdict["where"] == VERDICT["where"] and verdict["most_likely"] == "a fluid-filled cyst"
    assert airead.frozen_intact(verdict) and verdict["frozen"]["before_record"] is True
    text = json.dumps(verdict) + json.dumps(draft["findings"])
    for copied in ("palm", "thumb", "tumour"):
        assert copied not in text
    # the reconciliation keeps only what was asked for: what fits, what conflicts, how soon
    rec = draft["reconciliation"]
    assert set(rec) == {"status", "reason", "fits", "conflicts", "how_soon", "why_that_soon", "location_check"}
    assert "tumour" not in json.dumps({k: rec[k] for k in ("fits", "conflicts", "how_soon", "why_that_soon")})
    # and the code, not the model, says where record and pictures part
    assert rec["location_check"]["notices"] == [
        "Your record places the problem on the left, the palm side and the thumb (radial) side; the pictures "
        "alone did not show that. These picture files do not record which way the pictures face, so the AI "
        "cannot tell sides from them."]


def test_the_verdict_is_sealed_with_a_digest_of_its_content():
    verdict = airead.parse_verdict(json.dumps(VERDICT), {
        1: {"series": "se-1", "name": "SAG T1", "refs": {2: {"instance": "in-2", "frame": 0}}},
        2: {"series": "se-2", "name": "COR STIR", "refs": {3: {"instance": "in-3", "frame": 0}}}})
    sealed = airead.freeze(verdict)
    assert airead.frozen_intact(sealed) and not airead.frozen_intact(verdict), "the unsealed parse carries no digest"
    assert sealed is not verdict and sealed["features_sure"] is not verdict["features_sure"]
    for change in (lambda v: v.update(where="on the palm side"),
                   lambda v: v["features_sure"].append({"feature": "added later"}),
                   lambda v: v["features_sure"].pop(),
                   lambda v: v["features_sure"][0].update(feature="moved"),
                   lambda v: v.update(most_likely="something else"),
                   lambda v: v["could_not_determine"].clear()):
        tampered = json.loads(json.dumps(sealed))
        change(tampered)
        assert not airead.frozen_intact(tampered)
    assert not airead.frozen_intact({"status": "failed"}) and not airead.frozen_intact(None)


def test_a_read_whose_verdict_changed_after_the_freeze_is_not_saved(harness, ac, monkeypatch):
    study = ankle_mri(ac)
    _visit(ac)
    real = threaded._record

    def meddle(study, verdict, chosen):
        out = real(study, verdict, chosen)
        verdict["where"] = "on the palm side"       # what no later step may do
        return out
    monkeypatch.setattr(threaded, "_record", meddle)
    script(harness, marker(9), "Dark.", choose(None), VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "failed" and "RuntimeError" in job["error"]
    assert ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]["ai_drafts"] == []


def test_a_statement_that_something_is_absent_is_kept_apart_from_what_was_seen():
    """The read sees part of each series; it said "no stalk" in every measured run."""
    shown = {1: {"series": "se-1", "name": "SAG T1", "refs": {9: {"instance": "in-9", "frame": 0}}}}
    verdict = airead.parse_verdict(json.dumps({"abnormal": "yes", "features_sure": [
        {"feature": "A round area under the marker.", "series": 1, "pictures": [9]},
        {"feature": "No stalk towards the joint is seen.", "series": 1},
        {"feature": "The bone under it is intact.", "series": 1},
        "A lesion with no surrounding swelling.",
        {"feature": "Stalk: not seen"}], "most_likely": "a cyst"}), shown)
    assert [f["feature"] for f in verdict["features_sure"]] == [
        "A round area under the marker.", "A lesion with no surrounding swelling."]
    assert [f["feature"] for f in verdict["said_absent"]] == [
        "No stalk towards the joint is seen.", "The bone under it is intact.", "Stalk: not seen"]
    assert [f["finding"] for f in airead.draft_findings(verdict)] == [f["feature"] for f in verdict["features_sure"]]
    for told in ("never say that a structure or a sign is absent", "otherwise say that it was not shown"):
        assert told in airead._THREAD_RULES
    assert "do not write that it is absent" in airead.verdict_question("none")


def test_the_verdict_keeps_only_series_and_pictures_that_were_shown():
    shown = {2: {"series": "se-2", "name": "COR STIR", "refs": {n: {"instance": f"in-{n}", "frame": 0}
                                                                  for n in (3, 4, 5)}}}
    verdict = airead.parse_verdict("Here it is:\n```json\n" + json.dumps({
        "abnormal": "Yes, clearly", "where": "under the marker " + "x" * 900,
        "features_sure": [{"feature": "Bright.", "series": "series 2 and 7", "pictures": "3-9"},
                          {"feature": "Dark.", "series": 7, "pictures": [1]},
                          {"finding": "Round.", "series": [2], "slices": [4, 5, 40]},
                          {"feature": ""}, 17],
        "most_likely": "a cyst", "alternatives": ["a", "b", "c", "d"],
        "could_not_determine": ["its stalk", "its stalk", 5, {"x": 1}], "confidence": 0.97}) + "\n```", shown)
    assert verdict["status"] == "ok" and verdict["abnormal"] == "yes" and len(verdict["where"]) == 400
    bright, dark, round_ = verdict["features_sure"]
    assert (bright["series"], bright["pictures"], bright["frame_ref"]["instance"]) == (["se-2"], [3, 4, 5], "in-4")
    assert (dark["series"], dark["pictures"]) == ([], []) and "frame_ref" not in dark
    assert round_["pictures"] == [4, 5]
    assert verdict["alternatives"] == ["a", "b"], "the most likely explanation and two alternatives"
    assert verdict["could_not_determine"] == ["its stalk", "5"]
    assert "confidence" not in verdict
    for unusable in ("I cannot open images.", "[]", '{"answer": "fine"}', ""):
        assert airead.parse_verdict(unusable, shown) == {"status": "parse_error"}
    assert airead.parse_verdict('{"abnormal": "no"}', shown)["abnormal"] == "no"
    assert airead.parse_verdict('{"most_likely": "x"}', shown)["abnormal"] == "cannot tell"


def test_an_unreadable_verdict_is_asked_for_once_more(harness, ac, calls):
    study = ankle_mri(ac)
    script(harness, marker(9), "Dark.", choose(None), "My verdict is that it is a cyst.", VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    first, second = [c for c in calls if c["purpose"] == "imaging_read_verdict"]
    assert second["prompt"] == airead.JSON_AGAIN
    assert second["before"][-1]["text"] == "My verdict is that it is a cyst."
    assert draft_of(ac, study["id"])["pictures_only"]["status"] == "ok"


def test_without_a_verdict_the_record_is_not_brought_in(harness, ac, calls):
    study = ankle_mri(ac)
    _visit(ac)
    script(harness, marker(9), "Dark.", choose(None), "It is a cyst.", "Still a cyst.")
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    assert [c["purpose"] for c in calls][-2:] == ["imaging_read_verdict", "imaging_read_verdict"]
    draft = draft_of(ac, study["id"])
    assert draft["status"] == "empty" and draft["findings"] == []
    assert draft["pictures_only"] == {"status": "failed", "reads": 1, "reads_ok": 0,
                                      "reason": "the AI answered, but not in a form BALM could read"}
    assert draft["history"]["attached"] is False and draft["history"]["why_not"] == "no_verdict"
    assert draft["reconciliation"]["status"] == "not_run"
    assert "nothing to hold it against" in draft["reconciliation"]["reason"]
    assert draft["turns"][0]["status"] == "answered", "what was looked at is still recorded"
    assert job["result"]["verdict"] is False and job["result"]["findings"] == 0
    assert [e for e in audit_mod.for_subject(ac.user["id"], limit=200) if e["action"] == "imaging.context_read"] == []


# ------------------------------------------------------------------ which way the pictures face
def test_directions_are_worked_out_from_the_header():
    uid = generate_uid(prefix="2.25.7000.")
    files = series_files(uid, slices=3, orientation=AXIAL, tags={"Laterality": "L", "ContrastBolusAgent": "Gd"})
    first, last = orient.header(files[0][1]), orient.header(files[-1][1])
    assert first["plane"] == "axial" and first["laterality"] == "left" and first["contrast"] is True
    assert first["edges"] == {"right": "L", "bottom": "P", "straight": True}
    got = orient.series_orientation(first, last)
    assert got["known"] is True and (got["right"], got["bottom"], got["increasing"]) == ("L", "P", "H")
    assert got["text"] == ("the right edge of each picture is toward the patient's left; the bottom edge is "
                           "toward the back of the body; higher picture numbers are toward the head")
    cor = orient.series_orientation(orient.header(series_files(uid, slices=1, orientation=CORONAL)[0][1]))
    assert (cor["plane"], cor["right"], cor["bottom"], cor["increasing"]) == ("coronal", "L", "F", "")
    assert cor["text"] == ("the right edge of each picture is toward the patient's left; the bottom edge is "
                           "toward the feet")
    sag = orient.header(series_files(uid, slices=1, orientation=SAGITTAL)[0][1])
    assert sag["plane"] == "sagittal" and sag["edges"] == {"right": "P", "bottom": "F", "straight": True}
    tilted = orient.series_orientation(orient.header(
        series_files(uid, slices=1, orientation=[0.8, 0.6, 0, 0, 0, -1])[0][1]))
    assert tilted["plane"].startswith("oblique") and "mostly toward the patient's left" in tilted["text"]
    # an X-ray says it with two letters
    xray = orient.series_orientation(orient.header(series_files(
        uid, modality="CR", slices=1, bits=8, tags={"PatientOrientation": ["L", "F"], "ImageLaterality": "R"},
        sop_class="1.2.840.10008.5.1.4.1.1.1")[0][1]))
    assert (xray["known"], xray["right"], xray["bottom"], xray["laterality"], xray["plane"]) == (
        True, "L", "F", "right", "")
    # pictures wrapped from an export carry none of it; neither does junk
    bare = orient.series_orientation(orient.header(series_files(uid, slices=1)[0][1]))
    assert bare["known"] is False and bare["text"] == "" and bare["laterality"] == ""
    assert orient.header(b"not a dicom file") == {} and orient.series_orientation({})["known"] is False
    for junk in ([1, 0, 0], [0] * 6, [1, 0, 0, 1, 0, 0]):
        (_n, data), = series_files(uid, slices=1, tags={"ImageOrientationPatient": junk})
        assert "edges" not in orient.header(data) and "plane" not in orient.header(data)


def test_directions_from_the_file_are_stated_to_the_model_and_stored(harness, ac, calls):
    uid = generate_uid(prefix="2.25.7000.")
    side = {"Laterality": "L"}
    plain = dict(study_desc="MRI ANKLE W WO CONTRAST", tags=side)
    study = upload_study(ac, [series_files(uid, desc="SAG T1", number=1, slices=6, orientation=SAGITTAL, **plain),
                              series_files(uid, desc="AX T2 FS", number=2, slices=6, orientation=AXIAL, **plain)])
    _visit(ac, reason="Lump on the back of my right ankle")
    script(harness, marker(3), "Dark.", choose(2), marker(3), "Bright.",
           {**VERDICT, "where": "under the marker, toward the patient's left"}, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    system = calls[1]["before"][0]["text"]
    assert "The scan file says the side of the body examined is: left." in system
    assert "Which way the pictures face comes from the scan files" in system
    assert "Use those stated directions and no others" in system
    assert "Do not turn the stated directions into thumb side or little-finger side" in system
    assert "NOT recorded in these files" not in system
    assert calls[1]["before"][1]["text"] == (
        "Series 1 (SAG T1, sagittal plane): all 6 of its slices. Directions for this series, from the scan "
        "file: the right edge of each picture is toward the back of the body; the bottom edge is toward the "
        "feet; higher picture numbers are toward the patient's right.")
    assert "using only the directions stated from the scan file" in calls[-2]["prompt"]
    draft = draft_of(ac, study["id"])
    assert draft["orientation"]["from_file"] == "all" and draft["orientation"]["laterality"] == "left"
    assert draft["orientation"]["note"].startswith("Directions come from the scan files, not from the AI.")
    assert "could not be determined" not in draft["orientation"]["note"]
    assert draft["turns"][1]["directions"].startswith("the right edge of each picture is toward the patient's left")
    assert "direction_words" not in draft["pictures_only"], "the files gave the directions: nothing to flag"
    # the side of the body is the file's, and the code holds the record against it
    assert draft["reconciliation"]["location_check"]["notices"] == [
        "Your record says the right side; the scan file says the left side.",
        "Your record places the problem on the back (dorsal) side; the pictures alone did not show that."]


def test_without_orientation_in_the_files_the_model_is_told_not_to_name_sides(harness, ac, calls):
    study = ankle_mri(ac)
    script(harness, marker(9), "Dark.", choose(None),
           {**VERDICT, "where": "on the dorsal side, ulnar to the extensor tendons, next to the ulnar styloid",
            "most_likely": "a dorsal ganglion cyst on the left"})
    assert read(ac, study["id"])["status"] == "done"
    system = calls[1]["before"][0]["text"]
    assert "Which way the pictures face is NOT recorded in these files" in system
    for word in ("left or the right", "radial or ulnar", "dorsal or volar", "medial or lateral"):
        assert word in system
    assert "relative to the marker and to structures you can see" in system
    assert "from the scan file" not in calls[1]["before"][1]["text"]
    assert '"where": "where the abnormal area is, relative to the marker and structures you can see;' in \
        calls[3]["prompt"]
    draft = draft_of(ac, study["id"])
    assert draft["orientation"] == {
        "from_file": "none", "laterality": "",
        "note": "Side could not be determined from these pictures: the scan files do not record which way the "
                "pictures face, so the AI was told not to name left or right, thumb side or little-finger side, "
                "palm side or back."}
    # the model named sides anyway: the words are flagged, and the name of a structure is not
    assert draft["pictures_only"]["direction_words"] == ["dorsal", "ulnar", "left"]
    assert draft["turns"][0]["directions"] == ""


def test_some_series_with_directions_and_some_without(harness, ac, calls):
    uid = generate_uid(prefix="2.25.7000.")
    study = upload_study(ac, [series_files(uid, desc="SAG T1", number=1, slices=4, orientation=SAGITTAL),
                              series_files(uid, desc="AX T2", number=2, slices=4)])
    script(harness, marker(2), "Dark.", choose(2), marker(2), "Bright.", VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    assert calls[4]["before"][-1]["text"].endswith(
        "The scan file does not record which way this series faces: do not name sides for it.")
    draft = draft_of(ac, study["id"])
    assert draft["orientation"]["from_file"] == "some"
    assert "for some series only" in draft["orientation"]["note"]
    assert "side could not be determined from the pictures" in draft["orientation"]["note"]


def test_direction_words_are_found_but_names_of_structures_are_not():
    words = lambda **v: airead.direction_words({"where": "", "features_sure": [], **v})  # noqa: E731
    assert words(where="next to the ulnar nerve and the radial styloid, under the marker") == []
    assert words(where="on the ulnar side, dorsal to the tendons") == ["ulnar", "dorsal"]
    assert words(most_likely="a volar ganglion", alternatives=["a lesion of the left ankle"]) == ["volar", "left"]
    assert words(features_sure=[{"feature": "The medial collateral ligament is thick."},
                                {"feature": "Fluid lateral to it."}]) == ["lateral"]
    assert words(said_absent=[{"feature": "No lesion posterior to the joint."}]) == ["posterior"]
    assert words(where="the right ventricle looks large") == []
    # the side of the body the file itself names is not the model's claim
    told = {"where": "", "features_sure": [], "most_likely": "a cyst of the left ankle, on its ulnar side"}
    assert airead.direction_words(told, "left") == ["ulnar"] and airead.direction_words(told) == ["left", "ulnar"]


# ------------------------------------------------------------------ record against pictures, in code
def _check(record, where="under the marker", files=False, laterality="", **verdict):
    return airead.location_check(record, {"where": where, "features_sure": [], **verdict},
                                 sides_from_file=files, laterality=laterality)


def test_the_record_placing_it_where_the_pictures_did_not_is_said_in_plain_words():
    got = _check("- 2026-09-22: reason: lump on the palm side of my ankle")
    assert got["record"] == {"surface": "the palm side"} and got["pictures"] == {} and got["method"] == "words-1"
    assert got["notices"] == [
        "Your record places the problem on the palm side; the pictures alone did not show that. These picture "
        "files do not record which way the pictures face, so the AI cannot tell sides from them."]
    # with directions from the files the sentence is the bare one
    assert _check("lump on the volar ankle", files=True)["notices"] == [
        "Your record places the problem on the palm side; the pictures alone did not show that."]
    # nothing stated, nothing said
    assert _check("lump on the ankle, grew over two weeks")["notices"] == []
    assert _check("")["notices"] == []


def test_a_side_word_the_model_used_without_orientation_does_not_count_as_shown():
    got = _check("lump on the palm side", where="on the palm side of the ankle")
    assert got["pictures"] == {} and "did not show that" in got["notices"][0]
    # with the files' directions, what the pictures were read as is compared
    agree = _check("lump on the palm side", where="on the volar side", files=True)
    assert agree["pictures"] == {"surface": "the palm side"} and agree["notices"] == []
    differ = _check("lump on the palm side, toward the thumb", where="on the dorsal side", files=True)
    assert differ["notices"] == [
        "Your record places the problem on the palm side; the pictures alone were read as the back (dorsal) "
        "side. These do not agree.",
        "Your record places the problem on the thumb (radial) side; the pictures alone did not show that."]


def test_the_side_of_the_body_is_taken_from_the_file_never_from_the_model():
    assert _check("pain in the left ankle", laterality="left")["notices"] == []
    assert _check("pain in the left ankle", where="the right ankle", files=True, laterality="left")["notices"] == []
    assert _check("MRI ANKLE RT with contrast", laterality="left")["notices"] == [
        "Your record says the right side; the scan file says the left side."]
    assert _check("pain in the left ankle")["record"] == {"side": "the left"}
    assert "Your record places the problem on the left;" in _check("pain in the left ankle")["notices"][0]


def test_only_what_the_record_says_about_this_complaint_counts():
    record = "\n".join([
        "This study: MRI ANKLE LT with and without CONTRAST (MRI; ankle), dated 2026-10-01.",
        "Visits near the study date:",
        "- 2026-09-22 (9 days before the study): reason: lump on the back of my left ankle, toward the "
        "little-finger side. Numbness in the ring and little fingers; ulnar nerve irritation suspected",
        "Active problems: Carpal tunnel syndrome of the right hand, since 2021-03-01",
        "Current medicines: Zytoquixinamine 10 mg",
        "Past procedures: Volar plate repair, on 2019-04-02",
        "Past problems (resolved or in remission): Radial head fracture, from 2018-01-01"])
    got = _check(record)
    assert got["record"] == {"side": "the left", "surface": "the back (dorsal) side",
                             "edge": "the little-finger (ulnar) side"}
    assert got["notices"][0].startswith("Your record places the problem on the left, the back (dorsal) side and "
                                        "the little-finger (ulnar) side; the pictures alone did not show that.")
    # a record that names both sides does not say which one this study is of
    both = _check("- reason: pain in the left ankle\n- reason: old injury of the right ankle")
    assert "side" not in both["record"] and both["notices"] == []
    assert airead.places_in("along the ulnar nerve, near the radial styloid and the lateral view") == {}
    assert airead.places_in("dorsum of the hand, radially") == {"surface": ["the back (dorsal) side"],
                                                                "edge": ["the thumb (radial) side"]}


# ------------------------------------------------------------------ consent and the reconciliation
def test_without_the_cross_card_consent_there_is_a_verdict_and_no_reconciliation(harness, calls):
    limited = harness.login("member", consents=("store", "ai_processing"))
    study = ankle_mri(limited)
    _visit(limited)
    script(harness, marker(9), "Dark.", choose(None), VERDICT)
    job = read(limited, study["id"])
    assert job["status"] == "done", job
    assert [c["purpose"] for c in calls] == ["imaging_read_locate", "imaging_read_look", "imaging_read_choose",
                                             "imaging_read_verdict"]
    assert job["result"]["history"] is False and job["result"]["verdict"] is True
    draft = draft_of(limited, study["id"])
    assert draft["pictures_only"]["status"] == "ok" and draft["status"] == "ok"
    assert draft["history"]["attached"] is False and draft["history"]["why_not"] == "consent"
    assert draft["history"]["text"] == "" and "Swarm review consent" in draft["history"]["note"]
    assert draft["reconciliation"] == {"status": "not_run", "reason": draft["history"]["note"], "fits": [],
                                       "conflicts": [], "how_soon": "", "why_that_soon": "",
                                       "location_check": None}
    assert [e for e in audit_mod.for_subject(limited.user["id"], limit=200)
            if e["action"] == "imaging.context_read"] == [], "no other card was read without the consent"


def test_consent_withdrawn_during_the_read_keeps_the_record_out(harness, ac, calls, monkeypatch):
    study = ankle_mri(ac)
    _visit(ac)
    real = harness.fake_ai.vision

    def revoke_at_the_verdict(png, prompt, **kw):
        if kw.get("purpose") == "imaging_read_verdict":
            consent_mod.set_consent(ac.user["id"], "swarm", False, actor_id=ac.user["id"])
        return real(png, prompt, **kw)
    monkeypatch.setattr(harness.fake_ai, "vision", revoke_at_the_verdict)
    script(harness, marker(9), "Dark.", choose(None), VERDICT)
    assert read(ac, study["id"])["status"] == "done"
    assert "imaging_read_record" not in [c["purpose"] for c in harness.fake_ai.calls if c["method"] == "vision"]
    draft = draft_of(ac, study["id"])
    assert draft["history"]["why_not"] == "consent_withdrawn"
    assert "switched off during the read" in draft["reconciliation"]["reason"]
    assert draft["pictures_only"]["status"] == "ok"


_UNREADABLE = "The AI was shown your record, but its answer was not in a form BALM could read."


@pytest.mark.parametrize("replies,asked,reason", [
    ([("the model was slow", "timeout")], 1,
     "The AI did not answer when shown your record: the AI took too long to answer."),
    (["It all fits, I think.", "As I said, it fits."], 2, _UNREADABLE),
    (["It all fits, I think.", ("the model was slow", "timeout")], 2, _UNREADABLE),
])
def test_a_failed_reconciliation_leaves_the_verdict_and_the_code_made_notice(harness, ac, calls, replies, asked,
                                                                             reason):
    study = ankle_mri(ac)
    _visit(ac)
    script(harness, marker(9), "Dark.", choose(None), VERDICT, *replies)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    draft = draft_of(ac, study["id"])
    assert draft["status"] == "ok" and airead.frozen_intact(draft["pictures_only"])
    rec = draft["reconciliation"]
    assert rec["status"] == "failed" and rec["reason"] == reason and rec["fits"] == [] and rec["how_soon"] == ""
    assert rec["location_check"]["notices"][0].startswith("Your record places the problem on the left and the palm")
    assert draft["history"]["attached"] is True and "model was slow" not in json.dumps(draft)
    # asked at most twice, and an unreadable comparison is never shown as one
    assert [c["purpose"] for c in calls].count("imaging_read_record") == asked
    assert "it fits" not in json.dumps(draft).lower()


def test_an_unreadable_comparison_is_asked_for_once_more_with_the_shape_restated(harness, ac, calls):
    study = ankle_mri(ac)
    _visit(ac)
    script(harness, marker(9), "Dark.", choose(None), VERDICT, "It all fits, I think.", RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    first, again = [c for c in calls if c["purpose"] == "imaging_read_record"]
    assert "Lump on the palm" in first["prompt"]
    # the second ask restates the shape and nothing else: the record is not sent a second time
    assert again["prompt"] == airead.RECORD_AGAIN and again["pictures"] == []
    for words in ('"fits"', '"conflicts"', '"how_soon"', '"why_that_soon"', "closing brace", *airead.HOW_SOON):
        assert words in airead.RECORD_AGAIN
    assert "Lump on the palm" not in again["prompt"]
    # ... in the same conversation, which still holds the question and the reply that could not be read
    assert again["thread"] and again["before"][-1] == {"role": "assistant", "text": "It all fits, I think.",
                                                       "pictures": 0}
    assert first["prompt"] in again["before"][-2]["text"]
    draft = draft_of(ac, study["id"])
    rec = draft["reconciliation"]
    assert rec["status"] == "ok" and rec["reason"] == ""
    assert rec["fits"] == RECONCILE["fits"] and rec["conflicts"] == RECONCILE["conflicts"]
    assert rec["how_soon"] == "within 1-2 weeks"
    assert airead.frozen_intact(draft["pictures_only"]) and draft["cost"]["calls"] == len(calls)


def test_a_comparison_that_stops_short_of_its_closing_brace_is_read_without_asking_again(harness, ac, calls):
    """What the vision model was seen to do: the whole object, without its last "}"."""
    study = ankle_mri(ac)
    _visit(ac)
    script(harness, marker(9), "Dark.", choose(None), VERDICT, "\n\n" + json.dumps(RECONCILE)[:-1])
    assert read(ac, study["id"])["status"] == "done"
    assert [c["purpose"] for c in calls].count("imaging_read_record") == 1
    rec = draft_of(ac, study["id"])["reconciliation"]
    assert rec["status"] == "ok" and rec["fits"] == RECONCILE["fits"] and rec["conflicts"] == RECONCILE["conflicts"]
    assert rec["how_soon"] == "within 1-2 weeks" and rec["why_that_soon"] == RECONCILE["why_that_soon"]


def test_what_the_reconciliation_reply_may_carry():
    got = airead.parse_reconciliation(json.dumps({
        "fits": ["a", "a", "b" * 900, 3], "conflicts": "the record says palm side", "how_soon": "Routine",
        "why_that_soon": "w" * 900, "where": "palm side", "features_sure": ["new finding"]}))
    assert got == {"status": "ok", "fits": ["a", "b" * 400, "3"], "conflicts": ["the record says palm side"],
                   "how_soon": "routine, weeks to months", "why_that_soon": "w" * 400}
    assert airead.parse_reconciliation('{"fits": [], "how_soon": "next Tuesday"}')["how_soon"] == "cannot say"
    assert airead.parse_reconciliation('{"how_soon": "EMERGENCY TODAY: go now"}')["how_soon"] == "emergency today"
    assert airead.parse_reconciliation('{"how_soon": "Within 1–2 weeks"}')["how_soon"] == "within 1-2 weeks"
    for unusable in ("It fits.", '{"verdict": "x"}', "[1]", ""):
        assert airead.parse_reconciliation(unusable) == {"status": "parse_error"}


_WHOLE = json.dumps(RECONCILE)
_READ = {"status": "ok", **RECONCILE}


@pytest.mark.parametrize("reply", [
    _WHOLE,
    "\n\n" + _WHOLE[:-1],                                              # no closing brace (seen from the model)
    _WHOLE[:-1] + "\n",
    "```json\n" + _WHOLE + "\n```",
    "```\n" + _WHOLE[:-1] + "\n```",                                   # fenced, and no closing brace
    "Here is the comparison you asked for:\n" + _WHOLE + "\nI hope that helps {a little}.",
    "Comparing {record} with [pictures]: " + _WHOLE,
    "[" + _WHOLE + "]",                                                # a list where an object was asked for
    "The comparison:\n[" + _WHOLE + "]\nThat is all.",
    json.dumps([{"fits": RECONCILE["fits"]}, {"conflicts": RECONCILE["conflicts"]},
                {"how_soon": RECONCILE["how_soon"], "why_that_soon": RECONCILE["why_that_soon"]}]),
    "[" + _WHOLE,                                                      # ... and that list never closed
    json.dumps({"comparison": RECONCILE}),                             # the answer under one more name
    json.dumps({"Fits": RECONCILE["fits"], "CONFLICTS": RECONCILE["conflicts"],
                "How Soon": "Within 1-2 weeks.", "why-that-soon": RECONCILE["why_that_soon"]}),
], ids=["whole", "no-brace", "no-brace-newline", "fenced", "fenced-no-brace", "prose-around", "prose-with-brackets",
        "list", "list-in-prose", "list-of-pieces", "list-unclosed", "wrapped", "other-case"])
def test_the_comparison_is_read_whatever_the_model_wraps_it_in(reply):
    assert airead.parse_reconciliation(reply) == _READ


@pytest.mark.parametrize("reply,expected", [
    ('{"conflicts": ["the record says the palm side"]}',
     {"fits": [], "conflicts": ["the record says the palm side"], "how_soon": "cannot say", "why_that_soon": ""}),
    ('{"fits": "it grew over two weeks", "how_soon": "within days"',
     {"fits": ["it grew over two weeks"], "conflicts": [], "how_soon": "within days", "why_that_soon": ""}),
    ('{"how_soon": "no follow-up needed"}',
     {"fits": [], "conflicts": [], "how_soon": "no follow-up needed", "why_that_soon": ""}),
    ('{"fits": null, "conflicts": null, "how_soon": null, "why_that_soon": null}',
     {"fits": [], "conflicts": [], "how_soon": "cannot say", "why_that_soon": ""}),
    ('{"fits": ["a"], "conflicts": ["b"', {"fits": ["a"], "conflicts": ["b"], "how_soon": "cannot say",
                                           "why_that_soon": ""}),
])
def test_any_field_of_the_comparison_may_be_missing(reply, expected):
    assert airead.parse_reconciliation(reply) == {"status": "ok", **expected}


@pytest.mark.parametrize("reply", [
    '{"fits": ["a"], "conflicts": ["the record says the pal',          # cut inside a sentence
    '{"fits": ["a"], "conflicts": ["b",',                              # cut where more was promised
    '{"fits": ["a"], "conflicts":',                                    # cut after a name
    _WHOLE[:-1] + "\n\nI hope that helps.",                            # never closed, then prose
    '["it grew over two weeks", "the record says the palm side"]',     # which fit, which conflict? not guessed
    '{"why_that_soon": "It is growing."}',                             # nothing of what was asked
    '{"comparison": "it fits"}', "{}", "[]", "[[]]", "}{", '"fits"',
])
def test_a_comparison_cut_short_of_its_content_is_not_read_as_whole(reply):
    assert airead.parse_reconciliation(reply) == {"status": "parse_error"}


def test_the_verdict_too_is_read_without_its_closing_brace():
    shown = {1: {"series": "s-1", "name": "SAG T1", "refs": {2: {"instance": "i-2", "frame": 0}}}}
    whole = json.dumps({**VERDICT, "features_sure": [{"feature": "A round dark area.", "series": 1,
                                                       "pictures": [2]}]})
    for reply in (whole, whole[:-1], "\n" + whole[:-1] + "\n", "```json\n" + whole[:-1] + "\n```"):
        got = airead.parse_verdict(reply, shown)
        assert got["status"] == "ok" and got["most_likely"] == "a fluid-filled cyst"
        assert got["features_sure"][0]["pictures"] == [2] and got["alternatives"] == VERDICT["alternatives"]
    # cut inside its content: not read (the read then asks again, as before)
    assert airead.parse_verdict(whole[:-40], shown) == {"status": "parse_error"}


def test_ai_consent_withdrawn_during_the_read_stops_it(harness, ac, monkeypatch):
    study = ankle_mri(ac)
    real = harness.fake_ai.vision

    def revoke(png, prompt, **kw):
        consent_mod.set_consent(ac.user["id"], "ai_processing", False, actor_id=ac.user["id"])
        return real(png, prompt, **kw)
    monkeypatch.setattr(harness.fake_ai, "vision", revoke)
    script(harness, marker(9), "Dark.", choose(None), VERDICT)
    job = read(ac, study["id"])
    assert job["status"] == "failed" and "ConsentRequired" in job["error"] and "ai_processing" in job["error"]
    assert len([c for c in harness.fake_ai.calls if c["method"] == "vision"]) == 1, "no call after the withdrawal"
    assert ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]["ai_drafts"] == []


# ------------------------------------------------------------------ when turns fail
def test_a_failed_turn_is_recorded_in_plain_words_and_the_thread_is_not_lost(harness, ac, calls):
    study = ankle_mri(ac)
    script(harness, marker(9, 10), "A dark round area.", choose(2), marker(),
           ("the model was slow", "timeout"),                       # the look at series 2
           choose(3), marker(4), "Dark here too.", choose(None), VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    draft = draft_of(ac, study["id"])
    one, two, three = draft["turns"]
    assert (two["status"], two["reason"], two["answer"]) == ("failed", "the AI took too long to answer", "")
    assert two["pictures"] == list(range(1, 9)) and two["question"] == "Is it bright on this series?"
    assert one["status"] == three["status"] == "answered"
    assert "model was slow" not in json.dumps(draft)
    # the conversation went on without the failed turn: its pictures are not resent
    later = [c for c in calls if c["purpose"] == "imaging_read_choose"][1]
    assert [(m["role"], m["pictures"]) for m in later["before"]] == [
        ("system", 0), ("user", 8), ("assistant", 0), ("user", 0), ("assistant", 0)]
    verdict = [c for c in calls if c["purpose"] == "imaging_read_verdict"][0]
    assert sum(m["pictures"] for m in verdict["before"]) == 8 + 7, "series 1 and series 3"
    assert [(s["name"], s["status"], s["reason"]) for s in draft["series"][:3]] == [
        ("SAG T1", "looked", ""), ("COR STIR", "failed", "the AI took too long to answer"), ("COR T1", "looked", "")]
    assert draft["coverage"]["series_read"] == 2 and draft["cost"]["calls_failed"] == 1
    assert draft["cost"]["calls"] == 11 and draft["status"] == "ok"
    # a series that failed is not offered again: two of the four are left to choose from
    assert "up to 2 more series" in later["prompt"]


def test_when_the_ai_answers_for_no_picture_turn_the_job_fails_and_nothing_is_saved(harness, ac, calls):
    study = ankle_mri(ac)
    for _ in range(6):
        harness.fake_ai.add_script("down", fail=True)
    job = read(ac, study["id"])
    assert job["status"] == "failed" and "AIUnavailable" in (job["error"] or "")
    assert [c["purpose"] for c in calls] == ["imaging_read_locate", "imaging_read_look"], \
        "after two calls in a row with no answer nothing more is tried"
    assert ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]["ai_drafts"] == []


def test_after_two_calls_in_a_row_without_an_answer_no_further_series_is_tried(harness, ac, calls):
    study = ankle_mri(ac)
    script(harness, marker(9), "A dark round area.", choose(2), ("down", True), ("down", True),
           VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    assert [c["purpose"] for c in calls] == [
        "imaging_read_locate", "imaging_read_look", "imaging_read_choose", "imaging_read_locate",
        "imaging_read_look", "imaging_read_verdict", "imaging_read_record"]
    draft = draft_of(ac, study["id"])
    assert [t["status"] for t in draft["turns"]] == ["answered", "failed"]
    assert draft["turns"][1]["reason"] == "the AI was not available"
    assert draft["turns"][1]["localisation"] == ("every slice: the search for a skin marker failed "
                                                 "(the AI was not available)")
    assert draft["pictures_only"]["status"] == "ok", "what was seen before the AI stopped is kept"


def test_a_verdict_call_that_fails_is_tried_once_more_then_recorded(harness, ac, calls):
    study = ankle_mri(ac)
    script(harness, marker(9), "Dark.", choose(None), ("cut off", "truncated"), VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    assert draft_of(ac, study["id"])["pictures_only"]["status"] == "ok"
    other = harness.login("member")
    second = ankle_mri(other)
    harness.fake_ai.script.clear()
    script(harness, marker(9), "Dark.", choose(None), ("cut off", "truncated"), ("cut off", "truncated"))
    job = read(other, second["id"])
    assert job["status"] == "done", job
    draft = draft_of(other, second["id"])
    assert draft["status"] == "empty"
    assert draft["pictures_only"] == {"status": "failed", "reads": 1, "reads_ok": 0,
                                      "reason": "the AI's answer was cut off before it finished"}
    assert draft["turns"][0]["answer"] == "Dark."


def test_a_series_whose_pictures_cannot_be_opened_is_recorded_and_the_next_one_opens_the_read(
        harness, ac, calls, monkeypatch):
    study = ankle_mri(ac)
    real = readplan.render_slices

    def render(user_id, ukey, blobs, ts, numbers, **kw):
        if ts.name == "SAG T1":
            raise store.NotFound("in_secret_instance_id")
        return real(user_id, ukey, blobs, ts, numbers, **kw)
    monkeypatch.setattr(readplan, "render_slices", render)
    script(harness, marker(4), "Bright.", choose(None), VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    draft = draft_of(ac, study["id"])
    failed, opened = draft["turns"]
    assert (failed["name"], failed["status"], failed["reason"]) == ("SAG T1", "failed",
                                                                    "its pictures could not be opened")
    assert (opened["name"], opened["status"], opened["chosen_by"]) == ("COR STIR", "answered", "plan")
    assert calls[0]["purpose"] == "imaging_read_locate" and "(coronal plane)" in calls[0]["before"][0]["text"], \
        "no model call was made for the series that could not be opened"
    assert "in_secret_instance_id" not in json.dumps(draft)
    assert draft["series"][0]["status"] == "failed"


def test_a_study_without_pictures_fails_with_a_plain_reason(harness, ac):
    class Ctx:
        user_id, ukey, blobs, ai = ac.user["id"], None, None, harness.fake_ai

        @staticmethod
        def progress(pct, stage):
            pass
    with pytest.raises(ValueError, match="no pictures to read"):
        threaded.run(Ctx, {"id": "st_x", "study_uid": "1.2", "series": [], "modalities": []})


# ------------------------------------------------------------------ the byte budget
def _keys(harness, ac):
    return crypto_mod.keyring.for_user(ac.user["id"]), blobs_mod.BlobStore(harness.settings.data_dir)


def test_the_pictures_of_a_turn_stay_inside_its_byte_budget(harness, ac):
    rng = np.random.default_rng(11)
    uid, series_uid = generate_uid(prefix="2.25.7000."), generate_uid(prefix="2.25.7100.")
    files = []
    for i in range(10):     # noise does not compress: the worst case for a slice
        ds = synth._base("MR", uid, series_uid, generate_uid(prefix="2.25.7200."), 300, 200,
                         series_desc="AX NOISE", study_desc="MRI TEST", bits=8, window=(128, 256),
                         instance_number=i + 1, sop_class="1.2.840.10008.5.1.4.1.1.4")
        files.append((f"n{i}.dcm", synth._encode(ds, rng.integers(0, 256, (300, 200), dtype=np.uint8))))
    study = upload_study(ac, [files])
    ukey, blobs = _keys(harness, ac)
    (ts,) = readplan.thread_plan(store.study_detail(ac.user["id"], ukey, study["id"])).series
    numbers = list(range(1, 11))
    full = readplan.render_slices(ac.user["id"], ukey, blobs, ts, numbers)
    assert len(full.pictures) == 10 and full.side == 768
    assert size_of(full.pictures[0][1]) == (768, 1152, "JPEG"), "short side 768, shape kept"
    # a tight budget first steps the size down, keeping every slice …
    tight = readplan.render_slices(ac.user["id"], ukey, blobs, ts, numbers, budget=full.size // 2)
    assert len(tight.pictures) == 10 and tight.size <= full.size // 2 and tight.side in (640, 512, 384)
    # … and only below the smallest size thins the slices, evenly, saying which stayed
    thin = readplan.render_slices(ac.user["id"], ukey, blobs, ts, numbers, budget=full.size // 12)
    assert 1 <= len(thin.pictures) < 10 and thin.size <= full.size // 12 and thin.side == 384
    kept = thin.numbers(ts.number)
    assert kept == sorted(kept) and [cap for cap, _p in thin.pictures] == [
        f"Series 1, picture {n} of 10" for n in kept]
    assert set(thin.refs(ts.number)) == set(kept)
    # the marker search never enlarges, and a bigger slice comes down to its size
    small = readplan.render_slices(ac.user["id"], ukey, blobs, ts, numbers, short_side=256, enlarge=False)
    assert size_of(small.pictures[0][1])[:2] == (200, 300)
    # the whole conversation is held to what one request may carry
    assert readplan.REQUEST_PICTURE_BYTES * 4 // 3 + 256 * 1024 < ai_mod.MAX_REQUEST_BYTES


def test_each_turn_gets_an_even_share_of_what_the_conversation_may_still_carry(harness, ac, monkeypatch):
    seen = []
    real = readplan.render_slices

    def render(user_id, ukey, blobs, ts, numbers, **kw):
        if "budget" in kw:
            seen.append(kw["budget"])
        return real(user_id, ukey, blobs, ts, numbers, **kw)
    monkeypatch.setattr(readplan, "render_slices", render)
    study = ankle_mri(ac)
    script(harness, marker(9), "Dark.", choose(2), marker(), "Bright.", choose(None), VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    total = readplan.REQUEST_PICTURE_BYTES
    assert seen[0] == total // 5 and total // 5 < seen[1] <= total // 4, "what one turn did not use rolls over"


# ------------------------------------------------------------------ earlier drafts and the report check
def test_drafts_from_the_two_read_version_and_older_still_open_unchanged(harness, ac, ct_study):
    ukey, _blobs = _keys(harness, ac)
    oldest = {"study_uid": ct_study["study_uid"], "label": "aiDraft", "status": "ok",
              "note": "AI draft — review before acting. Not a diagnosis.",
              "findings": [{"region": "right upper lobe", "finding": "9 mm nodule", "confidence": 0.81,
                            "frames": [0], "frame_ref": {"instance": "in_x", "frame": 0, "series": "se_x"}}],
              "key_frames": [{"instance": "in_x", "frame": 0, "series": "se_x", "modality": "CT"}]}
    two_read = {"version": 2, "study_uid": ct_study["study_uid"], "label": "aiDraft", "status": "ok",
                "note": "AI draft — review before acting. Not a diagnosis.", "basis_method": "rules-1",
                "findings": [{"region": "right upper lobe", "finding": "9 mm nodule", "basis": "both",
                              "slices": [2], "series": "se_x", "series_name": "AX"}],
                "series": [{"series": "se_x", "name": "AX", "status": "read", "pictures_total": 3,
                            "pictures_read": 3, "findings": 1}],
                "coverage": {"series_total": 1, "series_read": 1, "series_compared": 1, "pictures_total": 3,
                             "pictures_read": 3, "series_cap": 16, "pictures_cap": 40},
                "history": {"attached": True, "why_not": "", "sections": ["this study"], "chars": 9,
                            "text": "This study", "note": "Each series was read twice."}}
    for draft in (oldest, two_read):
        store.save_draft(ac.user["id"], ukey, ct_study["id"], draft, "older-model")
    stored = [d["draft"] for d in ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]["ai_drafts"]]
    assert sorted(stored, key=lambda d: d.get("version", 0)) == [oldest, two_read]
    # the report check takes an earlier draft's findings as it always did …
    assert airead.report_check_findings(oldest) == oldest["findings"]
    assert airead.report_check_findings(two_read) == two_read["findings"]
    assert airead.concordance_view(airead.report_check_findings(two_read)) == [
        {"region": "right upper lobe", "finding": "9 mm nodule",
         "basis": "reported with and without the person's history attached"}]
    # … and a threaded draft's things seen plus its leading explanation
    verdict = airead.parse_verdict(json.dumps(VERDICT), {})
    view = airead.concordance_view(airead.report_check_findings(
        {"version": 3, "findings": airead.draft_findings(verdict), "pictures_only": verdict}))
    assert view[-1] == {"region": "overall, from the pictures alone",
                        "finding": "Most likely: a fluid-filled cyst. Alternatives: a solid lump; an inflamed "
                                   "tendon sheath."}
    assert [row["finding"] for row in view[:-1]] == [f["feature"] for f in VERDICT["features_sure"]]
    assert airead.report_check_findings({"findings": [], "pictures_only": {"status": "failed"}}) == []
    assert airead.report_check_findings(None) == []


# ------------------------------------------------------------------ the record block, as the read receives it
def _with_record(ac, study_id):
    """A visit, a problem, a medicine and a note on the study, entered as the person would."""
    assert ac.post("/api/visit/visits", json={
        "visit_date": "2026-09-22", "facility": "Example Hand Clinic", "provider": "Dr. Ada Fake",
        "reason": "Left ankle pain after a fall", "summary": "Tender over the scaphoid; MRI ordered."
    }).status_code == 200
    assert ac.post("/api/visit/visits", json={
        "visit_date": "2024-01-10", "facility": "Example Clinic", "provider": "Dr. Old",
        "reason": "Unrelated visit long ago", "summary": "Nothing of note."}).status_code == 200
    assert ac.post("/api/records/items", json={
        "kind": "problem", "code": "195967001", "code_system": "snomed", "display": "Osteopenia",
        "status": "active", "effective_dt": "2023-05-01", "value": {}, "source": "manual"}).status_code == 200
    assert ac.post("/api/records/items", json={
        "kind": "problem", "code": "195967002", "code_system": "snomed", "display": "Tennis elbow",
        "status": "resolved", "effective_dt": "2020-02-01", "value": {}, "source": "manual"}).status_code == 200
    assert ac.post("/api/meds/meds", json={
        "name": "Zytoquixinamine", "dose": "10 mg", "route": "oral", "schedule": "mornings",
        "start_day": "2026-01-05"}).status_code == 200
    assert ac.post(f"/api/imaging/studies/{study_id}/notes",
                   json={"text": "Ask whether the bright spot was there in 2025"}).status_code == 200


def test_the_reconciliation_carries_the_connected_record_and_the_pictures_phase_none_of_it(harness, ac, calls):
    uid = generate_uid(prefix="2.25.7000.")
    study = upload_study(ac, [series_files(
        uid, desc="COR T2 STIR W WO", slices=3, orientation=CORONAL,
        tags={"ReasonForStudy": "rule out occult scaphoid fracture"})])
    _with_record(ac, study["id"])
    script(harness, marker(), "A bright band.", VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    *alone, connected = calls
    connected = connected["prompt"]
    # the pictures phase: what the scanner wrote about the series, and nothing about the person
    system = alone[1]["before"][0]["text"]
    assert "This examination: MRI of the ankle." in system
    assert "[1] COR T2 STIR with and without - coronal plane, 3 slices" in system, "shorthand is spelled out"
    record = ("scaphoid fracture", "Left ankle pain after a fall", "Tender over the scaphoid", "Osteopenia",
              "Zytoquixinamine", "bright spot", "MRI ANKLE", "RECORD", "2026-09-22")
    for call in alone:
        seen = call["prompt"] + " ".join(m["text"] for m in call["before"])
        for words in record:
            assert words not in seen, f"{call['purpose']} must not see {words!r}"
    for words in record:
        assert words in connected, f"the reconciliation is missing {words!r}"
    # the block is yesterday's: study description spelled out, near visits, current problems and medicines
    assert "This study: MRI ANKLE LT with and without CONTRAST (MRI; ankle), dated 2026-10-01." in connected
    assert "Reason given with the scan: rule out occult scaphoid fracture" in connected
    assert "(9 days before the study)" in connected and "Unrelated visit long ago" not in connected
    assert "Active problems: Osteopenia, since 2023-05-01" in connected
    assert "Past problems (resolved or in remission): Tennis elbow, from 2020-02-01" in connected
    assert "Current medicines: Zytoquixinamine 10 mg mornings" in connected
    for leak in (ac.user["id"], ac.user["email"], study["id"], "Example Hand Clinic", "Dr. Ada Fake", "SYN-E19"):
        assert leak not in connected
    history = draft_of(ac, study["id"])["history"]
    assert history["attached"] is True and history["why_not"] == ""
    assert history["sections"] == ["this study", "visits", "problems", "medicines", "imaging notes",
                                   "past problems"]
    assert f"<<<RECORD\n{history['text']}\nRECORD>>>" in connected
    assert history["chars"] == len(history["text"]) <= 4000
    assert history["note"].startswith("After the verdict from the pictures alone was stored")


def test_a_study_with_very_many_series_lists_the_first_forty():
    plan = _plan(*[(f"AX T1 {n}", 2) for n in range(1, 43)], ("EMPTY", 0))
    assert len(plan.series) == readplan.LIST_MAX_SERIES == 40 and plan.series_total == 43
    assert [(s["name"], s["reason"]) for s in plan.skipped] == [
        ("AX T1 41", "one read lists the first 40 series of a study"),
        ("AX T1 42", "one read lists the first 40 series of a study"), ("EMPTY", "it holds no pictures")]
    assert plan.pictures_total == 84 and plan.by_number(40).desc == "AX T1 40" and plan.by_number(41) is None


# ------------------------------------------------------------------ colour pictures
def test_colour_pictures_go_to_the_model_in_colour(harness, ac, calls):
    """A colour ultrasound loop is a volume to the read; a single colour picture stands alone."""
    if not hasattr(synth, "make_colour_native"):
        pytest.skip("colour uploads are not in this tree (they arrive with the upload change)")
    data, source = synth.make_colour_native("RGB", frames=4, rows=48, cols=64)
    job, _ = upload_files(ac, [("colour-loop.dcm", data)])
    assert job["status"] == "done" and job["result"]["ok"] == 1, job
    study_id = job["result"]["studies"][0]["study_id"]
    script(harness, "A coloured band across the loop.", VERDICT, RECONCILE)
    assert read(ac, study_id)["status"] == "done"
    look = calls[0]
    assert look["purpose"] == "imaging_read_look" and len(look["pictures"]) == 4
    img = Image.open(io.BytesIO(look["pictures"][0][1]))
    assert (img.format, img.mode, img.size) == ("JPEG", "RGB", (1024, 768)), "short side 768, colour kept"
    # the colours are the file's own, not stretched by a grey-scale window
    small = np.asarray(img.resize((64, 48)), dtype=np.int16)
    assert np.abs(small - source[0].astype(np.int16)).mean() < 12
    ukey, blobs = _keys(harness, ac)
    (ts,) = readplan.thread_plan(store.study_detail(ac.user["id"], ukey, study_id)).series
    still = readplan.render_views(ac.user["id"], ukey, blobs, [(ts, 1)])
    assert Image.open(io.BytesIO(still.pictures[0][1])).mode == "RGB"


# ------------------------------------------------------------------ like-for-like pairs only
def dixon_ankle(ac):
    """A plain coronal T1, a sagittal in-phase Dixon T1, the coronal plane after
    contrast (image type not stated) and the sagittal plane after contrast as its
    in-phase and opposed-phase images. Listed as series 1 to 5. The only pair
    known to be like-for-like is sagittal in-phase: series 2 and 4."""
    uid = generate_uid(prefix="2.25.7000.")
    return upload_study(ac, [series_files(uid, desc=d, number=n, slices=6) for n, d in enumerate(
        ["COR T1", "SAG T1 DIXON IN", "COR T1 DIXON POST", "SAG T1 DIXON IN POST", "SAG T1 DIXON OPP POST"], 1)])


def test_a_post_contrast_series_without_a_like_for_like_partner_is_offered_the_true_pair(harness, ac, calls):
    study = dixon_ankle(ac)
    script(harness, marker(3), "A dark round area under the marker.",
           choose(3, question="Does it take up contrast?"),                  # COR T1 DIXON POST
           choose(4, question="Does its centre brighten?", why="that pair is like-for-like"),
           marker(3), "Only a thin rim is brighter.", choose(None), VERDICT, RECONCILE)
    job = read(ac, study["id"])
    assert job["status"] == "done", job
    offer = [c for c in calls if c["purpose"] == "imaging_read_choose"][1]
    assert offer["prompt"] == airead.pair_offer(
        "3 (COR T1 DIXON POST)", ["1 (COR T1)"], "2 (SAG T1 DIXON IN)", "4 (SAG T1 DIXON IN POST)",
        ["5 (SAG T1 DIXON OPP POST)"])
    for told in ("The only series of its plane taken before contrast, series 1 (COR T1), is a different kind of "
                 "sequence, so a before-and-after comparison there would not be like-for-like.",
                 "A like-for-like pair exists in another plane: series 2 (SAG T1 DIXON IN) before contrast and "
                 "series 4 (SAG T1 DIXON IN POST) after",
                 "series 4 and series 5 are two image types of the same acquisition"):
        assert told in offer["prompt"]
    one, two = draft_of(ac, study["id"])["turns"]
    assert [t["series_number"] for t in (one, two)] == [2, 4], "the plain coronal T1 was not shown as a partner"
    assert (two["compared_with"], two["like_for_like"], two["chosen_by"]) == ([2], True, "ai")
    assert two["pairing"] == (
        "The AI first asked for series 3 (COR T1 DIXON POST). BALM told it a before-and-after comparison "
        "there would not be like-for-like and offered series 4 (SAG T1 DIXON IN POST) with series 2 "
        "(SAG T1 DIXON IN); the AI chose series 4 instead.")
    assert two["question"] == "Does its centre brighten?\n\n" + airead.post_contrast_note(
        ["2, SAG T1 DIXON IN"], [], ["5"])
    assert ("This series and series 5 are two image types of the SAME acquisition after contrast (their "
            "descriptions do not say which is which), not two scans. They show the same contrast uptake: if they "
            "seem to disagree about the centre, the difference is the image type, not the lesion") in two["question"]
    assert "may be" not in two["question"], "nothing is said about the other set that is not known"


def test_a_model_that_keeps_its_unpaired_choice_judges_it_by_pattern_alone(harness, ac, calls):
    study = dixon_ankle(ac)
    script(harness, marker(3), "Dark.", choose(3), choose(3, why="I want the coronal view"),
           marker(3), "The centre is no brighter than muscle.", choose(None), VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    one, two = draft_of(ac, study["id"])["turns"]
    assert two["series_number"] == 3 and two["like_for_like"] is False and two["compared_with"] == []
    assert two["pairing"].endswith("; the AI kept series 3.")
    assert two["question"].endswith(airead.post_contrast_note([], [], []))
    assert [c["purpose"] for c in calls].count("imaging_read_look") == 2, "no unlike partner was slipped in"


def test_a_dixon_pair_whose_image_types_are_not_stated_is_never_called_like_for_like(harness, ac, calls):
    """The shape of the measured study: in-phase before contrast, two unnamed
    Dixon images after. Calling that pair like-for-like made the reads judge
    "brighter than before" and call a fluid-filled lesion solid."""
    uid = generate_uid(prefix="2.25.7000.")
    study = upload_study(ac, [series_files(uid, desc=d, number=n, slices=6) for n, d in enumerate(
        ["SAG T1 DIXON IN", "SAG T1 DIXON POST A", "SAG T1 DIXON POST B"], 1)])
    script(harness, marker(3), "Dark.", choose(2), marker(3), "The centre is no brighter than muscle.",
           choose(None), VERDICT, RECONCILE)
    assert read(ac, study["id"])["status"] == "done"
    assert [c["purpose"] for c in calls].count("imaging_read_choose") == 2, "no pair is known: nothing to offer"
    one, two = draft_of(ac, study["id"])["turns"]
    assert (two["series_number"], two["compared_with"], two["like_for_like"], two["across_image_types"]) == (
        2, [], False, [1])
    assert "pairing" not in two
    why = "it is the in-phase Dixon image, and this series' description does not say which it is"
    assert two["question"].endswith(airead.post_contrast_note([], [("1, SAG T1 DIXON IN", why)], ["3"]))
    assert ('Do NOT judge enhancement by "brighter than before" against series 1, SAG T1 DIXON IN: ' + why) \
        in two["question"]
    assert "A before-and-after comparison is also possible" not in two["question"]
    # another family already in the conversation is ruled out the same way
    other = harness.login("member")
    second = upload_study(other, [series_files(uid2, desc=d, number=n, slices=6) for uid2 in [generate_uid(
        prefix="2.25.7000.")] for n, d in enumerate(["COR T1", "COR T1 DIXON POST A"], 1)])
    harness.fake_ai.script.clear()
    script(harness, marker(3), "Dark.", choose(2), marker(3), "Grey centre.", VERDICT, RECONCILE)
    assert read(other, second["id"])["status"] == "done"
    _first, post = draft_of(other, second["id"])["turns"]
    assert (post["compared_with"], post["like_for_like"], post["across_image_types"]) == ([], False, [1])
    assert post["question"].endswith(airead.post_contrast_note(
        [], [("1, COR T1", "it is a different kind of sequence")], []))


def test_enhancement_is_judged_by_its_pattern_against_muscle():
    """General practice, and what the measured reads got wrong when only asked
    whether the area was brighter than before."""
    note = airead.post_contrast_note([], [], [])
    for told in ("Judge enhancement by its PATTERN on these pictures, not by how bright the area looks overall",
                 "First say whether fat (under the skin, in the bone marrow) is bright or dark on these pictures; "
                 "dark means they are fat-suppressed",
                 "Either way the yardstick is MUSCLE on the same picture",
                 "On fat-suppressed pictures everything that is not fat stands out against the dark fat: that "
                 "alone is not enhancement",
                 "On pictures with bright fat, the fat next to the area can make it look brighter than it is",
                 "A centre that stays dark or grey, no brighter than muscle, with a thin brighter edge is rim "
                 "enhancement only, which is typical of a fluid-filled lesion",
                 "A centre that is clearly brighter than muscle throughout is solid enhancement",
                 'Say "cannot tell" if the area is too small on these slices'):
        assert told in note, told
    assert "brighter than before" not in note and "like-for-like" not in note
    for word in ("ankle", "ganglion", "cyst"):
        assert word not in note, "general wording, for any body part"
    asked = airead.verdict_question("none")
    assert ('"thin rim only" when the centre is no brighter than muscle and only a thin edge is bright; "solid or '
            'centre" when the centre is clearly brighter than muscle throughout') in asked
    assert '"not comparable" when all you have is a before-and-after impression across different image types' in asked
    assert "would best test your answer" not in airead.choose_question(3)


# ------------------------------------------------------------------ agreement between reads
FIXED_CYST = {"contents": "fluid-like", "bright_on_fluid_sensitive_pictures": "yes",
              "enhancement_after_contrast": "thin rim only", "margins": "well defined",
              "swelling_or_fluid_around_it": "yes", "leading_kind": "cyst-like"}


def verdict(most_likely="a fluid-filled cyst", **fixed) -> dict:
    """A read's verdict with its fixed answers; `fixed` overrides the cyst-like ones."""
    return {**VERDICT, "most_likely": most_likely, "fixed": {**FIXED_CYST, **fixed}}


SOLID = verdict("an enhancing solid mass", contents="solid", enhancement_after_contrast="solid or centre",
                leading_kind="solid mass", margins="ill defined")


def test_the_verdict_question_asks_fixed_points_that_the_code_can_count():
    asked = airead.verdict_question("none")
    for key, values in (("contents", "fluid-like | solid | mixed | cannot tell"),
                        ("bright_on_fluid_sensitive_pictures", "yes | no | not shown | cannot tell"),
                        ("enhancement_after_contrast",
                         "none | thin rim only | solid or centre | not comparable | not shown | cannot tell"),
                        ("margins", "well defined | ill defined | cannot tell"),
                        ("swelling_or_fluid_around_it", "yes | no | cannot tell"),
                        ("leading_kind", "cyst-like | infection or abscess | solid mass | other | cannot tell")):
        assert f'"{key}": "{values}"' in asked
    assert '"abnormal": "yes | no | cannot tell"' in asked and "exactly one of the values listed" in asked
    for word in ("ankle", "ganglion", "confidence", "%"):
        assert word not in asked, "general points, for any body part; no percentages"
    got = airead.parse_verdict(json.dumps(SOLID), {})["fixed"]
    assert got == {"abnormal": "yes", "contents": "solid", "fluid_bright": "yes", "enhancement": "solid or centre",
                   "margins": "ill defined", "surrounding": "yes", "leading_kind": "solid mass"}
    # only the listed values count; anything else is "cannot tell"
    loose = airead.parse_verdict(json.dumps({"abnormal": "no", "fixed": {
        "contents": "Fluid-Like.", "enhancement_after_contrast": "Solid or center, strongly",
        "margins": "ILL-DEFINED", "leading_kind": "probably a cyst", "swelling_or_fluid_around_it": 3,
        "bright_on_fluid_sensitive_pictures": "not_shown"}}), {})["fixed"]
    assert loose == {"abnormal": "no", "contents": "fluid-like", "fluid_bright": "not shown",
                     "enhancement": "solid or centre", "margins": "ill defined", "surrounding": "cannot tell",
                     "leading_kind": "cannot tell"}
    assert set(airead.parse_verdict('{"abnormal": "yes"}', {})["fixed"].values()) == {"yes", "cannot tell"}


def _parsed(*verdicts):
    return [v if "status" in v else airead.parse_verdict(json.dumps(v), {}) for v in verdicts]


def test_agreement_is_counted_per_field_and_needs_two_reads():
    got = airead.agree(_parsed(SOLID, verdict(), verdict(margins="ill defined", swelling_or_fluid_around_it="no")))
    assert (got["status"], got["reads"], got["reads_ok"], got["failed_reads"]) == ("ok", 3, 3, [])
    by = {f["name"]: f for f in got["fields"]}
    assert [f["name"] for f in got["fields"]] == ["abnormal", "contents", "fluid_bright", "enhancement", "margins",
                                                  "surrounding", "leading_kind"]
    assert (by["abnormal"]["value"], by["abnormal"]["count"], by["abnormal"]["of"]) == ("yes", 3, 3)
    assert by["enhancement"] == {
        "name": "enhancement", "label": "Enhancement after contrast", "value": "thin rim only", "count": 2,
        "of": 3, "agreed": True, "votes": [{"value": "thin rim only", "count": 2},
                                           {"value": "solid or centre", "count": 1}],
        "line": "Enhancement after contrast: thin rim only (2 of 3 reads; solid or centre: 1)"}
    assert by["margins"]["line"] == "Margins: ill defined (2 of 3 reads; well defined: 1)"
    assert by["leading_kind"]["line"] == "Leading kind: cyst-like (2 of 3 reads; solid mass: 1)"
    assert by["fluid_bright"]["line"] == "Bright on fluid-sensitive pictures: yes (3 of 3 reads)"
    assert got["abnormal"] == "yes"
    # the words come whole from the read that matches the agreed values on the most fields
    assert got["chosen_read"] == 2 and got["most_likely"] == "a fluid-filled cyst"
    assert airead.agree(_parsed(verdict(), SOLID, verdict()))["chosen_read"] == 1, "the earliest on a tie"
    assert airead.agree(_parsed(SOLID, SOLID, verdict()))["most_likely"] == "an enhancing solid mass"


def test_fields_the_reads_did_not_agree_on_carry_no_value():
    three = airead.agree(_parsed(verdict(enhancement_after_contrast="none"), verdict(),
                                 verdict(enhancement_after_contrast="not shown")))
    varied = next(f for f in three["fields"] if f["name"] == "enhancement")
    assert (varied["value"], varied["count"], varied["agreed"]) == ("", 0, False)
    assert varied["line"] == ("Enhancement after contrast: the reads did not agree (none: 1, thin rim only: 1, "
                              "not shown: 1)")
    # reads may agree that the pictures did not settle a point
    unsettled = airead.agree(_parsed(*[verdict(enhancement_after_contrast="not comparable")] * 2, verdict()))
    assert next(f for f in unsettled["fields"] if f["name"] == "enhancement")["value"] == "not comparable"
    assert "not comparable" in airead.UNSETTLED and "thin rim only" not in airead.UNSETTLED
    # whether anything is abnormal can itself be in doubt
    split = airead.agree(_parsed(verdict(), {**verdict(), "abnormal": "no"}, {**verdict(), "abnormal": "cannot tell"}))
    assert split["abnormal"] == "cannot tell" and split["fields"][0]["agreed"] is False


def test_fewer_than_three_successful_reads_are_said_as_such():
    lost = {"status": "failed", "reason": "the AI took too long to answer"}
    two = airead.agree(_parsed(verdict(), lost, SOLID))
    assert (two["reads"], two["reads_ok"]) == (3, 2)
    assert two["failed_reads"] == [{"read": 2, "reason": "the AI took too long to answer"}]
    by = {f["name"]: f for f in two["fields"]}
    assert by["fluid_bright"]["line"] == "Bright on fluid-sensitive pictures: yes (2 of 2 reads)"
    assert by["enhancement"]["agreed"] is False and by["enhancement"]["value"] == ""
    assert two["chosen_read"] == 1
    one = airead.agree(_parsed(lost, lost, SOLID))
    assert (one["reads_ok"], one["chosen_read"], one["most_likely"]) == (1, 3, "an enhancing solid mass")
    assert all(f["agreed"] is False and f["of"] == 1 and f["count"] == 1 for f in one["fields"]), \
        "one read cannot confirm itself"
    assert next(f for f in one["fields"] if f["name"] == "contents")["line"] == "Contents: solid (one read)"
    none = airead.agree([lost, {"status": "failed", "reason": "x"}, lost])
    assert none == {"status": "failed", "reason": "the AI took too long to answer", "reads": 3, "reads_ok": 0}


def test_three_reads_run_one_after_another_and_the_agreed_verdict_is_what_is_frozen(
        harness, ac, calls, ct_study, three_reads):
    _visit(ac)
    script(harness, marker(2), "A bright round spot.", SOLID,
           marker(2), "A dark centre with a bright rim.", verdict(),
           marker(2), "A rim only.", verdict("a cyst with a thin wall", margins="ill defined"), RECONCILE)
    job = read(ac, ct_study["id"])
    assert job["status"] == "done", job
    assert [c["purpose"] for c in calls] == ["imaging_read_locate", "imaging_read_look", "imaging_read_verdict"] * 3 \
        + ["imaging_read_record"]
    assert [c["stage"] for c in calls] == [
        "read1/3:locate:1:5:1", "read1/3:look:1:5:1", "read1/3:verdict",
        "read2/3:locate:1:5:1", "read2/3:look:1:5:1", "read2/3:verdict",
        "read3/3:locate:1:5:1", "read3/3:look:1:5:1", "read3/3:verdict", "record"]
    # each read is its own conversation: none carries another's pictures, answers or verdict
    for look in (calls[4], calls[7]):
        assert [(m["role"], m["pictures"]) for m in look["before"]] == [("system", 0), ("user", 3)]
    assert "bright round spot" not in " ".join(m["text"] for m in calls[5]["before"])
    draft = draft_of(ac, ct_study["id"])
    agreed = draft["pictures_only"]
    assert (agreed["status"], agreed["reads"], agreed["reads_ok"], agreed["chosen_read"]) == ("ok", 3, 3, 3)
    by = {f["name"]: f for f in agreed["fields"]}
    assert by["enhancement"]["line"] == "Enhancement after contrast: thin rim only (2 of 3 reads; solid or centre: 1)"
    assert by["leading_kind"]["value"] == "cyst-like" and by["contents"]["count"] == 2
    assert by["margins"]["line"] == "Margins: ill defined (2 of 3 reads; well defined: 1)"
    assert agreed["most_likely"] == "a cyst with a thin wall", "the words of the read that matched the others most"
    assert airead.frozen_intact(agreed) and agreed["frozen"]["before_record"] is True
    assert [f["finding"] for f in draft["findings"]] == [f["feature"] for f in agreed["features_sure"]]
    # every read is kept: what it answered, and what it looked at
    assert [(r["read"], r["status"], r["fixed"]["leading_kind"], r["most_likely"]) for r in draft["reads"]] == [
        (1, "ok", "solid mass", "an enhancing solid mass"), (2, "ok", "cyst-like", "a fluid-filled cyst"),
        (3, "ok", "cyst-like", "a cyst with a thin wall")]
    assert [(t["read"], t["n"], t["status"]) for t in draft["turns"]] == [(1, 1, "answered"), (2, 1, "answered"),
                                                                          (3, 1, "answered")]
    assert draft["coverage"]["reads"] == 3 and draft["coverage"]["pictures_read"] == 3
    assert draft["cost"]["calls"] == 10 and draft["cost"]["reads"] == 3 and draft["cost"]["picture_turns"] == 3
    assert job["result"]["reads"] == 3 and job["result"]["reads_ok"] == 3 and job["result"]["calls"] == 10
    # the record is brought in once, after the freeze, into the conversation of the chosen read
    record = calls[-1]
    assert record["before"][2]["text"] == "A rim only."
    assert "These pictures were read 3 times, each read on its own" in record["prompt"]
    assert "- Enhancement after contrast: thin rim only (2 of 3 reads; solid or centre: 1)" in record["prompt"]
    assert "- Most likely, in the words of read 3: a cyst with a thin wall" in record["prompt"]
    for call in calls[:-1]:
        assert "Lump on the palm" not in call["prompt"] + " ".join(m["text"] for m in call["before"])
    assert draft["reconciliation"]["status"] == "ok"


def test_a_read_that_gives_no_verdict_leaves_the_other_two(harness, ac, calls, ct_study, three_reads):
    script(harness, marker(2), "A spot.", verdict(),
           marker(2), "A spot.", "It is a cyst, I think.", "Yes, a cyst.",       # read 2: no readable verdict
           marker(2), "A spot.", verdict(), RECONCILE)
    job = read(ac, ct_study["id"])
    assert job["status"] == "done", job
    agreed = draft_of(ac, ct_study["id"])["pictures_only"]
    assert (agreed["status"], agreed["reads"], agreed["reads_ok"], agreed["chosen_read"]) == ("ok", 3, 2, 1)
    assert agreed["failed_reads"] == [{"read": 2, "reason": "the AI answered, but not in a form BALM could read"}]
    assert next(f for f in agreed["fields"] if f["name"] == "contents")["line"] == "Contents: fluid-like (2 of 2 reads)"
    assert [r["status"] for r in draft_of(ac, ct_study["id"])["reads"]] == ["ok", "failed", "ok"]
    assert job["result"]["reads_ok"] == 2 and "These pictures were read 2 times" in calls[-1]["prompt"]


def test_one_successful_read_is_shown_for_what_it_is(harness, ac, calls, ct_study, three_reads):
    script(harness, marker(2), "A spot.", "no json", "still no json",
           marker(2), "A spot.", SOLID,
           marker(2), "A spot.", "no json", "still no json", RECONCILE)
    job = read(ac, ct_study["id"])
    assert job["status"] == "done", job
    draft = draft_of(ac, ct_study["id"])
    agreed = draft["pictures_only"]
    assert (agreed["reads_ok"], agreed["chosen_read"], agreed["most_likely"]) == (1, 2, "an enhancing solid mass")
    assert not any(f["agreed"] for f in agreed["fields"])
    assert draft["status"] == "ok" and airead.frozen_intact(agreed)
    assert calls[-1]["prompt"].startswith("Your verdict above is now fixed."), "one read: nothing was combined"


def test_when_the_ai_stops_answering_after_a_good_read_no_further_read_is_started(
        harness, ac, calls, ct_study, three_reads):
    script(harness, marker(2), "A spot.", verdict(), ("down", True), ("down", True), RECONCILE)
    job = read(ac, ct_study["id"])
    assert job["status"] == "done", job
    assert [c["stage"] for c in calls] == ["read1/3:locate:1:5:1", "read1/3:look:1:5:1", "read1/3:verdict",
                                           "read2/3:locate:1:5:1", "read2/3:look:1:5:1", "record"]
    draft = draft_of(ac, ct_study["id"])
    agreed = draft["pictures_only"]
    assert (agreed["reads"], agreed["reads_ok"]) == (3, 1)
    assert agreed["failed_reads"] == [
        {"read": 2, "reason": "the AI was not available"},
        {"read": 3, "reason": "not started, because the AI had stopped answering"}]
    assert [r["read"] for r in draft["reads"]] == [1, 2] and draft["cost"]["reads"] == 2


def test_with_three_reads_an_ai_that_answers_nothing_still_fails_the_job_at_once(
        harness, ac, calls, ct_study, three_reads):
    for _ in range(9):
        harness.fake_ai.add_script("down", fail=True)
    job = read(ac, ct_study["id"])
    assert job["status"] == "failed" and "AIUnavailable" in (job["error"] or "")
    assert len(calls) == 2, "the first read got no answer: the second and third are not tried"
    assert ac.get(f"/api/imaging/studies/{ct_study['id']}").json()["data"]["ai_drafts"] == []


def test_the_number_of_reads_is_a_setting_with_a_default_of_three(harness, monkeypatch):
    from balm.core import config as config_mod
    from balm.core import jobs as jobs_mod

    assert config_mod.Settings().imaging_picture_reads == 3 == threaded.PICTURE_READS
    assert dict(config_mod.ENV_DEFAULTS)["BALM_IMAGING_PICTURE_READS"] == "3"
    # the lane follows the running app's setting
    settings = jobs_mod._APP.state.settings
    assert settings.imaging_picture_reads == 1 == threaded.picture_reads(), "this module's one-read default"
    for n in (2, 3, 5):
        object.__setattr__(settings, "imaging_picture_reads", n)
        assert threaded.picture_reads() == n
    object.__setattr__(settings, "imaging_picture_reads", 1)
    # 1 to 5, a whole number: anything else stops the app from starting
    for bad in (0, 6, -1, 2.0, "3", None, True):
        with pytest.raises(config_mod.ConfigError, match="imaging_picture_reads must be a whole number from 1 to 5"):
            config_mod.Settings(env="test", imaging_picture_reads=bad).validate_for_start()
    for good in (1, 3, 5):
        config_mod.Settings(env="test", imaging_picture_reads=good).validate_for_start()
    # and it is read from the environment
    for name, _default in config_mod.ENV_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BALM_ENV", "test")
    assert config_mod.Settings.from_env().imaging_picture_reads == 3
    monkeypatch.setenv("BALM_IMAGING_PICTURE_READS", " 5 ")
    assert config_mod.Settings.from_env().imaging_picture_reads == 5
    for bad, why in (("0", "from 1 to 5"), ("9", "from 1 to 5"), ("three", "must be a whole number"),
                     ("", "must be a whole number")):
        monkeypatch.setenv("BALM_IMAGING_PICTURE_READS", bad)
        with pytest.raises(config_mod.ConfigError, match=why):
            config_mod.Settings.from_env()
    # without a running app the module's own default is used
    monkeypatch.setattr(jobs_mod, "_APP", None)
    assert threaded.picture_reads() == 3
    monkeypatch.setattr(threaded, "PICTURE_READS", 9)
    assert threaded.picture_reads() == 5


def test_orientation_is_read_through_the_lanes_own_reader(monkeypatch):
    """The reader that bounds deflated and compressed files before pydicom unpacks them."""
    from balm.lanes.imaging.engine import dicom
    seen = []
    real = dicom.dcmread

    def reader(fp, **kw):
        seen.append(kw)
        return real(fp, **kw)
    monkeypatch.setattr(dicom, "dcmread", reader)
    (_name, data), = series_files(generate_uid(prefix="2.25.7000."), slices=1, orientation=AXIAL)
    assert orient.header(data)["plane"] == "axial"
    assert seen == [{"force": True, "stop_before_pixels": True}]

    def refuse(fp, **kw):
        raise dicom.DicomError("deflated_too_large", "the file unpacks to more than BALM accepts")
    monkeypatch.setattr(dicom, "dcmread", refuse)
    assert orient.header(data) == {}, "a file the reader refuses says nothing about directions"
