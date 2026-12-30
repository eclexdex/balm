"""balm.lanes.account.engine — pure view-model library (no Starlette imports).

Everything here is data-in/data-out so unit tests need no harness:

- ACTION_LABELS / label_for: human-readable action names + categories.
- resolve_actor: actor display names (self / clinician / admin / system / deleted).
- collapse_own: consecutive own-action runs collapsed into group entries.
- history_view: the "who touched my data" page model over audit.for_subject rows.
- CONSENT_TEXTS: plain-language, versioned consent screen texts per scope.
- account_summary / card rows: the General Account card summary.
- export_status_view: data-export job status view (download-once aware).
"""
from __future__ import annotations

from typing import Callable

from balm.core import consent as consent_mod

# --------------------------------------------------------------------- labels
ACTION_LABELS: dict[str, str] = {
    # auth / session
    "auth.login_ok": "Signed in",
    "auth.login_fail": "Failed sign-in attempt",
    "auth.totp_fail": "Wrong sign-in code",
    "auth.code_locked": "Sign-in paused after too many wrong codes",
    "auth.recovery_use": "Signed in with a recovery code",
    "auth.session_start": "Session started",
    "auth.logout": "Signed out",
    "auth.invite_create": "Invite created",
    "auth.invite_accept": "Invite accepted — account created",
    "auth.enroll": "Two-factor authentication set up",
    "auth.enroll_fail": "Two-factor setup code rejected",
    "auth.reset": "Password reset via link",
    "auth.reset_reject": "Password reset refused",
    "auth.invite_reject": "Invite not accepted — a rule was not met",
    "auth.notice_seen": "Sign-in notice read",
    # recovery by the operator on the server, when password, authenticator and
    # recovery codes are all lost (security review H1)
    "operator.account_recovery": "Sign-in reset by the operator of this server",
    "account.delete_reapplied": "Account deletion applied again after a restore",
    # consent
    "consent.allow": "Consent allowed",
    "consent.revoke": "Consent withdrawn",
    # account self-service
    "account.profile_update": "Profile updated",
    "account.password_change": "Password changed",
    "account.totp_reenroll": "Two-factor app change started",
    "account.recovery_regen": "Recovery codes regenerated",
    "account.reauth_locked": "Password and code checks paused after too many wrong tries",
    "account.session_revoke": "Session revoked",
    "account.export_start": "Data export started",
    "account.export_download": "Data export downloaded",
    "account.delete": "Account deleted",
    # admin actions on a person's data
    "admin.set_role": "Role changed by an administrator",
    "admin.disable_user": "Account disabled by an administrator",
    "admin.enable_user": "Account enabled by an administrator",
    "admin.reset_totp": "Two-factor reset by an administrator",
    "admin.revoke_sessions": "Sessions revoked by an administrator",
    "admin.reset_link": "Password-reset link issued by an administrator",
    "admin.invite_revoke": "Invite revoked by an administrator",
    "admin.audit_verify": "Audit chain verified by an administrator",
    "admin.cards_offer": "Card offering changed by an administrator",
    # home / anchor / ai
    "home.layout_set": "Home layout changed",
    "anchor.created": "Audit log anchored",
    "anchor.broadcast": "Anchor transaction broadcast",
    "ai.call": "AI assistance used",
    # getting started (the first sign-in screens, questions and setup). One
    # row is written for every reply in the questions, whatever it was.
    "onboard.advance": "Moved on to the next part of getting started",
    "onboard.step": "Moved to another getting-started screen",
    "onboard.skip": "Rest of getting started skipped",
    "onboard.consult_start": "Getting-started questions started",
    "onboard.turn": "Getting-started question answered, skipped or revisited",
    "onboard.consult_done": "Getting-started questions finished",
    "onboard.asr": "AI asked to turn a spoken answer into words",
    "onboard.tts": "AI asked to read a reply aloud",
    "onboard.keep": "Getting-started answers kept or left out",
    "onboard.read": "Getting-started answers read into entries to keep",
    "onboard.tuned": "Setup applied from your getting-started answers",
    "onboard.undo": "Getting-started setup undone",
    # medical literature lookups (made for Labs, DNA/RNA, Library and the
    # Literature team; a team review writes its row when it ends, whether it
    # finished, was stopped, failed or was only saved)
    "lit.search": "Medical literature searched",
    "lit.similar": "Similar published papers looked up",
    "lit.doc": "Published paper looked up",
    "lit.cite": "Citation for a published paper looked up",
    "lit.stats": "Size of the medical literature index checked",
    "lit.team_answer": "Literature team review ended",
    "lit.team_delete": "Literature team review deleted",
    # medications
    "meds.add": "Medicine added",
    "meds.update": "Medicine details changed",
    "meds.stop": "Medicine marked as stopped",
    "meds.restart": "Medicine restarted",
    "meds.delete": "Medicine deleted",
    "meds.checkin": "Medicine marked as taken",
    "meds.checkin_undo": "Taken mark removed from a medicine",
    "meds.export": "Medicine list or taken record downloaded",
    # medicine interaction check (medicine names only ever leave; see the
    # meds_web_lookup consent text)
    "meds.interactions_start": "Medicine interaction check started",
    "meds.interactions": "Medicine interaction check finished",
    "web.search": "Medicine names searched on the web",
    "web.fetch": "Medicine name looked up in a public drug-information source",
    # records (the list of conditions, allergies, vaccines and procedures,
    # and the stored documents with the entries read from them)
    "ask.context": "Searched for mentions in your records",
    "helper.cortex": "Looked up permitted sources in Helper",
    "swarm.suggest": "Suggested evidence for a review",
    "ask.visit_clip": "Transcribed an appointment clip locally",
    "ask.cortex": "Searched your sources with Cortex",
    "ask.workspace": "Opened or updated a personal workspace",
    "records.atlas_view": "Opened your Atlas library",
    "records.atlas_edit": "Changed your Atlas library",
    "records.atlas_export": "Exported Atlas notes",
    "records.atlas_import": "Imported Atlas notes",
    "records.atlas_semantic": "Used Atlas search or managed its index",
    "records.item_add": "Health record item added",
    "records.item_update": "Health record item changed",
    "records.item_delete": "Health record item deleted",
    "records.fhir_import": "Health record file imported",
    "records.export": "Health record items downloaded",
    "records.document_add": "Document added",
    "records.document_view": "Document opened",
    "records.document_update": "Document renamed",
    "records.document_delete": "Document deleted",
    "records.ocr_request": "Asked for a document to be read as a lab report",
    "records.read_request": "Document reading started",
    "records.document_read": "Document reading finished",
    "records.text_read": "Text of a stored document read by BALM (no AI)",
    "records.search": "Documents searched",
    "records.proposal_confirm": "Entry read from a document confirmed",
    "records.proposal_dismiss": "Entry read from a document dismissed",
    # labs
    "labs.upload": "Lab report uploaded",
    "labs.retry": "Lab report sent to be read again",
    "labs.manual_add": "Lab results entered by hand",
    "labs.extract": "Lab report reading finished",
    "labs.view": "Lab report opened",
    "labs.report_delete": "Lab report deleted",
    "labs.confirm": "Lab result confirmed",
    "labs.correct": "Lab result corrected",
    "labs.explain": "AI explanation of a lab result written",
    "labs.fhir_export": "Lab results downloaded",
    "labs.prefs_set": "Sex and birth year saved for lab ranges",
    "labs.export_account": "Lab results added to a data export",
    # visits
    "visit.create": "Visit added",
    "visit.update": "Visit details changed",
    "visit.delete": "Visit deleted",
    "visit.attach": "File attached to a visit",
    "visit.download": "Visit attachment downloaded",
    "visit.detach": "Visit attachment deleted",
    "visit.followup_add": "Follow-up added to a visit",
    "visit.followup_done": "Visit follow-up marked as done",
    "visit.followup_reopen": "Visit follow-up reopened",
    "visit.followup_delete": "Visit follow-up deleted",
    # care team (BALM sends nothing itself: a pack is handed over by the
    # person, who then records that here)
    "careteam.person_add": "Person added to your care team",
    "careteam.person_update": "Details of a care team person changed",
    "careteam.person_delete": "Person removed from your care team",
    "careteam.allow_add": "Sharing with a care team person allowed",
    "careteam.allow_revoke": "Sharing with a care team person withdrawn",
    "careteam.allow_extend": "Sharing with a care team person extended",
    "careteam.pack_prepare": "Records pack prepared for a care team person",
    "careteam.pack_delivered": "Records pack marked as handed over",
    # library
    "library.save": "Reference saved to your library",
    "library.update": "Saved reference changed",
    "library.delete": "Reference removed from your library",
    "library.note_add": "Note added to a saved reference",
    "library.note_update": "Note on a saved reference changed",
    "library.note_delete": "Note on a saved reference deleted",
    "library.export": "Reference list downloaded",
    # trials (the trial list itself is loaded by an administrator)
    "trials.ingest": "Trial list on this server updated by an administrator",
    "trials.gist": "AI asked to explain a trial in plain words",
    "trials.save": "Trial saved to your list",
    "trials.note": "Note on a saved trial changed",
    "trials.unsave": "Trial removed from your list",
    "trials.case_link": "Saved trial attached to a case",
    "trials.case_unlink": "Saved trial detached from a case",
    "trials.export": "Saved trials downloaded",
    # DNA/RNA
    "genomics.upload": "Genetic data file uploaded",
    "genomics.ingest": "Genetic data file read",
    "genomics.delete_file": "Genetic data file deleted",
    "genomics.view": "Genetic variants viewed",
    "genomics.pgx_run": "Report on genes and medicine response made",
    "genomics.pgx_delete": "Report on genes and medicine response deleted",
    "genomics.rna_upload": "RNA dataset uploaded",
    "genomics.rna_compare": "RNA comparison made",
    "genomics.rna_compare_delete": "RNA comparison deleted",
    "genomics.rna_delete": "RNA dataset deleted",
    "genomics.explain": "AI asked to explain a genetic finding",
    "genomics.export": "Genetic data downloaded or added to a data export",
    # imaging. imaging.ai_read is written twice for one read: when the person
    # asks for it and when it is done, so its label has to cover both.
    "imaging.upload": "Scan files uploaded",
    "imaging.ingest": "Scan added from uploaded files",
    "imaging.view": "Scan opened",
    "imaging.frame": "Scan picture viewed",
    "imaging.study_delete": "Scan deleted",
    "imaging.ai_read": "AI read of a scan started or finished",
    "imaging.concordance": "AI compared a radiologist report with its draft for a scan",
    "imaging.note": "Note added to a scan",
    "imaging.note_delete": "Scan note deleted",
    "imaging.draft_reviewed": "AI draft for a scan marked as reviewed",
    "imaging.export": "Scan downloaded with the name removed",
    "imaging.context_read": "Records from one of your cards read for an AI read of a scan",
    "imaging.leftovers_removed": "Leftover scan files from a failed upload removed",
    # insights (trends in lab results)
    "insights.run": "Analysis of your lab trends run",
    "insights.resolve": "Lab trend finding marked as handled",
    "insights.reopen": "Lab trend finding reopened",
    "insights.explain": "AI explanation of a lab trend written",
    "insights.explain_delete": "AI explanation of a lab trend deleted",
    # care watch (the sample items exist on development servers only)
    "watch.create": "Care watch item added",
    "watch.update": "Care watch item changed",
    "watch.delete": "Care watch item deleted",
    "watch.done": "Care watch item marked as done",
    "watch.event_delete": "Done entry removed from a care watch item",
    "watch.snooze": "Care watch item snoozed",
    "watch.demo_seed": "Sample care watch items added on a test server",
    # timeline (the clean-up is a one-time job the operator runs on the server:
    # it removes entries whose record was deleted before deleting did that)
    "timeline.export": "Timeline downloaded",
    "timeline.orphan_sweep": "Leftover timeline entries removed by the operator of this server",
    # advocacy (asking a hospital or clinic for records, or to amend one)
    "advocacy.gap_add": "Missing record added to your list",
    "advocacy.gap_dismiss": "Missing record marked as one you already have",
    "advocacy.gap_restore": "Dismissed missing record put back on your list",
    "advocacy.gap_delete": "Missing record removed from your list",
    "advocacy.profile_save": "Sender details for letters saved",
    "advocacy.profile_clear": "Saved sender details for letters deleted",
    "advocacy.request_create": "Records or amendment request drafted",
    "advocacy.request_update": "Records or amendment request changed",
    "advocacy.request_delete": "Records or amendment request deleted",
    "advocacy.request_sent": "Records or amendment request marked as sent",
    "advocacy.extension": "Extension on a records or amendment request noted or undone",
    "advocacy.status": "Status of a records or amendment request changed",
    "advocacy.item_received": "Requested record marked as received or not received",
    "advocacy.note_add": "Note added to a records or amendment request",
    "advocacy.letter": "Letter drafted for a records or amendment request",
    "advocacy.letter_edit": "Letter for a records or amendment request edited",
    "advocacy.letter_download": "Letter for a records or amendment request downloaded",
    # ask
    "ask.question": "Question asked on the Ask card",
    "helper.chat": "Chatted with the BALM helper",
    "helper.thread_delete": "Deleted a saved helper chat",
    "helper.support_request": "Asked BALM support for help",
    "helper.support_inbox": "Read the support inbox (admin)",
    "helper.support_reply": "Answered a support request (admin)",
    "helper.support_delete": "Withdrew a support request",
    "ask.delete_thread": "Ask conversation deleted",
    "ask.delete_turn": "Ask question and its answer deleted",
    "ask.clear": "All Ask questions and answers deleted",
    # cases
    "case.create": "Case opened",
    "case.update": "Case details changed",
    "case.status": "Case status changed",
    "case.step": "Case step marked or its note saved",
    "case.step_auto": "Case step handed back to BALM",
    "case.records_add": "Records added to a case",
    "case.records_set_aside": "Records set aside as not part of a case",
    "case.plan_approve": "Reading plan for a case approved",
    "case.review_link": "Swarm review linked to a case",
    "case.offer_set_aside": "Case suggestion put aside or brought back",
    "case.link_add": "Record linked to a case step",
    "case.link_delete": "Record unlinked from a case",
    "case.note_add": "Note added to a case",
    "case.note_update": "Case note put on or taken off the doctor sheet",
    "case.note_delete": "Case note deleted",
    "case.sheet_build": "Doctor sheet drafted",
    "case.sheet_edit": "Line on a doctor sheet changed",
    "case.sheet_tighten": "AI asked to shorten the wording of a doctor sheet",
    "case.sheet_print": "Doctor sheet downloaded for printing",
    "case.sheet_release": "Doctor sheet released",
    "case.delete": "Case deleted",
    "case.sheet_delete": "Draft doctor sheet deleted",
    # interview
    "interview.create": "Interview started",
    "interview.ask": "Interview question asked",
    "interview.answer": "Interview question answered",
    "interview.finish": "Interview finished",
    "interview.export": "Interview downloaded",
    "interview.link_case": "Interview linked to a case",
    "interview.unlink_case": "Interview unlinked from a case",
    # sharing one interview with one named clinician (security review M1)
    "interview.share_allow": "Interview shared with a named clinician",
    "interview.share_revoke": "Interview sharing stopped",
    "interview.share_code_new": "Sharing code made or replaced",
    "interview.shared_read": "A clinician you shared with read an interview",
    "interview.shared_export": "A clinician you shared with downloaded an interview",
    "interview.shared_note": "A clinician you shared with added a note to an interview",
    "interview.shared_close": "A clinician you shared with closed an interview",
    # swarm review
    "swarm.create": "Swarm review by AI reviewers started",
    "swarm.variant": "Started a separate comparison review",
    "swarm.release": "Swarm review released",
    "swarm.discard": "Swarm review discarded",
    "swarm.export": "Swarm review downloaded",
    "swarm.content_read": "Records from one of your cards read for a Swarm review",
    # proof & integrity
    "proof.proof_download": "Proof for one history entry downloaded",
    "proof.pack_start": "Evidence pack requested",
    "proof.pack_ready": "Evidence pack ready",
    "proof.pack_download": "Evidence pack downloaded",
    "proof.pack_delete": "Evidence pack deleted",
    # server upkeep (written only in the made-up account of a restore drill)
    "fixture.created": "Test entry written during a restore drill",
}


def label_for(action: str) -> str:
    """Human label; unknown actions get a stable prettified fallback."""
    if action in ACTION_LABELS:
        return ACTION_LABELS[action]
    a, _, verb = (action or "unknown").partition(".")
    if not verb:
        return (a or "unknown").replace("_", " ").strip().title() or "Unknown"
    return f"{a.replace('_', ' ').strip().title()} · {verb.replace('_', ' ').strip()}"


def category_for(action: str) -> str:
    """Category = the action's first token (auth, account, consent, admin, ...)."""
    return (action or "unknown").partition(".")[0] or "unknown"


CATEGORIES = (
    "account", "admin", "ai", "anchor", "auth", "consent", "home",
)


# ------------------------------------------------------ what an entry touched
# Under each entry the access history says what the action touched. The audit
# row holds a type word for that ("records_item", "advocacy_gap", "lane"); a
# person reads the phrase below instead, and never the word. Every target
# type the product can write (balm.core.audit_fields.REGISTRY) has a phrase
# (tests/lanes/account/test_account_engine.py); a type with none shows nothing.
TARGET_WORDS: dict[str, str] = {
    "advocacy_gap": "a missing-record entry",
    "advocacy_letter": "a request letter",
    "advocacy_profile": "your sender details for letters",
    "advocacy_request": "a records request",
    "ask_history": "your Ask questions and answers",
    "ask_thread": "an Ask conversation",
    "ask_turn": "an Ask question",
    "helper_thread": "a saved helper chat",
    "helper_support": "a support request",
    "audit_seq": "an entry of this history",
    "blob": "a stored file",
    "case": "a case",
    "case_link": "a trial attached to a case",
    "catalog": "the trial list on this server",
    "consent": "a consent",
    "draft": "an AI draft for a scan",
    "followup": "a visit follow-up",
    "genomics_file": "a DNA or RNA file",
    "genomics_pgx": "a report on genes and medicine response",
    "genomics_pgx_reports": "your reports on genes and medicine response",
    "genomics_rna_cmp": "an RNA comparison",
    "genomics_rna_set": "an RNA dataset",
    "genomics_variant": "a genetic variant",
    "genomics_variants": "your genetic variants",
    "allow": "a sharing permission",
    "insights_explain": "an explanation of a lab trend",
    "insights_flag": "a lab trend finding",
    "insights_run": "an analysis of your lab trends",
    "instance": "a scan picture",
    "interview": "an interview",
    "invite": "an invite",
    "item": "a reference in your library",
    "job": "a task BALM ran for you",
    "labs": "your lab results",
    "labs_fact": "a lab value",
    "labs_report": "a lab report",
    "lane": "one of your cards",
    "library": "your library",
    "litteam": "a Literature team review",
    "med": "a medicine",
    "meds": "your medicine list",
    "note": "a note",
    "onboard_consult": "your getting-started questions",
    "pack": "a records pack",
    "person": "a care team person",
    "records": "your records",
    "records_document": "a stored document",
    "records_item": "a record",
    "saved": "a saved trial",
    "session": "a sign-in session",
    "sheet": "a doctor sheet",
    "study": "a scan",
    "swarm_run": "a Swarm review",
    "timeline": "your timeline",
    "user": "an account",
    "visit": "a visit",
    "watch_item": "a care watch item",
    "watch_lane": "your care watch items",
}
# The name of each card, for an entry that touched a card as a whole (target
# type "lane": its id is the card's code).
CARD_WORDS: dict[str, str] = {
    "account": "Account", "advocacy": "Advocacy", "anchor": "Anchors", "ask": "Ask",
    "careteam": "Care team", "case": "Cases", "genomics": "DNA/RNA", "imaging": "Imaging",
    "insights": "Insights", "interview": "Interview", "labs": "Labs", "library": "Library",
    "meds": "Medications", "proof": "Proof", "records": "Records", "swarm": "Swarm review",
    "timeline": "Timeline", "trials": "Trials", "visit": "Visits", "watch": "Care watch",
}


def target_words(target_type, target_id=None) -> str:
    """What an entry touched, as a plain phrase ("a record", "the Labs card").
    "" for a type that has no phrase: the page then shows nothing, never the
    type word. A card and a consent are named (their id is a fixed code);
    nothing else in the phrase comes from the id."""
    kind = str(target_type or "")
    if kind == "lane":
        card = CARD_WORDS.get(str(target_id or ""))
        return f"the {card} card" if card else TARGET_WORDS["lane"]
    if kind == "consent":
        title = (CONSENT_TEXTS.get(str(target_id or "")) or {}).get("title")
        return f"the consent “{title}”" if title else TARGET_WORDS["consent"]
    return TARGET_WORDS.get(kind, "")


# --------------------------------------------------------------------- actors
def resolve_actor(
    actor_id: str | None,
    *,
    subject_user_id: str,
    lookup: Callable[[str], dict | None],
) -> dict:
    """Display model for who performed an action.

    lookup(actor_id) -> {"display_name", "role", "disabled"} | None.
    Own actions collapse to kind "self" ("You"); clinicians/admins get their
    display name + role; deleted accounts never leak emails.
    """
    if actor_id is None:
        return {"kind": "system", "display": "BALM system", "role": "system"}
    if actor_id == subject_user_id:
        return {"kind": "self", "display": "You", "role": "self"}
    row = lookup(actor_id)
    if row is None:
        return {"kind": "deleted", "display": "Deleted account", "role": "unknown"}
    role = row.get("role") or "member"
    kind = role if role in ("clinician", "admin") else "other"
    return {"kind": kind, "display": row.get("display_name") or "BALM user", "role": role}


# ------------------------------------------------------------------ collapse
COLLAPSE_MIN = 3  # a run of >= COLLAPSE_MIN consecutive own actions collapses


def collapse_own(events: list[dict], *, min_run: int = COLLAPSE_MIN) -> list[dict]:
    """Collapse consecutive own-action events into one group entry.

    Never collapses a non-self event; a group keeps its items so the page can
    expand it without another request.
    """
    out: list[dict] = []
    run: list[dict] = []

    def flush() -> None:
        if not run:
            return
        if len(run) >= min_run:
            out.append({
                "type": "group",
                "count": len(run),
                "items": list(run),
                "from_ts": run[-1]["ts"],
                "to_ts": run[0]["ts"],
            })
        else:
            out.extend(run)
        run.clear()

    for ev in events:
        if ev["actor"]["kind"] == "self":
            run.append(ev)
        else:
            flush()
            out.append(ev)
    flush()
    return out


# ------------------------------------------------------------- history view
def history_view(
    rows: list[dict],
    *,
    user_id: str,
    lookup: Callable[[str], dict | None],
    limit: int,
    fetched: int,
    before_seq: int | None,
    filters: dict,
    collapse: bool = True,
) -> dict:
    """Build the full "who touched my data" page model from audit.for_subject
    rows (already newest-first)."""
    events = []
    for r in rows:
        actor = resolve_actor(r.get("actor_id"), subject_user_id=user_id,
                              lookup=lookup)
        events.append({
            "type": "event",
            "seq": r["seq"],
            "ts": r["ts"],
            "action": r["action"],
            "label": label_for(r["action"]),
            "category": category_for(r["action"]),
            "actor": actor,
            "target_type": r.get("target_type"),
            "target_id": r.get("target_id"),
            # what it touched, in plain words: the page shows this, never the type
            "target_words": target_words(r.get("target_type"), r.get("target_id")),
            "meta": r.get("meta") or {},
            "hash": r.get("hash"),
            "proof_href": f"/api/account/history/{r['seq']}/proof",
        })
    own_collapsed = 0
    if collapse:
        grouped = collapse_own(events)
        own_collapsed = sum(g["count"] for g in grouped if g["type"] == "group")
    else:
        grouped = events
    has_more = fetched > limit
    next_before = rows[limit - 1]["seq"] if has_more and limit >= 1 and len(rows) >= limit else None
    return {
        "events": grouped,
        "own_actions_collapsed": own_collapsed,
        "page": {
            "limit": limit,
            "before_seq": before_seq,
            "has_more": has_more,
            "next_before_seq": next_before,
        },
        "filters": {
            "actor": filters.get("actor", "all"),
            "category": filters.get("category"),
            "q": filters.get("q"),
        },
        "categories": list(CATEGORIES),
    }


def apply_filters(rows: list[dict], *, user_id: str, actor: str,
                  category: str | None, q: str | None) -> list[dict]:
    """Server-side filters on audit rows (before view-building)."""
    out = rows
    if actor == "self":
        out = [r for r in out if r.get("actor_id") == user_id]
    elif actor == "others":
        out = [r for r in out if r.get("actor_id") != user_id]
    if category:
        out = [r for r in out if category_for(r["action"]) == category]
    if q:
        needle = q.lower()
        out = [
            r for r in out
            if needle in r["action"].lower() or needle in label_for(r["action"]).lower()
        ]
    return out


# -------------------------------------------------------------- consent text
# v3 (2026-11-09): the Swarm review text describes the adaptive roster (the
# reviewers are chosen per question from the records in it); v2 still named
# the old fixed five-seat panel.
# v5 (2026-11-10): new scope meds_web_lookup (the Medications interaction
# check may send medicine names, and nothing else, to outside sources).
# v6 (2026-11-10): the Literature team runs under "literature" and
# "ai_processing" (it used to ask for "swarm" as well, the consent for AI
# reviewers reading a person's own records, which it never does). Both texts
# now say what the team does and that it never reads the person's records.
# v7 (2026-11-10): the Ask card. It answers a question the person types from
# their own records, under "ai_processing" (the AI writes the answer) and
# "swarm" (the consent under which a card reads across the other cards); both
# texts now say so. The Swarm text also says the image read is given reports
# stored as documents in Records (imaging context.gather reads them now).
# v8 (2026-11-10, security review): two texts said things the product did not
# do. "ai_processing" said the AI "runs on this server only": the models run on
# the operator's other computers on the same private network, so the text now
# says that, and says no outside company receives anything. "share_clinician"
# promised "a clinician you invited" and "every look is written to your access
# history" while any clinician-role account could read a shared interview
# unrecorded; sharing is now one interview to one named clinician for a stated
# time (ERRATA, interview sharing), and the text describes exactly that.
CONSENT_TEXT_VERSION = 8


CONSENT_TEXTS: dict[str, dict] = {
    "store": {
        "scope": "store",
        "title": "Keep my records in BALM",
        "plain": (
            "BALM stores the imaging, lab, genomic and note files you upload, "
            "encrypted with a key that never leaves this server. When you "
            "store a document, BALM also reads its text on this server, "
            "without the AI, so that you can search it and your other cards "
            "can use what it says. This is the "
            "foundation consent: without it BALM cannot accept anything new."
        ),
        "allows": "Uploading and storing new records in your account.",
        "stops": (
            "No new uploads of any kind. Everything already stored stays "
            "encrypted where it is until you export or delete your account."
        ),
        "default": True,
    },
    "ai_processing": {
        "scope": "ai_processing",
        "title": "Let the built-in AI help read my records",
        "plain": (
            "The AI runs on the operator's own models, on the operator's own "
            "computers. Those computers are on the same private network as "
            "this server; they are not this server. What the AI reads is sent "
            "to them over that private network, and they are set up not to "
            "keep it. No outside company or cloud service receives any of it. "
            "It can help summarise and explain your imaging, labs and "
            "genomics. On the Ask "
            "card the same AI writes the answer to a question you type, using "
            "only what your own records say; Ask also needs the Swarm review "
            "permission, because it looks across all your cards. The same AI "
            "runs the Literature team, whose reviewers read published papers "
            "to answer a question you type; they never see your records."
        ),
        "allows": (
            "Draft explanations, summaries and read assistance on your data, "
            "answers on the Ask card, and the reviewers of the Literature team."
        ),
        "stops": (
            "All AI assistance turns off with a clear 'unavailable' message — "
            "it never silently pretends to work. Your records are untouched."
        ),
        "default": False,
    },
    "literature": {
        "scope": "literature",
        "title": "Search medical literature for my questions",
        "plain": (
            "BALM can search a medical-literature index to attach published, "
            "peer-reviewed references to your results and variants so you can "
            "check where a statement comes from. It is also what the "
            "Literature team reads. When you ask the team a question, BALM "
            "searches the index only for the medical topics it recognises in "
            "your question, never for the question as you typed it and never "
            "for anything in your records. A team of AI reviewers then reads "
            "the papers that were found and answers from those papers alone. "
            "The team also needs the built-in AI to be switched on."
        ),
        "allows": (
            "Literature searches and citations attached to your records, and "
            "Literature team reviews of published papers."
        ),
        "stops": (
            "Literature lookups are hidden; nothing further is searched. The "
            "Literature team cannot start a review. Past reviews stay readable."
        ),
        "default": False,
    },
    "swarm": {
        "scope": "swarm",
        "title": "Run a Swarm review of my records",
        "plain": (
            "When you ask a question, BALM seats a small team of AI reviewers "
            "chosen to fit the records you include. A reviewer only joins when "
            "there is something for it to read: an imaging reader when there "
            "are scans, a lab reader when there are lab results, and so on. A "
            "skeptic and an evidence grader always take part. A referee then "
            "combines their answers, each tied to the record it came from, "
            "into one draft. The draft stays held until you release it; "
            "nothing is final until you say so. With this on, the AI image "
            "read is also given a short summary of your own record (nearby "
            "visits, conditions and medicines, and reports you stored as "
            "documents in Records), so it reads a scan in context "
            "and can say which findings it saw with and without that history. "
            "The Ask card works under this permission too: to answer a "
            "question you type, it looks through what you have in your other "
            "cards (visits, records, labs, medicines, imaging, cases and the "
            "reviews you released) and the built-in AI writes the answer from "
            "what it finds there."
        ),
        "allows": (
            "Starting Swarm reviews. Each result stays held until you release "
            "it. Asking questions on the Ask card."
        ),
        "stops": (
            "No new Swarm reviews can start, and the Ask card cannot answer new "
            "questions. Past reviews and past answers stay readable."
        ),
        "default": False,
    },
    "share_clinician": {
        "scope": "share_clinician",
        "title": "Let a clinician see my shared records",
        "plain": (
            "This switch lets you share. On its own it shows nothing to "
            "anyone. With it on you can share one interview with one clinician "
            "you name, for a length of time you choose (Interview, Sharing); "
            "prepare a pack of your records that you hand to your care team "
            "yourself (Care team); and release a doctor sheet from a case "
            "(Cases). No clinician or administrator account can open your "
            "records because this switch is on. When a clinician you named "
            "opens a shared interview, downloads it, adds a note or closes it, "
            "that is written to your access history with their name, and "
            "listed under Interview, Sharing."
        ),
        "allows": (
            "Sharing an interview with a clinician you name, for a time you "
            "choose. Preparing care-team packs and releasing doctor sheets. "
            "Nothing is shared until you do one of these."
        ),
        "stops": (
            "Every interview you have shared stops being shared at once, and "
            "stays stopped if you turn this back on. You cannot share, prepare "
            "packs or release sheets. What someone has already read, "
            "downloaded or been handed cannot be taken back."
        ),
        "default": False,
    },
    "meds_web_lookup": {
        "scope": "meds_web_lookup",
        "title": "Look up my medicines in public drug-information sources",
        "plain": (
            "To check your medicines against each other, BALM can look them up "
            "outside this server. Only the names of medicines are sent: the "
            "ones on your list and any you type in to be checked. Nothing else "
            "about you is sent: not your name, your dates, your conditions or "
            "anything else in your records. The names go through the "
            "operator's own search gateway to public drug-information sources "
            "(official drug labels and drug-name listings on United States "
            "government health sites) and to public web search engines. Those "
            "outside services receive the medicine names and may keep them; "
            "BALM cannot control that. The gateway does not write the names to "
            "its own log, but it holds each search in short-term memory for up "
            "to six hours. Every lookup is listed in your access history."
        ),
        "allows": (
            "Looking up medicine names in official drug labels and on the web "
            "when you run an interaction check."
        ),
        "stops": (
            "Medicine names stay on this server. The interaction check still "
            "runs, using only BALM's own medical library, and says so. What "
            "outside services have already received cannot be taken back."
        ),
        "default": False,
    },
}


def consent_texts_payload() -> dict:
    """Versioned payload for the consent screen: one text for every scope the
    server can record (consent.SCOPES), in order. A text whose scope the
    server does not know is left out: it could be shown but never allowed."""
    known = set(consent_mod.SCOPES)
    return {
        "version": CONSENT_TEXT_VERSION,
        "texts": [CONSENT_TEXTS[s] for s in CONSENT_TEXTS_ORDER if s in known],
    }


CONSENT_TEXTS_ORDER = ("store", "ai_processing", "literature", "swarm",
                       "share_clinician", "meds_web_lookup")


# ------------------------------------------------------------ account summary
def consent_counts(consents: dict[str, bool]) -> tuple[int, int]:
    allowed = sum(1 for v in consents.values() if v)
    return allowed, len(consents)


def last_export_from_audit(rows: list[dict]) -> dict:
    """Derive the last-export state purely from audit rows (newest-first).

    Returns {"state": "never"|"ready_or_running"|"downloaded", "ts", "job_id"}.
    No longer what the summary shows (ERRATA E41): audit rows cannot tell a
    ready export from one that failed or was cleared unread, so the summary
    takes the newest export job (balm.core.account_export.last_export).
    """
    start: dict | None = None
    download: dict | None = None
    for r in rows:
        if r["action"] == "account.export_download" and download is None:
            download = r
        if r["action"] == "account.export_start" and start is None:
            start = r
    if download is not None:
        return {"state": "downloaded", "ts": download["ts"],
                "job_id": download.get("target_id")}
    if start is not None:
        return {"state": "ready_or_running", "ts": start["ts"],
                "job_id": start.get("target_id")}
    return {"state": "never", "ts": None, "job_id": None}


# What "Last export" says for each state of the newest export
# (balm.core.account_export.last_export, ERRATA E41).
LAST_EXPORT_WORDS = {
    "never": "Never",
    "running": "Being made",
    "ready": "Ready",
    "downloaded": "Downloaded",
    "failed": "Failed",
    "cleared": "No longer kept",
}


def account_summary_rows(*, two_factor_on: bool, sessions_active: int,
                         consents: dict[str, bool],
                         last_export: dict) -> list[dict]:
    allowed, total = consent_counts(consents)
    le = last_export.get("state", "never")
    le_text = LAST_EXPORT_WORDS[le]
    return [
        {"label": "Two-factor", "value": "On" if two_factor_on else "Off",
         "hint": "authenticator app"},
        {"label": "Active sessions", "value": str(sessions_active)},
        {"label": "Consents", "value": f"{allowed} of {total} allowed"},
        {"label": "Last export", "value": le_text,
         "hint": last_export.get("ts") or None},
    ]


def card_badge(*, two_factor_on: bool) -> dict | None:
    if two_factor_on:
        return {"text": "2FA on", "tone": "pass"}
    return {"text": "Set up 2FA", "tone": "hold"}


def card_summary_out(*, two_factor_on: bool, sessions_active: int,
                     consents: dict[str, bool], last_export: dict,
                     as_of: str) -> dict:
    return {
        "rows": account_summary_rows(two_factor_on=two_factor_on,
                                     sessions_active=sessions_active,
                                     consents=consents, last_export=last_export),
        "badge": card_badge(two_factor_on=two_factor_on),
        "source": "balm account lane",
        "as_of": as_of,
        "stale": False,
    }


# -------------------------------------------------------------- export view
def export_status_view(job, *, downloaded_job_ids: set[str]) -> dict:
    """View of a CORE account.export job for the My-data screen."""
    status = job.status
    if status == "done" and job.id in downloaded_job_ids:
        state = "downloaded"  # download-once already used
    elif status == "done":
        state = "ready"
    else:
        state = status  # queued | running | failed
    return {
        "job_id": job.id,
        "kind": job.kind,
        "state": state,
        "progress": job.progress,
        "error": job.error,
        "created": job.created,
        "updated": job.updated,
        "download_href": f"/api/account/export/{job.id}" if state == "ready" else None,
    }


def downloaded_job_ids_from_audit(rows: list[dict]) -> set[str]:
    """Job ids already downloaded (audit account.export_download target_id)."""
    return {r["target_id"] for r in rows
            if r["action"] == "account.export_download" and r.get("target_id")}
