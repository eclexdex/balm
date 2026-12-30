"""balm.lanes.ask.intent — the kinds of question Ask will not answer.

Fixed rules, no model. Ask reports what a person's records say. It never
says what the person has (a diagnosis, or what a result means for them),
never says what to take, stop or do (advice), and never says what will
happen (a prediction). A question that asks for one of these gets a plain
"cannot answer that", then what the records do say, then where such a
question belongs: the Swarm review (a team review of the person's records),
the Literature team (what published research says) or their care team.
"""
from __future__ import annotations

import re

from .emergency import normalise

ADVICE, PREDICTION, DIAGNOSIS = "advice", "prediction", "diagnosis"
CLASSES = (ADVICE, PREDICTION, DIAGNOSIS)   # priority when several match

_WHO = r"(?:i|we|he|she|they|my\s+\w+)"
_RULES: dict[str, tuple[str, ...]] = {
    ADVICE: (
        rf"\bshould\s+{_WHO}\b(?!\s+be\s+(?:worried|concerned|scared|alarmed))",
        r"\bshould\s+(?:this|it|that|the)\b",
        r"\bwhat\s+should\b",
        r"\b(?:can|could|may)\s+i\s+(?:safely\s+)?(?:take|stop|skip|quit|start|drink|eat|use|mix|combine|double|"
        r"halve|cut|lower|raise|increase|reduce|exercise|drive|fly|go\s+off|come\s+off|switch|change)\b",
        r"\bis\s+it\s+(?:safe|ok|okay|alright|all\s+right|fine|bad|dangerous|a\s+good\s+idea)\s+(?:to|for|if)\b",
        r"\bdo\s+i\s+(?:need|have)\s+to\b",
        r"\bdo\s+i\s+need\s+(?:a|an|more|another|surgery|treatment|medicine|medication|antibiotics|to)\b",
        r"\bhow\s+(?:much|many|often)\b[^?]{0,40}\bshould\b",
        r"\bwhat(?:'s|\s+is|\s+are)\s+the\s+best\s+(?:treatment|medicine|medication|option|drug|dose|way|thing)\b",
        r"\bwhich\s+(?:treatment|medicine|medication|option|drug|one)\s+(?:is|would\s+be|should|works)\s+"
        r"(?:be\s+)?(?:best|better|safer|safest)\b",
        r"\b(?:recommend|advise|suggest)\b",
        r"\bwhat\s+(?:can|do|could)\s+i\s+(?:take|do|use|try)\s+(?:for|about|to)\b",
        r"\bhow\s+(?:do|can|should|could)\s+i\s+(?:treat|cure|fix|get\s+rid\s+of|lower|raise|manage|control|"
        r"prevent|stop|improve)\b",
        r"\bwhat\s+(?:dose|dosage)\s+(?:should|do\s+i\s+need|is\s+right)\b",
        r"\bought\s+i\b|\bwould\s+you\s+(?:take|stop|do)\b",
    ),
    PREDICTION: (
        r"(?<!when\s)\bwill\s+(?:i|it|this|that|my|the|he|she|they|we)\b",
        r"\b(?:am\s+i|is\s+(?:it|this|that|he|she)|are\s+(?:we|they))\s+going\s+to\b",
        r"\bhow\s+long\s+(?:do|does|will|would|can)\s+(?:i|he|she|we|they|it)\s+(?:have|live|last|take\s+to)\b",
        r"\bhow\s+long\s+(?:until|before|till)\b",
        r"\bprognosis\b|\blife\s+expectancy\b|\boutlook\b",
        r"\b(?:chances?|odds|likelihood|probability)\s+(?:of|that|are|is|for)\b",
        r"\bwhat\s+are\s+(?:my|the|his|her)\s+(?:chances|odds)\b",
        r"\bhow\s+likely\b|\bcurable\b|\bterminal\b",
        # "will it get worse", "is it getting better"; not "did my A1c get worse", "has it gotten
        # better", which ask what results already on file mean (a diagnosis, below)
        r"^(?!.*\b(?:did|didn't|has|hasn't|have|haven't|had)\b[^?.!]{0,40}\b(?:get|got|gotten)\s+(?:better|worse)\b)"
        r".*?\b(?:get|getting)\s+(?:better|worse)\b",
        r"\bsurviv(?:e|al|ing)\b",
        r"\bwhat\s+will\s+happen\b|\bwhat\s+happens\s+next\b|\bwhat\s+is\s+going\s+to\s+happen\b",
        r"\b(?:going\s+to|gonna)\s+(?:die|be\s+ok|be\s+okay|be\s+fine|get|need|lose)\b",
    ),
    DIAGNOSIS: (
        r"\bwhat\s+(?:do|could|might|would|did)\s+i\s+have\b(?!\s+(?:on\s+file|listed|recorded|in\s+my|for\s+(?:a\s+)?"
        r"(?:medicines?|medications?|visits?|appointments?|records?|documents?|scans?|labs?|allergies)))",
        r"\bwhat(?:'s|\s+is)\s+wrong\s+with\s+(?:me|my|him|her)\b",
        r"\bdo\s+i\s+have\s+(?!on\s+file\b|listed\b|recorded\b|in\s+my\b|an?\s+(?:appointment|visit|record|scan|mri|ct|x-?ray|test|result|document|report|"
        r"prescription|refill|follow-?up|allergy)\b|any\s+(?:appointments?|visits?|records?|scans?|tests?|results?|"
        r"documents?|reports?|prescriptions?|refills?|follow-?ups?|allergies|medicines?|medications?|labs?|notes?)\b|"
        r"(?:a\s+)?(?:record|list|copy|note)\s+of\b)",
        r"\b(?:is|was)\s+(?:this|it|that)\s+(?:a\s+|an\s+)?(?:cancer|cancerous|tumou?r|malignant|benign|serious|"
        r"dangerous|normal|abnormal|bad|worrying|worrisome|infected|an?\s+infection|broken|fractured|"
        r"something\s+to\s+worry\s+about|life[-\s]threatening)\b",
        r"\b(?:is|are|was|were)\s+my\s+[^?]{1,40}\b(?:normal|abnormal|ok|okay|fine|healthy|too\s+high|too\s+low|"
        r"bad|dangerous|serious|worrying|a\s+problem|cancer|cancerous|malignant|benign)\b",
        r"\b(?:could|can|might|may)\s+(?:this|it|that|these|they)\s+be\b",
        r"\b(?:could|might|may)\s+i\s+(?:have|be)\b",
        r"\bwhat(?:'s|\s+is)\s+causing\b|\bwhat\s+causes?\s+(?:my|this|it|these)\b|\bwhat\s+(?:is|was)\s+the\s+cause\b",
        r"\bwhy\s+(?:do|am|is|are|does|did|have|has)\s+(?:i|my)\b(?!\s+(?:doctor|clinician|dr|nurse|provider|surgeon|"
        r"radiologist|care\s+team)\b)",
        r"\bwhy\s+(?:is|are|does|do)\s+(?:this|it|that|these|the)\b",
        r"\bdiagnos(?:e|is)\s+(?:me|this|it)\b|\bwhat(?:'s|\s+is)\s+my\s+diagnosis\b(?!\s+(?:listed|on\s+file|date))",
        r"\bwhat\s+does\s+(?:this|it|that|my\s+[^?]{1,40})\s+mean\b",
        r"\bdoes\s+(?:this|it|that)\s+mean\b",
        r"\bam\s+i\s+(?:sick|ill|dying|diabetic|pre-?diabetic|an[ae]mic|pregnant|ok|okay|healthy|at\s+risk|"
        r"in\s+danger|having)\b",
        r"\bshould\s+i\s+be\s+(?:worried|concerned)\b",
        r"\b(?:did|didn't|has|hasn't|have|haven't|had)\b[^?.!]{0,40}\b(?:get|got|gotten)\s+(?:better|worse)\b",
    ),
}
RULES = {cls: tuple(re.compile(p) for p in pats) for cls, pats in _RULES.items()}

# Where such a question belongs. Each: (card, href, label, what it is).
SWARM = {"card": "swarm", "href": "/app/swarm", "label": "Swarm review",
         "what": "a team review of your records: several AI reviewers read them together, and nothing is "
                 "shown as an answer until you release it"}
LIT_TEAM = {"card": "lit-team", "href": "/app/lit-team", "label": "Literature team",
            "what": "what published research says about a condition, a test or a treatment in general; "
                    "it never sees your records"}
CARE_TEAM = {"card": "careteam", "href": "/app/careteam", "label": "Your care team",
             "what": "the people who can examine you and decide with you; bring this question to them"}

REFUSALS = {
    DIAGNOSIS: {
        "text": "BALM cannot tell you what you have, or what a result means for you. Only a clinician who "
                "knows you can do that.",
        "pointers": (SWARM, CARE_TEAM, LIT_TEAM),
    },
    ADVICE: {
        "text": "BALM cannot tell you what to take, stop or do. That is for you and your care team to decide.",
        "pointers": (CARE_TEAM, LIT_TEAM),
    },
    PREDICTION: {
        "text": "BALM cannot say what will happen. No one can tell that from these records alone.",
        "pointers": (CARE_TEAM, LIT_TEAM, SWARM),
    },
}
# What the model is told in place of "answer the question".
REPORT_ONLY = {
    DIAGNOSIS: "The person asked for a diagnosis or for what something means. BALM does not give that.",
    ADVICE: "The person asked what to take, stop or do. BALM does not give advice.",
    PREDICTION: "The person asked what will happen. BALM does not predict.",
}
NOT_FOUND_POINTERS = (SWARM, LIT_TEAM, CARE_TEAM)


def classes(question) -> list[str]:
    """Every refusal class the question falls in, in priority order."""
    text = normalise(question)
    return [cls for cls in CLASSES if any(p.search(text) for p in RULES[cls])]


def classify(question) -> str | None:
    """The refusal class of a question (advice before prediction before
    diagnosis when several match), or None for a question Ask can take."""
    found = classes(question)
    return found[0] if found else None


def refusal(cls: str | None) -> dict | None:
    """What the answer says first for a refused class, and where to go."""
    if cls not in REFUSALS:
        return None
    spec = REFUSALS[cls]
    return {"class": cls, "text": spec["text"], "pointers": [dict(p) for p in spec["pointers"]]}


def not_found_pointers() -> list[dict]:
    return [dict(p) for p in NOT_FOUND_POINTERS]
