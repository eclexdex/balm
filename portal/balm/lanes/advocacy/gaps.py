"""balm.lanes.advocacy.gaps — which records a person would expect to hold and
does not (the gap report).

A port of the records engine's gap report (RX8-STANDARDIZE `gaps.py`), adapted
from its fact model to what BALM's cards hold. What is kept from it:

- every gap is phrased as a concrete records request: who holds the record,
  what it is, and its date;
- absence is never a result: "missing" means "not found in BALM", never "not
  done" and never "nothing wrong";
- rules only. No model reads anything here.

Pure library: `find_gaps(snapshot, today)` takes plain dicts (built by
`sources.collect`) and returns plain dicts. No database, no clock, no network.

Snapshot shape (every list optional):
  visits      [{id, visit_date, facility, provider, provider_contact_id,
                reason, summary, n_attachments, followups: [text, ...]}]
  studies     [{id, study_date, desc, modalities: [..], body_part, has_report}]
  lab_reports [{id, date}]
  documents   [{id, label, filename, links: [{card, id, kind}]}]
  items       [{id, kind, display, effective_dt, document_id, status}]
  meds        [{id, name, prescriber_id, start_day}]
  people      [{id, name, role, org}]
  unreadable  [card, ...]: cards that could not be read just now. A rule that
              takes an empty card as evidence that something is missing makes
              no claim from one of these (its emptiness proves nothing).
"""
from __future__ import annotations

import hashlib
import re
from datetime import date as _date

# Coarse kinds (the only part of a gap stored in plain text).
KIND_VISIT_NOTE = "visit_note"
KIND_IMAGING_REPORT = "imaging_report"
KIND_LAB_RESULTS = "lab_results"
KIND_REFERRAL = "referral"
KIND_PROCEDURE = "procedure"
KIND_RECORD_DOCUMENT = "record_document"
KIND_PRESCRIBER_NOTES = "prescriber_notes"
KIND_MANUAL = "manual"
KINDS = (KIND_VISIT_NOTE, KIND_IMAGING_REPORT, KIND_LAB_RESULTS, KIND_REFERRAL,
         KIND_PROCEDURE, KIND_RECORD_DOCUMENT, KIND_PRESCRIBER_NOTES,
         KIND_MANUAL)

LAB_WINDOW_DAYS = 14            # results within two weeks either side of the visit
IMAGING_AFTER_DAYS = 30         # a scan mentioned at a visit, done up to a month later
SAME_DAY_SLACK = 1              # a scan and its visit: the same day, give or take one
REFERRAL_LOOKAHEAD_DAYS = 365   # a later, tied visit within a year answers a referral
MAX_GAPS = 200

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")

_LAB_WORDS = re.compile(
    r"\b(blood (?:draw|drawn|work|tests?|samples?|panel)|bloodwork|lab ?work"
    r"|labs? (?:were |was )?(?:drawn|ordered|taken|done|sent)|drew (?:blood|labs)"
    r"|urine (?:test|sample)|urinalysis|metabolic panel|lipid panel"
    r"|cholesterol test|thyroid test)\b", re.I)

_REFERRAL_WORDS = re.compile(
    r"\b(referral|referred|refer(?:ring|s)? (?:me|you|her|him|them|us) to"
    r"|sent (?:me|her|him|them|us) to (?:a|an|the) [a-z]+ist)\b", re.I)

# What is mentioned -> (id, pattern, what to ask for, where it would be on file,
# imaging modality codes, words that mark a stored document as the report).
_PROCEDURES = (
    ("ultrasound", re.compile(r"\b(ultrasounds?|sonograms?|echocardiograms?)\b", re.I),
     "Ultrasound: the pictures and the report", "imaging", ("US",), ()),
    ("xray", re.compile(r"\bx[- ]?rays?\b", re.I),
     "X-ray: the pictures and the report", "imaging", ("CR", "DX", "RF", "XA"), ()),
    ("ct", re.compile(r"\b(?:ct|cat)[ -]?scans?\b|\bct\b", re.I),
     "CT scan: the pictures and the report", "imaging", ("CT",), ()),
    ("mri", re.compile(r"\bmris?\b|\bmagnetic resonance\b", re.I),
     "MRI: the pictures and the report", "imaging", ("MR",), ()),
    ("mammogram", re.compile(r"\bmammogra(?:ms?|phy)\b", re.I),
     "Mammogram: the pictures and the report", "imaging", ("MG",), ()),
    ("pet", re.compile(r"\bpet(?:[ /-]ct)? scans?\b", re.I),
     "PET scan: the pictures and the report", "imaging", ("PT",), ()),
    ("biopsy", re.compile(r"\bbiops(?:y|ies)\b", re.I),
     "Biopsy: the pathology report", "document", (), ("biopsy", "pathology")),
    ("colonoscopy", re.compile(r"\bcolonoscop(?:y|ies)\b", re.I),
     "Colonoscopy report", "document", (), ("colonoscopy",)),
    ("endoscopy", re.compile(r"\bendoscop(?:y|ies)\b", re.I),
     "Endoscopy report", "document", (), ("endoscopy",)),
    ("surgery", re.compile(r"\b(surgery|surgeries|operation|operated)\b", re.I),
     "Operative report (the surgeon's report of the operation)", "document", (),
     ("operative", "surgery", "operation", "op note")),
    ("ekg", re.compile(r"\b(ekgs?|ecgs?|electrocardiograms?)\b", re.I),
     "EKG: the tracing and the report", "document", (), ("ekg", "ecg", "electrocardiogram")),
    ("stress_test", re.compile(r"\bstress tests?\b", re.I),
     "Stress test report", "document", (), ("stress test",)),
)

_MODALITY_WORDS = {
    "CT": "CT scan", "MR": "MRI", "US": "ultrasound", "CR": "X-ray", "DX": "X-ray",
    "MG": "mammogram", "PT": "PET scan", "NM": "nuclear medicine scan",
    "XA": "X-ray angiogram", "RF": "X-ray (fluoroscopy)",
}

MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")


def long_date(iso: str) -> str:
    """"2026-03-04" -> "March 4, 2026" (the way a letter writes a date)."""
    d = _day(iso)
    if d is None:
        return ""
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}"


def _day(value) -> _date | None:
    if not isinstance(value, str) or not _DATE.match(value):
        return None
    try:
        return _date.fromisoformat(value[:10])
    except ValueError:
        return None


def _days_between(a, b) -> int | None:
    """b minus a in days; None when either is not a date."""
    da, db = _day(a), _day(b)
    if da is None or db is None:
        return None
    return (db - da).days


def gap_key(kind: str, *parts) -> str:
    """A stable id for one gap: the coarse kind plus a digest of what it points
    at. The digest keeps clinical words (the name of a procedure) out of the
    plain-text column the key is stored in."""
    raw = "\x1f".join(str(p) for p in parts)
    return f"{kind}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


def holder_key(name: str) -> str:
    """Two spellings of one holder ("Example Clinic", " example  clinic.")
    group together."""
    return re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).strip()


def _people_by_id(snapshot) -> dict:
    return {p.get("id"): p for p in snapshot.get("people") or [] if p.get("id")}


def _unread(snapshot) -> set:
    """The cards sources.collect could not read (see the snapshot shape)."""
    return set(snapshot.get("unreadable") or ())


def visit_holder(visit: dict, people: dict) -> str:
    """Who holds a visit's records: the clinic or hospital named on the visit,
    else the linked care-team person's organisation or name, else the person
    seen. Empty when the visit names nobody."""
    facility = str(visit.get("facility") or "").strip()
    if facility:
        return facility
    person = people.get(visit.get("provider_contact_id") or "")
    if person:
        return str(person.get("org") or person.get("name") or "").strip()
    return str(visit.get("provider") or "").strip()


def self_logged(visit: dict, people: dict) -> bool:
    """An entry the person wrote for themself in Visits (a symptom, how a day
    went): it names no place, no clinician and no care-team person. Nobody
    was seen, so no clinic holds a note of it and there is none to request."""
    return not visit_holder(visit, people)


def _visit_text(visit: dict) -> str:
    parts = [visit.get("reason"), visit.get("summary")]
    parts += list(visit.get("followups") or [])
    return "\n".join(str(p) for p in parts if p)


def _visit_near(visits, when, people, slack=SAME_DAY_SLACK) -> dict | None:
    for v in visits:
        gap = _days_between(v.get("visit_date"), when)
        if gap is not None and abs(gap) <= slack and visit_holder(v, people):
            return v
    return None


def _gap(kind, parts, *, what, line, holder, date, why, card, ref_id) -> dict:
    return {
        "key": gap_key(kind, *parts),
        "kind": kind,
        "origin": "auto",
        "what": what,
        "line": line,
        "holder": holder,
        "holder_key": holder_key(holder),
        "date": date or "",
        "why": why,
        "source": {"card": card, "id": str(ref_id)},
    }


def _on(iso) -> str:
    text = long_date(iso)
    return f" on {text}" if text else ""


def _seen(visit) -> str:
    who = str(visit.get("provider") or "").strip()
    return f" with {who}" if who else ""


# ------------------------------------------------------------------ rules
def _rule_visit_notes(snapshot, today, people) -> list[dict]:
    """A visit that has happened, with no file attached to it. An entry the
    person logged themself, naming nobody who was seen (a symptom entry), is
    not a visit to a clinic: there is no visit note to ask anyone for."""
    out = []
    for v in snapshot.get("visits") or []:
        when = v.get("visit_date") or ""
        if not _day(when) or when[:10] > today:
            continue
        if int(v.get("n_attachments") or 0) > 0:
            continue
        if self_logged(v, people):
            continue
        out.append(_gap(
            KIND_VISIT_NOTE, (v.get("id"),),
            what="Visit note and after-visit summary",
            line=f"The visit note and after-visit summary for my visit{_on(when)}{_seen(v)}.",
            holder=visit_holder(v, people), date=when[:10],
            why="You logged this visit, but no note or summary from the clinic is attached to it.",
            card="visit", ref_id=v.get("id")))
    return out


def study_label(study: dict) -> str:
    desc = str(study.get("desc") or "").strip()
    if desc:
        return desc
    words = [_MODALITY_WORDS.get(m, "") for m in study.get("modalities") or []]
    name = next((w for w in words if w), "") or "imaging study"
    part = str(study.get("body_part") or "").strip().lower()
    return f"{name} ({part})" if part else name


def _studies_with_a_linked_report(snapshot) -> set:
    """Ids of the studies a stored document was linked to as their report
    (Records confirms a report it read onto its study and keeps the link as
    {card: "imaging", id: <study>, kind: "imaging_report"})."""
    out = set()
    for d in snapshot.get("documents") or []:
        for link in d.get("links") or []:
            if (isinstance(link, dict) and link.get("card") == "imaging"
                    and link.get("kind") == KIND_IMAGING_REPORT and link.get("id")):
                out.add(str(link["id"]))
    return out


def _rule_imaging_reports(snapshot, today, people) -> list[dict]:
    """Pictures on file with no radiologist's report: none checked against
    them in Imaging, and no document in Records linked to them as their
    report."""
    out = []
    if "records" in _unread(snapshot):
        return out              # the report may be linked there
    visits = snapshot.get("visits") or []
    reported = _studies_with_a_linked_report(snapshot)
    for s in snapshot.get("studies") or []:
        if s.get("has_report") or str(s.get("id")) in reported:
            continue
        when = (s.get("study_date") or "")[:10]
        label = study_label(s)
        near = _visit_near(visits, when, people) if when else None
        out.append(_gap(
            KIND_IMAGING_REPORT, (s.get("id"),),
            what=f"Radiologist's report: {label}",
            line=f"The radiologist's written report for my imaging study ({label}){_on(when)}.",
            holder=visit_holder(near, people) if near else "", date=when,
            why="The pictures are in Imaging, but no radiologist's report has been "
                "checked against them there or linked to them in Records.",
            card="imaging", ref_id=s.get("id")))
    return out


def _rule_lab_results(snapshot, today, people) -> list[dict]:
    """A visit whose notes mention a blood draw or lab work, with no lab
    results dated within two weeks of it."""
    out = []
    if "labs" in _unread(snapshot):
        return out
    lab_days = [r.get("date") for r in snapshot.get("lab_reports") or []]
    for v in snapshot.get("visits") or []:
        when = (v.get("visit_date") or "")[:10]
        if not _day(when) or when > today:
            continue
        hit = _LAB_WORDS.search(_visit_text(v))
        if not hit:
            continue
        near = [d for d in lab_days
                if (gap := _days_between(when, d)) is not None
                and abs(gap) <= LAB_WINDOW_DAYS]
        if near:
            continue
        out.append(_gap(
            KIND_LAB_RESULTS, (v.get("id"),),
            what="Lab results from this visit",
            line=f"All laboratory results from tests ordered or collected at or around my visit{_on(when)}{_seen(v)}.",
            holder=visit_holder(v, people), date=when,
            why=f'Your notes for this visit mention "{hit.group(0).lower()}", but no lab '
                "results dated within two weeks of it are in Labs.",
            card="visit", ref_id=v.get("id")))
    return out


def _content_tokens(text: str) -> set:
    """Lowercase content words (4+ letters) of some text, minus words that
    every clinical note carries and so tie nothing together: the referral
    act itself, generic titles and care settings, and generic verbs. A tie
    must come from a word that actually names what is being waited on."""
    stop = {"referred", "referral", "referring", "referrals", "visit", "visits",
            "given", "made", "their", "there", "where", "which", "would",
            "could", "should", "about", "after", "before", "follow", "follows",
            "please", "thank", "thanks", "next", "week", "month", "appt",
            "specialist", "specialists", "clinic", "clinics", "center",
            "centre", "hospital", "hospitals", "doctor", "doctors",
            "provider", "providers", "practice", "practices", "office",
            "offices", "group", "groups", "department", "dept", "staff",
            "talked", "spoke", "discuss", "discussed", "discusses", "review",
            "reviewed", "reviews", "asked", "asking", "wanted", "needed",
            "going", "came", "seen", "noted", "advised", "recommended"}
    words = re.findall(r"[a-z0-9]{4,}", str(text or "").lower())
    return {w for w in words if w not in stop}


def _normalised(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", str(text or "").lower())).strip()


_SENT_SPLIT = re.compile(r"[.!?\n;]+")


def _referral_target_words(text: str) -> set:
    """Content words of the sentences that actually carry the referral: what
    the person was referred to. Words elsewhere in the visit (a symptom that
    motivated it, the outcome of some other problem) name no target and tie
    nothing."""
    out = set()
    for sent in _SENT_SPLIT.split(str(text or "")):
        if _REFERRAL_WORDS.search(sent):
            out |= _content_tokens(sent)
    return out


def _ties(target: set, later_words: set) -> bool:
    """A shared content word, or one stem of the same word (cardiologist /
    cardiology share 'cardiolog'), ties a later visit to the referral's
    target. A stem of 6+ letters is specific enough to be the target itself;
    shorter agreements are accidental."""
    for a in target:
        for b in later_words:
            if a == b:
                return True
            stem = 0
            for x, y in zip(a, b):
                if x != y:
                    break
                stem += 1
            if stem >= 6:
                return True
    return False


def _referral_answered(v: dict, later: dict, people: dict, when: str) -> bool:
    """True when `later` is tied to the referral made at `v`, not merely to a
    later date elsewhere. `later` must fall in the (0, LOOKAHEAD] window after
    the referral. Two ties count:

    - the later visit names the referred-to target: its clinic, provider,
      reason or summary shares a content word with the visit that carries the
      referral ("Referred to a heart specialist." answered by a visit whose
      facility is "Example Heart Center" ties on "heart"); or
    - the later visit's holder is a place the referring visit's own follow-ups
      name ("See Example Cardiology Group on April 2." answered by a visit at
      Example Cardiology Group).

    An attachment on the referring visit, or a later visit at some other place
    with nothing to do with the referral, never answers it."""
    gap = _days_between(when, (later.get("visit_date") or "")[:10])
    if gap is None or gap <= 0 or gap > REFERRAL_LOOKAHEAD_DAYS:
        return False
    there = holder_key(visit_holder(later, people))
    if not there or there == holder_key(visit_holder(v, people)):
        return False
    target = _referral_target_words(_visit_text(v))
    later_words = _content_tokens(
        " ".join(str(later.get(k) or "") for k in ("facility", "provider", "reason", "summary")))
    if _ties(target, later_words):
        return True
    for f in v.get("followups") or []:
        norm = _normalised(f)
        if norm and _normalised(there) in norm:
            return True
    return False


def _rule_referrals(snapshot, today, people) -> list[dict]:
    """A referral mentioned at a visit with nothing tied to it behind it: no
    later visit that names the referred-to target, and no later visit at a
    place the visit's own follow-ups name. An attachment on the referring
    visit proves nothing (it may be any paper), and an unrelated visit
    elsewhere never closes a referral."""
    out = []
    visits = snapshot.get("visits") or []
    for v in visits:
        when = (v.get("visit_date") or "")[:10]
        if not _day(when) or when > today:
            continue
        if not _REFERRAL_WORDS.search(_visit_text(v)):
            continue
        answered = any(_referral_answered(v, later, people, when) for later in visits)
        if answered:
            continue
        out.append(_gap(
            KIND_REFERRAL, (v.get("id"),),
            what="Referral, and the note from the specialist",
            line=f"The referral made at my visit{_on(when)}{_seen(v)}, and any note or "
                 "report sent back by the specialist.",
            holder=visit_holder(v, people), date=when,
            why="Your notes for this visit mention a referral, but no later visit "
                "tied to it is on file.",
            card="visit", ref_id=v.get("id")))
    return out


def _document_matches(snapshot, pattern, words) -> bool:
    for d in snapshot.get("documents") or []:
        text = f"{d.get('label') or ''} {d.get('filename') or ''}".lower()
        if pattern.search(text) or any(w in text for w in words):
            return True
    for it in snapshot.get("items") or []:
        if it.get("kind") == "procedure" and it.get("document_id") \
                and pattern.search(str(it.get("display") or "")):
            return True
    return False


def _rule_procedures(snapshot, today, people) -> list[dict]:
    """A scan, test or operation mentioned at a visit with nothing behind it."""
    out = []
    studies = snapshot.get("studies") or []
    unread = _unread(snapshot)
    for v in snapshot.get("visits") or []:
        when = (v.get("visit_date") or "")[:10]
        if not _day(when) or when > today:
            continue
        text = _visit_text(v)
        for pid, pattern, what, where, modalities, words in _PROCEDURES:
            hit = pattern.search(text)
            if not hit:
                continue
            if ("imaging" if where == "imaging" else "records") in unread:
                continue        # where it would be on file could not be read
            if where == "imaging":
                found = False
                for s in studies:
                    gap = _days_between(when, s.get("study_date"))
                    if gap is None or gap < -SAME_DAY_SLACK or gap > IMAGING_AFTER_DAYS:
                        continue
                    if set(s.get("modalities") or []) & set(modalities):
                        found = True
                        break
                if found:
                    continue
                nothing = "nothing matching it is in Imaging around that date"
            else:
                # a file on the visit, or a stored document named for it, counts
                if int(v.get("n_attachments") or 0) > 0:
                    continue
                if _document_matches(snapshot, pattern, words):
                    continue
                nothing = "no report for it is attached to the visit or stored in Records"
            out.append(_gap(
                KIND_PROCEDURE, (v.get("id"), pid),
                what=what,
                line=f"{what}, as discussed or done at or after my visit{_on(when)}{_seen(v)}.",
                holder=visit_holder(v, people), date=when,
                why=f'Your notes for this visit mention "{hit.group(0).lower()}", but {nothing}.',
                card="visit", ref_id=v.get("id")))
    return out


def _rule_record_documents(snapshot, today, people) -> list[dict]:
    """A procedure on the Records list with no document behind it."""
    out = []
    visits = snapshot.get("visits") or []
    for it in snapshot.get("items") or []:
        if it.get("kind") != "procedure" or it.get("document_id"):
            continue
        if it.get("status") in ("not-done", "entered-in-error", "preparation"):
            continue
        name = str(it.get("display") or "").strip()
        if not name:
            continue
        when = (it.get("effective_dt") or "")[:10]
        if when and when > today:
            continue
        near = _visit_near(visits, when, people) if when else None
        out.append(_gap(
            KIND_RECORD_DOCUMENT, (it.get("id"),),
            what=f"Report for: {name}",
            line=f"The report for this procedure: {name}{_on(when)}.",
            holder=visit_holder(near, people) if near else "", date=when,
            why="This procedure is on your Records list with no document behind it.",
            card="records", ref_id=it.get("id")))
    return out


def _rule_prescriber_notes(snapshot, today, people) -> list[dict]:
    """A medicine with a named prescriber and no visit with them on file."""
    out = []
    if "visit" in _unread(snapshot):
        return out              # a visit with them may be on file
    seen_with = {v.get("provider_contact_id") for v in snapshot.get("visits") or []
                 if v.get("provider_contact_id")}
    asked = set()
    for m in snapshot.get("meds") or []:
        pid = m.get("prescriber_id") or ""
        person = people.get(pid)
        name = str(m.get("name") or "").strip()
        if not person or not name or pid in seen_with or pid in asked:
            continue
        asked.add(pid)
        who = str(person.get("name") or "").strip()
        holder = str(person.get("org") or who).strip()
        when = (m.get("start_day") or "")[:10]
        out.append(_gap(
            KIND_PRESCRIBER_NOTES, (pid,),
            what=f"Visit notes from {who or 'the prescriber'}",
            line=f"The visit notes and medication list from {who or 'my prescriber'}"
                 f", who prescribed {name} for me"
                 + (f" (started {long_date(when)})." if long_date(when) else "."),
            holder=holder, date=when,
            why=f"Your medication list names {who or 'this person'} as the prescriber of "
                f"{name}, but no visit with them is on file.",
            card="meds", ref_id=m.get("id")))
    return out


RULES = (
    _rule_visit_notes, _rule_imaging_reports, _rule_lab_results, _rule_referrals,
    _rule_procedures, _rule_record_documents, _rule_prescriber_notes,
)
_KIND_ORDER = {k: i for i, k in enumerate(KINDS)}

NOTE = ("\"Missing\" means BALM could not find it here. It never means a test "
        "was not done, or that anything is wrong.")


def find_gaps(snapshot: dict, today: str) -> list[dict]:
    """Every rule over one snapshot: newest first, at most MAX_GAPS."""
    snapshot = snapshot or {}
    people = _people_by_id(snapshot)
    found: dict[str, dict] = {}
    for rule in RULES:
        for gap in rule(snapshot, today, people):
            found.setdefault(gap["key"], gap)
    ordered = sorted(found.values(),
                     key=lambda g: (g["date"] or "0000", -_KIND_ORDER[g["kind"]], g["key"]),
                     reverse=True)
    return ordered[:MAX_GAPS]


def by_holder(gaps: list[dict]) -> list[dict]:
    """Group gaps by who holds them, biggest group first; gaps with no holder
    named come last under an empty name."""
    groups: dict[str, dict] = {}
    for g in gaps:
        key = g.get("holder_key") or ""
        grp = groups.setdefault(key, {"holder": g.get("holder") or "", "holder_key": key,
                                      "gaps": []})
        grp["gaps"].append(g)
    return sorted(groups.values(),
                  key=lambda grp: (grp["holder_key"] == "", -len(grp["gaps"]), grp["holder_key"]))
