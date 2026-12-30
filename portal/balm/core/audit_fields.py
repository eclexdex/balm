"""balm.core.audit_fields — what an audit row may say (security review H6).

An audit row is plain text, is hash-chained (so it can never be rewritten),
is mirrored to a file, sits in every backup and is kept after the account it
is about is deleted. So a row says what happened and how much, and nothing of
what a record holds: the action, counts, yes/no and short fixed codes.

REGISTRY lists every audit action with
  * its detail fields ("meta"), each with what a STRING value may be:
      codes("a", "b")   one of these fixed codes
      COUNT / YESNO     no string at all: a number or a yes/no
      REF               an id minted by this server (a row, a job, a blob)
      DIGEST            a SHA-256 hex digest (evidence-pack manifests)
      MODEL             a model alias this server is configured with
      LABEL             a word the calling code chose (the feature making a
                        model or literature call): lower-case letters,
                        digits, dot, dash, underscore. Checked by shape, not
                        against a list.
      ACTION            the name of another registered action
    A number or a boolean is accepted in any registered field.
  * its targets: the allowed target types, each with what the target id may
    be (REF, ROWNUM, HEX, codes(...), or NO_ID for "never an id").

balm.core.audit checks every row against this before it is written. A value
that is not allowed is not written: in production it is replaced by a fixed
marker and counted; under test the call raises. Adding an audit call, a
detail field or a code therefore means adding it here, and
tests/core/test_audit_registry.py fails until it is.

PENDING lists fields that call sites owned by other work still pass and that
may not be written. In production they are withheld like anything else, so
the log is clean before those call sites change. Under test they are written
under the old shape rule instead of raising, because the tests of those call
sites still describe the old call. The registry test keeps this list equal
to the call sites that still need it, so it can only shrink.
"""
from __future__ import annotations

import re


class Kind:
    """A kind of string value that is not a list of codes."""

    def __init__(self, name: str, pattern: str):
        self.name = name
        self._re = re.compile(pattern)

    def allows(self, value: str) -> bool:
        return self._re.fullmatch(value) is not None

    def __repr__(self) -> str:  # pragma: no cover — error messages only
        return self.name


def codes(*values: str) -> frozenset:
    return frozenset(values)


# no string value at all (a number or a yes/no is always accepted)
COUNT = YESNO = frozenset()
# ids minted here: secrets.token_hex(8..32) with an optional short prefix
# ("j_", "st_", "gf_"), or a records proposal id ("<document id>p<8 hex>")
REF = Kind("REF", r"(?:[a-z]{1,4}_)?[0-9a-f]{16,64}(?:p[0-9a-f]{8})?")
DIGEST = Kind("DIGEST", r"[0-9a-f]{64}")
LABEL = Kind("LABEL", r"[a-z][a-z0-9_.\-]{0,47}")
ROWNUM = Kind("ROWNUM", r"[0-9]{1,12}")          # an integer row id or a sequence number
HEX = Kind("HEX", r"[0-9a-f]{8,64}")             # the start of a hashed session key


class _ConfiguredModels(Kind):
    """A model alias this server is configured with: the pinned aliases of
    balm.core.config, the aliases balm.core.ai calls, and the two the running
    settings name. Read from them when asked, so it follows the
    configuration; never free text."""

    def __init__(self):
        super().__init__("MODEL", LABEL._re.pattern)

    def allows(self, value: str) -> bool:
        from . import ai, config        # here, not at import: ai imports audit
        allowed = set(config.CHAT_MODEL_PINS) | {config.VISION_MODEL_PIN} | set(ai.MODELS.values())
        for name in ("ai_chat_model", "ai_vision_model"):
            configured = getattr(ai._SETTINGS, name, None)
            if isinstance(configured, str) and super().allows(configured):
                allowed.add(configured)
        return value in allowed


MODEL = _ConfiguredModels()
ACTION = Kind("ACTION", r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*")   # and it must be registered
NO_ID = None                                     # this target type never carries an id

# The fixed marker written in place of a value that may not be written, and
# the detail field that counts them in the row.
WITHHELD = "withheld"
WITHHELD_COUNT = "withheld_n"
# The action a row is given when its own action is not registered.
UNREGISTERED_ACTION = "audit.unregistered"

REGISTRY: dict[str, dict] = {}


def _a(action: str, *targets, **fields) -> None:
    """Register one action. A target is "type" (its id is a REF) or
    ("type", kind). A field named like a Python keyword goes in through
    **{"from": ...}. `numbered=` is a pattern for extra field names that take
    numbers only (per-kind counters)."""
    numbered = fields.pop("numbered", None)
    entry = {"targets": {}, "fields": dict(fields),
             "numbered": re.compile(numbered) if numbered else None}
    for target in targets:
        if isinstance(target, tuple):
            entry["targets"][target[0]] = target[1]
        else:
            entry["targets"][target] = REF
    if action in REGISTRY:
        raise ValueError(f"audit action registered twice: {action}")
    REGISTRY[action] = entry


_LANES = codes("account", "advocacy", "anchor", "ask", "careteam", "case", "genomics", "imaging",
               "insights", "interview", "labs", "library", "meds", "proof", "records", "swarm",
               "timeline", "trials", "visit", "watch")
_CONSENTS = codes("store", "ai_processing", "literature", "swarm", "share_clinician",
                  "meds_web_lookup")
_ROLES = codes("admin", "member", "clinician")
_BIT = codes("0", "1")

# ------------------------------------------------------------ sign-in, account
_a("auth.invite_create", "invite", role=_ROLES)
_a("auth.invite_accept")
_PASSWORD_RULES = ("blank", "common", "has_email", "too_long", "too_short")   # auth.PasswordRule
_PASSWORD_REFUSALS = codes(*("password_" + rule for rule in _PASSWORD_RULES))
_a("auth.invite_reject", "invite", "user",
   reason=_PASSWORD_REFUSALS | codes("body_invalid", "token_missing", "invite_unknown",
                                     "invite_revoked", "invite_used", "invite_expired",
                                     "account_exists"))
_a("auth.login_ok", step=codes("enroll", "totp"))
_a("auth.login_fail", reason=codes("bad_credentials", "locked", "ip_throttle", "disabled",
                                   "code_locked"))
_a("auth.code_locked", fails=COUNT, minutes=COUNT)
_a("auth.session_start")
_a("auth.logout")
_a("auth.enroll")
_a("auth.enroll_fail")
_a("auth.totp_fail", via=codes("recovery"))
_a("auth.recovery_use")
_a("auth.reset", via=codes("operator_link", "recovery", "totp"))
_a("auth.reset_reject", "invite", "user",
   reason=_PASSWORD_REFUSALS | codes("link_invalid", "code_missing", "no_second_factor",
                                     "code_locked", "code_wrong"))
_a("auth.notice_seen", count=COUNT)
_a("operator.account_recovery", "user", sessions_revoked=COUNT, link_hours=COUNT)
_a("account.profile_update")
_a("account.password_change")
_a("account.totp_reenroll", via=codes("recovery", "totp"))
_a("account.recovery_regen")
_a("account.reauth_locked", fails=COUNT, minutes=COUNT)
_a("account.session_revoke", ("session", HEX))
_a("account.export_start", "job")
_a("account.export_download", "job")
_a("account.delete", blobs=COUNT)
_a("account.delete_reapplied", blobs=COUNT, after=codes("restore"))
_a("consent.allow", ("consent", _CONSENTS), scope=_CONSENTS, allowed=YESNO)
_a("consent.revoke", ("consent", _CONSENTS), scope=_CONSENTS, allowed=YESNO)
_a("admin.set_role", "user", role=_ROLES)
_a("admin.disable_user", "user")
_a("admin.enable_user", "user")
_a("admin.revoke_sessions", "user", count=COUNT)
_a("admin.reset_link", "user")
_a("admin.invite_revoke", "invite")
_a("admin.audit_verify", ok=YESNO, checked=COUNT)
_a("admin.cards_offer", count=COUNT)
_a("home.layout_set", count=COUNT)

# ------------------------------------------------------------------ onboarding
_STAGES = codes("art", "consult", "tune", "done")
_STEPS = codes("welcome", "consent", "questions", "record", "setup")
_a("onboard.advance", **{"from": _STAGES, "to": _STAGES})
_a("onboard.step", stage=_STAGES, **{"from": _STEPS, "to": _STEPS})
_a("onboard.skip", **{"from": _STAGES})
_SCRIPTS = codes("onboard_profile_v1", "onboard_profile", "fallback")
_QUESTIONS = codes("conditions", "medications", "history", "history_date", "worries", "tone",
                   "reading", "focus", "reminder_date", "reminder_repeat", "done")
_a("onboard.consult_start", "onboard_consult", src=_SCRIPTS, n_questions=COUNT)
_a("onboard.turn", "onboard_consult", step=_QUESTIONS, mode=codes("text", "voice"), n=COUNT,
   outcome=codes("answered", "skipped", "unclear", "back", "back_none", "repeat", "done",
                 "started", "resumed"))
_a("onboard.consult_done", "onboard_consult", src=_SCRIPTS, answered=COUNT, skipped=COUNT)
_a("onboard.asr", outcome=codes("ok", "unclear", "garbage", "unavailable", "busy"),
   latency_ms=COUNT, audio_ms=COUNT, retained=YESNO)
_a("onboard.tts", outcome=codes("ok", "unavailable", "off"), latency_ms=COUNT)
_a("onboard.keep", kept=COUNT, left=COUNT, claimed=COUNT, already=COUNT, stale=COUNT,
   released=COUNT)
# ERRATA E37: how the interview's answers were read into entries (counts only).
_a("onboard.read", model=COUNT, rules=COUNT, entries=COUNT, ai=YESNO)
_a("onboard.tuned", profile_version=COUNT, focus_n=COUNT)
_a("onboard.undo", snapshot=REF, left=COUNT)

# ------------------------------------------- model, literature and web lookups
_a("ai.call", model=MODEL, purpose=LABEL, tokens_in=COUNT, tokens_out=COUNT,
   latency_ms=COUNT, ok=YESNO,
   fallback_from=MODEL)   # ERRATA E35: the reasoning alias a fallback call stands in for
for _action in ("lit.search", "lit.similar"):
    _a(_action, purpose=LABEL, latency_ms=COUNT, ok=YESNO, hits=COUNT)
for _action in ("lit.doc", "lit.cite", "lit.stats"):
    _a(_action, purpose=LABEL, latency_ms=COUNT, ok=YESNO)
_a("lit.team_answer", "litteam", status=codes("complete", "no_consensus", "draft"),
   references=COUNT, messages=COUNT, dissent=COUNT,
   reason=codes(   # the keys of balm.lanes.litteam.engine.REASONS
       "none", "saved_by_user", "redaction_empty", "litsearch_unavailable", "litsearch_timeout",
       "litsearch_refused", "no_evidence", "gate_unavailable", "ai_timeout", "ai_truncated",
       "gate_refused", "invalid_agent_output", "consent_revoked", "worker_failed",
       "resource_budget", "cancelled_by_user"))
_a("lit.team_delete", "litteam")   # ERRATA E41: the owner deleted one of their reviews
_WEB_PURPOSES = codes("meds_interactions")
_a("web.search", kind=codes("search", "ask_pack"), purpose=_WEB_PURPOSES, names=COUNT,
   words=COUNT, attempt=COUNT)
_a("web.fetch", kind=codes("fetch"), purpose=_WEB_PURPOSES, names=COUNT, attempt=COUNT,
   source=codes("rxnorm.id", "rxnorm.ingredients", "label.terms", "label", "label.any",
                "medlineplus.link", "medlineplus.page"))

# ----------------------------------------------------------------- medications
_a("meds.add", "med", coded=YESNO)
_a("meds.update", "med")
_a("meds.stop", "med", dated=YESNO)
_a("meds.restart", "med")
_a("meds.delete", "med")
_a("meds.checkin", "med")
_a("meds.checkin_undo", "med")
_a("meds.interactions_start", "job", mode=codes("web", "local"), medicines=COUNT, extras=COUNT)
_a("meds.interactions", "meds", mode=codes("web", "local"), medicines=COUNT, pairs=COUNT,
   written=COUNT, status=codes("complete", "partial"), seconds=COUNT)
_a("meds.export", ("meds", NO_ID), format=codes("json", "csv"), meds=COUNT)

# --------------------------------------------------------------------- records
_ITEM_KINDS = codes("problem", "allergy", "medication", "immunization", "procedure")
_ITEM_STATUS = codes("active", "recurrence", "relapse", "inactive", "remission", "resolved",
                     "completed", "not-taken", "on-hold", "stopped", "unknown",
                     "entered-in-error", "not-done", "preparation", "in-progress", "aborted")
_DOC_KINDS = codes("pdf", "image", "fhir", "text", "office", "sheet", "web", "email", "health",
                   "archive", "file")
_PROPOSAL_KINDS = _ITEM_KINDS | codes("visit", "labs", "imaging_report")
_PROPOSAL_SOURCES = codes("rule", "file", "model")
_a("records.item_add", "records_item", kind=_ITEM_KINDS, coded=YESNO,
   source=codes("manual", "fhir_import", "upload"))
_a("records.item_update", "records_item", kind=_ITEM_KINDS, status=_ITEM_STATUS,
   status_changed=YESNO)
_a("records.item_delete", "records_item", kind=_ITEM_KINDS)
_a("records.fhir_import", "records_document", entries=COUNT, created=COUNT, skipped=COUNT)
_a("records.export", ("records", NO_ID), format=codes("fhir"), items=COUNT)
_a("records.document_add", "records_document", doc_kind=_DOC_KINDS, bytes=COUNT)
_a("records.document_view", "records_document", doc_kind=_DOC_KINDS,
   what=codes("text", "preview"))
_a("records.document_update", "records_document", doc_kind=_DOC_KINDS)
_a("records.atlas_view", count=COUNT)
_a("records.atlas_semantic", op=codes("status", "index", "clear", "search", "related", "cortex", "evidence"), count=COUNT,
   mode=codes("ready", "unavailable", "unindexed", "keyword", "cosine", "reranked", "cleared"))
_a("records.atlas_export", count=COUNT)
_a("records.atlas_import", count=COUNT)
_a("records.atlas_edit", op=codes("save", "new", "remove", "searches"))
_a("records.document_delete", "records_document", doc_kind=_DOC_KINDS)
_a("records.ocr_request", "records_document", status=codes("requested", "unavailable"))
_a("records.read_request", "records_document", doc_kind=_DOC_KINDS, ai=YESNO)
_a("records.document_read", "records_document", doc_kind=_DOC_KINDS, proposals=COUNT,
   methods=COUNT,                       # how many ways the file was read, never their names
   status=codes("read", "no_text", "stored_only"),
   model=codes("off", "not_asked", "ok", "unreadable", "failed"))
# a document's text read when it was stored (no model): where it stands, how many ways it
# was read, how many pages, whether in part, and a fixed reason code when there is no text
_a("records.text_read", "records_document", doc_kind=_DOC_KINDS,
   state=codes("text_read", "no_text", "could_not_read"), methods=COUNT, pages=COUNT,
   in_part=YESNO, source=codes("upload", "backfill"),
   reason=codes("none", "no_words", "pictures_not_read", "too_large", "file_missing", "failed",
                "ole", "heic", "dicom", "media", "packed", "iwork", "epub", "unknown",
                "pdf_locked", "pdf_damaged", "image_damaged", "image_huge", "hostile",
                "too_big", "locked", "damaged", "nested"))
_a("records.search", ("records", NO_ID), hits=COUNT, documents=COUNT)
_a("records.proposal_confirm", "records_document", kind=_PROPOSAL_KINDS,
   source=_PROPOSAL_SOURCES, edited=YESNO, card=codes("records", "visit", "labs", "imaging"))
_a("records.proposal_dismiss", "records_document", kind=_PROPOSAL_KINDS,
   source=_PROPOSAL_SOURCES)

# ------------------------------------------------------------------------ labs
_a("labs.upload", "labs_report", bytes=COUNT, mime=codes("image", "application", "text", "other"))
_a("labs.retry", "labs_report")
_a("labs.manual_add", "labs_report", n=COUNT)
_a("labs.extract", "labs_report", n=COUNT, confirm=COUNT, kind=codes("pdf", "image", "csv"),
   degraded=YESNO, refused=codes("not_a_lab_report", "no_results_read"), unchecked=COUNT)
_a("labs.view", "labs_report")
_a("labs.report_delete", "labs_report", n=COUNT, file=YESNO)
_a("labs.confirm", "labs_fact", correct=YESNO)
_a("labs.correct", "labs_fact", correct=YESNO)
_a("labs.explain", "labs_fact", cites=COUNT)
_a("labs.fhir_export", "labs_report", ("labs", NO_ID), n=COUNT)
_a("labs.prefs_set", updated=YESNO)
_a("labs.export_account", n=COUNT)

# ---------------------------------------------- visits, care team, library, trials
_a("visit.create", "visit")
_a("visit.update", "visit")
_a("visit.delete", "visit", attachments=COUNT, followups=COUNT)
_a("visit.attach", "visit", files=COUNT)
_a("visit.download", "blob", visit=REF)
_a("visit.detach", "blob", visit=REF)
_a("visit.followup_add", "visit")
_a("visit.followup_done", "visit")
_a("visit.followup_reopen", "visit")
_a("visit.followup_delete", "followup")

_CARE_ROLES = codes("physician", "specialist", "pharmacy", "family", "other")
_a("careteam.person_add", "person", role=_CARE_ROLES)
_a("careteam.person_update", "person", role=_CARE_ROLES)
_a("careteam.person_delete", "person", packs=COUNT, allows=COUNT, ended=COUNT)
_a("careteam.allow_add", "allow", person=REF, scope=codes("all", "class", "cases"), cases=COUNT,
   cls=codes("none", "imaging", "labs", "genomics", "records", "case", "visit", "meds",
             "interview", "swarm", "library", "trials"))
_a("careteam.allow_revoke", "allow", person=REF)
_a("careteam.allow_extend", "allow")
_a("careteam.pack_prepare", "pack", allow=REF, job=YESNO)
_a("careteam.pack_delivered", "pack", allow=REF, status=codes("pending", "ready", "failed"))

_a("library.save", "item", tags=COUNT)
_a("library.update", "item")
_a("library.delete", "item")
_a("library.note_add", "item")
_a("library.note_update", "note")
_a("library.note_delete", "note")
_a("library.export", ("library", NO_ID), format=codes("bibtex", "ama"), items=COUNT,
   degraded=COUNT)

_a("trials.ingest", ("catalog", NO_ID), inserted=COUNT, updated=COUNT, total=COUNT)
_a("trials.gist", ok=YESNO)
_a("trials.save", "saved", note=YESNO)
_a("trials.note", "saved")
_a("trials.unsave", "saved")
_a("trials.case_link", "case_link")
_a("trials.case_unlink", "case_link")
_a("trials.export", ("saved", NO_ID), format=codes("json", "csv", "txt"), saved=COUNT)

# -------------------------------------------------------------------- genomics
_a("genomics.upload", "genomics_file", size=COUNT)
_a("genomics.ingest", "genomics_file", variants=COUNT,
   kind=codes("vcf", "maf", "t23", "ancestry", "fasta", "fastq", "unknown"))
_a("genomics.delete_file", "genomics_file", status=codes("parsing", "ready", "failed"))
_a("genomics.view", ("genomics_variants", NO_ID), ("genomics_variant", ROWNUM), rows=COUNT,
   total=COUNT)
_a("genomics.pgx_run", "genomics_pgx", actionable=COUNT, markers=COUNT)
_a("genomics.pgx_delete", "genomics_pgx", ("genomics_pgx_reports", NO_ID), reports=COUNT)
_a("genomics.rna_delete", "genomics_rna_set", comparisons=COUNT)
_a("genomics.rna_compare_delete", "genomics_rna_cmp")
_a("genomics.rna_upload", "genomics_rna_set", genes=COUNT, samples=COUNT)
_a("genomics.rna_compare", "genomics_rna_set", genes=COUNT, sig=COUNT)
_a("genomics.explain", ok=YESNO, lit=YESNO, variant=codes("yes", "no"))
_a("genomics.export", files=COUNT)

# --------------------------------------------------------------------- imaging
_a("imaging.upload", "job", files=COUNT, zips=COUNT)
_a("imaging.ingest", "study", series=COUNT, instances=COUNT, frames=COUNT,
   modality=codes("CR", "CT", "DX", "MG", "MR", "NM", "PT", "RF", "US", "XA",   # imaging.jobs.AUDIT_MODALITIES
                  "mixed", "other", "none"))
_a("imaging.view", "study", series=COUNT, frames=COUNT)
_a("imaging.frame", "instance", frame=COUNT, thumb=COUNT, unreadable=COUNT)
_a("imaging.study_delete", "study")
_a("imaging.ai_read", "study", job=COUNT, findings=COUNT, series=COUNT, series_total=COUNT,
   pictures=COUNT, history=YESNO, reads=COUNT, reads_ok=COUNT, calls=COUNT, calls_failed=COUNT,
   seconds=COUNT, tokens_in=COUNT, tokens_out=COUNT)
_a("imaging.concordance", "study", agree=COUNT, disagree=COUNT, missed=COUNT)
_a("imaging.note", "study", chars=COUNT)
_a("imaging.note_delete", "note")
_a("imaging.draft_reviewed", "draft")
_a("imaging.export", "study", deid=COUNT, kb=COUNT)
_a("imaging.context_read", ("lane", _LANES), items=COUNT)
_a("imaging.leftovers_removed", files=COUNT)

# ------------------------------------------- insights, watch, timeline, advocacy
_FLAG_KINDS = codes("sigma", "range_persist")
_a("insights.run", "insights_run", flags=COUNT, resolved=COUNT, hash=REF, labs=COUNT)
_a("insights.resolve", "insights_flag", kind=_FLAG_KINDS)
_a("insights.reopen", "insights_flag", kind=_FLAG_KINDS)
_a("insights.explain", "insights_explain", model=MODEL, points=COUNT)
_a("insights.explain_delete", "insights_explain")

_WATCH_CATEGORIES = codes("lab", "imaging", "visit", "other")
_a("watch.create", "watch_item", category=_WATCH_CATEGORIES, every=COUNT,
   unit=codes("d", "w", "m"))
_a("watch.update", "watch_item", category=_WATCH_CATEGORIES)
_a("watch.delete", "watch_item", events=COUNT)
_a("watch.done", "watch_item", category=_WATCH_CATEGORIES, backdated=YESNO)
_a("watch.event_delete", "watch_item")
_a("watch.snooze", "watch_item", days=COUNT)
_a("watch.demo_seed", ("watch_lane", NO_ID), items=COUNT)

_a("timeline.export", ("timeline", NO_ID), format=codes("csv", "json"), rows=COUNT)
_a("timeline.orphan_sweep", removed=COUNT, accounts=COUNT, undecided=COUNT,
   numbered=r"[a-z][a-z0-9_]{0,31}\.[a-z][a-z0-9_]{0,47}")

_REQUEST_KINDS = codes("access", "amendment")
_REQUEST_STATUS = codes("draft", "requested", "partial", "received", "refused")
_GAP_KINDS = codes("visit_note", "imaging_report", "lab_results", "referral", "procedure",
                   "record_document", "prescriber_notes", "manual")
_LETTER_KINDS = codes("request", "second", "complaint", "amendment", "disagreement")
_a("advocacy.gap_add", "advocacy_gap", origin=codes("manual"))
_a("advocacy.gap_dismiss", "advocacy_gap", kind=_GAP_KINDS)
_a("advocacy.gap_restore", "advocacy_gap", kind=_GAP_KINDS)
_a("advocacy.gap_delete", "advocacy_gap")
_a("advocacy.profile_save", ("advocacy_profile", NO_ID), fields=COUNT)
_a("advocacy.profile_clear", ("advocacy_profile", NO_ID), had=YESNO)
_a("advocacy.request_create", "advocacy_request", kind=_REQUEST_KINDS, records=COUNT)
_a("advocacy.request_update", "advocacy_request", kind=_REQUEST_KINDS, records=COUNT)
_a("advocacy.request_delete", "advocacy_request", kind=_REQUEST_KINDS, letters=COUNT,
   records=COUNT)
_a("advocacy.request_sent", "advocacy_request", kind=_REQUEST_KINDS,
   how=codes("mail", "certified_mail", "portal", "email", "fax", "in_person", "other"))
_a("advocacy.extension", "advocacy_request", extended=YESNO)
_a("advocacy.status", "advocacy_request", kind=_REQUEST_KINDS,
   **{"from": _REQUEST_STATUS, "to": _REQUEST_STATUS})
_a("advocacy.item_received", "advocacy_request", received=YESNO, status=_REQUEST_STATUS,
   linked=codes("records", "imaging", "labs", "visit"))
_a("advocacy.note_add", "advocacy_request")
_a("advocacy.letter", "advocacy_letter", kind=_LETTER_KINDS, request=REF, to_fill=COUNT)
_a("advocacy.letter_edit", "advocacy_letter", kind=_LETTER_KINDS, request=REF)
_a("advocacy.letter_download", "advocacy_letter", kind=_LETTER_KINDS,
   format=codes("txt", "html"))

# ------------------------------------------------- ask, case, interview, swarm
# ERRATA E39: one turn of the chat helper (counts only)
_a("helper.chat", steps=COUNT, actions=COUNT, records=COUNT, literature=COUNT, checked=COUNT,
   dropped=COUNT)
# ERRATA E40: saved chats and support requests (counts and ids only)
_a("helper.thread_delete", "helper_thread")
_a("helper.support_request", "helper_support", chat=YESNO)
_a("helper.support_inbox", requests=COUNT)
_a("helper.support_reply", "helper_support", replied=YESNO, closed=YESNO)
_a("helper.support_delete", "helper_support")  # ERRATA E41: the person withdraws a request
_a("ask.question", "ask_turn", outcome=codes("answered", "not_in_records", "cannot_answer",
                                             "emergency"),
   emergency=codes("none", "now", "past"), cards=COUNT, records=COUNT, excerpts=COUNT,
   kept=COUNT, dropped=COUNT, ai_calls=COUNT, follow_up=YESNO,
   **{"class": codes("none", "advice", "prediction", "diagnosis")})
_a("ask.context", scanned=COUNT, mentions=COUNT, limited=YESNO)
_a("helper.cortex", count=COUNT, unavailable=YESNO)
_a("swarm.suggest", count=COUNT, unavailable=YESNO)
_a("ask.visit_clip", understood=YESNO)
_a("ask.cortex", count=COUNT, mode=codes("hybrid", "keyword", "index"))
_a("ask.workspace", workspace=codes("guard", "rewind", "reconcile", "roundtable"), changed=YESNO)
_a("ask.delete_thread", "ask_thread", turns=COUNT)
_a("ask.delete_turn", "ask_turn")
_a("ask.clear", ("ask_history", NO_ID), turns=COUNT)

_CASE_STATUS = codes("active", "gate", "halted", "closed")
_LINK_KINDS = codes("blob", "imaging", "labs", "genomics", "swarm", "library", "records", "visit")
_a("case.create", "case", status=_CASE_STATUS)
_a("case.update", "case")
_a("case.status", "case", status=_CASE_STATUS)
_a("case.step", "case", step=COUNT, state=codes("todo", "active", "done", "needs"), manual=YESNO)
_a("case.step_auto", "case", step=COUNT)
_a("case.records_add", "case", n=COUNT)
_a("case.records_set_aside", "case", n=COUNT)
_a("case.plan_approve", "case", records=COUNT)
_a("case.review_link", "case", run=REF)
_a("case.offer_set_aside", "case", decision=codes("not_now", "ask_again"))
_a("case.link_add", "case", step=COUNT, kind=_LINK_KINDS)
_a("case.link_delete", "case", kind=_LINK_KINDS)
_a("case.note_add", "case", on_sheet=YESNO)
_a("case.note_update", "note", on_sheet=YESNO)
_a("case.note_delete", "note", case=REF)
_a("case.sheet_build", "case", version=COUNT, findings=COUNT, lines=COUNT)
_a("case.sheet_edit", "sheet", what=codes("rewrote", "put", "took"))
_a("case.sheet_tighten", "sheet", tightened=COUNT, kept_original=COUNT,
   status=codes("tightened", "unchanged", "nothing_to_do", "unreadable"))
_a("case.sheet_print", "sheet")
_a("case.sheet_release", "sheet", case=REF, version=COUNT)
_a("case.delete", "case", sheets=COUNT)                       # ERRATA E41
_a("case.sheet_delete", "sheet", case=REF, version=COUNT)     # ERRATA E41: a draft version

_FINISH = codes("user_done", "max_turns", "model_complete", "static_exhausted", "manual")
_TRANSCRIPT_FORMATS = codes("json", "txt")
_a("interview.create", "interview", session=REF)
_a("interview.private_pair")
_a("interview.private_unlink")
_a("interview.private_join")
_a("interview.ask", "interview", session=REF, idx=COUNT, source=codes("ai", "static"))
_a("interview.answer", "interview", session=REF, idx=COUNT)
_a("interview.finish", "interview", session=REF, reason=_FINISH)
_a("interview.export", "interview", session=REF, format=_TRANSCRIPT_FORMATS, turns=COUNT)
_a("interview.link_case", "interview", session=REF)
_a("interview.unlink_case", "interview", session=REF)
_a("interview.share_allow", "interview", session=REF, allow=REF, recipient=REF, days=COUNT,
   export=YESNO, annotate=YESNO, close=YESNO)
_a("interview.share_revoke", "interview", session=REF, allow=REF)
_a("interview.share_code_new", ("interview", NO_ID))
for _action in ("interview.shared_read", "interview.shared_export", "interview.shared_note",
                "interview.shared_close"):
    _a(_action, "interview", session=REF, allow=REF, turns=COUNT, notes=COUNT,
       format=_TRANSCRIPT_FORMATS)

_a("swarm.create", "swarm_run", records=COUNT, q_len=COUNT)
_a("swarm.variant", "swarm_run", records=COUNT, profile=codes("standard", "reason_panel", "chat_panel"), excluded=YESNO)
_a("swarm.release", "swarm_run", claims=COUNT, records=COUNT)
_a("swarm.discard", "swarm_run", held=YESNO)
_a("swarm.export", "swarm_run", format=codes("txt", "html"), claims=COUNT)
_a("swarm.content_read", ("lane", _LANES), lane_action=ACTION)

# --------------------------------------------------- proof, anchor, operations
_a("proof.proof_download", ("audit_seq", ROWNUM), anchor=COUNT)
_a("proof.pack_start", "job", files=COUNT, audit=_BIT)
_a("proof.pack_ready", "blob", files=COUNT, bytes=COUNT, sha256=DIGEST)
_a("proof.pack_download", "job", blob=REF, sha256=DIGEST)
_a("proof.pack_delete", "job", shredded=_BIT)
_ANCHOR_MODES = codes("prepare", "testnet", "mainnet")
_ANCHOR_STATUS = codes("prepared", "broadcast", "failed")
_a("anchor.created", id=COUNT, count=COUNT, mode=_ANCHOR_MODES, status=_ANCHOR_STATUS,
   **{"from": COUNT, "to": COUNT})
_a("anchor.broadcast", id=COUNT, status=_ANCHOR_STATUS, mode=_ANCHOR_MODES)
_a("fixture.created", n=COUNT)                    # deploy/selftest_fixture.py (restore drill)

del _action

# Every domain ("meds" of "meds.add") a registered action belongs to.
DOMAINS = frozenset(action.split(".", 1)[0] for action in REGISTRY)

# ------------------------------------------------------------------ pending
# action -> patterns (full match) of detail-field names that the call site
# still passes and that production withholds; "@target" is the target id.
PENDING: dict[str, tuple[str, ...]] = {
}
_PENDING_RE = {action: tuple(re.compile(p) for p in patterns)
               for action, patterns in PENDING.items()}


def is_pending(action: str, field: str) -> bool:
    return any(p.fullmatch(field) for p in _PENDING_RE.get(action, ()))


def allows(kind, value: str) -> bool:
    """May this string be written for a field or target id of this kind?"""
    if isinstance(kind, frozenset):
        return value in kind
    if kind is ACTION:
        return value in REGISTRY
    if isinstance(kind, Kind):
        return kind.allows(value)
    return False