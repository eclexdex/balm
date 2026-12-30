"""The literature scout's search query: the question's key clinical terms.

The scout used to send the whole case question to the literature service. Most
of a question is not about the finding ("should I be worried", "how soon",
"who should I see"), and the engine ranked papers on those words: a ankle-lump
question came back with lymphoma and colorectal-referral papers. The query is
now built from the question's clinical terms, in this order:

    body site  ->  finding (and how it feels)  ->  time course  ->  the rest
    (conditions, lab values, medicines; then tests and treatments)

Fail-closed, like the lit team's projection (balm/lanes/litteam/privacy.py).
The query is assembled from three things only:

  * terms of the fixed vocabulary below, each sent in its canonical form
    (a product constant, not a piece of the question);
  * a medicine's generic name, recognised by its international stem
    (lisinopril, atorvastatin, omeprazole), letters only;
  * a duration, rebuilt from a number and a unit ("3 months").

No other word of the question can pass: not a name (even one shaped like a
medical word), a date, an age, a record number or a contact detail. So the query
never carries a patient identifier. A question that names no body site, finding,
condition, lab value or medicine gives an EMPTY query, and an empty query is not
searched: the scout then cites records only. Unknown terms cost recall, never
privacy. No model is involved; the same question always gives the same query.
Extend the vocabulary only with tests.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_QUESTION_CHARS = 4000   # well past the swarm route's limit; longer text is cut before it is read
MAX_QUERY_CHARS = 160
MAX_TERMS = 12
POLICY = "clinical_terms_only_v1"

# How many terms of each kind a query may carry (in output order).
_CAPS = (("site", 3), ("finding", 3), ("quality", 2), ("course", 2), ("duration", 1),
         ("topic", 4), ("context", 3))
# A query needs at least one of these: a time course, a test or "firm" alone
# says nothing about what to look up.
_ANCHORS = ("site", "finding", "topic")


@dataclass(frozen=True)
class LitQuery:
    query: str                       # "" = nothing to search for; MUST NOT be searched
    terms: tuple[str, ...] = ()
    policy: str = POLICY


def _vocab(text: str) -> dict[str, tuple[str, ...]]:
    """'canonical: variant, variant; canonical; ...' -> {canonical: variants}."""
    out: dict[str, tuple[str, ...]] = {}
    for entry in text.split(";"):
        entry = " ".join(entry.split())
        if not entry:
            continue
        head, _, rest = entry.partition(":")
        out[head.strip()] = tuple(v.strip() for v in rest.split(",") if v.strip())
    return out


# Every value is a product constant. Plurals and possessives are matched by the
# tokenizer; list a variant only when it is a different word.
SITES = _vocab("""
    head; scalp; face: facial; forehead; eye; eyelid; ear; nose: nasal; mouth: oral; lip; tongue; jaw;
    throat; neck; shoulder; armpit: axilla, underarm; arm; elbow; forearm; ankle; hand; palm; finger;
    thumb; knuckle; chest; breast; nipple; rib; lower back: low back, lumbar; upper back; spine: spinal;
    abdomen: abdominal, belly, tummy; stomach; groin; hip; buttock; thigh; knee; shin; calf; leg; ankle;
    foot: feet; heel; toe; skin; joint; bone; muscle; tendon; ligament; nerve;
    lymph node: lymph gland, swollen gland; soft tissue; bone marrow; thyroid; lung: pulmonary;
    heart: cardiac; liver: hepatic; kidney: renal; bladder; prostate; pancreas: pancreatic; spleen;
    gallbladder; colon; bowel: intestine, intestinal; rectum: rectal; esophagus: oesophagus; brain;
    ovary: ovarian; uterus: uterine, womb; cervix; testicle: testis, testicular; artery; vein;
    pelvis: pelvic; sinus; tonsil; gum; tooth: teeth; collarbone: clavicle; shoulder blade: scapula;
    tailbone: coccyx; breastbone: sternum; kneecap: patella; windpipe: trachea; aorta; adrenal gland: adrenal;
    pituitary gland: pituitary
""")
FINDINGS = _vocab("""
    lump: bump; mass; swelling: swollen, swelled; nodule; cyst; lesion; growth; tumor: tumour;
    pain: painful, hurt, hurting, ache, aching, sore, soreness; tenderness: tender; numbness: numb;
    tingling: tingle, pins and needles; weakness; stiffness: stiff; redness; rash;
    itching: itch, itchy; bruising: bruise, bruised; bleeding: bleed, bled;
    fever: feverish; chills; fatigue: tiredness, exhaustion;
    weight loss: losing weight, lost weight; weight gain: gaining weight, gained weight; night sweats;
    cough: coughing; shortness of breath: short of breath, breathless, breathlessness; wheezing: wheeze;
    palpitations; dizziness: dizzy, lightheaded; fainting: fainted, passed out; headache;
    nausea: nauseous; vomiting: vomit, vomited, throwing up; diarrhea: diarrhoea;
    constipation: constipated; heartburn; bloating: bloated; jaundice; seizure; tremor;
    fracture: fractured, broken bone; sprain: sprained; dislocation: dislocated; infection: infected;
    inflammation: inflamed; abscess; ulcer; wound; blister; scar; mole; wart; hernia;
    blood clot: clot; deformity; hair loss; blurred vision: blurry vision; vision loss; hearing loss;
    tinnitus; insomnia: trouble sleeping; memory loss; cramp: cramping; spasm; incontinence;
    difficulty swallowing: trouble swallowing; hoarseness: hoarse; edema: oedema, fluid retention
""")
QUALITIES = _vocab("""
    firm; soft; painless; movable: moveable; solid; cystic; calcified; benign; malignant;
    enlarged: enlargement;
    stable: unchanged, no change, not changed, hasn't changed, has not changed, same size
""")
COURSE = _vocab("""
    growing: grow, grew, grown, bigger, larger, enlarging, getting bigger, getting larger,
        increasing in size, increased in size;
    shrinking: shrink, shrunk, smaller, getting smaller;
    sudden onset: sudden, suddenly, abrupt, abruptly;
    gradual onset: gradual, gradually, slowly;
    worsening: worse, worsened, getting worse;
    improving: improved, getting better;
    persistent: persists, persisting, constant, constantly, won't go away, will not go away,
        hasn't gone away, has not gone away, not going away, doesn't go away, does not go away, still there;
    recurrent: recurring, recurs, recurrence, came back, comes back, coming back, keeps coming back;
    intermittent: comes and goes, on and off, off and on;
    chronic; acute; progressive: progressing, progression
""")
# Conditions, lab values and medicines: each can anchor a query on its own.
TOPICS = _vocab("""
    cancer: cancerous, malignancy; diabetes: diabetic; hypertension: high blood pressure; stroke;
    myocardial infarction: heart attack; heart failure; asthma; gout; lupus; eczema; shingles; pneumonia;
    sepsis; migraine; epilepsy; dementia; obesity: obese; COVID-19: covid, coronavirus; influenza: flu;
    allergy: allergic; pregnancy: pregnant; menopause; kidney stone; gallstone; concussion;
    ganglion cyst: ganglion; carpal tunnel syndrome: carpal tunnel; tennis elbow; frozen shoulder;
    trigger finger; sciatica; sleep apnea: apnea, apnoea; gastroesophageal reflux: acid reflux, reflux, gerd;
    irritable bowel syndrome: ibs; urinary tract infection: uti; deep vein thrombosis: dvt;
    pulmonary embolism: embolism; atrial fibrillation: afib; COPD: copd; HIV: hiv; multiple sclerosis;
    Parkinson disease: parkinson; Alzheimer disease: alzheimer; Crohn disease: crohn;
    Hashimoto thyroiditis: hashimoto; Raynaud phenomenon: raynaud; Dupuytren contracture: dupuytren;
    celiac disease: celiac, coeliac; rheumatoid arthritis: rheumatoid; hypothyroidism; hyperthyroidism;
    aneurysm; autism; anxiety; depression: depressed; ADHD: adhd; PTSD: ptsd; PCOS: pcos;
    ferritin; hemoglobin: haemoglobin; HbA1c: hba1c, a1c; glucose: blood sugar; cholesterol;
    LDL cholesterol: ldl; HDL cholesterol: hdl; triglyceride; creatinine; bilirubin; TSH: tsh; PSA: psa;
    white blood cell count: white blood cell, white cell count, wbc; platelet; sodium; potassium; calcium;
    magnesium; vitamin D; vitamin B12: b12; iron; INR: inr; troponin; uric acid; albumin; liver enzymes;
    testosterone; estrogen: oestrogen; cortisol; insulin; blood pressure; heart rate; bone density;
    body mass index: bmi;
    statin; corticosteroid: steroid; antibiotic; antidepressant; anticoagulant: blood thinner; aspirin;
    acetaminophen: paracetamol; opioid; vaccine: vaccination; contraceptive: birth control
""")
# Named conditions and procedures. Listed, not pattern-matched: surnames end in
# -itis, -oma, -gram and -emia too, and a name must never reach the query.
CONDITIONS = _vocab("""
    arthritis; osteoarthritis; tendinitis: tendonitis; bursitis; cellulitis; dermatitis; gastritis;
    colitis; hepatitis; pancreatitis; appendicitis; diverticulitis; bronchitis; sinusitis; tonsillitis;
    pharyngitis; laryngitis; meningitis; encephalitis; conjunctivitis; otitis; gingivitis; cystitis;
    prostatitis; nephritis; pyelonephritis; vasculitis; phlebitis; myocarditis; pericarditis;
    endocarditis; neuritis; fasciitis; tenosynovitis; synovitis; epicondylitis; costochondritis;
    osteomyelitis; mastitis; thyroiditis; uveitis; esophagitis: oesophagitis; cholecystitis; rhinitis;
    lymphadenitis; folliculitis; blepharitis; spondylitis; myositis; capsulitis;
    osteoporosis; scoliosis; stenosis; thrombosis; fibrosis; cirrhosis; sclerosis; atherosclerosis;
    endometriosis; sarcoidosis; tuberculosis; psychosis; necrosis; diverticulosis; hemochromatosis:
    haemochromatosis; amyloidosis; ketoacidosis; acidosis; kyphosis; spondylosis; mononucleosis;
    psoriasis; candidiasis;
    lipoma; sarcoma; osteosarcoma; chondrosarcoma; lymphoma; melanoma; carcinoma; adenocarcinoma;
    glaucoma; hematoma: haematoma; myeloma; fibroma; adenoma; fibroadenoma; glioma; glioblastoma;
    meningioma; neuroma; granuloma; mesothelioma; hemangioma: haemangioma; papilloma; schwannoma;
    enchondroma; osteoma; leiomyoma; seroma;
    anemia: anaemia; leukemia: leukaemia; ischemia: ischaemia; hyperglycemia: hyperglycaemia;
    hypoglycemia: hypoglycaemia; hyperkalemia; hypokalemia; hyponatremia; hypernatremia; hypercalcemia;
    hyperlipidemia; septicemia; bacteremia; thalassemia; polycythemia; hematuria: haematuria;
    proteinuria; dysuria;
    neuropathy; retinopathy; nephropathy; cardiomyopathy; myopathy; lymphadenopathy; encephalopathy;
    tendinopathy; radiculopathy; arthropathy; neuralgia; fibromyalgia; myalgia; arthralgia;
    splenomegaly; hepatomegaly; cardiomegaly; thrombocytopenia; neutropenia; leukopenia; osteopenia;
    sarcopenia; hyperplasia; dysplasia; metaplasia; atrophy; hypertrophy; dystrophy;
    hemorrhage: haemorrhage; hemorrhoid: haemorrhoid; polyp; calcification; effusion; fistula; fissure;
    bunion; cataract; goiter: goitre; angina; arrhythmia; bradycardia; tachycardia; hypotension;
    pneumothorax; emphysema; pleurisy; anaphylaxis; urticaria: hives; vertigo; syncope; varicose vein;
    appendectomy; cholecystectomy; hysterectomy; mastectomy; tonsillectomy; thyroidectomy;
    prostatectomy; lumpectomy; colectomy; nephrectomy; vasectomy; laminectomy; discectomy;
    tracheostomy; colostomy; ileostomy; craniotomy; laparotomy; arthroplasty: joint replacement;
    angioplasty; endoscopy; colonoscopy; arthroscopy; bronchoscopy; cystoscopy; laparoscopy;
    sigmoidoscopy; gastroscopy; colposcopy; mammogram: mammography; echocardiogram; angiogram:
    angiography; electromyography; chemotherapy; immunotherapy; radiotherapy; physiotherapy;
    psychotherapy; dialysis; transplant; prednisone; prednisolone; cortisone; hydrocortisone;
    dexamethasone; heparin; warfarin; metformin; levothyroxine; ibuprofen; naproxen; gabapentin;
    atorvastatin; rosuvastatin; simvastatin; pravastatin; lovastatin; pitavastatin; fluvastatin
""")
# Tests, treatments and generic words: they sharpen a query, never anchor one.
CONTEXT = _vocab("""
    MRI: mri, magnetic resonance; CT scan: cat scan, computed tomography; PET scan;
    ultrasound: sonogram, ultrasonography; radiograph: x-ray, x ray, xray, radiography; biopsy;
    contrast; ECG: ecg, ekg, electrocardiogram; surgery: surgical, operation; injection; aspiration: aspirated, drainage, drained;
    splint; physical therapy: physio; radiation therapy: radiation; injury: injured, trauma;
    genetic variant: variant, mutation; gene: genetic; pharmacogenomics: pharmacogenomic
""")
# Written in capitals only: the lower-case word means something else (or nothing).
CASE_SENSITIVE = {
    "CT": ("context", "CT scan"), "PET": ("context", "PET scan"),
    "ALT": ("topic", "ALT"), "AST": ("topic", "AST"), "CRP": ("topic", "C-reactive protein"),
    "ESR": ("topic", "ESR"), "BNP": ("topic", "BNP"), "ANA": ("topic", "antinuclear antibody"),
    "eGFR": ("topic", "eGFR"),
    **{g: ("topic", g) for g in (
        "BRCA", "BRCA1", "BRCA2", "KRAS", "NRAS", "BRAF", "EGFR", "HER2", "TP53", "PTEN", "ALK", "RET",
        "JAK2", "APOE", "MTHFR", "CFTR", "HFE", "LDLR", "MLH1", "MSH2", "PIK3CA",
        "CYP2C19", "CYP2D6", "CYP2C9", "VKORC1")},
}

# International nonproprietary name stems: the one thing matched by shape. They
# were coined to be unlike ordinary words, and no name or everyday word of seven
# letters or more ends in one. Stems that do collide are left out and their
# medicines listed above instead: "parin" and "isone" (surnames), "statin",
# "formin" and "pentin" (a dropped g: "understatin'", "performin'").
_DRUG_STEMS = ("mab", "tinib", "rafenib", "ciclib", "pril", "sartan", "olol", "azole", "cillin",
               "mycin", "cycline", "floxacin", "prazole", "tidine", "gliptin", "gliflozin", "glutide",
               "xaban", "lukast", "setron", "triptan", "zepam", "zolam", "oxetine", "profen", "coxib",
               "dronate", "dipine", "thiazide", "semide", "gabalin", "codone")
# Everyday phrases built on a body part or a clinical word: read as nothing.
_IDIOMS = ("eye on", "other hand", "at hand", "heads up", "head start", "rule of thumb", "knee jerk",
           "by heart", "at heart", "heart of", "face to face", "in contrast", "cold feet",
           "arm and a leg", "pain in the neck", "gut feeling")

_NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
                 "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
                 "few": "few", "several": "several", "couple": 2}
_UNITS = {"day": "day", "week": "week", "wk": "week", "month": "month", "year": "year", "yr": "year"}
_NEGATORS = frozenset({"no", "not", "non", "never", "without", "denies", "deny", "denied", "neither",
                       "nor", "cannot", "negative"})
# A negation ends at punctuation, at these words, and at "the lump" / "my knee":
# "I don't think the lump is growing" denies the growing, not the lump.
_CLAUSE_BREAKS = frozenset({"but", "however", "though", "although", "except", "yet",
                            "the", "this", "that", "these", "those", "my", "his", "her", "its",
                            "our", "your", "their"})
_NEGATION_REACH = 3  # words after a negator that it still covers ("no pain or numbness")
# "for a week", "a month ago", "for 10 years": a count of one written as a word,
# and any count of years, needs one of these beside it. "One day I noticed" and
# "twice a year" are not durations, and "45 years" on its own is an age.
_DURATION_CUE_BEFORE = frozenset({"for", "about", "around", "over", "past", "last", "within", "after",
                                  "nearly", "almost", "roughly", "approximately", "in", "since",
                                  "than", "least"})
_DURATION_CUE_AFTER = frozenset({"ago", "now"})
_MAX_YEARS = 89  # nobody's symptom is older; an age above it is an identifier in its own right
_NOT_A_DURATION_AFTER = frozenset({"every", "each", "per", "age", "aged"})
_BACK_BEFORE = frozenset({"my", "the", "his", "her", "their", "your", "mid", "middle"})

# Identifier-shaped text is removed before anything is read. The vocabulary is
# what keeps identifiers out of the query; this keeps a name that happens to be
# a body part ("Dr. Head") or an age ("45 years old") from being read as a term.
_SCRUB = (
    re.compile(r"\b(?:patient(?:\s+name)?|name|dob|date\s+of\s+birth|birth\s*date|mrn|"
               r"medical\s+record(?:\s+(?:number|id|no\.?))?|record\s+(?:id|number)|ssn|address|email|"
               r"phone|telephone|contact|account(?:\s+id)?|insurance(?:\s+id)?)\s*[:=#]\s*"
               r"[^;,\n]*?(?=[;,\n]|\.\s|\.?\Z)", re.I),  # the field's value, to the end of its sentence
    re.compile(r"\S+@\S+|https?://\S+|www\.\S+", re.I),
    re.compile(r"\b(?i:mr|mrs|ms|miss|mx|dr|prof)\.?\s+[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,3}"),
    re.compile(r"\b(?i:my\s+name\s+is|i\s+am\s+called|named|called)\s+[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,3}"),
    re.compile(r"\b\d{1,3}\s*-?\s*(?:years?|yrs?|y)\s*-?\s*old\b|\b\d{1,3}\s*(?:yo|y/o|y\.o\.)(?![a-z])|"
               r"\baged?\s*:?\s*\d{1,3}\b", re.I),
    re.compile(r"\b\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}\b"),
)
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:['\-][A-Za-z0-9]+)*|\d+|[.;:!?,()\n]")


def _phrase_table() -> tuple[dict[tuple[str, ...], tuple[str, str]], int]:
    table: dict[tuple[str, ...], tuple[str, str]] = {}
    for slot, vocab in (("site", SITES), ("finding", FINDINGS), ("quality", QUALITIES),
                        ("course", COURSE), ("topic", TOPICS), ("topic", CONDITIONS),
                        ("context", CONTEXT)):
        for canonical, variants in vocab.items():
            for phrase in (canonical, *variants):
                key = tuple(phrase.lower().split())
                table.setdefault(key, (slot, canonical))
    for phrase in _IDIOMS:
        table[tuple(phrase.split())] = ("idiom", "")
    return table, max(len(k) for k in table)


_PHRASES, _MAX_PHRASE = _phrase_table()


def _forms(word: str) -> tuple[str, ...]:
    """A lower-case word and its singular / non-possessive forms, most exact first."""
    w = word.lower()
    forms = [w]
    if w.endswith("'s"):
        w = w[:-2]
        forms.append(w)
    if len(w) > 3:
        if w.endswith("ies"):
            forms.append(w[:-3] + "y")
        if w.endswith("es"):
            forms.append(w[:-2])
        if w.endswith("s") and not w.endswith("ss"):
            forms.append(w[:-1])
    return tuple(dict.fromkeys(forms))


def _lookup(words: list[str]) -> tuple[str, str] | None:
    """A vocabulary entry for these words (the last one may be plural or possessive)."""
    head = tuple(w.lower() for w in words[:-1])
    for last in _forms(words[-1]):
        hit = _PHRASES.get(head + (last,))
        if hit:
            return hit
    return None


def _medicine(word: str) -> str | None:
    """A generic medicine name, recognised by its international stem."""
    if not word.isalpha() or not word.isascii():
        return None
    for form in _forms(word):
        if 7 <= len(form) <= 30 and form.endswith(_DRUG_STEMS):
            return form
    return None


# The medicines among the vocabulary's terms, every way each is written. The Swarm's answer gives no
# instruction about a medicine (deliberation.is_directive), and it knew a medicine only by the name in
# a Medications entry picked for that review: "stop taking metformin" about a medicine named in a visit
# note stayed in the answer (bug hunt 2026-11-24). Never used to build a query.
_MEDICINE_TERMS = ("statin", "corticosteroid", "antibiotic", "antidepressant", "anticoagulant", "aspirin",
                   "acetaminophen", "opioid", "insulin", "vaccine", "contraceptive", "chemotherapy",
                   "immunotherapy", "prednisone", "prednisolone", "cortisone", "hydrocortisone", "dexamethasone",
                   "heparin", "warfarin", "metformin", "levothyroxine", "ibuprofen", "naproxen", "gabapentin",
                   "atorvastatin", "rosuvastatin", "simvastatin", "pravastatin", "lovastatin", "pitavastatin",
                   "fluvastatin")
MEDICINES = frozenset(phrase.lower() for vocab in (TOPICS, CONDITIONS) for term in _MEDICINE_TERMS
                      if term in vocab for phrase in (term, *vocab[term]))
# Stems a question never shows the query (a surname or a dropped g can end in them, see _DRUG_STEMS),
# read only in a sentence that already tells the person to take, stop or change something.
_DIRECTIVE_STEMS = ("statin", "formin", "pentin", "parin", "isone")


def is_medicine(word: str) -> bool:
    """Is this one word a medicine: a generic name by its international stem, or a medicine of the
    vocabulary above? For the answer rule only (deliberation.is_directive), never for a query."""
    if _medicine(word):
        return True
    if not word.isalpha() or not word.isascii():
        return False
    return any(form in MEDICINES or (7 <= len(form) <= 30 and form.endswith(_DIRECTIVE_STEMS))
               for form in _forms(word))


def _duration(tokens: list[str], i: int) -> tuple[str, int] | None:
    """("3 months", tokens used) when a duration starts at token i."""
    tok = tokens[i].lower()
    if tok.isdigit():
        if len(tok) > 3 or int(tok) == 0:
            return None
        n: int | str = int(tok)
    elif tok in _NUMBER_WORDS:
        n = _NUMBER_WORDS[tok]
    else:
        return None
    j = i + 1
    if tok in ("a", "an") and j < len(tokens) and tokens[j].lower() in ("few", "couple"):
        n = _NUMBER_WORDS[tokens[j].lower()]
        j += 1
    if j < len(tokens) and tokens[j].lower() == "of" and tokens[j - 1].lower() == "couple":
        j += 1
    if j >= len(tokens):
        return None
    unit = next((_UNITS[f] for f in _forms(tokens[j]) if f in _UNITS), None)
    if unit is None:
        return None
    before = tokens[i - 1].lower() if i else ""
    after = tokens[j + 1].lower() if j + 1 < len(tokens) else ""
    if after == "old" or before in _NOT_A_DURATION_AFTER:  # an age or a frequency, not a time course
        return None
    cued = before in _DURATION_CUE_BEFORE or after in _DURATION_CUE_AFTER
    if tok in ("a", "an", "one") and n == 1 and not cued:
        return None
    if unit == "year" and (not cued or (isinstance(n, int) and n > _MAX_YEARS)):
        return None
    return f"{n} {unit}{'' if n == 1 else 's'}", j - i + 1


def _is_negator(tok: str) -> bool:
    t = tok.lower()
    return t in _NEGATORS or t.endswith("n't")


def clinical_terms(question: str) -> dict[str, list[str]]:
    """slot -> terms in the order the question names them (uncapped)."""
    found: dict[str, list[str]] = {slot: [] for slot, _ in _CAPS}
    if not isinstance(question, str):
        return found
    text = unicodedata.normalize("NFKC", question[:MAX_QUESTION_CHARS]).replace("\u2019", "'")
    text = "".join(c for c in text if c == "\n" or unicodedata.category(c) not in {"Cc", "Cf"})
    for pattern in _SCRUB:
        text = pattern.sub(" ; ", text)
    tokens: list[str] = []
    for tok in _TOKEN.findall(text):
        # "soft-tissue" is two words; "x-ray" and "covid-19" are vocabulary as written
        if "-" in tok and not _lookup([tok]):
            tokens.extend(part for part in tok.split("-") if part)
        else:
            tokens.append(tok)

    def add(slot: str, term: str) -> None:
        if term not in found[slot]:
            found[slot].append(term)

    i, negated = 0, 0
    while i < len(tokens):
        tok = tokens[i]
        if not tok[0].isalnum() or tok.lower() in _CLAUSE_BREAKS:
            negated = 0
            i += 1
            continue
        # the longest vocabulary phrase starting here (a phrase may begin with a
        # negator: "won't go away" is a time course, not a negation)
        match, used = None, 1
        for n in range(min(_MAX_PHRASE, len(tokens) - i), 0, -1):
            words = tokens[i:i + n]
            if all(w[0].isalnum() for w in words):
                match = _lookup(words)
                if match:
                    used = n
                    break
        if match is None:
            key = tok[:-2] if tok.endswith("'s") else tok
            match = CASE_SENSITIVE.get(key)
        if match is None and tok.lower() == "back":
            # "my back" is a body site; "back of my ankle" and "came back" are not
            before = tokens[i - 1].lower() if i else ""
            after = tokens[i + 1].lower() if i + 1 < len(tokens) else ""
            if before in _BACK_BEFORE and after != "of":
                match = ("site", "back")
        if match is None:
            duration = _duration(tokens, i)
            if duration:
                add("duration", duration[0])
                i += duration[1]
                negated = max(0, negated - duration[1])
                continue
            word = _medicine(tok)
            if word:
                match = ("topic", word)
        if match is None:
            if _is_negator(tok):  # "non-" denies one word, the others a short run
                negated = (1 if tok.lower() == "non" else _NEGATION_REACH) + 1
            negated = max(0, negated - 1)
            i += 1
            continue
        slot, term = match
        if slot == "idiom":
            pass
        elif slot == "site":
            # "5 feet tall" is a height
            if not (i and tokens[i - 1].isdigit() and term == "foot"):
                add(slot, term)
        elif not negated:
            add(slot, term)
        negated = max(0, negated - used)
        i += used
    return found


def focus_query(question: str) -> LitQuery:
    """The literature query for a case question, or an empty one when the
    question names nothing this module can anchor a search on."""
    found = clinical_terms(question)
    if not any(found[slot] for slot in _ANCHORS):
        return LitQuery("")
    terms: list[str] = []
    for slot, cap in _CAPS:
        for term in found[slot][:cap]:
            if term not in terms:
                terms.append(term)
    terms = terms[:MAX_TERMS]
    while len(" ".join(terms)) > MAX_QUERY_CHARS:
        terms.pop()
    return LitQuery(" ".join(terms), tuple(terms))
