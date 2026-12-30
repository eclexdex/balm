"""Visit lane API tests through the real harness (CONTRACT §11): auth,
consent, ownership 404s, audit, timeline, crypto-shred, card, E1 hook."""
from __future__ import annotations

import json
import sqlite3

import pytest

from balm.core import audit as audit_mod
from balm.core import consent as consent_mod
from balm.core import timeline as timeline_mod
from balm.core.blobs import BlobNotFound
from balm.lanes.visit import LANE


def _visit(**kw):
    body = {
        "visit_date": "2026-06-15",
        "facility": "Synthetic General Hospital",
        "provider": "Dr. Ada Fake",
        "provider_contact_id": "careteam-ab12",
        "reason": "Annual synthetic check-up",
        "summary": "All fabricated values within synthetic ranges.",
    }
    body.update(kw)
    return body


def _create(member, **kw):
    r = member.post("/api/visit/visits", json=_visit(**kw))
    assert r.status_code == 200, r.text
    return r.json()["data"]["visit"]


def _patch(u, path, json):
    """AuthedClient has no .patch; send its cookie/CSRF/Origin manually."""
    return u._c.patch(path, json=json, headers=u._headers())


# ------------------------------------------------------------------- auth
def test_auth_required(harness):
    r = harness.client.get("/api/visit/visits")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "auth_required"


def test_csrf_enforced(harness, member):
    r = harness.client.post(
        "/api/visit/visits", json=_visit(),
        headers={"Cookie": f"__Host-balm_s={member.sid}",
                 "Origin": harness.settings.public_origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "csrf"


# --------------------------------------------------------------- creation
def test_create_validates_and_audits(harness, member):
    r = member.post("/api/visit/visits", json=_visit(visit_date="2026-02-30"))
    assert r.status_code == 400
    r = member.post("/api/visit/visits", json=_visit(facility="x" * 201))
    assert r.status_code == 400
    v = _create(member)
    rows = audit_mod.for_subject(member.user["id"], limit=10)
    assert any(r_["action"] == "visit.create" and r_["target_id"] == v["id"]
               for r_ in rows)


def test_create_emits_timeline_event(harness, member):
    v = _create(member)
    evs = timeline_mod.list(member.user["id"], cards=["visit"])
    assert any(e["kind"] == "visit" and e["occurred_at"] == "2026-06-15"
               and e["ref_id"] == v["id"]
               and "Synthetic General Hospital" in e["title"] for e in evs)


def test_list_year_and_search(harness, member):
    _create(member, visit_date="2025-12-01", facility="Beta Clinic")
    _create(member, visit_date="2026-03-02", facility="Alpha Clinic")
    r = member.get("/api/visit/visits")
    d = r.json()["data"]
    assert d["count"] == 2 and d["years"] == ["2026", "2025"]
    r = member.get("/api/visit/visits?year=2026")
    assert r.json()["data"]["count"] == 1
    r = member.get("/api/visit/visits?q=beta")
    assert r.json()["data"]["count"] == 1
    r = member.get("/api/visit/visits?q=" + "x" * 201)
    assert r.status_code == 400


def test_detail_roundtrip(harness, member):
    v = _create(member)
    r = member.get(f"/api/visit/visits/{v['id']}")
    d = r.json()["data"]
    assert d["visit"]["provider"] == "Dr. Ada Fake"
    assert d["visit"]["provider_contact_id"] == "careteam-ab12"
    assert d["followups"] == [] and d["attachments"] == []


def test_update_patch(harness, member):
    v = _create(member)
    r = _patch(member, f"/api/visit/visits/{v['id']}",
               {"facility": "Mock Clinic", "visit_date": "2026-06-20"})
    assert r.status_code == 200
    d = r.json()["data"]["visit"]
    assert d["facility"] == "Mock Clinic"
    assert d["visit_date"] == "2026-06-20"
    assert d["reason"] == "Annual synthetic check-up"


# ------------------------------------------------------------- isolation
def test_other_member_and_admin_get_404(harness, member, other, admin):
    v = _create(member)
    r = member.post(f"/api/visit/visits/{v['id']}/followups",
                    json={"text": "mine", "due": "2026-12-01"})
    fid = r.json()["data"]["followup"]["id"]
    for u in (other, admin):
        assert u.get(f"/api/visit/visits/{v['id']}").status_code == 404
        assert u.get("/api/visit/visits").json()["data"]["count"] == 0
        assert u.get("/api/visit/summary").json()["data"]["visits"] == 0
        assert u.post(f"/api/visit/visits/{v['id']}/followups",
                      json={"text": "x", "due": "2026-12-01"}
                      ).status_code == 404
        # identity spoof via query param is ignored (mutant probe)
        assert u.get(f"/api/visit/visits/{v['id']}?user_id="
                     f"{member.user['id']}").status_code == 404
        assert _patch(u, f"/api/visit/followups/{fid}",
                      {"done": True}).status_code == 404
        assert u.delete(f"/api/visit/followups/{fid}").status_code == 404
        assert u.delete(f"/api/visit/visits/{v['id']}").status_code == 404


def test_attachment_file_isolation(harness, member, other, admin):
    v = _create(member)
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments",
                      files=[("file", ("a.txt", b"member-only",
                                       "text/plain"))])
    assert r.status_code == 200, r.text
    att = r.json()["data"]["attachments"][0]
    url = f"/api/visit/visits/{v['id']}/attachments/{att['id']}/file"
    assert member.get(url).status_code == 200
    assert other.get(url).status_code == 404
    assert admin.get(url).status_code == 404
    # other cannot even attach to member's visit
    assert other.upload(f"/api/visit/visits/{v['id']}/attachments",
                        files=[("file", ("b.txt", b"x", "text/plain"))]
                        ).status_code == 404


# ------------------------------------------------------------ attachments
def test_attachment_upload_download_meta(harness, member):
    v = _create(member)
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments",
                      files=[("file", ("referral.pdf", b"%PDF-fake",
                                       "application/pdf"))])
    d = r.json()["data"]
    att = d["attachments"][0]
    assert d["count"] == 1
    r = member.get(f"/api/visit/visits/{v['id']}")
    atts = r.json()["data"]["attachments"]
    assert atts[0]["name"] == "referral.pdf"
    assert atts[0]["size"] == 9
    assert atts[0]["mime"] == "application/pdf"
    url = f"/api/visit/visits/{v['id']}/attachments/{att['id']}/file"
    r = member.get(url)
    assert r.status_code == 200 and r.content == b"%PDF-fake"
    assert "attachment" in r.headers.get("content-disposition", "")
    # audited + timeline'd
    rows = audit_mod.for_subject(member.user["id"], limit=10)
    assert any(r_["action"] == "visit.attach" for r_ in rows)
    assert any(r_["action"] == "visit.download" for r_ in rows)
    evs = timeline_mod.list(member.user["id"], cards=["visit"])
    assert any(e["kind"] == "attachment" and "referral.pdf" in e["title"]
               for e in evs)


def test_upload_requires_files(harness, member):
    v = _create(member)
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments", files=[])
    assert r.status_code == 400


def test_attachment_cap_rolls_back_blobs(harness, member):
    from balm.lanes.visit import engine as eng
    v = _create(member)
    files = [("file", (f"a{i}.txt", b"x", "text/plain"))
             for i in range(eng.ATTACH_MAX_PER_VISIT)]
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments", files=files)
    assert r.status_code == 200
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments",
                      files=[("file", ("one-more.txt", b"x", "text/plain"))])
    assert r.status_code == 400
    # the rejected blob was shredded again: only ATTACH_MAX on record
    r = member.get(f"/api/visit/visits/{v['id']}/attachments")
    assert r.json()["data"]["count"] == eng.ATTACH_MAX_PER_VISIT


def test_delete_attachment_shreds_blob(harness, member):
    v = _create(member)
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments",
                      files=[("file", ("note.txt", b"shred-me",
                                       "text/plain"))])
    att = r.json()["data"]["attachments"][0]
    blobs = harness.app.state.blobs
    bid = att["blob_id"]
    assert blobs.meta(member.user["id"], bid).size == 8
    r = member.delete(f"/api/visit/visits/{v['id']}/attachments/{att['id']}")
    assert r.status_code == 200
    assert r.json()["data"]["blob_shredded"] is True
    with pytest.raises(BlobNotFound):
        blobs.get(member.user["id"], bid)
    # ciphertext file is gone from disk too
    import glob
    assert not glob.glob(str(harness.settings.data_dir) + "/blobs/*/*/"
                         + bid + ".bin")
    r = member.get(f"/api/visit/visits/{v['id']}/attachments/{att['id']}/file")
    assert r.status_code == 404


# ------------------------------------------------------- crypto-shred (d)
def test_delete_visit_shreds_all_attachment_blobs(harness, member):
    v = _create(member)
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments",
                      files=[("file", (f"f{i}.bin", bytes([i]) * 10,
                                       "application/octet-stream"))
                             for i in range(3)])
    bids = [a["blob_id"] for a in r.json()["data"]["attachments"]]
    r = member.post(f"/api/visit/visits/{v['id']}/followups",
                    json={"text": "recheck", "due": "2026-12-01"})
    assert r.status_code == 200
    r = member.delete(f"/api/visit/visits/{v['id']}")
    d = r.json()["data"]
    assert d["attachments_shredded"] == 3 and d["followups_deleted"] == 1
    blobs = harness.app.state.blobs
    for bid in bids:
        with pytest.raises(BlobNotFound):
            blobs.get(member.user["id"], bid)
    assert blobs.list(member.user["id"], kind="visit") == []
    # lane tables empty for this user (E8: only visit_* touched)
    con = sqlite3.connect(str(harness.settings.data_dir) + "/balm.db")
    n = con.execute("SELECT COUNT(*) FROM visit_visits").fetchone()[0]
    n_att = con.execute("SELECT COUNT(*) FROM visit_attachments").fetchone()[0]
    n_fup = con.execute("SELECT COUNT(*) FROM visit_followups").fetchone()[0]
    con.close()
    assert (n, n_att, n_fup) == (0, 0, 0)
    # audit recorded the shred
    rows = audit_mod.for_subject(member.user["id"], limit=10)
    ev = next(r_ for r_ in rows if r_["action"] == "visit.delete")
    assert ev["meta"]["attachments"] == 3


# --------------------------------------------------------------- followups
def test_followup_future_timeline_and_toggle(harness, member):
    v = _create(member)
    r = member.post(f"/api/visit/visits/{v['id']}/followups",
                    json={"text": "Book synthetic ultrasound",
                          "due": "2026-12-01"})
    assert r.status_code == 200
    fid = r.json()["data"]["followup"]["id"]
    evs = timeline_mod.list(member.user["id"], cards=["visit"])
    assert any(e["kind"] == "followup" and e["occurred_at"] == "2026-12-01"
               and "Book synthetic ultrasound" in e["title"] for e in evs)
    r = _patch(member, f"/api/visit/followups/{fid}", {"done": True})
    assert r.json()["data"]["followup"]["done"] is True
    rows = audit_mod.for_subject(member.user["id"], limit=20)
    assert any(r_["action"] == "visit.followup_done" for r_ in rows)
    r = _patch(member, f"/api/visit/followups/{fid}", {"done": False})
    assert r.json()["data"]["followup"]["done"] is False
    assert any(r_["action"] == "visit.followup_reopen" for r_ in
               audit_mod.for_subject(member.user["id"], limit=20))
    r = _patch(member, f"/api/visit/followups/{fid}", {"done": "yes"})
    assert r.status_code == 400
    r = member.delete(f"/api/visit/followups/{fid}")
    assert r.status_code == 200
    assert member.get(f"/api/visit/visits/{v['id']}").json()["data"][
        "visit"]["n_followups"] == 0


def test_followup_validation(harness, member):
    v = _create(member)
    r = member.post(f"/api/visit/visits/{v['id']}/followups",
                    json={"text": "", "due": "2026-12-01"})
    assert r.status_code == 400
    r = member.post(f"/api/visit/visits/{v['id']}/followups",
                    json={"text": "ok", "due": "December"})
    assert r.status_code == 400


# ----------------------------------------------------------------- consent
def test_store_consent_required_for_writes(harness):
    u = harness.login("member")
    # explicit revoke (absent scopes default to allowed per CORE)
    consent_mod.set_consent(u.user["id"], "store", False, actor_id=u.user["id"])
    r = u.post("/api/visit/visits", json=_visit())
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "consent_required"
    v_id = "none"
    r = u.upload(f"/api/visit/visits/{v_id}/attachments",
                 files=[("file", ("a.txt", b"x", "text/plain"))])
    assert r.status_code == 409
    r = u.post(f"/api/visit/visits/{v_id}/followups",
               json={"text": "t", "due": "2026-12-01"})
    assert r.status_code == 409
    # reads stay available
    assert u.get("/api/visit/visits").status_code == 200
    # allow and retry
    consent_mod.set_consent(u.user["id"], "store", True,
                            actor_id=u.user["id"])
    assert u.post("/api/visit/visits", json=_visit()).status_code == 200


# ------------------------------------------------------------- card + E1
def test_home_card_tile(harness, member):
    _create(member, visit_date="2026-11-01")
    r = member.get("/api/home/cards")
    tile = next(c for c in r.json()["data"]["cards"] if c["kind"] == "visit")
    labels = {row["label"]: row["value"] for row in tile["rows"]}
    assert tile["source"] == "balm visits db"
    assert tile["error"] is None and tile["stale"] is False
    assert labels.get("Visits logged") == "1"
    assert labels.get("Last visit") == "2026-11-01"
    r = member.get("/api/visit/summary")
    d = r.json()["data"]
    assert d["visits"] == 1 and d["attachments"] == 0


def test_card_badge_when_overdue(harness, member):
    v = _create(member, visit_date="2026-10-01")
    member.post(f"/api/visit/visits/{v['id']}/followups",
                json={"text": "late thing", "due": "2020-01-01"})
    r = member.get("/api/home/cards")
    tile = next(c for c in r.json()["data"]["cards"] if c["kind"] == "visit")
    assert tile.get("badge") == {"text": "1 overdue", "tone": "hold"}


class _FakeRc:
    """Minimal duck-typed RequestContext for the E1 hook."""

    def __init__(self, member, harness):
        from balm.core import crypto, db as db_mod

        self.user = type("U", (), {"id": member.user["id"]})()
        self._db = db_mod.get_db()
        self._ukey = crypto.keyring.for_user(member.user["id"])
        self._blobs = harness.app.state.blobs

    @property
    def db(self):
        return self._db

    @property
    def ukey(self):
        return self._ukey

    @property
    def blobs(self):
        return self._blobs


def test_e1_export_hook_files(harness, member):
    v = _create(member)
    member.upload(f"/api/visit/visits/{v['id']}/attachments",
                  files=[("file", ("report.txt", b"data", "text/plain"))])
    member.post(f"/api/visit/visits/{v['id']}/followups",
                json={"text": "call clinic", "due": "2026-12-01"})
    files = LANE.export(_FakeRc(member, harness))
    assert set(files) == {"visits.json", "followups.txt", "attachments.json"}
    data = json.loads(files["visits.json"])
    assert data[0]["facility"] == "Synthetic General Hospital"
    assert data[0]["followups"][0]["text"] == "call clinic"
    assert "[open] 2026-12-01 call clinic" in \
        files["followups.txt"].decode("utf-8")
    atts = json.loads(files["attachments.json"])
    assert atts[0]["name"] == "report.txt"
    assert len(atts[0]["sha256"]) == 64


# ------------------------------------------------------ privacy at rest
def test_no_plaintext_detail_columns_in_db(harness, member):
    _create(member, facility="VeryDistinctFacilityMarker",
            summary="VeryDistinctSummaryMarker")
    con = sqlite3.connect(str(harness.settings.data_dir) + "/balm.db")
    dump = "\n".join(con.iterdump())
    con.close()
    assert "VeryDistinctFacilityMarker" not in dump
    assert "VeryDistinctSummaryMarker" not in dump


# ------------------------- SECFIX-B2: security review H6, M4 and attachments
from balm.lanes.visit import engine as visit_engine  # noqa: E402
from balm.lanes.visit import routes as visit_routes  # noqa: E402

HOSTILE_NAME = 'evil"; filename="page.html\r\nSet-Cookie: session=stolen\r\n\r\n<script>x</script>'
NON_LATIN_NAME = "выписка из больницы 退院サマリー.pdf"


def _withdraw_every_consent(ac):
    for scope in consent_mod.SCOPES:
        consent_mod.set_consent(ac.user["id"], scope, False, actor_id=ac.user["id"])


def _attach_stored(harness, member, visit_id, name, data=b"%PDF-synthetic", mime="application/pdf"):
    """An attachment whose stored name is exactly `name` (a browser upload
    cannot be trusted to carry a hostile name through unchanged)."""
    from balm.core import crypto as crypto_mod
    from balm.core import db as db_mod
    uid = member.user["id"]
    ref = harness.app.state.blobs.put(uid, "visit", data, mime=mime, name_hint=name)
    store = visit_engine.Store(uid, db_mod.get_db(), crypto_mod.keyring.for_user(uid))
    return store.add_attachments(visit_id, [ref.id])[0]


def test_deleting_a_followup_an_attachment_and_a_visit_needs_no_consent(harness, member):
    """Review M4: withdrawing consent must never block cleanup."""
    v = _create(member)
    att = member.upload(f"/api/visit/visits/{v['id']}/attachments",
                        files=[("file", ("a.txt", b"synthetic", "text/plain"))]
                        ).json()["data"]["attachments"][0]
    fup = member.post(f"/api/visit/visits/{v['id']}/followups",
                      json={"text": "book the synthetic scan", "due": "2031-07-08"}).json()["data"]["followup"]
    _withdraw_every_consent(member)
    r = member.post("/api/visit/visits", json=_visit())        # adding still needs it
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    assert member.delete(f"/api/visit/followups/{fup['id']}").status_code == 200
    assert member.delete(f"/api/visit/visits/{v['id']}/attachments/{att['id']}").status_code == 200
    assert member.delete(f"/api/visit/visits/{v['id']}").status_code == 200
    assert member.get("/api/visit/visits").json()["data"]["count"] == 0


def test_the_audit_trail_never_holds_a_visit_date_a_due_date_or_a_file_name(harness, member):
    """Review H6: audit rows outlive the account; they say what happened only."""
    v = _create(member, visit_date="2019-03-04", facility="Quokka General", reason="synthetic knee pain")
    _patch(member, f"/api/visit/visits/{v['id']}", {"visit_date": "2019-03-05"})
    member.upload(f"/api/visit/visits/{v['id']}/attachments",
                  files=[("file", ("zebra-referral.pdf", b"%PDF-fake", "application/pdf"))])
    fup = member.post(f"/api/visit/visits/{v['id']}/followups",
                      json={"text": "book the synthetic scan", "due": "2031-07-08"}).json()["data"]["followup"]
    _patch(member, f"/api/visit/followups/{fup['id']}", {"done": True})
    rows = [e for e in audit_mod.for_subject(member.user["id"], limit=50)
            if e["action"].startswith("visit.")]
    assert {e["action"] for e in rows} == {"visit.create", "visit.update", "visit.attach",
                                           "visit.followup_add", "visit.followup_done"}
    text = json.dumps(rows)
    for secret in ("2019-03-04", "2019-03-05", "2031-07-08", "Quokka", "knee", "zebra", "scan"):
        assert secret not in text, secret


def test_an_attachment_keeps_the_type_its_bytes_say_not_the_one_declared(harness, member):
    v = _create(member)
    png = b"\x89PNG\r\n\x1a\n" + b"synthetic"
    r = member.upload(f"/api/visit/visits/{v['id']}/attachments",
                      files=[("file", ("page.html", png, "text/html")),
                             ("file", ("notes.bin", b"\x00\x01\x02 synthetic", "x-note/Jane Doe 1960-01-02"))])
    assert r.status_code == 200, r.text
    atts = member.get(f"/api/visit/visits/{v['id']}").json()["data"]["attachments"]
    assert sorted(a["mime"] for a in atts) == ["application/octet-stream", "image/png"]
    from balm.core import db as db_mod
    stored = [r["mime"] for r in db_mod.get_db().execute("SELECT mime FROM blobs WHERE kind='visit'")]
    assert sorted(stored) == ["application/octet-stream", "image/png"], "the declared type is not kept"


@pytest.mark.parametrize("name", [HOSTILE_NAME, NON_LATIN_NAME, "../../etc/passwd", "a\u202efdp.exe", ""])
def test_a_stored_attachment_is_always_a_download_of_an_opaque_file(harness, member, name):
    v = _create(member)
    att = _attach_stored(harness, member, v["id"], name or None,
                         data=b"<html><script>alert(1)</script></html>", mime="text/html")
    r = member.get(f"/api/visit/visits/{v['id']}/attachments/{att['id']}/file")
    assert r.status_code == 200 and r.content == b"<html><script>alert(1)</script></html>"
    assert r.headers["content-type"] == "application/octet-stream"
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert set(r.headers) & {"set-cookie"} == set()
    cd = r.headers["content-disposition"]
    assert cd == visit_routes.content_disposition(name or att["blob_id"][:12])
    kind, plain, encoded = cd.split("; ")
    assert kind == "attachment"
    assert plain.startswith('filename="') and plain.endswith('"')
    assert not set(plain[len('filename="'):-1]) - set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._ -")
    assert encoded.startswith("filename*=UTF-8\'\'")
    assert not set(encoded[len("filename*=UTF-8\'\'"):]) - set(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-~%")


def test_the_download_name_survives_in_any_script_and_cannot_break_the_header():
    from urllib.parse import unquote
    cd = visit_routes.content_disposition(NON_LATIN_NAME)
    assert cd.startswith('attachment; filename="attachment.pdf"; filename*=UTF-8\'\'')
    assert unquote(cd.split("filename*=UTF-8\'\'")[1]) == NON_LATIN_NAME
    cd.encode("latin-1")                                    # a header a server can send
    hostile = visit_routes.content_disposition(HOSTILE_NAME)
    for forbidden in ("\r", "\n", "<", ">"):
        assert forbidden not in hostile
    assert hostile.count('"') == 2 and hostile.count(";") == 2, "one filename, one filename*: nothing added"
    assert "Set-Cookie:" not in hostile                     # the colon is encoded or replaced
    assert visit_routes.content_disposition("a\u202efdp.exe") == (
        'attachment; filename="afdp.exe"; filename*=UTF-8\'\'afdp.exe')
    assert visit_routes.content_disposition(None).startswith('attachment; filename="attachment"')
    assert len(visit_routes.download_name("x" * 400 + ".pdf")) <= visit_routes.DOWNLOAD_NAME_MAX
