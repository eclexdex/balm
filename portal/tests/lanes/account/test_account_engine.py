"""Unit tests for balm.lanes.account.engine (pure library, no harness)."""
from __future__ import annotations

import re

from balm.core import audit_fields
from balm.core import consent as consent_mod
from balm.lanes.account import engine


def ev(seq, action="account.profile_update", actor_id="u_me",
       ts="2026-11-07T01:00:00"):
    return {"seq": seq, "ts": ts, "actor_id": actor_id, "action": action,
            "subject_user_id": "u_me", "target_type": None, "target_id": None,
            "meta": None, "hash": "h" * 64}


# ------------------------------------------------------------------ labels
def test_label_known():
    assert engine.label_for("auth.login_ok") == "Signed in"
    assert engine.label_for("account.export_download") == "Data export downloaded"


def test_label_unknown_fallback_prettifies():
    # an action nobody registered still gets a readable line, in a card that
    # has labels (imaging, labs) and in one that does not exist
    for action in ("imaging.view_frame", "labs.not_a_real_action", "new_card.first_thing"):
        assert action not in audit_fields.REGISTRY and action not in engine.ACTION_LABELS
    assert engine.label_for("imaging.view_frame") == "Imaging · view frame"
    assert engine.label_for("labs.not_a_real_action") == "Labs · not a real action"
    assert engine.label_for("new_card.first_thing") == "New Card · first thing"


def test_label_garbage_action_safe():
    assert engine.label_for("") == "Unknown"
    assert engine.label_for("no-dot") == "No-Dot"


def test_every_registered_action_has_a_plain_label():
    """The access history shows one row per audit event. Every action the
    product can write (balm.core.audit_fields.REGISTRY) has its own words
    here, so no row falls back to a prettified code such as "Meds · add"."""
    missing = sorted(a for a in audit_fields.REGISTRY if a not in engine.ACTION_LABELS)
    assert missing == [], f"no label in ACTION_LABELS for: {missing}"
    for action in audit_fields.REGISTRY:
        assert engine.label_for(action) == engine.ACTION_LABELS[action]
    assert engine.label_for("meds.add") == "Medicine added"
    assert engine.label_for("labs.upload") == "Lab report uploaded"
    assert engine.label_for("interview.answer") == "Interview question answered"
    assert engine.label_for("case.sheet_release") == "Doctor sheet released"
    assert engine.label_for("onboard.turn") == "Getting-started question answered, skipped or revisited"


def test_labels_are_fixed_plain_text():
    """A label is a short fragment a person reads: it starts with a capital,
    ends without a full stop, and carries no code (the " · " of the fallback,
    an underscore, a dotted name such as "meds.add") and no number, because a
    label is fixed text and never holds a value or an id."""
    for action, label in engine.ACTION_LABELS.items():
        assert isinstance(label, str) and label == label.strip() and label, action
        assert label[0].isupper(), f"{action}: {label!r} does not start with a capital"
        assert not label.endswith("."), f"{action}: {label!r} ends with a full stop"
        assert " · " not in label and "·" not in label, f"{action}: {label!r} looks like the fallback"
        assert "_" not in label, f"{action}: {label!r} has an underscore"
        assert not re.search(r"[A-Za-z0-9]\.[A-Za-z0-9]", label), f"{action}: {label!r} has a dotted code"
        assert not any(ch.isdigit() for ch in label), f"{action}: {label!r} has a number in it"
        assert "  " not in label and "\n" not in label, action


def test_labels_use_no_internal_words():
    """Names the code uses for things a person knows by another word (a
    stored file is not a "blob", a card is not a "lane") stay out of labels."""
    internal = ("blob", "lane", "job", "fhir", "ocr", "asr", "tts", "pgx", "dicom", "totp",
                "json", "csv", "api", "proposal", "allow", "ingest", "concordance", "orphan",
                "fixture", "snapshot", "consult", "gist", "sweep", "tuned")
    for action, label in engine.ACTION_LABELS.items():
        for word in internal:
            assert not re.search(rf"\b{word}\b", label.lower()), f"{word!r} in the label of {action}: {label!r}"


# Actions of ONE card that may read the same in the history, each set with the
# reason. Empty: every action of a card has words of its own. An action that
# is written at two different moments (imaging.ai_read: asked for, and done)
# is one action with one label, not a case for this list.
SAME_LABEL_ALLOWED: dict[frozenset, str] = {}


def test_no_two_actions_of_one_card_share_a_label():
    by_card_and_label: dict[tuple[str, str], list[str]] = {}
    for action, label in engine.ACTION_LABELS.items():
        by_card_and_label.setdefault((engine.category_for(action), label), []).append(action)
    shared = {frozenset(actions) for actions in by_card_and_label.values() if len(actions) > 1}
    unexplained = sorted(sorted(s) for s in shared - set(SAME_LABEL_ALLOWED))
    assert unexplained == [], f"actions of one card with the same label: {unexplained}"
    for actions, reason in SAME_LABEL_ALLOWED.items():
        assert reason.strip(), f"say why {sorted(actions)} may share a label"
        assert actions in shared, f"{sorted(actions)} no longer share a label: take them off the list"


def test_every_registered_action_falls_in_its_own_cards_area():
    """The area a row is filed under is the action's card, the word before
    the dot. The history filter offers the server's fixed list plus every
    area on screen and names each from that id (historyAreas / areaLabel in
    static/lanes/account/page.js, which drops an id of any other shape)."""
    for action in audit_fields.REGISTRY:
        area = engine.category_for(action)
        assert area == action.split(".", 1)[0] and area in audit_fields.DOMAINS, action
        assert re.fullmatch(r"[a-z][a-z0-9_-]*", area), action
    assert set(engine.CATEGORIES) <= audit_fields.DOMAINS
    assert engine.category_for("meds.add") == "meds"
    assert engine.category_for("onboard.turn") == "onboard"


def test_category():
    assert engine.category_for("auth.login_ok") == "auth"
    assert engine.category_for("account.export_start") == "account"
    assert engine.category_for("") == "unknown"


# ------------------------------------------------------------------ actors
def test_resolve_actor_self():
    a = engine.resolve_actor("u_me", subject_user_id="u_me", lookup=lambda _i: None)
    assert a == {"kind": "self", "display": "You", "role": "self"}


def test_resolve_actor_clinician_shows_display_and_role():
    row = {"display_name": "Dr. Synthetic", "role": "clinician", "disabled": False}
    a = engine.resolve_actor("u_c", subject_user_id="u_me",
                             lookup=lambda i: row if i == "u_c" else None)
    assert a["kind"] == "clinician"
    assert a["display"] == "Dr. Synthetic"
    assert a["role"] == "clinician"
    assert "@" not in a["display"]  # never an email


def test_resolve_actor_admin():
    row = {"display_name": "Ops Admin", "role": "admin", "disabled": False}
    a = engine.resolve_actor("u_a", subject_user_id="u_me", lookup=lambda _i: row)
    assert a["kind"] == "admin" and a["role"] == "admin"


def test_resolve_actor_deleted_and_system():
    assert engine.resolve_actor("u_gone", subject_user_id="u_me",
                                lookup=lambda _i: None)["kind"] == "deleted"
    assert engine.resolve_actor(None, subject_user_id="u_me",
                                lookup=lambda _i: {})["kind"] == "system"


# ---------------------------------------------------------------- collapse
def _view_event(seq, kind="self", action="account.profile_update"):
    actor = {"kind": kind, "display": "You" if kind == "self" else "Dr. X",
             "role": kind}
    return {"type": "event", "seq": seq, "ts": f"2026-11-07T0{seq % 10}:00:00",
            "action": action, "label": action, "category": "account",
            "actor": actor, "target_type": None, "target_id": None,
            "meta": {}, "hash": "h", "proof_href": f"/p/{seq}"}


def test_collapse_groups_long_self_runs():
    evs = [_view_event(1), _view_event(2), _view_event(3), _view_event(4)]
    out = engine.collapse_own(evs)
    assert len(out) == 1 and out[0]["type"] == "group"
    assert out[0]["count"] == 4
    assert [i["seq"] for i in out[0]["items"]] == [1, 2, 3, 4]


def test_collapse_keeps_short_runs_flat():
    evs = [_view_event(1), _view_event(2)]
    out = engine.collapse_own(evs)
    assert all(e["type"] == "event" for e in out) and len(out) == 2


def test_collapse_never_groups_others():
    evs = [_view_event(1, "self"), _view_event(2, "admin"),
           _view_event(3, "self"), _view_event(4, "clinician")]
    out = engine.collapse_own(evs)
    assert [e["type"] for e in out] == ["event"] * 4
    assert [e["actor"]["kind"] for e in out] == ["self", "admin", "self",
                                                 "clinician"]


def test_collapse_group_timestamps():
    evs = [_view_event(5), _view_event(4), _view_event(3)]  # newest-first
    g = engine.collapse_own(evs)[0]
    assert g["to_ts"] == evs[0]["ts"] and g["from_ts"] == evs[-1]["ts"]


# ------------------------------------------------------------ history view
def test_history_view_shapes_events():
    rows = [ev(7, "consent.allow", "u_me"), ev(6, "imaging.view", "u_c")]
    out = engine.history_view(rows, user_id="u_me", lookup=lambda _i: None,
                              limit=50, fetched=2, before_seq=None,
                              filters={"actor": "all", "category": None, "q": None})
    e = out["events"][0]
    assert e["seq"] == 7 and e["label"] == "Consent allowed"
    assert e["category"] == "consent"
    assert e["proof_href"] == "/api/account/history/7/proof"
    assert "ip" not in e  # hashed IPs are never shown
    assert out["page"]["has_more"] is False
    assert out["page"]["next_before_seq"] is None


def test_history_view_has_more_marker():
    rows = [ev(i) for i in range(5, 0, -1)]
    out = engine.history_view(rows, user_id="u_me", lookup=lambda _i: None,
                              limit=3, fetched=4, before_seq=None,
                              filters={"actor": "all", "category": None, "q": None})
    assert out["page"]["has_more"] is True


def test_history_view_collapses_and_counts():
    rows = [ev(i) for i in range(6, 0, -1)]  # 6 self events
    out = engine.history_view(rows, user_id="u_me", lookup=lambda _i: None,
                              limit=50, fetched=6, before_seq=None,
                              filters={"actor": "all", "category": None, "q": None})
    assert out["own_actions_collapsed"] == 6
    assert out["events"][0]["type"] == "group"


# ----------------------------------------------------------------- filters
def test_apply_filters_actor_self_vs_others():
    rows = [ev(3, "account.profile_update", "u_me"),
            ev(2, "imaging.view", "u_c"),
            ev(1, "account.password_change", "u_me")]
    self_rows = engine.apply_filters(rows, user_id="u_me", actor="self",
                                     category=None, q=None)
    other_rows = engine.apply_filters(rows, user_id="u_me", actor="others",
                                      category=None, q=None)
    assert [r["seq"] for r in self_rows] == [3, 1]
    assert [r["seq"] for r in other_rows] == [2]


def test_apply_filters_category_and_q():
    rows = [ev(3, "consent.allow", "u_me"), ev(2, "account.export_start", "u_me"),
            ev(1, "imaging.view", "u_c")]
    by_cat = engine.apply_filters(rows, user_id="u_me", actor="all",
                                  category="consent", q=None)
    assert [r["action"] for r in by_cat] == ["consent.allow"]
    by_q = engine.apply_filters(rows, user_id="u_me", actor="all",
                                category=None, q="export")
    assert [r["action"] for r in by_q] == ["account.export_start"]
    by_label = engine.apply_filters(rows, user_id="u_me", actor="all",
                                    category=None, q="signed in")
    assert by_label == []


# ----------------------------------------------------------- consent texts
def test_consent_texts_cover_every_scope_in_order():
    payload = engine.consent_texts_payload()
    assert payload["version"] == engine.CONSENT_TEXT_VERSION >= 2
    assert [t["scope"] for t in payload["texts"]] == list(consent_mod.SCOPES)
    for t in payload["texts"]:
        assert t["title"] and t["plain"] and t["allows"] and t["stops"]
        assert len(t["plain"]) > 40  # actually plain language, not a stub


def test_consent_texts_plain_language_no_jargon_tokens():
    banned = ("sha", "aes", "gcm", "totp", "rfc", "sqlite", "udk", "hmac",
              "token", "api", "sql", "json")
    import re

    for t in engine.consent_texts_payload()["texts"]:
        text = (t["title"] + " " + t["plain"]).lower()
        for b in banned:
            assert not re.search(rf"\b{b}\b", text), \
                f"{b} leaked into {t['scope']}"


def test_swarm_consent_describes_the_adaptive_roster_not_the_old_fixed_panel():
    swarm = engine.CONSENT_TEXTS["swarm"]
    text = " ".join([swarm["title"], swarm["plain"], swarm["allows"],
                     swarm["stops"]]).lower()
    # the reviewers are chosen per question from the records in it
    assert "chosen to fit the records" in text
    assert "skeptic" in text and "evidence grader" in text and "referee" in text
    assert "held until you release" in text
    # the old wording promised five fixed seats whatever the records were
    assert "(radiology, labs, genetics, literature and a skeptic)" not in text
    assert "multi-agent" not in text
    # the card is called "Swarm review" everywhere else in the app
    assert "swarm review" in swarm["title"].lower()
    assert engine.CONSENT_TEXT_VERSION >= 3


def test_the_literature_team_is_described_under_the_two_consents_it_needs():
    """The team runs under "literature" and "ai_processing" (balm.core.lit_team
    SCOPES). It reads published papers for a question the person types and
    never their records, so it is not under the Swarm consent."""
    from balm.core import lit_team

    assert lit_team.SCOPES == ("store", "literature", "ai_processing")
    literature, ai, swarm = (engine.CONSENT_TEXTS[s] for s in ("literature", "ai_processing", "swarm"))
    words = " ".join([literature["plain"], literature["allows"], literature["stops"]])
    assert "Literature team" in literature["plain"]
    assert "only for the medical topics it recognises in your question" in words
    assert "never for the question as you typed it and never for anything in your records" in words
    assert "answers from those papers alone" in words
    assert "also needs the built-in AI" in words
    assert "Literature team reviews of published papers" in literature["allows"]
    assert "Literature team cannot start a review" in literature["stops"]
    assert "Literature team" in ai["plain"] and "they never see your records" in ai["plain"]
    assert "Literature team" in ai["allows"]
    for part in ("title", "plain", "allows", "stops"):
        assert "Literature team" not in swarm[part], "the Swarm consent is about a person's own records"
    # the titles are quoted on other pages: they did not change
    assert literature["title"] == "Search medical literature for my questions"
    assert ai["title"] == "Let the built-in AI help read my records"
    assert engine.CONSENT_TEXT_VERSION >= 6


def test_the_ask_card_is_described_under_the_two_consents_it_needs():
    """Ask answers a typed question from the person's own records. It needs
    "ai_processing" (the AI writes the answer) and "swarm" (the consent under
    which a card reads across the other cards); both texts say so plainly."""
    from balm.lanes.ask import routes as ask_routes

    assert ask_routes.REQUIRED_CONSENTS == ("store", "ai_processing", "swarm")
    assert ask_routes.READ_CONSENT == "swarm"
    ai, swarm = engine.CONSENT_TEXTS["ai_processing"], engine.CONSENT_TEXTS["swarm"]
    assert "On the Ask card the same AI writes the answer to a question you type" in ai["plain"]
    assert "using only what your own records say" in ai["plain"]
    assert "Ask also needs the Swarm review permission" in ai["plain"]
    assert "answers on the Ask card" in ai["allows"]
    assert "The Ask card works under this permission too" in swarm["plain"]
    assert "looks through what you have in your other cards (visits, records, labs, medicines, imaging, " \
           "cases and the reviews you released)" in swarm["plain"]
    assert "Asking questions on the Ask card" in swarm["allows"]
    assert "the Ask card cannot answer new questions" in swarm["stops"]
    assert "past answers stay readable" in swarm["stops"]
    # the titles are quoted on other pages (Ask's own among them): they did not change
    assert ai["title"] == "Let the built-in AI help read my records"
    assert swarm["title"] == "Run a Swarm review of my records"
    # what the AI text promises about where the data goes is pinned in
    # test_consent_texts_say_what_the_product_does (v8)
    assert "No outside company or cloud service receives any of it" in ai["plain"]
    assert engine.CONSENT_TEXT_VERSION >= 7


def test_consent_texts_say_what_the_product_does():
    """Security review 2026-11-10: two texts promised more than the code did."""
    ai = engine.CONSENT_TEXTS["ai_processing"]
    # the models are on the operator's other computers, not on this server
    assert "runs on this server only" not in ai["plain"]
    assert "they are not this server" in ai["plain"]
    assert "sent to them over that private network" in ai["plain"]
    assert "set up not to keep it" in ai["plain"]
    assert "No outside company or cloud service receives any of it" in ai["plain"]
    share = engine.CONSENT_TEXTS["share_clinician"]
    # the switch alone opens nothing; sharing is one interview to one named clinician
    assert "On its own it shows nothing to anyone" in share["plain"]
    assert "one interview with one clinician you name" in share["plain"]
    assert "No clinician or administrator account can open your records because this switch is on" in share["plain"]
    assert "written to your access history with their name" in share["plain"]
    assert "a clinician you invited" not in share["plain"].lower()
    assert "Nothing is shared until you do one of these" in share["allows"]
    assert "stays stopped if you turn this back on" in share["stops"]
    assert share["title"] == "Let a clinician see my shared records"
    assert engine.CONSENT_TEXT_VERSION >= 8
    assert engine.consent_texts_payload()["version"] == 8
    # every look by a named clinician has a plain label in the access history
    for action in ("interview.shared_read", "interview.shared_export", "interview.shared_note",
                   "interview.shared_close", "interview.share_allow", "interview.share_revoke",
                   "interview.share_code_new"):
        assert engine.label_for(action) == engine.ACTION_LABELS[action]
        assert "interview" in engine.label_for(action).lower() or "sharing" in engine.label_for(action).lower()


def test_web_lookup_consent_says_what_leaves_and_who_may_keep_it(monkeypatch):
    text = engine.CONSENT_TEXTS["meds_web_lookup"]
    assert text["scope"] == "meds_web_lookup" and text["default"] is False
    plain = text["plain"]
    # only medicine names, nothing else about the person
    assert "Only the names of medicines are sent" in plain
    assert "not your name, your dates, your conditions or anything else in your records" in plain
    # where they go, and what BALM cannot promise
    assert "operator's own search gateway" in plain and "public drug-information sources" in plain
    assert "public web search engines" in plain
    assert "receive the medicine names and may keep them; BALM cannot control that" in plain
    assert "up to six hours" in plain
    assert "access history" in plain
    # without it the check still runs, locally, and what already left cannot be recalled
    assert "only BALM's own medical library" in text["stops"]
    assert "cannot be taken back" in text["stops"]
    assert "Nothing is sent to any outside service" not in plain   # that promise belongs to another consent
    assert engine.CONSENT_TEXT_VERSION >= 5
    assert engine.CONSENT_TEXTS_ORDER[-1] == "meds_web_lookup"
    # the screen offers a text only for a scope the server can record
    base = tuple(s for s in consent_mod.SCOPES if s != "meds_web_lookup")
    monkeypatch.setattr(consent_mod, "SCOPES", base)
    assert [t["scope"] for t in engine.consent_texts_payload()["texts"]] == list(base)
    monkeypatch.setattr(consent_mod, "SCOPES", (*base, "meds_web_lookup"))
    payload = engine.consent_texts_payload()
    assert [t["scope"] for t in payload["texts"]] == [*base, "meds_web_lookup"]
    assert payload["texts"][-1] is text and payload["version"] == engine.CONSENT_TEXT_VERSION


def test_lookup_events_have_plain_labels_in_the_access_history():
    assert engine.label_for("web.search") == "Medicine names searched on the web"
    assert engine.label_for("web.fetch") == "Medicine name looked up in a public drug-information source"
    assert engine.label_for("meds.interactions") == "Medicine interaction check finished"


# ------------------------------------------------------------- summaries
def test_last_export_from_audit_states():
    def row(action, ts, target=None):
        return {"action": action, "ts": ts, "target_id": target}
    assert engine.last_export_from_audit([])["state"] == "never"
    assert engine.last_export_from_audit(
        [row("account.export_start", "t1", "j1")])["state"] == "ready_or_running"
    assert engine.last_export_from_audit(
        [row("account.export_download", "t2", "j1"),
         row("account.export_start", "t1", "j1")]) == {
        "state": "downloaded", "ts": "t2", "job_id": "j1"}


def test_account_summary_rows_and_badge():
    consents = {"store": True, "ai_processing": True, "literature": False,
                "swarm": False, "share_clinician": False}
    rows = engine.account_summary_rows(
        two_factor_on=True, sessions_active=2, consents=consents,
        last_export={"state": "never", "ts": None, "job_id": None})
    assert rows[0] == {"label": "Two-factor", "value": "On",
                       "hint": "authenticator app"}
    assert rows[1]["value"] == "2"
    assert rows[2]["value"] == "2 of 5 allowed"
    assert rows[3]["value"] == "Never"
    assert engine.card_badge(two_factor_on=True) == {"text": "2FA on",
                                                     "tone": "pass"}
    assert engine.card_badge(two_factor_on=False)["tone"] == "hold"


def test_card_summary_out_tile_shape():
    out = engine.card_summary_out(
        two_factor_on=False, sessions_active=1,
        consents={"store": True, "ai_processing": False, "literature": False,
                  "swarm": False, "share_clinician": False},
        last_export={"state": "never", "ts": None, "job_id": None},
        as_of="2026-11-07T00:00:00")
    assert out["source"] == "balm account lane"
    assert out["as_of"] == "2026-11-07T00:00:00"
    assert len(out["rows"]) == 4 and out["badge"]["tone"] == "hold"


# ----------------------------------------------------------- export view
class _Job:
    def __init__(self, id_="j_1", status="done", progress=100, error=None):
        self.id, self.status = id_, status
        self.progress, self.error = progress, error
        self.kind = "account.export"
        self.created = self.updated = "2026-11-07T00:00:00"


def test_export_status_view_ready_then_downloaded():
    job = _Job()
    v1 = engine.export_status_view(job, downloaded_job_ids=set())
    assert v1["state"] == "ready"
    assert v1["download_href"] == "/api/account/export/j_1"
    v2 = engine.export_status_view(job, downloaded_job_ids={"j_1"})
    assert v2["state"] == "downloaded" and v2["download_href"] is None


def test_export_status_view_running_and_failed():
    assert engine.export_status_view(
        _Job(status="running", progress=40), downloaded_job_ids=set()
    )["state"] == "running"
    failed = engine.export_status_view(
        _Job(status="failed", error="boom"), downloaded_job_ids=set())
    assert failed["state"] == "failed" and failed["error"] == "boom"


def test_downloaded_job_ids_from_audit():
    rows = [{"action": "account.export_download", "target_id": "j1"},
            {"action": "account.export_start", "target_id": "j1"},
            {"action": "account.export_download", "target_id": None}]
    assert engine.downloaded_job_ids_from_audit(rows) == {"j1"}


def test_store_consent_says_documents_are_read_without_the_ai():
    """ERRATA E22 amendment: storing reads a document's text on this server without a model."""
    plain = engine.CONSENT_TEXTS["store"]["plain"]
    assert "reads its text on this server, without the AI" in plain


# ------------------------------------------------------- what an entry touched
def _target_types() -> dict:
    """{target type: what its id may be} over every registered action."""
    out: dict = {}
    for entry in audit_fields.REGISTRY.values():
        for kind, ids in entry["targets"].items():
            out.setdefault(kind, []).append(ids)
    return out


def test_every_registered_target_type_has_a_plain_phrase():
    """Under each entry the access history says what the action touched.
    Every target type the product can write has its own words here, so no
    entry shows a type word such as "records_item" or "advocacy_gap"; and the
    table lists nothing the product cannot write."""
    registered = set(_target_types())
    missing = sorted(registered - set(engine.TARGET_WORDS))
    assert missing == [], f"no phrase in TARGET_WORDS for: {missing}"
    assert sorted(set(engine.TARGET_WORDS) - registered) == [], "phrases for types nothing writes"
    for kind in registered:
        assert engine.target_words(kind) == engine.TARGET_WORDS[kind]
    assert engine.target_words("records_item", "aa11bb22cc33dd44") == "a record"
    assert engine.target_words("advocacy_gap") == "a missing-record entry"
    assert engine.target_words("lane", "labs") == "the Labs card"


def test_a_card_and_a_consent_are_named_from_their_fixed_codes():
    """The two target types whose id is a fixed code say which one it was:
    every code the registry allows has a name."""
    types = _target_types()
    lanes = set().union(*[ids for ids in types["lane"] if isinstance(ids, frozenset)])
    assert lanes and sorted(lanes - set(engine.CARD_WORDS)) == [], "a card code with no name"
    for code in lanes:
        said = engine.target_words("lane", code)
        assert said == f"the {engine.CARD_WORDS[code]} card"
        assert engine.CARD_WORDS[code][0].isupper(), "a card's name, not its code"
    consents = set().union(*[ids for ids in types["consent"] if isinstance(ids, frozenset)])
    assert consents == set(consent_mod.SCOPES)
    for scope in consents:
        assert engine.target_words("consent", scope) == f"the consent “{engine.CONSENT_TEXTS[scope]['title']}”"
    # a code nobody registered: the general words, never the code
    assert engine.target_words("lane", "brand_new") == "one of your cards"
    assert engine.target_words("consent", "brand_new") == "a consent"


def test_target_phrases_are_fixed_plain_text():
    """A phrase is a few plain words that follow the entry's own line: it
    starts with a small word (a, an, the, your, one), ends without a full
    stop, and carries no code (an underscore, a dotted name), no number and
    none of the words the code uses for things."""
    internal = ("blob", "lane", "job", "fhir", "ocr", "asr", "tts", "pgx", "dicom", "totp",
                "json", "csv", "api", "proposal", "allow", "ingest", "concordance", "orphan",
                "fixture", "snapshot", "consult", "gist", "sweep", "tuned", "instance", "item id")
    phrases = dict(engine.TARGET_WORDS)
    phrases.update({f"lane:{c}": engine.target_words("lane", c) for c in engine.CARD_WORDS})
    for kind, phrase in phrases.items():
        assert isinstance(phrase, str) and phrase == phrase.strip() and phrase, kind
        assert phrase.split()[0] in ("a", "an", "the", "your", "one"), f"{kind}: {phrase!r}"
        assert not phrase.endswith("."), kind
        assert "_" not in phrase and not re.search(r"[A-Za-z0-9]\.[A-Za-z0-9]", phrase), f"{kind}: {phrase!r}"
        assert not any(ch.isdigit() for ch in phrase), kind
        for word in internal:
            assert not re.search(rf"\b{word}\b", phrase.lower()), f"{word!r} in the phrase of {kind}: {phrase!r}"
        assert phrase != kind.split(":")[0]


def test_a_type_with_no_phrase_says_nothing():
    for kind in ("brand_new_type", "", None, "records_item_v2"):
        assert engine.target_words(kind, "aa11bb22cc33dd44") == ""


def test_history_rows_carry_the_phrase_for_what_they_touched():
    rows = [dict(ev(3, "records.item_add"), target_type="records_item", target_id="aa11bb22cc33dd44"),
            dict(ev(2, "imaging.context_read"), target_type="lane", target_id="labs"),
            dict(ev(1, "account.profile_update"))]
    out = engine.history_view(rows, user_id="u_me", lookup=lambda _i: None, limit=10, fetched=3,
                              before_seq=None, filters={}, collapse=False)
    said = [(e["target_type"], e["target_words"]) for e in out["events"]]
    assert said == [("records_item", "a record"), ("lane", "the Labs card"), (None, "")]
    for e in out["events"]:
        assert "aa11bb22cc33dd44" not in e["target_words"] and "_" not in e["target_words"]
