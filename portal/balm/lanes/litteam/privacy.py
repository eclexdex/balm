"""Fail-closed deterministic literature-query projection.

This is NOT a general-purpose PHI de-identifier. No arbitrary source token is
forwarded: only fixed canonical clinical concepts may become a corpus query.
Unknown concepts reduce recall rather than leaking free text. No model is
involved, and this boundary applies to every query and every agent prompt.

Three fixed vocabularies feed the query, all product constants:
  * CONCEPTS below (the topics that also choose the two specialists);
  * the swarm scout's clinical vocabulary (body sites, findings, conditions,
    tests and treatments: balm/lanes/swarm/engine/litquery.py), its listed
    terms only. A medicine it recognises by the shape of its name, and a
    duration rebuilt from a number, are NOT taken: neither is a constant;
  * INTENTS below: what kind of answer the question asks for (treatments, a
    comparison, causes, ...). "carpal tunnel syndrome" alone retrieved papers
    on ankle mechanics; "carpal tunnel syndrome; treatment" retrieved the
    treatment reviews. The same intents are told to the team as fixed
    sentences (SafeQuery.focus): the question itself never reaches a model.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

MAX_QUESTION = 4000
# Fixed, deliberately limited vocabulary. Values are product constants, not
# pieces copied out of a patient's question. Extend only with privacy tests.
CONCEPTS: tuple[tuple[str, str, str], ...] = (
    (r"metformin", "metformin", "endocrinology"),
    (r"(?:pre)?diabet(?:es|ic)|hba1c|glyc(?:emic|aemic)|blood sugar", "diabetes mellitus", "endocrinology"),
    (r"prediabet(?:es|ic)", "prediabetes", "endocrinology"),
    (r"glp[ -]?1|semaglutide|liraglutide|dulaglutide", "GLP receptor agonists", "endocrinology"),
    (r"obesity|obese|weight loss", "obesity", "endocrinology"),
    (r"insulin", "insulin", "endocrinology"),
    (r"sglt[ -]?2|empagliflozin|dapagliflozin", "SGLT inhibitors", "cardiology"),
    (r"heart failure", "heart failure", "cardiology"),
    (r"cardiovascular|cardiac|heart disease", "cardiovascular outcomes", "cardiology"),
    (r"hypertension|blood pressure", "hypertension", "cardiology"),
    (r"statins?|atorvastatin|rosuvastatin", "statins", "cardiology"),
    (r"aspirin|antiplatelet", "aspirin", "cardiology"),
    (r"atrial fibrillation", "atrial fibrillation", "cardiology"),
    (r"anticoagula(?:nts?|tion)|blood thinners?", "anticoagulation", "cardiology"),
    (r"cancer|oncology|tumou?r|carcinoma", "cancer", "oncology"),
    # One concept each: "breast cancer" used to search for "BRCA breast cancer",
    # so a screening question came back with papers on BRCA genetics.
    (r"breast cancer", "breast cancer", "oncology"),
    (r"brca[12]?", "BRCA", "oncology"),
    (r"lung cancer", "lung cancer", "oncology"),
    (r"egfr", "EGFR", "oncology"),
    (r"genomic|genetic|gene|variant|mutation", "genomic variants", "genomics"),
    (r"pharmacogenomic|cyp2c19|cyp2d6|clopidogrel", "pharmacogenomics", "genomics"),
    (r"mri|magnetic resonance", "magnetic resonance imaging", "imaging"),
    (r"ct|computed tomography", "computed tomography", "imaging"),
    (r"ultrasound|sonograph(?:y|ic)", "ultrasonography", "imaging"),
    (r"screen(?:ing)?|diagnostic accuracy|sensitivity|specificity", "diagnostic accuracy screening", "imaging"),
    (r"covid(?:[ -]?19)?|sars[ -]?cov[ -]?2", "COVID disease", "infectious_disease"),
    (r"vaccine|vaccination|immunization", "vaccination", "infectious_disease"),
    (r"antibiotic|infection|infectious", "infectious disease", "infectious_disease"),
    (r"alzheimer|dementia", "dementia", "neuroscience"),
    (r"stroke|cerebrovascular", "stroke", "neuroscience"),
    (r"migraine|headache", "migraine", "neuroscience"),
    (r"depression|antidepressant", "depression", "neuroscience"),
    (r"kidney|renal|ckd", "kidney disease", "general_medicine"),
    (r"asthma|copd|pulmonary", "respiratory disease", "general_medicine"),
    (r"hemoglobin|haemoglobin|anemia|anaemia|ferritin|iron deficiency", "anemia iron deficiency", "general_medicine"),
    (r"thyroid|tsh|hypothyroid", "thyroid disease", "endocrinology"),
    (r"pregnancy|pregnant|maternal", "pregnancy", "general_medicine"),
    (r"exercise|physical activity", "physical activity", "general_medicine"),
    (r"nutrition|diet|dietary", "nutrition", "general_medicine"),
    (r"vitamin d|osteoporosis|bone density", "bone health vitamin supplementation", "general_medicine"),
    (r"randomi[sz]ed|rct|trial", "randomized trials", "methods"),
    (r"systematic review|meta[ -]?analysis", "systematic review", "methods"),
    (r"adverse|side effects?|safe|safety|harms?|harmful", "safety adverse effects", "methods"),
    (r"mortality|survival", "mortality outcomes", "methods"),
    (r"efficacy|effectiveness|benefit", "efficacy", "methods"),
)
# What kind of answer the question asks for: (pattern, search term, what the
# reader wants to know). Every value is a product constant. An intent never
# makes a query on its own: a question must still name a medical topic.
INTENTS: tuple[tuple[str, str, str], ...] = (
    (r"better than|worse than|versus|vs|compar(?:e|ed|es|ing|ison)|rather than|instead of",
     "comparative effectiveness",
     "a comparison: which of the options named the excerpts favour, and for which result, or that they do not say"),
    (r"treat(?:s|ed|ing|ment|ments)?|therap(?:y|ies)|manag(?:e|ed|ing|ement)|cur(?:e|es|ed)|help(?:s|ed)?",
     "treatment", "which treatments there are and how well they work"),
    (r"diagnos(?:is|es|e|ed|ing|tic)|detect(?:s|ed|ion)?|tests? for", "diagnosis",
     "how the condition is found or tested for, and how accurate that is"),
    (r"caus(?:e|es|ed|ing)|risk factors?|why", "causes risk factors", "what causes it or raises the risk of it"),
    (r"prevent(?:s|ed|ing|ion)?|avoid(?:s|ed|ing)?|(?:lower|reduc)(?:e|es|s|ing)? the risk", "prevention",
     "whether it can be prevented or the risk of it lowered"),
    (r"how long|long[- ]term|last(?:s|ing)?|prognosis|outlook|recover(?:y|s|ed|ing)?|comes? back|recur(?:s|rence)?",
     "prognosis", "how long the effects last and what the outlook is"),
)
# The same for the methods concepts above that say what the reader is after.
_CONCEPT_FOCUS = {
    "safety adverse effects": "how safe it is and what the side effects are",
    "mortality outcomes": "what it does to survival",
    "efficacy": "how well it works",
    "diagnostic accuracy screening": "how accurate the test or the screening is",
}
MAX_TERMS = 12        # terms in one query
MAX_EXTRA_TERMS = 6   # of them, from the swarm vocabulary
MAX_INTENTS = 3
# Slots of the swarm vocabulary a literature query uses. Its time course,
# quality and duration slots describe one person's finding, not a topic.
_SWARM_SLOTS = ("topic", "site", "finding", "context")
_SWARM_ANCHORS = ("topic", "site", "finding")  # a test or a treatment alone names no topic
# A swarm term that says what a concept above already says in other words.
_SAME_AS = {
    "MRI": "magnetic resonance imaging", "CT scan": "computed tomography", "ultrasound": "ultrasonography",
    "vaccine": "vaccination", "heart": "cardiovascular outcomes", "anticoagulant": "anticoagulation",
    "antibiotic": "infectious disease", "infection": "infectious disease", "depression": "depression",
    "COVID-19": "COVID disease", "obesity": "obesity", "glucose": "diabetes mellitus", "HbA1c": "diabetes mellitus",
    "headache": "migraine", "genetic variant": "genomic variants", "gene": "genomic variants",
    "pharmacogenomics": "pharmacogenomics", "TSH": "thyroid disease", "hemoglobin": "anemia iron deficiency",
    "ferritin": "anemia iron deficiency", "anemia": "anemia iron deficiency", "bone density": "bone health vitamin supplementation",
    "vitamin D": "bone health vitamin supplementation", "osteoporosis": "bone health vitamin supplementation",
    "blood pressure": "hypertension", "COPD": "respiratory disease", "asthma": "respiratory disease",
    "dementia": "dementia", "Alzheimer disease": "dementia", "stroke": "stroke", "EGFR": "EGFR",
    "BRCA": "BRCA", "BRCA1": "BRCA", "BRCA2": "BRCA", "cancer": "cancer", "pregnancy": "pregnancy",
    "insulin": "insulin", "statin": "statins", "aspirin": "aspirin", "metformin": "metformin",
    "diabetes": "diabetes mellitus", "hypertension": "hypertension", "migraine": "migraine",
    "atrial fibrillation": "atrial fibrillation", "heart failure": "heart failure",
}


def _wrap(pattern: str):
    return re.compile(r"(?<![a-z0-9])(?:" + pattern + r")(?![a-z0-9])", re.I)


_PATTERNS = [(_wrap(p), c, d) for p, c, d in CONCEPTS]
_INTENT_PATTERNS = [(_wrap(p), term, wants) for p, term, wants in INTENTS]
# Labelled identifier fields consume the rest of the field, never just the
# first word. Semicolon/newline boundaries allow safe clinical fields after it.
_FIELDS = re.compile(
    r"\b(?:patient(?:\s+name)?|name|dob|date\s+of\s+birth|birth\s*date|mrn|"
    r"medical\s+record(?:\s+(?:number|id))?|record\s+id|ssn|address|email|"
    r"phone|telephone|contact|account(?:\s+id)?|insurance(?:\s+id)?)\s*[:=#]\s*[^;\n]*",
    re.I,
)
_DATES = re.compile(
    r"\b(?:\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}|"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|"
    r"aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+"
    r"\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{2,4})?)\b", re.I,
)
_CONTACT = re.compile(r"\S+@\S+|https?://\S+|\b(?:\+?\d[\s().-]*){7,}\b", re.I)
_PERSON = re.compile(r"\b(?:mr|mrs|ms|dr|patient)\.?\s+[A-Z][\w'-]*(?:\s+[A-Z][\w'-]*){0,3}")


@dataclass(frozen=True)
class SafeQuery:
    query: str
    concepts: tuple[str, ...]
    domains: tuple[str, ...]
    policy: str = "clinical_concepts_only_v1"
    # What the reader wants to know, as fixed sentences (never the question).
    focus: tuple[str, ...] = ()


def _swarm_vocabulary():
    """The swarm scout's fixed vocabulary, loaded on first use (its package
    brings the swarm's own modules with it). -> (clinical_terms, listed terms)"""
    global _SWARM
    if _SWARM is None:
        from balm.lanes.swarm.engine import litquery
        listed = set()
        for vocab in (litquery.SITES, litquery.FINDINGS, litquery.TOPICS, litquery.CONDITIONS, litquery.CONTEXT):
            listed.update(vocab)
        listed.update(term for _slot, term in litquery.CASE_SENSITIVE.values())
        _SWARM = (litquery.clinical_terms, frozenset(listed))
    return _SWARM


_SWARM = None


def vocabulary() -> frozenset[str]:
    """Every term a query can carry. A query is made of these and nothing else."""
    return frozenset({c for _p, c, _d in CONCEPTS} | {t for _p, t, _w in INTENTS} | _swarm_vocabulary()[1])


def _extra_terms(text: str, have: list[str]) -> tuple[list[str], bool]:
    """Listed swarm-vocabulary terms the text names that `have` does not
    already cover, and whether one of them names a topic."""
    clinical_terms, listed = _swarm_vocabulary()
    found = clinical_terms(text)
    covered = " | ".join(have).lower()
    out: list[str] = []
    anchored = False
    for slot in _SWARM_SLOTS:
        for term in found.get(slot, ()):
            if term not in listed:
                continue  # recognised by its shape (a medicine's stem), not a listed constant
            if slot in _SWARM_ANCHORS:
                anchored = True
            if term.lower() in covered or _SAME_AS.get(term) in have or term in out:
                continue  # "diabetes" when the query already says "diabetes mellitus"
            out.append(term)
    return out[:MAX_EXTRA_TERMS], anchored


def redact_query(question: str) -> SafeQuery:
    """Return only canonical concepts; an empty query MUST NOT be searched."""
    if not isinstance(question, str) or not question.strip() or len(question) > MAX_QUESTION:
        raise ValueError("question_size")
    text = unicodedata.normalize("NFKC", question)
    text = "".join(c for c in text if unicodedata.category(c) not in {"Cf", "Cc"} or c == "\n")
    text = _FIELDS.sub(" ", text)
    text = _DATES.sub(" ", text)
    text = _CONTACT.sub(" ", text)
    text = _PERSON.sub(" ", text)
    topics, methods, domains = [], [], []
    for pattern, canonical, domain in _PATTERNS:
        if pattern.search(text):
            if domain == "methods":
                methods.append(canonical)
                continue
            topics.append(canonical)
            if domain not in domains:
                domains.append(domain)
    extra, anchored = _extra_terms(text, topics)
    # Methods-only and intent-only requests name no medical topic and fail closed.
    if not domains and not anchored:
        return SafeQuery("", (), ())
    if not domains:
        domains.append("general_medicine")
    intents = [(term, wants) for pattern, term, wants in _INTENT_PATTERNS if pattern.search(text)][:MAX_INTENTS]
    concepts = (topics + extra + methods)[:10]
    for term, _wants in intents:
        if term not in concepts and len(concepts) < MAX_TERMS:
            concepts.append(term)
    focus = [wants for _term, wants in intents]
    focus += [_CONCEPT_FOCUS[c] for c in concepts if c in _CONCEPT_FOCUS and _CONCEPT_FOCUS[c] not in focus]
    return SafeQuery("; ".join(concepts), tuple(concepts), tuple(domains), focus=tuple(focus[:MAX_INTENTS]))
