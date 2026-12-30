"""Invented documents and fragments the reading rules are run over, and what
the release before ERRATA E41 (a2a8009) read from each.

DOCS is name -> {"text", "cls" (the kind to read it as; None = the reader's
own classify), "tables"}. It holds the documents of records_synth, the
documents the two reading batteries of the 24 November bug hunt build (frozen
in corpus_e41_battery.json, as docread read them), the cases of the E41
review, and the layouts that review names: banners that carry a date of
birth beside the date of service, lists grouped under "Morning:" / "As
needed:" / "Cardiovascular:", "Assessment and Plan:" with a sub-heading for
each problem, the ways a list writes "stopped", vaccines given and declined,
and done items that also say when the next one is due.

corpus_e41_live.json is what the a2a8009 rules read from each (read(), below):
test data, never regenerated from the code under test. To add a document, run

    PYTHONPATH=. python tests/lanes/records/records_corpus.py <path to a2a8009's understand.py>

from the repository root; it loads that file under another module name and
rewrites the JSON. Every name, date and number here is invented.
"""
from __future__ import annotations

import json
from pathlib import Path

import records_synth as S

HERE = Path(__file__).resolve().parent
BATTERY = HERE / "corpus_e41_battery.json"
LIVE = HERE / "corpus_e41_live.json"

DOCS: dict[str, dict] = {}


def doc(name: str, text: str, cls: str | None = None, tables: list | None = None) -> None:
    assert name not in DOCS, name
    DOCS[name] = {"text": text, "cls": cls, "tables": tables}


# ------------------------------------------------------------------ the records tests' own documents
for _name in ("CLINIC_NOTE", "DISCHARGE_SUMMARY", "LAB_REPORT", "IMAGING_REPORT", "PATHOLOGY_REPORT", "MED_LIST",
              "IMMUNISATIONS", "BILL", "LETTER"):
    doc("synth." + _name, getattr(S, _name))

# ------------------------------------------------------------------ the two batteries' documents
for _name, _d in json.loads(BATTERY.read_text(encoding="utf-8")).items():
    doc(_name, _d["text"], tables=_d["tables"] or None)

# ------------------------------------------------------------------ sub-headings inside lists
doc("group.med_schedule", """Current Medications:
- Lisinopril 10 mg tablet, once daily
Morning:
- Metformin 500 mg tablet, with breakfast
Evening:
- Atorvastatin 20 mg tablet, at bedtime
As needed:
- Albuterol inhaler, 2 puffs every 4 hours as needed
""")
doc("group.problems_by_system", """Problem List:
Cardiovascular:
- Hypertension
- Atrial fibrillation
Endocrine:
- Type 2 diabetes mellitus
""")
doc("group.meds_otc_supplements", """Medications:
- Lisinopril 10 mg tablet, once daily
Over-the-counter:
- Ibuprofen 200 mg tablet, as needed
Supplements:
- Vitamin D 1000 units capsule, once daily
""")
doc("group.vaccines_child_adult", """Immunizations:
Childhood:
- MMR 05/01/1990
Adult:
- Tdap 03/04/2020
""")
doc("group.plan_by_problem", """Synthetic Family Clinic
Office Visit Note
Date of Service: 11/16/2026
Chief Complaint: follow-up
Assessment and Plan:
Hypertension:
Continue lisinopril 10 mg daily. Recheck in 3 months.
Diabetes:
Start metformin 500 mg twice daily.
Follow-up: 3 months
""", "visit_note")
doc("group.allergies_drug_food", """Allergies:
Drug:
- Penicillin (hives)
Food:
- Peanuts (anaphylaxis)
""")
doc("group.prescription_then_current", """Prescription Medications:
- Lisinopril 10 mg tablet, once daily
Current Medications:
- Aspirin 81 mg tablet, once daily
""")
doc("group.med_name_line_with_colon", """Medications:
Lisinopril 10 mg tablet:
Take one tablet daily
Metformin 500 mg tablet, twice daily
""")
doc("group.problems_then_changes", """Synthetic Family Clinic
Office Visit Note
Date of Service: 11/16/2026
Assessment:
1. Essential hypertension
2. Type 2 diabetes mellitus
Medication changes:
- Increase lisinopril to 20 mg daily
Follow-up: 3 months
""", "visit_note")
doc("group.meds_prn_scheduled", """Home Medications:
Scheduled:
- Metoprolol succinate 50 mg tablet, once daily
- Apixaban 5 mg tablet, twice daily
PRN:
- Acetaminophen 500 mg tablet, every 6 hours as needed
Inhalers:
- Albuterol 90 mcg inhaler, 2 puffs as needed
""")
doc("group.surgeries_by_decade", """Surgical History:
Before 2000:
- Appendectomy 1998
After 2000:
- Cholecystectomy 05/06/2015
- Right knee arthroscopy 2019
""")
doc("group.problems_active_resolved", """Problem List:
Active:
- Essential hypertension
- Hypothyroidism
Resolved:
- Iron deficiency anemia, resolved
""")
doc("group.meds_by_class", """Current Medications:
Cardiac medications:
- Metoprolol succinate 50 mg tablet, once daily
- Apixaban 5 mg tablet, twice daily
Diabetes medications:
- Metformin 500 mg tablet, twice daily
Prior to admission:
- Omeprazole 20 mg capsule, once daily
Eye drops:
- Latanoprost 0.005% solution, one drop in each eye at bedtime
""")
doc("group.vaccines_given_due", """Immunizations:
Given:
- Tdap 03/04/2020
- Influenza vaccine 10/01/2025
Due:
- Shingrix
- Pneumococcal vaccine
Childhood schedule:
- MMR 05/01/1990
""", "other")
doc("group.meds_stopped_then_prn", """Current Medications:
- Lisinopril 10 mg tablet, once daily
Stopped:
- Atenolol 50 mg tablet, once daily
As needed:
- Acetaminophen 500 mg tablet, every 6 hours as needed
""", "other")

# ------------------------------------------------------------------ the ways a list writes "stopped"
_DRUGS = ["Lisinopril", "Metformin", "Warfarin", "Atorvastatin", "Sertraline", "Omeprazole", "Amlodipine",
          "Gabapentin", "Furosemide", "Prednisone", "Simvastatin", "Losartan", "Tramadol", "Citalopram",
          "Carvedilol", "Digoxin", "Spironolactone", "Allopurinol", "Levothyroxine", "Pantoprazole",
          "Montelukast", "Clonidine", "Hydralazine", "Venlafaxine", "Bupropion", "Meloxicam", "Naproxen",
          "Tamsulosin", "Finasteride", "Donepezil", "Memantine", "Ranitidine", "Famotidine", "Cetirizine"]
STOPPED_FORMS = [
    "{d} 10 mg tablet - stopped 03/2026",
    "{d} 10 mg daily, was stopped in March",
    "{d} 10 mg once daily - patient stopped taking 2 weeks ago",
    "{d} 10 mg twice daily (patient stopped)",
    "{d} 10 mg daily [discontinued]",
    "{d} 10 mg daily DISCONTINUED",
    "{d} 10 mg tablet once daily. Has been discontinued.",
    "{d} 10 mg daily, patient no longer taking",
    "{d} 10 mg (STOP)",
    "{d} 10 mg three times daily — stopped",
    "{d} 10 mg three times daily — STOP",
    "{d} 10 mg tablet: STOP TAKING",
    "{d} 10 mg tablet (stop taking)",
    "{d} 10 mg nightly - DC'd",
    "{d} 10 mg nightly - D/C",
    "{d} 10 mg nightly (discontinued 12/15/2025)",
    "{d} 10 mg three times daily for 10 days - course completed",
    "{d} 10 mg daily (taper completed)",
    "{d} 10 mg daily; status: stopped",
    "{d} 10 mg daily - not taking",
    "{d} 10 mg daily - STOPPED BY PATIENT",
    "{d} 10 mg daily, stopped due to muscle pain",
    "{d} 10 mg daily. Stopped due to muscle pain.",
    "{d} 10 mg daily - Do not stop without asking your doctor",
    "{d} 10 mg tablet, once daily. Stop if rash develops.",
    "{d} 10 mg tablet, once daily. Stop taking 5 days before surgery.",
    "{d} 10 mg tablet, once daily. Completed 30 tablets dispensed.",
    "{d} 10 mg tablet once daily - self-discontinued",
    "{d} 10 mg tablet once daily - Stopped: 11/01/2026",
    "{d} 10 mg tablet once daily (Stopped 11/01/2026)",
    "{d} 10 mg tablet once daily (pt stopped 11/01/2026)",
    "{d} 10 mg tablet once daily; ended 11/01/2026",
    "STOPPED: {d} 10 mg tablet once daily",
    "{d} 10 mg tablet once daily - stop date 11/01/2026",
]
STOPPED_LINES = [form.format(d=_DRUGS[i]) for i, form in enumerate(STOPPED_FORMS)]
doc("stopped.34_forms", "Current Medications:\n" + "\n".join("- " + ln for ln in STOPPED_LINES) + "\n",
    "medication_list")
doc("stopped.more_forms", """Current Medications:
- Simvastatin 20 mg nightly - d/c'd 12/2025
- Prednisone 20 mg daily x 5 days, completed
- Atorvastatin 40 mg daily - Status: Discontinued
- Rosuvastatin 10 mg daily - inactive
- Clopidogrel 75 mg tablet, once daily. Do not stop taking it unless your heart doctor tells you to.
- Lamotrigine 25 mg tablet, once daily. Stop taking it and call us if you get a rash.
- Metformin 500 mg twice daily - hold
- Glipizide 5 mg twice daily - ON HOLD
- Amoxicillin 500 mg capsule, three times daily until the course is completed.
- Doxycycline 100 mg capsule, twice daily. Not to be stopped before day 10.
- Insulin glargine 100 units/mL, 10 units at bedtime
""", "medication_list")
doc("stopped.tab_rows", "Medications:\n" + "\n".join([
    "Lisinopril 10 mg tablet\tonce daily\tStopped",
    "Metformin 500 mg tablet\ttwice daily\tActive",
    "Warfarin 5 mg tablet\tonce daily\tPatient stopped",
    "Aspirin 81 mg tablet\tdaily\tDo not stop",
    "Atorvastatin 20 mg tablet\tnightly\tDiscontinued by cardiology",
    "Sertraline 50 mg tablet\tdaily\tInactive",
]) + "\n")
doc("stopped.long_lines", """Medications:
- Metoprolol succinate 50 mg extended-release tablet by mouth once daily at bedtime discontinued
- Amiodarone 200 mg tablet once daily, discontinue per cardiology
- Lisinopril 10 mg tablet once daily - stop due to cough
- Naproxen 500 mg tablet twice daily (pt to stop)
- Warfarin 5 mg tablet once daily; discontinue if bleeding occurs
- Sertraline 50 mg tablet once daily - should not be discontinued suddenly
""")
doc("stopped.two_strengths", """Medications:
- Amoxicillin 500 mg capsule, three times daily
- Amoxicillin 250 mg capsule (stopped)
""")

# ------------------------------------------------------------------ vaccines and procedures: given, declined, due
doc("due.partial_dates", """Immunizations:
- Tdap 2018 (booster due 2028)
- Influenza vaccine 10/2025, due again fall 2026
- Pneumovax 2019; PCV20 recommended
- Tdap 03/04/2020 (next due 2030)
- Shingrix dose 1 01/05/2026, dose 2 due 03/2026
- Hepatitis B series completed 1999
- Influenza vaccine 10/06/2026 - recommended yearly
- COVID-19 vaccine 10/06/2026 (patient had declined previously)
Procedures:
- Colonoscopy 2019, repeat due 2029
- Colonoscopy (03/2019) - normal, due for repeat in 10 years
- Mammogram 2024 - overdue for repeat
- Appendectomy 1998
- Cataract surgery scheduled 12/01/2026
- Knee arthroscopy 05/06/2015 as planned
- Colonoscopy declined
""")
doc("due.given_and_declined", """Immunizations:
- Influenza vaccine 10/01/2025
- Influenza vaccine: declined (2026 season)
- Tdap 03/04/2020
- Tdap booster - refused
""", "other")
doc("due.vaccine_list", """Synthetic Oak Clinic
Immunization Record
Printed: 11/20/2026

Immunizations:
- Influenza vaccine 10/03/2025
- Influenza vaccine: declined 10/06/2026
- Pneumococcal vaccine - refused 10/06/2026
- Shingrix - due
- Tdap 08/01/2019 (next due 2029)
- Hepatitis A, 2 doses, completed 2012
- MMR 05/01/1990 and 06/01/1994
""")
doc("due.screening_history", """Procedures:
- Colonoscopy 03/05/2019 - two polyps removed, repeat due 2024
- Mammogram 11/2025, normal; next due 11/2026
- DEXA scan 2022 (repeat recommended in 2 years)
- Pap smear 06/10/2024 - normal
- Echocardiogram planned
- Stress test: ordered
""")
doc("due.vaccine_table", "Immunization Record\n", "immunization_record", [[
    ["Vaccine", "Status", "Date"],
    ["Influenza", "Recommended annually", "10/06/2026"],
    ["Tdap", "Given", "03/04/2020"],
    ["Shingrix", "Due", ""],
    ["Pneumococcal", "Declined", "10/06/2026"],
    ["COVID-19", "Completed; booster due 2027", "10/06/2026"],
]])
doc("due.negated_dated", """Surgical History:
- No prior surgeries
- Never had a colonoscopy
- Denies prior surgery
- Appendectomy 1998
Immunizations:
- No record of pneumococcal vaccine
- Never received HPV vaccine
- Patient has not had shingles vaccine
- Tdap 03/04/2020
Procedures: None
""", "other")

# ------------------------------------------------------------------ denied, ruled out, suspected
doc("neg.lists", """Allergies:
- Penicillin (hives)
- No latex allergy
- Sulfa: denies
- Shellfish - no reaction, tolerated
Problem List:
- Pulmonary embolism - ruled out
- Pneumonia: ruled out by chest X-ray
- Appendicitis, ruled out
- DVT (ruled out)
- Myocardial infarction ruled out
- Breast cancer, no recurrence
- Chest pain, negative workup
- Hypertension
- Non-Hodgkin lymphoma
- Nocturia
- Probable Alzheimer's disease
- Diabetes - denies
- Stroke: none
- Gout, suspected
- ?Gout
- Query gout
- No show for appointment
- Asthma, not active
- Family history of breast cancer
- FH: colon cancer (father)
""")
doc("neg.allergy_none_known", "Allergies: None known\n")
doc("neg.allergy_reviewed", "Allergies: Reviewed, no changes\n")
doc("neg.allergy_no_others", "Allergies: Penicillin (hives), no others\n")
doc("neg.allergy_denies", "Allergies: Denies. \n")
doc("neg.allergy_sentence", "Allergies:\nPatient reports no allergies to medications\nLatex - rash\n")
doc("neg.problem_tails_kept", """Problem List:
- Type 2 diabetes mellitus, not at goal
- Chronic kidney disease stage 3 - stable
- Anemia - negative for iron deficiency
- Migraine, no aura
- Hypothyroidism (controlled)
- Osteoarthritis of the right knee, possible flare
- Depression: in remission
""")
doc("neg.problem_tails_more", """Problem List:
- Type 2 diabetes mellitus, complications: none
- Breast cancer, triple negative
- Hepatitis C: treated, cured 2019
- COVID-19: negative
- Atrial fibrillation - on apixaban
- Never smoker
""")

# ------------------------------------------------------------------ a line of directions
doc("dir.bulleted_use_lines", """Medications:
- Lisinopril 10 mg tablet, once daily
- Use albuterol inhaler 2 puffs every 4 hours as needed
- Apply hydrocortisone cream twice daily to rash
- Take aspirin daily
""")
doc("dir.pharmacy_profile", """Synthetic Pharmacy
Prescription Record
AMOXICILLIN 500 MG CAPSULE
TAKE 1 CAPSULE BY MOUTH THREE TIMES DAILY
FLUTICASONE NASAL SPRAY
USE 2 SPRAYS IN EACH NOSTRIL DAILY
""", "medication_list")
doc("dir.take_with_name", """Medications:
- Take lisinopril 10 mg once daily
- Take metformin tablet twice daily with meals
""")
doc("dir.label", """SYNTHETIC CORNER PHARMACY
TEST MEMBER ONE
AMOXICILLIN 500 MG CAPSULE
TAKE 1 CAPSULE BY MOUTH THREE TIMES DAILY
QTY: 30   REFILLS: 0
""")
doc("dir.sub_bullets", """Medications:
- Amoxicillin 500 mg capsule
  - Take 1 capsule by mouth three times daily
- Fluticasone 50 mcg nasal spray
  - Use 2 sprays in each nostril daily
- Use 1 spray of oxymetazoline nasal spray twice daily as needed
""")

# ------------------------------------------------------------------ a home list and a discharge list
doc("lists.home_discharge", """Discharge Summary
Admission Date: 11/01/2026
Discharge Date: 11/05/2026
Home Medications:
- Metoprolol tartrate 25 mg tablet, twice daily
- Aspirin 81 mg tablet, once daily
- ASA 81 mg, daily
- Lisinopril 10 mg tablet, daily
- Insulin glargine 100 units/mL, 10 units at bedtime
Discharge Medications:
- Metoprolol tartrate 50 mg tablet, twice daily
- Aspirin EC 81 mg tablet, once daily
- Continue all other home medications
- Insulin glargine 100 units/mL, 14 units at bedtime
""", "discharge_summary")
doc("lists.discharge_new_only", """Discharge Summary
Admission Date: 11/01/2026
Discharge Date: 11/05/2026
Home Medications:
- Lisinopril 10 mg tablet, daily
- Metformin 500 mg tablet, twice daily
New Medications at Discharge:
- Apixaban 5 mg tablet, twice daily
Discharge Medications:
- Apixaban 5 mg tablet, twice daily
Continue your home medications.
""", "discharge_summary")
doc("lists.hold_and_stop", """Current Medications:
- Warfarin 5 mg tablet, once daily
- Metoprolol 25 mg tablet, twice daily
Medications to hold:
- Warfarin, 5 days before the procedure
Stop taking:
- Metoprolol tartrate (old supply)
""", "other")
doc("lists.header_lines", """Problem List
Name: Test Member One (synthetic)
Date of Birth: 04/12/1980
Insurance: Synthetic Mutual
Age: 46
- Hypertension
Location: left knee osteoarthritis
Current: smoker
""")

# ------------------------------------------------------------------ one entry said twice
doc("twice.problem_substring", """Problem List:
- Hypertension
- Diabetes mellitus
- Atrial fibrillation
Past Medical History:
- History of gestational diabetes mellitus
- H/O atrial fibrillation ablation
- Hypertension, resolved after weight loss in 2010
""", "other")
doc("twice.problem_two_episodes", "Problem List:\n- Pneumonia\nPast Medical History:\n- Pneumonia 2019, resolved\n",
    "other")
doc("twice.vaccine_given_then_plan", "Immunizations:\n- Influenza vaccine 10/01/2025\n- Tdap 03/04/2020\n"
    "Plan: Patient declined influenza vaccine today.\n", "visit_note")
doc("twice.med_list_and_plan", "Current Medications:\n- Lisinopril 10 mg tablet, once daily\n"
    "Plan: Stop lisinopril 5 mg; she is now on the 10 mg tablet.\n", "visit_note")

# ------------------------------------------------------------------ tables
doc("table.future_end", "Medication list\nPrinted: 11/30/2026\n", "medication_list", [[
    ["Medication name", "Dose", "Route", "Frequency", "Start date", "End date"],
    ["Amoxicillin", "500 mg", "oral", "three times daily", "11/28/2026", "12/08/2026"],
    ["Lisinopril", "10 mg", "oral", "daily", "02/01/2023", ""],
    ["Metformin", "1 tablet (500 mg) twice daily", "oral", "BID", "", ""],
    ["Warfarin", "5 mg", "oral", "daily", "", "Stopped"],
    ["Sertraline", "50 mg", "oral", "daily - do not stop abruptly", "", ""],
    ["Cephalexin", "500 mg", "oral", "four times daily", "10/01/2026", "10/08/2026"],
]])
doc("table.prescription_ends", "Medication list\n", "medication_list", [[
    ["Medication", "Dose", "Instructions", "Prescription ends"],
    ["Lisinopril", "10 mg", "daily", "06/01/2027"],
]])

# ------------------------------------------------------------------ a title, a class, a date
doc("title.medication_list_colon", """Medication List:
1. Lisinopril 10 mg tablet once daily
2. Metformin 500 mg tablet twice daily
""")
doc("title.discharge_colon", """Discharge Summary:
Patient: Test Member One
Admitted: 11/01/2026
Discharged: 11/05/2026
Diagnosis: Pneumonia
""")
doc("title.visit_colon", """Office Visit: 03/04/2026
Synthetic Family Clinic
Reason: cough for 3 days
Diagnosis: Acute bronchitis
""")
doc("title.vaccine_colon", """Vaccination Record: Test Member One
Tdap 03/04/2020
Influenza 10/01/2025
""")
doc("title.avs_colon", """After Visit Summary: 11/16/2026
Synthetic Family Clinic
Today you saw Dr. Synthetic for a cough.
Diagnosis: Acute bronchitis
Your medicines:
- Benzonatate 100 mg capsule, three times daily as needed
""")
doc("title.progress_colon", """PROGRESS NOTE:
Synthetic Family Clinic
Date: 11/16/2026
S: cough x 3 days, no fever.
O: lungs clear.
A: Acute bronchitis
P: fluids, rest
""")
doc("title.dc_colon", """DISCHARGE SUMMARY:
Synthetic Hospital
Admitted 11/01/2026, discharged 11/05/2026.
Principal Diagnosis: Pneumonia
Discharge Medications:
- Amoxicillin 500 mg capsule, three times daily
""")
doc("title.lab_colon", """Lab Results:
Collected: 11/16/2026
Glucose 98
Hemoglobin A1c 5.6
""")
doc("title.clinic_then_colon", """Synthetic Family Clinic
Clinic Note: follow-up visit
Date of Service: 11/16/2026
Assessment:
1. Essential hypertension
""")
doc("date.dmy_mixed", """Clinic Note
Date of Service: 05/10/2026
Date of Birth: 23/04/1960
Assessment: 1. Hypertension
""")
doc("date.next_visit_only", """Clinic Note
Synthetic Family Clinic
Next appointment: 12/01/2026
Seen on 11/16/2026 for cough.
Assessment:
1. Acute bronchitis
""")
doc("date.born_word", """Clinic Note
Date: 11/16/2026 (patient born 1960, airborne precautions)
Assessment:
1. Acute bronchitis
""")

# ------------------------------------------------------------------ banners: a birth date beside the day
doc("banner.dob_then_service", """Synthetic Family Clinic
Office Visit Note
Patient: Test Member One   DOB: 04/12/1980   Date of Service: 11/16/2026
Chief Complaint: cough
Assessment:
1. Acute bronchitis
""")
doc("banner.piped", """Synthetic Family Clinic
Progress Note
Name: Test Member One | Date of Birth: 04/12/1980 | Visit Date: 11/16/2026
Chief Complaint: cough
Assessment:
1. Acute bronchitis
""")
doc("banner.lab", """Synthetic Laboratory
Laboratory Report
DOB: 04/12/1980  Collected: 11/16/2026 08:10
Glucose 98 mg/dL  Reference range 70-99
Hemoglobin 13.5 g/dL
""")
doc("banner.discharge", """Synthetic Hospital
Discharge Summary
DOB: 04/12/1980   Admission Date: 11/01/2026   Discharge Date: 11/05/2026
Hospital Course: treated for pneumonia.
Discharge Diagnosis: Pneumonia
""")
doc("banner.service_then_dob", """Synthetic Family Clinic
Office Visit Note
Date of Service: 11/16/2026   Patient: Test Member One   DOB: 04/12/1980
Chief Complaint: cough
Assessment:
1. Acute bronchitis
""")
doc("banner.long_with_mrn", """Synthetic Family Clinic
Office Visit Note
Patient: Test Member One (synthetic)   MRN: 0000001   Sex: F   DOB: 04/12/1980   Date of Service: 11/16/2026
Chief Complaint: cough
Assessment:
1. Acute bronchitis
""")
doc("banner.born_and_seen", """Synthetic Family Clinic
Clinic Note
Test Member One, born 04/12/1980, was seen on 11/16/2026 by Dr. Synthetic.
Assessment:
1. Acute bronchitis
""")
doc("banner.imaging", """Synthetic Imaging Center
Radiology Report
Patient: Test Member One  DOB: 04/12/1980  Exam Date: 11/16/2026
Exam: Chest X-ray, two views
Findings: The lungs are clear.
Impression: No acute disease.
""")


def read(U, d: dict) -> dict:
    """What a reading-rules module (understand) reads from one document:
    its kind, its date, and each entry as [kind, name, status, date]; plus the
    visit's summary text."""
    found = U.classify(d["text"])
    cls = d["cls"] or found["kind"]
    day = U.document_date(d["text"], cls)
    props = U.rule_proposals(d["text"], cls, tables=d["tables"])
    return {"cls": found["kind"], "date": day[0] if day else None,
            "entries": [[p["kind"], p["display"], p["status"], p["effective_dt"]] for p in props],
            "summary": next(((p.get("value") or {}).get("summary") or "" for p in props if p["kind"] == "visit"),
                            "")}


def live() -> dict:
    return json.loads(LIVE.read_text(encoding="utf-8"))


if __name__ == "__main__":
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location("understand_a2a8009", sys.argv[1])
    old = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(old)
    out = {name: read(old, d) for name, d in DOCS.items()}
    LIVE.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(out), "documents,", sum(len(v["entries"]) for v in out.values()), "entries ->", LIVE)
