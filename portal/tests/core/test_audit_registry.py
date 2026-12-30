"""What an audit row may say (security review H6).

Two halves:

* a structural test that reads every audit call site in the application
  (balm/ and deploy/) and fails when one writes an action, a detail field or
  a target type that balm.core.audit_fields does not list. Adding an audit
  call means listing it there; nothing here needs to change for an ordinary
  call (literal action, literal detail dict);
* behaviour tests of the check itself: production withholds and counts and
  never fails the request, a test run raises, hand-written test rows and the
  chain, the mirror and the proof are as they were.
"""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from balm.anchor import service as anchor_service
from balm.core import audit, audit_fields
from core_conftest import mkuser

ROOT = Path(__file__).resolve().parents[2]
SCAN = ("balm", "deploy")
REF = "0123456789abcdef"            # the shape of an id minted here

# ----------------------------------------------------------- call-site reader
# Functions that only pass an audit call on. The call inside them is not
# checked (its action and detail are parameters); every call TO them is.
#   (file, function) -> how a call to it is read: (callee name, index of the
#   action argument, index of the detail argument or None, fields it adds)
FORWARDERS = {
    ("balm/core/web.py", "RequestContext.audit"): None,          # rc.audit(...): read as any .audit( call
    ("balm/anchor/cli.py", "_core_adapters.audit"): None,        # deps.audit(...)
    ("balm/lanes/anchor/routes.py", "_CoreDeps.audit"): None,
    ("balm/lanes/proof/routes.py", "_AuditLeafSource.audit"): None,
    ("balm/core/admin.py", "_audit_on"): ("_audit_on", 1, 3, ()),
    ("balm/core/auth.py", "_refused"): ("_refused", 1, None, ("reason",)),
    ("balm/core/ai.py", "_audit_lit"): ("_audit_lit", 0, 5, ("purpose", "latency_ms", "ok")),
    ("balm/lanes/library/lit.py", "LitSearch._record"): ("_record", 0, 4, ("purpose", "ok", "latency_ms")),
}
# Call sites whose action or detail is not a literal, with what each can
# write (read from the code beside it; "fields" is one list, or one per
# action). A new one fails until it is listed here, which is the moment to
# check what it can carry.
DYNAMIC = {
    ("balm/core/weblookup.py", "WebLookup._call"): {
        "actions": ("web.search", "web.fetch"),
        "fields": {"web.search": ("kind", "purpose", "names", "words", "attempt"),
                   "web.fetch": ("kind", "purpose", "names", "source", "attempt")}},
    ("balm/lanes/advocacy/routes.py", "receive_item"): {
        "actions": ("advocacy.item_received",), "fields": ("received", "status", "linked")},
    ("balm/core/onboard_tune.py", "apply_profile"): {
        "actions": ("onboard.tuned",), "fields": ("profile_version", "focus_n")},
    ("balm/lanes/interview/sharing.py", "record_look"): {
        "actions": ("interview.shared_read", "interview.shared_export", "interview.shared_note",
                    "interview.shared_close"),
        "fields": ("session", "allow", "turns", "notes", "format")},
    ("deploy/timeline_sweep.py", "apply"): {
        "actions": ("timeline.orphan_sweep",),
        "fields": ("removed", "accounts", "undecided", "meds.start")},
}
_AUDIT_NAMES = ("audit", "audit_mod", "core_audit")


def _strings(node):
    """The strings a node can be when it is a literal or a choice of literals."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        a, b = _strings(node.body), _strings(node.orelse)
        return a + b if a is not None and b is not None else None
    return None


def _keys(node):
    """The field names of a detail argument, or None when it is not literal."""
    if node is None or (isinstance(node, ast.Constant) and node.value is None):
        return []
    if isinstance(node, ast.Dict):
        out = []
        for key in node.keys:
            if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                return None                       # **spread or a computed name
            out.append(key.value)
        return out
    if isinstance(node, ast.IfExp):
        a, b = _keys(node.body), _keys(node.orelse)
        return sorted(set(a) | set(b)) if a is not None and b is not None else None
    return None


class _Sites(ast.NodeVisitor):
    def __init__(self, rel: str):
        self.rel = rel
        self.stack: list[str] = []
        self.found: list[dict] = []

    def _scoped(self, node):
        self.stack.append(node.name)
        self.generic_visit(node)
        self.stack.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _scoped

    def visit_Call(self, node):
        self.generic_visit(node)
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        arg = lambda i: node.args[i] if i is not None and len(node.args) > i else None  # noqa: E731
        action = detail = None
        extra: tuple = ()
        if (isinstance(func, ast.Attribute) and func.attr == "record"
                and isinstance(func.value, ast.Name) and func.value.id in _AUDIT_NAMES):
            action, detail = kw.get("action", arg(1)), kw.get("meta")
        elif isinstance(func, ast.Attribute) and func.attr in ("audit", "_audit"):
            action, detail = kw.get("action", arg(0)), kw.get("meta", arg(1))
        else:
            for (rel, _fn), how in FORWARDERS.items():
                if how and rel == self.rel and how[0] == name:
                    action, detail, extra = arg(how[1]), arg(how[2]), how[3]
                    break
            else:
                return
        if action is None:
            return                                # e.g. a helper that happens to be called _audit
        where = ".".join(self.stack[-2:]) if self.stack else "<module>"
        keys = _keys(detail)
        self.found.append({
            "file": self.rel, "function": where, "line": node.lineno,
            "actions": _strings(action),
            "fields": None if keys is None else sorted(set(keys) | set(extra)),
            "targets": _strings(kw["target_type"]) if "target_type" in kw else [],
            "has_target_id": "target_id" in kw,
        })


def call_sites() -> list[dict]:
    out: list[dict] = []
    for top in SCAN:
        for path in sorted((ROOT / top).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if rel == "balm/core/audit.py":
                continue
            reader = _Sites(rel)
            reader.visit(ast.parse(path.read_text(encoding="utf-8")))
            out.extend(reader.found)
    return out


def _site_id(site: dict) -> tuple[str, str]:
    return site["file"], site["function"]


def _is_literal(site: dict) -> bool:
    return site["actions"] is not None and site["fields"] is not None and site["targets"] is not None


def _known_field(action: str, field: str) -> bool:
    entry = audit_fields.REGISTRY[action]
    return (field in entry["fields"]
            or (entry["numbered"] is not None and entry["numbered"].fullmatch(field) is not None)
            or audit_fields.is_pending(action, field))


def what_each_action_writes() -> dict[str, dict]:
    """action -> {"fields": set, "targets": set, "has_target_id": bool} over
    every call site (literal ones as read, the others as declared above)."""
    out: dict[str, dict] = {}
    for site in call_sites():
        if _site_id(site) in FORWARDERS:
            continue
        declared = DYNAMIC.get(_site_id(site))
        actions = declared["actions"] if declared else site["actions"]
        fields = declared["fields"] if declared else site["fields"]
        for action in actions or ():
            seen = out.setdefault(action, {"fields": set(), "targets": set(), "has_target_id": False})
            seen["fields"] |= set((fields[action] if isinstance(fields, dict) else fields) or ())
            seen["targets"] |= set(site["targets"] or ())
            seen["has_target_id"] |= site["has_target_id"]
    return out


# --------------------------------------------------------- the structural test
def test_the_reader_finds_the_call_sites():
    sites = call_sites()
    assert len(sites) > 200, "the reader lost most of the application's audit calls"
    files = {s["file"] for s in sites}
    for expected in ("balm/lanes/meds/routes.py", "balm/core/auth.py", "balm/core/ai.py",
                     "balm/anchor/service.py", "deploy/selftest_fixture.py"):
        assert expected in files, expected


def test_every_call_site_that_is_not_literal_is_a_known_one():
    """A call whose action or detail is built at run time cannot be read by
    this test, so each one is listed above with what it can write."""
    found = {_site_id(s) for s in call_sites() if not _is_literal(s)}
    known = set(FORWARDERS) | set(DYNAMIC)
    assert found - known == set(), (
        "new audit call sites with a computed action or detail; write the detail as a "
        "literal dict, or list the site in DYNAMIC with what it can write: "
        f"{sorted(found - known)}")
    assert known - found == set(), f"listed here but no longer in the code: {sorted(known - found)}"


def test_every_audit_call_writes_only_what_is_registered():
    """THE guard: a new action, a new detail field or a new target type at
    any audit call in balm/ or deploy/ fails here until audit_fields lists it."""
    problems = []
    for action, seen in sorted(what_each_action_writes().items()):
        if action not in audit_fields.REGISTRY:
            problems.append(f"{action}: action is not registered")
            continue
        entry = audit_fields.REGISTRY[action]
        for field in sorted(seen["fields"]):
            if not _known_field(action, field):
                problems.append(f"{action}: detail field {field!r} is not registered")
        for target in sorted(seen["targets"]):
            if target not in entry["targets"]:
                problems.append(f"{action}: target type {target!r} is not registered")
        if seen["has_target_id"] and not entry["targets"]:
            problems.append(f"{action}: a target id is passed but no target is registered")
    assert not problems, "register these in balm/core/audit_fields.py:\n  " + "\n  ".join(problems)


def test_the_registry_lists_nothing_that_no_call_writes():
    """A registered action or field that nothing writes is a hole waiting for
    a value, and a pending entry whose call site was fixed has to go."""
    seen = what_each_action_writes()
    unused = sorted(set(audit_fields.REGISTRY) - set(seen))
    assert unused == [], f"registered actions that no audit call writes: {unused}"
    stale = []
    for action, patterns in audit_fields.PENDING.items():
        names = set(seen.get(action, {}).get("fields", ()))
        if seen.get(action, {}).get("has_target_id"):
            names.add("@target")
        import re as _re
        for pattern in patterns:
            if not any(_re.fullmatch(pattern, name) for name in names):
                stale.append(f"{action}: {pattern}")
    assert stale == [], f"pending entries whose call site no longer passes the field: {stale}"


def test_pending_fields_are_not_also_registered():
    for action, patterns in audit_fields.PENDING.items():
        assert action in audit_fields.REGISTRY, action
        for pattern in patterns:
            assert pattern not in audit_fields.REGISTRY[action]["fields"], (action, pattern)


def test_codes_are_short_fixed_words_and_no_kind_admits_free_text():
    for action, entry in audit_fields.REGISTRY.items():
        assert audit._ACTION_RE.fullmatch(action), action
        for field, kind in entry["fields"].items():
            assert audit._META_KEY_RE.fullmatch(field), (action, field)
            if isinstance(kind, frozenset):
                for code in kind:
                    assert audit._META_VAL_RE.fullmatch(code) and len(code) <= 32, (action, field, code)
            else:
                assert isinstance(kind, audit_fields.Kind), (action, field)
    for kind in (audit_fields.REF, audit_fields.DIGEST, audit_fields.LABEL, audit_fields.ROWNUM,
                 audit_fields.HEX, audit_fields.ACTION, audit_fields.MODEL):
        for text in ("Jane Doe", "2026-11-10", "13.5 mg/dL", "metformin 500 mg", "NCT01234567",
                     "pubmed:00000001", "E11.9", "", "a b", "x\ny", "A" * 65):
            if kind is audit_fields.ACTION:
                assert not audit_fields.allows(kind, text), (kind, text)
            else:
                assert not kind.allows(text), (kind, text)
    # ids as the application mints them
    for minted in (REF, "j_" + "ab12" * 6, "st_0123456789abcdef", REF + "p0a1b2c3d", "f" * 32):
        assert audit_fields.REF.allows(minted), minted


def _codes(action: str, field: str) -> frozenset:
    return audit_fields.REGISTRY[action]["fields"][field]


def test_code_sets_are_the_closed_sets_the_code_defines():
    """A registered code set that copies a table in the code is that table:
    a word added there has to be registered here (and the other way round)."""
    from balm.core import auth, onboard_flow, onboard_profile
    from balm.lanes.careteam import engine as careteam
    from balm.lanes.imaging import jobs as imaging_jobs
    from balm.lanes.litteam import engine as litteam
    from balm.lanes.records import engine as records
    from balm.lanes.watch import engine as watch
    assert _codes("lit.team_answer", "reason") == frozenset(litteam.REASONS)
    assert _codes("imaging.ingest", "modality") == frozenset(imaging_jobs.AUDIT_MODALITIES) | {
        "mixed", "other", "none"}
    passwords = {"password_" + rule for rule in audit_fields._PASSWORD_RULES}
    assert passwords | set(auth.INVITE_REFUSALS) <= _codes("auth.invite_reject", "reason")
    assert passwords <= _codes("auth.reset_reject", "reason")
    assert _codes("onboard.turn", "step") == frozenset(onboard_profile.STEPS) | {"done"}
    assert _codes("onboard.advance", "to") == frozenset(onboard_flow.STATES)
    assert _codes("onboard.step", "to") == frozenset(onboard_flow.ALL_STEPS)
    assert _codes("careteam.person_add", "role") == frozenset(careteam.ROLES)
    assert _codes("careteam.allow_add", "cls") == frozenset(careteam.SCOPE_CLASSES) | {"none"}
    assert _codes("records.item_add", "kind") == frozenset(records.KINDS)
    assert _codes("records.document_add", "doc_kind") == frozenset(records.DOC_KINDS)
    assert _codes("watch.create", "category") == frozenset(watch.CATEGORIES)
    assert _codes("watch.create", "unit") == frozenset(watch.CADENCE_UNITS)


def test_a_model_name_is_one_this_server_is_configured_with():
    from balm.core import ai, config
    for alias in (*config.CHAT_MODEL_PINS, config.VISION_MODEL_PIN, *ai.MODELS.values()):
        assert audit_fields.MODEL.allows(alias), alias
    for other in ("other-model", "fixed-model", "metformin", "a local model", ""):
        assert not audit_fields.MODEL.allows(other), other
    assert audit_fields.REGISTRY["ai.call"]["fields"]["model"] is audit_fields.MODEL
    assert audit_fields.REGISTRY["insights.explain"]["fields"]["model"] is audit_fields.MODEL


# ------------------------------------------------------- behaviour of the check
@pytest.fixture()
def production(core):
    """The check as production runs it: withhold and count, never raise."""
    audit.set_strict(False)
    yield core
    audit.set_strict(None)


def _row(seq: int) -> dict:
    con = audit.db.get_db()
    return dict(con.execute("SELECT * FROM audit_log WHERE seq=?", (seq,)).fetchone())


def test_production_writes_registered_detail_as_it_is(production):
    uid = mkuser()
    seq = audit.record(uid, "records.item_add", subject_user_id=uid, target_type="records_item",
                       target_id=REF, meta={"kind": "problem", "coded": True, "source": "manual"})
    row = _row(seq)
    assert (row["action"], row["target_type"], row["target_id"]) == ("records.item_add", "records_item", REF)
    assert json.loads(row["meta_json"]) == {"kind": "problem", "coded": True, "source": "manual"}


@pytest.mark.parametrize("value", ["Metformin 500 mg", "metformin", "195967001", "2026-11-10",
                                   "NCT01234567", "pubmed:00000001", "scan of left knee.pdf",
                                   ["a"], {"a": 1}, None, float("nan")])
def test_production_withholds_any_other_value_and_goes_on(production, value):
    uid = mkuser()
    before = audit.withheld_counts().get("records.item_add", 0)
    seq = audit.record(uid, "records.item_add", subject_user_id=uid, target_type="records_item",
                       target_id=REF, meta={"kind": value, "coded": False, "source": "manual"})
    meta = json.loads(_row(seq)["meta_json"])
    assert meta == {"kind": audit.WITHHELD, "coded": False, "source": "manual", audit.WITHHELD_COUNT: 1}
    assert audit.withheld_counts()["records.item_add"] == before + 1
    assert audit.verify_chain().ok


def test_production_drops_an_unregistered_field_name_and_all(production):
    uid = mkuser()
    seq = audit.record(uid, "meds.add", subject_user_id=uid, target_type="med", target_id=REF,
                       meta={"coded": True, "name": "metformin", "Metformin 500 mg": 1})
    text = _row(seq)["meta_json"]
    assert json.loads(text) == {"coded": True, audit.WITHHELD_COUNT: 2}
    assert "etformin" not in text


@pytest.mark.parametrize("target", ["NCT01234567", "pubmed:00000001", "Jane Doe", "2026-11-10", 7])
def test_production_withholds_a_target_id_that_was_not_minted_here(production, target):
    uid = mkuser()
    seq = audit.record(uid, "trials.save", subject_user_id=uid, target_type="saved",
                       target_id=target, meta={"note": False})
    row = _row(seq)
    assert row["target_id"] == audit.WITHHELD
    assert json.loads(row["meta_json"]) == {"note": False, audit.WITHHELD_COUNT: 1}


def test_production_writes_an_unregistered_action_as_a_fixed_one_with_nothing_else(production):
    uid = mkuser()
    seq = audit.record(uid, "meds.metformin_500", subject_user_id=uid, target_type="med",
                       target_id="metformin", meta={"name": "metformin"})
    row = _row(seq)
    assert row["action"] == audit.UNREGISTERED_ACTION
    assert (row["target_type"], row["target_id"]) == (None, None)
    assert json.loads(row["meta_json"]) == {audit.WITHHELD_COUNT: 1}
    assert "metformin" not in json.dumps(row, default=str)
    assert audit.verify_chain().ok


def test_the_mirror_file_holds_what_the_table_holds_and_no_more(production):
    uid = mkuser()
    audit.record(uid, "visit.create", subject_user_id=uid, target_type="visit", target_id=REF,
                 meta={"date": "2019-03-04", "facility": "Synthetic General"})
    text = "".join(f.read_text() for f in (production["data"] / "audit").glob("audit-*.jsonl"))
    (line,) = text.splitlines()
    assert json.loads(line)["meta"] == {audit.WITHHELD_COUNT: 2}
    assert "2019-03-04" not in text and "Synthetic General" not in text
    assert '"date"' not in text and '"facility"' not in text
    assert audit.verify_chain().ok


def test_pending_fields_are_withheld_in_production_and_never_raise(core):
    """A field in audit_fields.PENDING: production withholds it like any
    other unlisted value; under test it is written under the old shape rule
    (the tests of that call site still expect it) and does not raise."""
    if not audit_fields.is_pending("records.document_read", "methods"):
        pytest.skip("nothing is pending any more: remove this test with the PENDING mechanism")
    uid = mkuser()
    rest = {"doc_kind": "text", "status": "read", "model": "off", "proposals": 0}
    call = dict(target_type="records_document", target_id=REF, meta={**rest, "methods": "text"})
    audit.set_strict(False)
    try:
        seq = _application_record(uid, "records.document_read", **call)
    finally:
        audit.set_strict(None)
    assert json.loads(_row(seq)["meta_json"]) == {
        **rest, "methods": audit.WITHHELD, audit.WITHHELD_COUNT: 1}
    seq = _application_record(uid, "records.document_read", **call)
    assert json.loads(_row(seq)["meta_json"]) == {**rest, "methods": "text"}
    with pytest.raises(audit.AuditMetaError):      # the old shape rule still applies to it
        _application_record(uid, "records.document_read", target_type="records_document",
                            target_id=REF, meta={**rest, "methods": "text,ocr"})


def _application_record(uid, action, **kw):
    """audit.record as application code calls it (see _written_by_application)."""
    scope = {"__name__": "balm.lanes.synthetic", "audit": audit}
    exec("def call(uid, action, kw):\n"
         "    return audit.record(uid, action, subject_user_id=uid, **kw)\n", scope)
    return scope["call"](uid, action, kw)


@pytest.mark.parametrize("action,kw,says", [
    ("meds.add", {"meta": {"code": "860975"}}, "field code is not registered"),
    ("meds.add", {"meta": {"coded": "yes"}}, "value of coded"),
    ("meds.newthing", {}, "audit action meds.newthing is not registered"),
    ("trials.save", {"target_type": "trial", "target_id": "NCT01234567"}, "target type is not registered"),
    ("trials.save", {"target_type": "saved", "target_id": "NCT01234567"}, "target id"),
    ("meds.export", {"target_type": "meds", "target_id": REF}, "target id"),
])
def test_under_test_application_code_that_writes_something_unregistered_raises(core, action, kw, says):
    uid = mkuser()
    assert audit.strict(), "pytest is running: the check must raise"
    with pytest.raises(audit.AuditMetaError) as caught:
        _application_record(uid, action, **kw)
    assert says in str(caught.value) and "audit_fields.py" in str(caught.value)
    for secret in ("860975", "NCT01234567"):
        assert secret not in str(caught.value), "the message names fields, never a value"
    assert audit.last_seq() == 0


def test_under_test_a_row_written_by_a_test_itself_keeps_the_old_shape_rule(core):
    uid = mkuser()
    seq = audit.record(uid, "labs.view", subject_user_id=uid, target_type="lab", target_id="l0",
                       meta={"i": 1, "k": "v"})
    assert json.loads(_row(seq)["meta_json"]) == {"i": 1, "k": "v"}
    with pytest.raises(audit.AuditMetaError):
        audit.record(uid, "labs.view", meta={"k": "spaces are still refused"})


def test_environment_decides_and_can_be_overridden(monkeypatch):
    audit.set_strict(None)
    assert audit.strict() is True                      # PYTEST_CURRENT_TEST is set
    monkeypatch.setenv("BALM_AUDIT_STRICT", "0")
    assert audit.strict() is False
    monkeypatch.delenv("BALM_AUDIT_STRICT")
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    assert audit.strict() is False, "production: nothing says to raise"
    monkeypatch.setenv("BALM_AUDIT_STRICT", "1")
    assert audit.strict() is True


# ----------------------------------------- rows already written, anchor, proof
def test_rows_written_before_the_rule_still_verify_and_are_not_rewritten(production):
    """A chain that holds old rows with unregistered detail (written through
    the old shape rule) stays valid: the rule is about what is written next."""
    uid = mkuser()
    audit.set_strict(True)
    try:
        old = audit.record(uid, "meds.add", subject_user_id=uid, target_type="med", target_id="m1",
                           meta={"code": "860975", "route": "oral"})   # by hand: the old rule
    finally:
        audit.set_strict(False)
    new = audit.record(uid, "meds.add", subject_user_id=uid, target_type="med", target_id=REF,
                       meta={"coded": True})
    before = _row(old)
    assert json.loads(before["meta_json"]) == {"code": "860975", "route": "oral"}
    assert _row(new)["prev_hash"] == before["hash"]
    result = audit.verify_chain()
    assert result.ok and result.checked == 2


class _Deps:
    """The anchor's view of the audit log, as the proof lane builds it."""

    def __init__(self, con):
        self.db = con

    def fetch_audit(self, after_seq: int):
        rows = self.db.execute("SELECT seq, subject_user_id, hash, action FROM audit_log"
                               " WHERE seq > ? ORDER BY seq", (after_seq,)).fetchall()
        return [anchor_service.AuditLeaf(r["seq"], r["subject_user_id"], r["hash"], r["action"] or "")
                for r in rows]


def test_what_a_proof_and_an_anchor_leaf_expose_is_unchanged(production, monkeypatch):
    """The anchor reads (seq, subject, hash, action) and the proof download
    carries hashes and positions: no detail, with or without withheld values."""
    uid = mkuser()
    plain = audit.record(uid, "visit.create", subject_user_id=uid, target_type="visit", target_id=REF)
    held = audit.record(uid, "visit.create", subject_user_id=uid, target_type="visit", target_id=REF,
                        meta={"date": "2026-11-10"})
    con = audit.db.get_db()
    deps = _Deps(con)
    leaves = deps.fetch_audit(0)
    assert [(leaf.seq, leaf.subject_user_id, leaf.action) for leaf in leaves] == [
        (plain, uid, "visit.create"), (held, uid, "visit.create")]
    assert [leaf.hash_hex for leaf in leaves] == [_row(plain)["hash"], _row(held)["hash"]]
    monkeypatch.setattr(anchor_service, "anchor_covering", lambda db, seq: {
        "id": 1, "from_seq": plain, "to_seq": held, "root_hex": "ab" * 32, "txid": None,
        "mode": "prepare", "status": "prepared"})
    proof = anchor_service.build_proof(deps, held, uid)
    assert sorted(proof) == ["anchor", "audit_hash", "leaf_index", "path", "root", "seq", "tree_size"]
    assert proof["audit_hash"] == _row(held)["hash"] and proof["tree_size"] == 2
    assert sorted(proof["anchor"]) == ["id", "mode", "status", "txid"]
    assert "2026-11-10" not in json.dumps(proof) and audit.WITHHELD not in json.dumps(proof)
