"""Gap rules on synthetic records (no database, no clock). Every name, place
and date here is invented."""
from __future__ import annotations

from balm.lanes.advocacy import gaps

TODAY = "2026-11-10"
CLINIC = "Example Valley Clinic"


def visit(vid="v1", when="2026-03-03", **kw):
    v = {"id": vid, "visit_date": when, "facility": CLINIC, "provider": "Dr. Sample Rivera",
         "provider_contact_id": None, "reason": "", "summary": "", "n_attachments": 0,
         "followups": []}
    v.update(kw)
    return v


def study(sid="s1", when="2026-03-03", **kw):
    s = {"id": sid, "study_date": when, "desc": "", "modalities": ["CT"], "body_part": "CHEST",
         "has_report": False}
    s.update(kw)
    return s


def find(snapshot, today=TODAY):
    return gaps.find_gaps(snapshot, today)


def kinds(found):
    return sorted(g["kind"] for g in found)


def only(found, kind):
    hits = [g for g in found if g["kind"] == kind]
    assert len(hits) == 1, [g["kind"] for g in found]
    return hits[0]


# ------------------------------------------------------------ visit notes
def test_a_past_visit_with_no_file_is_a_missing_visit_note():
    g = only(find({"visits": [visit()]}), "visit_note")
    assert g["holder"] == CLINIC and g["date"] == "2026-03-03"
    assert g["what"] == "Visit note and after-visit summary"
    assert g["line"] == ("The visit note and after-visit summary for my visit on "
                         "March 3, 2026 with Dr. Sample Rivera.")
    assert g["source"] == {"card": "visit", "id": "v1"} and g["origin"] == "auto"
    assert g["why"]


def test_an_entry_the_person_logged_themself_has_no_visit_note_to_request():
    # a symptom written into Visits: a day and what happened, nobody seen
    entry = visit(facility="", provider="", reason="Headache and blurred vision since the morning")
    assert gaps.self_logged(entry, {}) is True
    assert find({"visits": [entry]}) == [], "there is no clinic note to ask anyone for"
    # the same entry beside a real visit: only the real visit is missing its note
    found = find({"visits": [entry, visit("v2", "2026-03-10")]})
    assert [(g["kind"], g["source"]["id"]) for g in found] == [("visit_note", "v2")]
    # naming a place, a clinician or a care-team person makes it a visit again
    people = [{"id": "p1", "name": "Dr. Ada Example", "org": "Northside Example Group"}]
    for named in (visit(provider=""), visit(facility=""),
                  visit(facility="", provider="", provider_contact_id="p1")):
        assert gaps.self_logged(named, {p["id"]: p for p in people}) is False
        assert kinds(find({"visits": [named], "people": people})) == ["visit_note"]
    # what the entry itself mentions is still looked for: only the visit note is dropped
    drawn = visit(facility="", provider="", reason="Felt faint after the blood draw")
    assert kinds(find({"visits": [drawn]})) == ["lab_results"]


def test_a_visit_with_a_file_or_in_the_future_is_not_a_gap():
    assert find({"visits": [visit(n_attachments=1)]}) == []
    assert find({"visits": [visit(when="2026-11-11")]}) == []
    assert kinds(find({"visits": [visit(when=TODAY)]})) == ["visit_note"], "today has happened"
    assert find({"visits": [visit(when="not-a-date")]}) == []


def test_the_holder_is_the_clinic_then_the_care_team_entry_then_the_person_seen():
    people = [{"id": "p1", "name": "Dr. Ada Example", "role": "physician", "org": "Northside Example Group"},
              {"id": "p2", "name": "Dr. Solo Example", "role": "physician", "org": ""}]
    by = {p["id"]: p for p in people}
    assert gaps.visit_holder(visit(), by) == CLINIC
    assert gaps.visit_holder(visit(facility="", provider_contact_id="p1"), by) == "Northside Example Group"
    assert gaps.visit_holder(visit(facility="", provider_contact_id="p2"), by) == "Dr. Solo Example"
    assert gaps.visit_holder(visit(facility="", provider_contact_id="gone"), by) == "Dr. Sample Rivera"
    assert gaps.visit_holder(visit(facility="", provider=""), by) == ""
    g = only(find({"visits": [visit(facility="", provider_contact_id="p1")], "people": people}), "visit_note")
    assert g["holder"] == "Northside Example Group"


# -------------------------------------------------------- imaging reports
def test_a_study_with_no_radiologist_report_is_a_gap_held_by_the_same_day_clinic():
    snap = {"studies": [study()], "visits": [visit(n_attachments=1)]}
    g = only(find(snap), "imaging_report")
    assert g["holder"] == CLINIC and g["date"] == "2026-03-03"
    assert g["what"] == "Radiologist's report: CT scan (chest)"
    assert "March 3, 2026" in g["line"] and g["source"] == {"card": "imaging", "id": "s1"}


def test_a_study_with_a_report_is_not_a_gap_and_a_far_visit_names_no_holder():
    assert find({"studies": [study(has_report=True)]}) == []
    g = only(find({"studies": [study(desc="Synthetic knee study")],
                   "visits": [visit(when="2026-03-09", n_attachments=1)]}), "imaging_report")
    assert g["holder"] == "" and g["holder_key"] == ""
    assert g["what"] == "Radiologist's report: Synthetic knee study"
    undated = only(find({"studies": [study(when="")]}), "imaging_report")
    assert undated["date"] == "" and "on " not in undated["line"].split("(")[-1]


def test_a_document_linked_to_the_study_as_its_report_answers_the_gap():
    def doc(*links):
        return {"id": "d1", "label": "Synthetic report", "filename": "report.pdf", "links": list(links)}

    linked = {"card": "imaging", "id": "s1", "kind": "imaging_report"}
    assert find({"studies": [study()], "documents": [doc(linked)]}) == []
    # only that study is answered, and only by a link that names it as its report
    other = find({"studies": [study(), study(sid="s2")], "documents": [doc(linked)]})
    assert only(other, "imaging_report")["source"] == {"card": "imaging", "id": "s2"}
    for wrong in ({"card": "imaging", "id": "s9", "kind": "imaging_report"},
                  {"card": "imaging", "id": "s1", "kind": "visit"},
                  {"card": "labs", "id": "s1", "kind": "imaging_report"},
                  {"card": "imaging", "id": "", "kind": "imaging_report"},
                  "s1"):
        assert kinds(find({"studies": [study()], "documents": [doc(wrong)]})) == ["imaging_report"], wrong
    # a document with no links, or with none recorded at all, changes nothing
    bare = {"id": "d2", "label": "Synthetic letter", "filename": "letter.txt"}
    assert kinds(find({"studies": [study()], "documents": [doc(), bare]})) == ["imaging_report"]


# ------------------------------------------------------------ lab results
def test_a_lab_draw_mentioned_with_no_results_nearby_is_a_gap():
    v = visit(n_attachments=1, summary="Blood draw today for the yearly panel.")
    g = only(find({"visits": [v]}), "lab_results")
    assert g["holder"] == CLINIC and '"blood draw"' in g["why"]
    for near in ("2026-03-03", "2026-03-17", "2026-02-17"):
        assert find({"visits": [v], "lab_reports": [{"id": "r", "date": near}]}) == [], near
    for far in ("2026-03-18", "2026-02-16", ""):
        assert kinds(find({"visits": [v], "lab_reports": [{"id": "r", "date": far}]})) == ["lab_results"], far


def test_lab_words_are_read_from_the_reason_the_summary_and_the_follow_ups():
    for text in ("Labs ordered", "bloodwork", "they drew blood", "lab work next week", "urinalysis"):
        for place in ("reason", "summary"):
            assert "lab_results" in kinds(find({"visits": [visit(**{place: text})]})), (text, place)
    assert "lab_results" in kinds(find({"visits": [visit(followups=["Blood test in two weeks"])]}))
    assert "lab_results" not in kinds(find({"visits": [visit(summary="Talked about the laboratory tour.")]}))


# --------------------------------------------------------------- referrals
def test_a_referral_with_nothing_behind_it_is_a_gap():
    v = visit(summary="Referred to a heart specialist.")
    assert "referral" in kinds(find({"visits": [v]}))
    # a file on the visit proves nothing about the referral: it may be any paper
    assert "referral" in kinds(find({"visits": [visit(summary="Referral given.", n_attachments=1)]}))
    # a later visit whose clinic names the referred-to target is something behind it
    later = visit("v2", "2026-05-01", facility="Example Heart Center")
    assert "referral" not in kinds(find({"visits": [v, later]}))
    # ... and so is a later visit at another clinic whose reason names the target
    elsewhere = visit("v5", "2026-05-01", facility="Northside Health",
                      reason="Heart specialist visit.")
    assert "referral" not in kinds(find({"visits": [v, elsewhere]}))
    # ... and so is a later visit at a clinic the visit's own follow-ups name
    v6 = visit(summary="Referred to a heart specialist.",
               followups=["See Example Cardiology Group on April 2."])
    seen = visit("v7", "2026-05-01", facility="Example Cardiology Group")
    assert "referral" not in kinds(find({"visits": [v6, seen]}))
    # an unrelated later visit elsewhere never closes a referral
    unrelated = visit("v3", "2026-05-01", facility="Northside Dental Office",
                      summary="Routine cleaning.")
    assert "referral" in kinds(find({"visits": [v, unrelated]}))
    same_place = visit("v8", "2026-05-01")
    assert "referral" in kinds(find({"visits": [v, same_place]}))
    too_late = visit("v4", "2027-06-01", facility="Example Heart Center")
    assert "referral" in kinds(find({"visits": [v, too_late]}, today="2027-07-01"))


def _referral_ids(found):
    return {g["source"]["id"] for g in found if g["kind"] == "referral"}


def test_generic_referral_vocabulary_alone_does_not_answer_a_referral():
    # a later visit that only talks about specialists/referrals in general
    v = visit(summary="Referred to a heart specialist.")
    generic = visit("v2", "2026-05-01", facility="Northside Clinic",
                    summary="Talked about needing a specialist and getting a referral.")
    assert "v1" in _referral_ids(find({"visits": [v, generic]})), \
        "the word 'specialist' alone ties nothing to the heart referral"


def test_a_shared_generic_symptom_outside_the_referral_line_does_not_answer_it():
    # the referral names a heart specialist; the shared words are the symptom
    v = visit(reason="Chest pain and palpitations.", summary="Referred to a heart specialist.")
    later = visit("v2", "2026-05-01", facility="Northside Urgent Care",
                  reason="Came in for chest pain.")
    assert "v1" in _referral_ids(find({"visits": [v, later]})), \
        "the same generic symptom at some other clinic is not the specialist visit"


def test_a_target_word_stem_tie_still_answers_the_referral():
    # cardiologist <-> cardiology is one target, not two unrelated words
    v = visit(summary="Referred to a cardiologist.")
    later = visit("v2", "2026-05-01", facility="Example Cardiology Center")
    assert "v1" not in _referral_ids(find({"visits": [v, later]}))


# -------------------------------------------------------------- procedures
def test_a_scan_mentioned_with_no_matching_study_is_a_gap():
    v = visit(n_attachments=1, summary="They did an ultrasound of the abdomen.")
    g = only(find({"visits": [v]}), "procedure")
    assert g["what"] == "Ultrasound: the pictures and the report" and '"ultrasound"' in g["why"]
    assert find({"visits": [v], "studies": [study(when="2026-03-20", modalities=["US"], has_report=True)]}) == []
    wrong = find({"visits": [v], "studies": [study(modalities=["CT"], has_report=True)]})
    assert kinds(wrong) == ["procedure"], "a CT does not answer an ultrasound"
    late = find({"visits": [v], "studies": [study(when="2026-05-01", modalities=["US"], has_report=True)]})
    assert kinds(late) == ["procedure"], "a scan two months later is another scan"


def test_scan_words_map_to_their_own_kind_of_study():
    cases = {"CT scan of the chest": "CT", "had a CAT scan": "CT", "MRI of the knee": "MR",
             "chest x-ray": "CR", "mammogram": "MG", "PET scan": "PT", "echocardiogram": "US"}
    for text, modality in cases.items():
        v = visit(n_attachments=1, summary=text)
        assert kinds(find({"visits": [v]})) == ["procedure"], text
        assert find({"visits": [v], "studies": [study(modalities=[modality], has_report=True)]}) == [], text
    assert find({"visits": [visit(n_attachments=1, summary="We talked about diet and exercise.")]}) == []


def test_a_procedure_mentioned_needs_a_report_on_the_visit_or_in_records():
    v = visit(summary="Biopsy taken from the left arm.")
    assert "procedure" in kinds(find({"visits": [v]}))
    g = [x for x in find({"visits": [v]}) if x["kind"] == "procedure"][0]
    assert g["what"] == "Biopsy: the pathology report"
    assert "procedure" not in kinds(find({"visits": [visit(summary="Biopsy taken.", n_attachments=2)]}))
    doc = {"id": "d1", "label": "Pathology report", "filename": "scan-0001.pdf"}
    assert "procedure" not in kinds(find({"visits": [v], "documents": [doc]}))
    item = {"id": "i1", "kind": "procedure", "display": "Skin biopsy", "effective_dt": "2026-03-03",
            "document_id": "d9", "status": "completed"}
    assert "procedure" not in kinds(find({"visits": [v], "items": [item]}))
    for text, what in (("colonoscopy next month", "Colonoscopy report"),
                       ("surgery went well", "Operative report (the surgeon's report of the operation)"),
                       ("EKG was normal", "EKG: the tracing and the report")):
        found = [x for x in find({"visits": [visit(summary=text)]}) if x["kind"] == "procedure"]
        assert [x["what"] for x in found] == [what], text


def test_two_procedures_at_one_visit_are_two_gaps_with_different_keys():
    found = [g for g in find({"visits": [visit(summary="Biopsy and an ultrasound.")]})
             if g["kind"] == "procedure"]
    assert len(found) == 2 and len({g["key"] for g in found}) == 2


# ------------------------------------------------------- records + medicines
def test_a_procedure_on_the_records_list_with_no_document_is_a_gap():
    item = {"id": "i1", "kind": "procedure", "display": "Synthetic knee arthroscopy",
            "effective_dt": "2026-03-03T09:00:00Z", "document_id": None, "status": "completed"}
    g = only(find({"items": [item], "visits": [visit(n_attachments=1)]}), "record_document")
    assert g["what"] == "Report for: Synthetic knee arthroscopy" and g["holder"] == CLINIC
    assert g["date"] == "2026-03-03"
    assert find({"items": [{**item, "document_id": "d1"}]}) == []
    assert find({"items": [{**item, "status": "not-done"}]}) == []
    assert find({"items": [{**item, "kind": "problem"}]}) == []
    assert find({"items": [{**item, "effective_dt": "2027-01-01"}]}) == [], "not done yet"


def test_a_medicine_with_a_prescriber_and_no_visit_with_them_is_a_gap():
    people = [{"id": "p1", "name": "Dr. Ada Example", "role": "physician", "org": "Northside Example Group"}]
    meds = [{"id": "m1", "name": "Examplitol", "prescriber_id": "p1", "start_day": "2026-02-01"},
            {"id": "m2", "name": "Samplazine", "prescriber_id": "p1", "start_day": "2026-02-02"}]
    g = only(find({"meds": meds, "people": people}), "prescriber_notes")
    assert g["holder"] == "Northside Example Group" and g["what"] == "Visit notes from Dr. Ada Example"
    assert "Examplitol" in g["line"] and "February 1, 2026" in g["line"]
    seen = visit(n_attachments=1, provider_contact_id="p1")
    assert find({"meds": meds, "people": people, "visits": [seen]}) == []
    assert find({"meds": [{**meds[0], "prescriber_id": ""}], "people": people}) == []
    assert find({"meds": [{**meds[0], "prescriber_id": "unknown"}], "people": people}) == []


# ------------------------------------------------------------- the report
def test_keys_are_stable_and_carry_no_clinical_words():
    snap = {"visits": [visit(summary="Biopsy. Blood draw. Referred to a specialist.")]}
    a, b = find(snap), find(snap)
    assert [g["key"] for g in a] == [g["key"] for g in b]
    assert len({g["key"] for g in a}) == len(a) == 4
    for g in a:
        kind, digest = g["key"].split(":")
        assert kind == g["kind"] and kind in gaps.KINDS
        assert len(digest) == 24 and all(c in "0123456789abcdef" for c in digest)
        assert "biopsy" not in g["key"] and "v1" not in g["key"]


def test_newest_first_and_grouped_by_holder_with_unnamed_holders_last():
    # the unnamed holder is a scan with no visit near it (an entry in Visits that names
    # nobody is the person's own and asks for no visit note)
    snap = {"visits": [visit("a", "2026-01-05"), visit("b", "2026-06-01", facility="example  valley clinic."),
                       visit("c", "2026-04-01", facility="Other Example Hospital"),
                       visit("d", "2026-02-02", facility="", provider="")],
            "studies": [study("s9", "2026-02-01")]}
    found = find(snap)
    assert [g["date"] for g in found] == ["2026-06-01", "2026-04-01", "2026-02-01", "2026-01-05"]
    groups = gaps.by_holder(found)
    assert [(g["holder_key"], len(g["gaps"])) for g in groups] == [
        ("example valley clinic", 2), ("other example hospital", 1), ("", 1)]
    assert groups[-1]["holder"] == ""


def test_nothing_in_nothing_out_and_the_report_is_capped():
    assert find({}) == [] and find(None) == []
    many = {"visits": [visit(f"v{i}", "2026-03-03") for i in range(gaps.MAX_GAPS + 25)]}
    assert len(find(many)) == gaps.MAX_GAPS


def test_missing_never_means_not_done():
    assert "never means a test was not done" in gaps.NOTE
    assert gaps.long_date("2026-03-04") == "March 4, 2026" and gaps.long_date("nope") == ""
