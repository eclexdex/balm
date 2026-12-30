"""Every column of every table, classified (security review H5, 2026-11-10).

This file is the allowlist test_schema_plain_columns.py enforces. A column is
exactly one of:

  SEALED       ciphertext under the owner's key (or a wrapped key). By name:
               *_enc, plus the few named in SEALED_BY_NAME.
  TAGGED       a keyed tag (HMAC under a secret key): finds a row by an exact
               value without the value being readable. By name: *_tag, plus
               TAGGED_BY_NAME.
  RETIRED      an old plain column that used to hold a clinical fact. It stays
               in the schema (SQLite cannot drop a column that is part of a
               constraint, and migrations are append-only) but a trigger
               refuses any write that puts a value in it. The value here is
               what it holds instead: None, a fixed blank, or ROW_ID (the
               row's own id, for NOT NULL UNIQUE columns).
  BOOKKEEPING  may stay plain, with the reason. GENERIC covers the column
               names that mean the same thing in every table.
  IDENTITY     who the account is. Plain by design: an account is found by
               its e-mail at sign-in. Not changed by H5.
  OPEN         plain columns that hold, or may hold, something about a
               person's care and are not sealed yet. It is EMPTY, and the test
               keeps it empty: a column is never parked here.

Adding a column anywhere makes the test fail until it is classified here.
Add it to BOOKKEEPING only with a reason a reviewer would accept: ids, owner,
row timestamps, workflow state, counts. A clinical fact, free text, a name, a
code, a clinical date or a file name is sealed (see balm/lanes/atrest.py).
"""

ROW_ID = object()   # RETIRED: the column holds the row's own id, never a value

# Lanes covered by H5 (table prefixes) plus the core timeline.
COVERED_PREFIXES = ("records_", "labs_", "meds_", "visit_", "trials_", "genomics_", "imaging_",
                    "insights_", "watch_", "advocacy_", "library_", "case_")
COVERED_TABLES = ("timeline_events",)

SEALED_BY_NAME = {
    ("blobs", "dek_wrapped"): "a file's own key, wrapped by the owner's key",
    ("user_keys", "wrapped"): "the owner's key, wrapped by the server's master key",
}

TAGGED_BY_NAME = {
    ("meds_lookups", "tag"): "HMAC of owner and looked-up name under a server secret (interactions.py)",
    ("onboard_tune_reminders", "rkey"): "HMAC of owner and reminder under a server secret (onboard_tune.py)",
}

# Column names that mean the same in every table.
GENERIC = {
    "id": "row id",
    "user_id": "owner",
    "created": "row timestamp",
    "updated": "row timestamp",
    "job_id": "id of a background job",
    "blob_id": "id of a stored (sealed) file",
}

_GENOMICS_VARIANT_LEGACY = (
    "chrom", "pos", "ref", "alt", "rsid", "gene", "hgvs_c", "hgvs_p", "zygosity", "phased",
    "genotype", "significance", "impact", "consequence", "vaf", "depth", "symbolic", "filter",
    "annotation")

RETIRED = {
    # Records (version 6)
    ("records_items", "code"): "",
    ("records_items", "code_system"): "none",
    ("records_items", "status"): "",
    ("records_items", "effective_dt"): None,
    # Labs (version 4: panel; version 7: the rest)
    ("labs_facts", "panel"): None,
    ("labs_facts", "group_key"): "",
    ("labs_facts", "flag"): None,
    ("labs_facts", "collected"): None,
    # Medications (version 9)
    ("meds_list", "start_day"): "",
    ("meds_list", "end_day"): None,
    ("meds_adherence", "day"): ROW_ID,
    # Visits (version 7)
    ("visit_visits", "visit_date"): "",
    ("visit_followups", "due"): "",
    # Imaging (version 10)
    ("imaging_studies", "study_uid"): ROW_ID,
    ("imaging_studies", "study_date"): None,
    ("imaging_studies", "modalities"): "",
    ("imaging_studies", "body_part"): None,
    ("imaging_series", "series_uid"): ROW_ID,
    ("imaging_series", "modality"): "",
    ("imaging_series", "body_part"): None,
    ("imaging_instances", "sop_uid"): ROW_ID,
    # Genomics (version 10, before this change)
    ("genomics_files", "name"): "",
    ("genomics_files", "sample"): None,
    ("genomics_files", "meta"): "{}",
    ("genomics_rna_sets", "name"): "",
    ("genomics_rna_sets", "units"): "",
    ("genomics_rna_sets", "samples"): "[]",
    ("genomics_rna_sets", "warnings"): None,
    ("genomics_comparisons", "group_a"): "[]",
    ("genomics_comparisons", "group_b"): "[]",
    **{("genomics_variants", c): None for c in _GENOMICS_VARIANT_LEGACY},
    # Core timeline (core migration 5)
    ("timeline_events", "occurred_at"): "",
    # Insights (version 9)
    ("insights_runs", "input_hash"): "",
    ("insights_flags", "kind"): "",
    ("insights_explains", "group_key"): "",
    # Watch (version 5). category is NOT NULL with a CHECK from version 1:
    # every row holds the fixed word 'other'.
    ("watch_items", "category"): "other",
    ("watch_items", "anchor_date"): "",
    ("watch_items", "snoozed_until"): None,
    ("watch_events", "done_date"): "",
    # Advocacy (version 12)
    ("advocacy_requests", "sent_on"): None,
    ("advocacy_requests", "delivered_on"): None,
    ("advocacy_requests", "due_on"): None,
    ("advocacy_requests", "closed_on"): None,
    ("advocacy_items", "gap_key"): ROW_ID,
    ("advocacy_items", "kind"): "",
    ("advocacy_items", "record_date"): None,
    ("advocacy_items", "received_on"): None,
    ("advocacy_letters", "letter_date"): "",
    ("advocacy_log", "day"): "",
    # Library (version 5)
    ("library_items", "doc_id"): ROW_ID,
    # Cases (version 6)
    ("case_links", "ref_id"): "",
}

IDENTITY = {
    ("users", "email"): "sign-in name; the account is looked up by it",
    ("users", "display_name"): "the name the person gave the portal",
    ("invites", "email"): "where an invite is addressed",
    ("invites", "display_name"): "the name an admin typed for an invite",
}

BOOKKEEPING = {
    ("records_atlas_vectors", "item_id"): "opaque note or document id for invalidating the derived index; no title or text",
    # ---- covered lanes -------------------------------------------------
    ("records_documents", "doc_kind"): "family of file (pdf, image, text ...), from its bytes",
    ("records_documents", "mime"): "file type",
    ("records_documents", "size"): "byte count",
    ("records_documents", "text_state"): "work-queue state of the text reading: '', queued, held, "
                                         "text_read, no_text, could_not_read",
    ("records_items", "kind"): "which of the five lists the row is in (as a table name would say)",
    ("records_items", "source"): "how the row arrived: manual, fhir_import, upload",
    ("records_items", "document_id"): "id of the document it came from",
    ("records_items", "entered_by"): "user id of who entered it",
    ("labs_facts", "report_id"): "id of the report",
    ("labs_facts", "needs_confirm"): "workflow flag: a value waits to be checked",
    ("labs_facts", "confirm_status"): "workflow state: auto, human, rejected",
    ("labs_reports", "source_kind"): "family of file the report came from",
    ("labs_reports", "status"): "state of the intake job",
    ("labs_prefs", "updated"): "row timestamp",
    ("meds_list", "active"): "row state: listed as taken or stopped",
    ("meds_list", "created_day"): "row timestamp, to the day",
    ("meds_list", "updated_day"): "row timestamp, to the day",
    ("meds_adherence", "med_id"): "id of the medicine row",
    ("meds_checks", "day"): "day the interaction check ran (row timestamp)",
    ("meds_lookups", "day"): "day a lookup was cached (row timestamp; old ones are purged by it)",
    ("visit_attachments", "visit_id"): "id of the visit",
    ("visit_followups", "visit_id"): "id of the visit",
    ("visit_followups", "done"): "workflow flag",
    ("trials_case_links", "saved_id"): "id of the saved row",
    ("genomics_files", "kind"): "file format (vcf, maf, consumer, fasta ...)",
    ("genomics_files", "status"): "state of the parse job",
    ("genomics_variants", "file_id"): "id of the file",
    ("genomics_rna_sets", "n_genes"): "count",
    ("genomics_rna_sets", "n_samples"): "count",
    ("genomics_comparisons", "set_id"): "id of the data set",
    ("genomics_comparisons", "n_genes"): "count",
    ("genomics_comparisons", "n_sig"): "count",
    ("genomics_pgx_reports", "table_version"): "version of the local reference table",
    ("genomics_pgx_reports", "n_actionable"): "count",
    ("imaging_studies", "series_count"): "count",
    ("imaging_studies", "instance_count"): "count",
    ("imaging_studies", "frame_count"): "count",
    ("imaging_series", "study_id"): "id of the study",
    ("imaging_series", "series_number"): "order of the series within its study",
    ("imaging_series", "instance_count"): "count",
    ("imaging_series", "frame_count"): "count",
    ("imaging_series", "rows"): "picture height in pixels",
    ("imaging_series", "cols"): "picture width in pixels",
    ("imaging_series", "frame_time_ms"): "clip timing, for playback",
    ("imaging_series", "derived"): "flag: a series BALM made itself",
    ("imaging_instances", "series_id"): "id of the series",
    ("imaging_instances", "instance_number"): "order of the picture within its series",
    ("imaging_instances", "position"): "order of arrival within its series",
    ("imaging_instances", "frame_count"): "count",
    ("imaging_instances", "rows"): "picture height in pixels",
    ("imaging_instances", "cols"): "picture width in pixels",
    ("imaging_instances", "dicom_blob"): "id of the stored original",
    ("imaging_instances", "thumb_blob"): "id of the stored thumbnail",
    ("imaging_frames", "instance_id"): "id of the picture",
    ("imaging_frames", "frame"): "index of the frame",
    ("imaging_notes", "study_id"): "id of the study",
    ("imaging_drafts", "study_id"): "id of the study",
    ("imaging_drafts", "model"): "alias of the model that wrote the draft",
    ("imaging_drafts", "status"): "state of the draft",
    ("imaging_drafts", "reviewed"): "workflow flag",
    ("imaging_concordance", "study_id"): "id of the study",
    ("imaging_concordance", "model"): "alias of the model",
    ("timeline_events", "card"): "which card the event belongs to",
    ("timeline_events", "kind"): "class of event, from a fixed list per card",
    ("timeline_events", "ref_type"): "type of the record the event points at",
    ("timeline_events", "ref_id"): ("id of that record when BALM minted it (a row, a job, a file); a "
                                    "reference from outside (trial number, paper id) is sealed in "
                                    "ref_enc and this is empty: the triggers refuse anything else"),
    # Public reference data: the trial catalog an admin loads from
    # ClinicalTrials.gov. No owner column; says nothing about any member
    # (what a member saved is sealed in trials_saved).
    **{("trials_trials", c): "public trial catalog (ClinicalTrials.gov row), no owner" for c in (
        "nct_id", "title", "status", "phase", "study_type", "purpose", "start_date",
        "completion_date", "sponsor", "conditions", "keywords", "mesh", "interventions",
        "primary_outcome", "enrollment", "n_va_sites", "va_cities", "json")},
    ("trials_meta", "key"): "catalog bookkeeping (source, as-of, count)",
    ("trials_meta", "value"): "catalog bookkeeping (source, as-of, count)",
    # ---- core ------------------------------------------------------------
    ("users", "role"): "access level",
    ("users", "password_hash"): "argon2id hash",
    ("users", "totp_secret"): "always NULL since core migration 3 (sealed in totp_secret_enc)",
    ("users", "totp_enrolled"): "flag",
    ("users", "totp_step_used"): "replay guard counter",
    ("users", "disabled"): "flag",
    ("users", "onboarding_state"): "workflow state",
    ("user_keys", "user_id"): "owner",
    ("user_shredded", "shredded_at"): "row timestamp",
    ("blobs", "kind"): "storage class of a file, named by the lane",
    ("blobs", "mime"): "file type",
    ("blobs", "size"): "byte count",
    ("sessions", "csrf"): "session token",
    ("sessions", "last_seen"): "row timestamp",
    ("sessions", "expires_abs"): "row timestamp",
    ("sessions", "revoked"): "flag",
    ("invites", "role"): "access level",
    ("invites", "token_hash"): "hash of the invite token",
    ("invites", "expires"): "row timestamp",
    ("invites", "used"): "flag",
    ("invites", "revoked"): "flag",
    ("invites", "invited_by"): "user id",
    ("login_challenges", "token_hash"): "hash",
    ("login_challenges", "kind"): "which step of sign-in",
    ("login_challenges", "expires"): "row timestamp",
    # ERRATA E41: a new authenticator waits here until a code from it is confirmed
    ("enrollments", "token_hash"): "hash of the set-up token",
    ("enrollments", "secret"): ("the waiting authenticator secret, sealed under the master key like"
                                " users.totp_secret_enc; kept as base64 text because core migration 1"
                                " declared the column TEXT"),
    ("enrollments", "expires"): "row timestamp",
    ("recovery_codes", "code_hash"): "hash",
    ("recovery_codes", "used"): "flag",
    ("login_fails", "kind"): "which limiter",
    ("login_fails", "key_hmac"): "keyed hash of what was limited",
    ("login_fails", "ts"): "row timestamp",
    ("audit_log", "seq"): "row id",
    ("audit_log", "ts"): "row timestamp",
    ("audit_log", "actor_id"): "user id",
    ("audit_log", "action"): "machine name of the action",
    ("audit_log", "subject_user_id"): "user id",
    ("audit_log", "target_type"): "type of what was acted on",
    # The audit table cannot be sealed: its rows are hash-chained, mirrored to
    # a file and outlive the account. What a row may say is limited instead
    # (balm/core/audit_fields.py, enforced by balm/core/audit.py and
    # tests/core/test_audit_registry.py): counts, yes/no and registered codes
    # in the detail; an id BALM minted, or a registered code, as the target.
    ("audit_log", "meta_json"): "detail: counts, yes/no and registered codes only (audit_fields.py)",
    ("audit_log", "target_id"): "an id BALM minted, or a registered code (audit_fields.py)",
    ("audit_log", "ip_hmac"): "keyed hash of the address",
    ("audit_log", "prev_hash"): "chain hash",
    ("audit_log", "hash"): "chain hash",
    ("consents", "scope"): "which consent",
    ("consents", "allowed"): "flag",
    ("consent_events", "scope"): "which consent",
    ("consent_events", "allowed"): "flag",
    ("consent_events", "actor_id"): "user id",
    ("consent_events", "ts"): "row timestamp",
    ("jobs", "kind"): "which handler runs the job",
    ("jobs", "status"): "state of the job",
    ("jobs", "progress_pct"): "progress",
    ("jobs", "progress_stage"): "stage label written by code (never a record's text)",
    ("jobs", "error"): "machine code; the detail is sealed in error_enc",
    ("home_layout", "kinds_json"): "ids of the cards on the person's home, in order",
    ("app_config", "key"): "server setting",
    ("app_config", "value_json"): "server setting",
    ("export_downloads", "downloaded_at"): "row timestamp",
    ("schema_migrations", "prefix"): "migration bookkeeping",
    ("schema_migrations", "version"): "migration bookkeeping",
    ("schema_migrations", "applied_at"): "migration bookkeeping",
    ("sqlite_sequence", "name"): "SQLite's own",
    ("sqlite_sequence", "seq"): "SQLite's own",
    ("anchor_anchors", "from_seq"): "audit range", ("anchor_anchors", "to_seq"): "audit range",
    ("anchor_anchors", "root_hex"): "hash", ("anchor_anchors", "payload_hex"): "hash payload",
    ("anchor_anchors", "mode"): "anchor mode", ("anchor_anchors", "status"): "state",
    ("anchor_anchors", "txid"): "transaction id", ("anchor_anchors", "broadcast_at"): "row timestamp",
    ("anchor_anchors", "error"): "machine code",
    ("onboard_flow_progress", "step"): "workflow state",
    ("onboard_tune_reminders", "watch_item_id"): "id of the reminder row",
    ("onboard_tune_reminders", "status"): "workflow state",
    ("onboard_tune_snapshots", "seq"): "order",
    ("onboard_tune_state", "applied_at"): "row timestamp",
    ("litteam_runs", "status"): "state of the run", ("litteam_runs", "revision"): "counter",
    ("litteam_runs", "audited"): "flag",
    # ---- lanes not covered by H5: bookkeeping only ------------------------
    ("ask_turns", "thread_id"): "id of the conversation",
    ("ask_turns", "outcome"): "machine code of how the answer ended",
    ("helper_support", "status"): "workflow state",
    ("helper_support", "unread"): "flag",
    ("swarm_runs", "status"): "state of the run", ("swarm_runs", "error"): "machine code",
    ("swarm_runs", "n_records"): "count", ("swarm_runs", "n_claims"): "count",
    ("swarm_runs", "n_dropped"): "count", ("swarm_runs", "released_at"): "row timestamp",
    ("proof_pack_downloads", "downloaded_at"): "row timestamp",
    ("library_notes", "item_id"): "id of the saved item",
    ("case_cases", "created_by"): "user id", ("case_cases", "status"): "workflow state",
    ("case_links", "case_id"): "id of the case", ("case_links", "step_n"): "which step",
    ("case_links", "kind"): "which card the linked record is in",
    ("case_notes", "case_id"): "id of the case", ("case_notes", "on_sheet"): "flag",
    ("case_sheets", "case_id"): "id of the case", ("case_sheets", "version"): "counter",
    ("case_sheets", "released_at"): "row timestamp",
    ("case_steps", "case_id"): "id of the case", ("case_steps", "n"): "which step",
    ("case_steps", "state"): "workflow state",
    ("careteam_allows", "person_id"): "id of the person row",
    ("careteam_allows", "allowed_on"): "when access was given (access control, not a clinical event)",
    ("careteam_allows", "expires_on"): "when access ends",
    ("careteam_allows", "revoked"): "flag", ("careteam_allows", "revoked_at"): "row timestamp",
    ("careteam_packs", "allow_id"): "id", ("careteam_packs", "person_id"): "id",
    ("careteam_packs", "status"): "state", ("careteam_packs", "delivered_at"): "row timestamp",
    ("insights_explains", "model"): "alias of the model",
    ("insights_flags", "state"): "workflow state",
    ("insights_runs", "computed_at"): "row timestamp", ("insights_runs", "n_flags"): "count",
    ("interview_sessions", "status"): "workflow state",
    ("interview_turns", "session_id"): "id", ("interview_turns", "idx"): "order",
    ("interview_turns", "answered"): "flag",
    ("interview_reviews", "session_id"): "id", ("interview_reviews", "owner_id"): "user id",
    ("interview_allows", "session_id"): "id", ("interview_allows", "owner_id"): "user id",
    ("interview_allows", "recipient_id"): "user id", ("interview_allows", "can_export"): "permission flag",
    ("interview_allows", "can_annotate"): "permission flag",
    ("interview_allows", "can_close"): "permission flag",
    ("interview_allows", "consent_mark"): "which consent record the allow rests on",
    ("interview_allows", "expires"): "row timestamp", ("interview_allows", "revoked_at"): "row timestamp",
    ("interview_allows", "ended_reason"): "machine code",
    ("interview_share_notice", "reason"): "machine code", ("interview_share_notice", "seen_at"): "row timestamp",
    ("interview_looks", "seq"): "number of an audit row", ("interview_looks", "owner_id"): "user id",
    ("advocacy_items", "origin"): "who made the row: auto or manual",
    ("advocacy_items", "state"): "workflow state", ("advocacy_items", "request_id"): "id",
    ("advocacy_items", "received"): "flag",
    ("advocacy_letters", "request_id"): "id", ("advocacy_letters", "kind"): "which template",
    ("advocacy_log", "request_id"): "id", ("advocacy_log", "kind"): "class of log entry",
    ("advocacy_profile", "updated"): "row timestamp",
    ("advocacy_requests", "kind"): "class of request", ("advocacy_requests", "status"): "workflow state",
    ("advocacy_requests", "sent_how"): "channel, from a fixed list",
    ("advocacy_requests", "extended"): "flag",
    ("watch_events", "item_id"): "id of the reminder",
    ("watch_items", "cadence_n"): "repeat interval", ("watch_items", "cadence_unit"): "repeat interval",
    ("watch_items", "archived"): "flag",
}

# Nothing is open. Every column that says something about a person's care is
# sealed, tagged or emptied; the test fails if an entry is added here.
OPEN: dict = {}
