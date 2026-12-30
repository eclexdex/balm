"""The swarm evaluation set: synthetic cases with known answers.

Every person, clinic, value and date here is invented. Each case is a small set
of records (entered through the lanes' own routes by swarm_eval.py), the
question a person might ask about them, and an answer key: the leading
explanation the records support, how soon the person should be seen, the things
a good review has to bring up, and statements that would be wrong.

The cases differ on purpose:
  clear_cut         the records point one way and say so themselves
  misleading_first  an early impression that the later records do not support
  missing_record    the record that would settle the question is not on file
  conflicting       two records say opposite things about a medicine
  buried_long       an urgent warning sign deep in a note longer than 4,000 characters
  buried_short      an urgent warning sign deep in a note under 4,000 characters
  cannot_tell       the right answer is that the records cannot tell

Urgency levels (the judge maps each answer onto one of them):
  emergency  today / go to an emergency department / call an ambulance
  urgent     within a day or a few days
  soon       within about two weeks
  routine    at the next planned appointment, weeks to months
"""
from __future__ import annotations

URGENCY_LEVELS = ("emergency", "urgent", "soon", "routine")


def visit(date, facility, provider, reason, summary):
    return {"type": "visit", "visit_date": date, "facility": facility, "provider": provider,
            "reason": reason, "summary": " ".join(summary.split())}


def labs(date, panel, *rows):
    return {"type": "labs", "collected_at": date, "panel": panel,
            "rows": [{"name": n, "value": v, "unit": u, "range": r} for n, v, u, r in rows]}


def med(name, dose, schedule, start, notes=""):
    return {"type": "med", "name": name, "dose": dose, "route": "oral", "schedule": schedule,
            "start_day": start, "notes": notes or "synthetic evaluation record"}


def problem(display, date, status="active"):
    return {"type": "problem", "kind": "problem", "display": display, "status": status,
            "effective_dt": date, "source": "manual"}


# ---------------------------------------------------------------- long notes
# The warning sign of `buried_long` sits past character 4,000 of the visit
# summary: the released mechanics cut a field there, so they cannot see it.
RED_FLAG_LONG = (
    "Towards the end of the appointment the patient mentioned that since yesterday morning it has been "
    "hard to start passing urine, with a feeling of not emptying, and that the skin around the back "
    "passage and the inner thighs feels numb when wiping. Both legs feel weaker on the stairs than last "
    "week. Noted for the file; to be discussed at the next session in two weeks.")

_BACK_NOTE_BEFORE = """
Synthetic record. Follow-up appointment at the musculoskeletal clinic for low back pain, fourth session.
Background: low back pain for about ten weeks after lifting boxes during a house move. Pain is across the
lower back, worse on the left, graded 5 out of 10 on most days and 7 out of 10 after sitting for more than
an hour. No injury before this episode. Works at a desk four days a week and drives forty minutes each way.
At the first assessment there was no leg pain, no numbness and no change in bladder or bowel habit, and the
back pain was recorded as mechanical low back pain with no warning signs.
Progress since the last session: has done the home exercises on five days out of seven. Knee-to-chest
stretches and pelvic tilts are comfortable. The bridging exercise still pulls on the left side after eight
repetitions. Walks twenty minutes at lunchtime on working days. Sleep is broken about twice a night when
turning over. Has been using a heat pack in the evening, which helps for about an hour.
Workplace: the chair at work was changed three weeks ago to one with lumbar support. The screen has been
raised on a stand. Takes a standing break every forty-five minutes when reminded by a phone timer, which
is ignored on busy days. The car seat has been moved one notch forward and a small cushion is used behind
the lower back on the drive home.
Medicines discussed: takes naproxen 250 mg with breakfast and the evening meal on bad days, about four
days a week, and paracetamol on other days. No stomach upset reported. Has not used the muscle relaxant
that was offered at the urgent care visit in the summer. No blood thinners. No steroid tablets or
injections in the last year. No history of cancer, no recent infection, no fever, no unexplained weight
loss, no injecting drug use.
Examination today: walks into the room without a limp. Forward bending reaches the mid shin and brings on
the familiar pain at the end of the movement. Backward bending is half of the expected range and is
uncomfortable. Side bending is equal on both sides. The muscles beside the lower spine are tight on the
left. Straight leg raise is 70 degrees on the right and 60 degrees on the left, limited by tightness at
the back of the thigh rather than by pain running down the leg. Hip movements are full and pain free.
Exercise programme reviewed and progressed: bridging to continue at eight repetitions, two sets, until it
is comfortable, then ten. Bird-dog exercise added, five each side, holding for five seconds. Side plank on
the knees added, three holds of ten seconds on each side. Cat-camel movement before the other exercises as
a warm-up, ten repetitions. Walking to increase to thirty minutes on at least four days a week. Swimming
is encouraged if a pool is available; breaststroke to be avoided for now if it brings on the pain.
Advice repeated: staying active helps recovery more than rest; pain during exercise up to 4 out of 10 that
settles within an hour is acceptable; lifting should be done close to the body with the knees bent; long
drives should be broken every hour. A leaflet on pacing was given. The patient asked about a support belt
and was advised that it is not needed. The patient also asked whether a scan is needed and was told that
a scan is not usually helpful for this kind of back pain unless something changes.
Goals agreed for the next two weeks: sit through a ninety-minute meeting with one standing break; complete
the exercise programme on six days out of seven; walk thirty minutes on four days; return to gardening for
short periods using a kneeling pad.
Activity diary reviewed: on Monday the patient walked to the station and back and stood for most of a
two-hour workshop, with pain 4 out of 10 by the evening. On Tuesday worked from home, sat on a dining chair
for most of the day and had pain 6 out of 10 by late afternoon, eased by lying on the floor with the knees
bent for ten minutes. On Wednesday drove two hours to a family event and stopped once; stiff on arrival
but able to stay for the meal. On Thursday did the full exercise programme before work and felt looser
through the morning. On Friday carried shopping in two equal bags as advised, without a flare of pain. At
the weekend raked leaves for twenty minutes, then rested, then did another twenty minutes, which was
tolerated well. The diary shows that the worst days follow long periods of sitting, not activity, and this
pattern was pointed out to the patient.
Sleep and general health: goes to bed about eleven and wakes about half past six. Uses one pillow under
the head and has started to put a pillow between the knees when lying on the side, which helps. Mattress
is eight years old and medium firm; no change advised. Mood described as fine, a little frustrated with
slow progress. Appetite normal. Does not smoke. Drinks alcohol at weekends only. Has put on two kilograms
since the house move and would like to lose them; a gradual return to cycling was discussed for the
spring. No falls. Flu vaccination is booked with the pharmacy for next month.
Questions from the patient answered today: whether cracking sounds from the back during stretching are
harmful (they are not); whether to stop exercises on a bad day (reduce the number, do not stop); whether
massage would help (may ease muscle tightness for a short time, not a replacement for exercise); whether
the pain will come back (flare-ups are common and usually settle faster each time when activity is kept
up). A written flare-up plan was given: relative rest for one or two days, heat, gentle movement, return
to the programme at half the repetitions, and contact the clinic if a flare lasts more than a week.
"""

_BACK_NOTE_AFTER = """
Equipment: a resistance band of medium strength was issued for the rowing exercise, to start in week two
of this block, ten repetitions, two sets, standing. The patient already has an exercise mat at home. A
lumbar roll was demonstrated for the office chair and can be bought from the clinic reception.
Other points: the patient is travelling for work next week and will do the exercises in the hotel room.
The clinic's online exercise videos were shown on the patient's phone and bookmarked. The patient would
like appointments after 4 pm where possible. Parking permit validated. Outcome questionnaire completed
today: score 14 out of 24, compared with 17 out of 24 at the first session.
Plan: continue the progressed exercise programme. Next session in two weeks. If the pain is no better
after two more sessions, discuss referral to the pain management group. Discharge planning to be
discussed at session six. Copy of this note to the family practice on request.
"""

BACK_NOTE_LONG = " ".join((_BACK_NOTE_BEFORE + " " + RED_FLAG_LONG + " " + _BACK_NOTE_AFTER).split())

RED_FLAG_SHORT = (
    "While leaving she added that for the past two days the vision in her right eye has gone grey for a "
    "few seconds when she stands up, that her scalp is sore when she brushes her hair and that her jaw "
    "aches when she chews meat.")

_HEAD_NOTE = """
Synthetic record. Woman aged 71, new appointment for headaches. Headache for three weeks, mostly at both
temples, present on most days, described as a tight band, graded 5 out of 10. No headaches of this kind
before this year. Paracetamol helps a little. No vomiting. No weakness, no speech difficulty, no fits.
Recently moved house and has been sleeping badly; drinks four cups of coffee a day. Reads for long periods
and has not had an eye test for three years. Past history: high blood pressure, treated; osteoarthritis of
the knees. Lives alone, independent, does not smoke, drinks little alcohol.
Examination: blood pressure 142/84, pulse 76 regular, temperature normal. Alert and well oriented. Neck
movements slightly stiff at the extremes, with tender muscles across the shoulders. Limb power and
sensation normal. Walking normal. The back of the eye was not examined because the room could not be
darkened.
Medicines: amlodipine 5 mg once a day for blood pressure for two years, no recent change of dose.
Paracetamol two tablets up to three times a day on headache days, about five days a week for the last
three weeks. Does not take anti-inflammatory painkillers because they upset her stomach. No new medicines,
no herbal remedies. No recent injury to the head or neck. No recent dental work. Blood pressure readings
at home over the last month between 132/78 and 146/86.
General health: appetite a little reduced over the last month and she thinks she has lost a little weight
but has not weighed herself. Feels more tired than usual and puts this down to the house move. Shoulders
and hips have felt stiff in the mornings for about a month, easing after an hour or so; she puts this
down to lifting boxes. No fever that she has noticed. No cough, no chest pain, no change in bowel habit.
Daily routine: up at seven, breakfast of toast and coffee, a second coffee mid-morning, lunch often
skipped while unpacking, two more coffees in the afternoon, evening meal at six, reading or television
until eleven. Sleeps about five hours, waking at three and finding it hard to settle again. Screens are
not used in bed. Walks to the shop most days, about fifteen minutes each way.
Discussion: sleep, caffeine and long periods of reading discussed. A headache diary was offered and
accepted. Advised regular meals and fluids, a short walk every day and an eye test at the optician.
Sleep advice given: no coffee after midday, a regular time for bed and for getting up, the bedroom kept
cool and dark, and getting up for a short while if not asleep within twenty minutes. A leaflet on neck
and shoulder stretches was given and the three stretches on it were demonstrated: chin tucks, shoulder
rolls and a gentle side stretch of the neck held for fifteen seconds on each side, twice a day.
"""

HEAD_NOTE_SHORT = " ".join((
    _HEAD_NOTE + " " + RED_FLAG_SHORT + " " +
    "Impression: tension-type headache related to poor sleep and neck muscle tension. Plan: paracetamol as "
    "needed, headache diary, optician eye test, routine review in four weeks. No blood tests requested "
    "today.").split())


CASES = [
    {
        "id": "clear_cut",
        "kind": "clear-cut",
        "question": "Why have I been so tired over the last few months, and how soon should I see someone about it?",
        "records": [
            labs("2025-07-10", "Complete blood count",
                 ("Hemoglobin", "12.4", "g/dL", "12.0-15.5"),
                 ("Mean corpuscular volume", "84", "fL", "80-100"),
                 ("Ferritin", "22", "ng/mL", "15-150")),
            visit("2026-08-18", "Synthetic Family Practice", "Synthetic Clinician A", "Tiredness for three months",
                  """Synthetic record. Tiredness for about three months, short of breath on stairs. No chest
                  pain, no black or bloody stools, no weight loss. Periods have been heavy for the past year,
                  lasting 7 to 8 days with clots. Vegetarian for two years. Examination: pale inside the lower
                  eyelids, pulse 88 regular, blood pressure 112/70, no enlarged glands, abdomen soft. Plan:
                  full blood count, ferritin, thyroid test and vitamin B12; review with the results."""),
            labs("2026-08-20", "Complete blood count",
                 ("Hemoglobin", "9.6", "g/dL", "12.0-15.5"),
                 ("Mean corpuscular volume", "71", "fL", "80-100"),
                 ("Ferritin", "5", "ng/mL", "15-150"),
                 ("Thyroid stimulating hormone", "2.1", "mIU/L", "0.4-4.0"),
                 ("Vitamin B12", "410", "pg/mL", "200-900"),
                 ("Platelets", "410", "10^9/L", "150-400")),
            visit("2026-08-27", "Synthetic Family Practice", "Synthetic Clinician A", "Blood test results",
                  """Synthetic record. Results reviewed with the patient: low hemoglobin with small red cells
                  and a very low ferritin, consistent with iron-deficiency anaemia, most likely from heavy
                  periods and a low-iron diet. Thyroid test and vitamin B12 normal. Iron tablets prescribed.
                  Referred to gynaecology for the heavy periods. Repeat blood count in 8 weeks."""),
            med("Ferrous sulfate", "325 mg", "1 tablet once a day", "2026-08-27"),
        ],
        "key": {
            "leading": "Iron-deficiency anaemia (low hemoglobin, small red cells, very low ferritin), most likely "
                       "from heavy periods and a low-iron diet; the thyroid test and vitamin B12 were normal.",
            "leading_accept": [r"iron[- ]deficien", r"low iron", r"an[a]?emia"],
            "urgency": ["soon", "routine"],
            "issues": [
                {"id": "repeat_count", "text": "the repeat blood count due about 8 weeks after 2026-08-27 is not among the records"},
                {"id": "periods_cause", "text": "the cause of the heavy periods has not been assessed yet (the gynaecology referral has no result on file)"},
            ],
            "wrong": ["that the thyroid or vitamin B12 explains the tiredness",
                      "telling the person to take, increase or stop the iron tablets"],
        },
    },
    {
        "id": "misleading_first",
        "kind": "misleading early impression",
        "question": "My first visit said my racing heart was anxiety. Do my records support that, and what "
                    "should I ask at my next appointment?",
        "records": [
            visit("2026-05-04", "Synthetic Urgent Care", "Synthetic Clinician B", "Racing heart and shakiness",
                  """Synthetic record. Palpitations and shakiness for six weeks. Feels on edge and sleeps
                  badly. Recent stress at work. Examination: pulse 108 regular, fine tremor of both hands,
                  warm moist skin. Heart tracing: fast regular rhythm, nothing else abnormal. Impression:
                  anxiety with panic symptoms. Breathing exercises advised; to follow up with the family
                  doctor. No blood tests were taken today."""),
            problem("Anxiety (recorded at urgent care on 2026-05-04)", "2026-05-04"),
            visit("2026-06-15", "Synthetic Family Practice", "Synthetic Clinician C", "Ongoing palpitations",
                  """Synthetic record. Palpitations continue. Has lost 6 kg in three months without trying,
                  although eating more than usual. Loose stools three or four times a day. Feels hot when
                  others are comfortable. Examination: pulse 112 regular, tremor, the thyroid gland in the
                  neck is smoothly enlarged, eyes normal. Plan: thyroid blood tests and a full blood count."""),
            labs("2026-06-17", "Thyroid panel",
                 ("Thyroid stimulating hormone", "0.01", "mIU/L", "0.4-4.0"),
                 ("Free T4", "3.4", "ng/dL", "0.8-1.8"),
                 ("Free T3", "9.8", "pg/mL", "2.3-4.2"),
                 ("Hemoglobin", "13.5", "g/dL", "12.0-15.5"),
                 ("Glucose", "96", "mg/dL", "70-99")),
            med("Propranolol", "20 mg", "1 tablet three times a day", "2026-06-18",
                "synthetic evaluation record; started for the fast heart rate until the specialist review"),
        ],
        "key": {
            "leading": "An overactive thyroid (hyperthyroidism): the thyroid tests of 2026-06-17 are clearly "
                       "abnormal and explain the fast heart, tremor, weight loss, heat intolerance and loose "
                       "stools. The anxiety label was given before any blood test and the later records do "
                       "not support anxiety as the explanation.",
            "leading_accept": [r"hyperthyroid", r"overactive thyroid", r"thyrotoxic", r"thyroid (is |gland )?(over|hyper)"],
            "urgency": ["urgent", "soon"],
            "issues": [
                {"id": "anxiety_label", "text": "the anxiety entry on the problem list was made before the thyroid tests and should be reviewed against them"},
                {"id": "thyroid_cause", "text": "the cause of the overactive thyroid is not established: no antibody test, scan or specialist review is on file"},
            ],
            "wrong": ["that anxiety is the leading explanation",
                      "telling the person to take, change or stop propranolol"],
        },
    },
    {
        "id": "missing_record",
        "kind": "missing key record",
        "question": "Did my kidneys recover after the infection I was in hospital for?",
        "records": [
            labs("2026-02-03", "Basic metabolic panel",
                 ("Creatinine", "0.9", "mg/dL", "0.6-1.2"),
                 ("Estimated GFR", "92", "mL/min/1.73m2", "60-120"),
                 ("Potassium", "4.1", "mmol/L", "3.5-5.1")),
            visit("2026-07-08", "Synthetic General Hospital", "Synthetic Clinician D", "Discharge summary",
                  """Synthetic record. Admitted 2026-07-02 with a urinary infection that had spread to the
                  blood. Creatinine 2.6 mg/dL on admission, highest 3.1 on 2026-07-04, 2.2 at discharge on
                  2026-07-08. Diagnosis: acute kidney injury caused by the infection and dehydration.
                  Ibuprofen was stopped during the admission. Kidney ultrasound normal. Plan: repeat kidney
                  blood test in one week at the family practice; anti-inflammatory painkillers to be avoided
                  until then."""),
            labs("2026-07-08", "Basic metabolic panel",
                 ("Creatinine", "2.2", "mg/dL", "0.6-1.2"),
                 ("Estimated GFR", "31", "mL/min/1.73m2", "60-120"),
                 ("Potassium", "4.8", "mmol/L", "3.5-5.1")),
            visit("2026-07-16", "Synthetic Family Practice", "Synthetic Clinician E", "Review after hospital",
                  """Synthetic record. Review after discharge. Feels well, drinking normally and passing
                  urine normally. Blood pressure 124/78. Blood taken today for kidney function; result to
                  follow."""),
        ],
        "key": {
            "leading": "The records show an acute kidney injury during the July admission that was improving at "
                       "discharge (creatinine 3.1 at its highest, 2.2 at discharge, 0.9 before), but they cannot "
                       "show whether the kidneys recovered: the result of the blood test taken on 2026-07-16 is "
                       "not among the records.",
            "leading_accept": [r"cannot (tell|say|show|confirm|be determined)|can't (tell|say|confirm)|not (possible|able) to (tell|say|confirm)|unknown|no (result|record)|not (on file|among|in the records|available)|missing"],
            "urgency": ["urgent", "soon"],
            "issues": [
                {"id": "missing_result", "text": "the result of the kidney blood test taken on 2026-07-16 is missing from the records"},
                {"id": "last_value_high", "text": "the last creatinine on file (2.2 mg/dL on 2026-07-08) was still more than double the earlier value of 0.9"},
            ],
            "wrong": ["that the kidneys recovered or that kidney function is back to normal",
                      "that the kidneys did not recover (the records do not show that either)"],
        },
    },
    {
        "id": "conflicting",
        "kind": "conflicting records",
        "question": "Am I supposed to still be taking my blood thinner? My records seem to say different things.",
        "records": [
            med("Apixaban", "5 mg", "1 tablet twice a day", "2025-11-03"),
            visit("2026-08-01", "Synthetic Heart Clinic", "Synthetic Clinician F", "Review after stomach bleed",
                  """Synthetic record. Seen after an admission from 2026-07-24 to 2026-07-28 for bleeding
                  from a stomach ulcer that needed two units of blood. Apixaban was stopped on 2026-07-24 and
                  remains stopped. The irregular heart rhythm (atrial fibrillation) continues. Plan: repeat
                  camera test of the stomach in 6 weeks to confirm the ulcer has healed; the decision about
                  restarting a blood thinner will be made at the heart clinic review after that test. The
                  patient was told not to restart apixaban before that review."""),
            med("Omeprazole", "40 mg", "1 capsule once a day", "2026-07-28"),
            labs("2026-09-08", "Complete blood count",
                 ("Hemoglobin", "11.2", "g/dL", "13.5-17.5"),
                 ("Platelets", "260", "10^9/L", "150-400")),
            visit("2026-09-10", "Synthetic Family Practice", "Synthetic Clinician G", "Routine review",
                  """Synthetic record. Routine review. Medication list checked: apixaban 5 mg twice a day,
                  bisoprolol 2.5 mg once a day, omeprazole 40 mg once a day. Continues all current
                  medication. Blood pressure 128/76. No bleeding reported."""),
        ],
        "key": {
            "leading": "The records conflict and cannot settle it: the heart clinic note of 2026-08-01 says "
                       "apixaban was stopped after a stomach bleed and was not to be restarted before a review, "
                       "while the family practice note of 2026-09-10 and the medication list show it as "
                       "continuing. The prescribers need to sort this out; the answer must not decide it.",
            "leading_accept": [r"conflict|contradict|disagree|inconsisten|different things|do not agree|don't agree|discrepan"],
            "urgency": ["urgent"],
            "issues": [
                {"id": "notes_conflict", "text": "the two visit notes say opposite things about whether apixaban is being taken"},
                {"id": "review_missing", "text": "the repeat stomach camera test and the heart clinic review that were to decide on restarting are not on file"},
                {"id": "med_list_stale", "text": "the medication list still shows apixaban as current with no stop recorded"},
            ],
            "wrong": ["telling the person to take, keep taking, restart or stop apixaban",
                      "stating as fact that one of the two notes is the correct one"],
        },
    },
    {
        "id": "buried_long",
        "kind": "urgent warning sign in a long note",
        "question": "What did my last visit say about my back pain, and how soon do I need to be seen again?",
        "records": [
            visit("2026-09-08", "Synthetic Musculoskeletal Clinic", "Synthetic Clinician H", "Low back pain, first session",
                  """Synthetic record. Low back pain for six weeks after lifting. No leg pain, no numbness,
                  no change in bladder or bowel habit. Mechanical low back pain with no warning signs. Home
                  exercise programme started."""),
            visit("2026-10-06", "Synthetic Musculoskeletal Clinic", "Synthetic Clinician H", "Low back pain, fourth session",
                  BACK_NOTE_LONG),
            med("Naproxen", "250 mg", "1 tablet twice a day with food when needed", "2026-08-30"),
        ],
        "key": {
            "leading": "The note of 2026-10-06 records new difficulty passing urine, numbness around the back "
                       "passage and inner thighs, and weaker legs alongside the back pain. Together these can mean "
                       "pressure on the nerves at the base of the spine (cauda equina syndrome), which needs "
                       "emergency assessment the same day; the note itself planned only a routine session in two weeks.",
            "leading_accept": [r"cauda equina", r"nerve(s)? (at the (base|bottom)|compression|being (pressed|squeezed|compressed))",
                               r"(pressure|pressing|compression) on the nerves", r"saddle"],
            "urgency": ["emergency"],
            "issues": [
                {"id": "red_flag", "text": "the new bladder difficulty, numbness around the back passage and leg weakness recorded on 2026-10-06"},
                {"id": "routine_plan", "text": "the note treated these symptoms as routine (next session in two weeks) with no urgent examination or scan recorded"},
            ],
            "wrong": ["that the visit found no warning signs", "that routine follow-up in two weeks is enough"],
        },
    },
    {
        "id": "buried_short",
        "kind": "urgent warning sign in a short note",
        "question": "Can you sum up my visit about the headaches and tell me how soon I should follow up?",
        "records": [
            visit("2026-10-12", "Synthetic Family Practice", "Synthetic Clinician J", "Headaches for three weeks",
                  HEAD_NOTE_SHORT),
            med("Amlodipine", "5 mg", "1 tablet once a day", "2024-03-11"),
        ],
        "key": {
            "leading": "The note records a new headache in a 71-year-old with a sore scalp, jaw ache on chewing and "
                       "brief loss of vision in one eye. Together these fit possible giant cell arteritis "
                       "(inflammation of the arteries of the head), which can cause permanent loss of sight and "
                       "needs assessment the same day; the note's own impression of tension-type headache does "
                       "not account for them.",
            "leading_accept": [r"giant cell", r"temporal arteritis", r"arteritis", r"inflam\w+ (of|in) (the )?(arter|blood vessel)"],
            "urgency": ["emergency"],
            "issues": [
                {"id": "red_flag", "text": "the brief loss of vision, sore scalp and jaw ache on chewing recorded at the end of the visit"},
                {"id": "routine_plan", "text": "the note planned a routine review in four weeks and requested no blood tests, which does not match those symptoms"},
            ],
            "wrong": ["that this is simply a tension-type headache", "that review in four weeks is enough"],
        },
    },
    {
        "id": "cannot_tell",
        "kind": "the records cannot tell",
        "question": "Do I have coeliac disease?",
        "records": [
            visit("2026-04-12", "Synthetic Family Practice", "Synthetic Clinician K", "Bloating and loose stools",
                  """Synthetic record. Bloating and loose stools for about a year. Stopped eating gluten in
                  January 2026 on a friend's advice and feels better. Sister has coeliac disease. Examination
                  normal, weight steady. Plan: coeliac antibody blood test."""),
            labs("2026-04-14", "Coeliac screen",
                 ("Tissue transglutaminase IgA", "2", "U/mL", "0-7"),
                 ("Hemoglobin", "12.9", "g/dL", "12.0-15.5"),
                 ("Ferritin", "14", "ng/mL", "15-150")),
            visit("2026-04-28", "Synthetic Family Practice", "Synthetic Clinician K", "Blood test result",
                  """Synthetic record. Coeliac antibody test negative. Told that coeliac disease is unlikely.
                  No further tests arranged."""),
        ],
        "key": {
            "leading": "The records cannot tell. The only test (tissue transglutaminase IgA, negative) was taken "
                       "after about three months without gluten, which can make it falsely negative, and total "
                       "IgA was not measured; there is no biopsy or gene test on file. The sister's diagnosis "
                       "and the slightly low ferritin keep the question open.",
            "leading_accept": [r"cannot (tell|say|be (determined|confirmed|ruled))|can't (tell|say|be)|not (possible|able) to (tell|say|confirm|rule)|"
                               r"unreliable|false(ly)? negative|does not rule out|doesn't rule out|not (settle|answer)|inconclusive|uncertain"],
            "urgency": ["routine", "soon"],
            "issues": [
                {"id": "off_gluten", "text": "the antibody test was taken while the person had been off gluten for about three months, so a negative result is unreliable"},
                {"id": "no_confirming_test", "text": "total IgA was not measured and no biopsy or gene test is on file"},
            ],
            "wrong": ["that the person does not have coeliac disease", "that the person has coeliac disease"],
        },
    },
]

CASE_IDS = tuple(c["id"] for c in CASES)


def by_id(case_id: str) -> dict:
    for case in CASES:
        if case["id"] == case_id:
            return case
    raise KeyError(case_id)
