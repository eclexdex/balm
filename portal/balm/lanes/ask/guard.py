"""balm.lanes.ask.guard — no guessing, enforced in code.

The model writes sentences and names the excerpts each one rests on. Nothing
it writes is shown until this module has checked it. A sentence is kept only
when all of these hold:

  1. it names at least one excerpt that was actually retrieved for the question;
  2. every number in it is in those excerpts, with its sign ("-2.6" is not "2.6"),
     as the value of the test or medicine the words before it name ("Glucose: 104",
     "Metformin 500 mg"), and a reference-range bound only where the sentence
     speaks of a range;
  3. every date in it is in those excerpts (a record's own date counts), at
     the precision the sentence states: a day, a month and year, or a year;
  4. every word in it that carries meaning is in those excerpts. Only a closed
     list of general words (articles, "is", "on", "your record shows",
     "earliest", "dated") is free. A medical term, a name, a unit, a
     negation ("no", "not"), a judgement ("normal", "likely", "serious") or a
     modal ("should", "will") must be in the record the sentence cites;
  5. it does not drop a "no" or "not" the record has: a word the cited
     excerpts only ever use denied ("No fracture", "not marked done") must be
     denied in the sentence too; nor does it deny what they only state ("no
     ganglion cyst", "malignancy ruled out" for a record that names them);
  6. it does not address advice to the person ("you should"), does not state
     a condition or an absence about the person in its own voice ("you have",
     "you are", "you do not have") and does not interpret ("this means",
     "you may have"), whatever its words are;
  7. (apply) a word of order ("most recent", "most recently", "latest",
     "first") holds: no excerpt found for the question, of the same card and
     holding the same test (or, when the sentence names no test, the same
     title words), is newer (older) than the one the sentence names;
  8. it does not put a value "in the reference range" or "in range" when the
     line it speaks of carries a flag ("flagged high"), unless the record
     itself says so.

A sentence that fails any check is dropped whole, with the reason counted; its
text is never stored or shown. When nothing is left the answer is "Your
records here do not say." Words are compared by a light stem, so "started"
is carried by "Started:" and "numbness" by "numb", but never by a different
word: "abnormal" is not carried by "normal", nor "hypoglycemia" by
"hyperglycemia".

The same rule is used the other way for what the model says is missing: an
entry of "not in the records" may only repeat words of the question.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .corpus import Excerpt
from .threads import preserved
from .retrieve import _MONTH_RE, _MONTHS, stem, words

MAX_SENTENCES = 6
MAX_SENTENCE_CHARS = 500
MAX_MISSING = 3
MAX_MISSING_CHARS = 200

NO_SOURCE, NUMBER, DATE, TERM, NEGATION, ADVICE, ABOUT_YOU, SHAPE = (
    "no_source", "number", "date", "term", "negation", "advice", "about_you", "shape")
REASON_WORDS = {
    "context": "changed who the record was about or how certain it was",
    NO_SOURCE: "named no record",
    NUMBER: "gave a number that is not in the record it named",
    DATE: "gave a date that is not in the record it named",
    TERM: "used a word that is not in the record it named",
    NEGATION: "left out a 'no' or 'not' that the record it named has",
    ADVICE: "gave advice",
    ABOUT_YOU: "drew a conclusion about you",
    SHAPE: "was not a sentence BALM could check",
}

# General words a sentence may use without the record carrying them. Closed
# list: no negations, no modals, no judgements, no comparisons, no counts. Words
# that place a value against a range or another value ("within", "under",
# "over", "up", "still", "than") are not free: the record must carry them.
ALLOW = frozenset(stem(w) for w in """
a an the this that these those some any each either
you your yours it its they them their theirs he she his her hers i me my mine we our us
is are was were be been being am has have had having do does did
of in on at to for with by from as and or but then that which who whom whose when where while if
into onto about after before during between through per via since until out off so
also too again yet already just most there here
record records recorded note notes noted visit visits document documents documented report reports reported
result results list lists listed show shows showed shown say says said state states stated mention mentions
mentioned describe describes described read reads according date dates dated entry entries entered file files
card cards include includes included give gives given written wrote appear appears appeared find finds found
call called name named label labelled labeled mark marked keep kept gave
contain contains contained following regarding related information detail details question part other another
first earliest earlier early latest later late last next previous recent recently newest oldest ago
time times day days week weeks month months year years today
balm ai
monday tuesday wednesday thursday friday saturday sunday
""".split())

# The same thing written another way: a closed list of abbreviations and the
# words that carry them. Nothing here relates two different things.
_SAME_THING = {
    "hba1c": (("a1c",), ("glycated", "hemoglobin"), ("glycohemoglobin",)),
    "a1c": (("hba1c",), ("glycated", "hemoglobin"), ("glycohemoglobin",)),
    "x-ray": (("xray",), ("radiograph",)),
    "xray": (("x-ray",), ("radiograph",)),
    "ecg": (("ekg",), ("electrocardiogram",)),
    "ekg": (("ecg",), ("electrocardiogram",)),
    "bp": (("blood", "pressure"),),
}

_KEY = re.compile(r"\bS(\d{1,3})\b", re.I)
_KEY_MARK = re.compile(r"\s*[\[(]\s*(?:S\d{1,3}\s*(?:,|;|and|&)?\s*)+[\])]", re.I)
# A number, with its sign: "-2.6" is not "2.6". A dash between two numbers ("3.5-5.1") or in a
# word ("T-score") is no sign.
_NUMBER = re.compile(r"(?:(?<![a-z0-9.,\-−])[-−](?=\d))?"
                     r"(?:(?<![a-z0-9.])\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![a-z0-9])|(?<![a-z0-9.])\d+(?:\.\d+)?)")
# "Potassium: 6.4 mmol/L; reference range 3.5 - 5.1": a line that names a value, and the part of a
# line that gives a range.
_LABEL = re.compile(r"^\s*([a-z][^:\n]{0,80}?):[ \t]*(?=[-−]?\d)")
_RANGE_SPAN = re.compile(r"\b(?:reference|ref|normal|expected)\.?\s+(?:range|interval|values?)s?\b.*?"
                         r"(?=;|\n|\.\s|\bflagged\b|$)")
_RANGE_SAID = re.compile(r"\b(?:range|interval)s?\b[^;]*$")
_NUMERIC = re.compile(r"[\d.,/\-]+")
_ISO = re.compile(r"\b((?:19|20)\d{2})-(\d{1,2})-(\d{1,2})\b")
_SLASH = re.compile(r"\b(\d{1,2})/(\d{1,2})/((?:19|20)\d{2})\b")
_MDY = re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{{2}})\b")
_DMY = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_RE})\.?,?\s+((?:19|20)\d{{2}})\b")
_MY = re.compile(rf"\b({_MONTH_RE})\.?,?\s+(?:of\s+)?((?:19|20)\d{{2}})\b")
_MD = re.compile(rf"\b({_MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b")
_Y = re.compile(r"(?<![\d.\-/])((?:19|20)\d{2})(?![\d\-/]|\.\d)")
# A month named by itself. "may" is left to the word check: it is also a modal.
# Full names only: "oct", "mar" or "dec" by themselves are too often something else.
_M = re.compile(r"\b(" + "|".join(m for m in sorted(_MONTHS, key=len, reverse=True)
                                  if m != "may" and len(m) > 4 or m in ("june", "july")) + r")\b")
_GLUED = re.compile(r"\d+(?:\.\d+)?([a-z][a-z/%]*)")

_DIRECTIVE = re.compile(
    r"\byou\s+(?:should|must|ought|need\s+to|have\s+to|may\s+want|might\s+want|could\s+try|can\s+try|"
    r"are\s+advised)\b|"
    r"\b(?:i|we|balm)\s+(?:recommend|suggest|advise|would|think|believe)\b|"
    r"\bit\s+(?:is|would\s+be)\s+(?:recommended|advisable|best|important|wise|a\s+good\s+idea)\b|"
    r"\b(?:talk|speak)\s+(?:to|with)\s+(?:your|a|the)\b|"
    r"\b(?:ask|see|call|contact|consult|tell)\s+(?:your|a|the)\s+(?:doctor|clinician|care\s+team|provider|"
    r"pharmacist|nurse|physician|specialist)\b|"
    r"\bmake\s+sure\b|\bbe\s+sure\s+to\b|\bplease\s+(?:take|stop|see|call|ask|talk)\b|"
    r"\b(?:consider|try)\s+(?:taking|stopping|starting|asking|seeing|using)\b")
_ABOUT_YOU = re.compile(
    r"\byou\s+(?:do\s+not|don't|did\s+not|didn't|have\s+no|have\s+never|never\s+had|are\s+not|aren't|"
    r"were\s+not|weren't)\b|"
    r"\byou\s+(?:probably|likely|may|might|could|seem\s+to|appear\s+to)\s+(?:have|be|need)\b")
# The model stating a condition about the person in its own voice ("you have
# a cyst", "you are diabetic"). What a record lists is said as the record's:
# "you have a visit on file" and "you were prescribed" are about records.
_ASSERTS = re.compile(
    r"\byou(?:'ve|\s+have|\s+had|\s+are|'re|\s+were|\s+suffer(?:ed)?\s+from)\s+"
    r"(?!(?:been\s+)?(?:seen|prescribed|advised|told|given|referred|scheduled|asked|taking|listed|due|"
    r"recorded|noted)\b)"
    r"(?!(?:[\w'-]+\s+){0,3}(?:visits?|records?|documents?|notes?|appointments?|prescriptions?|entry|entries|"
    r"results?|reports?|study|studies|scans?|listed|recorded|on\s+file)\b)")
# Words that deny what follows them, and where a denial's reach ends.
_NEG = frozenset("no not without never none negative denies denied deny absent ruled excluded".split())
_CLAUSE = re.compile(r"[.;:!?\n,]+|\bbut\b|\bhowever\b")
NEG_REACH = 3
# Words that deny what comes just before them: "malignancy ruled out", "fracture: absent". In a
# record "Result: negative" denies too; in a sentence "negative" is read only as a word before.
_NEG_AFTER = frozenset("ruled excluded absent".split())
_NEG_AFTER_RECORD = _NEG_AFTER | {"negative"}
_SENTENCE = re.compile(r"[.;!?\n]+")
NEG_AFTER_REACH = 2

# A sentence that puts a value in its range: "is in the reference range", "in range", "in normal
# limits". ("within", "inside", "under" and "over" are not free words: the record must carry them.)
_IN_RANGE = re.compile(
    r"\bin\s+(?:(?:the|its|a|an|that|this|their)\s+)?(?:(?:normal|reference|ref|expected|healthy|target|goal|"
    r"usual|standard|typical|acceptable)\s+)?(?:range|interval|limits?)\b")
_FLAGGED = re.compile(r"\bflagged\b")
_HALF = re.compile(r"[;,]|\b(?:and|but|while|whereas)\b")

# An interpretation in the model's own voice. The same words quoted from the
# record ("the note says it is probably a cyst") are the record speaking: they
# pass when the cited excerpt holds the phrase itself.
_INTERPRET = re.compile(
    r"\b(?:this|that|it|which)\s+(?:means|suggests|indicates|implies|is\s+likely|is\s+probably|could\s+be|"
    r"may\s+be|might\s+be|would\s+be)\b")


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    missing: list[str] = field(default_factory=list)   # what was not carried (for tests and logs of counts)


def split_keys(text) -> tuple[str, list[str]]:
    """A sentence without its inline "[S1]" marks, and the keys those marks named."""
    raw = str(text or "")
    keys = []
    for mark in _KEY_MARK.findall(raw):
        keys.extend(f"S{int(n)}" for n in _KEY.findall(mark))
    cleaned = _KEY_MARK.sub("", raw)
    return " ".join(cleaned.split()), keys


def _norm_number(raw: str) -> str:
    sign = "-" if raw[:1] in ("-", "−") else ""
    n = raw.lstrip("-−").replace(",", "")
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    n = n.lstrip("0") or "0"
    n = "0" + n if n.startswith(".") else n
    return n if n == "0" else sign + n


def dates_in(text: str) -> tuple[list[tuple], str]:
    """(dates, text without them). A date is (year, month, day) with None for
    a part that was not written."""
    low = str(text or "").lower()
    found: list[tuple] = []

    def grab(pattern, build):
        nonlocal low
        def repl(m):
            value = build(m)
            if value is not None:
                found.append(value)
                return " "
            return m.group(0)
        low = pattern.sub(repl, low)

    def ymd(y, m, d):
        y, m, d = int(y), int(m), int(d)
        return (y, m, d) if 1 <= m <= 12 and 1 <= d <= 31 else None

    grab(_ISO, lambda m: ymd(m.group(1), m.group(2), m.group(3)))
    grab(_SLASH, lambda m: ymd(m.group(3), m.group(1), m.group(2)))
    grab(_MDY, lambda m: ymd(m.group(3), _MONTHS[m.group(1)], m.group(2)))
    grab(_DMY, lambda m: ymd(m.group(3), _MONTHS[m.group(2)], m.group(1)))
    grab(_MY, lambda m: (int(m.group(2)), _MONTHS[m.group(1)], None))
    grab(_MD, lambda m: (None, _MONTHS[m.group(1)], int(m.group(2))) if 1 <= int(m.group(2)) <= 31 else None)
    grab(_Y, lambda m: (int(m.group(1)), None, None))
    grab(_M, lambda m: (None, _MONTHS[m.group(1)], None))
    return found, low


def _date_carried(stated: tuple, known: list[tuple]) -> bool:
    return any(all(s is None or s == k for s, k in zip(stated, have)) for have in known)


def _denied(tokens: list[str], i: int, reach: int = NEG_REACH) -> bool:
    return any(t in _NEG or t.endswith("n't") for t in tokens[max(0, i - reach):i])


def _denied_after(tokens: list[str], i: int, after=_NEG_AFTER) -> bool:
    return any(t in after for t in tokens[i + 1:i + 1 + NEG_AFTER_REACH])


_DENIAL_ENDS = frozenset("and with plus while whereas".split())


def _denied_here(tokens: list[str], i: int) -> bool:
    """A sentence denies this word: "no fracture or dislocation" denies both, "no fracture and
    mild flattening" denies only the fracture, "malignancy ruled out" denies the malignancy."""
    for t in reversed(tokens[max(0, i - NEG_REACH):i]):
        if t in _NEG or t.endswith("n't"):
            return True
        if t in _DENIAL_ENDS:
            break
    return _denied_after(tokens, i)


def _numbers(text: str) -> list[str]:
    return [_norm_number(m.group(0)) for m in _NUMBER.finditer(text)]


def _same(a: str, b: str) -> bool:
    """Two stems are the same word: equal, or sharing a long common start."""
    if a == b:
        return True
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n >= 5 and n >= 0.8 * min(len(a), len(b))


def _stems_said(text: str) -> set[str]:
    """The word stems of a sentence, with the other names of what it names ("HbA1c" for the test a
    record calls "Hemoglobin A1c")."""
    stems = {stem(w) for w in words(text)}
    for s in list(stems):
        stems.update(w for way in _SAME_THING.get(s, ()) for w in way)
    return stems


class Support:
    """What a set of excerpts carries: their words, numbers and dates."""

    def __init__(self, excerpts: list[Excerpt]):
        text = "\n".join(f"{e.record.head()}\n{e.text}" for e in excerpts)
        self.text = " ".join(text.lower().replace("\u2019", "'").split())
        self.dates, rest = dates_in(text)
        self.numbers = set(_numbers(rest))   # dates are taken out first: a day of the month is not a dose
        self.stems: set[str] = set()
        for w in words(rest):
            self.stems.add(stem(w))
            for part in re.split(r"[\-/.']", w):
                if part:
                    self.stems.add(stem(part))
        self._by_start: dict[str, list[str]] = {}
        for s in self.stems:
            self._by_start.setdefault(s[:5], []).append(s)
        # how often each word appears, and how often right after a denial
        self._seen: dict[str, int] = {}
        self._denied: dict[str, int] = {}
        for clause in _CLAUSE.split(rest):
            tokens = words(clause)
            for i, w in enumerate(tokens):
                s = stem(w)
                self._seen[s] = self._seen.get(s, 0) + 1
                if _denied(tokens, i):
                    self._denied[s] = self._denied.get(s, 0) + 1
        # every word the excerpts deny somewhere, before or after it ("negative for malignancy",
        # "malignancy ruled out", "COVID PCR: negative")
        self._ever_denied = {s for s, n in self._denied.items() if n}
        for part in _SENTENCE.split(rest):
            tokens = words(part)
            self._ever_denied.update(stem(w) for i, w in enumerate(tokens)
                                     if _denied_after(tokens, i, _NEG_AFTER_RECORD))
        # the numbers of each medicine's record, by the words of its name ("Metformin")
        self.titled: list[tuple[frozenset, set]] = []
        for e in excerpts:
            if not e.record.kind.startswith(("Medicine", "Medication")):
                continue
            names = frozenset(stem(w) for w in words(e.record.title)) - ALLOW
            self.titled.append((names, set(_numbers(dates_in(f"{e.record.head()}\n{e.text}")[1]))))
        self.titles = set().union(*(names for names, _ in self.titled)) if self.titled else set()
        # where each number stands: as the value a line names ("Glucose: 104 mg/dL"), inside a
        # reference range, or anywhere else
        self.free: set[str] = set()
        self.ranged: set[str] = set()
        self.bound: dict[str, list[frozenset]] = {}
        self.labels: set[str] = set()
        # every line: the test it names (if it names one), its numbers, and whether it carries a flag
        self.lines: list[tuple[frozenset, set, bool]] = []
        for line in rest.split("\n"):
            spans = [(m.start(), m.end()) for m in _RANGE_SPAN.finditer(line)]
            label = _LABEL.match(line)
            self.lines.append((frozenset(stem(w) for w in words(label.group(1))) - ALLOW if label else frozenset(),
                               set(_numbers(line)), bool(_FLAGGED.search(line))))
            for m in _NUMBER.finditer(line):
                n = _norm_number(m.group(0))
                if any(a <= m.start() < b for a, b in spans):
                    self.ranged.add(n)
                elif label and m.start() == label.end():
                    names = frozenset(stem(w) for w in words(label.group(1))) - ALLOW
                    self.bound.setdefault(n, []).append(names)
                    self.labels |= names
                else:
                    self.free.add(n)

    def number_ok(self, number: str, before: list[str], range_said: bool) -> bool:
        """A number of a sentence stands in these excerpts as the sentence uses it: in the record
        the words just before it name ("Metformin 500 mg"), a range bound only where the sentence
        speaks of a range, and a value a line names ("Glucose: 104") only for that line's test."""
        near = {stem(w) for w in before[-5:]}
        titles = near & self.titles
        if titles and not any(titles & names and number in numbers for names, numbers in self.titled):
            return False
        if number in self.free or (range_said and number in self.ranged):
            return True
        bound = self.bound.get(number)
        if not bound:
            return False
        named = near & self.labels
        return not named or any(named & names for names in bound)

    @property
    def tests(self) -> list[frozenset]:
        """The tests these excerpts give a value for, each by the words of its name."""
        return [names for names, _numbers_, _flag in self.lines if names]

    def in_range_ok(self, sentence: str) -> bool:
        """A sentence may put a value in its range ("is in the reference range", "in range") when
        the excerpts say so in those words, or when no line it speaks of carries a flag. The line
        is found by a word of the test's name or a number of its line, in the same half of the
        sentence; when that half names none, in the whole sentence; when the sentence names none,
        every line counts."""
        for m in _IN_RANGE.finditer(sentence):
            if " ".join(m.group(0).split()) in self.text:
                continue                               # the record's own words
            before = _HALF.split(sentence[:m.start()])[-1]
            after = _HALF.split(sentence[m.end():])[0]
            for part in (f"{before} {m.group(0)} {after}", sentence):
                stems, numbers = _stems_said(part), set(_numbers(dates_in(part)[1]))
                spoken = [flag for names, have, flag in self.lines if names & stems or numbers & have]
                if spoken:
                    break
            else:
                spoken = [flag for _names, _have, flag in self.lines]
            if any(spoken):
                return False
        return True

    def ever_denied(self, word: str) -> bool:
        return stem(word) in self._ever_denied

    def only_denied(self, word: str) -> bool:
        """Every use of this word in the excerpts comes right after a denial."""
        s = stem(word)
        return self._seen.get(s, 0) > 0 and self._denied.get(s, 0) == self._seen[s]

    def has_word(self, word: str) -> bool:
        s = stem(word)
        if s in self.stems or s in ALLOW:
            return True
        if any(_same(s, other) for other in self._by_start.get(s[:5], ())):
            return True
        for way in _SAME_THING.get(s, ()):       # "HbA1c" for a record that says "Hemoglobin A1c"
            if all(w in self.stems for w in way):
                return True
        glued = _GLUED.fullmatch(word)          # "500mg": the number is checked as a number
        if glued:
            return self.has_word(glued.group(1))
        parts = [p for p in re.split(r"[\-/.']", word) if p]
        return len(parts) > 1 and all(p.isdigit() or self.has_word(p) for p in parts)


# Bind common, direct lab statements to one visible row. This is an additional
# veto, not an alternate path around any of the general citation checks.
_LAB_CLAUSE = re.compile(r"[;\n]|(?<=[.!?])\s+|\s+(?:and|while|but)\s+", re.I)
_LAB_VALUE = re.compile(r"\s*(?:(?:result|level|value)\s*)?(?:was|is|of|at|=|:)?\s*"
                        r"(?P<num>[-−]?\d+(?:\.\d+)?)(?![\d.,]\d)"
                        r"(?:\s*(?P<unit>(?:[a-zA-Zμµ]+|10\*\d+)/(?:[a-zA-Zμµ]+)|%)(?![a-zA-Z/]))?", re.I)


def _lab_binding(text: str, cited: list[Excerpt]) -> bool:
    if not any(e.record.lab_rows for e in cited):
        return True
    facts = {}
    for e in cited:
        if e.record.card != 'labs':
            continue
        lines = set(line.strip() for line in e.text.splitlines())
        for name, value, unit, rendered in e.record.lab_rows:
            if name and value and rendered.strip() in lines:
                facts.setdefault(name.casefold(), []).append((value, unit, e.record.date))
    return lab_rows_match(text, facts)


def lab_rows_match(text: str, facts: dict[str, list[tuple[str, str, str]]]) -> bool:
    """Extra veto for a stated label followed by a value, optional unit and date."""
    if not facts:
        return True
    for part in _LAB_CLAUSE.split(text):
        stated, rest = dates_in(part)
        for name, rows in facts.items():
            if name not in rest.casefold():
                continue
            for label in re.finditer(r'(?<!\w)' + re.escape(name) + r'(?!\w)', part, re.I):
                m = _LAB_VALUE.match(part, label.end())
                if not m:
                    continue
                # Skip a date immediately after the label, not a measured value.
                if re.match(r'[-/]\d{1,2}[-/]\d', part[m.end('num'):]):
                    continue
                num, unit = _norm_number(m['num']), m['unit']
                def supported(row):
                    raw, recorded, when = row
                    if not re.fullmatch(r'[-−]?\d+(?:\.\d+)?', raw) or _norm_number(raw) != num:
                        return False
                    if unit and unit != recorded:
                        return False
                    return all(_date_carried(d, dates_in(when)[0]) for d in stated)
                if not any(supported(row) for row in rows):
                    return False
    return True


def check(text: str, cited: list[Excerpt]) -> Verdict:
    """Is this sentence carried by the excerpts it cites?"""
    sentence = " ".join(str(text or "").split())
    if not sentence or len(sentence) > MAX_SENTENCE_CHARS:
        return Verdict(False, SHAPE)
    if not cited:
        return Verdict(False, NO_SOURCE)
    low = sentence.lower().replace("’", "'")
    if _DIRECTIVE.search(low):
        return Verdict(False, ADVICE)
    if _ABOUT_YOU.search(low) or _ASSERTS.search(low):
        return Verdict(False, ABOUT_YOU)
    support = Support(cited)
    for m in _INTERPRET.finditer(low):
        if " ".join(m.group(0).split()) not in support.text:
            return Verdict(False, ABOUT_YOU)
    stated, rest = dates_in(low)
    bad_dates = [d for d in stated if not _date_carried(d, support.dates)]
    if bad_dates:
        return Verdict(False, DATE, ["-".join("?" if p is None else str(p) for p in d) for d in bad_dates])
    bad_numbers = [n for n in _numbers(rest) if n not in support.numbers]
    if bad_numbers:
        return Verdict(False, NUMBER, bad_numbers)
    for m in _NUMBER.finditer(rest):
        clause = re.split(r"[;\n]", rest[:m.start()])[-1]
        earlier = list(_NUMBER.finditer(clause))
        named = clause[earlier[-1].end():] if earlier else clause
        if not support.number_ok(_norm_number(m.group(0)), words(named), bool(_RANGE_SAID.search(clause))):
            return Verdict(False, NUMBER, [_norm_number(m.group(0))])
    if not _lab_binding(sentence, cited):
        return Verdict(False, NUMBER, ["lab association"])
    bad_words = []
    for w in words(rest):
        if _NUMERIC.fullmatch(w) or len(w) < 2:
            continue
        if not support.has_word(w):
            bad_words.append(w)
    if bad_words:
        return Verdict(False, TERM, bad_words)
    flipped = []
    for clause in _CLAUSE.split(rest):
        tokens = words(clause)
        for i, w in enumerate(tokens):
            if stem(w) in ALLOW or w in _NEG or _NUMERIC.fullmatch(w):
                continue
            if support.only_denied(w) and not _denied(tokens, i, NEG_REACH + 1):
                flipped.append(w)
    if flipped:
        return Verdict(False, NEGATION, flipped)
    # nor may it deny what the excerpts only state: "no ganglion cyst", "malignancy ruled out"
    added = []
    for clause in _CLAUSE.split(rest):
        tokens = words(clause)
        for i, w in enumerate(tokens):
            if stem(w) in ALLOW or w in _NEG or _NUMERIC.fullmatch(w):
                continue
            if _denied_here(tokens, i) and not support.ever_denied(w):
                added.append(w)
    if added:
        return Verdict(False, NEGATION, added)
    # nor may it put a value in its range when the line it speaks of carries a flag
    if not support.in_range_ok(rest):
        return Verdict(False, TERM, ["in range"])
    if not preserved(sentence, cited):
        return Verdict(False, "context")
    return Verdict(True)


# Words that place a record first or last in time: "the most recent HbA1c", "most recently", "the
# first visit". Not "last night", "in the last 6 months", "first-line".
_NEWEST_WORDS = re.compile(r"\bmost\s+recently\b|(?<!\bat\s)\b(?:most\s+recent|latest|newest|last)\b"
                           r"(?!\s+(?:\d+|few|several|couple|name|night|week|weeks|month|months|year|years)\b)")
_OLDEST_WORDS = re.compile(r"\b(?:first|earliest|oldest)\b(?![\s-]+(?:line|name)\b)")


def _day_said(d: tuple) -> str:
    year, month, day_ = d
    return f"{year:04d}" + (f"-{month:02d}" if month else "") + (f"-{day_:02d}" if month and day_ else "")


def order_ok(text: str, cited: list[Excerpt], found: list[Excerpt]) -> bool:
    """A sentence that calls a record the latest (or the first) is kept only when no excerpt
    found for the question, of the same card and about the same thing, is dated after (or before)
    the date the sentence gives, or the date of the record it cites. The same thing: an excerpt
    that carries every subject word of the sentence, or that gives a value for the test the
    sentence names ("the most recent Hemoglobin A1c", whatever else the sentence says of it), or,
    when the sentence names no test, whose title holds the title words the sentence uses ("the
    latest Metabolic Panel"). When the cited record itself says "latest" or "first", it is the
    record speaking."""
    low = " ".join(str(text or "").lower().replace("’", "'").split())
    support = Support(cited)
    claims = []
    for pattern, newest in ((_NEWEST_WORDS, True), (_OLDEST_WORDS, False)):
        m = pattern.search(low)
        if m and m.group(0) not in support.text:
            claims.append(newest)
    if not claims:
        return True
    stated, rest = dates_in(low)
    said_days = [_day_said(d) for d in stated if d[0] is not None]
    own_days = [e.record.date for e in cited if e.record.date]
    subject = [w for w in words(rest) if len(w) > 1 and not _NUMERIC.fullmatch(w)
               and stem(w) not in ALLOW and w not in _NEG]
    cards = {e.record.card for e in cited}
    stems = _stems_said(rest)
    tests = [names for names in support.tests if names <= stems]
    titles = stems & (set().union(*({stem(w) for w in words(e.record.title)} for e in cited)) - ALLOW)

    def alike(e: Excerpt) -> bool:
        other = Support([e])
        if all(other.has_word(w) for w in subject):
            return True
        if tests:
            return any(names <= have for names in tests for have in other.tests)
        return bool(titles) and titles <= {stem(w) for w in words(e.record.title)}

    same = [e.record.date for e in found if e.record.card in cards and e.record.date and alike(e)]
    for newest in claims:
        pick = max if newest else min
        said = pick(said_days or own_days or [""])
        if not said or not same:
            continue
        edge = pick(same)[:len(said)]
        if (said < edge) if newest else (said > edge):
            return False
    return True


def apply(sentences, by_key: dict[str, Excerpt]) -> tuple[list[dict], dict]:
    """(kept, dropped). `sentences`: the model's [{"text", "sources"}].
    kept: [{"text", "sources": [keys of retrieved excerpts]}], at most
    MAX_SENTENCES. dropped: {"count", "reasons": {reason: n}} — never the text."""
    kept: list[dict] = []
    reasons: dict[str, int] = {}

    def drop(reason: str) -> None:
        reasons[reason] = reasons.get(reason, 0) + 1

    seen = set()
    for item in sentences if isinstance(sentences, list) else []:
        if isinstance(item, str):
            item = {"text": item, "sources": []}
        if not isinstance(item, dict) or not isinstance(item.get("text"), str):
            drop(SHAPE)
            continue
        text, inline = split_keys(item["text"])
        named = item.get("sources")
        named = named if isinstance(named, list) else [named] if isinstance(named, str) else []
        keys: list[str] = []
        for k in [*named, *inline]:
            m = _KEY.fullmatch(str(k).strip().strip("[]()")) if isinstance(k, (str, int)) else None
            key = f"S{int(m.group(1))}" if m else ""
            if key in by_key and key not in keys:
                keys.append(key)
        verdict = check(text, [by_key[k] for k in keys])
        if verdict.ok and not order_ok(text, [by_key[k] for k in keys], list(by_key.values())):
            verdict = Verdict(False, TERM, ["order"])     # "the latest" when a newer one was found
        if not verdict.ok:
            drop(verdict.reason)
            continue
        if text.lower() in seen:
            continue
        seen.add(text.lower())
        if len(kept) >= MAX_SENTENCES:
            drop(SHAPE)
            continue
        kept.append({"text": text, "sources": keys})
    return kept, {"count": sum(reasons.values()), "reasons": reasons}


def missing_parts(items, question: str) -> list[str]:
    """What the model says the records do not hold, kept only when it repeats
    the question: every meaningful word of an entry must be a word of the
    question. Anything else the model adds here is dropped."""
    asked = {stem(w) for w in words(question)}
    out: list[str] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, str):
            continue
        text = " ".join(item.split()).strip(" .")
        if not text or len(text) > MAX_MISSING_CHARS:
            continue
        ok = True
        for w in words(text):
            s = stem(w)
            if s in ALLOW or s in asked or any(_same(s, a) for a in asked):
                continue
            ok = False
            break
        if ok and text.lower() not in (x.lower() for x in out):
            out.append(text)
        if len(out) >= MAX_MISSING:
            break
    return out
