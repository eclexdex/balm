"""balm.lanes.ask.retrieve — which excerpts a question is about.

Local and deterministic: words and dates, no model and no network. The same
question over the same records always retrieves the same excerpts.

  words   the question's content words (a small list of everyday and clinical
          equivalents widens them: "medicine" also finds "medication", "MRI"
          finds a study of kind MR), scored BM25-style against every excerpt;
  cards   a word that names a kind of record ("medicines", "scan", "lab")
          favours that card, and when no content word matches anything the
          card's records are what is retrieved; a part of a question in several
          parts that names only a card ("..., when was my last visit, ...") gets
          that card's newest, oldest or dated records;
  dates   a year, a month, "this year", "last month", "since March", "in the
          last 6 months" become a date range, and records dated inside it are
          favoured; "last", "latest", "most recent" favour the newest matching
          record and "first", "earliest" the oldest;
  thread  a follow-up keeps the earlier turn's records in view: its excerpts
          come first, and the earlier question's words count at a lower weight.

Stemming and the stop list are shared with the guard (guard.py), which uses
them the other way round: to decide whether a written sentence is carried by
the excerpts it cites.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from .corpus import Corpus, Excerpt

TOP_K = 12                 # excerpts handed to the model for an ordinary question
TOP_K_LIST = 24            # for a question that asks for a list ("which", "all", "how many")
MAX_CONTEXT_CHARS = 16_000  # excerpt text handed to the model in all
PER_RECORD = 3             # excerpts of one record (a long document), unless carried over
CARRY = 6                  # excerpts of the earlier turn kept in view
PRIOR_WEIGHT = 0.4         # the earlier question's words, in a follow-up
_K1, _B = 1.2, 0.5

_WORD = re.compile(r"[a-z0-9]+(?:[.'\-/][a-z0-9]+)*")
STOP = frozenset("""
a about above after again all also am an and any are aren't as at be because been before being below between both
but by can can't cannot could couldn't did didn't do does doesn't doing don't down during each few for from further
had hadn't has hasn't have haven't having he her here hers him his how i i'd i'll i'm i've if in into is isn't it
it's its itself just let's me more most my myself no nor not of off on once only or other ought our ours out over
own please same she should so some such tell than that that's the their theirs them then there these they this those
through to too under until up very was wasn't we were weren't what what's when where which while who whom why with
won't would you your yours yourself know show list give find look get got say says said mean
""".split())
_DATE_WORDS = frozenset("""
year years month months week weeks day days today yesterday ago since last latest recent recently newest first
earliest oldest past previous this next january february march april may june july august september october
november december jan feb mar apr jun jul aug sep sept oct nov dec
""".split())

# Equivalent words, both ways. Retrieval only: the guard never treats two
# different words as the same.
_GROUPS = (
    ("medicine", "medicines", "medication", "medications", "meds", "med", "drug", "drugs", "pill", "pills",
     "prescription", "prescriptions", "tablet", "tablets"),
    ("mri", "mr", "magnetic"),
    ("ct", "cat", "tomography"),
    ("xray", "x-ray", "x-rays", "xrays", "radiograph", "radiographs"),
    ("ultrasound", "sonogram", "sonography"),
    ("scan", "scans", "imaging", "study", "studies"),
    ("lab", "labs", "bloodwork", "blood"),
    ("visit", "visits", "appointment", "appointments", "seen", "saw"),
    ("doctor", "doctors", "clinician", "physician", "provider", "dr"),
    ("problem", "problems", "diagnosis", "diagnoses", "condition", "conditions"),
    ("allergy", "allergies", "allergic"),
    ("surgery", "surgeries", "operation", "operations", "procedure", "procedures"),
    ("shot", "shots", "vaccine", "vaccines", "vaccination", "immunization", "immunizations"),
    ("numb", "numbness", "tingling", "tingle", "paresthesia", "paresthesias", "pins", "needles"),
    ("sugar", "glucose", "diabetes", "diabetic", "prediabetes", "a1c", "hba1c", "hemoglobin a1c"),
    ("pressure", "hypertension", "bp"),
    ("cholesterol", "ldl", "hdl", "lipid", "lipids"),
    ("kidney", "kidneys", "renal", "creatinine", "egfr"),
    ("liver", "hepatic", "alt", "ast"),
    ("thyroid", "tsh"),
    ("heart", "cardiac", "cardiology", "cardiologist"),
    ("lung", "lungs", "pulmonary", "chest"),
    ("stomach", "abdomen", "abdominal", "belly"),
    ("pain", "ache", "aches", "sore", "soreness", "hurt", "hurts"),
    ("started", "start", "began", "begin", "begun", "onset"),
    ("stopped", "stop", "ended", "discontinued"),
    ("dose", "dosage", "strength"),
    ("report", "reports", "result", "results", "finding", "findings", "impression"),
    ("note", "notes", "summary"),
    ("document", "documents", "letter", "letters", "file", "files"),
)
# A word that names a kind of record -> the card (and, for the records list, the kind) it favours.
_CARD_WORDS = {
    "meds": ("medicine", "medicines", "medication", "medications", "meds", "drug", "drugs", "pill", "pills",
             "prescription", "prescriptions", "dose", "taking"),
    "imaging": ("mri", "ct", "xray", "x-ray", "ultrasound", "scan", "scans", "imaging", "radiology",
                "radiologist", "mammogram", "pet"),
    "labs": ("lab", "labs", "bloodwork", "blood", "level", "levels", "panel", "test", "tests"),
    "visit": ("visit", "visits", "appointment", "appointments", "clinic", "seen"),
    "records": ("problem", "problems", "diagnosis", "diagnoses", "condition", "conditions", "allergy",
                "allergies", "allergic", "surgery", "operation", "procedure", "procedures", "vaccine",
                "vaccines", "immunization", "immunizations", "document", "documents", "letter"),
    "case": ("case", "cases"),
    "swarm": ("review", "reviews", "swarm"),
}
# Words that say what is asked ABOUT a subject, not the subject. They help
# rank, at a low weight, and never make an excerpt a match by themselves:
# "when did my numbness start" must not retrieve every medicine with a start date.
_WEAK_WORDS = """
start started starting began begin begun onset stop stopped ended discontinued report reports result results
finding findings impression note notes summary document documents letter letters file files test tests level
levels record records history date time take taking took taken current new old change changed doctor doctors
clinician physician provider dr told tell say said mention mentioned happen happened visit visits appointment
appointments seen saw
""".split()
WEAK_WEIGHT = 0.3
_LIST_Q = re.compile(r"\b(?:which|list|all|every|each|how\s+many|what\s+are|what\s+were|any)\b")
_NEWEST = re.compile(r"\b(?:last|latest|most\s+recent|newest|recent|current|currently|now)\b")
_OLDEST = re.compile(r"\b(?:first|earliest|oldest|start(?:ed)?|began|begin|onset|since\s+when)\b")
_MONTHS = {m: n for n, names in enumerate((
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
    ("july", "jul"), ("august", "aug"), ("september", "sep", "sept"), ("october", "oct"), ("november", "nov"),
    ("december", "dec")), 1) for m in names}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))


def stem(word: str) -> str:
    """A light stem, the same for retrieval and for the guard: plural and
    verb endings off ("medicines" and "medicine", "started" and "starting",
    "stopped" and "stop", "numbness" and "numb"). It never joins two different
    words: adverbs keep their "-ly" ("likely" is not "like"), short words are
    left alone ("hives" is not "HIV"), and nothing is cut below three letters."""
    w = word.lower().strip("'-./")
    if w.endswith("'s"):
        w = w[:-2]
    if w.isdigit() or len(w) <= 3:
        return w
    if w.endswith("iness") and len(w) > 7:
        w = w[:-5] + "y"
    elif w.endswith("ness") and len(w) > 6:
        w = w[:-4]
    elif w.endswith("ies") and len(w) > 4:
        w = w[:-3] + "y"
    elif w.endswith(("sses", "xes", "zes", "ches", "shes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    if w.endswith("ing") and len(w) > 6:
        w = w[:-3]
    elif w.endswith("ed") and len(w) > 4:
        w = w[:-2] if len(w) > 5 else w[:-1]     # "noted" -> "note", never "not"
    if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "aeiouls":
        w = w[:-1]                       # "stopp" -> "stop", "flagg" -> "flag"
    if len(w) > 4 and w.endswith("e"):
        w = w[:-1]                       # "medicine" -> "medicin", like "medicines"
    return w


def words(text) -> list[str]:
    """Lower-case word tokens ("x-ray", "6.1", "a1c"), in order."""
    t = str(text or "").lower().replace("’", "'")
    return _WORD.findall(t)


def content_stems(text) -> list[str]:
    return [stem(w) for w in words(text) if w not in STOP]


_EQUIV: dict[str, frozenset] = {}
for _group in _GROUPS:
    _stems = frozenset(stem(w) for phrase in _group for w in phrase.split())
    for _s in _stems:
        _EQUIV[_s] = _EQUIV.get(_s, frozenset()) | _stems
_CARD_OF = {stem(w): card for card, ws in _CARD_WORDS.items() for w in ws}
WEAK = frozenset(stem(w) for w in _WEAK_WORDS)


@dataclass
class DateRange:
    start: str   # YYYY-MM-DD, inclusive
    end: str
    words: str   # how the question put it

    def holds(self, day: str) -> bool:
        return bool(day) and self.start <= day <= self.end


def _month_range(year: int, month: int) -> tuple[str, str]:
    first = date(year, month, 1)
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return first.isoformat(), (nxt - timedelta(days=1)).isoformat()


def date_range(question, today: str) -> DateRange | None:
    """The span of time a question names, or None. `today` is the person's own
    calendar day (YYYY-MM-DD)."""
    text = " ".join(str(question or "").lower().split())
    try:
        now = date.fromisoformat(today)
    except ValueError:
        return None
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if m:
        return DateRange(m.group(0), m.group(0), m.group(0))
    m = re.search(r"\b(?:in|within|over|during)?\s*the\s+(?:last|past)\s+(\d{1,3})\s+(day|week|month|year)s?\b", text) \
        or re.search(r"\b(?:last|past)\s+(\d{1,3})\s+(day|week|month|year)s?\b", text)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        span = {"day": 1, "week": 7, "month": 31, "year": 366}[unit] * n
        return DateRange((now - timedelta(days=span)).isoformat(), now.isoformat(), m.group(0).strip())
    m = re.search(rf"\b({_MONTH_RE})\.?\s+(?:of\s+)?((?:19|20)\d{{2}})\b", text)
    if m:
        start, end = _month_range(int(m.group(2)), _MONTHS[m.group(1)])
        return DateRange(start, end, m.group(0))
    m = re.search(rf"\bsince\s+({_MONTH_RE})\b", text)
    if m:
        month = _MONTHS[m.group(1)]
        year = now.year if month <= now.month else now.year - 1
        return DateRange(date(year, month, 1).isoformat(), now.isoformat(), m.group(0))
    m = re.search(r"\bsince\s+((?:19|20)\d{2})\b", text)
    if m:
        return DateRange(f"{m.group(1)}-01-01", now.isoformat(), m.group(0))
    if re.search(r"\b(?:this|the\s+current)\s+year\b|\bso\s+far\s+this\s+year\b", text):
        return DateRange(f"{now.year}-01-01", f"{now.year}-12-31", "this year")
    if re.search(r"\blast\s+year\b", text):
        return DateRange(f"{now.year - 1}-01-01", f"{now.year - 1}-12-31", "last year")
    if re.search(r"\bthis\s+month\b", text):
        start, end = _month_range(now.year, now.month)
        return DateRange(start, end, "this month")
    if re.search(r"\blast\s+month\b", text):
        prev = date(now.year, now.month, 1) - timedelta(days=1)
        start, end = _month_range(prev.year, prev.month)
        return DateRange(start, end, "last month")
    if re.search(r"\b(?:this|last|past)\s+week\b", text):
        return DateRange((now - timedelta(days=7 if "this" in text else 14)).isoformat(), now.isoformat(), "this week")
    m = re.search(r"\b(?:in|during|from|of)\s+((?:19|20)\d{2})\b", text) or re.search(r"\b((?:19|20)\d{2})\b", text)
    if m:
        return DateRange(f"{m.group(1)}-01-01", f"{m.group(1)}-12-31", m.group(1))
    m = re.search(rf"\b(?:in|during|last|this)\s+({_MONTH_RE})\b", text)
    if m:
        month = _MONTHS[m.group(1)]
        year = now.year if month <= now.month else now.year - 1
        start, end = _month_range(year, month)
        return DateRange(start, end, m.group(0))
    return None


@dataclass
class Query:
    terms: dict[str, float]          # stem -> weight
    cards: list[str]                 # cards the question names
    when: DateRange | None
    newest: bool
    oldest: bool
    wants_list: bool


def parse(question, today: str, prior_question: str = "") -> Query:
    text = " ".join(str(question or "").lower().split())
    terms: dict[str, float] = {}
    cards: list[str] = []

    def add(source: str, weight: float) -> None:
        for w in words(source):
            if w in STOP or w in _DATE_WORDS or re.fullmatch(r"(?:19|20)\d{2}", w):
                continue
            s = stem(w)
            if len(s) < 2:
                continue
            own = weight * (WEAK_WEIGHT if s in WEAK else 1.0)
            terms[s] = max(terms.get(s, 0.0), own)
            for other in _EQUIV.get(s, ()):
                if other != s:
                    terms[other] = max(terms.get(other, 0.0), own * 0.7)
            card = _CARD_OF.get(s)
            if card and weight >= 1.0 and card not in cards:
                cards.append(card)

    add(text, 1.0)
    if prior_question:
        add(prior_question, PRIOR_WEIGHT)
    return Query(terms=terms, cards=cards, when=date_range(text, today),
                 newest=bool(_NEWEST.search(text)), oldest=bool(_OLDEST.search(text)),
                 wants_list=bool(_LIST_Q.search(text)))


def _distance(a: str, b: str, cap: int) -> int:
    """Edit distance (a letter added, dropped or changed), or cap + 1 once it is passed."""
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


def near_words(corpus: Corpus, question) -> list[tuple[str, str]]:
    """For a question that found nothing: each subject word of six letters or more that no record
    holds, with the word the records do hold one letter from it (two for words of eight letters or
    more), same first letter; at most two. Nothing is retrieved by it: the person is told."""
    vocab: dict[str, str] = {}
    for e in corpus.excerpts:
        for w in words(e.searchable()):
            if w.isalpha() and len(w) >= 5:
                vocab.setdefault(stem(w), w)
    by_start: dict[str, list[str]] = {}
    for w in sorted(set(vocab.values())):
        by_start.setdefault(w[0], []).append(w)
    out: list[tuple[str, str]] = []
    for w in dict.fromkeys(words(question)):
        s = stem(w)
        if (not w.isalpha() or len(w) < 6 or w in STOP or w in _DATE_WORDS or s in vocab or s in WEAK
                or s in _CARD_OF):
            continue
        cap = 1 if len(w) < 8 else 2
        best = min(((_distance(w, v, cap), v) for v in by_start.get(w[0], ()) if abs(len(v) - len(w)) <= cap),
                   default=None)
        if best and best[0] <= cap:
            out.append((w, best[1]))
            if len(out) == 2:
                break
    return out


# A question in parts: "What dose of metformin do I take, when was my last visit, and ...?"
_PARTS = re.compile(r"[,;?]|\band\b|\balso\b")
CARD_PART_BONUS = 4.0


def card_parts(question, today: str) -> list[Query]:
    """The parts of a question in several parts whose subject is only a kind of record ("when
    was my last visit"), each with its own cards and its own newest, oldest or time. A word of
    another part that a record happens to carry must not stand in for them."""
    parts = [p for p in _PARTS.split(" ".join(str(question or "").lower().split())) if p.strip()]
    if len(parts) < 2:
        return []
    out = []
    for part in parts:
        q = parse(part, today)
        subject = [stem(w) for w in words(part) if w not in STOP and w not in _DATE_WORDS
                   and not re.fullmatch(r"(?:19|20)\d{2}", w)]
        if q.cards and (q.newest or q.oldest or q.when) and not any(
                s not in WEAK and s not in _CARD_OF for s in subject):
            out.append(q)
    return out


@dataclass
class Hit:
    excerpt: Excerpt
    score: float
    matched: bool        # a content word of the question is in it
    carried: bool = False


@dataclass
class Retrieval:
    hits: list[Hit] = field(default_factory=list)
    query: Query | None = None
    candidates: int = 0
    selected: int = 0

    @property
    def excerpts(self) -> list[Excerpt]:
        return [h.excerpt for h in self.hits]


# Expand only an explicit lab-name question. Do not stem a lone “K” into
# ordinary speech or match a substring of a longer, different assay. The
# dictionary adds a ranking signal, never a word to the cited text.
_DIRECT_TEST = re.compile(
    r"^(?:(?:what (?:is|was|are|were)|show|list|find|compare) (?:all )?(?:my |the )?|my )"
    r"(?:(?:most recent|last|first|latest|previous) )?([a-z][a-z0-9 +.-]{0,65}?)"
    r"(?: (?:result|reading|level|value|count|test)s?)?[.?!]*$", re.I)


def _test_lookup(question):
    match = _DIRECT_TEST.fullmatch(' '.join(str(question).split()))
    if not match:
        return None
    name = match[1].strip()
    if len(name) == 1 and name != 'K':
        return None
    try:
        from balm.lanes.labs.engine.analytes import lookup_alias
    except ImportError:  # Labs may not be installed.
        return None
    def group(label):
        entries = {a.group for a in lookup_alias(label)}
        return next(iter(entries)) if len(entries) == 1 else None
    target = group(name)
    if not target:
        return None
    cache = {}
    def matches(e):
        if e.record.card != 'labs':
            return False
        for raw, _, _, line in e.record.lab_rows:
            if line not in e.text or raw.casefold() == name.casefold():
                continue
            if raw not in cache:
                cache[raw] = group(raw)
            if cache[raw] == target:
                return True
        return False
    return matches


def search(corpus: Corpus, question, today: str, *, prior_question: str = "",
           keep_refs: list[str] | None = None) -> Retrieval:
    """The excerpts a question is about, labelled S1… in date order.

    `keep_refs`: record refs of the earlier turn in this conversation; their
    excerpts stay in view (at most CARRY), ahead of what the new question finds."""
    query = parse(question, today, prior_question)
    excerpts = corpus.excerpts
    if not excerpts:
        return Retrieval([], query)
    alias = _test_lookup(question) if any(e.record.card == "labs" for e in excerpts) else None
    bags = [content_stems(e.searchable()) for e in excerpts]
    n = len(excerpts)
    avg = sum(len(b) for b in bags) / n or 1.0
    df: dict[str, int] = {}
    for bag in bags:
        for s in set(bag):
            if s in query.terms:
                df[s] = df.get(s, 0) + 1
    scored: list[Hit] = []
    for e, bag in zip(excerpts, bags):
        tf: dict[str, int] = {}
        for s in bag:
            if s in query.terms:
                tf[s] = tf.get(s, 0) + 1
        score = 0.0
        title = set(content_stems(e.record.title))
        for s, count in tf.items():
            idf = math.log(1.0 + (n - df[s] + 0.5) / (df[s] + 0.5))
            score += query.terms[s] * idf * (count * (_K1 + 1)) / (count + _K1 * (1 - _B + _B * len(bag) / avg))
            if s in title:
                score += 0.5 * query.terms[s] * idf
        matched = any(s not in WEAK for s in tf)   # a subject word, not only "started" or "result"
        if alias and alias(e):
            score += 2.0
            matched = True
        if e.record.card in query.cards:
            score += 2.0
        if query.when and query.when.holds(e.record.date):
            score += 2.5
        scored.append(Hit(e, score, matched))

    any_match = any(h.matched for h in scored)
    if any_match:
        pool = [h for h in scored if h.matched or (query.wants_list and h.excerpt.record.card in query.cards)]
        # a part that asks only for a kind of record gets that card's own newest, oldest or dated ones
        for part in card_parts(question, today):
            dated = [h for h in scored if h.excerpt.record.card in part.cards and h.excerpt.record.date]
            if part.when:
                picked = [h for h in dated if part.when.holds(h.excerpt.record.date)]
            else:
                days = sorted({h.excerpt.record.date for h in dated}, reverse=part.newest)[:2]
                picked = [h for h in dated if h.excerpt.record.date in days]
            in_pool = {id(h) for h in pool}
            for h in picked:
                h.score += CARD_PART_BONUS
                if id(h) not in in_pool:
                    pool.append(h)
    elif query.cards:
        pool = [h for h in scored if h.excerpt.record.card in query.cards]
    elif query.when:   # "what happened in March 2026?": the records of that time
        pool = [h for h in scored if query.when.holds(h.excerpt.record.date)]
    else:
        pool = []

    if pool and (query.newest or query.oldest):
        # favour the newest (or oldest) dated record among what matched
        dated = sorted({h.excerpt.record.date for h in pool if h.excerpt.record.date
                        and (query.when is None or query.when.holds(h.excerpt.record.date))},
                       reverse=query.newest)
        bonus = {d: b for d, b in zip(dated, (3.0, 1.0))}
        for h in pool:
            h.score += bonus.get(h.excerpt.record.date, 0.0)

    pool.sort(key=lambda h: (-h.score, h.excerpt.record.date or "", h.excerpt.record.ref, h.excerpt.part))
    limit = TOP_K_LIST if query.wants_list else TOP_K
    chosen: list[Hit] = []
    per_record: dict[str, int] = {}
    used = 0

    def take(hit: Hit) -> bool:
        nonlocal used
        size = len(hit.excerpt.text) + len(hit.excerpt.record.head()) + 40
        if used + size > MAX_CONTEXT_CHARS and chosen:
            return False
        chosen.append(hit)
        used += size
        return True

    if keep_refs:
        by_ref = corpus.by_ref()
        scores = {id(h.excerpt): h for h in scored}
        carried = 0
        for ref in keep_refs:
            for e in sorted(by_ref.get(ref, []), key=lambda x: -scores[id(x)].score)[:2]:
                if carried >= CARRY:
                    break
                hit = scores[id(e)]
                hit.carried = True
                if take(hit):
                    carried += 1
                    per_record[ref] = per_record.get(ref, 0) + 1
    for hit in pool:
        if len(chosen) >= limit + (CARRY if keep_refs else 0):
            break
        if hit in chosen:
            continue
        ref = hit.excerpt.record.ref
        if per_record.get(ref, 0) >= PER_RECORD:
            continue
        if not take(hit):
            break
        per_record[ref] = per_record.get(ref, 0) + 1

    chosen.sort(key=lambda h: (h.excerpt.record.date or "9999", h.excerpt.record.ref, h.excerpt.part))
    for i, hit in enumerate(chosen, 1):
        hit.excerpt.key = f"S{i}"
    selected_ids = {id(h.excerpt) for h in chosen}
    return Retrieval(chosen, query, len(pool), sum(id(h.excerpt) in selected_ids for h in pool))
