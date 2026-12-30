"""ERRATA E41, group account-audit, the Account card's own routes (bug hunt
of 24 November 2026).

- Access history search takes what the box suggests ("signed in"): words
  with spaces, as the labels are written. A search written as no action is
  (quotation marks, a question mark, "&", an email address) matches nothing
  and is answered so, not refused.
- "Download proof (JSON)" saves the proof itself, which BALM's own offline
  verifier accepts, and the download is in the person's history.
- "Last export" says what became of the newest export (being made, ready,
  downloaded, failed, no longer kept), and the Profile tab's download date is
  the date of a download, never of a start.

Synthetic data only.
"""
from __future__ import annotations

import json
import time

import pytest

from balm.anchor import verify_proof
from balm.core import audit, auth, jobs
from balm.lanes.account import LANE as ACCOUNT_LANE
from balm.lanes.account import engine
from balm.lanes.anchor import LANE as ANCHOR_LANE
from balm.testing import make_harness


def _flatten(view):
    out = []
    for e in view["events"]:
        out.extend(e["items"] if e["type"] == "group" else [e])
    return out


def _history(ac, q, **params):
    return ac.get("/api/account/history", params={"q": q, "limit": 40, **params})


# ====================================================== history search
def test_a_search_with_spaces_finds_the_entries_it_names(harness):
    ac = harness.login("member", email="member1@synthetic.test")
    uid = ac.user["id"]
    audit.record(uid, "auth.login_ok", subject_user_id=uid, meta={"step": "totp"})
    r = _history(ac, "signed in")  # the search box's own example
    assert r.status_code == 200, r.text
    assert {e["action"] for e in _flatten(r.json()["data"])} == {"auth.login_ok"}
    r = _history(ac, "Consent allowed")
    assert r.status_code == 200, r.text
    found = _flatten(r.json()["data"])
    assert found and {e["action"] for e in found} == {"consent.allow"}
    # neither case nor the spacing of what was typed matters: ends trimmed, a run of spaces as one
    r = _history(ac, "  consent   ALLOWED ")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["filters"]["q"] == "consent ALLOWED"
    assert [e["seq"] for e in _flatten(r.json()["data"])] == [e["seq"] for e in found]
    # only spaces is no search at all
    r = _history(ac, "   ")
    assert r.status_code == 200 and r.json()["data"]["filters"]["q"] is None


def test_every_label_can_be_searched_as_it_is_written(harness):
    ac = harness.login("member", email="member2@synthetic.test")
    for label in sorted(set(engine.ACTION_LABELS.values())):
        r = _history(ac, label, limit=1)
        assert r.status_code == 200, (label, r.text)


@pytest.mark.parametrize("q", ["x" * 65, "signed\nin", "signed\tin"])
def test_a_search_the_box_cannot_send_is_still_refused(harness, q):
    """Longer than the box (64), or with a line break or a tab in it."""
    ac = harness.login("member", email="member3@synthetic.test")
    r = _history(ac, q)
    assert r.status_code == 400 and r.json()["error"]["message"] == "bad q"


@pytest.mark.parametrize("q", ['"signed in"', "signed in?", "sign-in & out", "ann@example.test",
                               "50%", "export + delete", "bad value!", "<script>"])
def test_a_search_written_as_no_action_is_matches_nothing_and_is_not_refused(harness, q):
    """What a person types into the box and no action or label could hold.
    It was refused (400 "bad q"), and the page said the access history
    "could not be loaded just now. Try again in a moment"."""
    ac = harness.login("member", email="member3@synthetic.test")
    uid = ac.user["id"]
    for _ in range(3):
        audit.record(uid, "auth.login_ok", subject_user_id=uid, meta={"step": "totp"})
    r = _history(ac, q, limit=1)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["events"] == [] and data["own_actions_collapsed"] == 0
    assert data["filters"]["q"] == q and data["filters"]["q_can_match"] is False
    # a search that can match is answered as before, and says that it can
    plain = _history(ac, "signed in", limit=1).json()["data"]
    assert _flatten(plain) and plain["page"]["has_more"] is True
    assert plain["filters"]["q_can_match"] is True
    assert (data["page"]["has_more"], data["page"]["next_before_seq"]) == (False, None), \
        "nothing older could match either: the page does not keep looking"
    assert data["categories"] == plain["categories"], "the Area list is still filled"


def test_a_search_pasted_with_other_spaces_is_read_as_its_words(harness):
    """A no-break space (copied from a page) is a space, not a reason to match nothing."""
    ac = harness.login("member", email="member4@synthetic.test")
    uid = ac.user["id"]
    audit.record(uid, "auth.login_ok", subject_user_id=uid, meta={"step": "totp"})
    r = _history(ac, "signed\u00a0in")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["filters"] == {"actor": "all", "category": None, "q": "signed in", "q_can_match": True}
    assert _flatten(data) and {e["action"] for e in _flatten(data)} == {"auth.login_ok"}


# ====================================================== proof download
def test_the_downloaded_proof_is_the_proof_and_the_offline_verifier_accepts_it(tmp_path):
    h = make_harness(lanes=[ACCOUNT_LANE, ANCHOR_LANE])
    try:
        m = h.login("member", email="member1@synthetic.test")
        uid = m.user["id"]
        assert m.put("/api/account/profile", json={"display_name": "Test Member One"}).status_code == 200
        admin = h.admin()
        assert admin.post("/api/anchor/run", json={}).status_code == 200
        seq = next(e["seq"] for e in _flatten(m.get("/api/account/history?actor=self&limit=10").json()["data"])
                   if e["action"] == "account.profile_update")
        shown = m.get(f"/api/account/history/{seq}/proof")
        assert shown.status_code == 200 and shown.json()["data"]["seq"] == seq
        assert not [r for r in audit.for_subject(uid, limit=20) if r["action"] == "proof.proof_download"], \
            "looking at the proof is not a download"
        got = m.get(f"/api/account/history/{seq}/proof?download=1")
        assert got.status_code == 200, got.text
        assert got.headers["content-type"].startswith("application/json")
        assert f"balm-proof-{seq}.json" in got.headers["content-disposition"]
        saved = json.loads(got.content)
        assert "ok" not in saved and saved == shown.json()["data"], "the proof itself, not the answer's envelope"
        path = tmp_path / f"balm-proof-{seq}.json"
        path.write_bytes(got.content)
        assert verify_proof.verify_file(str(path)) == 0, "BALM's own verifier accepts the file"
        rows = [r for r in audit.for_subject(uid, limit=20) if r["action"] == "proof.proof_download"]
        assert len(rows) == 1
        assert (rows[0]["actor_id"], rows[0]["target_type"], rows[0]["target_id"]) == (uid, "audit_seq", str(seq))
        assert rows[0]["meta"] == {"anchor": saved["anchor"]["id"]}
        assert audit.verify_chain().ok
    finally:
        h.close()


def test_a_proof_that_is_not_there_yet_downloads_nothing(harness_anchor):
    ac = harness_anchor.login("member", email="member2@synthetic.test")
    seq = _flatten(ac.get("/api/account/history?limit=5").json()["data"])[0]["seq"]
    harness_anchor.stub.anchored_up_to = seq - 1
    r = ac.get(f"/api/account/history/{seq}/proof?download=1")
    assert r.status_code == 200 and r.json()["data"] == {"available": False, "seq": seq,
                                                          "reason": "not_anchored_yet"}
    assert "content-disposition" not in r.headers


# ========================================================= last export
def _last_export(ac):
    data = ac.get("/api/account/summary").json()["data"]
    row = next(r for r in data["rows"] if r["label"] == "Last export")
    return data["last_export"], row["value"]


def _start(ac) -> str:
    r = ac.post("/api/account/export", json={})
    assert r.status_code == 202, r.text
    return r.json()["data"]["job_id"]


def _finished(ac, job_id) -> str:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        status = jobs.get(job_id, ac.user["id"]).status
        if status in ("done", "failed"):
            return status
        time.sleep(0.02)
    return jobs.get(job_id, ac.user["id"]).status


def test_last_export_says_what_became_of_the_newest_export(harness, monkeypatch):
    ac = harness.login("member", email="member2@synthetic.test")
    le, word = _last_export(ac)
    assert (le["state"], le["downloaded_ts"], word) == ("never", None, "Never")

    jobs.stop()  # asked for, not built yet
    job = _start(ac)
    le, word = _last_export(ac)
    assert (le["state"], le["job_id"], word) == ("running", job, "Being made")
    jobs.start()
    assert _finished(ac, job) == "done"
    le, word = _last_export(ac)
    assert (le["state"], le["job_id"], le["downloaded_ts"], word) == ("ready", job, None, "Ready")

    # an hour later nobody has fetched it: it is cleared (the case of the bug hunt)
    with monkeypatch.context() as mp:
        mp.setattr(auth, "EXPORT_KEEP_S", -60)
        auth.clear_stale_exports()
    assert ac.get(f"/api/account/export/{job}").status_code == 404
    le, word = _last_export(ac)
    assert (le["state"], le["downloaded_ts"], word) == ("cleared", None, "No longer kept")

    # a new one, downloaded
    second = _start(ac)
    assert _finished(ac, second) == "done"
    got = ac.get(f"/api/account/export/{second}")
    assert got.status_code == 200 and got.content[:2] == b"PK"
    le, word = _last_export(ac)
    assert (le["state"], le["job_id"], word) == ("downloaded", second, "Downloaded")
    assert le["downloaded_ts"] and le["ts"] == le["downloaded_ts"]
    downloaded = le["downloaded_ts"]

    # a newer export after that download: the newest export's state, the download date stays
    third = _start(ac)
    assert _finished(ac, third) == "done"
    le, word = _last_export(ac)
    assert (le["state"], le["job_id"], le["downloaded_ts"], word) == ("ready", third, downloaded, "Ready")


def test_last_export_of_an_export_that_failed_says_so(harness, monkeypatch):
    from balm.core import account_export

    def breaks(app, user, sink, **kw):
        raise RuntimeError("synthetic: the build fails")

    monkeypatch.setattr(account_export, "write_archive", breaks)
    ac = harness.login("member", email="member3@synthetic.test")
    job = _start(ac)
    assert _finished(ac, job) == "failed"
    le, word = _last_export(ac)
    assert (le["state"], le["job_id"], le["downloaded_ts"], word) == ("failed", job, None, "Failed")


def test_a_ready_export_whose_file_is_gone_is_no_longer_kept(harness):
    """Archives are never in backups: after a restore the job row may say
    done while the file is not there, and the download answers 404."""
    from balm.core import account_export

    ac = harness.login("member", email="member4@synthetic.test")
    job = _start(ac)
    assert _finished(ac, job) == "done"
    account_export.remove_file(harness.settings.data_dir, ac.user["id"], job)
    assert ac.get(f"/api/account/export/{job}").status_code == 404
    le, word = _last_export(ac)
    assert (le["state"], word) == ("cleared", "No longer kept")


def test_the_home_tile_says_the_same(harness, monkeypatch):
    from balm.core.web import RequestContext, User

    ac = harness.login("member", email="member5@synthetic.test")
    rc = RequestContext(None, settings=harness.settings, app=harness.app, user=None)
    rc._user = User(ac.user["id"], ac.user["email"], ac.user["display_name"], ac.user["role"])

    def tile_says() -> str:
        tile = harness.app.state.lanes[0].card.summary(rc)
        return next(r for r in tile["rows"] if r["label"] == "Last export")["value"]

    job = _start(ac)
    assert _finished(ac, job) == "done"
    assert tile_says() == "Ready"
    with monkeypatch.context() as mp:
        mp.setattr(auth, "EXPORT_KEEP_S", -60)
        auth.clear_stale_exports()
    assert tile_says() == "No longer kept", "the tile on Home said 'Ready' for an export nobody can download"
