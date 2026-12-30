"""Security review 2026-11-10: transport, the account export and housekeeping.

H2  BALM_REQUIRE_HTTPS_EGRESS: on, no model, literature, web-lookup or anchor
    address may be plain http unless it is on this machine; off (the default
    for now), such an address is used and said as a warning in words.
M4  The full account export leaves the server at its one download, or an hour
    after it was built when nobody fetches it. (Since the bug scan of
    2026-11-22 the archive is a sealed file on disk, balm.core.account_export;
    jobs.result_enc holds a few counts and is still cleared at the same two
    moments. More in tests/core/test_account_export.py.)

Synthetic data only.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

import pytest

from balm.core import ai as ai_mod
from balm.core import auth as auth_mod
from balm.core import db, jobs, security
from balm.core.config import ENV_DEFAULTS, ConfigError, Settings, is_loopback_base, transport_encrypted
from balm.testing import make_harness


# ======================================================================= H2
REMOTE_HTTP = "http://gate.example.test:4000"
REMOTE_HTTPS = "https://gate.example.test:4443"


def settings(**kw) -> Settings:
    base = dict(env="test", ai_allowlist=("gate.example.test:4000", "gate.example.test:4443", "127.0.0.1:4000",
                                          "localhost:4000", "[::1]:4000", "lit.example.test:8090"),
                weblookup_allowlist=("search.example.test:8800", "search.example.test:443"))
    base.update(kw)
    return Settings(**base)


@pytest.mark.parametrize("url, encrypted", [
    (REMOTE_HTTPS, True),
    ("https://runtime.internal", True),
    ("http://127.0.0.1:4000", True),
    ("http://localhost:4000/v1", True),
    ("http://[::1]:4000", True),
    (REMOTE_HTTP, False),
    ("http://runtime.internal:4000", False),
    ("http://127.0.0.1.example.test:4000", False),
    ("http://localhost.example.test", False),
    ("ftp://gate.example.test", False),
    ("not a url", False),
    ("", False),
])
def test_what_counts_as_encrypted_transport(url, encrypted):
    assert transport_encrypted(url) is encrypted
    if url.startswith("http://") and encrypted:
        assert is_loopback_base(url)


def test_the_setting_is_off_by_default_and_read_from_the_environment(monkeypatch):
    assert Settings().require_https_egress is False
    assert dict(ENV_DEFAULTS)["BALM_REQUIRE_HTTPS_EGRESS"] == "0"
    for name, _default in ENV_DEFAULTS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("BALM_ENV", "test")
    assert Settings.from_env().require_https_egress is False
    monkeypatch.setenv("BALM_REQUIRE_HTTPS_EGRESS", "1")
    assert Settings.from_env().require_https_egress is True
    monkeypatch.setenv("BALM_REQUIRE_HTTPS_EGRESS", "maybe")
    with pytest.raises(ConfigError):
        Settings.from_env()


@pytest.mark.parametrize("field, name", [
    ("ai_base", "BALM_AI_BASE"), ("lit_base", "BALM_LIT_BASE"), ("weblookup_base", "BALM_WEBLOOKUP_BASE"),
])
def test_on_refuses_to_start_with_a_plain_http_address_on_another_machine(field, name):
    remote = {"ai_base": REMOTE_HTTP, "lit_base": "http://lit.example.test:8090",
              "weblookup_base": "http://search.example.test:8800"}[field]
    settings(**{field: remote}).validate_for_start()          # off: accepted
    with pytest.raises(ConfigError, match=name):
        settings(require_https_egress=True, **{field: remote}).validate_for_start()
    # https, and http on this machine, start with it on
    settings(require_https_egress=True, ai_base=REMOTE_HTTPS, lit_base="http://127.0.0.1:4000",
             weblookup_base="https://search.example.test").validate_for_start()
    with pytest.raises(ConfigError):
        settings(require_https_egress="yes").validate_for_start()


def test_every_address_setting_is_covered_by_the_transport_check():
    """Structural: a new *_base / *_url setting must be added to egress_bases
    (or be loopback-only by its own rule, like speech), or the check and the
    warnings silently miss it."""
    import dataclasses

    listed = {name for _label, name, _base in dataclasses.replace(
        Settings(), ai_base="x", lit_base="x", weblookup_base="x", anchor_mode="mainnet",
        anchor_arc_url="x", anchor_woc_base="x").egress_bases()}
    loopback_only = {"asr_base", "tts_base", "interview_speech_base"}
    for name in loopback_only:
        with pytest.raises(ConfigError):
            dataclasses.replace(Settings(), **{name: REMOTE_HTTPS}, conversations_config='synthetic',
                                ai_allowlist=('gate.example.test:4443',))._check_voice_bases()
    fields = {f.name for f in dataclasses.fields(Settings) if f.name.endswith(("_base", "_url"))}
    env_of = {"ai_base": "BALM_AI_BASE", "lit_base": "BALM_LIT_BASE", "weblookup_base": "BALM_WEBLOOKUP_BASE",
              "anchor_arc_url": "BALM_ANCHOR_ARC_URL", "anchor_woc_base": "BALM_ANCHOR_WOC_BASE"}
    assert fields - loopback_only == set(env_of)
    assert listed == set(env_of.values())


def test_off_says_the_unencrypted_state_in_words():
    quiet = settings(ai_base=REMOTE_HTTPS, lit_base="http://127.0.0.1:4000")
    assert quiet.transport_warnings() == []
    loud = settings(ai_base=REMOTE_HTTP, lit_base="http://lit.example.test:8090")
    warnings = loud.transport_warnings()
    assert len(warnings) == 2
    assert "model gateway (BALM_AI_BASE)" in warnings[0] and "gate.example.test:4000" in warnings[0]
    assert "literature service (BALM_LIT_BASE)" in warnings[1]
    for sentence in warnings:
        assert "not encrypted on the network" in sentence and "BALM_REQUIRE_HTTPS_EGRESS=1" in sentence
    # the anchor counts only when it broadcasts
    assert settings(anchor_arc_url="http://gate.example.test:4000").transport_warnings() == []
    assert len(settings(anchor_mode="testnet", anchor_arc_url="http://gate.example.test:4000").transport_warnings()) == 1


def test_on_refuses_the_call_itself_first_hop_and_redirect(monkeypatch):
    """Belt and braces at the choke point: a Settings object built without
    validation, or a redirect to http, still sends nothing unencrypted."""
    on = settings(require_https_egress=True, ai_base=REMOTE_HTTPS)
    monkeypatch.setattr(ai_mod, "_SETTINGS", on)
    with pytest.raises(ai_mod.EgressRefused, match="not https"):
        ai_mod._check_allowed(REMOTE_HTTP + "/v1/chat/completions")
    ai_mod._check_allowed(REMOTE_HTTPS + "/v1/chat/completions")
    ai_mod._check_allowed("http://127.0.0.1:4000/v1/chat/completions")
    # off: the same address passes (and is warned about elsewhere)
    monkeypatch.setattr(ai_mod, "_SETTINGS", settings(ai_base=REMOTE_HTTP))
    ai_mod._check_allowed(REMOTE_HTTP + "/v1/chat/completions")

    class Redirecting:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def stream(self, method, url, **k):
            class Reply:
                status_code = 307
                headers = {"location": REMOTE_HTTP + "/v1/chat/completions"}

                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False
            assert url.startswith("https://"), "the plain-http hop must never be requested"
            return Reply()

    monkeypatch.setattr(ai_mod, "_SETTINGS", on)
    monkeypatch.setattr(ai_mod.httpx, "Client", Redirecting)
    with pytest.raises(ai_mod.EgressRefused, match="not https"):
        ai_mod._http_post(REMOTE_HTTPS + "/v1/chat/completions", json_body={"probe": 1})


@pytest.mark.parametrize('outward',[True,False])
def test_socii_speech_rejects_both_redirect_directions(monkeypatch, outward):
    import httpx
    socii='http://127.0.0.1:18001'
    local='http://127.0.0.1:18002'
    s=settings(interview_speech_base=socii,conversations_config='synthetic',asr_base=local,
               ai_allowlist=('127.0.0.1:18001','127.0.0.1:18002'))
    s._check_voice_bases()
    src,dst=(socii,local) if outward else (local,socii)
    seen=[]
    def respond(req):
        seen.append(str(req.url))
        return httpx.Response(307,headers={'location':dst+'/v1/transcribe'})
    original=httpx.Client
    monkeypatch.setattr(ai_mod,'_SETTINGS',s)
    monkeypatch.setattr(ai_mod.httpx,'Client',lambda **kw: original(transport=httpx.MockTransport(respond),**kw))
    with pytest.raises(ai_mod.EgressRefused,match='interview speech'):
        ai_mod._http_post(src+'/v1/transcribe', json_body={'probe':1},local_only=True)
    assert seen==[src+'/v1/transcribe']


def test_the_admin_health_check_reports_the_transport():
    h = make_harness()   # the harness talks to http://ai-gate.test:8443: not encrypted
    try:
        health = h.login("admin").get("/api/admin/health").json()["data"]["health"]
        transport = health["transport"]
        assert transport["encrypted"] is False and transport["https_required"] is False
        assert len(transport["warnings"]) == 2 and all("plain http" in s for s in transport["warnings"])
        assert h.login("member").get("/api/admin/health").status_code == 403
    finally:
        h.close()


# ============================================================ export (M4)
@pytest.fixture()
def harness():
    h = make_harness()
    yield h
    h.close()


def build_export(u):
    r = u.post("/api/account/export", json={})
    assert r.status_code == 202, r.text
    job_id = r.json()["data"]["job_id"]
    for _ in range(200):
        if jobs.get(job_id, u.user["id"]).status == "done":
            return job_id
        time.sleep(0.02)
    raise AssertionError("export job did not finish")


def stored(job_id):
    return db.get_db().execute("SELECT result_enc, status FROM jobs WHERE id=?", (job_id,)).fetchone()


def make_old(job_id, seconds):
    con = db.get_db()
    with db.tx(con):
        con.execute("UPDATE jobs SET updated=? WHERE id=?",
                    ((datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(timespec="seconds"), job_id))


def archive_file(harness, u, job_id):
    from balm.core import account_export

    return account_export.archive_path(harness.settings.data_dir, u.user["id"], job_id)


def test_the_export_archive_leaves_the_database_with_its_one_download(harness):
    u = harness.login("member")
    job_id = build_export(u)
    assert stored(job_id)["result_enc"] is not None
    assert archive_file(harness, u, job_id).is_file()
    r = u.get(f"/api/account/export/{job_id}")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    row = stored(job_id)
    assert row["result_enc"] is None and row["status"] == "done"
    assert not archive_file(harness, u, job_id).exists()
    assert u.get(f"/api/account/export/{job_id}").status_code == 404   # download once, as before


def test_an_export_nobody_fetches_is_cleared_after_an_hour_and_never_served_empty(harness):
    u, other = harness.login("member"), harness.login("member")
    old, young, foreign = build_export(u), build_export(u), build_export(other)
    make_old(old, auth_mod.EXPORT_KEEP_S + 5)
    make_old(foreign, auth_mod.EXPORT_KEEP_S + 5)
    make_old(young, auth_mod.EXPORT_KEEP_S - 60)
    assert auth_mod.housekeep() == {"exports_cleared": 2}
    assert stored(old)["result_enc"] is None and stored(foreign)["result_enc"] is None
    assert stored(young)["result_enc"] is not None
    # the cleared one is refused in words, not handed out as an empty file, and not "used"
    r = u.get(f"/api/account/export/{old}")
    assert r.status_code == 404 and "no longer kept" in r.json()["error"]["message"]
    assert db.get_db().execute("SELECT COUNT(*) FROM export_downloads WHERE job_id=?", (old,)).fetchone()[0] == 0
    assert u.get(f"/api/account/export/{young}").status_code == 200
    assert auth_mod.housekeep() == {"exports_cleared": 0}


def test_an_unfinished_export_cannot_be_downloaded_or_used_up(harness, monkeypatch):
    u = harness.login("member")
    monkeypatch.setattr(jobs, "_WAKE", type("Never", (), {"set": lambda self: None})())
    job_id = jobs.submit("account.export", u.user["id"], {})
    con = db.get_db()
    with db.tx(con):   # whatever a worker did meanwhile, pin it as not finished
        con.execute("UPDATE jobs SET status='running', result_enc=NULL WHERE id=?", (job_id,))
    r = u.get(f"/api/account/export/{job_id}")
    assert r.status_code == 404 and "not ready" in r.json()["error"]["message"]
    assert con.execute("SELECT COUNT(*) FROM export_downloads WHERE job_id=?", (job_id,)).fetchone()[0] == 0
    with db.tx(con):
        con.execute("UPDATE jobs SET status='failed' WHERE id=?", (job_id,))


def test_no_other_code_path_keeps_a_copy_of_the_export():
    """Structural: the archive exists as one sealed file (written only by
    balm.core.account_export), the job's result says it is still held, and
    both places that end its life are in balm.core.auth. (Until 2026-11-22
    this said "the archive exists in jobs.result_enc only": that was the
    defect, an archive as large as the account in one database value.)"""
    from pathlib import Path

    from balm.core import account_export

    source = (Path(auth_mod.__file__)).read_text()
    assert source.count("UPDATE jobs SET result_enc=NULL") == 2
    download = source[source.index("def h_account_export_download"):source.index("def h_account_delete")]
    assert "UPDATE jobs SET result_enc=NULL WHERE id=? AND user_id=?" in download
    assert download.index("INSERT INTO export_downloads") < download.index("UPDATE jobs SET result_enc=NULL")
    # the file goes after the download is recorded, and before anything is sent
    assert download.index("UPDATE jobs SET result_enc=NULL") < download.index("account_export.remove_file") \
        < download.index("StreamingResponse(")
    clear = source[source.index("def clear_stale_exports"):source.index("def housekeep")]
    assert clear.index("UPDATE jobs SET result_enc=NULL") < clear.index("account_export.sweep(")
    # nothing else in the application writes into the archive folder or puts the archive among the stored files
    root = Path(auth_mod.__file__).resolve().parents[1]
    writers = sorted(str(p.relative_to(root)) for p in root.rglob("*.py")
                     if "EXPORT_DIR" in p.read_text() or "account_export.build_file" in p.read_text())
    assert writers == ["core/account_export.py", "core/auth.py"]
    assert ".put(" not in Path(account_export.__file__).read_text()


# ============================================================ housekeeping
def middleware_of(app):
    layer = app.middleware_stack
    while layer is not None and not isinstance(layer, security.SecurityMiddleware):
        layer = getattr(layer, "app", None)
    assert layer is not None, "security middleware not found"
    return layer


def test_housekeeping_runs_from_any_request_when_due_and_never_breaks_it(harness, monkeypatch):
    calls = []
    monkeypatch.setattr(auth_mod, "housekeep", lambda: calls.append(time.monotonic()))
    mw = middleware_of(harness.app)
    # not due: an ordinary request starts nothing
    assert harness.client.get("/api/auth/session").status_code == 401
    assert calls == []
    # due: the next request, even the unauthenticated health probe, runs it once
    mw._housekeep_due = 0
    assert harness.client.get("/api/auth/session").status_code == 401
    assert len(calls) == 1
    assert mw._housekeep_due > time.monotonic() + security.HOUSEKEEP_EVERY_S - 5
    assert harness.client.get("/api/auth/session").status_code == 401
    assert len(calls) == 1, "once per interval"

    def broken():
        raise RuntimeError("SYNTHETIC HOUSEKEEPING FAILURE")

    monkeypatch.setattr(auth_mod, "housekeep", broken)
    mw._housekeep_due = 0
    assert harness.client.get("/api/auth/session").status_code == 401, "the request is answered all the same"
    assert security.HOUSEKEEP_EVERY_S <= 600


def test_housekeeping_from_the_probe_clears_an_old_export_for_real(harness):
    u = harness.login("member")
    job_id = build_export(u)
    make_old(job_id, auth_mod.EXPORT_KEEP_S + 5)
    middleware_of(harness.app)._housekeep_due = 0
    assert harness.client.get("/api/auth/session").status_code == 401
    assert stored(job_id)["result_enc"] is None


def test_the_reset_page_is_served_without_a_session_for_any_token(harness):
    assert harness.client.get("/reset/anything-at-all").status_code == 200
    assert harness.client.get("/reset").status_code == 404
    assert harness.client.get("/reset/a/b").status_code == 404


# ================================================== session revoke reference
@pytest.mark.parametrize("ref", ["%", "%25", "_", "____________", "a%", "abcdef12345%", "ABCDEF123456",
                                 "abcdef12345", "abcdef1234567", "zzzzzzzzzzzz", "abcdef12345 ", "0" * 63, "0" * 65])
def test_a_session_reference_that_is_not_one_revokes_nothing(harness, ref):
    """`sid` used to go into a LIKE unchecked: "%" ended every session the
    caller had. Only the 12 hex digits from the session list (or a whole
    stored key) are looked up now; anything else is a 400."""
    from balm.core import sessions

    u = harness.login("member")
    extra = [sessions.create(u.user["id"], idle_s=1800, abs_s=43200) for _ in range(2)]
    assert sessions.count_active(u.user["id"]) == 3
    r = u.post(f"/api/account/sessions/{ref}/revoke")
    assert r.status_code == 400, r.text
    assert sessions.count_active(u.user["id"]) == 3
    assert u.get("/api/auth/session").status_code == 200
    assert sessions.is_session_ref(ref) is False and sessions.revoke_by_ref(u.user["id"], ref) == 0
    assert all(sessions.get_valid(s["id"], idle_s=1800, abs_s=43200) for s in extra)


def test_the_reference_from_the_session_list_ends_that_session_and_only_that_one(harness):
    from balm.core import sessions

    u, stranger = harness.login("member"), harness.login("member")
    other = sessions.create(u.user["id"], idle_s=1800, abs_s=43200)
    listed = [s["id"].rstrip("…") for s in u.get("/api/account/sessions").json()["data"]["sessions"]]
    ref = sessions.hash_sid(other["id"])[:sessions.SID_SHOWN]
    assert ref in listed and all(sessions.is_session_ref(item) for item in listed)
    # somebody else's reference is a 404 for this caller, and nothing of theirs ends
    assert stranger.post(f"/api/account/sessions/{ref}/revoke").status_code == 404
    assert sessions.get_valid(other["id"], idle_s=1800, abs_s=43200) is not None
    r = u.post(f"/api/account/sessions/{ref}/revoke")
    assert r.status_code == 200 and r.json()["data"] == {"revoked": 1}
    assert sessions.get_valid(other["id"], idle_s=1800, abs_s=43200) is None
    assert u.get("/api/auth/session").status_code == 200, "the caller's own session stays"
    assert u.post(f"/api/account/sessions/{ref}/revoke").status_code == 404, "already ended"
    # the whole stored key works too
    third = sessions.create(u.user["id"], idle_s=1800, abs_s=43200)
    assert u.post(f"/api/account/sessions/{sessions.hash_sid(third['id'])}/revoke").status_code == 200


def test_no_session_query_matches_with_like():
    """Structural: a pattern match on the sessions table is how the wildcard got in."""
    from pathlib import Path

    for name in ("auth.py", "sessions.py", "admin.py", "security.py"):
        source = (Path(auth_mod.__file__).parent / name).read_text()
        for line in source.splitlines():
            assert not ("sessions" in line and " LIKE " in line.upper()), (name, line.strip())


# ===================================================== download file names
def test_a_plain_download_name_gives_the_header_it_always_gave():
    from balm.core.web import content_disposition, raw

    for name in ("record.pdf", "balm-export-u_0123456789abcdef.zip", "balm-timeline-20261110.csv", "a.b.c.txt",
                 "verify_pack.py", "Lab report 3.pdf"):
        assert content_disposition(name) == f'attachment; filename="{name}"'
        assert raw(b"x", "text/plain", download_name=name).headers["content-disposition"] == f'attachment; filename="{name}"'
    assert "content-disposition" not in raw(b"x", "text/plain").headers


HOSTILE = [
    'evil"; filename="run.exe',
    "line\r\nSet-Cookie: stolen=1",
    "semi;colon;name.txt",
    "back\\slash\\name.pdf",
    "../../../etc/passwd",
    "‮gpj.exe",                      # right-to-left override: shows as "exe.jpg"
    "null\x00byte.pdf",
    "%0d%0aInjected: 1.txt",
    "x" * 400 + ".pdf",
    "",
]
NON_LATIN = ["résumé 2026.pdf", "наблюдение.pdf", "検査結果.pdf", "تقرير.pdf", "report 😀.txt"]


@pytest.mark.parametrize("name", HOSTILE + NON_LATIN)
def test_a_hostile_or_non_latin_download_name_cannot_break_the_header(name):
    """Before: the name went between the quotes as it was, so a quote or a
    line break rewrote the header, and a name outside Latin-1 failed the
    whole response."""
    import re
    from urllib.parse import unquote

    from balm.core.web import content_disposition, raw

    response = raw(b"SYNTHETIC", "application/octet-stream", download_name=name or None)
    header = content_disposition(name)
    if name:
        assert response.headers["content-disposition"] == header
    header.encode("ascii")                                    # plain ASCII, always
    assert "\r" not in header and "\n" not in header and "\x00" not in header and "\\" not in header
    shape = re.fullmatch(r"attachment; filename=\"([A-Za-z0-9._ -]+)\"(?:; filename\*=UTF-8''([A-Za-z0-9._~%-]+))?", header)
    assert shape, header                                      # exactly these parameters and no other
    plain, encoded = shape.groups()
    assert plain and not plain.startswith(".") and len(plain) <= 170
    assert response.headers.getlist("content-disposition") == ([header] if name else [])
    assert [key for key in response.headers.keys() if key not in ("content-length", "content-type", "content-disposition")] == []
    if name in NON_LATIN:
        # the real name is offered to the browser, exactly
        assert encoded and unquote(encoded) == name
    if encoded:
        real = unquote(encoded)
        assert "/" not in real and "\\" not in real and len(real) <= 150
        assert not any(ord(ch) < 32 or ch in "‮‭‏" for ch in real)


def test_every_download_goes_through_the_one_header_builder():
    """Structural: raw() is the only place in core that writes this header."""
    from pathlib import Path

    core = Path(auth_mod.__file__).parent
    writers = [path.name for path in sorted(core.glob("*.py")) if 'filename="' in path.read_text()]
    assert writers == ["web.py"]
    source = (core / "web.py").read_text()
    assert source.count('filename="') == 1 and 'headers["Content-Disposition"] = content_disposition(download_name)' in source
