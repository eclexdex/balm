"""API tests: summary/card, consent texts, export status wrapper, lane wiring
(registry, ERRATA E1 export, home tile). Synthetic data only."""
from __future__ import annotations

import json
import time

from balm.core import consent as consent_mod
from balm.core.web import RequestContext

# The five scopes every server has; the web-lookup scope of the Medications
# interaction check joins them once balm.core.consent lists it.
BASE_SCOPES = ["store", "ai_processing", "literature", "swarm", "share_clinician"]
SCOPES_NOW = BASE_SCOPES + [s for s in ("meds_web_lookup",) if s in consent_mod.SCOPES]


def _member(h, **kw):
    return h.login("member", **kw)


# ---------------------------------------------------------------- summary
def test_summary_shape(harness):
    ac = _member(harness, email="sum@example.test")
    r = ac.get("/api/account/summary")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["profile"]["email"] == "sum@example.test"
    assert data["profile"]["display_name"] == "Test member"
    assert data["two_factor"]["on"] is True  # harness enrolls TOTP
    assert data["sessions_active"] >= 1
    assert sorted(data["consents"]) == sorted(SCOPES_NOW)
    assert list(consent_mod.SCOPES) == SCOPES_NOW
    assert data["last_export"]["state"] == "never"
    assert len(data["rows"]) == 4


def test_card_summary_tile_shape(harness):
    rc = RequestContext(None, settings=harness.settings, app=harness.app,
                        user=None)
    from balm.core.web import User

    ac = _member(harness, email="card@example.test")
    rc._user = User(ac.user["id"], ac.user["email"], ac.user["display_name"],
                    ac.user["role"])
    out = harness.app.state.lanes[0].card.summary(rc)
    assert out["source"] == "balm account lane"
    assert len(out["rows"]) == 4
    assert out["badge"] == {"text": "2FA on", "tone": "pass"}
    labels = [r["label"] for r in out["rows"]]
    assert labels == ["Two-factor", "Active sessions", "Consents", "Last export"]


def test_card_badge_hold_when_2fa_off(harness):
    from balm.core import db

    ac = _member(harness, email="no2fa@example.test")
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE users SET totp_enrolled=0 WHERE id=?", (ac.user["id"],))
    rc = RequestContext(None, settings=harness.settings, app=harness.app,
                        user=None)
    from balm.core.web import User

    rc._user = User(ac.user["id"], ac.user["email"], ac.user["display_name"],
                    ac.user["role"])
    out = harness.app.state.lanes[0].card.summary(rc)
    assert out["badge"] == {"text": "Set up 2FA", "tone": "hold"}
    assert out["rows"][0]["value"] == "Off"


# ---------------------------------------------------------- consent texts
def test_consent_texts_route(harness):
    ac = _member(harness, email="ct@example.test")
    r = ac.get("/api/account/consent-texts")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["version"] >= 2
    assert [t["scope"] for t in data["texts"]] == SCOPES_NOW
    store = data["texts"][0]
    assert store["stops"] and store["allows"] and store["plain"]
    assert data["allows"]["store"] is True


def test_consent_texts_require_auth(harness):
    assert harness.client.get("/api/account/consent-texts").status_code == 401


# ---------------------------------------------------------- export status
def _wait_done(ac, job_id, tries=80):
    for _ in range(tries):
        st = ac.get(f"/api/account/export/status/{job_id}")
        assert st.status_code == 200
        state = st.json()["data"]["state"]
        if state in ("ready", "failed", "downloaded"):
            return st.json()["data"]
        time.sleep(0.1)
    raise AssertionError("export job never finished")


def test_export_status_lifecycle(harness):
    ac = _member(harness, email="exp@example.test")
    started = ac.post("/api/account/export", json={})
    assert started.status_code == 202
    job_id = started.json()["data"]["job_id"]
    st = _wait_done(ac, job_id)
    assert st["state"] == "ready"
    assert st["download_href"] == f"/api/account/export/{job_id}"
    dl = ac.get(st["download_href"])
    assert dl.status_code == 200
    assert dl.headers["content-type"] == "application/zip"
    after = ac.get(f"/api/account/export/status/{job_id}").json()["data"]
    assert after["state"] == "downloaded" and after["download_href"] is None
    # download-once (CORE): a second fetch 404s
    assert ac.get(st["download_href"]).status_code == 404


def test_export_status_other_users_job_404(harness):
    ac1 = _member(harness, email="exp-a@example.test")
    ac2 = _member(harness, email="exp-b@example.test")
    job_id = ac1.post("/api/account/export", json={}).json()["data"]["job_id"]
    assert ac2.get(f"/api/account/export/status/{job_id}").status_code == 404


def test_export_status_unknown_job_404(harness):
    ac = _member(harness)
    assert ac.get("/api/account/export/status/j_nope").status_code == 404


def test_export_status_rejects_non_export_job(harness):
    # a job of another kind owned by the caller must not be readable here
    from balm.core import jobs as jobs_mod

    ac = _member(harness)
    jobs_mod.register("account.synthetic", lambda ctx: {"x": 1})
    jid = jobs_mod.submit("account.synthetic", ac.user["id"], {})
    assert ac.get(f"/api/account/export/status/{jid}").status_code == 404


# ------------------------------------------------------------- lane wiring
def test_lane_registry_shape():
    from balm.lanes.account import LANE

    assert LANE.id == "account"
    assert LANE.card is not None and LANE.card.kind == "account"
    assert LANE.export is not None  # ERRATA E1
    paths = {(r.method, r.path) for r in LANE.routes}
    assert ("GET", "summary") in paths
    assert ("GET", "history") in paths
    assert ("GET", "history/{seq}/proof") in paths
    assert ("GET", "consent-texts") in paths
    assert ("GET", "export/status/{job_id}") in paths


def test_lane_export_files(harness):
    rc = RequestContext(None, settings=harness.settings, app=harness.app,
                        user=None)
    from balm.core.web import User

    ac = _member(harness, email="lex@example.test")
    rc._user = User(ac.user["id"], ac.user["email"], ac.user["display_name"],
                    ac.user["role"])
    files = harness.app.state.lanes[0].export(rc)
    assert set(files) == {"profile.json", "consent_history.json"}
    profile = json.loads(files["profile.json"])
    assert profile["id"] == ac.user["id"] and profile["email"]
    history = json.loads(files["consent_history.json"])
    assert isinstance(history, list) and history  # consent defaults recorded


def test_home_cards_includes_account_tile(harness):
    ac = _member(harness, email="tile@example.test")
    r = ac.get("/api/home/cards")
    assert r.status_code == 200
    tiles = r.json()["data"]["cards"]
    kinds = [t["kind"] for t in tiles]
    assert "account" in kinds
    tile = next(t for t in tiles if t["kind"] == "account")
    assert tile["href"] == "/app/account"
    assert len(tile["rows"]) == 4
    assert tile["error"] is None


def test_app_account_page_served(harness):
    r = harness.client.get("/app/account")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
