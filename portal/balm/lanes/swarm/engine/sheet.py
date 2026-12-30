"""Doctor-visit sheet export for a RELEASED run (plain text / print HTML).

The sheet is read by a person and handed to a clinician. The answer comes
first: the answer, when to seek care, what the records could not settle and
what was not read; then the table of possible explanations; then, as an
appendix, how the review was made (every claim with the record it cites).

Nothing on it is plumbing: no run or job id, no record number, no field name.
A record is named by its title and date, an explanation by its number in the
table (1, 2, 3). A row, issue or question label and a list of claim numbers are
put in words where they are one (plain()): the label names a row, issue or
question of this review and stands in text a reviewer wrote with the table in
view; the numbers follow the word "claim" and are claims of this review.
Anything else is left as written: "vitamin D3", the code "I10", "Q1 2027" and
"ferritin 14, 11, 9" are the record's own words, not labels.

The HTML is one self-contained file that is downloaded and opened from disk:
semantic markup and one <style> block for reading and printing. No script,
no style attribute, no event handler, no external resource.
"""
from __future__ import annotations

import html
import re
import zoneinfo
from datetime import datetime, timezone
from types import SimpleNamespace

from . import deliberation as delib
from .sources import EXISTS_WORDS, one_count, person_day

DISCLAIMER = ("AI-generated synthesis — review before acting. Not medical "
              "advice. You and your care team make every decision.")

AGENT_LABELS = {
    "historian": "Record historian",
    "radiology": "Radiology reviewer", "labs": "Labs reviewer",
    "genetics": "Genetics reviewer", "literature": "Literature reviewer",
    "meds": "Medication reviewer", "visit": "Visit-notes reader",
    "integrator": "Clinical integrator", "coordinator": "Care-visit coordinator",
    "advocate": "Devil's advocate",
    "skeptic": "Skeptic", "grader": "Evidence grader", "referee": "Referee",
    "planner": "Planner", "judge": "Comparison of the explanations",
}

# The deliberation, in the words the sheet and the page share.
CHECK_WORDS = {"supported": "supported by the record", "partly": "supported in part",
               "not_supported": "not found in the record", "contradicted": "contradicted by the record"}
POSITION_WORDS = {"agree": "agrees with another reviewer", "disagree": "disagrees with another reviewer",
                  "refine": "refines another reviewer's claim"}
STANDING_WORDS = {"leading": "leading", "possible": "possible", "unlikely": "unlikely", "excluded": "excluded"}
URGENCY_WORDS = {"emergency": "today, as an emergency", "urgent": "within a day or a few days",
                 "soon": "within about two weeks", "routine": "at the next planned appointment"}
ISSUE_WORDS = {"resolved": "settled", "left_open": "left open", "open": "open"}
ROUND_WORDS = {"respond": "said in deliberation", "critique": "the skeptic's dissent", "advocate": "the case for "
               "the alternative", "integrate": "the integrator's own inference", "follow_up": "answer to the "
               "referee's follow-up", "sweep": "from a record nobody had cited"}
GRADE_WORDS = {"high": "high", "moderate": "moderate", "low": "low", "very_low": "very low"}
STAGE_WORDS = {"done": "reported", "failed": "did not report", "waiting": "was not reached", "queued": "was not reached",
               "reading": "was reading", "responding": "was answering"}
STATUS_WORDS = {"done": "finished", "failed": "stopped", "running": "under way", "waiting": "not started",
                "not_reached": "not reached"}
CARD_WORDS = {"imaging": "Imaging", "labs": "Lab results", "records": "Records", "visit": "Visit", "meds": "Medicine",
              "genomics": "Genetics", "interview": "Interview", "careteam": "Care team", "watch": "Reminder",
              "account": "Account", "swarm": "Earlier review", "case": "Case"}
QUESTION_WORDS = {"answered": "answered", "cannot_tell": "answered: the records cannot tell",
                  "left_open": "left open: it was not answered", "open": "not yet answered"}
DROP_WORDS = {"unknown_seat": "named a seat that does not exist", "not_answering": "named a seat that was not "
              "taking part", "self": "were put by a seat to itself", "over_limit": "were over the limit of two a turn",
              "repeat": "repeated a question already asked", "no_round": "came when no round was left to answer them"}
TITLE_ONLY_WHY = {
    "lane_error": "BALM hit a problem opening it", "no_export": "this kind of entry cannot be opened for a review",
    "no_match": "nothing is stored behind it any more", "empty": "nothing readable is stored in it",
    "not_reviewed": "an AI image read that has not been reviewed", "ai_output": "an earlier AI review, not a record",
    "not_a_record": "a filing or account entry, not a record",
    "not_read": "a stored document that has not been read yet", "being_read": "a stored document that was still "
    "being read", "no_text": "a stored document in which no text was found",
    "could_not_read": "a stored document that could not be read",
    "no_report": "an imaging study with no report, note or reviewed AI read",
}

RATING_NOTE = ("Model self-ratings are not a calibrated probability or a measure "
               "of clinical accuracy. Disagreement describes reviewer stances, "
               "not the probability a finding is true.")
SOURCE_NOTE = ("Selected timeline summaries, not independent verification of the "
               "original documents. A citation identifies a source; it does not "
               "verify a claim.")
RELEASE_NOTE = ("Human release permits export; it does not verify the AI draft "
                "or establish clinical review.")


def agent_label(role: str) -> str:
    return AGENT_LABELS.get(role, role.capitalize())


# ------------------------------------------------------------ plain words
def _records(run: dict) -> list[dict]:
    """The run's records; a title another card built with "1 frames" reads "1 frame"
    (a run stored before the engine put that right at its start)."""
    return [dict(r, title=one_count(r["title"])) if isinstance(r.get("title"), str) else r
            for r in (run.get("records") or []) if isinstance(r, dict)]


def _retitled(run: dict) -> list[tuple[str, str]]:
    """(a title as an older run stored and quoted it, the same put right)."""
    out = []
    for r in (run.get("records") or []):
        if isinstance(r, dict) and isinstance(r.get("title"), str):
            old = " ".join(r["title"].split())[:100]
            new = " ".join(one_count(r["title"]).split())[:100]
            if old != new:
                out.append((old, new))
    return out


def _title(run: dict, rid) -> str:
    """A record by what it is: "title" (date). Never its number."""
    for r in _records(run):
        if str(r.get("id")) == str(rid):
            title = " ".join(str(r.get("title") or "").split())[:120] or "an untitled record"
            when = delib.plain_date(r.get("occurred_at"))
            return f'"{title}"' + (f" ({when})" if when else "")
    return "a record that is no longer listed"


def _row_numbers(run: dict) -> dict[str, int]:
    table = run.get("differential")
    rows = [r for r in (table.get("rows") if isinstance(table, dict) else None) or [] if isinstance(r, dict)]
    return {str(r.get("id")): n for n, r in enumerate(rows, 1)}


# A label stands on its own. It is never followed by a number or "=" ("D50.9", "D3 2000 IU", "Q1 2027", "Q3 of
# 2026", "I2 = 45%") and never joined to what stands beside it ("D4/5", "D4-D6", "D1/D2 biopsies", "Q1–Q3").
_JOINED = r"(?<![A-Za-z0-9][\-/–])"
_NOT_A_LABEL = r"(?!\.\d|[\-/–][A-Za-z0-9]|\s*=|\s+(?:of\s+)?\d)"
_ROW_ID = re.compile(rf"{_JOINED}\bD\d+\b{_NOT_A_LABEL}")
_LABEL_LIKE = re.compile(r"\b[DIQ]\d+", re.I)
# Words in quotation marks are somebody's own words (a record, a title): they stay as written.
_QUOTED = re.compile(r'"[^"]{1,400}"|“[^”]{1,400}”|(?<![\w\'’])[\'‘](?=\S).{0,400}?(?<=\S)[\'’](?!\w)')
# A list of claim numbers, as the reviewers write them: "claims 3, 7, and 12", "claims 46/54",
# "claims 49-55", "claims (6,7,56)", "claim [20]", "claims i=0, i=10", "(claims 6, 17, 18)". A person
# cannot use the numbers; each list is put in words by what it points to (claim_words).
_CLAIM_N = r"(?:#\s*|i\s*=\s*)?\d{1,3}(?!\d)"
_CLAIM_RANGE = rf"{_CLAIM_N}(?:\s*[-–]\s*{_CLAIM_N})?"
_CLAIM_SEP = r"(?:\s*,\s*(?:and\s+|or\s+)?|\s*;\s*|\s*/\s*|\s+and\s+|\s*&\s*|\s+or\s+)"
_CLAIM_LIST = rf"{_CLAIM_RANGE}(?:{_CLAIM_SEP}{_CLAIM_RANGE})*"
_CLAIM_WORD = r"claims?\s*(?:nos?\.?\s*|numbers?\s*|index(?:es)?\s*|indices\s*|ids?\s*)?[:=]?\s*"
# not a count of something else ("claims 2 years of pain", "claims 3.5", "claims 10:30")
_NOT_A_COUNT = (r"(?!\s*(?:years?|months?|weeks?|days?|hours?|minutes?|mg|mcg|ml|mmol|kg|g|%|times|episodes|tablets?|"
                r"doses?|of|out)\b)(?![.:]\d)")   # nor "every claim: 74 of 74 claims graded"
_CLAIM_BRACKET = re.compile(rf"(\s*)[\(\[]\s*(?:see\s+)?{_CLAIM_WORD}({_CLAIM_LIST})\s*[\)\]]", re.I)
_CLAIM_BARE = re.compile(rf"(?:\b([\w’']+)\s+)?\b({_CLAIM_WORD})(?:[\(\[]\s*({_CLAIM_LIST})\s*[\)\]]|(?<=\s)({_CLAIM_LIST}){_NOT_A_COUNT})",
                         re.I)
# words after which a count reads well ("added 3 statements"); after any other word (an adjective, a
# possessive: "severity claims 34,40", "the visit reader's claim 20") the noun stands without one
_BEFORE_A_COUNT = frozenset("by in from of on see per with and or to as that which because since while where when added adds "
                            "add citing cites cite cited using uses use via than but both is are were was".split())
_DETERMINERS = frozenset("the a an this that these those its their his her my your our each every any no".split())
# ---- the words that tell a label or a reference from the record's own words. One place: the same lists are in
# static/lanes/swarm/page.js and in tests/lanes/swarm/fixtures/plain_words_cases.json ("words"), and the tests of
# both hold the three equal.
# A "D<number>" is a term of medicine and no row of the table (a vitamin, a vertebra, a part of the duodenum, a
# dopamine receptor, a lymph-node dissection, a day of a cycle) when one of these stands directly before it ...
MEDICAL_BEFORE = ("vitamin", "vitamins", "hydroxyvitamin", "dihydroxyvitamin", "vit", "vit.", "oh", "oh)",
                  "vertebra", "vertebrae", "vertebral", "level", "levels", "dopamine", "duodenal", "duodenum",
                  "cycle", "day", "days", "at", "fracture of", "fractures of", "fracture at", "first part",
                  "second part", "third part", "fourth part")
# ... or directly after it. "D2 says", "D2 and D3 disagree", "see D2" are rows.
MEDICAL_AFTER = ("receptor", "receptors", "antagonist", "antagonists", "agonist", "agonists", "blocker", "blockers",
                 "blockade", "gastrectomy", "lymphadenectomy", "dissection", "resection", "vertebra", "vertebrae",
                 "vertebral", "fracture", "fractures", "compression", "segment", "segments", "level", "levels",
                 "biopsy", "biopsies", "of the duodenum", "of cycle")
# "claims" is also a verb: "she claims 10-15 cigarettes a day". Directly before "claim(s)", these say somebody
# is claiming something ...
PERSON_BEFORE = ("she", "he", "they", "who", "i", "we", "you", "it", "patient", "patients", "person", "pt", "client",
                 "mother", "father", "mum", "mom", "dad", "wife", "husband", "partner", "son", "daughter", "sister",
                 "brother", "family", "carer", "caregiver", "parent", "parents", "spouse", "child", "man", "woman",
                 "informant", "relative", "also", "still", "now", "never", "always", "often", "sometimes", "further",
                 "then", "only", "again", "currently", "repeatedly", "reportedly", "consistently")
# ... these, before "claim", that it is the verb in its base form ("to claim 20 cigarettes") ...
VERB_MAKER_BEFORE = ("to", "not", "would", "could", "should", "may", "might", "will", "can", "did", "do", "does")
# ... and these that it is the noun ("by claims 3 and 7").
NOUN_BEFORE = ("by", "in", "from", "of", "on", "per", "with", "via", "after", "before", "under", "against", "for",
               "about", "see", "than", "at", "into", "over", "between", "among", "across", "despite", "unlike",
               "like", "including", "plus", "versus", "vs")
# What may follow the numbers of a reference: a linking word, or what reviewers say claims do ("claims 49-55
# restate ..."). Any other word may be a thing being counted ("cigarettes"): then the text stays as written.
SAID_OF_CLAIMS = ("that", "which", "are", "were", "is", "was", "do", "does", "did", "have", "has", "had", "can",
                  "cannot", "could", "may", "might", "must", "should", "will", "would", "both", "together", "above",
                  "below", "confirm", "restate", "reaffirm", "repeat", "show", "say", "state", "support",
                  "reinforce", "strengthen", "weaken", "clarify", "argue", "agree", "disagree", "contradict",
                  "conflict", "establish", "indicate", "suggest", "address", "describe", "cite", "rely", "remain",
                  "fail", "differ", "overlap", "imply", "explain", "settle", "resolve", "raise", "undermine",
                  "reflect", "prove", "demonstrate", "corroborate", "refute", "mention", "concern", "give", "stand",
                  "said", "gave", "stood", "relied", "clarified", "implied", "overlapped")


def _any_of(words) -> str:
    return "|".join(re.escape(w).replace("\\ ", r"\s+") for w in sorted(words, key=len, reverse=True))


_MEDICAL_BEFORE = re.compile(rf"\b(?:{_any_of(MEDICAL_BEFORE)})(?:\s+the)?(?:\s+\d+)?[\s,(:\-]*"
                             r"(?:D\d+\s*(?:,|and|or|to|&)\s*)*$", re.I)   # "at D4", "cycle 2, D8", "vitamin D2 and D3"
_MEDICAL_AFTER = re.compile(rf"(?:\s*(?:,|and|or|to|&)\s*D\d+)*[\s-]+(?:{_any_of(MEDICAL_AFTER)})\b", re.I)
_AFTER_A_REFERENCE = re.compile(      # the end, punctuation, "to for", "and gap claims (3)", or a word said of claims
    rf"\s*(?:$|[^\sA-Za-z0-9]|to\s+(?:for|against)\b|(?:and|or)\s+(?:[\w-]+\s+)?claims?\b|"
    rf"(?:{_any_of(SAID_OF_CLAIMS)})(?:d|ed)?(?![\w-]))", re.I)
CARD_SOURCE = {"visit": "visit notes", "labs": "lab results", "imaging": "imaging", "records": "documents",
               "meds": "medicines", "genomics": "genetic results", "interview": "interview", "careteam": "care team entries",
               "watch": "reminders"}
# A list of numbers with no word before it ("(3, 7, 12)", "; 4, 6, 19", "14, 11, 9") is never taken for
# claims: nothing in it says what the numbers are, and in a person's records they are values (2026-11-22:
# "ferritin fell: 14, 11, 9" was printed as "3 statements from ..."). It stays as written, also at the end
# of a cell of the table, which still ends on what the row's own claims rest on (table_cell).
_BARE_ITEM = r"#?\d{1,3}(?!\d)(?:\s*[-–]\s*#?\d{1,3}(?!\d))?"
_BARE_SEP = r"(?:\s*,\s*(?:and\s+)?|\s*;\s*|\s+and\s+|\s*&\s*)"
# "records 13 and 15", "the four records (13, 14, 15, 16)": this review's records by their numbers, where
# the list stands straight after the word
_RECORD_LIST = re.compile(rf"\b(records)\s+({_BARE_ITEM}(?:{_BARE_SEP}{_BARE_ITEM})+)(?![\w/%-]|[.:]\d)", re.I)
_RECORD_BRACKET = re.compile(rf"\b(records\s*)[\(\[]\s*({_BARE_ITEM}(?:{_BARE_SEP}{_BARE_ITEM})+)\s*[\)\]]", re.I)
_UNKNOWN_RECORD = re.compile(r"\brecords?\s*[:#]\s*\d+\b", re.I)
_FIELD_NAME = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")
FIELD_WORDS = {"quote_check": "the check of the quoted words", "not_found": "not found", "not_supported": "not supported",
               "left_open": "left open", "cannot_tell": "cannot tell", "urgency_if_true": "how soon if true",
               "for_claims": "the claims for it", "against_claims": "the claims against it", "red_flag": "warning sign",
               "could_not_determine": "could not determine", "would_change": "what would change it",
               "confirm_or_exclude": "what would confirm or exclude it", "very_low": "very low"}
_ISSUE_ID = re.compile(rf"{_JOINED}\b(issue\s+)?(I\d+)\b{_NOT_A_LABEL}")
_QUESTION_ID = re.compile(rf"{_JOINED}\b(question\s+)?(Q\d+)\b{_NOT_A_LABEL}")
# I10 to I16 are also the codes for high blood pressure and Q10 is a supplement: on their own they stay as
# written; "issue I10" and "question Q10" say what they are.
_NEEDS_ITS_WORD = frozenset(("I10", "I11", "I12", "I13", "I14", "I15", "I16", "Q10"))


def claim_indexes(listed: str) -> list[int]:
    """The numbers of a written list ("3, 7, and 12", "49-55", "i=0, i=10"), ranges spelled out."""
    out: list[int] = []
    for part in re.split(r"\s*(?:,|;|/|&|\band\b|\bor\b)\s*", str(listed)):
        nums = [int(n) for n in re.findall(r"\d{1,3}", part)]
        if len(nums) == 2 and re.search(r"\d\s*[-–]", part) and 0 <= nums[1] - nums[0] <= 60:
            nums = list(range(nums[0], nums[1] + 1))
        for n in nums:
            if n not in out:
                out.append(n)
    return out


def claim_source(indexes: list[int], run: dict) -> tuple[int, str]:
    """(how many of those claims this review kept, where they come from in
    words): one or two records by title and day, more by the kind of record
    ("your visit notes, lab results and imaging"), papers as papers."""
    claims = run.get("claims") or []
    picked = [claims[i] for i in dict.fromkeys(indexes) if 0 <= i < len(claims) and isinstance(claims[i], dict)]
    by_id = {str(r.get("id")): r for r in _records(run)}
    records: list[str] = []
    papers = False
    for c in picked:
        for cite in c.get("cites") or []:
            cite = str(cite)
            if cite.startswith("record:") and cite[7:] in by_id and cite[7:] not in records:
                records.append(cite[7:])
            papers = papers or cite.startswith("pmid:")
    if 1 <= len(records) <= 2:
        where = " and ".join(_title(run, rid) for rid in records)
    elif records:
        kinds = list(dict.fromkeys(CARD_SOURCE.get(str(by_id[rid].get("card")), "records") for rid in records))
        where = "your " + (kinds[0] if len(kinds) == 1 else ", ".join(kinds[:-1]) + " and " + kinds[-1])
    else:
        where = "published papers" if papers else ""
    return len(picked), where


def claim_words(indexes: list[int], run: dict, count: bool = True, article: bool = True) -> str:
    """A list of claim numbers in words: "3 statements from your visit notes",
    "a statement from "Clinic visit" (22 September 2026)". "" when none of the
    numbers is a claim of this review."""
    n, where = claim_source(indexes, run)
    if not n:
        return ""
    head = (("a " if article else "") + "statement") if n == 1 else (f"{n} statements" if count else "statements")
    return head + (f" from {where}" if where else "")


def claim_sources(indexes: list[int], run: dict) -> str:
    """What a list of claims rests on, with how many come from each record:
    '4 statements from "Emergency visit" (3 March 2026) and 2 from the AI read
    of "MR study uploaded" (20 September 2026)'. A claim counts under the first
    record it cites. "" when none of the numbers is a claim of this review."""
    claims = run.get("claims") or []
    picked = [claims[i] for i in dict.fromkeys(indexes) if 0 <= i < len(claims) and isinstance(claims[i], dict)]
    by_id = {str(r.get("id")): r for r in _records(run)}
    content = run.get("content") if isinstance(run.get("content"), dict) else {}
    ai_reads = {str(row.get("id")) for row in content.get("reviewed_reads") or [] if isinstance(row, dict)}
    counts: dict[str, int] = {}
    for c in picked:
        cites = [str(x) for x in c.get("cites") or []]
        rid = next((x[7:] for x in cites if x.startswith("record:") and x[7:] in by_id), None)
        key = rid if rid is not None else ("papers" if any(x.startswith("pmid:") for x in cites) else "")
        counts[key] = counts.get(key, 0) + 1
    records = [(k, n) for k, n in counts.items() if k not in ("", "papers")]
    parts = [(("the AI read of " if k in ai_reads else "") + _title(run, k), n) for k, n in records]
    if len(records) > 3:   # the two most drawn on by name, the others together
        ranked = sorted(range(len(records)), key=lambda i: -records[i][1])[:2]
        rest = [records[i][1] for i in range(len(records)) if i not in ranked]
        parts = [parts[i] for i in sorted(ranked)] + [(f"{len(rest)} other records", sum(rest))]
    if counts.get("papers"):
        parts.append(("published papers", counts["papers"]))
    if not parts:
        n = len(picked)
        return f"{n} statement{'' if n == 1 else 's'}" if n else ""
    said = [f"{n} statement{'' if n == 1 else 's'} from {label}" if i == 0 else f"{n} from {label}"
            for i, (label, n) in enumerate(parts)]
    return said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]


def _first_hand(run: dict):
    """Every text of a review that was written with no table, issue, question or
    numbered claim in view, or copied from a record: the person's question, the
    titles, each claim's quoted words and what the check copied, each first read."""
    yield str(run.get("question") or "")
    for key in ("records", "unused_records", "lit_hits"):
        for row in run.get(key) or []:
            if isinstance(row, dict):
                yield str(row.get("title") or "")
    for c in run.get("claims") or []:
        if isinstance(c, dict):
            yield str(c.get("quote") or "")
            yield str(c.get("check_note") or "")
            if (c.get("round") or "read") == "read":
                yield str(c.get("text") or "")
    for m in run.get("memos") or []:
        if isinstance(m, dict) and (m.get("round") or "read") == "read":
            yield str(m.get("memo") or "")
            for item in m.get("could_not_determine") or []:
                yield str(item)


def known_labels(run: dict) -> tuple[dict[str, int], set[str]]:
    """What a label can name in THIS review: (row id -> its number in the table,
    the ids of its issues and of the questions between its reviewers). An id
    that the review's own records also use ("vitamin D3" in a title, the code
    "I10" in a quoted line) is left out: there the two cannot be told apart, and
    the text stays as written."""
    rows = _row_numbers(run)
    ids = {str(i.get("id")) for i in run.get("issues") or [] if isinstance(i, dict)}
    ledger = run.get("seat_questions")
    ids |= {str(q.get("id")) for q in (ledger.get("asked") if isinstance(ledger, dict) else None) or []
            if isinstance(q, dict)}
    used = {m.group(0).upper() for piece in _first_hand(run) for m in _LABEL_LIKE.finditer(piece)}
    return {rid: n for rid, n in rows.items() if rid not in used}, ids - used


def _claims_in_words(text: str, run: dict, put: list[str], hint: frozenset | None = None,
                     gone: list | None = None) -> str:
    """The text with each list of claim numbers replaced by a marker; `put`
    receives the words, set in once every other rule has run (a record's title
    inside them is not read as plumbing). Only a list that follows the word
    "claim" and whose every number is a claim of this review is one. `hint`:
    the claims a cell of the table points at (its row's own list); in such a
    cell a bracketed "(claims 3, 7)" is taken out, since the cell ends on what
    its claims rest on. `gone` gets an entry for each list taken out so."""
    claims = run.get("claims") or []

    def mark(words: str) -> str:
        put.append(words)
        return f"\x00{len(put) - 1}\x00"

    def known(indexes: list[int]) -> bool:
        return bool(indexes) and all(0 <= i < len(claims) and isinstance(claims[i], dict) for i in indexes)

    def bracket(m) -> str:
        indexes = claim_indexes(m.group(2))
        if not known(indexes):
            return m.group(0)       # not claims of this review: left as written
        if hint is None:
            return f"{m.group(1)}({mark(claim_words(indexes, run))})"
        if gone is not None:
            gone.append(1)
        return ""

    def bare(m) -> str:
        before, word, listed = m.group(1) or "", m.group(2), m.group(3) or m.group(4)
        indexes = claim_indexes(listed)
        low = before.lower()
        owned = low in _DETERMINERS or low.endswith(("'s", "’s", "s'", "s’"))
        said, after = word.strip().lower(), m.string[m.end():]
        # the noun for sure: "the claims 3, 7", "by claims 3, 7", "claims (3, 7)", "claims nos. 3, 7"
        verb = not (owned or low in NOUN_BEFORE or m.group(3) or said not in ("claim", "claims"))
        if verb and low not in PERSON_BEFORE:               # "she claims", "he also claims": the verb
            if said == "claim":                             # "to claim 20 cigarettes"; "responding to claim 20." is not
                verb = low in VERB_MAKER_BEFORE and not _AFTER_A_REFERENCE.match(after)
            else:                                           # "claims 10-15 cigarettes", "claims 20 a day": a quantity
                verb = not _AFTER_A_REFERENCE.match(after) or bool(
                    (len(indexes) == 1 or re.search(r"\bor\b", listed)) and re.match(r"\s+[A-Za-z]", after))
        if verb or not known(indexes):
            return m.group(0)                               # when unsure, as written
        free = not before or low in _BEFORE_A_COUNT       # the start of a sentence, or after such a word
        words = claim_words(indexes, run, count=free, article=not owned and free)
        if word[0].isupper() and not before:
            words = words[0].upper() + words[1:]
        return (before + " " if before else "") + mark(words)

    return _CLAIM_BARE.sub(bare, _CLAIM_BRACKET.sub(bracket, text))


def _record_lists(text: str, run: dict, mark) -> str:
    """"records 13 and 15", "the four records (13, 14, 15, 16)": a list that
    stands straight after the word and whose every number is a record of this
    review, by the records' titles and days. Any other list stays as written."""
    ids = {str(r.get("id")) for r in _records(run)}

    def named(m, wrap: str) -> str:
        nums = claim_indexes(m.group(2))
        if not all(str(n) in ids for n in nums):
            return m.group(0)
        titles = [_title(run, n) for n in dict.fromkeys(nums)]
        return m.group(1) + wrap % mark(titles[0] if len(titles) == 1 else ", ".join(titles[:-1]) + " and " + titles[-1])

    text = _RECORD_LIST.sub(lambda m: named(m, " %s"), text)
    return _RECORD_BRACKET.sub(lambda m: named(m, "(%s)"), text)


def _tidy(text: str, gone: bool = False) -> str:
    """No space before a full stop or a comma; and where a list was taken out
    (`gone`), no punctuation left hanging in its place."""
    out = re.sub(r"\s+([.,;:])", r"\1", text)
    if not gone:
        return out
    out = re.sub(r"\(\s*\)|\[\s*\]", "", out)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    out = re.sub(r"[;:,]+(?=\s*(?:[.;]|$))", "", out)   # "…; ." and a separator the text ends on
    out = re.sub(r"\.\s+\.(?!\.)", ".", out)
    return re.sub(r"\s{2,}", " ", out).strip()


def plain(text, run: dict, hint=None, labels_too: bool = True) -> str:
    """Text a reviewer wrote, with the plumbing taken out: a record number
    becomes the record's title and date and a field name becomes words; and,
    with `labels_too`, a row id becomes the explanation's number, an issue or
    question id goes, and a list of claim numbers becomes what it points to.

    `labels_too` is for text written with the table, the issues, the questions
    and the numbered claims in view (the deliberation and the answer). It is
    False for what was written before they existed (a first read, the planner's
    note) and for the name of an explanation: nothing there can be a label, so
    "D3" there is the record's own word. Even where labels can stand, one is
    rewritten only when it names a row, issue or question of this review that
    the records do not also use (known_labels()), and never inside quotation marks.
    `hint`: for a cell of the table of explanations, the claims its row lists."""
    put: list[str] = []
    gone: list = []

    def keep(words: str) -> str:
        put.append(words)
        return f"\x00{len(put) - 1}\x00"

    names = delib.record_names([SimpleNamespace(id=r.get("id"), title=r.get("title") or "", occurred_at=r.get("occurred_at"))
                                for r in _records(run)])
    out = _QUOTED.sub(lambda m: keep(m.group(0)), " ".join(str(text or "").split()))
    if labels_too:
        out = _claims_in_words(out, run, put, None if hint is None else frozenset(i for i in hint if isinstance(i, int)),
                               gone)
    out = _record_lists(out, run, keep)
    out = delib.name_records(out, {rid: keep(name) for rid, name in names.items()})  # a title in a name stays as it is
    out = _UNKNOWN_RECORD.sub("a record", out)  # a number that is not one of this review's records
    if labels_too and _LABEL_LIKE.search(out):
        rows, ids = known_labels(run)

        def is_row(m) -> bool:
            return (m.group(0) in rows and not _MEDICAL_BEFORE.search(m.string[:m.start()])
                    and not _MEDICAL_AFTER.match(m.string[m.end():]))

        out = _ROW_ID.sub(lambda m: f"explanation {rows[m.group(0)]}" if is_row(m) else m.group(0), out)

        def is_label(m) -> bool:
            return m.group(2) in ids and (bool(m.group(1)) or m.group(2) not in _NEEDS_ITS_WORD)

        out = _ISSUE_ID.sub(lambda m: "an issue" if is_label(m) else m.group(0), out)
        out = _QUESTION_ID.sub(lambda m: "a question" if is_label(m) else m.group(0), out)
    out = _FIELD_NAME.sub(lambda m: FIELD_WORDS.get(m.group(0), m.group(0).replace("_", " ")), out)
    out = re.sub(r"\x00(\d+)\x00", lambda m: put[int(m.group(1))], out)
    for old, new in _retitled(run):
        out = out.replace(old, new)
    return _tidy(out, bool(gone))


def first_read(text, run: dict) -> str:
    """plain() for text written before the review had a table, issues, questions
    or numbered claims, and for the name of an explanation: records are named
    and field names put in words; no label is looked for."""
    return plain(text, run, labels_too=False)


def claim_text(claim: dict, run: dict) -> str:
    """A claim as the sheet prints it. A claim of the first read was written
    with nothing but the records in view, so it is not searched for labels; a
    claim of a later round (a response, the advocate's, the skeptic's) is."""
    return plain(claim.get("text"), run, labels_too=(claim.get("round") or "read") != "read")


def table_cell(row: dict, side: str, run: dict) -> tuple[str, str]:
    """(the sentence of a "for" or "against" cell with no number list in it,
    what its claims rest on in words). The second is "" when the row lists no
    claims for that side, or when the sentence already names every record they
    come from."""
    listed = [i for i in row.get(f"{side}_claims") or [] if isinstance(i, int) and not isinstance(i, bool)]
    text = plain(row.get(side), run, hint=listed)
    rests = claim_sources(listed, run)
    if not rests:
        return text, ""
    claims = run.get("claims") or []
    cited = {str(c)[7:] for i in listed if 0 <= i < len(claims) and isinstance(claims[i], dict)
             for c in claims[i].get("cites") or [] if str(c).startswith("record:")}
    titles = [" ".join(str(r.get("title") or "").split())[:100] for r in _records(run) if str(r.get("id")) in cited]
    if "statement" in text or (titles and all(t and t in text for t in titles)):
        return text, ""   # the sentence says where it comes from
    return text, rests


def cite_label(cite: str, run: dict | None = None) -> str:
    """A citation in words: a record by title and date, a paper by its PubMed number."""
    cite = str(cite)
    if cite.startswith("record:") and run is not None:
        return _title(run, cite[len("record:"):])
    if cite.startswith("pmid:"):
        return cite  # a paper keeps its PubMed number as it is cited everywhere: pmid:12345678
    return "a record" if cite.startswith("record:") else cite


def _sources(claim: dict, run: dict) -> str:
    cites = [cite_label(c, run) for c in claim.get("cites") or []]
    return ("from " + "; ".join(dict.fromkeys(cites))) if cites else "no source given"


def _claim_tags(c: dict) -> str:
    """What else is known of one claim, in words: where it was said, its grade
    and what the check against the record found."""
    tags = []
    if c.get("round") in ROUND_WORDS:
        tags.append(ROUND_WORDS[c["round"]])
    if c.get("grade"):
        tags.append(f"evidence grade {GRADE_WORDS.get(c['grade'], 'not given')}")
    if c.get("check") in CHECK_WORDS:
        tags.append(f"record check: {CHECK_WORDS[c['check']]}")
    if c.get("quote_check") == "not_found":
        tags.append("its quoted words were not found in the record it cites")
    if c.get("red_flag"):
        tags.append("raised as urgent")
    if c.get("position") in POSITION_WORDS:
        tags.append(POSITION_WORDS[c["position"]])
    elif c.get("about"):
        tags.append(f"responding to {agent_label(str(c['about']))}")
    if c.get("answers"):
        tags.append("answers another reviewer's question")
    return f" [{'; '.join(tags)}]" if tags else ""


# ------------------------------------------------------------ the parts
def _with_sources(text: str, rests: str) -> str:
    """A cell of the table as the sheet prints it: its sentence, then what it rests on."""
    if not rests:
        return text
    return f"{text.rstrip('.;, ')} ({rests})" if text else rests[0].upper() + rests[1:]


def table_rows(run: dict) -> list[dict]:
    """The table of possible explanations, numbered from 1 ([] for a run without one)."""
    table = run.get("differential")
    rows = [r for r in (table.get("rows") if isinstance(table, dict) else None) or [] if isinstance(r, dict)]
    out = []
    for n, r in enumerate(rows, 1):
        compared = r.get("compared") if isinstance(r.get("compared"), dict) else None
        out.append({
            "n": n, "explanation": first_read(r.get("explanation"), run),
            "standing": STANDING_WORDS.get(r.get("standing"), "possible"),
            "for": _with_sources(*table_cell(r, "for", run)), "against": _with_sources(*table_cell(r, "against", run)),
            "confirm": plain(r.get("confirm_or_exclude"), run),
            "urgency": URGENCY_WORDS.get(r.get("urgency_if_true"), ""),
            "changed": plain(r.get("why"), run) if r.get("change") == "updated" and r.get("why") else "",
            "compared": (f"won {compared.get('won', 0)} of {compared.get('of', 0)} comparisons"
                         + (f", {compared['tied']} tied" if compared.get("tied") else "")) if compared and compared.get("of") else "",
        })
    return out


def table_lines(run: dict) -> list[str]:
    out: list[str] = []
    for r in table_rows(run):
        out.append(f"  {r['n']}. {r['explanation']} ({r['standing']})")
        for label, key in (("For", "for"), ("Against", "against"), ("Would confirm or exclude it", "confirm"),
                           ("If true, to be seen", "urgency"), ("Compared with the others", "compared"),
                           ("Changed during the review", "changed")):
            if r[key]:
                out.append(f"      {label}: {r[key]}")
    return out


def issue_lines(run: dict, only: tuple[str, ...] | None = None) -> list[str]:
    """Each named issue and how it was settled ([] when the run has none)."""
    out: list[str] = []
    for issue in [i for i in (run.get("issues") or []) if isinstance(i, dict)]:
        if only is not None and issue.get("status") not in only:
            continue
        out.append(f"  - {plain(issue.get('title'), run)} ({ISSUE_WORDS.get(issue.get('status'), 'open')})")
        if issue.get("question"):
            out.append(f"      Question: {plain(issue['question'], run)}")
        for pos in issue.get("positions") or []:
            if isinstance(pos, dict) and pos.get("position"):
                out.append(f"      {agent_label(str(pos.get('seat', '')))}: {plain(pos['position'], run)}")
        if issue.get("resolution"):
            out.append(f"      Outcome: {plain(issue['resolution'], run)}")
    return out


def mind_lines(run: dict) -> list[str]:
    """What each reviewer changed its mind about ([] when nobody did)."""
    claims = run.get("claims") or []

    def was(m: dict) -> str:   # the seat's own earlier claim, as that claim is printed
        i = m.get("claim")
        earlier = claims[i] if type(i) is int and 0 <= i < len(claims) and isinstance(claims[i], dict) else {}
        return claim_text(dict(earlier, text=m.get("was")), run)

    return [f"  - {agent_label(str(m.get('seat', '')))} first said: {was(m)} Now: {plain(m.get('now'), run)}"
            + (f" Because: {plain(m['because'], run)}" if m.get("because") else "")
            for m in (run.get("minds") or []) if isinstance(m, dict) and m.get("now")]


def question_lines(run: dict) -> list[str]:
    """Questions one reviewer put to another and what became of each ([] when none were asked)."""
    ledger = run.get("seat_questions")
    if not isinstance(ledger, dict):
        return []
    out = []
    for q in ledger.get("asked") or []:
        if not isinstance(q, dict):
            continue
        status = QUESTION_WORDS.get(q.get("status"), "not yet answered")
        # a question put in the first read (pass 0) was written before there was a table to point at
        later = type(q.get("asked_pass")) is int and q["asked_pass"] > 0
        out.append(f"  - {agent_label(str(q.get('from') or ''))} asked {agent_label(str(q.get('to') or ''))}: "
                   f"{plain(q.get('question'), run, labels_too=later)} — {status}")
    dropped = ledger.get("dropped") if isinstance(ledger.get("dropped"), dict) else {}
    for reason, n in dropped.items():
        if type(n) is int and n > 0 and reason in DROP_WORDS:
            out.append(f"  - {n} question{'' if n == 1 else 's'} not put to anyone: {DROP_WORDS[reason]} "
                       "(a question is never passed to a different seat)")
    return out


def comparison_lines(run: dict) -> list[str]:
    """The pairwise comparison of the explanations: what each won, never a
    strength or a probability ([] for a run without one)."""
    t = run.get("tournament")
    if not isinstance(t, dict) or not t.get("status"):
        return []
    if t["status"] != "done":
        return [f"  Not made: {t.get('reason') or 'no comparison gave a usable verdict.'}"]
    numbers = _row_numbers(run)
    out = []
    for r in t.get("rows") or []:
        tied = f", {r['tied']} tied" if r.get("tied") else ""
        n = numbers.get(str(r.get("id")))
        out.append(f"  {str(n) + '. ' if n else '- '}{first_read(r.get('explanation'), run)}: won {r.get('won', 0)} of "
                   f"{r.get('of', 0)} comparisons{tied}")
    judge = ("the same model that wrote the table (no other was available)" if t.get("same_model") else
             "a different model from the one that wrote the table")
    out.append(f"  Every pair was judged twice, in both orders, by {judge}. {t.get('order_dependent', 0)} of "
               f"{t.get('pairs', 0)} pairs changed with the order shown and count as ties; "
               f"{t.get('no_verdict', 0)} of {t.get('comparisons', 0)} comparisons gave no verdict.")
    if t.get("contested"):
        out.append("  The comparison did not single out one explanation"
                   + (": its top explanation is not the one the table leads with." if t.get("agrees") is False else
                      ": its top two explanations are within one win of each other.")
                   + " The answer gives both.")
    elif t.get("agrees"):
        out.append("  Its top explanation is the one the table leads with.")
    if t.get("note"):
        out.append(f"  {t['note']}")
    return out


def reading_line(run: dict) -> str:
    """One audit line: the fingerprint of the record text the seats were given
    ("" when the run recorded none)."""
    reading = run.get("reading")
    subsets = reading.get("subsets") if isinstance(reading, dict) else None
    if not isinstance(subsets, list) or not subsets or not all(isinstance(x, dict) for x in subsets):
        return ""

    def one(x: dict) -> str:
        return (f"{x.get('records', 0)} record{'' if x.get('records') == 1 else 's'}, {x.get('chars', 0):,} characters, "
                f"fingerprint {str(x.get('sha256') or '')[:12]}")

    if len(subsets) == 1:
        return f"Every seat read the same record text ({one(subsets[0])}; SHA-256, first 12 characters)."
    parts = [f"{', '.join(agent_label(str(r)) for r in x.get('seats') or [])} read {one(x)}" for x in subsets]
    return ("The seats did not all read the same record text (a lane reader reads its own lane): "
            + "; ".join(parts) + " (SHA-256, first 12 characters).")


def totals_line(run: dict) -> str:
    """How long the review took and how many reviewer calls it made ("" when not recorded)."""
    progress = run.get("progress")
    if not isinstance(progress, dict) or type(progress.get("calls")) is not int or not progress.get("seconds"):
        return ""
    minutes = max(1, round(float(progress["seconds"]) / 60))
    calls = progress["calls"]
    return (f"This review took about {minutes} minute{'' if minutes == 1 else 's'} and made {calls} reviewer "
            f"call{'' if calls == 1 else 's'}.")


def unused_lines(run: dict) -> list[str]:
    """Records no kept claim cites ([] when every record was drawn on, or the run recorded none)."""
    rows = run.get("unused_records")
    if not isinstance(rows, list):
        return []
    out = [f"  - {' '.join(str(u.get('title') or 'an untitled record').split())[:160]}"
           + ("" if u.get("content") else " (not read: see above)") for u in rows if isinstance(u, dict)]
    sweep = run.get("sweep")
    if out and isinstance(sweep, dict) and sweep.get("read"):
        out.append(f"  The integrator read {len(sweep.get('records') or [])} of them again against the table: "
                   f"{sweep.get('claims', 0)} claim{'' if sweep.get('claims') == 1 else 's'} came of it."
                   + (f" {plain(sweep['note'], run)}" if sweep.get("note") else ""))
    return out


def agreement_lines(syn: dict, run: dict | None = None) -> list[str]:
    """What the independent write-ups agreed and differed on ([] for one write-up).
    With `run`, a difference is put in plain words as the page puts it (a record
    number becomes the record, a row label the explanation's number)."""
    agreement = syn.get("agreement") if isinstance(syn, dict) else None
    if not isinstance(agreement, dict) or not agreement.get("summary"):
        return []
    say = (lambda text: plain(text, run)) if run is not None else str
    out = [str(agreement["summary"])]
    for diff in agreement.get("differences") or []:
        if isinstance(diff, dict) and diff.get("topic"):
            out.append(f"Differed on {say(diff['topic'])}: "
                       + " / ".join(say(v) for v in diff.get("versions") or []))
    if agreement.get("note"):
        out.append(str(agreement["note"]))
    return out


def failed_seats_line(run: dict) -> str:
    """E17: one honest line when seated reviewers could not answer ("" when all did).
    Runs stored before E17 carry no counts; the roster's stages give the same numbers."""
    roster = [r for r in (run.get("roster") or []) if isinstance(r, dict)]
    seated = run.get("seats_seated")
    failed = run.get("seats_failed")
    if type(seated) is not int:
        seated = len(roster)
    if type(failed) is not int:
        failed = sum(1 for r in roster if r.get("stage") == "failed")
    if failed <= 0 or seated <= 0:
        return ""
    rest = max(0, seated - failed)
    return (f"{failed} of {seated} reviewer{'' if seated == 1 else 's'} could not answer; "
            f"this answer rests on the other {rest}.")


def title_only_line(run: dict) -> str:
    """One honest line naming the entries the reviewers did not read, each by
    its title with why ("" when every record's content was read)."""
    content = run.get("content")
    rows = content.get("title_only") if isinstance(content, dict) else None
    known = content.get("exists_only") if isinstance(content, dict) else None
    if not isinstance(rows, list) and not isinstance(known, list):
        return ""
    names = []
    for row in known if isinstance(known, list) else []:  # it exists (a study that was done, a stored document)
        if isinstance(row, dict):
            names.append(_title(run, row.get("id")) + f": {EXISTS_WORDS.get(row.get('reason'), 'not read')}")
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        why = TITLE_ONLY_WHY.get(row.get("reason"))
        names.append(_title(run, row.get("id")) + (f": {why}" if why else ""))
    if not names:
        return ""
    total = content.get("records") if type(content.get("records")) is int else len(_records(run))
    return (f"{len(names)} of the {total} entr{'y' if total == 1 else 'ies'} chosen "
            f"{'was' if len(names) == 1 else 'were'} not read by this review: {'; '.join(names)}. "
            f"{'It is' if len(names) == 1 else 'They are'} in the person's account; this answer does not rest on "
            f"{'it' if len(names) == 1 else 'them'}.")


def read_in_part_line(run: dict) -> str:
    """One honest line naming the records that were too long to read to their
    end ("" when every record was read whole, or the run recorded none)."""
    content = run.get("content")
    rows = content.get("cut") if isinstance(content, dict) else None
    if not isinstance(rows, list):
        return ""
    names = []
    for row in rows:
        if not isinstance(row, dict) or type(row.get("read")) is not int or type(row.get("of")) is not int:
            continue
        names.append(f"{_title(run, row.get('id'))} (the first {row['read']:,} of {row['of']:,} characters)")
    if not names:
        return ""
    return (f"{len(names)} record{'' if len(names) == 1 else 's'} too long to read to the end: "
            f"{'; '.join(names)}. This answer rests on the part that was read; what the rest says is not known.")


def plan_error_text(error) -> str:
    """Why the planner did not choose the team, in plain words ("" when it did).
    The run stores a code (planner_invalid_output, planner_unavailable:<what
    failed>, ...); the sheet never prints it. Same sentences as the lane page."""
    raw = str(error or "").strip()
    if not raw:
        return ""
    why = "the planner did not give a usable answer"
    if raw.startswith("planner_unavailable"):
        low = raw.lower()
        if "timeout" in low:
            why = "the planner took too long to answer"
        elif "truncated" in low:
            why = "the planner's answer was cut off"
        else:
            why = "the planner could not be reached"
    elif raw == "planner_invalid_output":
        why = "the planner's answer could not be read"
    elif raw == "planner_no_reader":
        why = "the planner's team had nobody to read the records"
    elif raw == "planner_too_few":
        why = "the planner's team was too small"
    return f"Every eligible reviewer sat because {why}."


def literature_lines(run: dict) -> tuple[str, list[str]]:
    """-> (what was searched for, one line per hit). The first is "" for a run
    with no scout or one stored before the search terms were kept."""
    hits = [h for h in (run.get("lit_hits") or []) if isinstance(h, dict)]
    query = run.get("lit_query")
    if hits:
        searched = f"Searched for: {query}" if isinstance(query, str) and query else ""
    elif query == "":
        searched = "No literature search ran: the question names no clinical term to search for."
    elif isinstance(query, str):
        searched = f"The literature search for \"{query}\" returned nothing the reviewers could cite."
    else:
        searched = ""
    # a year of 0 is the literature client's "unknown", never a year to print
    return searched, [f"pmid:{h.get('pmid')} ({h.get('year') or 'year not recorded'}) {h.get('title') or ''}"
                      for h in hits]


def _claims_by_group(run: dict) -> list[tuple[int | None, list[dict]]]:
    """Group the run's CLAIMS by their own `group` key (groups metadata may
    carry empty claim lists; the claims rows are authoritative)."""
    claims = run.get("claims") or []
    if not claims:
        return []
    groups: dict[int | None, list[dict]] = {}
    order: list[int | None] = []
    for c in claims:
        gid = c.get("group")
        if gid not in groups:
            groups[gid] = []
            order.append(gid)
        groups[gid].append(c)
    known = [g["id"] for g in run.get("groups") or []]
    order.sort(key=lambda g: known.index(g) if g in known else len(known))
    return [(gid, groups[gid]) for gid in order]


def _fmt_pct(x: float) -> str:
    return f"{float(x):.2f}"


def _model_rating(x) -> str:
    if x is None:
        return "not recorded"
    return _fmt_pct(x)


def _html_text(value) -> str:
    """Escape every field and wrap long tokens without altering their text.

    No URL is activated. Break opportunities work in a downloaded sheet
    whatever the reader's window is."""
    def token(match):
        text = match.group(0)
        return "<wbr>".join(html.escape(text[i:i + 16])
                           for i in range(0, len(text), 16))
    if value is None:
        return "not recorded"
    # Escape short spans too; only the trusted break tag is markup.
    return "".join(token(m) if len(m.group(0)) >= 25 else html.escape(m.group(0))
                   for m in re.finditer(r"\S+|\s+", str(value)))


# ------------------------------------------------------------ the sheet
def sections(run: dict) -> list[dict]:
    """The sheet as an ordered list of sections, the same for both formats:
    {"part": "answer" | "table" | "appendix", "heading", "kind": "text" |
    "list" | "table", "lines": [str] | "rows": [dict]}. The answer first."""
    syn = run.get("synthesis") if isinstance(run.get("synthesis"), dict) else {}
    out: list[dict] = []

    def add(part: str, heading: str, lines, kind: str = "list") -> None:
        lines = [str(x) for x in lines if str(x).strip()]
        if lines:
            out.append({"part": part, "heading": heading, "kind": kind, "lines": lines})

    # ---- the answer
    add("answer", "The answer (AI draft)", [plain(syn.get("text"), run) or "Synthesis not recorded"], "text")
    leading = syn.get("leading") if isinstance(syn.get("leading"), dict) else {}
    care = []
    if syn.get("seek_care"):
        care.append(plain(syn["seek_care"], run))
    if syn.get("urgency_words"):
        care.append(f"How soon to be seen: {syn['urgency_words']}.")
    add("answer", "When to seek care", care, "text")
    main = [plain(p, run) for p in syn.get("points") or []]
    if leading.get("explanation"):
        main.insert(0, f"Leading explanation: {first_read(leading['explanation'], run)}")
    add("answer", "The main points", main)
    unsettled = [plain(g, run) for g in syn.get("gaps") or []]
    unsettled += [f"Left open by the reviewers: {line.strip()[2:]}" for line in issue_lines(run, ("left_open", "open"))
                  if line.startswith("  - ")]
    unsettled += agreement_lines(syn, run)[1:]
    add("answer", "What the records could not settle", unsettled)
    add("answer", "Questions to ask your clinician",
        [plain(q, run) for q in syn.get("questions") or []] or ["Questions not recorded"])
    not_read = [x for x in (title_only_line(run), read_in_part_line(run), failed_seats_line(run)) if x]
    add("answer", "What was not read", not_read)

    # ---- the table
    rows = table_rows(run)
    if rows:
        out.append({"part": "table", "heading": "The possible explanations", "kind": "table", "rows": rows,
                    "lines": table_lines(run)})

    # ---- appendix: how the review was made
    made = [x for x in (totals_line(run), reading_line(run)) if x]
    made += agreement_lines(syn)[:1]
    content = run.get("content") or {}
    if isinstance(content, dict) and "records" in content:
        made.append(f"{content.get('with_content', 0)} of {content.get('records', 0)} chosen entries had content "
                    "the reviewers could read.")
    dropped = run.get("dropped") or {}
    def some(n, one: str, many: str) -> str:
        return f"{n} {one if n == 1 else many}"

    made.append(f"Citation guard: {some(dropped.get('uncited', 0), 'uncited claim', 'uncited claims')} and "
                f"{some(dropped.get('foreign', 0), 'claim', 'claims')} citing a source outside this review were "
                f"dropped ({some(dropped.get('foreign_cites', 0), 'bad citation', 'bad citations')}).")
    add("appendix", "How this review was made", made)
    def words(value, missing: str, known: dict | None = None) -> str:
        if value in (None, ""):
            return missing
        return (known or {}).get(value) or " ".join(str(value).replace("_", " ").replace(".", " ").split())

    listed = [f"{str(r.get('occurred_at') or '')[:10] or 'date not recorded'} — "
              f"{words(r.get('card'), 'lane not recorded', CARD_WORDS)}/{words(r.get('kind'), 'kind not recorded')}: "
              f"{' '.join(str(r.get('title') or 'title not recorded').split())}" for r in _records(run)]
    add("appendix", "Selected source summaries",
        ["Selected source summaries: the entries chosen for this review, by date, kind and title."] + listed
        if listed else ["Source summaries not recorded"])
    plan = run.get("plan") or {}
    team = []
    if isinstance(plan, dict) and plan.get("source"):
        team.append("The team was chosen by the " + ("planner" if plan.get("source") == "planner" else "rules") + "."
                    + (f" {first_read(plan['note'], run)}" if plan.get("note") else ""))
        if plan.get("error"):
            team.append(plan_error_text(plan["error"]))
        team += [f"Gap noted before the review: {first_read(g, run)}" for g in plan.get("gaps") or []]
    for r in run.get("roster") or []:
        stage = STAGE_WORDS.get(r.get("stage"), "was not reached")
        note = f" — {r['error']}" if r.get("error") else ""
        n = r.get("claims", 0)
        team.append(f"{agent_label(r.get('role', ''))}: {stage}, {n} claim{'' if n == 1 else 's'} kept{note}"
                    + (f" (AI model: {r['model']})" if r.get("model") else ""))
        if r.get("reason"):
            team.append(f"    Seated because: {first_read(r['reason'], run)}")
    team += [f"{agent_label(s_.get('role', ''))} sat out: {s_.get('reason', '')}" for s_ in run.get("sits_out") or []]
    add("appendix", "The reviewers", team or ["Reviewers not recorded"])
    steps = []
    for rd in run.get("rounds") or []:
        why = f" — {first_read(rd['reason'], run)}" if rd.get("reason") else ""
        calls = rd.get("calls", 0)
        steps.append(f"{rd.get('label') or 'A round'}: {STATUS_WORDS.get(rd.get('status'), 'not recorded')}, "
                     f"{calls} call{'' if calls == 1 else 's'}{why}")
        for step in rd.get("steps") or []:
            if isinstance(step, dict) and step.get("label"):
                steps.append(f"    {step['label']}" + (f": {first_read(step['note'], run)}" if step.get("note") else ""))
    add("appendix", "The rounds", steps)
    add("appendix", "Issues and how each was settled",
        [("    " + x.strip()) if x.startswith("      ") else x.strip()[2:] for x in issue_lines(run)])
    advocate = run.get("advocate")
    if isinstance(advocate, dict) and advocate.get("case"):
        add("appendix", "The case for the strongest alternative (devil's advocate)", [
            f"Argued for: {plain(advocate.get('alternative') or 'not named', run)}", plain(advocate["case"], run),
            f"What would decide it: {plain(advocate['decider'], run)}" if advocate.get("decider") else ""])
    add("appendix", "What reviewers changed their mind about", [x.strip()[2:] for x in mind_lines(run)])
    add("appendix", "Questions between reviewers", [x.strip().lstrip("- ") for x in question_lines(run)])
    add("appendix", "The explanations compared two at a time", [x.strip() for x in comparison_lines(run)])
    add("appendix", "Records no reviewer drew on", [x.strip().lstrip("- ") for x in unused_lines(run)])
    findings = [RATING_NOTE]
    gid = 0
    for _group, claims in _claims_by_group(run):
        gid += 1
        dis = claims[0].get("disagreement") if claims else None
        findings.append(f"Group {gid}" + (f": disagreement {_fmt_pct(dis)} (0 = agreement, 1 = full dissent)"
                                          if dis is not None else ""))
        for c in claims:
            stance = "DISSENT" if c.get("stance") == "dissent" else "support"
            findings.append(f"    ({agent_label(c.get('agent', ''))}, {stance}, model self-rating "
                            f"{_model_rating(c.get('confidence'))}) {claim_text(c, run)} — {_sources(c, run)}"
                            f"{_claim_tags(c)}")
    if not run.get("claims"):
        findings.append("(no cited claims survived the citation guard)")
    add("appendix", "Findings (every claim keeps its sources)", findings)
    fu = syn.get("follow_up")
    if isinstance(fu, dict) and fu.get("seat"):
        add("appendix", "The referee's follow-up question", [
            f"Asked of {agent_label(str(fu.get('seat', '')))}: {plain(fu.get('question'), run)} "
            f"({fu.get('claims', 0)} cited claims came of it)" + (f" (failed: {fu['error']})" if fu.get("error") else "")])
    searched, lit = literature_lines(run)
    add("appendix", "Literature cited",
        ([searched] if searched else []) + lit if lit else
        [searched or "Literature search hits not recorded; no literature evidence implied."])
    add("appendix", "About this sheet", [SOURCE_NOTE, RELEASE_NOTE,
                                         f"Written by: {syn.get('model') or 'model not recorded'}"])
    return out


def _zone(tz: str):
    try:
        return zoneinfo.ZoneInfo(str(tz or "UTC"))
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        return timezone.utc


def local_day(stamp, tz: str = "UTC") -> str:
    """The calendar day of a stored UTC moment where the person is ("7 November
    2026"): an evening release is not dated a day ahead. A value that is not a
    moment is shown as it is."""
    if len(str(stamp or "")) <= 10:
        return delib.plain_date(stamp)  # a bare day is that day everywhere
    try:
        moment = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return delib.plain_date(moment.astimezone(_zone(tz)).date().isoformat())
    except (TypeError, ValueError):
        return delib.plain_date(stamp)


def _local_records(run: dict, tz: str = "UTC") -> dict:
    """The run as the sheet names its records: each record stored with a moment
    is dated by the person's own day where they are, as the record picker and
    the page date it (a note made at 20:05 in New York is stored the next UTC
    day: bug hunt 2026-11-24). A copy for the sheet; nothing stored changes."""
    records = run.get("records")
    if not isinstance(records, list):
        return run
    return dict(run, records=[dict(r, occurred_at=person_day(r["occurred_at"], tz))
                              if isinstance(r, dict) and isinstance(r.get("occurred_at"), str) else r
                              for r in records])


def _released(run: dict, tz: str = "UTC") -> str:
    return f"Human-released: {local_day(run.get('released_at'), tz)}" if run.get("released_at") else "Release not recorded"


def _generated(tz: str = "UTC") -> str:
    now = datetime.now(timezone.utc).astimezone(_zone(tz))
    return f"Generated by BALM swarm lane on {delib.plain_date(now.date().isoformat())} at {now:%H:%M} ({now.tzname() or 'UTC'})"


def build_sheet_text(run: dict, tz: str = "UTC") -> str:
    """Plain-text doctor-visit sheet for a released run. `tz`: the person's
    time zone (the request's), for the day of release and of this sheet, and
    the day a record is named by."""
    run = _local_records(run, tz)
    lines = ["BALM — REVIEW OF YOUR RECORDS / DOCTOR-VISIT SHEET", "=" * 51,
             f"Question:   {run.get('question', '')}", _released(run, tz), DISCLAIMER]
    part = "answer"
    for sec in sections(run):
        if sec["part"] != part:
            part = sec["part"]
            if part == "appendix":
                lines += ["", "=" * 51, "APPENDIX — HOW THIS REVIEW WAS MADE", "=" * 51]
        lines += ["", sec["heading"].upper()]
        if sec["kind"] == "text":
            lines += [f"  {x}" for x in sec["lines"]]
        elif sec["kind"] == "table":
            lines += sec["lines"]
        else:
            lines += [x if x.startswith("    ") else f"  - {x}" for x in sec["lines"]]
    lines += ["", DISCLAIMER, _generated(tz)]
    return "\n".join(lines) + "\n"


SHEET_STYLE = """
:root { color-scheme: light; }
html, body { background: #fff; }
body { font: 16px/1.5 Georgia, 'Times New Roman', serif; color: #1c1c1c; max-width: 46rem; margin: 2rem auto; padding: 0 1.2rem; }
h1 { font: 600 1.5rem/1.25 system-ui, sans-serif; margin: 0 0 .3rem; }
h2 { font: 600 1.08rem/1.3 system-ui, sans-serif; margin: 1.5rem 0 .4rem; }
h3 { font: 600 .82rem/1.3 system-ui, sans-serif; letter-spacing: .06em; text-transform: uppercase; color: #555;
     margin: 2.4rem 0 0; padding-top: .8rem; border-top: 2px solid #1c1c1c; }
p, li, td, th, h1, h2 { overflow-wrap: anywhere; }
.meta, footer { font: .86rem/1.45 system-ui, sans-serif; color: #555; }
.answer { border-left: 4px solid #1c1c1c; padding: .2rem 0 .2rem 1rem; }
.answer p { font-size: 1.06rem; }
ul { padding-left: 1.2rem; margin: .3rem 0; }
li { margin: .25rem 0; }
li.sub { list-style: none; margin-left: 1rem; color: #333; font-size: .94rem; }
table { border-collapse: collapse; width: 100%; font: .88rem/1.4 system-ui, sans-serif; margin: .5rem 0; }
th, td { border: 1px solid #999; padding: .35rem .45rem; vertical-align: top; text-align: left; }
th { background: #eee; }
.appendix { font-size: .92rem; }
@media (max-width: 640px) {
  body { margin: 1rem auto; padding: 0 .9rem; font-size: 15px; }
  h1 { font-size: 1.25rem; }
  /* the table becomes one block per explanation, each cell under its own label */
  table, tbody, tr, td { display: block; width: auto; }
  thead { display: none; }
  tr { border: 1px solid #999; margin: .6rem 0; padding: .2rem .55rem; }
  td { border: 0; border-bottom: 1px solid #ddd; padding: .3rem 0; }
  td:last-child { border-bottom: 0; }
  td:empty { display: none; }
  td::before { content: attr(data-label); display: block; font-weight: 600; font-size: .78rem; color: #555; }
}
@media print {
  body { margin: 0; max-width: none; font-size: 11pt; }
  h2, h3 { break-after: avoid; }
  tr, li, .answer { break-inside: avoid; }
  .appendix { font-size: 9.5pt; }
}
"""


def build_sheet_html(run: dict, tz: str = "UTC") -> str:
    """Print HTML doctor-visit sheet: one self-contained file, styled for reading
    on a wide or a narrow screen and for printing. No script, no style
    attribute, no external resource. `tz`: the person's time zone."""
    run = _local_records(run, tz)
    e = _html_text
    out = ["<!doctype html>", '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           "<title>BALM review of your records</title>", f"<style>{SHEET_STYLE}</style>", "</head><body><main>",
           "<h1>Review of your records: sheet for a doctor&#x27;s visit</h1>",
           f'<p class="meta">Question: {e(run.get("question", ""))}<br>{e(_released(run, tz))}<br>{e(DISCLAIMER)}</p>']
    part = "answer"
    for sec in sections(run):
        if sec["part"] != part:
            part = sec["part"]
            if part == "appendix":
                out.append('<h3>Appendix: how this review was made</h3><div class="appendix">')
        out.append(f"<h2>{e(sec['heading'])}</h2>")
        if sec["kind"] == "text":
            cls = ' class="answer"' if sec["heading"].startswith("The answer") else ""
            out.append(f"<section{cls}>" + "".join(f"<p>{e(x)}</p>" for x in sec["lines"]) + "</section>")
        elif sec["kind"] == "table":
            out.append("<table><thead><tr><th scope=\"col\">No.</th><th scope=\"col\">Explanation</th>"
                       "<th scope=\"col\">How it stands</th><th scope=\"col\">For</th><th scope=\"col\">Against</th>"
                       "<th scope=\"col\">Would confirm or exclude it</th><th scope=\"col\">If true, to be seen</th>"
                       "</tr></thead><tbody>")
            for r in sec["rows"]:
                extra = "".join(f"<br><em>{e(label)}: {e(r[key])}</em>" for label, key in
                                (("Compared with the others", "compared"), ("Changed during the review", "changed"))
                                if r[key])
                # data-label: what a cell is, shown before it when the table is stacked on a narrow screen
                out.append(f"<tr><td data-label=\"No.\">{r['n']}</td>"
                           f"<td data-label=\"Explanation\">{e(r['explanation'])}{extra}</td>"
                           f"<td data-label=\"How it stands\">{e(r['standing'])}</td>"
                           f"<td data-label=\"For\">{e(r['for']) if r['for'] else ''}</td>"
                           f"<td data-label=\"Against\">{e(r['against']) if r['against'] else ''}</td>"
                           f"<td data-label=\"Would confirm or exclude it\">{e(r['confirm']) if r['confirm'] else ''}</td>"
                           f"<td data-label=\"If true, to be seen\">{e(r['urgency']) if r['urgency'] else ''}</td></tr>")
            out.append("</tbody></table>")
        else:
            out.append("<ul>" + "".join(
                f'<li class="sub">{e(x.strip())}</li>' if x.startswith("    ") else f"<li>{e(x)}</li>"
                for x in sec["lines"]) + "</ul>")
    if part == "appendix":
        out.append("</div>")
    out.append(f"<footer><p>{e(DISCLAIMER)}</p><p>{e(_generated(tz))}</p></footer>")
    out.append("</main></body></html>")
    return "\n".join(out) + "\n"
