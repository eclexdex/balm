"""The swarm run (ERRATA E13–E17; deliberation, parallel calls and independent write-ups E26).

collect -> plan -> read -> deliberate -> check and grade -> write up -> held.

Phase "read":     every seated reader (record historian, imaging / lab / medication /
                  visit / genetic readers, literature scout) reads the records it is
                  allowed, WHOLE (sources.WHOLE: no field cut at 4,000 characters; long
                  content is read in pieces, one call a piece), and writes a memo with
                  its reasoning, its claims (each with the record's own words in
                  "quote" and what would change its mind) and what it could not
                  determine. Calls of one round run at the same time, at most
                  limits.parallel per model backend. The words a seat says it copied
                  are looked for in the cited record in code (quote_check).
Phase "respond":  deliberation. The clinical integrator builds the table of possible
                  explanations and the list of issues; then, for as many rounds as the
                  planner asked for (within BALM_SWARM_MAX_ROUNDS), every reader
                  answers specific claims of other seats by index (agree, disagree,
                  refine), answers the open issues and says where it changed its mind,
                  while the devil's advocate argues for the strongest alternative; the
                  integrator then UPDATES the table and settles issues. A round that
                  changes nothing ends the deliberation; an issue still open at the
                  end is marked left open.
Phase "critique": every claim is checked against the record text itself, a dozen
                  claims a call on the text model (close reading, several calls at
                  once); the skeptic then says, with the checks in view, where the
                  team went further than the records; the evidence grader grades
                  every claim with the checks in view.
Phase "referee":  limits.referee_runs independent write-ups; they are compared in code
                  on the fixed points (which row of the table leads, how soon to be
                  seen); one of them may ask ONE seated reader one bounded follow-up;
                  the final answer states what the write-ups agree on and shows both
                  versions where they differ. The answer never tells the person what
                  to take or stop (such a sentence is removed) and always says when to
                  seek care.
The roster is chosen per run by rules (engine/roster.py) and narrowed by the planner;
empty chairs are reported as `sits_out`.
Failures: a chosen entry no longer on the timeline at the start -> records_gone, and
no selected record could be read beyond its title -> ContentUnreadable (both before
any model call); no reader finished -> AllAgentsFailed; more than half of the
first-round seats failed -> NotEnoughReviewers; no kept claims after the read round ->
no_evidence; no write-up at all -> RefereeFailed; the run's token cap -> ResourceBudget.
One seat failing never fails the run, but it is counted, named to the referee and
shown (E17): a reply that was cut off or timed out is retried once, then the seat
fails with a readable reason. Role agreement is never treated as verification.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import sqlite3
import threading
import time
from typing import Callable

from balm.core import ai as ai_mod
from balm.core import config as config_mod

from . import chronicle as chronicle_mod
from . import claims as claims_mod
from . import deliberation as delib
from . import grouping
from . import limits as limits_mod
from . import litquery as litquery_mod
from . import personas as personas_mod
from . import planner as planner_mod
from . import prompts
from . import roster as roster_mod
from . import store
from . import tournament as tourney
from .prompts import (ABOUT_CONTRACT, GRADER_CONTRACT, MAX_DIGEST_CLAIMS, OUTPUT_CONTRACT,  # noqa: F401 — re-exported
                      REFEREE_CONTRACT, RESPOND_BRIEF, SHORTHAND_NOTE, UNTRUSTED, claims_digest)
from .sources import (CONTENT_HEAD, MAX_BLOCK_CHARS, MAX_FIELD_CHARS, NO_CONTENT_REASONS, NO_EXPORT, NO_MATCH,
                      EXISTS_MARK, EXISTS_WORDS, LANE_ERROR, NOT_READ, BEING_READ, PIECE_CHARS,
                      PROMPT_CONTENT_CHARS, SWARM_NOT_RECORDS, WHOLE, ContentSource,
                      LaneContentSource, RecordSummary, SwarmSource, TimelineSource, build_content,
                      build_context, content_pieces, log_content_failure, not_record_reason, one_count,
                      person_day, REVIEWED_READ_MARK)

ROLES = roster_mod.ROLE_ORDER  # every seat that CAN sit; the run seats a subset
CRITICS = personas_mod.CRITICS
REFEREE_ROLE = "referee"
JUDGE_ROLE = "judge"  # the model that compares the explanations two at a time; not a seat
# The default cap of one run: reported input + output across every call. The cap a
# run is held to is its limits.run_tokens (BALM_SWARM_RUN_TOKENS).
MAX_RUN_TOKENS = config_mod.SWARM_RUN_TOKENS_DEFAULT
# No swarm call passes an output limit: the AI client then asks for the ceiling of
# the call's role (ai.output_ceiling), which the operator can raise per role. The
# name stays for the callers' guard (tests/core): it is the client's own ceiling.
SEAT_MAX_TOKENS = ai_mod.MAX_OUTPUT_TOKENS
SEAT_ATTEMPTS = 2  # a cut-off or timed-out reply is retried once
RETRYABLE = (ai_mod.AITruncated, ai_mod.AITimeout)
MAX_FOLLOW_UP_CHARS = 400
FINAL_WRITE_ATTEMPTS = 5  # the finished review's own write, each try waiting up to 2 s for the database
# The check of every claim against the record text is close reading, many times
# over: it runs on the text model, a dozen claims a call, several calls at once
# (a batch of thirty on the reasoning model took over eight minutes). The
# skeptic's own dissent, which is judgement, stays on the reasoning model.
CHECK_BATCH = 12   # claims checked against the records in one call
CHECK_WHOLE_CHARS = 4 * PIECE_CHARS  # up to here a check carries every record; past it, the cited ones
GRADE_BATCH = 40   # claims the grader grades in one call
RESTATED = 0.6     # word overlap (Jaccard) at which an integrator's claim only restates one on the board
# What the literature scout reads of the papers its search returned. It used to
# be given their titles only, so what it said a paper "says" came from a title.
# The bounds are the ones record content has (sources.py): one paper's passage
# is one field of one item, and the papers together are one record's block.
LIT_PASSAGE_CHARS = MAX_FIELD_CHARS  # 4,000 for one paper: the most one hit carries (ai.LIT_PASSAGE_MAX)
LIT_SECTION_CHARS = MAX_BLOCK_CHARS  # 40,000 of passage text in one prompt (a search returns 8 hits)
GRADES = ("high", "moderate", "low", "very_low")

ROLE_BRIEF = personas_mod.ROLE_BRIEF  # the persona library (E16) is the one source of briefs

# Readable reasons for a seat that could not answer (roster `error`); the stable
# code rides alongside as `error_code`.
FAILURE_TEXT = {
    "ai_timeout": "The model took too long to answer",
    "ai_truncated": "The model's answer was cut off before it finished",
    "ai_unavailable": "The AI service did not give a usable answer",
    "lit_unavailable": "The literature search did not answer, so this reviewer had nothing to cite",
    "no_usable_reply": "This reviewer gave no usable reply, so it did not report",
    "error": "This reviewer stopped on an unexpected problem",
}
REFEREE_FAILURE_TEXT = {
    "referee_unavailable": "the referee could not be reached",
    "referee_timeout": "the referee took too long to answer",
    "referee_truncated": "the referee's answer was cut off before it finished",
    "referee_invalid_output": "the referee's answer could not be read",
    "referee_empty_output": "the referee returned an empty answer",
}
NOT_ENOUGH_REVIEWERS = "not enough reviewers answered"
# Stored as the run's error when no selected record yielded content. The page
# says it in full: "BALM could not read the contents of the records you chose".
CONTENT_UNREADABLE = "record contents could not be read"
# Stored as the run's error when an entry the person chose is gone from their timeline at the start.
RECORDS_GONE = "records_gone"
# Why a record was read by its title only, in words for a model prompt. The
# payload stores the code (sources.NO_CONTENT_REASONS); nothing here quotes an
# exception.
TITLE_ONLY_WORDS = {
    "lane_error": "BALM hit a problem opening it",
    "no_export": "this kind of record cannot be opened for a review",
    "no_match": "nothing is stored behind this timeline entry any more",
    "empty": "nothing readable is stored in it",
    "not_reviewed": "it is an AI image read that has not been reviewed, so it was not used",
    "ai_output": "it is an earlier AI review or answer, not a record, so it was not used",
    "not_a_record": "it is a filing or account entry, not a record: there is nothing in it to read",
    "not_read": "it is a stored document that has not been read yet, so its text was not available",
    "being_read": "it is a stored document that was still being read when this review started",
    "no_text": "it is a stored document in which no text was found",
    "could_not_read": "it is a stored document that could not be read",
    "no_report": "it is an imaging study with no report, note or reviewed AI read stored with it",
}

# Which records' CONTENT a seat reads (E14): readers see their own lane;
# every other seat (historian, scout, integrator, advocate, critics) sees everything.
SEAT_CARDS: dict[str, tuple[str, ...] | None] = {
    "radiology": ("imaging",), "labs": ("labs",), "genetics": ("genomics",),
    "meds": ("meds",), "visit": ("visit",),
}

PHASES = (
    ("read", "Independent reads"),
    ("respond", "Deliberation"),
    ("critique", "Record check and evidence grades"),
    ("referee", "Independent write-ups and the answer"),
)
# Progress: where each phase starts and ends, in percent of the job.
_PHASE_PCT = {"read": (10, 30), "respond": (30, 62), "critique": (62, 78), "referee": (78, 94)}
_COLLECT_PCT = 5
_FINAL_PCT = 95


class SwarmRunError(Exception):
    """Run-level failure (stored as the run's error; job fails)."""


class RefereeFailed(SwarmRunError):
    pass


class AllAgentsFailed(SwarmRunError):
    pass


class NotEnoughReviewers(SwarmRunError):
    """More than half of the first-round seats failed: no answer is presented."""


class ContentUnreadable(SwarmRunError):
    """Not one selected record yielded content: an answer would rest on record
    titles alone and look normal, so none is presented."""


class SeatFailure(Exception):
    """A seat could not take its turn for a reason that is not a model error."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def failure_code(exc: BaseException) -> str:
    if isinstance(exc, (ai_mod.AIUnavailable, SeatFailure)):
        code = getattr(exc, "code", "ai_unavailable")
        return code if code in FAILURE_TEXT else "ai_unavailable"
    return "error"


def failure_reason(exc: BaseException, tried: int = 1) -> str:
    """Plain words for the roster; never the exception's own text."""
    return FAILURE_TEXT[failure_code(exc)] + (" (tried twice)." if tried > 1 else ".")


class ResourceBudget(SwarmRunError):
    pass


def stops_the_run(exc: BaseException) -> bool:
    """An error of one call that ends the whole run (a withdrawn consent, the
    token cap). One write-up that could not be made does not: the others stand."""
    return isinstance(exc, SwarmRunError) and not isinstance(exc, RefereeFailed)


def _record_ids(records: list[RecordSummary]) -> set[str]:
    return {r.id for r in records}


class ContentBlocks(dict):
    """record id -> content block for one run, plus the records that have none
    (`title_only`: [{id, reason}]), so every prompt that is given the blocks can
    also say which records were read by title only."""

    def __init__(self, blocks: dict | None = None, title_only: list[dict] | None = None,
                 cut: list[dict] | None = None, exists: list[dict] | None = None,
                 reviewed_reads: list[dict] | None = None):
        super().__init__(blocks or {})
        # records whose block carries an AI read of the study that the person looked at and accepted:
        # [{id, made, accepted, reviewed, unreviewed}]. It was reviewed and it is used (reviewed_read_note).
        self.reviewed_reads: list[dict] = list(reviewed_reads or [])
        self.title_only: list[dict] = list(title_only or [])
        # records whose block says only that the item exists (a study that was done with no reading on
        # file, a stored document that was not read): [{id, reason}]. Never counted as content.
        self.exists: list[dict] = list(exists or [])
        # records longer than one review reads: [{id, read, of}] (characters); their
        # blocks say so themselves, and the referee is told by name (read_in_part_note)
        self.cut: list[dict] = list(cut or [])


def read_in_part_note(records: list[RecordSummary], cut: list[dict] | None) -> str:
    """One line naming the records that were read only in part; "" when every
    record with content was read to its end."""
    by_id = {r.id: r for r in records}
    names = []
    for row in cut or []:
        rec = by_id.get(str(row.get("id")))
        if rec is None:
            continue
        names.append(f'record {rec.id} "{" ".join(str(rec.title).split())[:120]}" (the first '
                     f'{int(row.get("read") or 0):,} of {int(row.get("of") or 0):,} characters)')
    if not names:
        return ""
    return ("Records read only IN PART, because they are longer than one review reads: " + "; ".join(names)
            + ". What the rest of each says is unknown to this review; it is not evidence that something is "
            "absent or normal.")


def title_only_note(records: list[RecordSummary], title_only: list[dict] | None) -> str:
    """One line naming the records BALM could read by title only, each with why
    in plain words; "" when every record's content was read."""
    by_id = {r.id: r for r in records}
    names = []
    for row in title_only or []:
        rec = by_id.get(str(row.get("id")))
        if rec is None:
            continue
        why = TITLE_ONLY_WORDS.get(row.get("reason"), TITLE_ONLY_WORDS["no_match"])
        names.append(f'record {rec.id} "{" ".join(str(rec.title).split())[:120]}" ({why})')
    if not names:
        return ""
    return ("Records BALM could read by TITLE ONLY: " + "; ".join(names) + ". Their contents were "
            "not available to this review. That is a reading problem in BALM, not evidence that a "
            "record is empty, missing or was never made: do not guess what they say. The person already "
            "holds every one of them: never advise the person to request, obtain or ask anyone for a record "
            "named here; say that this review did not read it, and why.")


def exists_note(records: list[RecordSummary], exists: list[dict] | None) -> str:
    """What every seat and the referee are told of the entries that exist but
    were not read ("" when there are none)."""
    by_id = {r.id: r for r in records}
    names = [f'record {by_id[str(row.get("id"))].id} "{" ".join(str(by_id[str(row.get("id"))].title).split())[:120]}" '
             f'({EXISTS_WORDS.get(row.get("reason"), "not read")})'
             for row in exists or [] if str(row.get("id")) in by_id]
    if not names:
        return ""
    return ("Entries marked " + EXISTS_MARK + ": " + "; ".join(names) + ". Each of them EXISTS: a study listed this "
            "way has been done, and a document listed this way is stored in the person's account. Never say that "
            "it was not performed, not done or missing, and never advise arranging the scan or requesting the "
            "document. Do not infer any finding from its description, its kind or its title. Say that it has not "
            "been read, and that a reading of it (the radiologist's report of the study, or reading the document "
            "in Records) would settle what the records cannot. A claim may cite it only for the fact that it "
            "exists and when.")


REVIEWED_READ_RULE = (
    "The person has looked at that read and accepted it: it WAS reviewed and it IS part of what this review reads. "
    "Never say that it was not reviewed, not used or not included; a line that says other AI reads were not "
    "reviewed is about different reads, never about this one. Weigh it as evidence about what the pictures show: "
    "weaker than a radiologist's report, and more than no reading at all. A claim may rest on it, and a claim "
    "that does must say that it comes from an AI read the person reviewed.")
REVIEWED_READ_REFEREE = (
    " In the synthesis, say in plain words which part rests on an AI read the person reviewed, and that a "
    "radiologist's report of that study would confirm or correct it.")


def reviewed_read_note(records: list[RecordSummary], reviewed: list[dict] | None) -> str:
    """What every seat and the referee are told of the records whose block
    carries an AI read the person reviewed ("" when there are none)."""
    by_id = {r.id: r for r in records}
    names = [f'record {rid} "{" ".join(str(by_id[rid].title).split())[:120]}"'
             for rid in (str(row.get("id")) for row in reviewed or []) if rid in by_id]
    if not names:
        return ""
    return (f"Records with an AI read the person reviewed (under the heading {REVIEWED_READ_MARK}): "
            + "; ".join(names) + ". " + REVIEWED_READ_RULE)


# The fourth real review: the write-up said in its own words that part of the answer rests on an AI read
# the person reviewed, and the sentence below was added all the same, so the point stood in the answer
# twice. As with a difference between write-ups, it is stated once: the sentence is added only when the
# write-up does not say it. A sentence says it when it names an AI read and says, without a "not" on the
# verb, that it was reviewed, looked at or accepted ("not a radiologist's report", or a line about other
# reads that were not reviewed, in the same sentence does not undo that).
_AI_READ = (r"(?:\b(?:AI|computer|machine)(?:[- ](?:generated|made|assisted|written|produced))?(?:[- ]image)?[- ]"
            r"(?:reads?|readings?|interpretations?)\b|\bread(?:ing)? (?:made |done |produced )?by (?:an? |the )?(?:AI|computer)\b)")
_NOT_BEFORE = "".join(f"(?<!{w} )" for w in ("not", "not been", "never", "never been", "n't", "n't been", "n’t", "n’t been"))
_REVIEWED = _NOT_BEFORE + r"\b(?:reviewed|looked at|looked over|accepted|checked|approved|signed off on)\b"
_SAYS_READ_REVIEWED = re.compile(
    rf"{_AI_READ}.{{0,200}}?{_REVIEWED}|{_REVIEWED}\s+(?:the |this |that |an? |its |your )?(?:[\w’'-]+\s+){{0,4}}?{_AI_READ}", re.I)
_DENIES_READ = re.compile(
    rf"{_AI_READ}.{{0,80}}?\b(?:not (?:been )?(?:used|included|considered|reviewed|looked at|accepted)|unreviewed)\b"
    rf"|\bunreviewed {_AI_READ}", re.I)
_SENTENCES = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"“(])")


def says_read_was_reviewed(text: str) -> tuple[bool, bool]:
    """(the text says of an AI read that the person reviewed it, and nowhere
    that it was not reviewed or not used; the text mentions a radiologist)."""
    said = denied = False
    for sentence in _SENTENCES.split(str(text or "")):
        positive = bool(_SAYS_READ_REVIEWED.search(sentence))
        said = said or positive
        # a line about OTHER reads that were not reviewed is not about this one
        if _DENIES_READ.search(sentence) and not positive and not re.search(r"\bother\b", sentence, re.I):
            denied = True
    return said and not denied, bool(re.search(r"\bradiolog", str(text or ""), re.I))


def reviewed_read_sentence(records: list[RecordSummary], reviewed: list[dict] | None, text: str = "") -> str:
    """What the answer says of an AI read the person reviewed, whatever a model
    wrote: that part of the answer may rest on it, that it is not a
    radiologist's report and that one would confirm or correct it. "" when
    there is none, or when the write-up's own words already say it (the point
    is made once); when they say the first half only, the second half alone."""
    by_id = {r.id: r for r in records}
    names = [f'"{" ".join(str(by_id[rid].title).split())[:120]}"'
             for rid in (str(row.get("id")) for row in reviewed or []) if rid in by_id]
    if not names:
        return ""
    one = len(names) == 1
    said, radiologist = says_read_was_reviewed(text)
    if said and radiologist:
        return ""
    if said:
        return ("A radiologist's report of " + ("that study" if one else "those studies")
                + " would confirm or correct what rests on " + ("that AI read." if one else "those AI reads."))
    return (f"Among what this review read {'is an AI read' if one else 'are AI reads'} of " + "; ".join(names)
            + f" that you looked at and accepted. Whatever here rests on {'it' if one else 'them'} rests on an AI "
            "read, not on a radiologist's report: a radiologist's report of "
            + ("that study" if one else "those studies") + " would confirm or correct it.")


def not_read_sentence(records: list[RecordSummary], title_only: list[dict] | None,
                      exists: list[dict] | None = None) -> str:
    """What the answer says, near its top, about the chosen entries this review
    did not read: each by its title, with why ("" when all were read)."""
    by_id = {r.id: r for r in records}
    names = []
    for row in exists or []:
        rec = by_id.get(str(row.get("id")))
        if rec is not None:
            names.append(f'"{" ".join(str(rec.title).split())[:120]}" ({EXISTS_WORDS.get(row.get("reason"), "not read")})')
    for row in title_only or []:
        rec = by_id.get(str(row.get("id")))
        if rec is not None:
            why = TITLE_ONLY_WORDS.get(row.get("reason"), TITLE_ONLY_WORDS["no_match"])
            names.append(f'"{" ".join(str(rec.title).split())[:120]}" ({why})')
    if not names:
        return ""
    n = len(names)
    return (f"This review did not read {n} of the {len(records)} entries you chose: " + "; ".join(names)
            + f". {'It is' if n == 1 else 'They are'} in your account already; nothing in this answer rests on "
            + ("it." if n == 1 else "them."))


def _seat_context(role: str, question: str, records: list[RecordSummary],
                  blocks: dict | None, content: str | None = None) -> str:
    """Question, record list and the record content a seat reads (its own lane's,
    or everything). `content` replaces the content section (a reading piece)."""
    ctx = build_context(question, records)
    cards = SEAT_CARDS.get(role)
    if content is None:
        content = build_content(records, blocks or {}, set(cards) if cards else None,
                                max_chars=PROMPT_CONTENT_CHARS)
    # a seat is told of a reviewed AI read only when it is shown the block that carries it
    shown = {r.id for r in records if not cards or r.card in cards}
    accepted = [row for row in getattr(blocks, "reviewed_reads", None) or [] if str(row.get("id")) in shown]
    note = "\n\n".join(x for x in (reviewed_read_note(records, accepted),
                                    exists_note(records, getattr(blocks, "exists", None)),
                                    title_only_note(records, getattr(blocks, "title_only", None))) if x)
    lane = ""
    if cards and any(r.card not in cards for r in records):
        # a lane reader took "I was shown only its title" for "the record holds only its title"
        lane = (f"You are shown the content of the {' and '.join(cards)} records only. The other records are "
                "listed above by their titles; other reviewers read what is in them. Do not say that they are "
                "empty or that their content is missing, and make no claim about what they contain.")
    return (ctx + ("\n\n" + content if content else "") + ("\n\n" + lane if lane else "")
            + ("\n\n" + note if note else ""))


def _one_line(value) -> str:
    """Retrieved text as one line of printable characters: a passage cannot
    start a line of its own in a prompt."""
    text = "".join(ch if ch.isprintable() else " " for ch in str(value or ""))
    return " ".join(text.split())


def _words(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def lit_papers(lit_hits: list) -> list[dict]:
    """The scout's hits as papers: [{pmid, year, title, passage}], in the order
    they ranked. The literature service returns passages, and one paper can come
    back in several (its title is a passage of its own): the hits of one PubMed
    id are one paper, and its passages are joined in the order they ranked and
    cut to LIT_PASSAGE_CHARS. A passage that only repeats the title is not a
    passage; `passage` is "" when nothing else came back."""
    papers: dict[str, dict] = {}
    for n, hit in enumerate(lit_hits):
        paper = papers.setdefault(str(hit.pmid) or f"hit {n}", {
            "pmid": hit.pmid, "year": hit.year, "title": _one_line(hit.title), "passages": []})
        passage = _one_line(getattr(hit, "snippet", ""))
        if passage and _words(passage) != _words(paper["title"]) and passage not in paper["passages"]:
            paper["passages"].append(passage)
    out = []
    for paper in papers.values():
        text = " … ".join(paper.pop("passages"))
        paper["passage"] = text if len(text) <= LIT_PASSAGE_CHARS else text[:LIT_PASSAGE_CHARS - 1] + "…"
        out.append(paper)
    return out


LIT_PASSAGE_NOTE = ("Under each paper is the passage that was retrieved from it. Say about a paper only what "
                    "its passage says, and cite that paper's pmid. A paper marked title only gave no passage: "
                    "do not state what it found.")


def _lit_lines(lit_hits: list, lit_query: str | None = None, *, passages: bool = False) -> str:
    """The scout's hits, with the terms that were searched for (engine/litquery.py).
    `lit_query` "" = the question named no clinical term, so nothing was searched.
    `passages` (the scout's own prompts): each paper once, with the passage that
    was retrieved from it under its line and labelled with its pmid, at most
    LIT_PASSAGE_CHARS for one paper and LIT_SECTION_CHARS for all of them; a
    paper whose passage no longer fits keeps its line and says so. Without it
    (the other seats): one line per hit, pmid, year and title."""
    lines = []
    if lit_query:
        lines.append(f"Literature search terms (the clinical terms of the question): {lit_query}")
    lines.append("Literature hits you may cite (pmid:<n>):")
    if passages and lit_hits:
        lines.append(LIT_PASSAGE_NOTE)
        room = LIT_SECTION_CHARS
        for paper in lit_papers(lit_hits):
            lines.append(f"- pmid:{paper['pmid']} ({paper['year'] or 'year not recorded'}) {paper['title']}")
            if not paper["passage"]:
                lines.append("  (title only: no passage was retrieved)")
            elif len(paper["passage"]) > room:
                lines.append("  (passage not shown: prompt budget)")
            else:
                lines.append(f"  passage of pmid:{paper['pmid']}: {paper['passage']}")
                room -= len(paper["passage"])
        return "\n".join(lines)
    for hit in lit_hits:
        # a year of 0 is the literature client's "unknown", never a year to quote
        lines.append(f"- pmid:{hit.pmid} ({hit.year or 'year not recorded'}) {hit.title}")
    if not lit_hits:
        lines.append("- (no literature search ran: the question names no clinical term to search "
                     "for; cite records only)" if lit_query == "" else
                     "- (no hits returned; cite records only)")
    return "\n".join(lines)


def _lit_section(role: str, lit_hits: list, lit_query: str | None) -> list[str]:
    """The literature a seat is shown: the scout its passages, any other seat the
    list of papers (when there are any)."""
    if role == "literature":
        return [_lit_lines(lit_hits, lit_query, passages=True)]
    return [_lit_lines(lit_hits, lit_query)] if lit_hits else []


def _agent_prompt(role: str, question: str, records: list[RecordSummary],
                  lit_hits: list, blocks: dict | None = None, lit_query: str | None = None,
                  piece: tuple[str, int, int] | None = None, ask: str = "") -> str:
    """First-read prompt: question + records + content (+ papers for the scout).
    `piece` = (content of one reading piece, its number, how many there are)."""
    parts = [_seat_context(role, question, records, blocks, piece[0] if piece else None)]
    parts += _lit_section(role, lit_hits, lit_query) if role == "literature" else []
    parts.append(prompts.PIECE_BRIEF.format(n=piece[1], total=piece[2]) if piece else prompts.READ_BRIEF)
    parts.append(OUTPUT_CONTRACT + prompts.MEMO_CONTRACT + ("" if piece else ask))
    return "\n\n".join(parts)


def _merge_prompt(role: str, question: str, records: list[RecordSummary], pieces: list[dict], ask: str = "") -> str:
    parts = [build_context(question, records),
             prompts.MERGE_BRIEF.format(total=len(pieces)),
             "What you reported from each piece (piece, memo, claims, could_not_determine):",
             json.dumps(pieces, ensure_ascii=True), OUTPUT_CONTRACT + prompts.MEMO_CONTRACT + ask]
    return "\n\n".join(parts)


def _respond_prompt(role: str, question: str, records: list[RecordSummary],
                    lit_hits: list, blocks: dict | None, claims: list[dict],
                    lit_query: str | None = None, *, memos: list[dict] | None = None,
                    rows: list[dict] | None = None, issues: list[dict] | None = None,
                    advocate: dict | None = None, minds: list[dict] | None = None,
                    pass_n: int = 1, passes: int = 1, ask: str = "", to_answer: list[dict] | None = None,
                    only_answers: bool = False) -> str:
    """A seat's turn in a deliberation round. `to_answer` are the open questions
    other seats put to it; with `only_answers` the round is held for those alone."""
    parts = [_seat_context(role, question, records, blocks)]
    parts += _lit_section(role, lit_hits, lit_query) if role == "literature" else []
    parts += prompts.board(memos or [], claims, rows or [], issues or [], advocate, minds)
    if to_answer:
        parts += [prompts.ANSWER_BRIEF, prompts.questions_for(to_answer)]
    if only_answers:
        parts.append(f"This is deliberation round {pass_n}, held only for the questions above: answer them. You "
                     "may leave \"responses\", \"issues\" and \"changed_mind\" empty unless an answer changes "
                     "one of your own claims.")
    else:
        parts.append(f"This is deliberation round {pass_n} of at most {passes}. " + RESPOND_BRIEF)
    parts.append(OUTPUT_CONTRACT + prompts.RESPOND_CONTRACT + (prompts.ANSWER_CONTRACT if to_answer else "") + ask)
    return "\n\n".join(parts)


def _integrate_prompt(question: str, records: list[RecordSummary], lit_hits: list, blocks: dict | None,
                      claims: list[dict], lit_query: str | None, *, memos: list[dict], rows: list[dict],
                      issues: list[dict], advocate: dict | None, minds: list[dict], focus: list[str],
                      pass_n: int, final: bool, questions: list[dict] | None = None) -> str:
    parts = [_seat_context("integrator", question, records, blocks)]
    parts += _lit_section("integrator", lit_hits, lit_query)
    if focus:
        parts.append("What the planner said the team has to settle: " + "; ".join(focus))
    parts += prompts.board(memos, claims, rows, issues, advocate, minds)
    if questions:
        parts += ["Questions the seats put to each other (status; answer_claim = the claim that answered it; an "
                  "open one is answered by the seat it names in the next round):", prompts.questions_digest(questions)]
    if not rows:
        stage = ("There is no table yet: build the first one from the memos and claims. Every issue you name now "
                 "is open: the seats answer it in the next round, and you settle it after you have their answers.")
    elif final:
        stage = (f"This is the last update, after deliberation round {pass_n}. Bring the table up to date and "
                 "settle every issue: resolved (say by which evidence) or left_open (say why the records cannot "
                 "settle it).")
    else:
        stage = f"Update the table and the issues after deliberation round {pass_n}."
    parts.append(prompts.INTEGRATE_BRIEF + " " + stage)
    parts.append(OUTPUT_CONTRACT + prompts.INTEGRATE_CONTRACT)
    return "\n\n".join(parts)


def table_reply_readable(obj: dict, first: bool) -> bool:
    """Is the integrator's reply the table asked for? The first one must name at
    least one explanation under "differential"; an update must carry
    "differential" or "issues" as a list (empty when nothing changed)."""
    if not isinstance(obj, dict):
        return False
    rows = obj.get("differential")
    if first:
        return isinstance(rows, list) and any(isinstance(r, dict) and str(r.get("explanation") or "").strip()
                                              for r in rows)
    return isinstance(rows, list) or isinstance(obj.get("issues"), list)


def _sweep_prompt(question: str, records: list[RecordSummary], blocks: dict | None, unused: list[RecordSummary],
                  rows: list[dict]) -> str:
    """The integrator's read of the records no kept claim cites, against the table."""
    content = build_content(unused, blocks or {}, None, max_chars=PROMPT_CONTENT_CHARS)
    parts = [_seat_context("integrator", question, records, blocks, content)]
    if rows:
        parts += ["The table of possible explanations as it stands:", prompts.table_digest(rows)]
    parts.append(prompts.SWEEP_BRIEF)
    parts.append(OUTPUT_CONTRACT + prompts.MEMO_CONTRACT)
    return "\n\n".join(parts)


def unused_note(unused: list[dict] | None) -> str:
    """One line for the referee naming the records no kept claim cites ('' when there are none)."""
    if not unused:
        return ""
    names = "; ".join(f'record {u["id"]} "{u["title"][:120]}"' + ("" if u.get("content") else " (read by title only)")
                      for u in unused)
    return ("Records NO kept claim cites (no reviewer drew on them): " + names + ". Nothing below rests on them. "
            "Say in the answer whether that matters for the question, and name under gaps any of them that could "
            "have held something relevant.")


def tournament_note(result: dict | None) -> str:
    """What the referee is told of the pairwise comparison ('' when it did not run)."""
    if not result or result.get("status") != "done":
        return ""
    rows = "; ".join(f'{r["id"]} {tourney.words(r)}' for r in result["rows"])
    line = ("An independent comparison of the explanations (" + ("the same model" if result.get("same_model") else
            "a model other than the one that wrote the table") + " judged every pair twice, in both orders, on the "
            "claims the record check did not refute): " + rows + f". {result['order_dependent']} of "
            f"{result['pairs']} pairs changed with the order they were shown in and count as ties. "
            + tourney.CANNOT)
    if result.get("contested"):
        other = tourney.other_row(result)
        why = ("its top row is not the table's leading row" if result.get("agrees") is False else
               "its top two rows are within one win of each other")
        line += (f" The comparison does NOT single out one explanation ({why}): {result['top']} and {other}. Do "
                 "not present either as settled: give both, say what each rests on and what would decide "
                 "between them.")
    elif result.get("agrees"):
        line += " Its top row is the table's leading row."
    return line


def contested_question(rows: list[dict], first: str | None, second: str | None) -> str:
    """The question of the issue recorded when the comparison did not single
    out one explanation: "Which do the records support better: "…" or "…"?".

    A person reads it on the page and on the sheet, so each row is named in the
    words meant for the person (delib.plain_row), in quotation marks, never by
    its id: an id in a sentence ("D1 or D3?") is plumbing, and where the
    person's own records use the same letters and digits it cannot even be put
    in words afterwards. The referee is shown this issue too; it tells the two
    rows apart by the same names and by their ids in the comparison note of the
    same prompt (tournament_note) and in the table. Two rows that would read
    the same are named by their explanations. Each name is cut so that the
    question fits what an issue keeps (300 characters)."""
    by_id = {r["id"]: r for r in rows}

    def names(of) -> list[str]:
        out = []
        for rid in (first, second):
            name = " ".join(str(of(by_id[rid]) if rid in by_id else "").split()).rstrip(".").replace('"', "'")
            out.append(name if len(name) <= 120 else name[:119].rstrip() + "…")
        return out

    said = names(delib.plain_row)
    if said[0].lower() == said[1].lower():
        said = names(lambda r: r.get("explanation"))
    said = [name or "an explanation that is no longer in the table" for name in said]
    return f'Which do the records support better: "{said[0]}" or "{said[1]}"?'


def _advocate_prompt(question: str, records: list[RecordSummary], lit_hits: list, blocks: dict | None,
                     claims: list[dict], lit_query: str | None, *, memos: list[dict], rows: list[dict],
                     issues: list[dict]) -> str:
    parts = [_seat_context("advocate", question, records, blocks)]
    parts += _lit_section("advocate", lit_hits, lit_query)
    parts += prompts.board(memos, claims, rows, issues)
    parts.append(prompts.ADVOCATE_BRIEF)
    parts.append(OUTPUT_CONTRACT + prompts.ADVOCATE_CONTRACT)
    return "\n\n".join(parts)


def _cited_records(claim: dict) -> set[str]:
    return {c[len("record:"):] for c in claim.get("cites", []) if c.startswith("record:")}


def check_batches(order: list[int], claims: list[dict], blocks: dict | None) -> tuple[list[list[int]], list[int]]:
    """The claims of the record check, in calls of at most CHECK_BATCH that each
    carry the content of every record their claims cite. -> (batches, too_long):
    `too_long` are the claims whose own records together are longer than one
    check call carries (PROMPT_CONTENT_CHARS); they are not checked at all, so
    that no verdict is given on a record the call did not hold. The bug hunt of
    24 November: two long documents cited in one batch, the call held the first
    one only and the claim about the second was checked "against the record
    content above", which did not hold it. While all the content is short
    (CHECK_WHOLE_CHARS) every call carries all of it, as before."""
    blocks = blocks or {}
    whole = sum(len(b) for b in blocks.values()) <= CHECK_WHOLE_CHARS

    def need(cited: set[str]) -> int:  # what build_content uses for these records
        return len(CONTENT_HEAD) + sum(len(blocks[rid]) + 1 for rid in cited if rid in blocks)

    batches: list[list[int]] = []
    too_long: list[int] = []
    current: list[int] = []
    cited: set[str] = set()
    for i in order:
        mine = _cited_records(claims[i])
        if not whole and need(mine) > PROMPT_CONTENT_CHARS:
            too_long.append(i)
            continue
        if current and (len(current) >= CHECK_BATCH or (not whole and need(cited | mine) > PROMPT_CONTENT_CHARS)):
            batches.append(sorted(current))
            current, cited = [], set()
        current.append(i)
        cited |= mine
    if current:
        batches.append(sorted(current))
    return batches, too_long


def _check_prompt(question: str, records: list[RecordSummary], lit_hits: list, blocks: dict | None,
                  claims: list[dict], lit_query: str | None = None, *, only: list[int]) -> str:
    """The check of the claims `only` against the record text. The call is given
    every record's content while it is short enough to be read closely
    (CHECK_WHOLE_CHARS); past that, the content of the records its claims cite."""
    whole = sum(len(b) for b in (blocks or {}).values())
    if whole <= CHECK_WHOLE_CHARS:
        parts = [_seat_context("skeptic", question, records, blocks)]
    else:
        cited = {rid for i in only for rid in _cited_records(claims[i])}
        content = build_content([r for r in records if r.id in cited], blocks or {}, None,
                                max_chars=PROMPT_CONTENT_CHARS)
        parts = [_seat_context("skeptic", question, records, blocks, content)]
    if lit_hits:  # a claim that cites a paper is checked against the passage retrieved from it
        parts.append(_lit_lines(lit_hits, lit_query, passages=True))
    parts.append("Claims to check (index i, seat, round, stance, text, cites, quote):")
    parts.append(claims_digest(claims, only))
    parts.append(prompts.CHECK_BRIEF)
    parts.append(prompts.CHECK_CONTRACT)
    return "\n\n".join(parts)


def _critic_prompt(role: str, question: str, records: list[RecordSummary],
                   lit_hits: list, blocks: dict | None, claims: list[dict],
                   lit_query: str | None = None, *, only: list[int] | None = None,
                   rows: list[dict] | None = None, issues: list[dict] | None = None) -> str:
    """The skeptic's dissent over the whole checked board, or the grader's
    grading of the claims `only`. Both read every record."""
    parts = [_seat_context(role, question, records, blocks)]
    if lit_hits:
        parts.append(_lit_lines(lit_hits, lit_query))
    if role == "grader":
        parts.append("Claims to grade (index i, seat, round, stance, text, cites, quote_check, check):")
        parts.append(claims_digest(claims, only))
        parts.append(prompts.GRADE_BRIEF)
        parts.append(GRADER_CONTRACT)
    else:
        parts.append("Every kept claim so far (index i, seat, round, stance, text, cites, quote_check, check):")
        parts.append(claims_digest(claims, only))
        if only is None and prompts.digest_note(claims):
            parts.append(prompts.digest_note(claims))
        if rows:
            parts += ["The table of possible explanations as it stands:", prompts.table_digest(rows)]
        if issues:
            parts += ["Issues and how each was settled:", prompts.issues_digest(issues)]
        parts.append(prompts.DISSENT_BRIEF)
        parts.append(OUTPUT_CONTRACT + ABOUT_CONTRACT)
    return "\n\n".join(parts)


def _follow_up_prompt(role: str, question: str, follow_up: str,
                      records: list[RecordSummary], lit_hits: list, blocks: dict | None,
                      lit_query: str | None = None) -> str:
    parts = [_seat_context(role, question, records, blocks)]
    parts += _lit_section(role, lit_hits, lit_query) if role == "literature" else []
    parts.append(f"The referee asks you one follow-up question: {follow_up}")
    parts.append("Answer it with cited claims only.")
    parts.append(OUTPUT_CONTRACT)
    return "\n\n".join(parts)


def _referee_prompt(question: str, records: list[RecordSummary], claims_json: str,
                    sits_out: list[dict] | None = None, seated_readers: list[str] | None = None,
                    content_stats: dict | None = None, plan_gaps: list[str] | None = None,
                    failed_seats: list[dict] | None = None, *, rows: list[dict] | None = None,
                    issues: list[dict] | None = None, memos: list[dict] | None = None,
                    advocate: dict | None = None, minds: list[dict] | None = None,
                    drafts: list[dict] | None = None, agreement: dict | None = None,
                    questions: list[dict] | None = None, unused: list[dict] | None = None,
                    tournament: dict | None = None) -> str:
    """The referee's prompt for one independent write-up; with `drafts`, the
    prompt for the final answer written from them."""
    lines = [build_context(question, records), ""]
    if plan_gaps:
        lines.append("Gaps the planner noted before the run: " + "; ".join(plan_gaps))
    if content_stats:
        lines.append(f"Record content read by the seats: {content_stats.get('with_content', 0)} of "
                     f"{content_stats.get('records', 0)} records had decrypted content.")
        note = title_only_note(records, content_stats.get("title_only"))
        if note:
            lines.append(note + " No claim below rests on what is inside them: say so plainly in "
                         "the synthesis and name these records under gaps.")
        known = exists_note(records, content_stats.get("exists_only"))
        if known:
            lines.append(known + " Say so in the synthesis by the title of each, and name the reading of it under gaps.")
        accepted = reviewed_read_note(records, content_stats.get("reviewed_reads"))
        if accepted:
            lines.append(accepted + REVIEWED_READ_REFEREE)
        part = read_in_part_note(records, content_stats.get("cut"))
        if part:
            lines.append(part + " Say in the synthesis, in plain words, that this record was too long to read "
                         "to its end, and name it under gaps.")
    if sits_out:
        lines.append("Seats that sat out (no seat for this run): "
                     + "; ".join(f"{s.get('role')}: {s.get('reason')}" for s in sits_out))
    if failed_seats:
        # A seat with no usable reply has no section anywhere below: it is named here, once, with a
        # fixed reason (never an error's own text), and nothing is written on its behalf.
        lines.append("Seats that DID NOT REPORT (seated, but gave no usable reply; their reading is missing "
                     "from the claims below; say so plainly, name it under gaps, and never supply what such a "
                     "seat might have said): "
                     + "; ".join(f"{s.get('role')}: {s.get('reason')}" for s in failed_seats))
    for note in (unused_note(unused), tournament_note(tournament)):
        if note:
            lines.append(note)
    if seated_readers and not drafts:
        lines.append("Seated readers you may ask one follow-up question: " + ", ".join(seated_readers))
    if memos:
        lines += ["", "What each reader could not determine:",
                  json.dumps([{"seat": m.get("role"), "could_not_determine": m.get("could_not_determine")}
                              for m in memos if m.get("could_not_determine")], ensure_ascii=True)]
    if rows:
        lines += ["", "The table of possible explanations after deliberation (choose \"leading\" by row id):",
                  prompts.table_digest(rows)]
    if issues:
        lines += ["", "Issues and how each was settled (left_open = the review could not settle it):",
                  prompts.issues_digest(issues)]
    if questions:
        lines += ["", "Questions the reviewers put to each other and what became of each (answered; cannot_tell = "
                      "the seat's records cannot tell; left_open = it was never answered: if it matters, put it "
                      "under questions for the clinician):", prompts.questions_digest(questions)]
    if advocate and advocate.get("case"):
        lines += ["", "The devil's advocate's case for the strongest alternative:",
                  json.dumps({k: advocate.get(k) for k in ("alternative", "case", "unexplained", "decider", "verdict")},
                             ensure_ascii=True)]
    if minds:
        lines += ["", "Reviewers who changed their mind during deliberation:", json.dumps(minds[-40:], ensure_ascii=True)]
    lines += ["", "Kept claims from the reviewer agents (already citation-checked; `quote_check` = whether the "
              "seat's quoted words were found in the cited record; `check` = the skeptic's verdict against the "
              "record text; `grade` is the evidence grader's view where present; `red_flag` = raised as urgent):",
              claims_json, ""]
    if drafts:
        lines += [prompts.FINAL_BRIEF.format(n=len(drafts)), ""]
        if agreement:
            for point, label in (("leading", "the leading explanation"), ("urgency", "how soon to be seen")):
                got = agreement.get(point) or {}
                said = "; ".join(f"{v.get('count')} said: {v.get('words')}" for v in got.get("values", []))
                lines.append(f"On {label} the write-ups {'AGREE' if got.get('agreed') else 'DO NOT all agree'} ({said}).")
            timing = agreement.get("timing") or {}
            if timing.get("urgency"):
                line = (f"How soon to be seen, as settled for this answer: {delib.URGENCY_PLAIN[timing['urgency']]} "
                        f"(\"urgency\": \"{timing['urgency']}\")")
                raised = timing.get("raised")
                if raised:
                    line += (". A warning sign that the record check found has not been ruled out ("
                             + str(raised.get("explanation") or "").rstrip(".") + "), which makes this earlier "
                             "than the write-ups gave")
                elif timing.get("how") in delib.SETTLED_WORDS:
                    line += ": " + delib.SETTLED_WORDS[timing["how"]]
                lines.append(line + ".")
        lines += ["The independent write-ups:",
                  json.dumps([{k: d.get(k) for k in ("n", "synthesis", "leading", "urgency", "seek_care", "points",
                                                     "questions", "gaps")} for d in drafts], ensure_ascii=True),
                  "", REFEREE_CONTRACT + prompts.FINAL_CONTRACT]
    else:
        lines.append(REFEREE_CONTRACT)
    return "\n".join(lines)


_STATES_A_DIFFERENCE = re.compile(r"\b(?:differ\w*|disagree\w*|did not (?:all )?agree|do not (?:all )?agree|"
                                  r"not all agree\w*)\b", re.I)


def medicine_names(records: list[RecordSummary]) -> tuple[str, ...]:
    """Names of the medicines among the run's records, from their titles
    ("Started Metformin 500 mg"): what the answer must give no instruction about."""
    names = []
    for r in records:
        if r.card != "meds":
            continue
        words = []
        for word in str(r.title).split()[1:]:
            if any(ch.isdigit() for ch in word):
                break
            words.append(word.strip(",.;:()"))
        name = " ".join(w for w in words if w)
        if len(name) > 2:
            names.append(name)
    return tuple(dict.fromkeys(names))


# Words in the name of a medicine on the card that are not the medicine: its form, its strength, when it
# is taken, what it is for. "Blood pressure tablets" must not make "take your blood pressure" an
# instruction about a medicine.
_NOT_THE_MEDICINE = frozenset(
    "tablet tablets capsule capsules pill pills dose doses cream ointment drops spray patch patches solution liquid "
    "syrup powder chewable injection oral daily nightly weekly monthly morning evening night bedtime once twice extra "
    "strength strong high full half mini baby adult children extended release delayed sustained modified slow long "
    "acting with plus over counter when needed required blood pressure heart water pain relief sleep sleeping cough "
    "cold allergy stomach acid sugar bone joint skin nasal thyroid kidney liver lung chest bladder bowel nerve muscle "
    "diabetes cholesterol anxiety depression migraine asthma arthritis gout hormone replacement therapy treatment "
    "fish milk food test tests generic brand name".split())


def name_words(names) -> tuple[str, ...]:
    """Each name, and after a name of several words each of its words of four
    letters or more: an answer names "Sertraline HCl" or "Zoloft (sertraline)"
    by one word (the review of the first fix: the name counted only whole)."""
    out = []
    for name in names:
        out.append(name)
        words = str(name).split()
        if len(words) > 1:
            out.extend(w.lower() for w in words if len(w) >= 4 and w.isalpha() and w.lower() not in _NOT_THE_MEDICINE)
    return tuple(dict.fromkeys(out))


def person_medicines(user_id: str) -> tuple[str, ...]:
    """The names of every medicine on the person's Medications card, picked for
    this review or not, from its timeline entries ("Started Metformin 500 mg",
    "Added …", "Stopped …"; core API, as the record picker reads them): the
    answer gives no instruction about any of them (bug hunt 2026-11-24: a
    medicine named only in a visit note was not known to the rule)."""
    from balm.core import timeline as timeline_mod

    events = timeline_mod.list(user_id, cards=["meds"], limit=-1)
    return medicine_names([RecordSummary(id=str(e.get("id")), card="meds", kind=str(e.get("kind") or ""),
                                         title=str(e.get("title") or ""), occurred_at="", ref_type="", ref_id="")
                           for e in events])


class SwarmRunner:
    """Pure engine: no store writes, no routes. `on_agent_done` lets the job
    push live snapshots; ai/lit are balm.core.ai clients (or fakes); `limits`
    are the run's caps and parallelism (limits.from_settings; defaults without)."""

    def __init__(self, *, ai, lit, sources: list[SwarmSource] | None = None,
                 is_allowed: Callable[[str, str], bool] | None = None,
                 engines: dict | None = None,
                 content: ContentSource | None = None,
                 limits: limits_mod.Limits | None = None,
                 medicines: Callable[[str], tuple[str, ...]] | None = None,
                 tz: str | None = None):
        self.ai = ai
        self.lit = lit
        # the person's time zone when they asked (the create request's): a record stored with a moment is
        # dated by their own day in every prompt, in the answer and on the page (sources.person_day)
        self.tz = tz
        # user id -> the names of all of the person's medicines (person_medicines), for the rule that
        # the answer gives no instruction about one; None: the run's own records and the vocabulary only
        self.medicines = medicines
        self.verify_inputs = None
        self.sources = sources if sources is not None else [TimelineSource()]
        self.is_allowed = is_allowed or (lambda _uid, _scope: True)
        # engine -> serving? Unknown engines are NOT serving (fail closed).
        self.engines = {str(k): bool(v) for k, v in (engines or {}).items()}
        # E14: record content for the seats. None = no content source at all (titles
        # only, nothing reported unreadable); with a source, a run in which no record
        # yields content fails (ContentUnreadable).
        self.content = content
        self.limits = limits or limits_mod.Limits()

    # ---------------------------------------------------------------- run
    def run(self, user_id: str, run_id: str, question: str,
            record_ids: list[str], progress: Callable[[int, str], None] | None = None,
            on_agent_done: Callable[[dict], None] | None = None) -> dict:
        return _Run(self, user_id, run_id, question, record_ids, progress, on_agent_done).go()

    # ------------------------------------------------------------ helpers
    def _collect(self, user_id: str, record_ids: list[str]) -> list[RecordSummary]:
        seen: dict[str, RecordSummary] = {}
        for source in self.sources:
            for rec in source.fetch(user_id, record_ids):
                if dataclasses.is_dataclass(rec) and one_count(rec.title) != rec.title:
                    rec = dataclasses.replace(rec, title=one_count(rec.title))   # "1 frames": a title another card built
                if dataclasses.is_dataclass(rec) and person_day(rec.occurred_at, self.tz) != rec.occurred_at:
                    rec = dataclasses.replace(rec, occurred_at=person_day(rec.occurred_at, self.tz))
                seen.setdefault(rec.id, rec)
        # preserve the caller's ordering; unknown ids are absent (guard: they
        # were rejected at route level; a race here just drops them)
        return [seen[str(rid)] for rid in record_ids if str(rid) in seen]

    def _content_blocks(self, records: list[RecordSummary]) -> ContentBlocks:
        """The records' content, and for each record without any the reason
        (sources.NO_CONTENT_REASONS). Without a content source (`content=None`:
        the engine on its own, as unit tests build it) nothing is read and
        nothing is reported as unreadable; run_job always supplies a source."""
        if self.content is None:
            return ContentBlocks()
        reasons: dict = {}
        try:
            read = getattr(self.content, "read", None)
            if callable(read):
                blocks, reasons = read(records)
            else:
                blocks = self.content.blocks(records)
        except Exception as exc:  # noqa: BLE001 — logged; every record is then title-only
            log_content_failure("content-source", exc)
            blocks, reasons = {}, {r.id: LANE_ERROR for r in records}
        blocks = {str(k): str(v) for k, v in (blocks or {}).items() if v}
        reasons = {str(k): v for k, v in (reasons or {}).items()}
        title_only = [{"id": r.id,
                       "reason": reasons[r.id] if reasons.get(r.id) in NO_CONTENT_REASONS else NO_MATCH}
                      for r in records if r.id not in blocks]
        cut = []
        said = getattr(self.content, "cut", None)  # optional, like read(): record id -> {read, of}
        if isinstance(said, dict):
            for r in records:
                row = said.get(r.id)
                if r.id in blocks and isinstance(row, dict):
                    try:
                        cut.append({"id": r.id, "read": int(row.get("read") or 0), "of": int(row.get("of") or 0)})
                    except (TypeError, ValueError):
                        continue
        said = getattr(self.content, "exists", None)  # optional: record id -> why its block only says it exists
        exists = [{"id": r.id, "reason": str(said[r.id])} for r in records
                  if isinstance(said, dict) and r.id in said and r.id in blocks]
        said = getattr(self.content, "reviewed_reads", None)  # optional: record id -> the reviewed AI read in its block
        reviewed = [dict(said[r.id], id=r.id) for r in records
                    if isinstance(said, dict) and isinstance(said.get(r.id), dict) and r.id in blocks]
        return ContentBlocks(blocks, title_only, cut, exists, reviewed)

    def _plan(self, user_id: str, question: str, profile, eligible: list[dict],
              sits_out: list[dict], content_stats: dict | None = None) -> dict:
        """E16: one reason-model call to choose the team, the number of
        deliberation rounds (within limits.max_rounds) and what the team has to
        settle; rules on any failure."""
        ceiling = self.limits.max_rounds

        def rules(error: str) -> dict:
            out = planner_mod.rules_plan(eligible, error=error)
            out["rounds"] = planner_mod.clamp_rounds(None, ceiling)
            return out

        try:
            result = self.ai.chat(
                [{"role": "system", "content": UNTRUSTED + prompts.PLANNER_SYSTEM},
                 {"role": "user", "content": planner_mod.plan_prompt(question, profile, eligible, sits_out,
                                                                     ceiling, content_stats)}],
                role="reason", json_mode=True, purpose="swarm.plan", user_id=user_id)
        except Exception as e:  # noqa: BLE001 — the rules' full team runs instead
            return rules(f"planner_unavailable:{type(e).__name__[:40]}")
        parsed = planner_mod.parse_plan(result.text, eligible)
        tokens = max(0, result.tokens_in) + max(0, result.tokens_out)
        if not parsed["ok"]:
            out = rules(parsed["error"])
            out.update(model=result.model, tokens=tokens)
            return out
        return {"source": "planner", "ok": True, "seats": parsed["seats"], "gaps": parsed["gaps"],
                "note": parsed["note"], "error": None, "model": result.model, "tokens": tokens,
                "rounds": planner_mod.clamp_rounds(parsed["rounds"], ceiling),
                "rounds_asked": parsed["rounds"], "focus": parsed["focus"],
                # EVENTS: what this AIResult attested, for the run's chronicle
                # only; _Run.go takes it out before the plan is ever exposed
                "_attest": {"model": result.model, "model_id": getattr(result, "model_id", None),
                            "fallback_from": getattr(result, "fallback_from", None)}}

    def _literature(self, user_id: str, query: str) -> list:
        """Search the literature for `query` — the question's clinical terms
        (engine/litquery.py), never the question itself. An empty query is not
        searched: the scout then has no hits and cites records only."""
        # The scout is seated only when the literature scope is allowed
        # (roster rules); re-check here so a revocation mid-run still wins.
        if not self.is_allowed(user_id, "literature"):
            raise SwarmRunError("consent_revoked")
        if not query:
            return []
        hits = self.lit.search(query, k=8, purpose="swarm.agent.literature",
                               user_id=user_id)
        return list(hits)

    def _referee(self, user_id: str, messages: list[dict], reader_roles: list[str], row_ids: set[str],
                 count: Callable[[int, int], None], *, purpose: str,
                 check: Callable[[], None] | None = None, attest=None) -> dict:
        """One write-up by the referee: {synthesis, points, questions, gaps,
        leading, urgency, seek_care, differences, model, tokens_in, tokens_out,
        _follow_up?}. `count(tokens_in, tokens_out)` books every call that
        reached the model. Raises RefereeFailed with a stable code."""
        attempt = 0
        while True:  # like a seat: a cut-off or timed-out reply is retried once (E17)
            attempt += 1
            try:
                result = self.ai.chat(messages, role="reason", json_mode=True, purpose=purpose, user_id=user_id)
                break
            except RETRYABLE as e:
                count(getattr(e, "tokens_in", 0), getattr(e, "tokens_out", 0))
                if attempt >= SEAT_ATTEMPTS:
                    raise RefereeFailed("referee_timeout" if isinstance(e, ai_mod.AITimeout)
                                        else "referee_truncated") from e
                if check is not None:
                    check()
            except SwarmRunError:
                raise
            except Exception as e:  # noqa: BLE001
                raise RefereeFailed("referee_unavailable") from e
        if attest is not None:
            attest(REFEREE_ROLE, result.model, getattr(result, 'model_id', None), getattr(result, 'fallback_from', None))
        count(result.tokens_in, result.tokens_out)
        try:
            obj = json.loads(result.text)
        except (TypeError, ValueError):
            raise RefereeFailed("referee_invalid_output") from None
        synthesis = obj.get("synthesis") if isinstance(obj, dict) else None
        if not isinstance(synthesis, str):
            raise RefereeFailed("referee_invalid_output")
        synthesis = synthesis.strip()
        if not synthesis:
            raise RefereeFailed("referee_empty_output")

        def strs(key: str, cap: int) -> list[str]:
            # a list only, as deliberation._strs reads one: a string was read letter by letter and a
            # number failed the write-up (bug hunt 2026-11-24)
            value = obj.get(key)
            return [str(p)[:400] for p in (value if isinstance(value, list) else [])
                    if isinstance(p, (str, int, float)) and str(p).strip()][:cap]

        out = {"synthesis": synthesis, "points": strs("points", 12),
               "questions": strs("open_questions", 12), "gaps": strs("gaps", 8),
               "model": result.model, "tokens_in": result.tokens_in, "tokens_out": result.tokens_out,
               **delib.read_fixed_points(obj, row_ids)}
        differences = []
        for item in (obj.get("differences") if isinstance(obj.get("differences"), list) else [])[:8]:
            if isinstance(item, dict) and str(item.get("topic", "")).strip():
                said = item.get("versions") if isinstance(item.get("versions"), list) else []
                versions = [" ".join(str(v).split())[:400] for v in said
                            if isinstance(v, (str, int, float)) and str(v).strip()][:5]
                differences.append({"topic": " ".join(str(item["topic"]).split())[:120], "versions": versions})
        out["differences"] = differences
        fu = obj.get("follow_up")
        if isinstance(fu, dict):
            seat = str(fu.get("seat", "")).strip()
            q = " ".join(str(fu.get("question", "")).split())
            if seat in reader_roles and 8 <= len(q) <= MAX_FOLLOW_UP_CHARS:
                out["_follow_up"] = {"seat": seat, "question": q}
        return out

    def _snapshot(self, run_id: str, question: str, records, roster, sits_out,
                  kept, dropped, lit_hits, content_stats=None, rounds=None,
                  synthesis=None, plan=None, lit_query: str | None = None, extra: dict | None = None) -> dict:
        """Partial payload for live roster polling (claims not grouped yet)."""
        plan = dict(plan or {})
        plan.pop("ok", None)
        out = {
            "question": question,
            "records": [r.as_dict() for r in records],
            "roster": [dict(r) for r in roster],
            # E17: how many seats sat, and how many of them could not answer
            "seats_seated": len(roster),
            "seats_failed": sum(1 for r in roster if r.get("stage") == "failed"),
            "sits_out": [dict(s) for s in sits_out],
            "plan": plan,
            "content": dict(content_stats or {}),
            "rounds": [dict(r, steps=[dict(s) for s in r.get("steps", [])]) for r in (rounds or [])],
            "claims": [c.as_dict() for c in kept],
            "groups": [],
            "dropped": dict(dropped),
            # the terms the scout searched for; None = no search was attempted,
            # "" = the question named no clinical term, so nothing was searched
            "lit_query": lit_query,
            "lit_hits": [{"pmid": h.pmid, "title": h.title, "year": h.year}
                         for h in lit_hits],
            "synthesis": synthesis,
        }
        out.update(extra or {})
        return out


class _Run:
    """One run's state and its phases. Model calls of a round are made on the
    pool's threads (limits.run_tasks); everything else — parsing, the citation
    guard, the table, snapshots — happens on the calling thread, in seat order,
    so the result does not depend on which call came back first."""

    def __init__(self, runner: SwarmRunner, user_id: str, run_id: str, question: str,
                 record_ids: list[str], progress, on_agent_done):
        self.r = runner
        self.ai = runner.ai
        self.limits = runner.limits
        self.user_id, self.run_id, self.question, self.record_ids = user_id, run_id, question, record_ids
        self.progress, self.on_agent_done = progress, on_agent_done
        self.lock = threading.Lock()
        self.t0 = time.monotonic()
        self.records: list[RecordSummary] = []
        self.blocks = ContentBlocks()
        self.content_stats: dict = {}
        self.plan: dict = {}
        self.sits_out: list[dict] = []
        self.roster: list[dict] = []
        self.by_role: dict[str, dict] = {}
        self.rounds = [{"id": pid, "label": label, "status": "waiting", "calls": 0, "tokens": 0,
                        "reason": None, "steps": []} for pid, label in PHASES]
        self.phase = {r["id"]: r for r in self.rounds}
        self.step: dict | None = None
        self.kept: list[claims_mod.Claim] = []
        self.dropped = {"uncited": 0, "foreign": 0, "foreign_cites": 0}
        self.lit_hits: list = []
        # What the scout searched the literature for: None until it takes its turn,
        # "" when the question named no clinical term (then nothing is searched).
        self.lit_query: str | None = None
        self.allowed_pmids: set[str] = set()
        self.tokens: dict[str, list[str]] = {}
        self.memos: list[dict] = []
        self.rows: list[dict] = []
        self.table_changes: list[dict] = []
        self.issues: list[dict] = []
        self.advocate: dict | None = None
        self.minds: list[dict] = []
        self.passes: list[dict] = []
        self.table_note = ""
        self.spent = 0
        self.calls = 0
        self.tries: dict[str, int] = {}
        self.flight: dict[str, dict] = {}
        self.pct = _COLLECT_PCT
        self.turns: dict[str, int] = {}   # role -> turns it completed
        self.questions: list[dict] = []           # the ledger of questions between seats (deliberation.ask_questions)
        self.questions_dropped: dict[str, int] = {}
        self.unused: list[dict] | None = None     # records no kept claim cites; None until the checks are done
        self.sweep: dict | None = None            # the integrator's read of those records, when there was one
        self.tournament: dict | None = None       # the pairwise comparison of the explanations (tournament.py)
        self.reading: dict | None = None          # fingerprints of the record text the seats were given
        self.judge = {"role": JUDGE_ROLE, "model": None, "tokens_in": 0, "tokens_out": 0, "calls": 0, "retries": 0}
        # EVENTS: the run's own event history and model provenance; frozen into
        # every encrypted snapshot (partial and final) as payload["chronicle"]
        self.chronicle = chronicle_mod.Chronicle()
        self.integrator_lost = False      # the integrator lost a turn: it is not asked again

    # ------------------------------------------------------------ plumbing
    def check(self) -> None:
        """The three consents still stand. A database too busy to answer is
        asked again (twice, after a pause); the answer is never assumed."""
        for attempt in (1, 2, 3):
            try:
                allowed = all(self.r.is_allowed(self.user_id, s) for s in ("store", "swarm", "ai_processing"))
                break
            except sqlite3.OperationalError:
                if attempt == 3:
                    raise
                time.sleep(0.4 * attempt)
        if not allowed:
            raise SwarmRunError("consent_revoked")

    def prog(self, pct: int, stage: str) -> None:
        self.pct = max(self.pct, int(pct))
        if self.progress is not None:
            self.progress(self.pct, stage)

    def extra(self) -> dict:
        """What the deliberating swarm adds to the payload (E26)."""
        return {
            "memos": [dict(m) for m in self.memos],
            "differential": {"rows": [dict(r) for r in self.rows], "changes": [dict(c) for c in self.table_changes],
                             "note": self.table_note},
            "issues": [dict(i, positions=[dict(p) for p in i["positions"]]) for i in self.issues],
            "advocate": dict(self.advocate) if self.advocate else None,
            "minds": [dict(m) for m in self.minds],
            "deliberation": {"planned": int(self.plan.get("rounds") or 0), "ran": len(self.passes),
                             "passes": [dict(p) for p in self.passes]},
            "progress": {"seconds": round(time.monotonic() - self.t0, 1), "calls": self.calls,
                         "tokens": self.spent, "token_cap": self.limits.run_tokens,
                         "in_flight": len(self.flight),
                         "now": [dict(v) for v in self.flight.values()]},
            "limits": {"run_tokens": self.limits.run_tokens, "max_rounds": self.limits.max_rounds,
                       "referee_runs": self.limits.referee_runs, "parallel_chat": self.limits.parallel_chat,
                       "parallel_reason": self.limits.parallel_reason,
                       "tournament_rows": self.limits.tournament_rows},
            # questions one seat put to another, and what became of each; `dropped` counts by reason
            # the ones that were not put to anyone (an unknown seat is never rerouted)
            "seat_questions": {"asked": [dict(q) for q in self.questions], "dropped": dict(self.questions_dropped)},
            "unused_records": [dict(u) for u in self.unused] if self.unused is not None else None,
            "sweep": dict(self.sweep) if self.sweep else None,
            "tournament": json.loads(json.dumps(self.tournament)) if self.tournament else None,
            "reading": json.loads(json.dumps(self.reading)) if self.reading else None,
        }

    def fingerprints(self) -> dict | None:
        """SHA-256, computed here, of the exact record text each seat is given:
        one fingerprint per distinct set of records, with the seats that read
        it. Two runs with the same fingerprint read the same text; a seat with
        its own fingerprint read a subset (a lane reader reads its own lane)."""
        if not self.blocks:
            return None
        subsets: dict[tuple, dict] = {}
        for entry in self.roster:
            cards = SEAT_CARDS.get(entry["role"]) or None
            ids = tuple(r.id for r in self.records if r.id in self.blocks and (cards is None or r.card in cards))
            if ids not in subsets:
                text = "\n".join(self.blocks[i] for i in ids)
                subsets[ids] = {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "records": len(ids),
                                "chars": len(text), "seats": []}
            subsets[ids]["seats"].append(entry["role"])
        out = sorted(subsets.values(), key=lambda x: (-x["records"], -x["chars"], x["sha256"]))
        return {"algorithm": "sha256", "subsets": out, "same_for_all": len(out) == 1}

    def unused_records(self) -> list[dict]:
        """The records no kept claim cites, in the order they were chosen."""
        cited = {c[len("record:"):] for claim in self.kept for c in claim.cites if c.startswith("record:")}
        known = {row["id"] for row in self.blocks.exists}  # an entry that only exists holds nothing to draw on
        return [{"id": r.id, "title": " ".join(str(r.title).split())[:160], "card": r.card,
                 "content": r.id in self.blocks and r.id not in known} for r in self.records if r.id not in cited]

    def snapshot(self, synthesis=None) -> dict:
        payload = self.r._snapshot(self.run_id, self.question, self.records, self.roster, self.sits_out,
                                   self.kept, self.dropped, self.lit_hits, self.content_stats, self.rounds,
                                   synthesis, self.plan, self.lit_query, self.extra())
        # EVENTS: the real event history travels with the payload it belongs to;
        # it is a frozen copy, so later changes never rewrite an earlier frame
        payload["chronicle"] = self.chronicle.as_dict()
        return payload

    def frame(self, phase: str, kind: str, *, label: str = "", seat: str = "",
              detail: str = "", claim_ids=()) -> None:
        """One immutable checkpoint carrying the public seat/issue tables as
        they are NOW (replay without hindsight); plain statuses only."""
        self.chronicle.record(phase, kind, label=label, seat=seat, detail=detail,
                              claim_ids=claim_ids,
                              seats=chronicle_mod.Chronicle.seats_state(self.roster),
                              issues=chronicle_mod.Chronicle.issues_state(self.issues))

    def emit(self, stage: str, pct: int | None = None) -> None:
        self.prog(pct if pct is not None else self.pct, stage)
        if self.on_agent_done is not None:
            self.on_agent_done(self.snapshot())

    def spend(self, phase_id: str, tokens_in: int, tokens_out: int, entry: dict | None = None) -> None:
        """Count one model call that reached the model, whatever became of it."""
        used = max(0, tokens_in) + max(0, tokens_out)
        with self.lock:
            self.spent += used
            self.calls += 1
            for target in (self.phase[phase_id], self.step):
                if target is not None:
                    target["calls"] += 1
                    target["tokens"] += used
            if entry is not None:
                entry["tokens_in"] += max(0, tokens_in)
                entry["tokens_out"] += max(0, tokens_out)
                entry["calls"] += 1
            over = self.spent > self.limits.run_tokens
        if over:
            raise ResourceBudget("resource_budget")

    def call(self, entry: dict, phase_id: str, messages: list[dict], *, purpose: str,
             model_role: str, key: str):
        """One model call for a seat: budget, tokens, phase bookkeeping. A reply
        that was cut off or timed out is retried once (E17); the second such
        failure propagates to the seat's own handler. Runs on a pool thread."""
        # EVENTS: a call-time consent check at the model dispatch itself, as
        # defence in depth beside the seat-level checks (budgets untouched)
        self.check()
        attempt = 0
        while True:
            attempt += 1
            with self.lock:
                self.tries[key] = attempt
            try:
                result = self.ai.chat(messages, role=model_role, json_mode=True, purpose=purpose,
                                      user_id=self.user_id)
                break
            except RETRYABLE as e:
                self.spend(phase_id, getattr(e, "tokens_in", 0), getattr(e, "tokens_out", 0), entry)
                if attempt >= SEAT_ATTEMPTS:
                    raise
                with self.lock:
                    entry["retries"] += 1
                self.check()  # a revocation between the two attempts wins
        self.spend(phase_id, result.tokens_in, result.tokens_out, entry)
        with self.lock:
            entry["model"] = result.model
        # EVENTS: the model that actually answered, and the deployment it
        # actually ran on, only as this very AIResult attests them — nothing assumed
        self.chronicle.model_call(entry.get("role") if isinstance(entry, dict) else None,
                                  result.model, getattr(result, "model_id", None),
                                  getattr(result, "fallback_from", None))
        return result

    def seat_task(self, key: str, role: str, phase_id: str, doing: str, system: str, user: str,
                  purpose: str, backend: str | None = None) -> dict:
        """One call of a seat, on its persona's model unless `backend` says otherwise."""
        entry = self.by_role[role]
        backend = backend or personas_mod.model_for(role)

        def once():
            self.check()
            return self.call(entry, phase_id, [{"role": "system", "content": system},
                                               {"role": "user", "content": user}],
                             purpose=purpose, model_role=backend, key=key)

        def fn():
            try:
                return once()
            except (SwarmRunError, ai_mod.AIUnavailable):
                raise
            except Exception as exc:  # noqa: BLE001
                # Not a model error and not the run's own: something around the call (in the evaluation
                # of 2026-11-10 two seats of one review were lost this way, with nothing to say why).
                # It is logged by class and place, never by its text, and the call is made once more.
                log_content_failure(f"seat:{role}", exc)
                return once()

        return {"key": key, "role": role, "entry": entry, "doing": doing, "backend": backend, "fn": fn}

    def batch(self, phase_id: str, tasks: list[dict], stage: str, span: tuple[int, int] | None = None) -> dict:
        """Run one round's calls together (limits.run_tasks). Roster stages and
        the in-flight list follow each call as it starts and ends; a snapshot is
        stored at every change. A run-stopping error (consent, budget) is raised
        only after every call in flight has come back."""
        if not tasks:
            return {}
        by_key = {t["key"]: t for t in tasks}
        done = 0
        lo, hi = span or (self.pct, self.pct)
        for t in tasks:
            if t.get("entry") is not None:
                t["entry"].update(stage="queued", doing="waiting for a free model")

        def on_event(kind: str, key: str) -> None:
            nonlocal done
            t = by_key[key]
            entry = t.get("entry")
            if kind == "start":
                self.flight[key] = {"role": t["role"], "doing": t["doing"]}
                if entry is not None:
                    entry.update(stage=t.get("stage", "reading"), doing=t["doing"])
            else:
                self.flight.pop(key, None)
                done += 1
                if entry is not None and not any(f["role"] == t["role"] for f in self.flight.values()):
                    entry["doing"] = ""
            self.emit(f"{stage}:{t['role']}", lo + round((hi - lo) * done / len(tasks)))

        self.emit(stage, lo)
        outcomes = limits_mod.run_tasks(
            [limits_mod.Task(t["key"], t["backend"], t["fn"]) for t in tasks], self.limits, on_event,
            fatal=stops_the_run)
        self.flight.clear()
        event_error = outcomes.pop(limits_mod.EVENT_ERROR, None)
        for t in tasks:
            if t.get("entry") is not None and t["entry"]["stage"] == "queued":
                t["entry"].update(stage="waiting", doing="")
            error = outcomes[t["key"]].error
            if error is not None and stops_the_run(error):
                raise error
        if event_error is not None:
            raise event_error.error
        return outcomes

    def start_step(self, phase_id: str, step_id: str, label: str) -> dict:
        step = {"id": step_id, "label": label, "status": "running", "calls": 0, "tokens": 0, "note": ""}
        self.phase[phase_id]["steps"].append(step)
        self.step = step
        return step

    def end_step(self, status: str = "done", note: str = "") -> None:
        if self.step is not None:
            self.step.update(status=status, note=note or self.step.get("note", ""))
        self.step = None

    def fail_seat(self, entry: dict, exc: BaseException, key: str | None = None) -> None:
        if failure_code(exc) == "error":  # unexpected: leave a trace of what it was (class and place only)
            log_content_failure(f"seat-failed:{entry.get('role')}", exc)
        entry.update(stage="failed", doing="", error=failure_reason(exc, self.tries.get(key or "", 1)),
                     error_code=failure_code(exc))
        # EVENTS: a failed seat is an immutable checkpoint, said plainly
        self.frame("run", "seat_failed", seat=entry.get("role", ""),
                   label=f"{entry.get('role', '')} could not answer",
                   detail=str(entry.get("error_code") or "failed"))

    def note_seat(self, entry: dict, prefix: str, exc: BaseException, key: str | None = None) -> None:
        """A seat that keeps its earlier work but lost this turn: said, not hidden."""
        entry.update(error_code=failure_code(exc), doing="",
                     error=prefix + failure_reason(exc, self.tries.get(key or "", 1)))
        self.frame("run", "seat_turn_lost", seat=entry.get("role", ""),
                   label=f"{entry.get('role', '')} lost a turn but keeps its earlier work",
                   detail=str(entry.get("error_code") or "turn lost"))

    def keep(self, entry: dict, parsed: list[claims_mod.Claim], round_id: str) -> list[claims_mod.Claim]:
        """The citation guard, then the check of each claim's quote against the
        record it cites. -> the claims that were kept."""
        guard = claims_mod.guard_claims(parsed, self.record_id_set, self.allowed_pmids)
        for c in guard.kept:
            c.round = round_id
            c.quote_check = delib.quote_check(c.quote, c.cites, self.tokens)
        self.kept.extend(guard.kept)
        entry["claims"] += len(guard.kept)
        entry["dropped_uncited"] += guard.dropped_uncited
        entry["dropped_foreign"] += guard.dropped_foreign
        entry["foreign_cites"] += guard.foreign_cites_dropped
        self.dropped["uncited"] += guard.dropped_uncited
        self.dropped["foreign"] += guard.dropped_foreign
        self.dropped["foreign_cites"] += guard.foreign_cites_dropped
        if guard.kept:  # EVENTS: the claims a seat actually got past the guard
            start = len(self.kept) - len(guard.kept)
            role = entry.get("role", "") if isinstance(entry, dict) else ""
            self.frame(round_id, "claims", seat=role,
                       label=f"{role} kept {len(guard.kept)} claim(s) in the {round_id} round",
                       detail="claims passed the citation guard",
                       claim_ids=range(start, len(self.kept)))
        return guard.kept

    def valid_cites(self, cites: list[str]) -> list[str]:
        guard = claims_mod.guard_claims([claims_mod.Claim(text="x", cites=list(cites))],
                                        self.record_id_set, self.allowed_pmids)
        return guard.kept[0].cites if guard.kept else []

    def claim_dicts(self) -> list[dict]:
        return [c.as_dict() for c in self.kept]

    def failed_seats(self) -> list[dict]:
        return [{"role": e["role"], "reason": e["error"] or "no answer"}
                for e in self.roster if e["stage"] == "failed"]

    def stop_rounds(self) -> None:
        """A failed run never leaves a round "running" or "waiting" in the stored
        snapshot: what was under way is marked failed, the rest not reached."""
        self.flight.clear()
        for r in self.rounds:
            for s in r["steps"]:
                if s["status"] == "running":
                    s["status"] = "failed"
            if r["status"] == "running":
                r["status"] = "failed"
            elif r["status"] == "waiting":
                r["status"] = "not_reached"
        for e in self.roster:
            e["doing"] = ""
        if not any(ev["kind"] == "failed" for ev in
                   getattr(self.chronicle, "_events", [])):  # EVENTS: said once, plainly
            self.frame("final", "failed", label="the run stopped before an answer",
                       detail="rounds did not all complete")
        if self.on_agent_done is not None:
            try:
                self.on_agent_done(self.snapshot())
            except Exception:  # noqa: BLE001 — e.g. consent revoked: the run's own error stands
                pass

    # ----------------------------------------------------------------- run
    def go(self) -> dict:
        self.check()
        self.prog(_COLLECT_PCT, "collect")
        self.records = self.r._collect(self.user_id, self.record_ids)
        if not self.records or len(self.records) < len(dict.fromkeys(str(r) for r in self.record_ids)):
            # An entry the person chose is no longer on their timeline: deleted, or edited into a new
            # entry, while the review waited to start. It used to be dropped without a word, and with
            # none left a review ran on papers alone (bug hunt 2026-11-24). Nothing has been asked of a
            # model yet: the run fails here and says why.
            raise SwarmRunError(RECORDS_GONE)
        self.record_id_set = _record_ids(self.records)
        profile = roster_mod.case_profile(
            self.records, engines=self.r.engines,
            is_allowed=lambda scope: self.r.is_allowed(self.user_id, scope))
        eligible, sits_out = roster_mod.select_roster(profile)
        self.blocks = self.r._content_blocks(self.records)
        if self.r.verify_inputs is not None:
            self.r.verify_inputs(self.records, self.blocks)
        self.tokens = delib.source_tokens(self.blocks)
        known = {row["id"] for row in self.blocks.exists}  # they exist; nothing in them was read
        self.content_stats = {"records": len(self.records), "with_content": len(self.blocks) - len(known),
                              "chars": sum(len(b) for rid, b in self.blocks.items() if rid not in known),
                              # the records read by title only, each with why (a code, never
                              # an exception's text): [{id, reason}]
                              "title_only": [dict(row) for row in self.blocks.title_only]}
        if self.blocks.cut:  # only when a record was too long to read whole: [{id, read, of}]
            self.content_stats["cut"] = [dict(row) for row in self.blocks.cut]
        if self.blocks.exists:  # only when an entry exists but was not read: [{id, reason}]
            self.content_stats["exists_only"] = [dict(row) for row in self.blocks.exists]
        if self.blocks.reviewed_reads:
            self.content_stats["reviewed_reads"] = [dict(row) for row in self.blocks.reviewed_reads]
        if self.r.content is not None and self.records and not any(
                r.id in self.blocks and r.id not in known for r in self.records):
            # Every seat would answer from titles and the answer would look normal.
            # Nothing has been asked of a model yet: the run fails here and says why.
            if self.on_agent_done is not None:
                try:
                    self.on_agent_done(self.r._snapshot(
                        self.run_id, self.question, self.records, [], [], [],
                        {"uncited": 0, "foreign": 0, "foreign_cites": 0}, [], self.content_stats))
                except Exception:  # noqa: BLE001 — e.g. consent revoked: the run's own error stands
                    pass
            raise ContentUnreadable(CONTENT_UNREADABLE)

        # E16: the planner picks the team from the eligible seats; rules are the fallback
        self.plan = self.r._plan(self.user_id, self.question, profile, eligible, sits_out, self.content_stats)
        seated, self.sits_out = planner_mod.apply_plan(self.plan, eligible, sits_out)
        self.seated = seated
        for seat in seated:
            entry = {"role": seat["role"], "reason": seat["reason"],
                     "rules_reason": seat.get("rules_reason", seat["reason"]), "stage": "waiting",
                     "doing": "", "model": None, "tokens_in": 0, "tokens_out": 0, "calls": 0, "claims": 0,
                     "responded": 0, "engaged": False, "graded": 0, "checked": 0, "changed_mind": 0,
                     "pieces": 0, "dropped_uncited": 0, "dropped_foreign": 0, "foreign_cites": 0,
                     "retries": 0, "error": None, "error_code": None}
            self.roster.append(entry)
            self.by_role[seat["role"]] = entry
        self.roles_seated = [s["role"] for s in seated]
        self.reading = self.fingerprints()
        self.read_seats = [s for s in seated if personas_mod.takes_part(s["role"], "read")]
        self.respond_only = [s for s in seated if not personas_mod.takes_part(s["role"], "read")
                             and personas_mod.takes_part(s["role"], "respond")]
        if self.plan.get("tokens"):
            self.spent += self.plan["tokens"]
            self.calls += 1
        attest = self.plan.pop("_attest", None)  # provenance is for the chronicle, never the exposed plan
        if isinstance(attest, dict) and attest.get("model"):  # EVENTS: what the planner actually ran on
            self.chronicle.model_call("planner", attest["model"],
                                      attest.get("model_id"), attest.get("fallback_from"))
        self.emit("plan", 10)  # the planner call already happened
        try:
            # The planner is a model call like any other: when its reply alone is
            # past the run budget the run stops here, not one seat call later.
            if self.spent > self.limits.run_tokens:
                raise ResourceBudget("resource_budget")
            self.phase_read()
            # EVENTS: the initial read, frozen here and never rewritten: the
            # claims each reader first kept, kept apart from every later change
            self.chronicle.mark_first(self.kept, self.roster)
            self.frame("read", "phase", label="first read complete",
                       detail=f"{len(self.kept)} claims kept by {len(self.readers_done)} reader(s)")
            self.phase_deliberate()
            self.phase_critique()
            self.frame("critique", "phase", label="the critics have spoken",
                       detail=f"{len(self.kept)} claims on the board")
            synthesis = self.phase_referee()
            self.frame("referee", "phase", label="the answer is written",
                       detail="the referee's write-up is ready")
            self.check()
        except SwarmRunError:
            self.stop_rounds()
            raise
        self.prog(_FINAL_PCT, "finalizing")
        claim_dicts = self.claim_dicts()
        groups = grouping.group_claims(claim_dicts)
        self.frame("final", "final", label="the review is ready for its owner",
                   detail=f"{len(claim_dicts)} claims, answer ready")  # EVENTS: the last checkpoint
        payload = self.snapshot(synthesis)
        payload["claims"] = claim_dicts
        payload["groups"] = groups
        return payload

    # ---------------------------------------------------------- phase: read
    def add_memo(self, role: str, round_id: str, memo: str, cannot: list[str], pass_n: int = 0) -> None:
        if memo or cannot:
            self.memos.append({"role": role, "round": round_id, "pass": pass_n, "memo": memo,
                               "could_not_determine": list(cannot)})

    def phase_read(self) -> None:
        ph = self.phase["read"]
        ph["status"] = "running"
        t_phase = time.monotonic()
        self.start_step("read", "read", "Each reviewer reads its records on its own")
        tasks: list[dict] = []
        keys_of: dict[str, list[str]] = {}
        # a seat may put a question to another seat when a round follows in which it can be answered
        can_ask = int(self.plan.get("rounds") or 0) >= 1
        askable = [s["role"] for s in self.read_seats + self.respond_only]
        asked: dict[str, list[dict]] = {}
        for seat in self.read_seats:
            role = seat["role"]
            entry = self.by_role[role]
            ask = prompts.ask_note(askable, role, True) if can_ask else ""
            pieces: list[str] = []
            if role == "literature":
                self.check()
                try:
                    # the question's clinical terms, never the question itself
                    self.lit_query = litquery_mod.focus_query(self.question).query
                    self.lit_hits = self.r._literature(self.user_id, self.lit_query)
                except SwarmRunError:
                    raise
                except Exception:  # noqa: BLE001 — the search, not the model, failed
                    self.fail_seat(entry, SeatFailure("lit_unavailable"))
                    continue
                self.allowed_pmids = {h.pmid for h in self.lit_hits}
                self.tokens.update(delib.source_tokens({}, lit_papers(self.lit_hits)))
            else:
                cards = SEAT_CARDS.get(role)
                pieces = content_pieces(self.records, self.blocks, set(cards) if cards else None, PIECE_CHARS)
            system = prompts.seat_system(role)
            if len(pieces) <= 1:
                key = f"read:{role}"
                user = _agent_prompt(role, self.question, self.records, self.lit_hits, self.blocks, self.lit_query,
                                     ask=ask)
                tasks.append(self.seat_task(key, role, "read", "reading its records", system, user,
                                            f"swarm.agent.{role}"))
                keys_of[role] = [key]
            else:
                entry["pieces"] = len(pieces)
                keys_of[role] = []
                for n, piece in enumerate(pieces, 1):
                    key = f"read:{role}:{n}"
                    user = _agent_prompt(role, self.question, self.records, self.lit_hits, self.blocks,
                                         self.lit_query, piece=(piece, n, len(pieces)))
                    tasks.append(self.seat_task(key, role, "read",
                                                f"reading its records, piece {n} of {len(pieces)}", system, user,
                                                f"swarm.agent.{role}"))
                    keys_of[role].append(key)
        outcomes = self.batch("read", tasks, "agent", _PHASE_PCT["read"])
        merges: list[dict] = []
        reports: dict[str, list[dict]] = {}
        for seat in self.read_seats:
            role = seat["role"]
            entry = self.by_role[role]
            keys = keys_of.get(role)
            if not keys:
                continue  # the scout whose search failed
            results = [outcomes[k] for k in keys]
            lost = [(k, o) for k, o in zip(keys, results) if o.error is not None]
            if len(lost) == len(results):
                self.fail_seat(entry, lost[0][1].error, lost[0][0])
                continue
            report: list[dict] = []
            cannot: list[str] = []
            memo = ""
            readable = False
            for n, outcome in enumerate(results, 1):
                if outcome.error is not None:
                    continue
                reply = delib.parse_reply(outcome.value.text, role, "read")
                readable = readable or bool(reply.obj)
                kept_now = self.keep(entry, reply.claims, "read")
                memo = reply.memo
                cannot += [c for c in reply.could_not_determine if c not in cannot]
                report.append({"piece": n, "memo": reply.memo, "claims": [c.text for c in kept_now],
                               "could_not_determine": reply.could_not_determine})
                if len(keys) == 1:
                    asked[role] = reply.questions
            if not readable:
                # Replies came back and none of them could be read as the JSON asked for (an error page,
                # prose, an empty string). The seat did not report: it is said so with a fixed reason, it
                # takes no further turn, and nothing is ever written on its behalf.
                self.fail_seat(entry, SeatFailure("no_usable_reply"))
                continue
            entry.update(stage="done", doing="")
            self.turns[role] = 1
            if lost:
                self.note_seat(entry, f"Could not read {len(lost)} of {len(results)} pieces of its records: ",
                               lost[0][1].error, lost[0][0])
            if len(keys) == 1:
                self.add_memo(role, "read", memo, cannot)
            else:
                reports[role] = report
                merges.append(self.seat_task(
                    f"memo:{role}", role, "read", "writing its memo from the pieces it read",
                    prompts.seat_system(role),
                    _merge_prompt(role, self.question, self.records, report,
                                  prompts.ask_note(askable, role, True) if can_ask else ""),
                    f"swarm.memo.{role}"))
        self.end_step()
        if merges:
            self.start_step("read", "memo", "Reviewers with long records write one memo from their pieces")
            outcomes = self.batch("read", merges, "memo")
            for task in merges:
                role, entry = task["role"], task["entry"]
                outcome = outcomes[task["key"]]
                report = reports[role]
                cannot = list(dict.fromkeys(c for part in report for c in part["could_not_determine"]))
                if outcome.error is None:
                    reply = delib.parse_reply(outcome.value.text, role, "read")
                    self.keep(entry, reply.claims, "read")
                    asked[role] = reply.questions
                    cannot = list(dict.fromkeys(cannot + reply.could_not_determine))
                    memo = reply.memo or " ".join(part["memo"] for part in report if part["memo"])[:delib.MAX_MEMO_CHARS]
                else:  # the piece notes stand in for the memo
                    memo = " ".join(part["memo"] for part in report if part["memo"])[:delib.MAX_MEMO_CHARS]
                    if not entry.get("error"):
                        self.note_seat(entry, "Its memo could not be written, so its notes on each piece stand: ",
                                       outcome.error, task["key"])
                entry.update(stage="done", doing="")
                self.add_memo(role, "read", memo, cannot)
            self.end_step()
        ph.update(status="done", seconds=round(time.monotonic() - t_phase, 1))
        self.readers_done = [s for s in self.read_seats if self.by_role[s["role"]]["stage"] == "done"]
        if not self.readers_done:
            raise AllAgentsFailed("every reviewer agent failed (AI gate unavailable?)")
        if (len(self.read_seats) - len(self.readers_done)) * 2 > len(self.read_seats):
            # E17: with most first-round reviewers gone, an answer would look
            # normal and rest on almost nothing. The run fails and says why.
            raise NotEnoughReviewers(NOT_ENOUGH_REVIEWERS)
        if not self.kept:
            raise SwarmRunError("no_evidence")
        answering = {s["role"] for s in self.readers_done + self.respond_only}
        for seat in self.readers_done:
            delib.ask_questions(self.questions, self.questions_dropped, asked.get(seat["role"]) or [], seat["role"], 0,
                                set(personas_mod.PERSONAS), answering, open_to_new=can_ask)

    # ---------------------------------------------------- phase: deliberate
    def integrate(self, pass_n: int, final: bool) -> dict | None:
        """One update of the table and the issues by the integrator. -> what it
        changed, or None when it did not take this turn."""
        entry = self.by_role.get("integrator")
        if entry is None or entry["stage"] == "failed" or self.integrator_lost:
            return None
        label = ("The integrator builds the table of explanations and the issues" if pass_n == 0 else
                 f"The integrator updates the table and the issues after round {pass_n}")
        self.start_step("respond", f"integrate:{pass_n}", label)
        user = _integrate_prompt(self.question, self.records, self.lit_hits, self.blocks, self.claim_dicts(),
                                 self.lit_query, memos=self.memos, rows=self.rows, issues=self.issues,
                                 advocate=self.advocate, minds=self.minds, focus=self.plan.get("focus") or [],
                                 pass_n=pass_n, final=final, questions=self.questions)
        n_before = len(self.kept)

        def ask(key: str):
            task = self.seat_task(key, "integrator", "respond",
                                  "building the table of explanations" if pass_n == 0 else
                                  "updating the table of explanations",
                                  prompts.seat_system("integrator"), user, "swarm.integrate")
            task["stage"] = "responding"
            outcome = self.batch("respond", [task], "integrate")[task["key"]]
            if outcome.error is not None:
                return key, outcome.error, None
            reply = delib.parse_reply(outcome.value.text, "integrator", "integrate", self.roles_seated, self.kept)
            return key, None, reply

        key, error, reply = ask(f"integrate:{pass_n}")
        if error is None and not table_reply_readable(reply.obj, first=not self.rows):
            # Prose, an error page, the table under another key: it built no table and settled nothing.
            # It is asked once more; then it did not report, as a first read that cannot be read (E26).
            # It used to count as a finished, engaged turn with no table, so no warning sign set the time
            # and nobody was told (bug hunt 2026-11-24).
            key, error, reply = ask(f"integrate:{pass_n}:again")
            if error is None and not table_reply_readable(reply.obj, first=not self.rows):
                error = SeatFailure("no_usable_reply")
                with self.lock:
                    self.tries[key] = 2  # said as "(tried twice)"
        if error is not None:
            if not self.rows and not entry["claims"] and pass_n == 0:
                self.fail_seat(entry, error, key)
            else:
                self.note_seat(entry, f"After round {pass_n}: ", error, key)
                entry["stage"] = "done"
            self.integrator_lost = True
            self.end_step("failed", "the table was not updated")
            return None
        changes = delib.update_table(self.rows, reply.obj.get("differential"), n_before, pass_n)
        issues_changed = delib.update_issues(self.issues, reply.obj.get("issues"), n_before,
                                             self.roles_seated, pass_n, may_close=pass_n > 0 or final)
        # the integrator's own claims are for inferences nobody made: one that says again what is
        # already on the board is left out (on a first real run it restated 37 claims in three turns)
        board = [grouping.norm_tokens(c.text) for c in self.kept]
        fresh = [c for c in reply.claims
                 if not any(grouping.jaccard(grouping.norm_tokens(c.text), seen) >= RESTATED for seen in board)]
        self.keep(entry, fresh, "integrate")
        self.table_changes += changes
        self.table_note = " ".join(str(reply.obj.get("note") or "").split())[:400] or self.table_note
        entry.update(stage="done", doing="", engaged=True)
        def n(count: int, word: str) -> str:
            return f"{count} {word}{'' if count == 1 else 's'}"

        self.end_step("done", f"{n(len(changes), 'row')} changed" if pass_n else
                      f"{n(len(self.rows), 'explanation')}, {n(len(self.issues), 'issue')}")
        # a row that only gained or lost claim references says the same as before: a round counts
        # as having changed the table when a row's standing, wording, evidence or urgency changed
        told = [c for c in changes if set(c["fields"]) - delib.REFERENCE_FIELDS]
        if pass_n == 0 or told or issues_changed:  # EVENTS: the board as it now stands
            self.frame("respond", "table",
                       label="the integrator built the table of explanations and the issues" if pass_n == 0
                             else f"the integrator updated the table after round {pass_n}",
                       detail=f"{len(self.rows)} explanations, {len(self.issues)} issues")
        return {"table": len(told), "issues": issues_changed}

    def phase_deliberate(self) -> None:
        ph = self.phase["respond"]
        ph["status"] = "running"
        t_phase = time.monotonic()
        lo, hi = _PHASE_PCT["respond"]
        planned = int(self.plan.get("rounds") or 0)
        ceiling = max(planned, int(self.limits.max_rounds))
        responders = self.readers_done + self.respond_only
        answering = {s["role"] for s in responders}
        known = set(personas_mod.PERSONAS)
        self.prog(lo, "deliberate")
        self.integrate(0, final=planned == 0)
        last = 0
        stopped = ""
        total = planned  # one more round is held, within the ceiling, when questions are still open after the last
        k = 0
        while k < total:
            k += 1
            last = k
            # a question put to a seat that has since failed cannot be answered: it waits for nobody
            open_q = [q for q in delib.open_questions(self.questions) if self.by_role[q["to"]]["stage"] != "failed"]
            issues_open = any(i["status"] == "open" for i in self.issues)
            # with nothing left but questions, only the seats that were asked speak (and then the integrator)
            only_answers = k > planned or (k > 1 and not issues_open and bool(open_q))
            speakers = [s for s in responders if self.by_role[s["role"]]["stage"] != "failed"
                        and (not only_answers or any(q["to"] == s["role"] for q in open_q))]
            may_ask = not only_answers and (k < planned or planned < ceiling)
            span = (lo + round((hi - lo) * (k - 1) / max(1, total)), lo + round((hi - lo) * k / max(1, total)))
            self.start_step("respond", f"respond:{k}",
                            f"Round {k}: the reviewers who were asked a question answer it" if only_answers else
                            f"Round {k}: reviewers answer each other and the open issues")
            claims = self.claim_dicts()
            tasks: list[dict] = []
            for seat in speakers:
                role = seat["role"]
                user = _respond_prompt(role, self.question, self.records, self.lit_hits, self.blocks, claims,
                                       self.lit_query, memos=self.memos, rows=self.rows, issues=self.issues,
                                       advocate=self.advocate, minds=self.minds, pass_n=k, passes=max(planned, k),
                                       ask=prompts.ask_note(sorted(answering), role, may_ask),
                                       to_answer=[q for q in open_q if q["to"] == role], only_answers=only_answers)
                task = self.seat_task(f"respond:{role}:{k}", role, "respond",
                                      "answering a question from another reviewer" if only_answers else
                                      "answering the other reviewers",
                                      prompts.seat_system(role), user, f"swarm.respond.{role}")
                task["stage"] = "responding"
                tasks.append(task)
            advocate_entry = self.by_role.get("advocate")
            if k == 1 and advocate_entry is not None:
                user = _advocate_prompt(self.question, self.records, self.lit_hits, self.blocks, claims,
                                        self.lit_query, memos=self.memos, rows=self.rows, issues=self.issues)
                task = self.seat_task("advocate", "advocate", "respond", "arguing for the strongest alternative",
                                      prompts.seat_system("advocate"), user, "swarm.advocate")
                task["stage"] = "responding"
                tasks.append(task)
            outcomes = self.batch("respond", tasks, "respond", span)
            summary = {"pass": k, "responses": 0, "disagreements": 0, "new_claims": 0, "minds": 0,
                       "positions": 0, "table": 0, "issues_changed": False, "asked": 0, "answered": 0,
                       "only_answers": only_answers, "speakers": len(speakers)}
            for task in tasks:
                role, entry, outcome = task["role"], task["entry"], outcomes[task["key"]]
                if role == "advocate":
                    if outcome.error is not None:
                        self.fail_seat(entry, outcome.error, task["key"])
                        continue
                    reply = delib.parse_reply(outcome.value.text, role, "advocate", self.roles_seated, self.kept)
                    kept_now = self.keep(entry, reply.claims, "advocate")
                    self.advocate = dict(delib.parse_advocate(reply.obj), claims=len(kept_now))
                    entry.update(stage="done", doing="", responded=len(kept_now),
                                 engaged=bool(self.advocate["case"] or kept_now))
                    summary["new_claims"] += len(kept_now)
                    continue
                if outcome.error is not None:
                    if self.turns.get(role):  # a lost later turn keeps the earlier ones
                        prefix = "Second round: " if k == 1 else f"Deliberation round {k}: "
                        self.note_seat(entry, prefix, outcome.error, task["key"])
                        entry["stage"] = "done"
                    else:  # this was the seat's only turn so far
                        self.fail_seat(entry, outcome.error, task["key"])
                    continue
                reply = delib.parse_reply(outcome.value.text, role, "respond", self.roles_seated, self.kept)
                responses = self.keep(entry, reply.responses, "respond")
                fresh = self.keep(entry, reply.claims, "respond")
                # An answer is a claim: it closes its question only when it survives the citation guard
                # and the words it quotes are in the record. The model's word that it answered is not enough.
                mine = {q["id"]: q for q in open_q if q["to"] == role}
                for qid, claim, cannot in reply.answers:
                    if qid not in mine or mine[qid]["status"] != "open":
                        continue  # not an open question that was put to this seat
                    got = self.keep(entry, [claim], "respond")
                    if got and got[0].quote_check != "not_found":
                        delib.close_question(self.questions, qid, role, len(self.kept) - 1, cannot, k)
                        summary["answered"] += 1
                    else:
                        mine[qid]["tries"] += 1
                summary["asked"] += delib.ask_questions(self.questions, self.questions_dropped, reply.questions, role,
                                                        k, known, answering, open_to_new=may_ask)
                entry["responded"] += len(responses) + len(fresh)
                entry["engaged"] = entry["engaged"] or bool(responses) or any(
                    c.about and c.about != role for c in fresh)
                summary["responses"] += len(responses)
                summary["disagreements"] += sum(1 for c in responses if c.position != "agree")
                summary["new_claims"] += len(fresh)
                added_positions = delib.add_positions(self.issues, role, reply.issue_positions, k,
                                                      self.valid_cites)
                summary["positions"] += added_positions
                if added_positions:  # EVENTS: a changed position is an immutable checkpoint
                    self.frame("respond", "position", seat=role,
                               label=f"{role} took {added_positions} position(s) on the issues",
                               detail=f"round {k}: positions recorded on the open issues")
                for change in reply.changed_mind:
                    self.minds.append({"seat": role, "claim": change["claim"],
                                       "was": self.kept[change["claim"]].text[:300], "now": change["now"],
                                       "because": change["because"], "pass": k})
                    entry["changed_mind"] += 1
                    summary["minds"] += 1
                    # EVENTS: the seat's own words of why are not copied here;
                    # the payload's minds list already carries them, said by the seat
                    self.frame("respond", "changed_mind", seat=role,
                               label=f"{role} changed position on claim {change['claim']}",
                               detail=f"round {k}: changed position on claim {change['claim']}",
                               claim_ids=[change["claim"]])
                self.add_memo(role, "respond", reply.memo, [], k)
                entry.update(stage="done", doing="")
                self.turns[role] = self.turns.get(role, 0) + 1
            self.end_step("done", f"{summary['responses']} response{'' if summary['responses'] == 1 else 's'}, "
                          f"{summary['disagreements']} disagreeing or refining, {summary['minds']} changed their mind"
                          + (f", {summary['answered']} of {len(open_q)} questions answered" if open_q else "")
                          + (f", {summary['asked']} asked" if summary["asked"] else ""))
            if k == planned and planned < ceiling and any(
                    self.by_role[q["to"]]["stage"] != "failed" for q in delib.open_questions(self.questions)):
                total = planned + 1  # the questions still open are put to their seats once more
            done = self.integrate(k, final=k >= total)
            if done:
                summary.update(table=done["table"], issues_changed=done["issues"])
            summary["changed"] = bool(summary["disagreements"] or summary["new_claims"] or summary["minds"]
                                      or summary["table"] or summary["issues_changed"] or summary["answered"])
            self.passes.append(summary)
            if k < total and not delib.open_questions(self.questions):
                if not any(i["status"] == "open" for i in self.issues) and self.issues:
                    stopped = f"stopped after round {k} of {planned}: no issue and no question was left open"
                    break
                if not summary["changed"]:
                    stopped = f"stopped after round {k} of {planned}: that round changed nothing"
                    break
        left = delib.close_issues(self.issues, last)
        left_q = delib.leave_questions_open(self.questions)
        if planned == 0:
            reason = "deliberation rounds are switched off on this server; the table of explanations was built once"
        else:
            reason = stopped or None
        if left and not stopped:
            reason = (reason + "; " if reason else "") + (
                f"{left} issue{'' if left == 1 else 's'} could not be settled and {'is' if left == 1 else 'are'} "
                "marked left open")
        if left_q:
            reason = (reason + "; " if reason else "") + (
                f"{left_q} question{'' if left_q == 1 else 's'} between reviewers {'was' if left_q == 1 else 'were'} "
                "not answered and " + ("is" if left_q == 1 else "are") + " marked left open")
        ph.update(status="done", reason=reason, seconds=round(time.monotonic() - t_phase, 1))
        self.emit("deliberate", hi)

    # ------------------------------------------------------ phase: critique
    def phase_critique(self) -> None:
        ph = self.phase["critique"]
        ph["status"] = "running"
        t_phase = time.monotonic()
        lo, hi = _PHASE_PCT["critique"]
        hi_all, hi = hi, hi - 4  # the last points of the phase are the comparison of the explanations
        mid = (lo + hi) // 2
        self.sweep_unused()  # before the checks, so that what the sweep finds is checked like any claim
        claims = self.claim_dicts()
        skeptic = self.by_role.get("skeptic")
        if skeptic is not None:
            self.start_step("critique", "check", "Every claim is checked against the record text")

            def first_cite(i: int) -> tuple:
                cites = [c for c in claims[i]["cites"] if c.startswith("record:")]
                return (cites[0] if cites else "~", i)

            order = sorted(range(len(claims)), key=first_cite)
            batches, too_long = check_batches(order, claims, self.blocks)
            tasks = []
            for b, only in enumerate(batches, 1):
                user = _check_prompt(self.question, self.records, self.lit_hits, self.blocks, claims,
                                     self.lit_query, only=only)
                doing = ("checking the claims against the records" if len(batches) == 1 else
                         f"checking the claims against the records, part {b} of {len(batches)}")
                tasks.append(self.seat_task(f"check:{b}", "skeptic", "critique", doing,
                                            prompts.seat_system("skeptic"), user, "swarm.check", backend="chat"))
            outcomes = self.batch("critique", tasks, "check", (lo, lo + (mid - lo) * 2 // 3))
            lost = [(t["key"], outcomes[t["key"]]) for t in tasks if outcomes[t["key"]].error is not None]
            checked = 0
            for task, only in zip(tasks, batches):
                outcome = outcomes[task["key"]]
                if outcome.error is not None:
                    continue
                for idx, (verdict, says, note) in delib.parse_checks(outcome.value.text, only).items():
                    self.kept[idx].check = verdict
                    self.kept[idx].check_note = says or note
                    checked += 1
            skeptic["checked"] = checked
            long_words = (f"; {len(too_long)} not checked: the records "
                          f"{'it cites are' if len(too_long) == 1 else 'they cite are'} too long to check together"
                          if too_long else "")
            self.end_step("done" if len(lost) < len(tasks) or not tasks else "failed",
                          f"{checked} of {len(claims)} claims checked{long_words}")
            # the skeptic's own dissent, with the checks in view (the reasoning model)
            self.start_step("critique", "dissent", "The skeptic says where the team went further than the records")
            task = self.seat_task("dissent", "skeptic", "critique", "weighing the checked claims",
                                  prompts.seat_system("skeptic"),
                                  _critic_prompt("skeptic", self.question, self.records, self.lit_hits, self.blocks,
                                                 self.claim_dicts(), self.lit_query, rows=self.rows,
                                                 issues=self.issues),
                                  "swarm.critique.skeptic")
            outcome = self.batch("critique", [task], "critique", (lo + (mid - lo) * 2 // 3, mid))[task["key"]]
            added: list[claims_mod.Claim] = []
            if outcome.error is None:
                reply = delib.parse_reply(outcome.value.text, "skeptic", "critique", self.roles_seated, self.kept)
                added = self.keep(skeptic, reply.claims, "critique")
            if outcome.error is not None and len(lost) == len(tasks):
                self.fail_seat(skeptic, outcome.error, task["key"])  # it checked nothing and said nothing
            else:
                skeptic.update(stage="done", doing="", responded=len(added),
                               engaged=bool(checked) or any(c.about and c.about != "skeptic" for c in added))
                if lost:
                    self.note_seat(skeptic, f"Could not check {len(lost)} of {len(tasks)} parts of the claims: ",
                                   lost[0][1].error, lost[0][0])
                elif outcome.error is not None:
                    self.note_seat(skeptic, "The claims were checked, but its own dissent could not be written: ",
                                   outcome.error, task["key"])
            self.end_step("done" if outcome.error is None else "failed",
                          f"{len(added)} dissenting claim{'' if len(added) == 1 else 's'}")
        grader = self.by_role.get("grader")
        if grader is not None:
            self.start_step("critique", "grade", "The evidence grader grades every claim")
            claims = self.claim_dicts()
            batches = [list(range(i, min(len(claims), i + GRADE_BATCH))) for i in range(0, len(claims), GRADE_BATCH)]
            tasks = []
            for b, only in enumerate(batches, 1):
                user = _critic_prompt("grader", self.question, self.records, self.lit_hits, self.blocks,
                                      claims, self.lit_query, only=only)
                doing = "grading the evidence" if len(batches) == 1 else f"grading the evidence, part {b} of {len(batches)}"
                tasks.append(self.seat_task(f"grade:{b}", "grader", "critique", doing,
                                            prompts.seat_system("grader"), user, "swarm.critique.grader"))
            outcomes = self.batch("critique", tasks, "critique", (mid, hi))
            lost = [(t["key"], outcomes[t["key"]]) for t in tasks if outcomes[t["key"]].error is not None]
            if tasks and len(lost) == len(tasks):
                self.fail_seat(grader, lost[0][1].error, lost[0][0])
            else:
                graded = 0
                for task, only in zip(tasks, batches):
                    outcome = outcomes[task["key"]]
                    if outcome.error is not None:
                        continue
                    allowed = set(only)
                    for idx, (grade, note) in claims_mod.parse_grades(outcome.value.text, len(self.kept)).items():
                        if idx in allowed:
                            self.kept[idx].grade = grade
                            self.kept[idx].grade_note = note
                            graded += 1
                # E17: what a critic produced counts as its response to the table
                grader.update(stage="done", doing="", graded=graded, responded=graded, engaged=bool(graded))
                if lost:
                    self.note_seat(grader, f"Could not grade {len(lost)} of {len(tasks)} parts of the claims: ",
                                   lost[0][1].error, lost[0][0])
            self.end_step("done", f"{grader.get('graded', 0)} of {len(claims)} claims graded")
        self.unused = self.unused_records()
        self.compare_explanations((hi, hi_all))
        ph.update(status="done", seconds=round(time.monotonic() - t_phase, 1))
        self.emit("critique", hi_all)

    def sweep_unused(self) -> None:
        """One call in which the integrator reads only the records no kept claim
        cites and reports what in them bears on the table. Its claims pass the
        citation guard and the quote check here and the record check after."""
        entry = self.by_role.get("integrator")
        unused_ids = {u["id"] for u in self.unused_records() if u["content"]}
        if not unused_ids or entry is None or entry["stage"] == "failed" or self.integrator_lost:
            return
        unused = [r for r in self.records if r.id in unused_ids]
        self.start_step("critique", "sweep", "The integrator reads the records no reviewer drew on")
        task = self.seat_task("sweep", "integrator", "critique", "reading the records no reviewer drew on",
                              prompts.seat_system("integrator"),
                              _sweep_prompt(self.question, self.records, self.blocks, unused, self.rows), "swarm.sweep")
        task["stage"] = "responding"
        outcome = self.batch("critique", [task], "sweep")[task["key"]]
        self.sweep = {"records": [r.id for r in unused], "claims": 0, "note": "", "read": outcome.error is None}
        if outcome.error is None:
            reply = delib.parse_reply(outcome.value.text, "integrator", "sweep", self.roles_seated, self.kept)
            kept_now = self.keep(entry, reply.claims, "sweep")
            self.sweep.update(claims=len(kept_now), note=reply.memo[:400])
            self.end_step("done", f"{len(kept_now)} claim{'' if len(kept_now) == 1 else 's'} from "
                          f"{len(unused)} record{'' if len(unused) == 1 else 's'}")
        else:
            self.note_seat(entry, "The records no reviewer drew on could not be read again: ", outcome.error, task["key"])
            self.end_step("failed", "those records were not read again")
        entry.update(stage="done", doing="")

    def compare_explanations(self, span: tuple[int, int]) -> None:
        """The pairwise comparison of the explanations that still stand
        (tournament.py): every pair twice, in both orders, by a model other
        than the one that wrote the table where there is one. It changes no
        row's standing; when it does not single out the table's leading row
        the run records an issue and the referee is told."""
        cap = int(self.limits.tournament_rows)
        if cap < 2:
            self.tournament = {"status": "off", "reason": "The comparison of explanations is switched off on this server."}
            return
        rows = tourney.entrants(self.rows, cap)
        if len(rows) < 2:
            self.tournament = {"status": "skipped", "reason": "Fewer than two explanations were still standing, so "
                                                              "there was nothing to compare."}
            return
        # a different model from the one that wrote the table, where the roles allow it
        backend = "chat" if personas_mod.model_for("integrator") == "reason" else "reason"
        claims = self.claim_dicts()
        by_id = {r["id"]: r for r in rows}
        order = tourney.orders([r["id"] for r in rows])
        self.start_step("critique", "tournament", f"The {len(rows)} explanations still standing are compared two at a time")
        t0 = time.monotonic()
        tasks = []
        for a, b in order:
            messages = [{"role": "system", "content": UNTRUSTED + tourney.JUDGE_SYSTEM},
                        {"role": "user", "content": tourney.pair_prompt(self.question, by_id[a], by_id[b], claims)}]

            def fn(messages=messages, key=f"compare:{a}:{b}"):
                for attempt in (1, 2):  # a reply that cannot be read is asked for once more; then there is no verdict
                    self.check()
                    result = self.call(self.judge, "critique", messages, purpose="swarm.tournament",
                                       model_role=backend, key=f"{key}:{attempt}")
                    verdict = tourney.parse_verdict(result.text)
                    if verdict is not None:
                        return verdict
                return None  # never a default winner

            tasks.append({"key": f"compare:{a}:{b}", "role": JUDGE_ROLE, "entry": None,
                          "doing": f"comparing {a} with {b}", "backend": backend, "fn": fn})
        outcomes = self.batch("critique", tasks, "tournament", span)
        verdicts = {pair: (outcomes[t["key"]].value if outcomes[t["key"]].error is None else None)
                    for pair, t in zip(order, tasks)}
        leading = next((r["id"] for r in self.rows if r.get("standing") == "leading"), None)
        result = tourney.tally(rows, verdicts, leading)
        table_model = (self.by_role.get("integrator") or {}).get("model")
        result.update(status="done" if result["verdicts"] else "no_verdict",
                      reason="" if result["verdicts"] else "No comparison gave a usable verdict.",
                      judge_model=self.judge["model"], table_model=table_model,
                      same_model=bool(self.judge["model"]) and self.judge["model"] == table_model,
                      seconds=round(time.monotonic() - t0, 1), calls=self.judge["calls"],
                      tokens=self.judge["tokens_in"] + self.judge["tokens_out"], note=tourney.CANNOT, issue=None)
        if result["status"] == "done":
            for r in result["rows"]:
                by_id[r["id"]]["compared"] = {k: r[k] for k in ("won", "tied", "of", "rank")}
            if result["contested"]:
                other = tourney.other_row(result)
                why = ("the comparison's top explanation is not the one the table leads with" if result["agrees"] is False
                       else "the comparison's top two explanations are within one win of each other")
                issue = delib.add_issue(
                    self.issues, "The comparison of the explanations does not single one out",
                    contested_question(self.rows, result["top"], other), "left_open",
                    f"An independent pairwise comparison did not settle it: {why}. Both are given in the answer.",
                    len(self.passes))
                result["issue"] = issue["id"] if issue else None
        self.tournament = result
        self.end_step("done" if result["verdicts"] else "failed",
                      f"{result['verdicts']} of {result['comparisons']} comparisons gave a verdict; "
                      f"{result['order_dependent']} of {result['pairs']} pairs changed with the order shown")

    # ------------------------------------------------------- phase: referee
    def referee_messages(self, drafts: list[dict] | None = None, agreement: dict | None = None) -> list[dict]:
        reader_roles = [s["role"] for s in self.readers_done]
        claims = self.claim_dicts()
        shown = "\n".join(x for x in (claims_digest(claims), prompts.digest_note(claims)) if x)
        return [
            {"role": "system", "content": UNTRUSTED + prompts.REFEREE_SYSTEM + SHORTHAND_NOTE},
            {"role": "user", "content": _referee_prompt(
                self.question, self.records, shown, self.sits_out, reader_roles,
                self.content_stats, self.plan.get("gaps") or [], self.failed_seats(), rows=self.rows,
                issues=self.issues, memos=self.memos, advocate=self.advocate, minds=self.minds,
                drafts=drafts, agreement=agreement, questions=self.questions, unused=self.unused,
                tournament=self.tournament)},
        ]

    def referee_task(self, key: str, doing: str, purpose: str, drafts: list[dict] | None = None,
                     agreement: dict | None = None) -> dict:
        reader_roles = [s["role"] for s in self.readers_done]
        row_ids = {r["id"] for r in self.rows}
        messages = self.referee_messages(drafts, agreement)

        def fn():
            self.check()
            return self.r._referee(self.user_id, messages, reader_roles, row_ids,
                                   lambda t_in, t_out: self.spend("referee", t_in, t_out),
                                   purpose=purpose, check=self.check, attest=self.chronicle.model_call)

        return {"key": key, "role": REFEREE_ROLE, "entry": None, "doing": doing, "backend": "reason", "fn": fn}

    def phase_referee(self) -> dict:
        ph = self.phase["referee"]
        ph["status"] = "running"
        t_phase = time.monotonic()
        lo, hi = _PHASE_PCT["referee"]
        runs = self.limits.referee_runs
        self.start_step("referee", "drafts", "One write-up" if runs == 1 else f"{runs} independent write-ups")
        tasks = [self.referee_task(f"referee:{n}", "writing up the review" if runs == 1 else
                                   f"writing up the review, write-up {n} of {runs}", "swarm.referee")
                 for n in range(1, runs + 1)]
        outcomes = self.batch("referee", tasks, "referee", (lo, lo + (hi - lo) * 2 // 3))
        drafts = []
        failures = []
        for n, task in enumerate(tasks, 1):
            outcome = outcomes[task["key"]]
            if outcome.error is None:
                drafts.append(dict(outcome.value, n=n))
            else:
                failures.append(outcome.error)
        if not drafts:
            first = failures[0]
            raise first if isinstance(first, RefereeFailed) else RefereeFailed("referee_unavailable")
        self.end_step("done" if not failures else "failed",
                      "" if not failures else f"{len(failures)} of {runs} write-ups could not be made")
        self.emit("referee")

        # ---- one bounded follow-up, asked by the first write-up that wants one
        fu_record = None
        follow_up = next((d["_follow_up"] for d in drafts if d.get("_follow_up")), None)
        if follow_up:
            role = follow_up["seat"]
            entry = self.by_role[role]
            fu_record = {"seat": role, "question": follow_up["question"], "claims": 0, "error": None}
            self.start_step("referee", "follow_up", "One follow-up question to a reviewer")
            task = self.seat_task(f"follow_up:{role}", role, "referee", "answering the referee's follow-up question",
                                  prompts.seat_system(role),
                                  _follow_up_prompt(role, self.question, follow_up["question"], self.records,
                                                    self.lit_hits, self.blocks, self.lit_query),
                                  f"swarm.follow_up.{role}")
            task["stage"] = "responding"
            outcome = self.batch("referee", [task], "follow_up")[task["key"]]
            entry.update(stage="done", doing="")
            if outcome.error is None:
                reply = delib.parse_reply(outcome.value.text, role, "follow_up")
                fu_record["claims"] = len(self.keep(entry, reply.claims, "follow_up"))
            else:  # the write-ups stand
                fu_record["error"] = failure_reason(outcome.error, self.tries.get(task["key"], 1))
            self.end_step("done" if outcome.error is None else "failed")

        # ---- the answer: one write-up as it is, or the final one made from several
        agreement = delib.compare_drafts(drafts, self.rows)
        timing = self.timing(drafts) if len(drafts) > 1 else None
        final = drafts[0]
        note = ""
        if len(drafts) > 1 or (fu_record and fu_record["claims"]):
            self.start_step("referee", "final", "The answer, written from the independent write-ups"
                            if len(drafts) > 1 else "The answer, written again after the follow-up")
            task = self.referee_task("referee:final", "writing the answer", "swarm.referee.final",
                                     drafts if len(drafts) > 1 else None,
                                     dict(agreement, timing=timing) if len(drafts) > 1 else None)
            outcome = self.batch("referee", [task], "referee:final", (lo + (hi - lo) * 2 // 3, hi))[task["key"]]
            if outcome.error is None:
                final = outcome.value
                self.end_step()
            else:  # the first write-up stands
                why = REFEREE_FAILURE_TEXT.get(str(outcome.error), REFEREE_FAILURE_TEXT["referee_unavailable"])
                note = f"The first write-up stands: {why} when the answer was being written."
                if fu_record is not None and fu_record["claims"]:
                    fu_record["error"] = f"The first synthesis stands: {why} after the follow-up."
                self.end_step("failed", note)
        if timing is None:
            # one write-up; when it was written again after a follow-up, the later one gives the time
            timing = self.timing([final] if final is not drafts[0] and final.get("urgency") else drafts)
        synthesis = self.answer(final, drafts, agreement, note, timing)
        if fu_record is not None:
            synthesis["follow_up"] = fu_record
        ph.update(status="done", seconds=round(time.monotonic() - t_phase, 1))
        return synthesis

    def timing(self, drafts: list[dict]) -> dict:
        """How soon the answer says the person should be seen, settled in code
        from the write-ups and the record-checked warning signs, before the
        final write-up is made (it is told the time, so its words and the
        answer's time cannot differ). -> {urgency, how, raised}."""
        urgency, how = delib.settle_urgency([d.get("urgency") or "" for d in drafts])
        # a warning sign the record check found, tied to an explanation that is still open, sets the
        # latest the person should be seen: the write-ups may say sooner, never later
        floor = delib.urgency_floor(self.rows, self.kept)
        if floor is None and not self.rows:  # no table at all: a warning sign that stands sets the time itself
            floor = delib.flag_floor(self.kept)
        raised = None
        if floor and (not urgency or delib.URGENCY.index(floor["urgency"]) < delib.URGENCY.index(urgency)):
            raised = dict(floor, was=urgency)
            urgency = floor["urgency"]
        return {"urgency": urgency, "how": how, "raised": raised}

    def medicine_words(self) -> tuple[str, ...]:
        """The names of the medicines the answer may give no instruction about:
        those of the run's records and every one on the person's Medications
        card, each also by one word of it (name_words). A card that cannot be
        read leaves the run's own (the vocabulary of medicines applies whatever
        this returns: deliberation.is_directive). The names of the entries
        picked for this review are marked as such: the released rule went by
        them alone, and it still does (deliberation.Medicines)."""
        picked = medicine_names(self.records)
        names = list(picked)
        if self.r.medicines is not None:
            try:
                names += [str(n) for n in self.r.medicines(self.user_id) or ()]
            except Exception as exc:  # noqa: BLE001 — logged by class and place; the rule still holds
                log_content_failure("medicines", exc)
        return delib.Medicines(dict.fromkeys(n for n in name_words(names) if n and len(n) > 2), picked=picked)

    def answer(self, final: dict, drafts: list[dict], agreement: dict, note: str, timing: dict | None = None) -> dict:
        """What the person reads, with the rules that hold whatever a model wrote:
        no instruction about a medicine, always when to seek care, and where the
        independent write-ups differ, both versions."""
        row_names = {r["id"]: delib.plain_row(r) for r in self.rows}  # in the words meant for the person
        leading = final.get("leading") or delib.majority([d.get("leading") or "" for d in drafts])
        timing = timing or self.timing(drafts)
        urgency, raised = timing["urgency"], timing["raised"]
        medicines = self.medicine_words()
        names = delib.record_names(self.records)  # the answer names a record, it never gives its number
        text, removed = delib.strip_directives(delib.name_records(final["synthesis"], names), medicines)

        def ruled(item: str, count: bool = True, whole: bool = True) -> str:
            """One short piece of the answer under the rule about medicines. Read whole, as the
            release read it, and then each of its sentences on its own: the rule sees an instruction
            only where a sentence opens, so "Your kidney test fell. Stop taking metformin until it is
            repeated." passed as a point, a gap and a seek-care line. The sentences that instruct go
            and are counted; nothing else of it changes. Not `whole`: words that go into the answer's
            own text, read as that text is."""
            nonlocal removed
            said, n = delib.strip_directives(item, medicines, notice=False, whole=whole)
            if count:
                removed += n
            return said if n else item

        def clean(items: list[str]) -> list[str]:
            """Points, questions and gaps without the sentences that instruct on a medicine; one
            with nothing left goes."""
            return [delib.name_records(said, names) for said in (ruled(item) for item in items) if said]

        points, questions, gaps = clean(final["points"]), clean(final["questions"]), clean(final["gaps"])
        seek_care = ruled(delib.name_records(final.get("seek_care") or "", names))
        # the write-up's own sentence is kept only when it is for the time this answer gives
        if raised or not seek_care or (final.get("urgency") or urgency) != urgency:
            seek_care = delib.SEEK_CARE[urgency]
        differ = []
        if len(drafts) > 1:
            for point, label in (("leading", "the most likely explanation"), ("urgency", "how soon you should be seen")):
                got = agreement[point]
                if not got["agreed"] and len({v["value"] for v in got["values"]}) > 1:
                    said = "; ".join(f"{v['count']} said {v['words']}" for v in got["values"])
                    differ.append(f"{label} ({said})")
        # when they gave different times, how this answer's time was chosen (a raised time says so itself)
        settled = "" if raised else delib.SETTLED_SAID.get(timing.get("how") or "", "")
        how_settled = " " + settled if settled and any("how soon" in d for d in differ) else ""
        # The differences the final write-up lists are shown on the page and the sheet: the same rules
        # hold for them (bug hunt 2026-11-24: "You should stop taking your blood pressure tablets" stood
        # there as the model wrote it). A record is named, not numbered; a sentence that instructs on a
        # medicine is taken out of its version, a version left empty goes, and so does a difference
        # with no version left or whose topic is itself such a sentence. Each one taken out is counted.
        differences = []
        for diff in final.get("differences") or []:
            topic = ruled(delib.name_records(diff.get("topic") or "", names))
            if not topic:
                continue
            versions = []
            for version in diff.get("versions") or []:
                said, n = delib.strip_directives(delib.name_records(version, names), medicines, notice=False)
                removed += n
                if said:
                    versions.append(said)
            if topic and versions:
                differences.append({"topic": topic, "versions": versions})
        agreement = dict(agreement, differences=differences, note=note)
        if len(drafts) > 1:
            agreement["summary"] = (
                f"{len(drafts)} independent write-ups of this review were compared. "
                + ("They gave the same leading explanation and the same timing."
                   if not differ else "They did not all agree on " + " and on ".join(differ) + "." + how_settled))
        body = text
        accepted = reviewed_read_sentence(self.records, self.blocks.reviewed_reads, text)
        if accepted:
            body += " " + accepted
        if raised:
            # The warning sign is named in a reviewer's or the integrator's own words (with no table, a
            # claim's text): the rule about medicines holds for them as for the rest of the answer, here
            # and where the page shows them (urgency_raised.explanation).
            why = ruled(delib.name_records(row_names.get(raised.get("row")) or raised["explanation"], names),
                        whole=False)
            raised = dict(raised, explanation=ruled(raised["explanation"], count=False, whole=False))
            body += (" A warning sign in your records has not been ruled out"
                     + (" (" + why.rstrip(".") + ")" if why else "")
                     + ", so this answer gives the earlier time to be seen.")
        # A difference is stated once. The final write-up is asked to state it; when its own words do
        # (on a real review the same difference stood in the answer twice), nothing is added here. When
        # they do not, or there is no final write-up, this sentence says it.
        if differ and not _STATES_A_DIFFERENCE.search(text):
            body += (" The independent write-ups of this review did not all agree on " + " and on ".join(differ)
                     + "." + how_settled)
        # the comparison did not single out one explanation: both are named, whatever the write-up chose
        contested = None
        compared = self.tournament or {}
        if compared.get("status") == "done" and compared.get("contested"):
            pair = [compared["top"], tourney.other_row(compared)]
            if all(row_names.get(i) for i in pair):
                contested = {"rows": pair, "why": "differs" if compared.get("agrees") is False else "close"}
                body += (" An independent comparison of the possible explanations did not single one out. Two remain "
                         "on these records: " + row_names[pair[0]].rstrip(".") + "; and "
                         + row_names[pair[1]].rstrip(".") + ". This review does not settle between them.")
        if seek_care not in body:
            body += " When to seek care: " + seek_care
        unread = not_read_sentence(self.records, self.blocks.title_only, self.blocks.exists)
        return {"text": "Not resolved — AI draft. " + (unread + " " if unread else "") + body, "points": points,
                "questions": questions, "gaps": gaps,
                "verification": "source_ids_only_not_claim_truth", "clinical_status": "not_resolved",
                "model": final["model"], "tokens_in": final["tokens_in"], "tokens_out": final["tokens_out"],
                "leading": {"id": leading, "explanation": row_names.get(leading, "")
                            or ("The records cannot settle it" if leading == "none" else "")},
                "urgency": urgency, "urgency_words": delib.URGENCY_PLAIN.get(urgency, ""),
                "urgency_raised": raised,
                # how the time was settled when write-ups were compared: agreed | emergency | most | tie
                "urgency_settled": timing.get("how") or "",
                # set when the pairwise comparison did not single out one explanation: {rows: [id, id], why}
                "contested": contested,
                "seek_care": seek_care, "removed_directives": removed, "agreement": agreement,
                # the write-ups are shown to the person too, under the same rule about medicines
                "drafts": [{"n": d["n"],
                            "text": delib.strip_directives(delib.name_records(d["synthesis"], names), medicines)[0],
                            "leading": d.get("leading") or "", "urgency": d.get("urgency") or "",
                            "seek_care": ruled(d.get("seek_care") or "", count=False),
                            "model": d["model"]} for d in drafts] if len(drafts) > 1 else []}


# ------------------------------------------------------------------ job
def readable_events(user_id: str, events: list[dict]) -> tuple[list[dict], dict[str, str]]:
    """The timeline entries a review can read, and for every other one why not
    (NO_CONTENT_REASONS): decided by the very reading a run does at its start
    (the same content source, the same matching), so the record picker and the
    run cannot disagree. Nothing read here is kept and no audit row is written:
    only yes or no per entry leaves this function."""
    records = [RecordSummary(id=str(e["id"]), card=str(e.get("card") or ""), kind=str(e.get("kind") or ""),
                             title=str(e.get("title") or ""), occurred_at=str(e.get("occurred_at") or ""),
                             ref_type=str(e.get("ref_type") or ""), ref_id=str(e.get("ref_id") or ""))
               for e in events]
    source = _content_source(user_id, quiet=True)
    notes: dict[str, str] = {}
    try:
        if source is None:
            raise LookupError("no app")
        blocks, missing = source.read(records)
        missing = {r.id: missing.get(r.id) or NO_MATCH for r in records if r.id not in blocks}
        for rid, why in (getattr(source, "exists", None) or {}).items():
            if why in (NOT_READ, BEING_READ):
                missing[rid] = why  # the person can read it in Records first: listed with what to do
            else:
                notes[rid] = why    # offered, with the note that nothing in it was read
    except Exception as exc:  # noqa: BLE001 — the rules alone; the run-time check stays the backstop
        if not isinstance(exc, LookupError):
            log_content_failure("picker", exc)
        missing = {r.id: not_record_reason(SWARM_NOT_RECORDS, r) for r in records
                   if not_record_reason(SWARM_NOT_RECORDS, r)}
    offered = [dict(e, note=notes[str(e["id"])]) if str(e["id"]) in notes else e
               for e in events if str(e["id"]) not in missing]
    return offered, missing


def _content_source(user_id: str, quiet: bool = False):
    """E14: record content through the lanes' export hooks, read as this user.
    Needs the app (lanes, settings, blobs); None without it, and run_job then
    puts NoContentSource in its place (the run fails instead of reading titles).
    `quiet` is for the record picker: a hook's audit call writes nothing."""
    from balm.core import db as db_mod, jobs as jobs_mod
    from balm.core import audit as audit_mod
    from balm.core.web import RequestContext, User

    app = getattr(jobs_mod, "_APP", None)
    lanes = getattr(getattr(app, "state", None), "lanes", None)
    if not app or not lanes:
        return None
    row = db_mod.get_db().execute(
        "SELECT id, email, display_name, role FROM users WHERE id=?", (user_id,)
    ).fetchone()
    if row is None:
        return None
    user = User(row["id"], row["email"], row["display_name"], row["role"])

    class _ExportContext(RequestContext):
        """What a lane export hook needs, as this user, off the request path.
        A hook's own audit call becomes a swarm.content_read row naming the
        lane — the person sees the swarm read it, not a phantom export."""

        lane_id = ""

        def audit(self, action, *, target_type=None, target_id=None, meta=None):
            if quiet:
                return
            audit_mod.record(user.id, "swarm.content_read", subject_user_id=user.id,
                             target_type="lane", target_id=self.lane_id,
                             meta={"lane_action": str(action)[:64]}, ip="")

    def factory(lane_id: str):
        c = _ExportContext(None, settings=app.state.settings, app=app, user=user)
        c.lane_id = str(lane_id)
        return c

    # E26: documents whole, not cut at 4,000 characters; entries that are not records are not read
    return LaneContentSource(lanes, factory, WHOLE, SWARM_NOT_RECORDS, strict=True)


def _limits() -> limits_mod.Limits:
    """The run's caps and parallelism from the running app's Settings; the
    defaults when there is no app (the engine on its own)."""
    from balm.core import jobs as jobs_mod

    app = getattr(jobs_mod, "_APP", None)
    settings = getattr(getattr(app, "state", None), "settings", None)
    return limits_mod.from_settings(settings) if settings is not None else limits_mod.Limits()


class NoContentSource:
    """Stands in when the lanes cannot be reached at all (no app, no lanes, no
    such user): every record is title-only, so the run fails honestly instead of
    answering from titles."""
    name = "none"

    def read(self, records: list[RecordSummary]) -> tuple[dict, dict]:
        return {}, {r.id: NO_EXPORT for r in records}

    def blocks(self, records: list[RecordSummary]) -> dict:
        return {}


class _ComparisonAI:
    """Delegate to the existing client. No endpoint, alias, budget or credential override."""
    def __init__(self, ai, route, check):
        self.ai, self.route, self.check = ai, route, check

    def chat(self, messages, *, role, **kwargs):
        self.check()
        result = self.ai.chat(messages, role=self.route or role, **kwargs)
        self.check()
        return result


def run_job(ctx) -> dict:
    """Job handler for kind 'swarm.run' (runs on the core worker pool)."""
    from balm.core import consent as consent_mod

    p = ctx.payload
    run_id, question, record_ids = p["run_id"], p["question"], p["record_ids"]
    user_id = ctx.user_id
    existing = store.get(user_id, run_id)
    if existing["status"] != "running":
        return {"run_id": run_id, "status": existing["status"]}

    variant = p.get('variant')
    if variant:
        from . import alternate

    def check() -> None:
        if variant:
            alternate.check_context(user_id, p)
        if not all(consent_mod.is_allowed(user_id, s) for s in ("store", "swarm", "ai_processing")):
            raise SwarmRunError("consent_revoked")

    def on_agent_done(partial: dict) -> None:
        from balm.core import db
        try:
            with db.tx():
                check()
                if variant:
                    partial = dict(partial, variant=variant)
                store.update_payload(user_id, run_id, partial)
        except sqlite3.OperationalError:
            # Calls in flight write their audit rows while this snapshot is being stored, and a
            # job worker waits only briefly for the database. A live snapshot that could not be
            # written is skipped: the next one carries the same state and more. The final
            # payload (below) is not written through here and must succeed.
            pass

    engines = p.get("engines") if isinstance(p.get("engines"), dict) else {}
    runner = SwarmRunner(ai=ctx.ai, lit=ctx.lit, is_allowed=consent_mod.is_allowed,
                         engines=engines, content=_content_source(user_id) or NoContentSource(),
                         limits=_limits(), medicines=person_medicines,
                         tz=p.get("tz") if isinstance(p.get("tz"), str) else None)
    def progress(pct: int, stage: str) -> None:
        try:
            ctx.progress(pct, stage)
        except sqlite3.OperationalError:  # a busy database costs one progress tick, like a snapshot
            pass

    from balm.core import db, jobs as jobs_mod

    try:
        if variant:
            if existing.get('variant') != variant:
                raise SwarmRunError('records_gone')
            bound = alternate.verify_current(user_id, p)
            def verify_inputs(records, blocks):
                check()
                if [r.as_dict() for r in records] != bound or alternate.digest(records, blocks) != p['expected_digest']:
                    raise SwarmRunError('records_gone')
            runner.verify_inputs = verify_inputs
            runner.ai = _ComparisonAI(ctx.ai, alternate.ROLES[variant['routing']], check)
        payload = runner.run(user_id, run_id, question, record_ids,
                             progress=progress, on_agent_done=on_agent_done)
        for attempt in range(1, FINAL_WRITE_ATTEMPTS + 1):
            try:
                with db.tx():
                    check()
                    if variant:
                        alternate.verify_current(user_id, p)
                        payload['variant'] = variant
                    store.update_payload(user_id, run_id, payload)
                    store.set_status(user_id, run_id, "held")
                break
            except sqlite3.OperationalError:
                # A job worker waits 2 s for the database (balm.core.jobs). A write held elsewhere for
                # longer threw the whole finished review away (bug hunt 2026-11-24): it is written again
                # after a pause, unless the server is stopping (checkpoint).
                if attempt == FINAL_WRITE_ATTEMPTS:
                    raise
                for _ in (1, 2):
                    if callable(getattr(ctx, "checkpoint", None)):
                        ctx.checkpoint()
                    time.sleep(0.25 * attempt)
    except SwarmRunError as e:
        store.set_status(user_id, run_id, "failed", error=str(e))
        raise  # the job row must fail too (visible in job status + run row)
    except Exception as e:
        # Anything else ends the run now, said in plain words ("worker_failed"), instead of leaving it
        # "running" until someone opens it (bug hunt 2026-11-24). A server that is stopping leaves it
        # running: it is started again with the server.
        if not isinstance(e, jobs_mod.Interrupted):
            try:
                store.set_status(user_id, run_id, "failed", error="worker_failed")
            except Exception:  # noqa: BLE001 — the job fails all the same; opening the run says so
                pass
        raise
    progress(100, "held")  # a busy database costs this tick only: the review is stored
    return {"run_id": run_id, "status": "held"}


# One review at a time on the server (balm.core.jobs `max_running`): a review holds a job worker for 20 to
# 45 minutes, and there are two workers for every person's jobs. A second review waits in the queue (its
# job reads "queued") while the other worker goes on reading documents, results and exports.
run_job.max_running = 1
