"""Reconcile desk (wave 2): conservative conflict detection over synthetic
corpus.Record objects plus the patient's own decisions. No DB, no network, no
model. Synthetic data only.

Run: /usr/bin/python3 -B qa.py reconcile <label> py tests/lanes/ask/test_reconcile.py -x
"""
from __future__ import annotations

import pytest

from balm.core.web import BadRequest, NotFoundE
from balm.lanes.ask import reconcile
from balm.lanes.ask.corpus import Record


def R(ref, card, kind, title, date="", text="", lab_rows=()):
    parts = ref.split(":")
    open_type, open_id = (parts[1], parts[2]) if len(parts) == 3 else ("", "")
    return Record(ref=ref, card=card, kind=kind, title=title, date=date, text=text,
                  open_type=open_type, open_id=open_id, lab_rows=tuple(lab_rows))


def allergy(ref, name, date, detail, status="active"):
    return R(ref, "records", "Allergy", name, date,
             f"Allergy: {name}\nStatus: {status}\nDate: {date}\nDetail: {detail}")


def problem(ref, name, date="2024-01-01"):
    return R(ref, "records", "Problem", name, date, f"Problem: {name}\nStatus: active\nDate: {date}")


def medicine(ref, name, date, dose, status="current", extra=()):
    lines = [f"Medicine: {name}", f"Dose: {dose}", f"Started: {date}", f"Status: {status}", *extra]
    return R(ref, "meds", "Medicine", name, date, "\n".join(lines))


def visit(ref, date, text):
    return R(ref, "visit", "Visit", "Visit", date, text)


def lab(ref, date, rows):
    return R(ref, "labs", "Lab results", "Lab report", date,
             "Collected: " + date + "\n" + "\n".join(r[3] for r in rows), lab_rows=rows)


ALLERGY_PAIR = [
    allergy("records:item:a1", "Penicillin", "2024-03-01", "hives"),
    allergy("records:item:a2", "Penicillin", "2025-01-15", "anaphylaxis, carries an epipen"),
]


def view(records, space=None):
    return reconcile.handle(None, {"op": "view"}, records, space if space is not None else {})


def cats(result):
    return sorted({c["category"] for c in result["conflicts"]})


def first(result, category):
    for c in result["conflicts"]:
        if c["category"] == category:
            return c
    raise AssertionError(f"no {category} in {[c['category'] for c in result['conflicts']]}")


# ------------------------------------------------------------------ view only
def test_view_is_read_only_and_bounded_shape():
    space = {}
    result = view(ALLERGY_PAIR, space)
    assert space == {}, "view must not mutate the workspace"
    assert isinstance(result["conflicts"], list)
    assert "allergy_conflict" in cats(result)
    c = first(result, "allergy_conflict")
    assert len(c["sources"]) == 2
    for s in c["sources"]:
        assert s["href"].startswith("/app/")
        assert s["excerpt"]
        assert len(s["hash"]) == 16
        assert s["date"] in ("2024-03-01", "2025-01-15")


def test_identical_allergy_entries_are_not_a_conflict():
    recs = [allergy("records:item:a1", "Penicillin", "2024-03-01", "hives"),
            allergy("records:item:a2", "Penicillin", "2025-01-15", "hives")]
    assert "allergy_conflict" not in cats(view(recs))


def test_different_allergens_are_not_a_conflict():
    recs = [allergy("records:item:a1", "Penicillin", "2024-03-01", "hives"),
            allergy("records:item:a2", "Peanut", "2025-01-15", "hives")]
    assert "allergy_conflict" not in cats(view(recs))


def test_allergy_recorded_against_a_current_medicine():
    recs = [allergy("records:item:a1", "Penicillin", "2024-03-01", "hives"),
            medicine("meds:med:m1", "Penicillin", "2025-06-01", "500 mg")]
    assert "allergy_medication" in cats(view(recs))


def test_allergy_against_a_stopped_medicine_is_not_a_conflict():
    recs = [allergy("records:item:a1", "Penicillin", "2024-03-01", "hives"),
            medicine("meds:med:m1", "Penicillin", "2023-06-01", "500 mg", status="stopped",
                     extra=["Stopped: 2023-12-01"])]
    assert "allergy_medication" not in cats(view(recs))


# ------------------------------------------------------------- medication
def test_two_current_medicines_with_different_doses_disagree():
    recs = [medicine("meds:med:m1", "Metformin", "2024-01-01", "500 mg"),
            medicine("meds:med:m2", "Metformin", "2025-01-01", "1000 mg")]
    assert "medication_conflict" in cats(view(recs))


def test_same_dose_is_not_a_conflict():
    recs = [medicine("meds:med:m1", "Metformin", "2024-01-01", "500 mg"),
            medicine("meds:med:m2", "Metformin", "2025-01-01", "500 mg")]
    assert "medication_conflict" not in cats(view(recs))


def test_separate_past_course_then_a_new_one_is_not_a_conflict():
    recs = [medicine("meds:med:m1", "Amoxicillin", "2023-01-01", "500 mg", status="stopped",
                     extra=["Stopped: 2023-06-01"]),
            medicine("meds:med:m2", "Amoxicillin", "2025-01-01", "250 mg")]
    assert "medication_conflict" not in cats(view(recs))


# ------------------------------------------------------- problem vs denial
def test_problem_listed_in_one_record_and_denied_in_another():
    recs = [problem("records:item:p1", "Asthma"),
            visit("visit:visit:v1", "2025-02-03",
                  "Reason for the visit: cough\nSummary: no asthma today; inhaler used rarely")]
    assert "problem_denied" in cats(view(recs))


def test_mention_without_denial_is_not_a_conflict():
    recs = [problem("records:item:p1", "Asthma"),
            visit("visit:visit:v1", "2025-02-03",
                  "Reason for the visit: asthma follow-up\nSummary: inhaler technique reviewed")]
    assert "problem_denied" not in cats(view(recs))


def test_family_history_is_not_the_patients_conflict():
    recs = [problem("records:item:p1", "Asthma"),
            visit("visit:visit:v1", "2025-02-03",
                  "Summary: family history of asthma in the father; the patient never had asthma attacks "
                  "but denies a current diagnosis of asthma")]
    # the denial here is about the patient; the family clause must not be what triggers it,
    # and a family-only denial must produce nothing
    recs2 = [problem("records:item:p1", "Diabetes"),
             visit("visit:visit:v2", "2025-02-03", "Summary: no diabetes in the family history")]
    assert "problem_denied" not in cats(view(recs2))


# ------------------------------------------------------------ anatomical side
def test_left_and_right_for_the_same_body_part_disagree():
    recs = [R("imaging:study:s1", "imaging", "Imaging study", "Knee x-ray", "2025-01-01",
              "Imaging study: x-ray of the left knee\nBody part: left knee"),
            visit("visit:visit:v2", "2025-03-01", "Reason for the visit: pain in the right knee")]
    assert "side_conflict" in cats(view(recs))


def test_same_side_is_not_a_conflict():
    recs = [R("imaging:study:s1", "imaging", "Imaging study", "Knee x-ray", "2025-01-01",
              "Imaging study: x-ray of the left knee"),
            visit("visit:visit:v2", "2025-03-01", "Reason for the visit: pain in the left knee")]
    assert "side_conflict" not in cats(view(recs))


def test_family_side_mention_is_skipped():
    recs = [R("imaging:study:s1", "imaging", "Imaging study", "Knee x-ray", "2025-01-01",
              "Imaging study: x-ray of the left knee"),
            visit("visit:visit:v2", "2025-03-01", "Reason for the visit: my mother has pain in the right knee")]
    assert "side_conflict" not in cats(view(recs))


# --------------------------------------------------------------------- labs
def test_same_test_with_different_units_is_a_conflict():
    recs = [lab("labs:report:r1", "2025-01-01", [("Glucose", "104", "mg/dL", "Glucose: 104 mg/dL")]),
            lab("labs:report:r2", "2025-02-01", [("Glucose", "5.8", "mmol/L", "Glucose: 5.8 mmol/L")])]
    assert "unit_conflict" in cats(view(recs))


def test_same_units_different_days_is_not_a_conflict():
    recs = [lab("labs:report:r1", "2025-01-01", [("Glucose", "104", "mg/dL", "Glucose: 104 mg/dL")]),
            lab("labs:report:r2", "2025-02-01", [("Glucose", "98", "mg/dL", "Glucose: 98 mg/dL")])]
    result = view(recs)
    assert "unit_conflict" not in cats(result)
    assert "value_conflict" not in cats(result)


def test_same_test_same_day_different_values_is_a_conflict():
    recs = [lab("labs:report:r1", "2025-01-01", [("Glucose", "104", "mg/dL", "Glucose: 104 mg/dL")]),
            lab("labs:report:r2", "2025-01-01", [("Glucose", "310", "mg/dL", "Glucose: 310 mg/dL")])]
    assert "value_conflict" in cats(view(recs))


# --------------------------------------------------- absence vs contradiction
def test_absence_statement_beside_listed_allergies_is_qualified():
    recs = [allergy("records:item:a1", "Penicillin", "2024-03-01", "hives"),
            visit("visit:visit:v3", "2025-05-05", "Summary: no known drug allergies")]
    result = view(recs)
    assert "absence_allergy" in cats(result)
    c = first(result, "absence_allergy")
    assert "absence_statement" in c["qualifiers"]


def test_absence_statement_without_allergy_records_is_nothing():
    recs = [visit("visit:visit:v3", "2025-05-05", "Summary: no known drug allergies")]
    assert "absence_allergy" not in cats(view(recs))


# ------------------------------------------------------- decisions and guards
def test_clarify_saves_only_the_patient_annotation_and_reopens():
    recs = ALLERGY_PAIR
    before = [(r.ref, r.date, r.text) for r in recs]
    space = {}
    c = first(view(recs, space), "allergy_conflict")
    hashes = [s["hash"] for s in c["sources"]]
    reconcile.handle(None, {"op": "clarify", "conflict_id": c["id"], "hashes": hashes,
                            "note": "The epipen entry is the current one."}, recs, space)
    assert space["decisions"][c["id"]]["state"] == "clarified"
    after = view(recs, space)
    assert first(after, "allergy_conflict")["status"] == "clarified"
    reconcile.handle(None, {"op": "reopen", "conflict_id": c["id"], "hashes": hashes}, recs, space)
    assert first(view(recs, space), "allergy_conflict")["status"] == "reopened"
    assert [(r.ref, r.date, r.text) for r in recs] == before, "original records never rewritten"


def test_adjudicate_requires_an_explicit_patient_decision():
    space = {}
    c = first(view(ALLERGY_PAIR, space), "allergy_conflict")
    hashes = [s["hash"] for s in c["sources"]]
    with pytest.raises(BadRequest):
        reconcile.handle(None, {"op": "adjudicate", "conflict_id": c["id"], "hashes": hashes}, ALLERGY_PAIR, space)
    reconcile.handle(None, {"op": "adjudicate", "conflict_id": c["id"], "hashes": hashes,
                            "decision": "a", "note": ""}, ALLERGY_PAIR, space)
    assert space["decisions"][c["id"]]["state"] == "adjudicated"
    assert space["decisions"][c["id"]]["decision"] == "a"


def test_stale_source_hashes_are_refused():
    space = {}
    c = first(view(ALLERGY_PAIR, space), "allergy_conflict")
    with pytest.raises(BadRequest):
        reconcile.handle(None, {"op": "adjudicate", "conflict_id": c["id"],
                                "hashes": ["0" * 16, "1" * 16], "decision": "a"}, ALLERGY_PAIR, space)
    with pytest.raises(BadRequest):
        reconcile.handle(None, {"op": "reopen", "conflict_id": c["id"], "hashes": ["0" * 16]}, ALLERGY_PAIR, space)


def test_unknown_conflict_is_not_found():
    space = {}
    c = first(view(ALLERGY_PAIR, space), "allergy_conflict")
    hashes = [s["hash"] for s in c["sources"]]
    with pytest.raises(NotFoundE):
        reconcile.handle(None, {"op": "reopen", "conflict_id": "f" * 16, "hashes": hashes}, ALLERGY_PAIR, space)


def test_question_is_drafted_and_persists_nothing():
    space = {}
    c = first(view(ALLERGY_PAIR, space), "allergy_conflict")
    hashes = [s["hash"] for s in c["sources"]]
    result = reconcile.handle(None, {"op": "question", "conflict_id": c["id"], "hashes": hashes}, ALLERGY_PAIR, space)
    assert result["question"] and len(result["question"]) <= reconcile.QUESTION_MAX
    assert space == {}


def test_bad_input_is_refused():
    with pytest.raises(BadRequest):
        reconcile.handle(None, {}, [], {})
    with pytest.raises(BadRequest):
        reconcile.handle(None, {"op": "view"}, "not-a-list", {})
    with pytest.raises(BadRequest):
        reconcile.handle(None, {"op": "self_destruct"}, ALLERGY_PAIR, {})
    with pytest.raises(BadRequest):
        reconcile.handle(None, {"op": "view"}, [object()], {})


def test_conflicts_are_bounded():
    recs = [allergy(f"records:item:a{i}", "Penicillin", f"2024-0{(i % 9) + 1}-01",
                    "hives" if i % 2 else "rash, itching") for i in range(60)]
    result = view(recs)
    assert len(result["conflicts"]) <= reconcile.MAX_CONFLICTS


def test_temporality_qualifier_when_one_side_is_undated():
    recs = [allergy("records:item:a1", "Penicillin", "2024-03-01", "hives"),
            R("records:item:a3", "records", "Allergy", "Penicillin", "",
              "Allergy: Penicillin\nStatus: active\nDetail: anaphylaxis")]
    c = first(view(recs), "allergy_conflict")
    assert "temporality_unknown" in c["qualifiers"]