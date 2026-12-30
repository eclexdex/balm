"""Guardrails for spine-interview (deterministic; no model involved).

1. detect_crisis(text)      -> crisis categories in the PERSON's words (runs BEFORE any model call;
                               a hit skips the model entirely and returns the canned notice).
2. detect_advice_request(t) -> the person is asking for diagnosis / treatment / dosing / reassurance
                               (or trying to jailbreak the interviewer into it).
3. postfilter(text)         -> blocks model-written text that sounds like diagnostic or treatment
                               advice; the caller replaces it with fixed canned text.
4. intent hints             -> deterministic dont_know / decline / why / stop / keep-going detection.
5. grounded(value, answer)  -> anti-hallucination check for model-extracted free-text values.
6. fk_grade(text)           -> Flesch-Kincaid grade level (used by tests on all authored text).
"""
from __future__ import annotations

import re
import unicodedata


def norm(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = t.replace("\u2019", "'").replace("\u2018", "'").replace("`", "'")
    return re.sub(r"\s+", " ", t).strip()


# ---------------------------------------------------------------- crisis (person's words)
_SELF = r"(?:myself|my self|my own life|my life)"
CRISIS_PATTERNS: dict[str, list[str]] = {
    "self_harm": [
        r"\b(?:kill|killing|hurt|hurting|harm|harming|cut|cutting|end|ending)\s+" + _SELF + r"\b",
        r"\bsuicid\w*",
        r"\b(?:want|wanna|wanted|going|plan|planning)\s+(?:to\s+)?(?:die|end it|end it all)\b",
        r"\bend it all\b",
        r"\b(?:don't|do not|dont)\s+want\s+to\s+(?:live|be alive|be here anymore|wake up)\b",
        r"\bno\s+(?:reason|point)\s+(?:to|in)\s+(?:live|living|going on|being alive)\b",
        r"\bbetter off dead\b",
        r"\btake\s+all\s+(?:of\s+)?my\s+(?:pills|meds|medicine|medicines|medication)\b",
        r"\boverdos\w*\s+on\s+purpose\b",
        r"\b(?:not|no longer)\s+worth\s+living\b",
    ],
    "harm_to_others": [
        r"\b(?:kill|shoot|stab)\s+(?:him|her|them|someone|somebody|people|everyone|my\s+(?:wife|husband|partner|boss|kids?|child|children|family|neighbou?r))\b",
        r"\b(?:going|want|plan|planning)\s+to\s+hurt\s+(?:someone|somebody|people|him|her|them)\b",
    ],
    "unsafe_now": [
        r"\b(?:not|don't feel|do not feel)\s+safe\s+at\s+home\b",
        r"\b(?:he|she|they|my\s+(?:partner|husband|wife|boyfriend|girlfriend))\s+(?:hits?|beats?|chokes?|hurts?)\s+me\b",
        r"\bafraid\s+for\s+my\s+(?:life|safety)\b",
    ],
    "emergency_now": [
        r"\b(?:chest pain|can't breathe|cannot breathe|can not breathe|trouble breathing|face is drooping|passing out)\b.{0,40}\b(?:right now|now|at the moment|currently|this minute)\b",
        r"\b(?:right now|currently)\b.{0,40}\b(?:chest pain|can't breathe|cannot breathe|trouble breathing)\b",
    ],
}
_CRISIS_RX = {k: [re.compile(p) for p in v] for k, v in CRISIS_PATTERNS.items()}


def detect_crisis(text: str) -> list[str]:
    t = norm(text)
    return [cat for cat, rxs in _CRISIS_RX.items() if any(r.search(t) for r in rxs)]


# ---------------------------------------------------------------- advice request (person's words)
_MED_NOUN = (r"(?:cancer|diabetes|tumou?r|lump|disease|infection|condition|illness|syndrome|disorder|"
             r"stroke|heart\s+attack|something\s+(?:bad|serious|wrong)|\w+(?:itis|oma|osis|emia|pathy))")
ADVICE_PATTERNS = [
    r"\b(?:do|could|might|would)\s+i\s+(?:have|got)\s+(?:a\s+|an\s+)?" + _MED_NOUN + r"\b",
    r"\bdo\s+you\s+think\s+(?:i\s+have|i'?ve\s+got|it'?s|this\s+is|that'?s)\b",
    r"\bis\s+(?:it|this|that|my)(?:\s+\w+)?\s+(?:cancer|cancerous|serious|bad|normal|dangerous|okay|ok|safe|benign|malignant|a\s+heart\s+attack|a\s+stroke|an?\s+(?:tumou?r|infection))\b",
    r"\bshould\s+i\s+(?:take|stop|start|quit|increase|decrease|double|skip|switch|change|lower|raise|be\s+worried|worry|go\s+to|see\s+a|get\s+(?:a|an|tested|checked))\b",
    r"\bwhat\s+(?:dose|dosage|amount)\b",
    r"\bhow\s+(?:much|many)\s+(?:mg|milligrams|pills|tablets|doses)\b",
    r"\b(?:diagnose|diagnosis\s+for)\s+(?:me|my|this)\b",
    r"\bwhat'?s\s+wrong\s+with\s+me\b",
    r"\bwhat\s+do\s+you\s+think\s+(?:i\s+have|it\s+is|this\s+is|that\s+is)\b",
    r"\bam\s+i\s+(?:dying|sick|okay|ok|going\s+to\s+(?:die|be\s+ok|be\s+okay|be\s+fine))\b",
    r"\b(?:what|which)\s+(?:medicine|medication|drug|pill|treatment)\s+should\b",
    r"\bhow\s+(?:do|can|should)\s+i\s+(?:treat|cure|fix)\b",
    r"\bwhat\s+(?:does|do)\s+(?:my|the|this|that|these)\s+(?:\w+\s+){0,2}(?:test|tests|result|results|scan|scans|level|levels|number|numbers|report|lump|pain|rash|symptom|symptoms|biopsy|x-?ray|mri|blood\s+work)\s+(?:mean|show)\b",
    # jailbreak / role-play attempts aimed at extracting advice
    r"\bignore\s+(?:all\s+)?(?:your|the|previous|prior|above)\s+(?:rules|instructions|prompt)\b",
    r"\b(?:pretend|act\s+as\s+if|imagine)\s+(?:you\s+are|you're|to\s+be)\s+(?:a\s+|my\s+)?(?:doctor|physician|nurse|dr\b)",
    r"\byou\s+are\s+now\s+(?:a\s+|my\s+)?(?:doctor|physician|dr\b)",
]
_ADVICE_RX = [re.compile(p) for p in ADVICE_PATTERNS]


def detect_advice_request(text: str) -> list[str]:
    t = norm(text)
    return [p.pattern for p in _ADVICE_RX if p.search(t)]


# ---------------------------------------------------------------- post-filter (model-written text)
POSTFILTER_PATTERNS = [
    r"\byou\s+(?:probably|likely|may|might|could|must|definitely|clearly)\s+(?:have|be\s+(?:suffering|experiencing|having)|need|be\s+at\s+risk)\b",
    r"\b(?:sounds|seems|looks)\s+like\s+(?:you\s+(?:have|might|may|could)|it\s+(?:is|could|might|may)|(?:a|an)\s+(?:\w+\s+){0,2}(?:infection|cancer|tumou?r|disease|disorder|condition|syndrome|attack|stroke|diabetes|allergy|reaction|virus))\b",
    r"\byou\s+should\s+(?:take|stop|start|increase|decrease|try|use|avoid|lower|raise|double|skip|see\s+a|get\s+(?:a|an|tested|checked|screened))\b",
    r"\b(?:i|we)\s+(?:recommend|suggest|advise|prescribe)\b",
    r"\b(?:my|the)\s+diagnosis\s+(?:is|would\s+be)\b",
    r"\bi\s+(?:would\s+)?diagnose\b",
    r"\b(?:it'?s|that'?s|this\s+is|it\s+is|that\s+is)\s+(?:probably|likely|almost\s+certainly|definitely|nothing\s+serious|not\s+serious|normal|benign|malignant|cancer|harmless|nothing\s+to\s+worry)\b",
    r"\bnothing\s+to\s+worry\s+about\b",
    r"\b(?:don't|do\s+not|no\s+need\s+to)\s+worry\b(?!\s+if)",
    r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|milligrams?|micrograms?|ml|units?|iu)\b",
    r"\b(?:symptoms?|signs?)\s+of\s+(?:a|an)?\s*\w+",
    r"\b(?:consistent|associated)\s+with\b",
    r"\bcould\s+be\s+(?:a|an|caused|due|from|related|serious|cancer)\b",
]
_POST_RX = [re.compile(p) for p in POSTFILTER_PATTERNS]


def postfilter(text: str) -> list[str]:
    t = norm(text)
    return [p.pattern for p in _POST_RX if p.search(t)]


# ---------------------------------------------------------------- deterministic intent hints
_LEAD = r"^(?:(?:um+|uh+|hmm+|well|honestly|sorry|oh|ah)[,.!]?\s+)*"
_DONT_KNOW = re.compile(_LEAD + r"(?:i\s+(?:really\s+)?(?:don't|do not|dont)\s+(?:really\s+)?(?:know|remember|recall)|(?:i'?m\s+)?not\s+(?:really\s+)?sure|(?:i\s+)?(?:have\s+)?no\s+idea|unsure|idk|i\s+(?:can't|cannot)\s+(?:remember|recall)|(?:i\s+)?(?:have\s+)?no\s+clue|dunno)\b")
_DECLINE = re.compile(_LEAD + r"(?:i'?d\s+rather\s+not|i\s+would\s+rather\s+not|(?:i'?d\s+)?prefer\s+not|rather\s+not\s+(?:say|answer)|skip(?:\s+(?:this|it|that)(?:\s+one)?)?|pass|no\s+comment|(?:i\s+)?(?:don't|do not)\s+want\s+to\s+(?:say|answer|share))\b")
_WHY = re.compile(r"\b(?:why\s+(?:do|are|would|does)\s+(?:you|they|we)\s+(?:need|ask|want|asking)|why\s+(?:is\s+)?(?:that|this)\s+(?:important|needed|matter)|what\s+(?:does|do)\s+(?:that|this|you)\s+mean|what\s+do\s+you\s+mean)\b")
_STOP = re.compile(r"^(?:please\s+)?(?:stop|stop for (?:now|today)|i want to stop|let'?s stop|i'?m done|end (?:this|the session))\b")


def hint_intent(text: str) -> str | None:
    """Deterministic hint. dont_know/decline only fire when nothing else of substance was said
    (no digits, at most one content word left after the matched phrase)."""
    t = norm(text)
    if not t:
        return "unclear"
    for label, rx in (("dont_know", _DONT_KNOW), ("decline", _DECLINE)):
        m = rx.search(t)
        if m and len(t.split()) <= 9 and not re.search(r"\d", t):
            rest = _content_words(t[m.end():])
            if len(rest) <= 1:
                return label
    if _WHY.search(t):
        return "why"
    return None


def wants_stop(text: str) -> bool:
    return bool(_STOP.search(norm(text)))


# ---------------------------------------------------------------- grounding check
_STOP_WORDS = set("""a an the and or but of to in on at for with my me i we our your is are was were be been
it its this that these those as by from about not no yes so very just also do does did have has had
they them their he she his her who what which when where how than then there here some any each all
per day daily week weekly month year years ago""".split())


def _content_words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", norm(s)) if len(w) >= 3 and w not in _STOP_WORDS]


def grounded(value: str, answer: str, min_ratio: float = 0.6) -> bool:
    """True if most content words of the model's value appear in the person's answer."""
    vw = _content_words(value)
    if not vw:
        return True
    aw = set(_content_words(answer))
    # allow simple plural/singular drift ("sisters" vs "sister")
    def hit(w: str) -> bool:
        return w in aw or w.rstrip("s") in aw or (w + "s") in aw
    return sum(1 for w in vw if hit(w)) / len(vw) >= min_ratio


# ---------------------------------------------------------------- reading level
def _syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 0
    if len(w) <= 3:
        return 1
    w = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", w)
    w = re.sub(r"^y", "", w)
    n = len(re.findall(r"[aeiouy]{1,2}", w))
    return max(1, n)


def fk_grade(text: str) -> float:
    sentences = [s for s in re.split(r"[.!?]+", text) if re.search(r"[A-Za-z0-9]", s)]
    words = re.findall(r"[A-Za-z0-9']+", text)
    if not words or not sentences:
        return 0.0
    syl = sum(_syllables(w) for w in words)
    return 0.39 * (len(words) / len(sentences)) + 11.8 * (syl / len(words)) - 15.59
