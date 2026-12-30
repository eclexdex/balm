"""ONB-SCRIPT: shared fixtures, adversarial answers, JS parity, real relay/tuner use.

Only synthetic data. No network, real-model claims, or browser UX assertions.
"""
from __future__ import annotations

import ast
import base64
import copy
import json
import random
import re
import subprocess
from pathlib import Path

import pytest

from balm.core import onboard_profile as op

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = sorted((ROOT / "fixtures" / "onboard").glob("*.json"))
assert FIXTURES, "shared onboard fixtures must be present"
REPO = ROOT.parent


def fixtures():
    return [json.loads(p.read_text()) for p in FIXTURES]


@pytest.mark.parametrize("fixture", fixtures(), ids=[p.stem for p in FIXTURES])
def test_fixture_provenance_is_explicitly_synthetic(fixture):
    provenance = fixture["provenance"]
    assert provenance["kind"] == "synthetic"
    assert provenance["source"] == "hand-authored reducer scenarios; no patient source"
    assert provenance["identifiers"] == "invented fixture.test-only markers"
    text = json.dumps(fixture, ensure_ascii=False)
    assert not re.search(r"\b\d{3}-\d{3}-\d{4}\b|\b\d+ Sample Road\b", text)
    assert "@example.invalid" not in text


def replay(f):
    st = op.start()
    for row in f["events"]:
        assert st["step"] == row["at"]
        q = op.question(st)
        assert q is not None
        assert q["skippable"] and q["text"].endswith("You can skip this.")
        assert q["text"].count("?") == 1
        before, event, old = copy.deepcopy(st), copy.deepcopy(row["send"]), st
        st = op.transition(st, event)
        assert event == row["send"]
        assert old == before
        assert op.profile_errors(st["profile"], allow_local=True) == []
        want = row.get("outcome", "skipped" if event["type"] == "skip" else "answered")
        assert st["outcome"] == want
        assert st["ack"]
        if want == "unclear":
            assert st["profile"] == before["profile"]
            assert st["step"] == before["step"]
        if "next" in row:
            assert st["step"] == row["next"]
    assert st["step"] == "done"
    assert st["pending_due"] is None
    return st


@pytest.mark.parametrize("fixture", fixtures(), ids=[p.stem for p in FIXTURES])
def test_shared_fixture(fixture):
    st = replay(fixture)
    clean = op.to_shareable(st["profile"])
    assert clean == fixture["expected_profile"]
    assert op.deserialize(op.serialize(st["profile"])) == clean
    assert op.question(st) is None
    assert op.transition(st, {"type": "answer", "text": "SYN-extra"}) == st
    if "focus_prefix" in fixture:
        assert clean["focus_cards"][:len(fixture["focus_prefix"])] == fixture["focus_prefix"]
    for marker in fixture.get("absent", []):
        assert marker not in op.serialize(st["profile"])
        assert marker in op.serialize(st["profile"], include_local=True)


def step_states():
    f = next(f for f in fixtures() if "cancer fear" in f["name"])
    st, states = op.start(), {}
    for row in f["events"]:
        states[st["step"]] = st
        st = op.transition(st, row["send"])
    return states


@pytest.mark.parametrize("step", op.STEPS)
def test_every_step_skips_without_mutating_input(step):
    st = step_states()[step]
    before = copy.deepcopy(st)
    out = op.transition(st, {"type": "skip"})
    assert out["step"] != step and out["outcome"] == "skipped"
    assert st == before and out is not st and out["profile"] is not st["profile"]
    assert op.profile_errors(out["profile"], allow_local=True) == []
    out["profile"]["conditions"].append("new note")
    assert st == before


def test_raw_requires_explicit_local_flag_and_export_opt_in():
    raw = "  SYN-Ada\nada@example.invalid\tunknown 🧬  "
    st = op.transition(op.start(), {"type": "answer", "text": raw})
    assert st["profile"]["local_only"] == {"flag": "LOCAL_ONLY", "raw": {"conditions": [raw]}}
    assert "local_only" not in op.serialize(st["profile"])
    wire = op.serialize(st["profile"], include_local=True)
    with pytest.raises(ValueError, match="invalid profile"):
        op.deserialize(wire)
    assert op.deserialize(wire, allow_local=True) == st["profile"]
    for alias in ("raw", "raw_local", "transcript", "localOnly"):
        bad = {**op.blank_profile(), alias: raw}
        assert op.profile_errors(bad) == ["profile.keys"]
        with pytest.raises(ValueError):
            op.serialize(bad)


def test_summary_unknown_prose_not_partial_regex_deidentification():
    raw = "My name is SYN-Anonymous, I live near Station Nine. Unknown ailment."
    for field in op.LIST_FIELDS:
        red = op.redact_free_text(field, raw)
        assert red["summary"] == [op.FALLBACK[field]]
        assert red["local_only"] == {"flag": "LOCAL_ONLY", "raw": raw}
    assert op.redact_free_text("conditions", "no cancer; family diabetes")["summary"] == [op.FALLBACK["conditions"]]
    assert op.derive_focus(["diabetes"], ["heart", "cancer-fear"])[:2] == ["imaging", "labs"]
    assert "imaging" not in op.derive_focus([], ["no cancer; sleep"])


@pytest.mark.parametrize("value", [None, True, False, 4.5, -1, 3, 13, "4", [], {}, float("inf"), float("nan")])
def test_schema_reading_level_invalid(value):
    p = op.blank_profile()
    p["comfort"]["reading_level"] = value
    assert "comfort.reading_level" in op.profile_errors(p)


@pytest.mark.parametrize("value", range(4, 13))
def test_schema_reading_levels_inclusive(value):
    p = op.blank_profile()
    p["comfort"]["reading_level"] = value
    assert op.profile_errors(p) == []


@pytest.mark.parametrize("key,value", [
    ("version", True), ("version", 2), ("conditions", ["x"] * 13),
    ("conditions", ["x" * 81]), ("conditions", [" "]), ("conditions", ["a\x00b"]),
    ("conditions", [None]), ("medications", {}), ("history_notes", "surgery"),
    ("worries", [["cancer"]]), ("comfort", {}), ("focus_cards", ["labs", "labs"]),
    ("focus_cards", ["not_a_card"]), ("focus_cards", [{}]), ("reminders", [{}]),
])
def test_schema_bad_field(key, value):
    p = op.blank_profile()
    p[key] = value
    errors = op.profile_errors(p)
    assert errors and all("SYN-secret" not in e for e in errors)
    with pytest.raises(ValueError):
        op.serialize(p)


@pytest.mark.parametrize("change", [
    {"due": "2023-02-29"}, {"due": "1900-01-01"}, {"every": None},
    {"every": {"n": True, "unit": "m"}}, {"every": {"n": 0, "unit": "d"}},
    {"every": {"n": 121, "unit": "m"}}, {"every": {"n": 1, "unit": []}},
    {"title": "x" * 201}, {"worry": {}}, {"category": []}, {"card": {"kind": "labs"}},
    {"secret": "SYN-secret"},
])
def test_reminder_shape(change):
    p = next(f["expected_profile"] for f in fixtures() if "cancer fear" in f["name"])
    p["reminders"][0].update(change)
    assert op.profile_errors(p)


@pytest.mark.parametrize("text", ["{", "[]", "null", "{}", '{"version":NaN}', "x" * 300001])
def test_deserialize_invalid(text):
    with pytest.raises(ValueError):
        op.deserialize(text)


def random_value(rng, depth=0):
    leaf = [None, True, False, 0, 4, 8, 12, 1.5, "", " ", "none", "skip", "cancer-fear", "diabetes",
            "plain", "clinical", "yes", "monthly", "2027-03-12", "2023-02-29", "SYN-NAME test@example.invalid", "🧬", "\x00", "x" * 2001]
    if depth > 1 or rng.random() < 0.7:
        return copy.deepcopy(rng.choice(leaf))
    if rng.random() < 0.5:
        return [random_value(rng, depth + 1) for _ in range(rng.randrange(4))]
    return {rng.choice(["text", "choice", "type", "__proto__", "tone"]): random_value(rng, depth + 1) for _ in range(rng.randrange(4))}


def random_event(rng):
    return rng.choice([
        {"type": "answer", "text": random_value(rng)},
        {"type": "answer", "choice": random_value(rng)},
        {"type": "skip"}, random_value(rng),
    ])


def test_fuzz_6000_answers_never_produce_invalid_profile():
    rng = random.Random(718243)
    states = list(step_states().values())
    for i in range(6000):
        st = states[i % len(states)]
        event = random_event(rng)
        saved = copy.deepcopy([st, event])
        out = op.transition(st, event)
        assert [st, event] == saved
        assert op.profile_errors(out["profile"], allow_local=True) == []
        assert op.profile_errors(op.to_shareable(out["profile"])) == []
        assert op.deserialize(op.serialize(out["profile"])) == op.to_shareable(out["profile"])
        assert out == op.transition(st, event)


def test_python_js_exact_state_question_serialization_and_validator_parity():
    rng = random.Random(78128)
    states = step_states()
    pairs = []
    for st in states.values():
        pairs.extend({"state": st, "event": random_event(rng)} for _ in range(100))
    candidates = []
    for _ in range(400):
        p = op.blank_profile()
        p[rng.choice(op.FIELDS)] = random_value(rng)
        candidates.append(p)
    # Cross-runtime hazards: Unicode whitespace/boundaries, code-point caps,
    # JSON integral floats, calendar anchors, surrogate rejection and coercion.
    edge_texts = ["\u0085", "\ufeff", "\u001c", "\u0085skip\u0085", "\ufeffskip\ufeff",
                  "éheart", "心cancer", "🧬" * 2000, "\ud800", "x" * 2000]
    for st in states.values():
        pairs.extend({"state": st, "event": {"type": "answer", "text": t}} for t in edge_texts)
    base_rem = next(f["expected_profile"] for f in fixtures() if "cancer fear" in f["name"])
    for change in ({"due": "2027-03-12\n"}, {"due": "2027-03-12\r"},
                   {"every": {"n": 1, "unit": ["m"]}}):
        p = copy.deepcopy(base_rem)
        p["reminders"][0].update(change)
        candidates.append(p)
    samples = [op.start()]
    float_state = op.start()
    float_state["profile"]["version"] = 1.0
    float_state["profile"]["comfort"]["reading_level"] = 8.0
    samples.append(float_state)
    for f in fixtures():
        st = op.start()
        for row in f["events"]:
            st = op.transition(st, row["send"])
            samples.append(st)
    request = {"pairs": pairs, "profiles": candidates, "samples": samples}
    proc = subprocess.run(["node", "tests/js/onboard_script.test.js", "--bridge"], cwd=REPO,
                          input=json.dumps(request), capture_output=True, text=True, timeout=90)
    assert proc.returncode == 0, proc.stderr
    actual = json.loads(proc.stdout)
    expected = {
        "pairs": [op.transition(p["state"], p["event"]) for p in pairs],
        "profiles": [op.profile_errors(p) for p in candidates],
        "samples": [{"question": op.question(s), "serial": op.serialize(s["profile"]),
                     "local_serial": op.serialize(s["profile"], include_local=True)} for s in samples],
        "opening": op.OPENING, "closing": op.CLOSING,
    }
    assert actual == expected


def test_bounds_local_flag_and_tampered_branch_state():
    p = op.blank_profile(retain_raw=True)
    for value in ("false", 1, None):
        with pytest.raises(ValueError, match="boolean"):
            op.serialize(p, include_local=value)  # pyright: ignore[reportArgumentType] -- deliberate bad type
        assert op.profile_errors(p, allow_local=value) == ["allow_local"]  # pyright: ignore[reportArgumentType] -- deliberate bad type
    for change in ({"flag": "LOCAL"}, {"raw": {"conditions": ["x" * 2001]}},
                   {"raw": {"other": ["SYN-marker"]}}):
        bad = copy.deepcopy(p)
        bad["local_only"].update(change)
        assert op.profile_errors(bad, allow_local=True)
    for value, valid in (("x" * 2000, True), ("x" * 2001, False),
                         (["x" * 999, "y" * 999], True), (["x" * 1000, "y" * 1000], False),
                         (["x"] * 12, True), (["x"] * 13, False), ("\ud800", False)):
        assert op.validate_answer("conditions", {"text": value})["ok"] is valid
    st = op.start()
    st["step"] = "reminder_repeat"
    with pytest.raises(ValueError, match="invalid consult state"):
        op.transition(st, {"type": "answer", "choice": "monthly"})
    assert op.validate_answer("worries", {"choice": "medicine"})["value"] == ["Medicine worry"]


def test_pure_module_imports_only_stdlib_no_io():
    tree = ast.parse(Path(op.__file__).read_text())
    names = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            names.extend(x.name for x in n.names)
        elif isinstance(n, ast.ImportFrom):
            names.append(n.module)
    assert set(names) <= {"__future__", "copy", "json", "re", "datetime"}
    src = Path(op.__file__).read_text()
    assert not re.search(r"\b(open|print|input|eval|exec)\s*\(", src)


def test_copy_one_question_per_turn_no_advice_or_raw_feature_menu():
    states = step_states()
    # the opening says what really happens to an answer, and no longer claims
    # that nothing leaves "this machine" or that words stay "on this device"
    assert "goes to this BALM server" in op.OPENING and "no place else" in op.OPENING
    assert "saved with your account" in op.OPENING
    for false_claim in ("leaves this machine", "this device", "private space"):
        assert false_claim not in op.OPENING
        assert all(false_claim not in label for label in op.FALLBACK.values())
    for st in states.values():
        q = op.question(st)
        assert q is not None
        assert q["text"].count("?") == 1 and q["skippable"]
        if q["id"] == "focus":
            assert all(c not in [o["value"] for o in q["options"]] for c in op.CARDS)
        for forbidden in ("normal range", "take a dose", "you should get", "you have cancer"):
            assert forbidden not in q["text"].lower()
    reading = op.question(states["reading"])
    assert reading is not None
    options = reading["options"]
    assert [o["value"] for o in options] == [4, 8, 12]
    assert len({o["label"] for o in options}) == 3


def test_relay_uses_real_canonical_script_and_tuner_consumes_result(monkeypatch):
    from balm.core import crypto, onboard_voice as ov, db, onboard_tune
    from balm.testing import make_harness

    for name in ("BALM_ASR_BASE", "BALM_TTS_BASE", "BALM_ONBOARD_RETAIN_AUDIO"):
        monkeypatch.delenv(name, raising=False)
    ov._reset_caches()
    h = make_harness()
    try:
        assert ov.load_script().source == "onboard_profile_v1"
        u = h.login("member")
        f = next(f for f in fixtures() if "cancer fear" in f["name"])
        response = u.post("/api/onboard/turn", json={})
        assert response.status_code == 200
        d = response.json()["data"]
        assert d["script"] == "onboard_profile_v1"
        for row in f["events"]:
            assert d["question"]["id"] == row["at"]
            body = dict(row["send"])
            body["action"] = body.pop("type")
            if isinstance(body.get("text"), list):
                body["text"] = "; ".join(body["text"])
            body.update(session=d["session"], want_audio=False)
            response = u.post("/api/onboard/turn", json=body)
            assert response.status_code == 200, response.text
            d = response.json()["data"]
            token = d["session"][len(ov.TOKEN_PREFIX):]
            sealed = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
            state = crypto.keyring.for_user(u.user["id"]).open_json(sealed, ov._aad(u.user["id"]))
            assert "local_only" not in json.dumps(state)
        assert d["done"] and d["profile"] == f["expected_profile"]
        tuned = u.post("/api/onboard/apply", json={"profile": d["profile"]})
        assert tuned.status_code == 200, tuned.text
        again = u.post("/api/onboard/apply", json={"profile": d["profile"]})
        assert again.json()["data"]["changed"] is False
        assert onboard_tune.read_profile(d["profile"]).focus[:2] == ["imaging", "labs"]
        events = db.get_db().execute("SELECT meta_json FROM audit_log WHERE action='onboard.consult_done' AND subject_user_id=?", (u.user["id"],)).fetchall()
        assert len(events) == 1
        assert json.loads(events[0]["meta_json"])["src"] == "onboard_profile_v1"
        assert h.fake_ai.calls == [] and h.fake_lit.calls == []
    finally:
        h.close()
        ov._reset_caches()


def test_relay_reads_typed_dates_refuses_a_past_reminder_and_resumes_the_real_script(monkeypatch):
    """The canonical script through the real relay: a date typed the way people
    type one is read, a month and day with no year is asked for again with a
    date-specific hint, a reminder day in the past is refused, the page is told
    which questions take a date, and a reload resumes on the same question."""
    import datetime

    from balm.core import onboard_voice as ov
    from balm.testing import make_harness

    for name in ("BALM_ASR_BASE", "BALM_TTS_BASE", "BALM_ONBOARD_RETAIN_AUDIO"):
        monkeypatch.delenv(name, raising=False)
    ov._reset_caches()
    h = make_harness()
    try:
        u = h.login("member")

        def turn(**body):
            r = u.post("/api/onboard/turn", json=body)
            assert r.status_code == 200, r.text
            return r.json()["data"]

        d = turn()
        assert d["question"]["input"] == "text" and d["saved"] is True
        d = turn(session=d["session"], text="a sore ankle that hurts at night")
        assert d["noted"] == ["a sore ankle that hurts at night"]
        assert d["profile_delta"]["conditions"] == ["Pain note"]  # "sore" and "hurts" now count
        d = turn(session=d["session"], action="skip")
        d = turn(session=d["session"], text="an emergency room visit")
        assert d["question"]["id"] == "history_date"
        assert d["question"]["input"] == "date" and d["question"]["year_ok"] is True
        assert "min" not in d["question"]
        bad = turn(session=d["session"], text="November 14")
        assert bad["outcome"] == "unclear" and bad["reply_text"].startswith(ov.DATE_HELP)
        assert bad["question"]["id"] == "history_date" and bad["noted"] is None
        d = turn(session=bad["session"], text="November 14, 2025")
        assert d["outcome"] == "answered" and d["noted"] == ["2025-11-14"]
        assert d["profile_delta"]["history_notes"][-1] == "Event year: 2025"
        assert d["question"]["id"] == "worries"
        # a lump is not filed as a cancer worry any more
        d = turn(session=d["session"], text="a lump on my ankle")
        assert d["profile_delta"]["worries"] == ["Other worry"]
        # the page was reloaded here: the next turn has no session
        back = turn()
        assert back["outcome"] == "resumed" and back["question"]["id"] == "tone"
        assert back["progress"]["answered"] == ["conditions", "history", "history_date", "worries"]
        d = back
        for choice in ("plain", "4", "yes"):
            d = turn(session=d["session"], choice=choice)
        assert d["question"]["id"] == "reminder_date" and d["question"]["input"] == "date"
        today = datetime.date.today()
        assert d["question"]["year_ok"] is False
        assert abs((datetime.date.fromisoformat(d["question"]["min"]) - today).days) <= 1
        past = turn(session=d["session"], text="2020-01-01")
        assert past["outcome"] == "unclear" and past["reply_text"].startswith(ov.DATE_PAST)
        assert past["question"]["id"] == "reminder_date"
        soon = (today + datetime.timedelta(days=40)).isoformat()
        d = turn(session=past["session"], text=soon)
        assert d["outcome"] == "answered" and d["question"]["id"] == "reminder_repeat"
        d = turn(session=d["session"], choice="monthly")
        assert d["done"] and d["profile"]["reminders"][0]["due"] == soon
        got = u.get("/api/onboard/progress").json()["data"]
        assert got["consult"]["done"] is True and got["consult"]["profile"] == d["profile"]
        # the canonical profile holds labels only; the person's words are in the saved row
        assert "ankle" not in json.dumps(d["profile"])
    finally:
        h.close()
        ov._reset_caches()
