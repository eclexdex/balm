"""Runtime settings (env-driven). Secrets are read from env by NAME only and never logged.

Production defaults target the-runtime-host paths from CONTRACT-SPINE.md. Tests override via env
(RUNTIME_HOME, RUNTIME_INBOX, RUNTIME_REPLIES_DIR, *_UDS) so they never touch the real
human-gate inbox/replies or bind any TCP port other than the frozen 18911.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

LANE = Path(__file__).resolve().parent.parent

CONTRACT_INBOX = "~/balm-suite/HUMAN-GATE-INBOX.jsonl"
CONTRACT_REPLIES = "~/balm-suite/HUMAN-GATE-REPLIES"


def _b(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    lane: Path = LANE
    home: Path = LANE                      # state root: cases/ chain/ runs/ audit/
    inbox_path: Path = Path(CONTRACT_INBOX).expanduser()
    replies_dir: Path = Path(CONTRACT_REPLIES).expanduser()
    consent_url: str = "http://127.0.0.1:18910"
    consent_uds: str | None = None
    lit_url: str = "http://127.0.0.1:8090"
    lit_uds: str | None = None
    gate_base_url: str = "http://127.0.0.1:4000/v1"
    # ANKLE-GATE round 4: real-subject covenant allowlist + optional aux model endpoints.
    # None = not configured (nothing to assert). See runtime/covenant.py for semantics.
    local_allowlist: list = None              # filled by from_env (cfg.json / env / DEFAULT_ALLOWLIST)
    vision_base_url: str | None = None
    embedding_base_url: str | None = None
    rerank_base_url: str | None = None
    balm_root: Path = Path("~/BALM").expanduser()
    balm_enabled: bool = True              # public variants -> real BALM core subprocess
    balm_llm_default: bool = True          # live deliberation through the gate (per-case override in bundle)
    balm_timeout_s: int = 900
    strace_audit: bool = True              # audit every file-mutating syscall of the BALM subprocess
    require_syn: bool = True               # rail 1: refuse any patient_ref that is not SYN-*
    poll_s: float = 2.0
    daemon: bool = True
    test_hooks: bool = False               # honours bundle.test_delay_s (tests only)
    max_steps: int = 64
    lit_k: int = 5
    lit_timeout_s: float = 60.0
    consent_timeout_s: float = 10.0
    cfg_path: Path = field(default_factory=lambda: LANE / "cfg.json")

    @property
    def cases_dir(self) -> Path:
        return self.home / "cases"

    @property
    def chain_path(self) -> Path:
        return self.home / "chain" / "chain.jsonl"

    @property
    def runs_dir(self) -> Path:
        return self.home / "runs"

    @property
    def audit_dir(self) -> Path:
        return self.home / "audit"

    @property
    def balm_python(self) -> Path:
        return self.balm_root / ".venv" / "bin" / "python"

    @property
    def is_contract_paths(self) -> bool:
        return (str(self.inbox_path) == CONTRACT_INBOX and str(self.replies_dir) == CONTRACT_REPLIES)

    def ensure_dirs(self) -> None:
        for d in (self.cases_dir, self.chain_path.parent, self.runs_dir, self.audit_dir,
                  self.home / "run", self.home / "logs"):
            d.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        s = cls()
        s.home = Path(e("RUNTIME_HOME", str(LANE))).expanduser()
        s.inbox_path = Path(e("RUNTIME_INBOX", CONTRACT_INBOX)).expanduser()
        s.replies_dir = Path(e("RUNTIME_REPLIES_DIR", CONTRACT_REPLIES)).expanduser()
        s.consent_url = e("RUNTIME_CONSENT_URL", s.consent_url).rstrip("/")
        s.consent_uds = e("RUNTIME_CONSENT_UDS") or None
        s.lit_url = e("RUNTIME_LIT_URL", s.lit_url).rstrip("/")
        s.lit_uds = e("RUNTIME_LIT_UDS") or None
        s.gate_base_url = e("RUNTIME_GATE_BASE_URL", s.gate_base_url).rstrip("/")
        # ANKLE-GATE: allowlist = RUNTIME_LOCAL_ALLOWLIST (comma-separated, replaces) else
        # cfg.json "local_allowlist" else runtime.covenant.DEFAULT_ALLOWLIST. Loaded here so the
        # engine, the API and every worker see one frozen list per process start.
        from .covenant import DEFAULT_ALLOWLIST
        env_allow = e("RUNTIME_LOCAL_ALLOWLIST", "")
        if env_allow.strip():
            s.local_allowlist = [h for h in (x.strip() for x in env_allow.split(",")) if h]
        else:
            s.local_allowlist = list(DEFAULT_ALLOWLIST)
            try:
                raw = json.loads(Path(e("RUNTIME_CFG", str(LANE / "cfg.json"))).expanduser().read_text("utf-8"))
                if isinstance(raw.get("local_allowlist"), list) and raw["local_allowlist"]:
                    s.local_allowlist = [str(h).strip() for h in raw["local_allowlist"] if str(h).strip()]
            except (OSError, ValueError):
                pass
        s.vision_base_url = e("RUNTIME_VISION_BASE_URL") or None
        s.embedding_base_url = e("RUNTIME_EMBEDDING_BASE_URL") or None
        s.rerank_base_url = e("RUNTIME_RERANK_BASE_URL") or None
        s.balm_root = Path(e("RUNTIME_BALM_ROOT", str(s.balm_root))).expanduser()
        s.balm_enabled = _b("RUNTIME_BALM_ENABLED", "1")
        s.balm_llm_default = _b("RUNTIME_BALM_LLM", "1")
        s.balm_timeout_s = int(e("RUNTIME_BALM_TIMEOUT_S", str(s.balm_timeout_s)))
        s.strace_audit = _b("RUNTIME_STRACE_AUDIT", "1")
        s.require_syn = _b("RUNTIME_REQUIRE_SYN", "1")
        s.poll_s = float(e("RUNTIME_POLL_S", str(s.poll_s)))
        s.daemon = _b("RUNTIME_DAEMON", "1")
        s.test_hooks = _b("RUNTIME_TEST_HOOKS", "0")
        s.lit_k = int(e("RUNTIME_LIT_K", str(s.lit_k)))
        s.lit_timeout_s = float(e("RUNTIME_LIT_TIMEOUT_S", str(s.lit_timeout_s)))
        s.cfg_path = Path(e("RUNTIME_CFG", str(LANE / "cfg.json"))).expanduser()
        return s
