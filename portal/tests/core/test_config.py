"""Settings + fail-closed prod validation (§3)."""
from __future__ import annotations

import os
import secrets

import pytest

from balm.core.config import ConfigError, Settings, host_port_of


def _make(tmp_path, *, perms=0o400, size=32, **kw):
    key = tmp_path / "master.key"
    if key.exists():
        key.unlink()
    key.write_bytes(secrets.token_bytes(size) if size else b"")
    os.chmod(key, perms)
    base = dict(
        env="prod", data_dir=str(tmp_path / "data"),
        master_key_file=str(key), public_origin="https://balm.example.com",
        ai_base="https://ai-gate.internal:8443",
        lit_base="https://lit.internal:8443",
        ai_allowlist=("ai-gate.internal:8443", "lit.internal:8443"),
    )
    base.update(kw)
    return Settings(**base)


def test_prod_ok(tmp_path):
    _make(tmp_path).validate_for_start()  # no raise


def test_prod_missing_key(tmp_path):
    s = _make(tmp_path)
    os.unlink(tmp_path / "master.key")
    with pytest.raises(ConfigError, match="missing"):
        s.validate_for_start()


def test_prod_bad_perms(tmp_path):
    s = _make(tmp_path, perms=0o644)
    with pytest.raises(ConfigError, match="0400 or 0600"):
        s.validate_for_start()


def test_prod_bad_key_size(tmp_path):
    s = _make(tmp_path, size=16)
    with pytest.raises(ConfigError, match="32 bytes"):
        s.validate_for_start()


def test_prod_ai_base_not_allowlisted(tmp_path):
    s = _make(tmp_path, ai_base="https://evil.example:9999")
    with pytest.raises(ConfigError, match="ai_base"):
        s.validate_for_start()


def test_prod_lit_base_not_allowlisted(tmp_path):
    s = _make(tmp_path, lit_base="https://sneaky.example:8443")
    with pytest.raises(ConfigError, match="lit_base"):
        s.validate_for_start()


def test_prod_origin_not_https(tmp_path):
    s = _make(tmp_path, public_origin="http://balm.example.com")
    with pytest.raises(ConfigError, match="https"):
        s.validate_for_start()


def test_dev_allows_http_origin_but_keeps_allowlist(tmp_path):
    s = _make(tmp_path, env="dev", public_origin="http://127.0.0.1:18801")
    s.validate_for_start()  # dev: relaxed origin
    s2 = _make(tmp_path, env="dev", ai_base="https://nope.example:1")
    with pytest.raises(ConfigError):
        s2.validate_for_start()  # allowlist still enforced


def test_from_env(monkeypatch, tmp_path):
    monkeypatch.setenv("BALM_ENV", "dev")
    monkeypatch.setenv("BALM_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BALM_PUBLIC_ORIGIN", "http://127.0.0.1:18801/")
    monkeypatch.setenv("BALM_AI_ALLOWLIST", "Gate.Internal:8443, lit.test:8443")
    monkeypatch.setenv("BALM_SESSION_IDLE_S", "900")
    s = Settings.from_env()
    assert s.env == "dev"
    assert s.data_dir == str(tmp_path)
    assert s.public_origin == "http://127.0.0.1:18801"
    assert s.ai_allowlist == ("gate.internal:8443", "lit.test:8443")
    assert s.session_idle_s == 900
    assert s.bind_port == 8700
    assert s.upload_max_mb == 512


def test_from_env_bad_env(monkeypatch):
    monkeypatch.setenv("BALM_ENV", "staging")
    with pytest.raises(ConfigError):
        Settings.from_env()


def test_host_port_defaults():
    assert host_port_of("https://gate.internal/x") == "gate.internal:443"
    assert host_port_of("http://gate.internal") == "gate.internal:80"
    assert host_port_of("http://gate.internal:9000/v1") == "gate.internal:9000"
    assert host_port_of("https://GATE.internal:8443") == "gate.internal:8443"
