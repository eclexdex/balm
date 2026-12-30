"""balm.core.onboard_read — the set-up interview's answers, read into the
entries a person can keep (ERRATA E37).

The interview asks for health problems, medicines and past events in the
person's own words. Each thing they name becomes one entry on the review
screen, which they tick, edit or leave before anything is saved to a card.

Two readers, both on this server only:

- model_read(): BALM's own text model, through the AI client (the LAN gate,
  pinned deployments on BALM's own machines, gate fallbacks off; nothing
  goes to an outside service). Used only when the person has allowed
  ``ai_processing``. The model is told to copy each thing exactly as
  written; every entry it returns is checked against the person's own
  words, and an answer with any entry that is not in them is read by the
  rules instead (nothing the model wrote is kept for that answer). The check
  compares whole words: case, width, punctuation and symbols aside, but a
  number is kept whole ("2.5" is not "25", ERRATA E41). What is kept is the
  person's own writing of each entry, never the model's. An answer is read
  by the rules too when the reply leaves its list out, when the rules find
  an allergy in it that no entry of the model's covers, when a dose written
  in the medicines answer is not whole in an entry (a medicine left out, or
  its dose cut off), or when the model names an allergy in words the person
  did not write (ERRATA E41).
- rule_read(): no model. Splits at line ends, semicolons and commas (never a
  comma inside a number, never at "and"), leaves out what the person says
  they do not have, and takes "allergic to X" as an allergy. A piece that
  denies one thing and names another ("I am not diabetic but I have high
  blood pressure") is kept whole (ERRATA E41). Its entries start unticked:
  the rules cannot tell "Hand, foot and mouth disease" from a list of three,
  so the person decides.

There is no cap on the number of entries.
"""
from __future__ import annotations

import bisect
import json
import re
import unicodedata

from .ai import AIUnavailable

# question id -> (draft kind its entries take, the card, the card's own cap)
SOURCES: dict[str, tuple[str, str, int]] = {
    "medications": ("medicine", "meds", 200),
    "conditions": ("problem", "records", 512),
    "history": ("visit", "visit", 300),
}
ALLERGY = ("allergy", "records", 512)
KIND_CARD = {"medicine": "meds", "problem": "records", "allergy": "records", "visit": "visit"}
KIND_CAP = {"medicine": 200, "problem": 512, "allergy": 512, "visit": 300}
# The model's list for each question, and the list for allergies.
_MODEL_KEYS = {"medications": "medicines", "conditions": "problems", "history": "events"}

PURPOSE = "onboard.read"
READ_TIMEOUT_S = 45.0   # the review page waits for this; past it, the rules read

PROMPT = (
    "You help a person set up their own health record. Below are their typed "
    "answers to three questions. Turn the answers into separate entries, one "
    "for each thing they named. Reply with ONLY one JSON object (no prose, no "
    'markdown fence) of the form {"problems": [...], "medicines": [...], '
    '"allergies": [...], "events": [...]}. Each element is {"text": string}; '
    'an element of "events" also has "date": string or null.\n'
    "Rules:\n"
    '1. "text" is copied EXACTLY from the answer: the person\'s own words for '
    "that one thing, with their spelling, and with a medicine's dose and how "
    'often when they wrote them ("Metformin 1,000 mg twice a day" is ONE '
    "medicine). Never correct, translate, shorten into a code, expand, or add "
    "a word.\n"
    "2. A comma or the word \"and\" inside one thing's name does not split it: "
    '"Hand, foot and mouth disease" is one problem; "1,000 mg" is one number. '
    "Split where the person listed different things, also when they joined "
    'two of them with "and" or "&" ("asthma and eczema", "atrial fibrillation '
    '& heart failure" are two problems each).\n'
    "3. Leave out anything the person says they do not have, do not take or "
    'no longer take ("no diabetes", "not on insulin"), anything about another '
    'person ("my mother had cancer"), and words that name nothing ("none", '
    '"nothing", "not sure").\n'
    '4. An allergy ("allergic to penicillin", "penicillin allergy") goes in '
    '"allergies", whichever answer it is in, with "text" the substance as '
    'written ("penicillin").\n'
    '5. "problems" come only from the health problems answer, "medicines" '
    'only from the medicines answer, "events" only from the past events '
    "answer. A reason written beside a medicine stays in that medicine's "
    'text ("Metformin for my sugar"); it is not a problem.\n'
    '6. For each event, "date" is the date or year exactly as the person '
    "wrote it for that event, or null when they wrote none.\n"
    "7. An answer that names nothing gives no entries.\n"
)
_ANSWER_LABEL = {"conditions": "Health problems answer",
                 "medications": "Medicines answer",
                 "history": "Past events answer"}

# A denial at the start, also after "I", "I'm" or "I've" ("I stopped X",
# "I don't take any"); a curly apostrophe is an apostrophe (ERRATA E41).
_NEGATED = re.compile(
    r"^(?P<i>i(?:['’]m|['’]ve| am| have)?\s+)?"
    r"(?P<deny>no\s+longer|stopped|don['’]?t\s+take|do\s+not\s+take|don['’]?t\s+have|do\s+not\s+have|"
    r"nothing|none|never|not|no|without|denies)\b", re.I)
# A piece that denies one thing and names another is kept, whole, for the
# person to check (ERRATA E41). It names another when it goes on with one of
# these words, carries a dose, or has a part after "and", "&" or a sentence
# end that is not a denial too.
_GOES_ON = re.compile(
    r"\b(?:but|except|other\s+than|apart\s+from|aside\s+from|besides|only|just|started|now)\b(?=\W+\w)", re.I)
_PARTS_OF = re.compile(r"\s(?:and|&)\s+|[.!?]\s+", re.I)
# After "I" ("I have no", "I've never", "I am not", "I don't have", "I don't
# take"), only a plain denial is left out: of allergies, problems, medicines
# or surgery, or of "any ..." of them. "I have no thyroid", "I am not able to
# walk far" and "I don't take my Testmed every day" name something. These are
# the words of a plain one.
_PLAIN = frozenset(
    "a an the any anything of to on at all else either or nor really sure that i im am know had have taken "
    "take taking been got known aware allergic allergy allergies problem problems issue issues condition "
    "conditions illness illnesses medicine medicines medication medications meds drug drugs pill pills "
    "prescription prescriptions surgery surgeries operation operations history health medical surgical "
    "major serious chronic other past regular more anymore right now currently moment this time".split())
_NONE_WORDS = frozenset({
    "none", "no", "nothing", "nope", "n/a", "na", "not really", "no thanks",
    "i don't know", "i dont know", "not sure", "nothing else", "not that i know of",
    "no major problems", "i don't have any", "i dont have any", "-",
})
_ALLERGY_RES = (
    re.compile(r"^(?:i(?:['’]m| am)\s+)?allergic\s+to\s+(.+)$", re.I),
    re.compile(r"^(?:an?\s+)?allerg(?:y|ies)\s+to\s+(.+)$", re.I),
    re.compile(r"^(.+?)\s+allerg(?:y|ies)$", re.I),
    re.compile(r"^(?:(?:yo\s+)?soy\s+)?al[eé]rgic[oa]s?\s+(?:a(?:\s+(?:la|el|los|las))?|al)\s+(.+)$", re.I),
)
# A dose as people write one: "5 mg", "1,000 mg", ".5 mg", "2 puffs".
_DOSE = re.compile(
    r"(?<![\w.,])(?:\d+(?:[.,]\d+)*|[.,]\d+)\s*(?:mg|mcg|µg|μg|ug|g|kg|ml|l|iu|units?|meq|%|puffs?|"
    r"drops?|sprays?|tablets?|tabs?|capsules?|caps?|pills?)(?![a-z])", re.I)
# "X allergies" names an allergy, unless X is a medicine taken for them: it
# says "for" or carries a dose ("Montelukast 10 mg at bedtime for allergies").
_FOR = re.compile(r"\bfor\b", re.I)
# A comma splits unless it sits between two digits (1,000).
_RULE_SPLIT = re.compile(r"[;\n]+|(?<!\d),|,(?!\d)")
_DATE_IN_TEXT = re.compile(
    r"\b(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(?:\d{1,2}(?:st|nd|rd|th)?,?\s+)?\d{4}|"
    r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\s+\d{4}|"
    r"(?:19|20)\d{2})\b", re.I)


_APOSTROPHES = frozenset("'’ʼ")
_DECIMAL_MARKS = frozenset(".,")
_VARIATION = re.compile(r"[\ufe00-\ufe0f]")


def _cat(ch: str) -> str:
    return unicodedata.category(ch)


def _words(s: str) -> list[tuple[int, int, str]]:
    """The words of ``s`` as [(start, end, word)], each word in NFKC and
    casefold (ERRATA E41). A word is letters and digits with the marks on
    them. An apostrophe inside a word joins it ("don't" = "dont"); a "." or
    "," between two digits, or before a digit where a word starts, is part of
    the number ("2.5", "1,000" and ".5" stay whole). Every other punctuation
    mark, symbol, emoji or space only parts words."""
    s = s or ""
    out: list[tuple[int, int, str]] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if _cat(c)[0] not in "LN" and not (c in _DECIMAL_MARKS and i + 1 < n and _cat(s[i + 1]) == "Nd"):
            i += 1
            continue
        j = i + 1
        while j < n:
            c = s[j]
            if _cat(c)[0] in "LNM":
                j += 1
            elif c in _APOSTROPHES and j + 1 < n and _cat(s[j + 1])[0] in "LN":
                j += 1
            elif c in _DECIMAL_MARKS and j + 1 < n and _cat(s[j - 1]) == "Nd" and _cat(s[j + 1]) == "Nd":
                j += 1
            else:
                break
        word = "".join(ch for ch in s[i:j] if ch not in _APOSTROPHES)
        out.append((i, j, _VARIATION.sub("", unicodedata.normalize("NFKC", word).casefold())))
        i = j
    return out


def norm(s: str) -> str:
    """For the 'is it in their own words' check: the words of ``s`` (see
    _words). Case, width, punctuation and symbols do not count ("Hand, foot"
    = "hand foot", "Type-2" = "type 2"); a number does, whole ("2.5" is not
    "25", "1,000" is not "1000")."""
    return " ".join(w for _a, _b, w in _words(s))


def _find_all(have: list[tuple[int, int, str]], want: list[str]) -> list[int]:
    """Every place (word index) where the words ``want`` stand in a row in ``have``."""
    n = len(want)
    if not n:
        return []
    return [i for i in range(len(have) - n + 1)
            if have[i][2] == want[0] and all(have[i + k][2] == want[k] for k in range(1, n))]


_PARTS = frozenset(",;.:!?")


def _attached(answer: str, a: int, b: int) -> tuple[int, int]:
    """[a, b) widened over marks written onto its first and last word ("1%",
    "(Coumadin)", a quote), never over a space or a comma, full stop or the
    like, nor over a mark that joins the next word ("drops/day")."""
    def closing(c):  # "%", ")", a closing quote, a symbol; never a dash or an opening bracket
        k = _cat(c)
        return bool(_VARIATION.match(c)) or not (c.isspace() or c in _PARTS or k[0] in "LNM"
                                                 or k in ("Pd", "Ps", "Pi"))

    def opening(c):  # "(", an opening quote
        return _cat(c) in ("Ps", "Pi") or c in "\"'"

    j = b
    while j < len(answer) and closing(answer[j]):
        j += 1
    if j == len(answer) or answer[j].isspace() or answer[j] in _PARTS:
        b = j
    i = a
    while i > 0 and opening(answer[i - 1]):
        i -= 1
    if i == 0 or answer[i - 1].isspace() or answer[i - 1] in _PARTS:
        a = i
    return a, b


def _own(answer: str, have: list[tuple[int, int, str]], text: str) -> tuple[str, set[int]] | None:
    """(the person's own writing of ``text`` in ``answer``, the word indices it
    covers wherever it stands), or None when its words are not there in that
    order, whole."""
    want = [w for _a, _b, w in _words(text)]
    at = _find_all(have, want)
    if not at:
        return None
    first, n = at[0], len(want)
    a, b = _attached(answer, have[first][0], have[first + n - 1][1])
    return answer[a:b], {i + k for i in at for k in range(n)}


# A "." that opens a number stays: ".5 mg" is not "5 mg" (ERRATA E41).
_LEAD = re.compile(r"^(?:[\s!?\"']|\.(?!\d))+")


def _clean(item: str) -> str:
    return _LEAD.sub("", item.rstrip(" .!?\t\"'")).strip()


_NONE = frozenset(norm(w) for w in _NONE_WORDS)


def _denied(part: str, qid: str | None) -> bool:
    """Is this part of a piece no words, "none" and the like, or a denial that
    names nothing else?"""
    part = _clean(part)
    low = norm(part)
    if not low or low in _NONE:
        return True
    m = _NEGATED.match(part)
    if not m or _GOES_ON.search(part, m.end()):
        return False
    if " ".join(m.group("deny").lower().split()) in ("stopped", "no longer"):
        return qid == "medications"  # a medicine stopped; elsewhere "I stopped breathing"
    if m.group("i"):
        return all(w in _PLAIN for _a, _b, w in _words(part[m.end():]))
    return True


def _is_nothing(item: str, qid: str | None = None) -> bool:
    """Does this piece of the answer to question ``qid`` name nothing? Only
    when every part of it is a denial ("I don't take any medicines. No
    allergies.") and it carries no dose. When that is not clear the piece is
    kept, whole, for the person to check (ERRATA E41)."""
    return not _DOSE.search(item) and all(_denied(part, qid) for part in _PARTS_OF.split(item))


def _allergen(item: str) -> str | None:
    if _NEGATED.match(item.strip()):
        return None  # a denial that was kept stays whole ("I have no latex allergy")
    for rx in _ALLERGY_RES:
        m = rx.match(item.strip())
        if m:
            if rx is _ALLERGY_RES[2] and (_FOR.search(m.group(1)) or _DOSE.search(m.group(1))):
                continue  # a medicine taken for allergies, not an allergy to it
            got = _clean(m.group(1))
            return got or None
    return None


def _pieces(text: str, qid: str | None = None) -> list[tuple[int, int, str]]:
    """[(start, end, words)]: each piece of one answer (to question ``qid``)
    the rules split it into that names something, and where it stands in the
    answer."""
    out: list[tuple[int, int, str]] = []
    pos = 0
    for m in [*_RULE_SPLIT.finditer(text), None]:
        end = m.start() if m else len(text)
        part = text[pos:end]
        item = _clean(part)
        if item and not _is_nothing(item, qid):
            start = pos + part.find(item)
            out.append((start, start + len(item), item))
        pos = m.end() if m else len(text)
    return out


def rule_items(text: str, qid: str | None = None) -> list[tuple[str, str]]:
    """[(kind hint, words)] from one answer, no model: kind hint is "allergy"
    or "" (the question's own kind). ``qid`` is the question answered:
    "I stopped X" is left out of the medicines answer only."""
    out: list[tuple[str, str]] = []
    for _a, _b, item in _pieces(text or "", qid):
        allergen = _allergen(item)
        out.append(("allergy", allergen) if allergen else ("", item))
    return out


def _date_of(text: str) -> str | None:
    m = _DATE_IN_TEXT.search(text or "")
    return m.group(0) if m else None


def rule_read(raw: dict, answered) -> dict:
    """{question id: [entry]} for each answered draft question, by the rules."""
    answered = set(answered or ())
    out: dict[str, list[dict]] = {}
    for qid, (kind, _card, _cap) in SOURCES.items():
        text = raw.get(qid)
        if qid not in answered or not isinstance(text, str):
            continue
        entries = []
        for hint, words in rule_items(text, qid):
            k = hint or kind
            e = {"kind": k, "text": words[:KIND_CAP[k]]}
            if k == "visit":
                e["said_date"] = _date_of(words)
            entries.append(e)
        out[qid] = entries
    return out


def _model_lists(reply: str) -> dict | None:
    s = (reply or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    try:
        obj = json.loads(s)
    except ValueError:
        i = s.find("{")
        if i < 0:
            return None
        try:
            obj = json.JSONDecoder().raw_decode(s, i)[0]
        except ValueError:
            return None
    keys = ("problems", "medicines", "allergies", "events")
    if not isinstance(obj, dict) or not any(k in obj for k in keys):
        return None  # none of the lists asked for ({} included) is no read at all
    lists = {}
    for key in keys:
        if key not in obj:
            lists[key] = None  # left out: no read of that list (ERRATA E41)
            continue
        if not isinstance(obj[key], list):
            return None
        lists[key] = obj[key]
    return lists


def _texts(items) -> list[tuple[str, str | None]] | None:
    """[(text, date)] from a model list, or None when it is not that shape
    (a list left out of the reply included)."""
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict) or not isinstance(it.get("text"), str):
            return None
        date = it.get("date")
        out.append((_clean(it["text"]), date.strip() if isinstance(date, str) and date.strip() else None))
    return [(t, d) for t, d in out if t]


def model_read(ai, raw: dict, answered, *, user_id: str) -> tuple[dict, dict]:
    """({question id: [entry]}, {question id: "model" | "rules"}).

    One call for all answers. Raises AIUnavailable when there is no usable
    reply at all (the caller then reads everything by the rules)."""
    answered = set(answered or ())
    asked = [q for q in SOURCES if q in answered and isinstance(raw.get(q), str) and raw[q].strip()]
    if not asked:
        return {}, {}
    text = PROMPT + "\n".join(
        f"{_ANSWER_LABEL[q]}:\n<<<\n{raw[q]}\n>>>" for q in ("conditions", "medications", "history") if q in asked)
    res = ai.chat([{"role": "user", "content": text}], role="chat", json_mode=True,
                  thinking=False, temperature=0.0, timeout_s=READ_TIMEOUT_S,
                  purpose=PURPOSE, user_id=user_id)
    lists = _model_lists(res.text)
    if lists is None:
        raise AIUnavailable("the model's reply was not the entries asked for")
    rules = rule_read(raw, answered)
    have = {q: _words(raw[q]) for q in asked}
    covered: dict[str, set[int]] = {q: set() for q in asked}
    found: dict[str, list[tuple[str, str | None]]] = {}
    by: dict[str, str] = {}
    for qid in asked:
        got = _texts(lists[_MODEL_KEYS[qid]])
        # each entry in the person's own writing; a list left out, or an entry
        # not in their words, and the rules read that answer
        own = None if got is None else [(_own(raw[qid], have[qid], t), d) for t, d in got if norm(t)]
        if own is None or any(o is None for o, _d in own):
            by[qid] = "rules"
            continue
        found[qid] = []
        for (span, idx), d in own:
            covered[qid] |= idx
            when = _own(raw[qid], have[qid], d) if d else None
            found[qid].append((span, when[0] if when else None))
        by[qid] = "model"
    allergies = _texts(lists["allergies"])
    if allergies is None:  # left out or not entries: no answer counts as read by the model
        allergies = []
        by = dict.fromkeys(by, "rules")
    spots = []  # for each allergy: [(question id, the person's own writing of it)]
    reworded = False
    for t, _d in allergies:
        if not norm(t):
            continue
        at = [(q, o) for q in asked for o in [_own(raw[q], have[q], t)] if o is not None]
        if not at:
            reworded = True  # in words the person did not write
            continue
        for q, (_span, idx) in at:
            covered[q] |= idx
        spots.append([(q, span) for q, (span, _idx) in at])
    if reworded:
        # The person's own allergy words are offered by the rules: the answers
        # whose rules read holds an allergy, or every answer when none does.
        holds = [q for q in asked if any(e["kind"] == "allergy" for e in rules.get(q, []))]
        for q in holds or asked:
            by[q] = "rules"
    # An allergy the rules find that no entry of the model's covers, or a dose
    # written in the medicines answer that is not whole in one, was left out
    # or cut off: that answer is read by the rules. Every dose is checked, so
    # a medicine joined to another with "and" is not lost with it. (Not every
    # piece the rules keep: the model rightly leaves out other people, things
    # stopped, "idk" and the like.)
    for q in asked:
        if by[q] != "model":
            continue
        starts = [a for a, _b, _w in have[q]]
        for a, b, item in _pieces(raw[q], q):
            spans = [(a, b, False)] if _allergen(item) is not None else []  # (from, to, every word of it)
            if q == "medications":
                spans += [(a + m.start(), a + m.end(), True) for m in _DOSE.finditer(item)]
            for x, y, whole in spans:
                inside = set(range(bisect.bisect_left(starts, x), bisect.bisect_left(starts, y)))
                if inside and not (inside <= covered[q] if whole else inside & covered[q]):
                    by[q] = "rules"
                    break
            if by[q] != "model":
                break
    out: dict[str, list[dict]] = {}
    for q in asked:
        if by[q] != "model":
            out[q] = rules.get(q, [])
            continue
        kind = SOURCES[q][0]
        out[q] = []
        for span, when in found[q]:
            e = {"kind": kind, "text": span[:KIND_CAP[kind]]}
            if kind == "visit":
                e["said_date"] = when
            out[q].append(e)
    # Each allergy goes with the first answer (read by the model) it is in.
    placed: set[str] = set()
    for at in spots:
        home = next(((q, span) for q, span in at if by[q] == "model"), None)
        if home is None or norm(home[1]) in placed:
            continue
        placed.add(norm(home[1]))
        out[home[0]].append({"kind": "allergy", "text": home[1][:KIND_CAP["allergy"]]})
    return out, by
