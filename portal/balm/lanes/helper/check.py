"""balm.lanes.helper.check — what the helper says about a person's records is
checked against those records (ERRATA E40, E41).

Every record excerpt and lab value a tool hands the model gets a key (S1, S2,
...). The model puts the key after anything it says the records show. Here,
every number and date in a sentence with a key must be in the source(s) it
names (Ask's own number and date readers, so "7.4" is not carried by "7.40
mg/dL"'s neighbour "7" and a day of the month is not a dose). A sentence
naming a key that was never handed out fails too. Sentences without a key
(general knowledge, advice, how BALM works) are not checked here; the prompt
keeps record facts out of them.

E41: a key written after the full stop ("... 2026. [S1]") belongs to the
sentence before it, and so does a key on a line of its own. Such a key stands
between two sentences, so the one after it is checked against it too when it
has no key of its own and holds a number or a date ("Here is what I found.
[S1] Your A1c was 9.9%." fails). An abbreviation
("Oct.", "Dr.", "e.g.") or a German day ("14. Oktober") does not end a
sentence; a sentence may open with any capital letter, "¿" or "¡". Dates in
Spanish, French, German, Italian and Portuguese, day-first dates ("14 de
octubre", "the 14th of October", "14/10/2026", "14.10.2026") and decimal
commas ("7,2") are read as what they are. Every source is the signed-in
person's own record, so a keyed sentence that speaks of someone else (a
spouse, a parent, a name the person gave for someone else) fails unless its
source names them too. A relation word counts only when it is someone's ("my
wife", "Mom's"; not the Spanish "son"); a clinician named with a title ("Dr.
Patel's test"), a condition named after someone ("Gilbert's syndrome") and a
name in the title of a source handed out this turn ("Metformin's dose" with
the medicine list) are not someone else.
"""
from __future__ import annotations

import re

from balm.lanes.ask.threads import CARDS as CONTEXT_CARDS, preserves_text
from balm.lanes.ask.guard import _KEY_MARK, _date_carried, _numbers, dates_in, split_keys, lab_rows_match

_LIST_MARK = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+")
_GAP = re.compile(r"\s+")
# A stop followed by key marks, at the end of the text before a gap.
_STOP_THEN_KEYS = re.compile(r"[.!?](?:" + _KEY_MARK.pattern + r")+$", _KEY_MARK.flags)
_OPENERS = "\"'(*[“‘«„¿¡"
# Words a full stop follows without ending the sentence ("Oct. 3", "Dr. Lee").
_ABBREVIATIONS = frozenset(("jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
                            "dr", "mr", "mrs", "ms", "prof", "st", "vs", "approx", "e.g", "i.e"))
_LAST_WORD = re.compile(r"(?<![\w.])((?:[A-Za-z]\.)*[A-Za-z]+)\.$")
_WORDY = re.compile(r"[^\W_]")

# Month names: English (with its abbreviations; "may" is left alone, it is also
# a modal) and Spanish, French, German, Italian and Portuguese.
_EN_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
              "october", "november", "december")
_MONTH_NUMBER: dict[str, int] = {}
for _n, _names in enumerate((
        "january jan enero janvier januar jänner gennaio janeiro",
        "february feb febrero février fevrier februar febbraio fevereiro",
        "march mar marzo mars märz maerz março marco",
        "april apr abril avril aprile",
        "mayo mai maggio maio",
        "june jun junio juin juni giugno junho",
        "july jul julio juillet juli luglio julho",
        "august aug agosto août aout",
        "september sep sept septiembre setiembre septembre settembre setembro",
        "october oct octubre octobre oktober ottobre outubro",
        "november nov noviembre novembre novembro",
        "december dec diciembre décembre decembre dezember dicembre dezembro"), 1):
    for _name in _names.split():
        _MONTH_NUMBER[_name] = _n
# the English names and abbreviations (Ask's own readers know them)
_ENGLISH = frozenset("january jan february feb march mar april apr june jun july jul august aug september sep sept "
                     "october oct november nov december dec".split())
_MONTH_WORD = "|".join(sorted(_MONTH_NUMBER, key=len, reverse=True))
_OTHER_MONTH_WORD = "|".join(sorted(set(_MONTH_NUMBER) - _ENGLISH, key=len, reverse=True))
_YEAR = r"((?:19|20)\d{2})(?!\d)(?![.,]\d)"
# "14 de octubre de 2026", "le 1er octobre", "am 14. Oktober 2026", "the 14th of October"
_DAY_MONTH = re.compile(
    rf"(?<![\w.,])(\d{{1,2}})(?:st|nd|rd|th|er|º|ª|°)?\.?\s+(?:de\s+|of\s+)?({_MONTH_WORD})\b\.?"
    rf"(?:,?\s+(?:de\s+|del\s+)?{_YEAR})?", re.I)
# "octubre de 2026", "octobre 2026" (English is read by Ask's own readers)
_MONTH_YEAR = re.compile(rf"\b({_OTHER_MONTH_WORD})\s+(?:de\s+|del\s+)?{_YEAR}", re.I)
# "14/10/2026" (day first when the day cannot be a month), "14.10.2026" (always day first)
_NUMERIC_DATE = re.compile(r"(?<![\d./-])(\d{1,2})([./-])(\d{1,2})\2((?:19|20)\d{2})(?![\d/-]|\.\d)")
# "7,2" and "7,25": a decimal comma (a thousands group has three digits)
_DECIMAL_COMMA = re.compile(r"(?<![\d,.])(\d+),(\d{1,2})(?![\d,])")
_DAY_THEN_MONTH = re.compile(rf"\s*({_MONTH_WORD})\b", re.I)

# Words for someone other than the person, by who they are: a keyed sentence
# that uses one needs a source that names that person too (a family history
# entry: "mother: type 2 diabetes").
_RELATIONS = {w: group for group, words in (
    ("spouse", "wife wives husband husbands spouse spouses partner partners boyfriend girlfriend fiance fiancé "
               "fiancee fiancée"),
    ("mother", "mother mothers mom moms mum mums mommy mama"),
    ("father", "father fathers dad dads daddy papa"),
    ("parent", "parent parents"),
    ("child", "son sons daughter daughters child children kid kids stepson stepdaughter"),
    ("sibling", "brother brothers sister sisters sibling siblings"),
    ("grandparent", "grandmother grandma granny grandfather grandpa grandparent grandparents"),
    ("grandchild", "grandson granddaughter grandchild grandchildren"),
    ("relative", "aunt aunts uncle uncles cousin cousins niece nieces nephew nephews"),
    ("friend", "friend friends neighbor neighbors neighbour neighbours roommate coworker colleague"),
) for w in words.split()}
_PRONOUNS = frozenset("he him his himself she her hers herself".split())
_WORD = re.compile(r"[^\W\d_]+")
_RELATION_WORD = "|".join(sorted(_RELATIONS, key=len, reverse=True))
# A relation word counts only when it is someone's: after my/your/his/her/
# their/our ("my wife", "your late father") or with 's ("Mom's"). A bare one
# does not: "son" is Spanish and French, "mama" is Spanish and Portuguese.
_SOMEONES = re.compile(
    r"\b(?:my|your|his|her|their|our)\s+"
    r"(?:(?:ex|late|older|elder|younger|little|big|baby|twin|step|half|foster|adoptive|dear|own)[\s-]+)?"
    rf"({_RELATION_WORD})\b|\b({_RELATION_WORD})['’]s\b", re.I)
# "Maria's labs". Not a person: a condition named after someone ("Gilbert's syndrome").
_NAME_OWNED = re.compile(r"\b([A-Z][^\W\d_]{1,30})['’]s\b"
                         r"(?!\s+(?i:syndrome|disease|palsy|phenomenon|thyroiditis|lymphoma|sarcoma|tumou?r)\b)")
# "Dr. Patel's test", "Nurse Kim's note", "Dr. Anna Patel's": the person's
# clinician, not someone whose records these could be taken for.
_TITLE_BEFORE = re.compile(r"\b(?:(?i:dr|prof)\.?|(?i:doctor|nurse|professor))\s+(?:[A-Z]\.\s+|[A-Z][^\W\d_]+\s+)?$")
# The words of a source's title ("Metformin 500 mg"). "Chest X-ray" does not hold the name "Ray".
_TITLE_WORD = re.compile(r"\b(?<!\b[^\W\d_]-)[^\W\d_]+")
_NAME_AFTER = re.compile(r"\b(?i:my|our)\s+(?:" + _RELATION_WORD + r")\s*,?\s+([A-Z][^\W\d_]{1,30})\b")
_NOT_NAMES = frozenset((
    "it", "what", "that", "this", "there", "here", "who", "where", "how", "when", "why", "let", "he", "she",
    "today", "tomorrow", "yesterday", "everyone", "everybody", "someone", "somebody", "nobody", "one", "balm",
    "doctor", "doctors", "nurse", "dr", "god", "mother", "father", "mom", "dad", "mum", "children", "men", "women",
    "people", "year", "years", "week", "month", "patient", "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday", *_EN_MONTHS,
    # diseases and signs named after someone ("my Hashimoto's") are not a person
    "addison", "alzheimer", "asperger", "barrett", "behcet", "bell", "bright", "crohn", "cushing", "down",
    "dupuytren", "ewing", "gehrig", "graves", "guillain", "hashimoto", "hirschsprung", "hodgkin", "huntington",
    "kaposi", "kawasaki", "marfan", "meniere", "ménière", "paget", "parkinson", "raynaud", "reiter", "sjogren",
    "sjögren", "still", "tourette", "wilms", "wilson"))


# Said of a sentence that was checked against a key written before it.
LENT = "the key written just before this sentence"


class SourceBook:
    """The sources handed to the model in one turn, by key."""

    def __init__(self):
        self.items: dict[str, dict] = {}

    def add(self, *, card: str, title: str, date: str, text: str, href: str) -> str:
        key = f"S{len(self.items) + 1}"
        self.items[key] = {"key": key, "type": "record", "card": card, "title": title, "date": date or "",
                           "href": href or "", "text": text or ""}
        return key

    def public(self, keys) -> list[dict]:
        return [{k: v for k, v in self.items[key].items() if k != "text"} for key in keys if key in self.items]


def _key_tail(before: str) -> int | None:
    """Where the stop is when `before` ends with a stop and then key marks
    ("... 2026. [S1]"), else None."""
    if not before.endswith(("]", ")")):
        return None
    tail = before[-160:]
    m = _STOP_THEN_KEYS.search(tail)
    return len(before) - len(tail) + m.start() if m else None


def _no_end(before: str, after: str) -> bool:
    """The full stop that ends `before` does not end the sentence: it closes an
    abbreviation ("Oct.", "Dr.", "e.g.") or a day written before its month
    ("am 14. Oktober")."""
    m = _LAST_WORD.search(before[-40:])
    if m and m.group(1).lower() in _ABBREVIATIONS:
        return True
    return bool(re.search(r"(?<![\d.])\d{1,2}\.$", before[-4:]) and _DAY_THEN_MONTH.match(after))


def _opens(after: str) -> bool:
    """`after` begins a new sentence: a capital letter or a digit after any
    opening marks; "¿" and "¡" always do. A key mark never does: it belongs to
    the sentence before it."""
    if _KEY_MARK.match(after):
        return False
    for ch in after:
        if ch in "¿¡":
            return True
        if ch not in _OPENERS:
            return ch.isupper() or ch.isdigit()
    return False


def _sentences(body: str) -> list[tuple[int, int]]:
    """(start, end) of each sentence in one line (its list mark already cut off)."""
    out, pos = [], 0
    for gap in _GAP.finditer(body):
        after = body[gap.end():]
        if not after or not _opens(after):
            continue
        before = body[:gap.start()]
        stop = _key_tail(before)
        if stop is not None:
            before = before[:stop + 1]
        elif not before.endswith((".", "!", "?")):
            continue
        if before.endswith(".") and _no_end(before, after):
            continue
        out.append((pos, gap.start()))
        pos = gap.end()
    out.append((pos, len(body)))
    return [(s, e) for s, e in out if body[s:e].strip()]


def _spans(reply: str):
    """(line index, start, end) of each sentence in each line of the reply."""
    for li, line in enumerate(reply.split("\n")):
        lead = _LIST_MARK.match(line)
        start = lead.end() if lead else 0
        for s, e in _sentences(line[start:]):
            yield li, start + s, start + e


def keys_in(reply: str) -> list[str]:
    out: list[str] = []
    for mark in _KEY_MARK.findall(reply or ""):
        for n in re.findall(r"S(\d{1,3})", mark, re.I):
            key = f"S{int(n)}"
            if key not in out:
                out.append(key)
    return out


def unkeyed(text: str) -> str:
    """The text without its key marks: an earlier reply as it goes back to the
    model, whose keys were for that turn's sources only."""
    return _KEY_MARK.sub("", str(text or ""))


def _month(word: str) -> str | None:
    """The English name of the month a matched word names, or None. Matching
    without regard to case also takes a dotless i, a dotted capital I and a
    long s ("julı", "APRİL", "auguſt"), which lower() leaves as they are."""
    n = _MONTH_NUMBER.get(word.casefold().replace("\u0131", "i").replace("\u0307", ""))
    return _EN_MONTHS[n - 1] if n else None


def _plain(text: str) -> str:
    """Dates and decimal numbers in the forms Ask's readers know: a day-first
    or non-English date as "october 14, 2026" (or "2026-10-14"), a decimal
    comma as a point."""
    def numeric(m):
        d, sep, mo, y = int(m.group(1)), m.group(2), int(m.group(3)), m.group(4)
        if sep != "." and not (d > 12 and mo <= 12):
            return m.group(0)  # "10/14/2026" and the ambiguous "05/10/2026" are read the US way
        return f"{y}-{mo:02d}-{d:02d}" if 1 <= d <= 31 and 1 <= mo <= 12 else m.group(0)

    def day_month(m):
        word = m.group(2).lower()
        if word in ("may", "mar") and not m.group(3):
            return m.group(0)  # "3 may help", "2 mar..." are not dates without a year
        month = _month(m.group(2))
        day = int(m.group(1))
        if month is None or not 1 <= day <= 31:
            return m.group(0)
        return f" {month} {day}, {m.group(3)} " if m.group(3) else f" {month} {day} "

    def month_year(m):
        month = _month(m.group(1))
        return f" {month} {m.group(2)} " if month else m.group(0)

    text = _NUMERIC_DATE.sub(numeric, text)
    text = _DAY_MONTH.sub(day_month, text)
    text = _MONTH_YEAR.sub(month_year, text)
    return _DECIMAL_COMMA.sub(r"\1.\2", text)


def others_in(messages) -> frozenset[str]:
    """Who else the person spoke of in their own messages: the names they
    gave for someone else ("Maria's labs", "my wife Maria"; not a clinician
    named with a title, "Dr. Patel's test") and, once they spoke of a relative
    ("my wife", "Mom's"), the pronouns that point at that person. A name also
    turns the pronouns on, in verify, unless a source of the turn is titled with it."""
    names: set[str] = set()
    spoke = False
    for m in messages or []:
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        text = str(m.get("content") or "")
        if _SOMEONES.search(text):
            spoke = True
        found = [n.group(1) for n in _NAME_OWNED.finditer(text) if not _TITLE_BEFORE.search(text[:n.start()])]
        for name in found + _NAME_AFTER.findall(text):
            if not name.isupper() and name.lower() not in _NOT_NAMES and name.lower() not in _RELATIONS:
                names.add(name)
    return frozenset(names | (_PRONOUNS if spoke else set()))


def _someone_else(sentence: str, cited: str, others) -> list[str]:
    """The people other than the person a keyed sentence speaks of that its
    source does not name."""
    source = _WORD.findall(cited.lower())
    have = set(source)
    groups = {_RELATIONS[w] for w in source if w in _RELATIONS}
    someones = {(m.group(1) or m.group(2)).lower() for m in _SOMEONES.finditer(sentence)}
    out: list[str] = []
    for w in _WORD.findall(sentence):
        low = w.lower()
        if low in _RELATIONS:
            bad = low in someones and _RELATIONS[low] not in groups
        elif low in _PRONOUNS:
            bad = low in others and low not in have and not groups
        else:
            bad = w in others and low not in have
        who = w if low not in _RELATIONS and low not in _PRONOUNS else low
        if bad and who not in out:
            out.append(who)
    return out


def _lab_values(items):
    """Only labelled lab lines and the dedicated my_labs tool's value format.
    Do not promote reference ranges, arbitrary notes or upload status to results."""
    facts = {}
    for item in items:
        if item['card'] != 'labs':
            continue
        title = item['title'] or ''
        for line in item['text'].splitlines():
            name, colon, tail = line.partition(':')
            if not colon and title and line.startswith(title + ' ') and ' range ' in line:
                name, tail = title, line[len(title):].split(' range ', 1)[0]
            elif not colon or name.lower().strip() == 'collected':
                continue
            m = re.fullmatch(r'\s*([-−]?\d+(?:\.\d+)?)\s*(\S*)\s*', tail.split(';', 1)[0])
            if m and name.strip():
                facts.setdefault(name.strip().casefold(), []).append((m[1], m[2], item['date']))
    return facts


def verify(reply: str, book: SourceBook, *, others=()) -> tuple[list[dict], int]:
    """(failures, sentences with a key). A failure: {line, start, end,
    sentence, why, cuts} (`why` names what was not in the source, never more;
    `cuts` is every (line, start, end) the sentence covers). `others`: the
    people the person spoke of (others_in)."""
    # A name the person gave that a source of this turn has in its title is not
    # someone else ("Metformin's dose" with their medicine list). Only titles:
    # the words of a note ("will recheck") would make "Will" no one. A name
    # that is left makes "he" and "she" point at someone else.
    handed = {w for item in book.items.values() for w in _TITLE_WORD.findall(str(item["title"]).lower())}
    names = {o for o in others if o not in _PRONOUNS and o.lower() not in handed}
    others = names | (_PRONOUNS if names or any(o in _PRONOUNS for o in others) else set())
    lines = reply.split("\n")
    spans: list[dict] = []
    for li, start, end in _spans(reply):
        raw = lines[li][start:end]
        clean, keys = split_keys(raw)
        wordless = bool(keys) and not _WORDY.search(clean)
        if wordless and spans:
            # a key with no words of its own belongs to the sentence before it
            prev = spans[-1]
            prev["keys"] += [k for k in keys if k not in prev["keys"]]
            prev["cuts"].append((li, start, end))
            prev["after"], prev["after_line"] = prev["after"] + keys, li
            continue
        stop = None if wordless else _key_tail(raw.rstrip())
        spans.append({"line": li, "start": start, "end": end, "clean": clean, "keys": keys, "lent": [],
                      "cuts": [(li, start, end)], "after_line": li,
                      # the keys written after this sentence's full stop
                      "after": list(keys) if wordless else split_keys(raw[stop + 1:])[1] if stop is not None else []})
    # A key between two sentences ("... found. [S1] Your A1c was ...") may be
    # meant for either. The one after it (on the same line, or on the next line
    # of the same paragraph, which the page shows as one run of text) is checked
    # against it too when it has no key of its own.
    for prev, sp in zip(spans, spans[1:]):
        near = sp["line"] == prev["after_line"] or (
            sp["line"] == prev["after_line"] + 1 and not _LIST_MARK.match(lines[sp["line"]]))
        if prev["after"] and near and not sp["keys"]:
            sp["lent"] = prev["after"]
    failures: list[dict] = []
    keyed = 0
    for sp in spans:
        clean = sp["clean"]
        lent = not sp["keys"] and bool(sp["lent"])
        keys = list(dict.fromkeys(sp["lent"] if lent else sp["keys"]))
        if not keys:
            continue
        stated_dates, rest = dates_in(_plain(clean.replace("**", "")))
        stated_numbers = _numbers(rest)
        if lent and not stated_dates and not stated_numbers:
            continue  # no number and no date: nothing the key could be asked about
        keyed += 1
        named = ", ".join(keys) + (f", {LENT}" if lent else "")
        where = {"line": sp["line"], "start": sp["start"], "end": sp["end"], "sentence": clean, "cuts": sp["cuts"]}
        unknown = [k for k in keys if k not in book.items]
        if unknown:
            why = (f"{', '.join(unknown)}, {LENT}, is one no tool gave you" if lent
                   else f"it names {', '.join(unknown)}, which no tool gave you")
            failures.append({**where, "why": why})
            continue
        cited = " \n".join(f"{book.items[k]['date']} {book.items[k]['title']} {book.items[k]['text']}" for k in keys)
        known_dates, known_rest = dates_in(_plain(cited))
        known_numbers = set(_numbers(known_rest))
        bad = [f"the date {'-'.join(str(p) for p in d if p is not None)}" for d in stated_dates
               if not _date_carried(d, known_dates)]
        bad += [f"the number {n}" for n in stated_numbers if n not in known_numbers]
        bad += [f"someone else ({w})" for w in _someone_else(clean, cited, others)]
        evidence = [book.items[k]["text"] for k in keys if book.items[k]["card"] in CONTEXT_CARDS]
        if not preserves_text(clean, evidence):
            bad.append("that wording about the person, time or certainty")
        if stated_numbers and not lab_rows_match(_plain(clean.replace("**", "")), _lab_values(book.items[k] for k in keys)):
            bad.append("that combination of lab test, reading, unit and date")
        if bad:
            failures.append({**where, "why": f"{' and '.join(dict.fromkeys(bad))} is not in {named}"})
    return failures, keyed


def drop(reply: str, failures: list[dict]) -> str:
    """The reply without the sentences that failed (lines left empty go too)."""
    lines = reply.split("\n")
    by_line: dict[int, list[tuple[int, int]]] = {}
    for f in failures:
        for li, start, end in f.get("cuts") or [(f["line"], f["start"], f["end"])]:
            by_line.setdefault(li, []).append((start, end))
    for li, cuts in by_line.items():
        line = lines[li]
        for start, end in sorted(cuts, reverse=True):
            line = line[:start] + line[end:]
        line = re.sub(r"\s{2,}", " ", line).rstrip()
        bare = re.sub(r"^\s*(?:[-*•]|\d+[.)])(?=\s|$)", "", line)
        lines[li] = "" if not bare.strip(" .") else line
    out = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def correction(failures: list[dict]) -> str:
    """What the model is told when a sentence with a key does not match its source."""
    items = "\n".join(f'- "{f["sentence"][:300]}": {f["why"]}.' for f in failures[:12])
    whose = ("Every source is from the records of the person you are talking with, never anyone else's.\n"
             if any("someone else (" in f["why"] for f in failures) else "")
    where = ("Write each key before the full stop of the sentence it is for, never after it.\n"
             if any(LENT in f["why"] for f in failures) else "")
    return ("Some sentences in your reply cite a source that does not say that:\n" + items + "\n" + whose + where +
            "Rewrite the reply. A sentence with a key may say only what that source says, and each number and "
            "date in it the way the source writes it; put general "
            "knowledge (targets, advice) in separate sentences without a key. Answer with {\"reply\": \"...\"}.")
