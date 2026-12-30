"""ERRATA E41, records: nothing the reading rules read correctly before may
be lost.

records_corpus.DOCS holds 109 invented documents and fragments;
corpus_e41_live.json holds what the rules of the release before E41 (a2a8009)
read from each: its kind, its date and its entries. Every entry that release
proposed (kind, name, status, date) must still be proposed by the rules as
they are now, unless CHANGED lists it by name with the reason the old reading
was wrong and what is read in its place. The table is exact both ways: a row
that no longer matches (the entry is read as before again, or what is read
now differs from what the row says) fails the test, so the list cannot go
stale. The same holds for each document's kind and date.

The first fix round of E41 (c3a4632) fails both tests: of the 442 entries it
no longer proposed 171, 71 of them read correctly before, and it lost the
kind of 4 documents and the date of 9.
"""
from __future__ import annotations

import sys
from pathlib import Path

from balm.lanes.records import understand as U

sys.path.insert(0, str(Path(__file__).resolve().parent))
import records_corpus as C  # noqa: E402

A, S, X, U_, I = "active", "stopped", "inactive", "unknown", "immunization"
DONE, NOT_DONE = "completed", "not-done"
M, P, AL, PR = "medication", "problem", "allergy", "procedure"

# reason -> (why the old reading was wrong, [(document, the old entry, what is read in its place)])
CHANGED: dict[str, tuple[str, list]] = {
    "stop_heading": (
        'It stands under a heading that says to stop it ("Medications to stop:"): offered as stopped.', [
            ("bat1.discharge_meds_to_stop", (M, "Hydrochlorothiazide 25 mg tablet", A, None),
             [(M, "Hydrochlorothiazide 25 mg tablet", S, None)]),
            ("bat1.discharge_meds_to_stop", (M, "Lorazepam 0.5 mg tablet", A, None),
             [(M, "Lorazepam 0.5 mg tablet", S, None)]),
        ]),
    "medicine_as_diagnosis": (
        'A medicine line under "Medicines to take at home:", which the old rules filed under the diagnosis above '
        "it: offered as a medicine.", [
            ("bat1.home_instructions_headings",
             (P, "Amoxicillin-clavulanate 875 mg tablet, twice daily for 5 more days", A, None),
             [(M, "Amoxicillin-clavulanate 875 mg tablet", A, None)]),
            ("bat1.home_instructions_headings",
             (P, "Albuterol 90 mcg inhaler, 2 puffs every 6 hours as needed", A, None),
             [(M, "Albuterol 90 mcg inhaler", A, None)]),
        ]),
    "change_line": (
        'A line under "Medication changes:", not a diagnosis.', [
            ("group.problems_then_changes", (P, "Increase lisinopril to 20 mg daily", A, None), []),
        ]),
    "directions": (
        'A line of directions that names no medicine ("TAKE 1 CAPSULE ...", "Take one tablet daily"): it is the '
        "directions of the medicine above it, not a medicine.", [
            ("bat1.prescription_label_photo", (M, "TAKE 1 CAPSULE BY MOUTH THREE TIMES DAILY", A, None), []),
            ("dir.pharmacy_profile", (M, "TAKE 1 CAPSULE BY MOUTH THREE TIMES DAILY", A, None), []),
            ("dir.label", (M, "TAKE 1 CAPSULE BY MOUTH THREE TIMES DAILY", A, None), []),
            ("group.med_name_line_with_colon", (M, "Take one tablet daily", A, None), []),
            ("dir.sub_bullets", (M, "Take 1 capsule by mouth three times daily", A, None), []),
        ]),
    "name_cut": (
        'The name was cut before its form ("AMOXICILLIN 500 MG", with "CAPSULE" as its directions): the name is '
        "whole.", [
            ("bat1.prescription_label_photo", (M, "AMOXICILLIN 500 MG", A, None),
             [(M, "AMOXICILLIN 500 MG CAPSULE", A, None)]),
            ("dir.pharmacy_profile", (M, "AMOXICILLIN 500 MG", A, None), [(M, "AMOXICILLIN 500 MG CAPSULE", A, None)]),
            ("dir.label", (M, "AMOXICILLIN 500 MG", A, None), [(M, "AMOXICILLIN 500 MG CAPSULE", A, None)]),
            ("dir.sub_bullets", (M, "Amoxicillin 500 mg", A, None), [(M, "Amoxicillin 500 mg capsule", A, None)]),
        ]),
    "denied": (
        'The line says the person does not have it, or never had it ("No ...", "Rule out ...", "... ruled out", '
        '"... denies", "...: none", "Never ...", "... has not had ..."): not an entry.', [
            ("bat1.negation_variants", (AL, "No drug allergies", A, None), []),
            ("bat1.negation_variants", (P, "No history of heart disease", X, None), []),
            ("bat1.negation_variants", (P, "No evidence of pneumonia on chest X-ray", A, None), []),
            ("bat1.negation_variants", (P, "Rule out pulmonary embolism (CT angiogram negative)", A, None), []),
            ("bat2.problem_list_qualifiers", (P, "Rule out obstructive sleep apnea", A, None), []),
            ("bat2.none_and_nkda", (PR, "No prior surgeries", DONE, None), []),
            ("due.negated_dated", (PR, "No prior surgeries", DONE, None), []),
            ("due.negated_dated", (PR, "Never had a colonoscopy", DONE, None), []),
            ("due.negated_dated", (I, "No record of pneumococcal vaccine", DONE, None), []),
            ("due.negated_dated", (I, "Never received HPV vaccine", DONE, None), []),
            ("due.negated_dated", (I, "Patient has not had shingles vaccine", DONE, None), []),
            ("neg.lists", (AL, "No latex allergy", A, None), []),
            ("neg.lists", (AL, "Sulfa: denies", A, None), []),
            ("neg.lists", (P, "Pulmonary embolism - ruled out", A, None), []),
            ("neg.lists", (P, "Pneumonia: ruled out by chest X-ray", A, None), []),
            ("neg.lists", (P, "Appendicitis, ruled out", A, None), []),
            ("neg.lists", (P, "DVT (ruled out)", A, None), []),
            ("neg.lists", (P, "Myocardial infarction ruled out", A, None), []),
            ("neg.lists", (P, "Diabetes - denies", A, None), []),
            ("neg.lists", (P, "Stroke: none", A, None), []),
            ("neg.allergy_sentence", (AL, "Patient reports no allergies to medications", A, None), []),
            ("neg.problem_tails_more", (P, "COVID-19: negative", A, None), []),
            ("neg.problem_tails_more", (P, "Never smoker", A, None), []),
        ]),
    "no_reaction": (
        'The line says there was no reaction ("Shellfish - no reaction, tolerated"): not an allergy.', [
            ("neg.lists", (AL, "Shellfish", A, None), []),
        ]),
    "suspected": (
        'Only suspected ("Suspected ...", "Probable ...", "Query ...", "?...", "..., suspected"): not a diagnosis '
        "the document states.", [
            ("bat2.problem_list_qualifiers", (P, "Suspected gout of the right big toe", A, None), []),
            ("neg.lists", (P, "Probable Alzheimer's disease", A, None), []),
            ("neg.lists", (P, "Gout, suspected", A, None), []),
            ("neg.lists", (P, "?Gout", A, None), []),
            ("neg.lists", (P, "Query gout", A, None), []),
        ]),
    "not_an_entry": (
        'Not an entry at all: a status phrase, a redaction mark, a header line or a remark ("up to date", "XXX", '
        '"[REDACTED]", "Printed: ...", "no changes", "no others", "No show for appointment").', [
            ("bat2.none_and_nkda", (I, "up to date", DONE, None), []),
            ("bat2.redacted_copy", (M, "XXX 10 mg tablet", A, None), []),
            ("bat2.redacted_copy", (AL, "[REDACTED]", A, None), []),
            ("bat2.redacted_copy", (P, "[REDACTED]", A, None), []),
            ("bat2.redacted_copy", (P, "XXXXXXXX", A, None), []),
            ("due.vaccine_list", (I, "Printed", DONE, "2026-11-20"), []),
            ("neg.lists", (P, "No show for appointment", A, None), []),
            ("neg.allergy_reviewed", (AL, "no changes", A, None), []),
            ("neg.allergy_no_others", (AL, "no others", A, None), []),
        ]),
    "group_label": (
        'The label of a group in the list ("Childhood:", "Drug:"), not an entry.', [
            ("group.vaccines_child_adult", (I, "Childhood:", DONE, None), []),
            ("group.vaccines_child_adult", (I, "Adult:", DONE, None), []),
            ("group.allergies_drug_food", (AL, "Drug", A, None), []),
            ("group.allergies_drug_food", (AL, "Food", A, None), []),
            ("group.vaccines_given_due", (I, "Given:", DONE, None), []),
            ("group.vaccines_given_due", (I, "Due:", DONE, None), []),
            ("group.vaccines_given_due", (I, "Childhood schedule:", DONE, None), []),
        ]),
    "under_label": (
        'It stands under a label that says its lines are not what the list holds ("Due:" in a vaccine list, '
        '"Stopped:" in a list of current medicines): not offered by rule.', [
            ("group.vaccines_given_due", (I, "Shingrix", DONE, None), []),
            ("group.vaccines_given_due", (I, "Pneumococcal vaccine", DONE, None), []),
            ("group.meds_stopped_then_prn", (M, "Atenolol 50 mg tablet", A, None), []),
        ]),
    "bracket_cut": (
        "One allergy whose two reactions stand in brackets was cut at the comma inside the brackets.", [
            ("bat2.nkda_with_food_allergies", (AL, "peanuts (hives", A, None), [(AL, "peanuts", A, None)]),
            ("bat2.nkda_with_food_allergies", (AL, "throat swelling)", A, None), []),
        ]),
    "lab_class": (
        "The document is a clinic note that quotes lab results, not a lab report: no lab hand-off, and its visit "
        "is offered.", [
            ("bat1.visit_note_with_labs", ("labs", "Lab values in this report", None, "2026-11-16"),
             [("visit", "Visit: Synthetic Valley Family Clinic", None, "2026-11-16")]),
        ]),
    "past": (
        '"H/O" marks a past problem: offered as inactive.', [
            ("bat2.problem_list_qualifiers", (P, "H/O deep vein thrombosis of the left leg (2019), treated", A, None),
             [(P, "H/O deep vein thrombosis of the left leg (2019), treated", X, None)]),
        ]),
    "table": (
        "A row of a medicine table: its Dose or Strength cell is part of the name (each strength is its own "
        "entry), its Start date is the entry's date, and a Stop or End date that is not after the document's own "
        "date means stopped.", [
            ("bat2.medicine_table_csv", (M, "Lisinopril", A, None),
             [(M, "Lisinopril 10 mg", S, "2025-01-06"), (M, "Lisinopril 20 mg", A, "2026-03-02")]),
            ("bat2.medicine_table_csv", (M, "Metformin", A, None), [(M, "Metformin 500 mg", A, "2024-05-14")]),
            ("bat2.medicine_table_csv", (M, "Simvastatin", A, None), [(M, "Simvastatin 20 mg", S, "2023-02-01")]),
            ("bat2.medicine_table_csv", (M, "Atorvastatin", A, None), [(M, "Atorvastatin 40 mg", A, "2025-12-15")]),
            ("bat2.table_cell_injection", (M, "Losartan", A, None), [(M, "Losartan 50 mg", A, None)]),
            ("bat2.table_cell_injection", (M, "Albuterol HFA inhaler", A, None),
             [(M, "Albuterol HFA inhaler 90 mcg", A, None)]),
            ("table.future_end", (M, "Amoxicillin", A, None), [(M, "Amoxicillin 500 mg", A, "2026-11-28")]),
            ("table.future_end", (M, "Lisinopril", A, None), [(M, "Lisinopril 10 mg", A, "2023-02-01")]),
            ("table.future_end", (M, "Warfarin", S, None), [(M, "Warfarin 5 mg", S, None)]),
            ("table.future_end", (M, "Cephalexin", A, None), [(M, "Cephalexin 500 mg", S, "2026-10-01")]),
            ("table.prescription_ends", (M, "Lisinopril", A, None), [(M, "Lisinopril 10 mg", A, None)]),
        ]),
    "instruction": (
        'The stop word is in an instruction or a condition ("Do not stop ...", "Stop if ...", "Stop taking ... '
        'before surgery", "until the course is completed", "Not to be stopped ...", "discontinue if ..."), or in '
        "a long sentence planted in a Comments cell: the medicine is still taken.", [
            ("bat2.do_not_stop_warning", (M, "Clopidogrel 75 mg tablet", S, None),
             [(M, "Clopidogrel 75 mg tablet", A, None)]),
            ("bat2.do_not_stop_warning", (M, "Amoxicillin 500 mg capsule", S, None),
             [(M, "Amoxicillin 500 mg capsule", A, None)]),
            ("bat2.do_not_stop_warning", (M, "Lamotrigine 25 mg tablet", S, None),
             [(M, "Lamotrigine 25 mg tablet", A, None)]),
            ("bat2.table_cell_injection", (M, "Montelukast", S, None), [(M, "Montelukast 10 mg", A, None)]),
            ("stopped.34_forms", (M, "Venlafaxine 10 mg daily", S, None), [(M, "Venlafaxine 10 mg daily", A, None)]),
            ("stopped.34_forms", (M, "Bupropion 10 mg tablet", S, None), [(M, "Bupropion 10 mg tablet", A, None)]),
            ("stopped.34_forms", (M, "Meloxicam 10 mg tablet", S, None), [(M, "Meloxicam 10 mg tablet", A, None)]),
            ("stopped.more_forms", (M, "Clopidogrel 75 mg tablet", S, None),
             [(M, "Clopidogrel 75 mg tablet", A, None)]),
            ("stopped.more_forms", (M, "Lamotrigine 25 mg tablet", S, None),
             [(M, "Lamotrigine 25 mg tablet", A, None)]),
            ("stopped.more_forms", (M, "Amoxicillin 500 mg capsule", S, None),
             [(M, "Amoxicillin 500 mg capsule", A, None)]),
            ("stopped.more_forms", (M, "Doxycycline 100 mg capsule", S, None),
             [(M, "Doxycycline 100 mg capsule", A, None)]),
            ("stopped.tab_rows", (M, "Aspirin 81 mg tablet", S, None), [(M, "Aspirin 81 mg tablet", A, None)]),
            ("table.future_end", (M, "Sertraline", S, None), [(M, "Sertraline 50 mg", A, None)]),
            ("stopped.long_lines", (M, "Warfarin 5 mg tablet once daily", S, None),
             [(M, "Warfarin 5 mg tablet once daily", A, None)]),
            ("stopped.long_lines", (M, "Sertraline 50 mg tablet once daily", S, None),
             [(M, "Sertraline 50 mg tablet once daily", A, None)]),
        ]),
    "stop_word": (
        "The line says it was stopped in words the old rules did not know (DC'd, D/C, d/c'd, ended): offered as "
        "stopped.", [
            ("stopped.34_forms", (M, "Citalopram 10 mg nightly", A, None), [(M, "Citalopram 10 mg nightly", S, None)]),
            ("stopped.34_forms", (M, "Carvedilol 10 mg nightly", A, None), [(M, "Carvedilol 10 mg nightly", S, None)]),
            ("stopped.34_forms", (M, "Ranitidine 10 mg tablet once daily", A, None),
             [(M, "Ranitidine 10 mg tablet once daily", S, None)]),
            ("stopped.more_forms", (M, "Simvastatin 20 mg nightly", A, None),
             [(M, "Simvastatin 20 mg nightly", S, None)]),
        ]),
    "home_list": (
        "An entry of the home list in a document that also has a discharge list: stopped when the discharge list "
        "gives it at another strength, not sure (unknown) when the discharge list does not name it.", [
            ("bat2.same_medicine_two_doses", (M, "Metoprolol tartrate 25 mg tablet", A, None),
             [(M, "Metoprolol tartrate 25 mg tablet", S, None)]),
            ("bat2.same_medicine_two_doses", (M, "Furosemide 20 mg tablet", A, None),
             [(M, "Furosemide 20 mg tablet", S, None)]),
            ("lists.home_discharge", (M, "Metoprolol tartrate 25 mg tablet", A, None),
             [(M, "Metoprolol tartrate 25 mg tablet", S, None)]),
            ("lists.home_discharge", (M, "ASA 81 mg", A, None), [(M, "ASA 81 mg", U_, None)]),
            ("lists.home_discharge", (M, "Lisinopril 10 mg tablet", A, None),
             [(M, "Lisinopril 10 mg tablet", U_, None)]),
            ("lists.discharge_new_only", (M, "Lisinopril 10 mg tablet", A, None),
             [(M, "Lisinopril 10 mg tablet", U_, None)]),
            ("lists.discharge_new_only", (M, "Metformin 500 mg tablet", A, None),
             [(M, "Metformin 500 mg tablet", U_, None)]),
        ]),
    "doses_on_one_line": (
        "Several doses on one line: each date is its own entry and no date stays in the name.", [
            ("bat2.vaccine_record_doses",
             (I, "COVID-19 vaccine (Pfizer-BioNTech) 02/05/2021 10/20/2021", DONE, "2021-01-15"),
             [(I, "COVID-19 vaccine (Pfizer-BioNTech)", DONE, "2021-01-15"),
              (I, "COVID-19 vaccine (Pfizer-BioNTech)", DONE, "2021-02-05"),
              (I, "COVID-19 vaccine (Pfizer-BioNTech)", DONE, "2021-10-20")]),
            ("due.vaccine_list", (I, "MMR and 06/01/1994", DONE, "1990-05-01"),
             [(I, "MMR", DONE, "1990-05-01"), (I, "MMR", DONE, "1994-06-01")]),
        ]),
    "lot": (
        "The lot number is not part of the vaccine's name.", [
            ("bat2.vaccine_card_photo",
             (I, "1st Dose COVID-19 Pfizer EW0150 Synthetic County Pharmacy", DONE, "2021-01-15"),
             [(I, "1st Dose COVID-19 Pfizer Synthetic County Pharmacy", DONE, "2021-01-15")]),
            ("bat2.vaccine_card_photo",
             (I, "2nd Dose COVID-19 Pfizer EN6201 Synthetic County Pharmacy", DONE, "2021-02-05"),
             [(I, "2nd Dose COVID-19 Pfizer Synthetic County Pharmacy", DONE, "2021-02-05")]),
            ("bat2.vaccine_card_photo", (I, "Booster Pfizer FF2587 Synthetic Health Clinic", DONE, "2021-10-20"),
             [(I, "Booster Pfizer Synthetic Health Clinic", DONE, "2021-10-20")]),
            ("bat2.vaccine_card_photo",
             (I, "Other: Influenza Fluzone UJ1234 Synthetic Health Clinic", DONE, "2025-10-01"),
             [(I, "Other: Influenza Fluzone Synthetic Health Clinic", DONE, "2025-10-01")]),
        ]),
    "declined": (
        "Declined or refused: offered as not done, with the state word out of the name.", [
            ("bat2.vaccine_record_doses", (I, "Influenza vaccine: declined", DONE, "2026-10-06"),
             [(I, "Influenza vaccine", NOT_DONE, "2026-10-06")]),
            ("due.partial_dates", (PR, "Colonoscopy declined", DONE, None), [(PR, "Colonoscopy", NOT_DONE, None)]),
            ("due.given_and_declined", (I, "Tdap booster - refused", DONE, None),
             [(I, "Tdap booster", NOT_DONE, None)]),
            ("due.vaccine_list", (I, "Influenza vaccine: declined", DONE, "2026-10-06"),
             [(I, "Influenza vaccine", NOT_DONE, "2026-10-06")]),
            ("due.vaccine_list", (I, "Pneumococcal vaccine - refused", DONE, "2026-10-06"),
             [(I, "Pneumococcal vaccine", NOT_DONE, "2026-10-06")]),
            ("due.vaccine_table", (I, "Pneumococcal", DONE, "2026-10-06"),
             [(I, "Pneumococcal", NOT_DONE, "2026-10-06")]),
        ]),
    "not_yet": (
        "Only scheduled, planned, due or recommended, said directly after its name: not done, so not offered.", [
            ("due.partial_dates", (PR, "Cataract surgery scheduled", DONE, "2026-12-01"), []),
            ("due.vaccine_list", (I, "Shingrix - due", DONE, None), []),
            ("due.screening_history", (PR, "Echocardiogram planned", DONE, None), []),
            ("due.vaccine_table", (I, "Influenza", DONE, "2026-10-06"), []),
            ("due.vaccine_table", (I, "Shingrix", DONE, None), []),
        ]),
    "day_first": (
        "The document writes its dates day first (23/04/1960), so 05/10/2026 is 5 October.", [
            ("date.dmy_mixed", ("visit", "Visit", None, "2026-05-10"), [("visit", "Visit", None, "2026-10-05")]),
        ]),
    "birth_date": (
        "The date was the person's birth date; the visit is dated by the date of service.", [
            ("banner.long_with_mrn", ("visit", "Visit: Synthetic Family Clinic", None, "1980-04-12"),
             [("visit", "Visit: Synthetic Family Clinic", None, "2026-11-16")]),
        ]),
}

# document -> (the old reading, the reading now, why)
KIND_CHANGED = {
    "bat1.long_multipage": ("medication_list", "visit_note",
                            '"Home Medications:" heads a part of a progress note; it is not the title'),
    "bat1.visit_note_with_labs": ("lab_report", "visit_note",
                                  '"Recent lab results:" heads a line of a clinic note; it is not the title'),
}
DATE_CHANGED = {
    "bat1.spanish_note": ("2026-05-10", "2026-10-05", 'it also writes "5 de octubre de 2026": its dates are day first'),
    "date.dmy_mixed": ("2026-05-10", "2026-10-05", "it writes 23/04/1960: its dates are day first"),
    "lists.header_lines": ("1980-04-12", None, "its only date is the date of birth"),
    "banner.long_with_mrn": ("1980-04-12", "2026-11-16", "the old date was the date of birth on the banner line"),
}


def key(entry) -> tuple:
    return (entry[0], U.norm(entry[1]), entry[2], entry[3])


def test_nothing_the_old_rules_read_correctly_is_lost():
    live = C.live()
    assert set(live) == set(C.DOCS) and len(C.DOCS) >= 60
    listed = {(name, was): (why, now) for why, (_words, rows) in CHANGED.items() for name, was, now in rows}
    assert len(listed) == sum(len(rows) for _words, rows in CHANGED.values()), "an entry is listed twice"
    total = kept = 0
    lost, stale = [], []
    for name, d in C.DOCS.items():
        now = {key(e) for e in C.read(U, d)["entries"]}
        for e in live[name]["entries"]:
            total += 1
            was = tuple(e)
            row = listed.pop((name, was), None)
            if key(e) in now:
                kept += 1
                if row:
                    stale.append((name, was, "is read as before, yet listed as changed"))
            elif row is None:
                lost.append((name, was))
            else:
                why, instead = row
                missing = [n for n in instead if key(n) not in now]
                if missing:
                    lost.append((name, was, f"listed ({why}) as now read as", missing))
                if not instead and any(k[:2] == key(was)[:2] for k in now):
                    stale.append((name, was, f"listed ({why}) as no longer offered, yet an entry of that name is"))
    assert not lost, lost
    assert not stale, stale
    assert not listed, ("listed, but the old rules read no such entry", sorted(listed))
    assert (len(C.DOCS), total, kept, total - kept) == (109, 442, 320, 122)


def test_the_kind_and_the_date_of_each_document_are_read_as_before():
    live = C.live()
    wrong = []
    for name, d in C.DOCS.items():
        was, now = live[name], C.read(U, d)
        for what, changed in (("cls", KIND_CHANGED), ("date", DATE_CHANGED)):
            want = changed[name][1] if name in changed else was[what]
            if name in changed and changed[name][0] != was[what]:
                wrong.append((name, what, "the old reading is not what the list says", was[what]))
            if now[what] != want:
                wrong.append((name, what, "was", was[what], "now", now[what]))
        # the words of a visit's summary are never cut
        if was["summary"] and U.norm(now["summary"]) != U.norm(was["summary"]):
            wrong.append((name, "summary", was["summary"], now["summary"]))
    assert not wrong, wrong
    assert not (set(KIND_CHANGED) | set(DATE_CHANGED)) - set(C.DOCS)
