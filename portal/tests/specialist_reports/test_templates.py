"""Wholly SYNTHETIC template counterexamples; exact stored values stay intact."""
from __future__ import annotations

from copy import deepcopy
from html.parser import HTMLParser
import json
from pathlib import Path
import os

import pytest

from balm.lanes.swarm.engine import sheet
from balm.lanes.case import engine as case
from balm.lanes.visit import engine as visit
from balm.lanes.records import engine as records

STAMP = "2026-11-08T12:34:56+00:00"
VALUE = "SYNTHETIC: 97.5% / 4.2 mmol/L / 2026-11-07 — 日本語 العربية"
HOSTILE = '<script src="https://external.invalid/x"></script><img onerror="alert(1)" src="x"> & " \' '
LONG = "SYNTHETIC-DIGEST-" + "abcdef0123456789" * 48


def sample_run():
    return {"id": "sr_SYNTHETIC", "status": "released", "released_at": STAMP,
            "question": "SYNTHETIC: What is recorded, and what is missing?", "n_records": 1,
            "records": [{"id": "SYNTHETIC-1", "card": "records", "kind": "item", "title": VALUE,
                         "occurred_at": "2026-11-07", "ref_type": "records_item", "ref_id": "SYNTHETIC-item"}],
            "roster": [{"role": "labs", "stage": "done", "model": "SYNTHETIC-model", "claims": 1,
                        "tokens_in": 12, "tokens_out": 6}],
            "claims": [{"agent": "labs", "text": VALUE, "cites": ["record:SYNTHETIC-1"],
                        "confidence": 0.83, "stance": "support", "group": 0, "disagreement": 0.0}],
            "groups": [{"id": 0}], "dropped": {"uncited": 0, "foreign": 0, "foreign_cites": 0},
            "synthesis": {"text": "SYNTHETIC AI inference, not a record fact.", "points": [],
                          "questions": ["SYNTHETIC: Which original document should the clinician review?"],
                          "model": "SYNTHETIC-referee"}, "lit_hits": []}


class Parsed(HTMLParser):
    def __init__(self, body):
        super().__init__(convert_charrefs=True)
        self.text = []
        self.tags = []
        self.attrs = []
        self.feed(body)
    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attrs.extend(attrs)
    def handle_data(self, data):
        self.text.append(data)


@pytest.mark.parametrize("builder", [sheet.build_sheet_text, sheet.build_sheet_html])
def test_model_rating_is_not_clinical_probability_and_sources_are_visible(builder):
    run = sample_run()
    body = builder(run)
    text = "".join(Parsed(body).text) if builder is sheet.build_sheet_html else body
    assert "model self-rating 0.83" in text
    assert "not a calibrated probability" in text
    assert "Selected source summaries" in text
    # ERRATA E26 (defects from the first real review): the sheet names a source by its title and
    # date; record ids, row ids and field names are plumbing and are not shown to the person
    assert "records_item:SYNTHETIC-item" not in text and "SYNTHETIC-item" not in text
    assert "2026-11-07" in text
    assert VALUE in text
    assert "Human-released" in text
    assert "does not verify" in text
    assert "SYNTHETIC-model" in text
    assert "SYNTHETIC-referee" in text
    assert run == sample_run(), "render must not mutate stored payload"


@pytest.mark.parametrize("builder", [sheet.build_sheet_text, sheet.build_sheet_html])
def test_missing_rating_synthesis_sources_and_questions_are_explicit(builder):
    run = sample_run()
    del run["claims"][0]["confidence"]
    run.update(records=[], synthesis=None, released_at=None, status="held", roster=[])
    body = builder(run)
    text = "".join(Parsed(body).text) if builder is sheet.build_sheet_html else body
    assert "model self-rating not recorded" in text
    assert "model self-rating 0.00" not in text
    assert "Synthesis not recorded" in text
    assert "Source summaries not recorded" in text
    assert "Questions not recorded" in text
    assert "Release not recorded" in text
    assert "Reviewers not recorded" in text


def test_every_html_field_is_inert_including_counts_sources_and_models():
    run = sample_run()
    run["id"] = HOSTILE
    run["question"] = HOSTILE
    run["n_records"] = HOSTILE
    run["released_at"] = HOSTILE
    run["records"] = [{key: HOSTILE for key in run["records"][0]}]
    run["roster"][0].update({key: HOSTILE for key in ("role", "stage", "model", "claims", "tokens_in", "tokens_out", "error")})
    run["dropped"] = {key: HOSTILE for key in run["dropped"]}
    run["claims"][0].update(text=HOSTILE, agent=HOSTILE, cites=[HOSTILE])
    run["synthesis"].update(text=HOSTILE, points=[HOSTILE], questions=[HOSTILE], model=HOSTILE)
    run["lit_hits"] = [{"pmid": HOSTILE, "year": HOSTILE, "title": HOSTILE}]
    body = sheet.build_sheet_html(run)
    parsed = Parsed(body)
    assert not set(parsed.tags).intersection({"script", "img", "iframe", "object", "embed", "link", "a", "form"})
    # ERRATA E26: the sheet is styled for reading and printing by ONE fixed style block; no value
    # from the run can reach it, and no element carries a style attribute
    assert parsed.tags.count("style") == 1
    assert body.count("<style>") == 1 and f"<style>{sheet.SHEET_STYLE}</style>" in body
    assert HOSTILE not in sheet.SHEET_STYLE and "<" not in sheet.SHEET_STYLE and "url(" not in sheet.SHEET_STYLE.lower()
    assert "@import" not in sheet.SHEET_STYLE.lower() and "expression(" not in sheet.SHEET_STYLE.lower()
    assert not any(k.startswith("on") or k in ("style", "src", "href") for k, v in parsed.attrs)
    assert HOSTILE in "".join(parsed.text)


def test_unbroken_text_has_safe_wrap_opportunities_without_data_loss():
    run = sample_run()
    run["claims"][0].update(text=LONG, cites=[LONG])
    run["records"][0]["title"] = LONG
    body = sheet.build_sheet_html(run)
    assert "<wbr>" in body
    assert "".join(Parsed(body).text).count(LONG) >= 3
    assert LONG in sheet.build_sheet_text(run)


def test_html_absent_helper_and_short_hostile_tokens_are_escaped():
    assert sheet._html_text(None) == "not recorded"
    assert sheet._html_text('<b>"&\'') == "&lt;b&gt;&quot;&amp;&#x27;"


@pytest.mark.parametrize("builder", [sheet.build_sheet_text, sheet.build_sheet_html])
def test_zero_rating_is_present_and_no_literature_is_not_negative_evidence(builder):
    run = sample_run()
    run["claims"][0]["confidence"] = 0.0
    body = builder(run)
    text = "".join(Parsed(body).text) if builder is sheet.build_sheet_html else body
    assert "model self-rating 0.00" in text
    assert "Literature search hits not recorded; no literature evidence implied." in text


@pytest.mark.parametrize("builder", [sheet.build_sheet_text, sheet.build_sheet_html])
def test_sources_missing_individual_fields_do_not_invent_facts(builder):
    run = sample_run()
    run["records"] = [{"id": "SYNTHETIC-1"}]
    body = builder(run)
    text = "".join(Parsed(body).text) if builder is sheet.build_sheet_html else body
    assert "date not recorded" in text and "title not recorded" in text
    assert "lane not recorded/kind not recorded" in text


@pytest.mark.parametrize("builder", [sheet.build_sheet_text, sheet.build_sheet_html])
def test_actual_questions_and_literature_titles_remain_literal_not_fabricated(builder):
    run = sample_run()
    run["lit_hits"] = [{"pmid": "SYNTHETIC-NOT-A-PAPER", "year": 2026,
                        "title": "SYNTHETIC source title only; not real evidence"}]
    body = builder(run)
    text = "".join(Parsed(body).text) if builder is sheet.build_sheet_html else body
    assert run["synthesis"]["questions"][0] in text
    assert "pmid:SYNTHETIC-NOT-A-PAPER" in text
    assert run["lit_hits"][0]["title"] in text
    assert "Questions not recorded" not in text
    assert "Literature search hits not recorded" not in text


def sample_case():
    return case.build_sheet({"id": "SYNTHETIC-case", "title": "SYNTHETIC visit", "status": "active"},
                            [{"n": 5, "state": "done", "note": VALUE},
                             {"n": 7, "state": "done", "note": "SYNTHETIC inference"}],
                            [{"step_n": 5, "kind": "record", "ref_id": "SYNTHETIC-record"}],
                            [{"id": "SYNTHETIC-note", "body": "SYNTHETIC patient note", "on_sheet": True}],
                            [], [], generated_at=STAMP)


def test_case_selection_and_linkage_are_not_clinical_confirmation():
    model = sample_case()
    text = case.build_sheet_txt(model).decode()
    assert "patient-entered note; selected for sheet, not clinically verified" in text
    assert "linked artifact; content not independently verified" in text
    assert "Release status not provided" in text
    assert "SYNTHETIC patient note" in text and VALUE in text
    assert "record:SYNTHETIC-record" in text
    assert "NOT YET CONFIRMED" in text
    assert "WHAT WE KNOW" in text  # Preserve established heading compatibility.


def test_case_limit_is_utf8_safe_and_never_silently_truncates():
    model = sample_case()
    model["title"] = "SYNTHETIC多"  # Position the old raw-byte cut inside a UTF-8 sequence.
    model["cited"] = [{"text": "界" * 20000, "refs": ["note:SYNTHETIC"], "confidence": "patient-verified"}]
    body = case.build_sheet_txt(model)
    text = body.decode("utf-8", errors="strict")
    assert len(body) <= case.SHEET_TEXT_MAX
    assert "TRUNCATED" in text
    assert "full stored sheet" in text
    assert "not medical advice" in text


def test_case_empty_cited_section_does_not_assert_a_confirmed_finding():
    model = sample_case()
    model["cited"] = []
    text = case.build_sheet_txt(model).decode()
    assert "no linked statements or selected notes recorded" in text
    assert "TRUNCATED" not in text


def test_followup_empty_is_not_implied_negative_and_labels_entered_context():
    text = visit.build_followups_txt([], {}).decode()
    assert "No follow-ups recorded" in text
    assert "does not mean none are needed" in text
    v = {"id": "SYNTHETIC-v", "visit_date": "2026-11-07", "facility": "", "provider": ""}
    text = visit.build_followups_txt([v], {v["id"]: [{"due": "2026-11-09", "text": VALUE, "done": False}]}).decode()
    assert "patient-entered" in text
    assert "not recorded" in text
    assert "SYNTHETIC-v" in text
    assert "[open] 2026-11-09 " + VALUE in text


def test_followup_empty_groups_and_orphan_context_are_explicit():
    text = visit.build_followups_txt([], {"SYNTHETIC-empty": []}).decode()
    assert "No follow-ups recorded" in text
    assert "SYNTHETIC-empty" not in text
    text = visit.build_followups_txt([], {"SYNTHETIC-orphan": [
        {"due": "2026-11-09", "text": VALUE, "done": True}]}).decode()
    assert "Visit SYNTHETIC-orphan: visit details not recorded" in text
    assert "[done] 2026-11-09 " + VALUE in text


def record(kind="problem"):
    return {"id": "SYNTHETIC-" + kind, "kind": kind, "code": "SYN001", "code_system": "local",
            "display": VALUE, "status": "active" if kind in ("problem", "allergy", "medication") else "completed",
            "effective_dt": "2026-11-07", "value": {"notes": HOSTILE, "dose": "4.2 mg", "percentage": "97.5%"},
            "source": "manual", "document_id": None, "entered_by": "SYNTHETIC-owner",
            "entered_by_name": "SYNTHETIC member", "created": STAMP, "updated": STAMP}


def test_fhir_mixed_registry_includes_medication_without_fake_patient_or_lost_provenance():
    items = [record(kind) for kind in records.KINDS]
    body = records.build_fhir_json(items)
    bundle = json.loads(body)
    assert bundle["patient_ref"] is None, "the builder has no patient identity; do not fabricate synthetic"
    resources = [entry["resource"] for entry in bundle["entry"]]
    assert [res["id"] for res in resources] == [it["id"] for it in items]
    assert resources[2]["resourceType"] == "MedicationStatement"
    assert resources[2]["effectiveDateTime"] == "2026-11-07"
    for it, res in zip(items, resources):
        assert it["display"] in json.dumps(res, ensure_ascii=False)
        notes = [note["text"] for note in res["note"]]
        assert json.dumps(it["value"], ensure_ascii=True) in notes
        provenance = json.loads(notes[-1])
        assert provenance["source"] == "manual" and provenance["document_id"] is None
        assert provenance["entered_by_name"] == "SYNTHETIC member"
    assert items == [record(kind) for kind in records.KINDS]


@pytest.mark.parametrize("code,system", [("", "none"), ("7", "rxnorm"), ("SYN001", "local")])
@pytest.mark.parametrize("effective,value", [(None, None), ("2026-11-07", {"dose": "0.0 mg", "note": VALUE})])
def test_fhir_medication_optional_fields_do_not_invent_dose_or_date(code, system, effective, value):
    item = {**record("medication"), "code": code, "code_system": system, "effective_dt": effective, "value": value}
    res = json.loads(records.build_fhir_json([item]))["entry"][0]["resource"]
    concept = res["medicationCodeableConcept"]
    if code:
        assert concept["coding"][0]["code"] == code
        assert concept["coding"][0]["system"] == ("http://www.nlm.nih.gov/research/umls/rxnorm" if system == "rxnorm" else "urn:balm:local")
    else:
        assert concept == {"text": VALUE}
    assert res.get("effectiveDateTime") == effective
    assert ("effectiveDateTime" in res) is (effective is not None)
    assert len(res["note"]) == (2 if value else 1)
    assert "dosage" not in res and "subject" not in res


def test_json_contracts_preserve_exact_values_and_null_not_unrecorded_text():
    item = record()
    result = json.loads(records.build_items_json([item]))
    assert result == [item]
    doc = {"id": "SYNTHETIC-doc", "doc_kind": "pdf", "mime": "application/pdf", "size": 12,
           "sha256": "ab" * 32, "received_at": STAMP, "filename": HOSTILE, "label": VALUE,
           "ocr_status": "queued", "ocr_job_id": None, "entered_by_name": "SYNTHETIC member"}
    # every custody value comes back exactly; a row without text also says, in fixed words, that it
    # holds the file's details only (ERRATA E22 amendment: read_state, has_text)
    row, = json.loads(records.build_documents_json([doc]))
    assert {k: row[k] for k in doc} == doc
    assert sorted(set(row) - set(doc)) == ["file_details_only", "has_text", "read_state", "read_state_words"]
    assert row["has_text"] is False and "text_parts" not in row
    assert records.build_items_json([]) == b"[]"
    assert records.build_documents_json([]) == b"[]"
    assert json.loads(visit.build_attachments_json([{"visit_id": "SYNTHETIC-v", "blob_id": "SYNTHETIC-b", "created": STAMP}], {}))[0]["name"] is None
    v = {"id": "SYNTHETIC-v", "visit_date": "2026-11-07", "facility": HOSTILE, "provider": VALUE,
         "provider_contact_id": None, "reason": VALUE, "summary": VALUE * 150, "created": STAMP, "updated": STAMP}
    exported = json.loads(visit.build_visits_json([v], {}))[0]
    assert exported == {**v, "followups": []}


def test_bank_wholly_synthetic_before_or_after_source_bound_exports():
    directory = os.environ.get("REPORTS_ARTIFACTS")
    if not directory:
        return
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    run = sample_run()
    run["claims"][0]["text"] += " " + LONG + " " + HOSTILE
    run["claims"][0]["cites"].append(LONG)
    run["records"][0]["title"] += " " + LONG
    for index in range(18):
        c = deepcopy(run["claims"][0])
        c.update(group=index+1, text=f"SYNTHETIC finding {index+1}. " + VALUE + " " + LONG)
        run["claims"].append(c)
        run["groups"].append({"id": index+1})
    (target / "swarm.html").write_text(sheet.build_sheet_html(run))
    (target / "swarm.txt").write_text(sheet.build_sheet_text(run))
    (target / "case.txt").write_bytes(case.build_sheet_txt(sample_case()))
    (target / "records.json").write_bytes(records.build_items_json([record()]))
    (target / "records.fhir.json").write_bytes(records.build_fhir_json([record()]))
    (target / "fixture.json").write_text(json.dumps(run, indent=2, ensure_ascii=False))
