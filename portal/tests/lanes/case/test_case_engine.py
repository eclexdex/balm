"""Engine unit tests for the case lane (validators, FSM, sheet, FK grade)."""
from __future__ import annotations

import pytest

from balm.core import db as db_mod
from balm.lanes.case import engine
from balm.lanes.case.engine import Store


# ------------------------------------------------------------- validators
@pytest.mark.parametrize("bad", [
    {"title": ""}, {"title": None}, {"title": 7},
    {"title": "x" * (engine.TITLE_MAX + 1)},
])
def test_title_rejected(bad):
    with pytest.raises(engine.BadParam):
        engine.check_title(bad["title"])


def test_condition_optional_and_capped():
    assert engine.check_condition(None) == ""
    assert engine.check_condition("  knee sprain ") == "knee sprain"
    with pytest.raises(engine.BadParam):
        engine.check_condition("y" * (engine.CONDITION_MAX + 1))


def test_step_n_bounds():
    assert engine.check_step_n("3") == 3
    for bad in (0, 10, -1, "x", None, True, 2.5):
        with pytest.raises(engine.BadParam):
            engine.check_step_n(bad)


def test_link_kind_and_ref_id():
    assert engine.check_link_kind("imaging") == "imaging"
    with pytest.raises(engine.BadParam):
        engine.check_link_kind("eventual-lane")
    assert engine.check_ref_id("study-123.A") == "study-123.A"
    for bad in ("", " leading", "a" * 129, None):
        with pytest.raises(engine.BadParam):
            engine.check_ref_id(bad)


def test_confirm_gate_needs_true():
    with pytest.raises(engine.GateRequired):
        engine.check_confirm(None)
    with pytest.raises(engine.GateRequired):
        engine.check_confirm("true")  # a string is not a deliberate act
    engine.check_confirm(True)


# ------------------------------------------------------------------- FSM
def test_status_transitions_table():
    assert "halted" in engine.STATUS_TRANSITIONS["active"]
    assert "active" in engine.STATUS_TRANSITIONS["halted"]  # resume
    assert engine.STATUS_TRANSITIONS["closed"] == set()  # terminal
    assert engine.STATUS_TRANSITIONS["gate"] >= {"active", "halted", "closed"}
    with pytest.raises(engine.TransitionError):
        engine.check_transition("closed", "active")
    with pytest.raises(engine.TransitionError):
        engine.check_transition("active", "active")


def test_mutable_refuses_halted_and_closed():
    with pytest.raises(engine.TransitionError):
        engine.check_mutable({"status": "halted"})
    with pytest.raises(engine.TransitionError):
        engine.check_mutable({"status": "closed"})
    engine.check_mutable({"status": "gate"})


def test_nine_steps_and_tables_prefix():
    assert [s["n"] for s in engine.STEPS] == list(range(1, 10))
    assert [s["key"] for s in engine.STEPS] == [
        "gather", "plan", "swarm", "standardize", "observe",
        "research", "infer", "prepare", "watch"]
    for _, sql in engine.MIGRATIONS:
        for tok in sql.split():
            if tok.upper().startswith("CREATE"):
                continue
        assert "case_" in sql
    # every CREATE TABLE uses the case_ prefix (E8); a later step may also
    # add a sealed column and its guard triggers to one of those tables
    import re as _re
    tables = [name for _, sql in engine.MIGRATIONS
              for name in _re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)", sql)]
    assert len(tables) == 5 and all(t.startswith("case_") for t in tables), tables
    for _, sql in engine.MIGRATIONS:
        for name in _re.findall(r"(?:ALTER TABLE|ON) (\w+)", sql):
            assert name in tables, sql[:60]


# ---------------------------------------------------------- reading grade
def test_reading_grade_plain_is_low():
    plain = ("The knee hurts when I walk down stairs. I rested it for two "
             "days. It still hurts a little.")
    g = engine.reading_grade(plain)
    assert g is not None
    assert g <= 6.0, g


def test_reading_grade_jargon_is_higher():
    jargon = ("Chondromalacia patellae with patellofemoral compartment "
              "degeneration necessitates arthroscopic evaluation.")
    g1 = engine.reading_grade(jargon)
    g2 = engine.reading_grade("The knee hurts when I walk down stairs.")
    assert g1 is not None and g2 is not None and g1 > g2


def test_reading_grade_empty():
    assert engine.reading_grade("") is None
    assert engine.reading_grade(None) is None


# ------------------------------------------------------------------ store
@pytest.fixture()
def store(tmp_path):
    """A real synthetic member (auth row -> real UDK) on a temp DB."""
    from balm.core import audit as audit_mod
    from balm.core import auth as auth_mod
    from balm.core import crypto

    (tmp_path / "master.key").write_bytes(b"k" * 32)
    crypto.configure(str(tmp_path / "master.key"))   # before open: core seals rows as it migrates
    db_mod.register_migrations("case", engine.MIGRATIONS)   # through the real runner (idempotent)
    db_mod.open(str(tmp_path / "t.db"))
    audit_mod.configure(str(tmp_path))
    import secrets as _s
    u = auth_mod._create_user(f"case-{_s.token_hex(4)}@example.test",
                              "member", "C", "correct-horse-battery-9")
    con = db_mod.get_db()
    yield Store(u["id"], con, crypto.keyring.for_user(u["id"]))
    db_mod.close_all()


def test_create_makes_nine_steps(store):
    c = store.create("Knee pain", "sprain", "u-engine-test")
    assert c["status"] == "active"
    steps = store.steps(c["id"])
    assert [s["n"] for s in steps] == list(range(1, 10))
    assert all(s["state"] == "todo" for s in steps)


def test_title_condition_encrypted_on_disk(store):
    c = store.create("Very Private Title", "private condition", "u-engine-test")
    row = store.con.execute("SELECT meta_enc FROM case_cases WHERE id=?",
                            (c["id"],)).fetchone()
    blob = bytes(row["meta_enc"])
    assert b"Very Private Title" not in blob
    assert b"private condition" not in blob
    assert c["title"] == "Very Private Title"


def test_note_body_encrypted_and_aad_bound(store):
    c = store.create("C", "", "u-engine-test")
    n = store.add_note(c["id"], "secret body text", True)
    row = store.con.execute("SELECT body_enc FROM case_notes WHERE id=?",
                            (n["id"],)).fetchone()
    assert b"secret body text" not in bytes(row["body_enc"])
    # moving the row (different id) breaks the AAD -> refuse to decrypt
    with pytest.raises(Exception):
        store.ukey.open_json(bytes(row["body_enc"]),
                             store._aad_note("other-id"))


def test_ownership_missing_is_not_found(store):
    c = store.create("Mine", "", "u-engine-test")
    other_store = Store("u-someone-else", store.con, store.ukey)
    with pytest.raises(engine.NotFound):
        other_store.get(c["id"])
    with pytest.raises(engine.NotFound):
        other_store.steps(c["id"])
    with pytest.raises(engine.NotFound):
        other_store.notes(c["id"])


def test_set_step_gates_and_ungates(store):
    c = store.create("C", "", "u-engine-test")
    store.set_step(c["id"], 2, "needs", None)
    assert store.get(c["id"])["status"] == "gate"
    store.set_step(c["id"], 2, "done", None)
    assert store.get(c["id"])["status"] == "active"


def test_mutation_refused_while_halted_or_closed(store):
    c = store.create("C", "", "u-engine-test")
    store.set_status(c["id"], "halted", "waiting")
    with pytest.raises(engine.TransitionError):
        store.set_step(c["id"], 1, "done", None)
    with pytest.raises(engine.TransitionError):
        store.add_note(c["id"], "no", False)
    with pytest.raises(engine.TransitionError):
        store.add_link(c["id"], 1, "blob", "b" * 16, "")
    with pytest.raises(engine.TransitionError):
        store.save_sheet(c["id"], {})
    store.set_status(c["id"], "active")
    store.set_status(c["id"], "closed")
    with pytest.raises(engine.TransitionError):
        store.set_status(c["id"], "active")  # closed is terminal


def test_release_sheet_freezes_and_stamps(store):
    c = store.create("C", "", "u-engine-test")
    s = store.save_sheet(c["id"], {"title": "T"})
    out = store.release_sheet(s["id"])
    assert out["released_at"] is not None
    with pytest.raises(engine.TransitionError):
        store.release_sheet(s["id"])  # already released


def test_release_refused_while_halted(store):
    c = store.create("C", "", "u-engine-test")
    s = store.save_sheet(c["id"], {"title": "T"})
    store.set_status(c["id"], "halted", "hold")
    with pytest.raises(engine.TransitionError):
        store.release_sheet(s["id"])


# ------------------------------------------------------------------ sheet
def _case_bundle(store):
    c = store.create("Knee pain", "knee sprain", "u")
    store.set_step(c["id"], 1, "done", None)
    store.set_step(c["id"], 3, "needs", None)  # waiting on a person
    store.set_step(c["id"], 5, "done", "Knee is swollen on the inner side.")
    store.add_link(c["id"], 5, "imaging", "study-77", "MRI left knee")
    store.add_link(c["id"], 5, "labs", "panel-9", "")
    store.add_note(c["id"], "Pain is worse going down stairs.", True)
    store.add_note(c["id"], "Private note not for the sheet.", False)
    return c


def test_build_sheet_cited_uncited_missing(store):
    c = _case_bundle(store)
    model = engine.build_sheet(
        store.get(c["id"]), store.steps(c["id"]), store.links(c["id"]),
        store.notes(c["id"]), ["Do I need an X-ray?"],
        ["Book a follow-up in two weeks."], generated_at="2026-11-07T10:00:00+00:00")
    confidences = {f["confidence"] for f in model["cited"]}
    assert "patient-verified" in confidences
    assert "records-backed" in confidences
    assert model["counts"]["cited"] == 2
    assert model["missing"] == ["Step 3 is waiting on you: Agents read every record."]
    assert model["questions"] == ["Do I need an X-ray?"]
    refs = {r for f in model["cited"] for r in f["refs"]}
    assert "imaging:study-77" in refs and "labs:panel-9" in refs
    assert any(r.startswith("note:") for r in refs)


def test_build_sheet_downgrades_unevidenced_findings(store):
    c = store.create("C", "", "u")
    store.set_step(c["id"], 5, "done", "Observation with no links.")
    model = engine.build_sheet(
        store.get(c["id"]), store.steps(c["id"]), store.links(c["id"]),
        store.notes(c["id"]), [], [], generated_at="2026-11-07T10:00:00+00:00")
    assert model["uncited"] and model["uncited"][0]["confidence"] == "no-evidence"
    assert model["counts"]["uncited"] == 1


def test_sheet_txt_has_checkboxes_and_disclaimer(store):
    c = _case_bundle(store)
    model = engine.build_sheet(
        store.get(c["id"]), store.steps(c["id"]), store.links(c["id"]),
        store.notes(c["id"]), ["Do I need an X-ray?"], [],
        generated_at="2026-11-07T10:00:00+00:00")
    txt = engine.build_sheet_txt(model).decode("utf-8")
    assert "not medical advice" in txt
    assert "[ ] Do I need an X-ray?" in txt
    assert "WHAT WE KNOW" in txt
    assert "Knee is swollen on the inner side." in txt
    assert "reading level: grade" in txt


def test_derive_current_step():
    assert engine.derive_current_step({}) == 1
    assert engine.derive_current_step({1: "done"}) == 2
    assert engine.derive_current_step({n: "done" for n in range(1, 10)}) == 9
