"""balm.core.config — Settings (CONTRACT §3).

Fail-closed in prod: refuse to start if the master key file is missing, not
0400/0600, or not 32 bytes; refuse if any AI/lit base is not in the allowlist;
refuse if public_origin is not https.
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


class ConfigError(Exception):
    """Raised when configuration is unusable; the process must not start."""


# Model alias pins (ERRATA E17). Text chat defaults to the first entry; the 512k
# alias stays accepted for chat so an existing production env file keeps starting.
CHAT_MODEL_PINS: tuple[str, ...] = ("chat-model", "chat-model-longctx")
VISION_MODEL_PIN = "chat-model-longctx"


def host_port_of(url: str) -> str:
    """Strict HTTP(S) destination, identical for startup and every egress hop.

    Do not let urlsplit's control stripping, userinfo or a different client's
    URL normalization create a second interpretation of the allowlist.
    """
    if not isinstance(url, str) or not url or "\\" in url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise ConfigError("invalid HTTP service URL")
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        port = parts.port
        if parts.netloc.endswith(":") or port == 0:
            raise ValueError("invalid explicit port")
        if (parts.scheme not in ("http", "https") or not host or "%" in parts.netloc
                or parts.username is not None or parts.password is not None or parts.fragment):
            raise ValueError("ambiguous destination")
    except ValueError:
        raise ConfigError("invalid HTTP service URL") from None
    if port is None:
        port = 443 if parts.scheme == "https" else 80
    return f"{host}:{port}"


def is_local_voice_base(base: str) -> bool:
    """Configured speech services are loopback-only, never arbitrary DNS names."""
    try:
        host_port_of(base)
        parts = urlsplit(base)
        if parts.query:
            return False
        host = parts.hostname or ""
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except (ConfigError, ValueError):
        return False


def is_loopback_base(base: str) -> bool:
    """The address is on this machine (localhost or a loopback IP)."""
    try:
        host_port_of(base)
        host = urlsplit(base).hostname or ""
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except (ConfigError, ValueError):
        return False


def transport_encrypted(url: str) -> bool:
    """What BALM sends to this address cannot be read on the network: it is
    https, or it never leaves this machine. An address that cannot be parsed
    is not encrypted (fail closed)."""
    try:
        host_port_of(url)
        return urlsplit(url).scheme == "https" or is_loopback_base(url)
    except ConfigError:
        return False


IMAGING_PICTURE_READS_MIN, IMAGING_PICTURE_READS_MAX = 1, 5

# Model-call limits, one pair for each role (chat, vision, reason). They restate
# limits that live on the gate's model deployments: a value above what the
# deployment allows only makes calls fail at the gate, so raise one here after
# the gate's own limit has been raised. Defaults: 32,768 output tokens and 600
# seconds, the ceiling of the text and vision deployments. The reasoning
# deployment has no output cap at the gate and 1,800-second timeouts, so the
# operator may set its pair higher (deploy/balm.env.example does).
AI_ROLES: tuple[str, ...] = ("chat", "vision", "reason")
AI_MAX_OUTPUT_TOKENS_DEFAULT = 32768
AI_CALL_TIMEOUT_S_DEFAULT = 600
AI_MAX_OUTPUT_TOKENS_MIN, AI_MAX_OUTPUT_TOKENS_MAX = 4000, 1_048_576
AI_CALL_TIMEOUT_S_MIN, AI_CALL_TIMEOUT_S_MAX = 30, 7200

# Swarm review (balm/lanes/swarm). The run cap counts every token the gate
# reports for one run, input and output. Parallel calls are per model backend
# and shared by every run in the process; 3 is the gate operator's ceiling for
# the shared machines, not a key limit, so it is the most a setting may ask for.
SWARM_RUN_TOKENS_DEFAULT = 16_000_000
SWARM_RUN_TOKENS_MIN, SWARM_RUN_TOKENS_MAX = 500_000, 1_000_000_000
SWARM_MAX_ROUNDS_DEFAULT = 3
SWARM_MAX_ROUNDS_MIN, SWARM_MAX_ROUNDS_MAX = 0, 6
SWARM_REFEREE_RUNS_DEFAULT = 3
SWARM_REFEREE_RUNS_MIN, SWARM_REFEREE_RUNS_MAX = 1, 5
SWARM_PARALLEL_DEFAULT = 3
SWARM_PARALLEL_MIN, SWARM_PARALLEL_MAX = 1, 3
# The pairwise comparison of the table's explanations: how many rows at most
# are compared (each pair twice). 0 or 1 switches the comparison off.
SWARM_TOURNAMENT_ROWS_DEFAULT = 6
SWARM_TOURNAMENT_ROWS_MIN, SWARM_TOURNAMENT_ROWS_MAX = 0, 6


def _env_int(value: str, name: str) -> int:
    try:
        return int(value.strip())
    except ValueError:
        raise ConfigError(f"{name} must be a whole number") from None


def _env_bool(value: str, name: str) -> bool:
    value = value.strip().lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be a boolean")


@dataclass(frozen=True)
class Settings:
    env: str = "prod"  # "prod" | "dev" | "test"
    data_dir: str = "/var/lib/balm"
    master_key_file: str = "/etc/balm/master.key"
    bind_host: str = "127.0.0.1"
    bind_port: int = 8700
    public_origin: str = "https://balm.example.com"
    ai_base: str = ""
    ai_chat_model: str = CHAT_MODEL_PINS[0]
    ai_vision_model: str = VISION_MODEL_PIN
    ai_key_file: str = ""
    lit_base: str = ""
    asr_base: str = ""
    tts_base: str = ""
    onboard_retain_audio: bool = False
    conversations_config: str = ''  # operator-provisioned private CA + peer path; empty is off
    interview_speech_base: str = ''  # optional, interview-only SOCII adapter
    # Empty by default: XFF is ignored even for a loopback socket peer. Only
    # an explicitly configured IP/network may supply an appended client chain.
    forwarded_allow_ips: tuple[str, ...] = ()
    ai_allowlist: tuple = ()  # tuple of "host:port"
    # Review finding H2: record text must not cross a network unencrypted. On:
    # BALM refuses to start with, and refuses to call, a model, literature,
    # web-lookup or anchor address that is not https, unless the address is on
    # this machine (loopback). Off (the default until the gateway has TLS): an
    # http address is used, and said as a warning by the admin health check,
    # the health probe and the operator self-check (transport_warnings).
    require_https_egress: bool = False
    anchor_mode: str = "prepare"  # "prepare" | "testnet" | "mainnet"
    # ERRATA E9 (ANCHOR request): broadcast-time endpoints; both must pass the
    # egress allowlist whenever anchor_mode != "prepare" (see _check_anchor_egress).
    anchor_arc_url: str = ""
    anchor_woc_base: str = ""
    upload_max_mb: int = 512
    session_idle_s: int = 1800
    session_abs_s: int = 43200
    # Imaging AI draft (ERRATA E19): how many independent reads of the pictures
    # one draft is built from. One read varies from run to run; the draft shows
    # what at least two reads agree on. 1 to 5; each read is about two minutes.
    imaging_picture_reads: int = 3
    # Model-call limits per role: the most output one call may ask for and how
    # long it may take (see AI_ROLES above for what they depend on).
    ai_chat_max_output_tokens: int = AI_MAX_OUTPUT_TOKENS_DEFAULT
    ai_chat_timeout_s: int = AI_CALL_TIMEOUT_S_DEFAULT
    ai_vision_max_output_tokens: int = AI_MAX_OUTPUT_TOKENS_DEFAULT
    ai_vision_timeout_s: int = AI_CALL_TIMEOUT_S_DEFAULT
    ai_reason_max_output_tokens: int = AI_MAX_OUTPUT_TOKENS_DEFAULT
    ai_reason_timeout_s: int = AI_CALL_TIMEOUT_S_DEFAULT
    # Swarm review: the token cap of one run, the most deliberation rounds the
    # planner may ask for, how many independent final write-ups are compared,
    # and how many calls may be in flight at once on each model backend.
    swarm_run_tokens: int = SWARM_RUN_TOKENS_DEFAULT
    swarm_max_rounds: int = SWARM_MAX_ROUNDS_DEFAULT
    swarm_referee_runs: int = SWARM_REFEREE_RUNS_DEFAULT
    swarm_parallel_chat: int = SWARM_PARALLEL_DEFAULT
    swarm_parallel_reason: int = SWARM_PARALLEL_DEFAULT
    swarm_tournament_rows: int = SWARM_TOURNAMENT_ROWS_DEFAULT
    # Web lookup (balm.core.weblookup): the operator's own search gateway, used
    # by the Medications interaction check to reach public drug-information
    # sources with medicine names only. It has its OWN allowlist: reaching the
    # gateway is a separate decision from the AI/literature egress, so an entry
    # in ai_allowlist never opens it. Empty base = the feature is off.
    weblookup_base: str = ""
    weblookup_token_file: str = ""
    weblookup_allowlist: tuple = ()  # tuple of "host:port"

    # ---------------------------------------------------------------- checks
    def _check_master_key(self) -> None:
        p = Path(self.master_key_file)
        if not p.is_file():
            raise ConfigError(f"master key file missing: {self.master_key_file}")
        mode = p.stat().st_mode & 0o777
        if mode not in (0o400, 0o600):
            raise ConfigError(
                f"master key file must be mode 0400 or 0600, got {oct(mode)}"
            )
        size = p.stat().st_size
        if size != 32:
            raise ConfigError(f"master key must be exactly 32 bytes, got {size}")

    def _check_ai_bases(self) -> None:
        if self.ai_chat_model not in CHAT_MODEL_PINS:
            raise ConfigError("AI chat model must be one of the approved pins: " + ", ".join(CHAT_MODEL_PINS))
        if self.ai_vision_model != VISION_MODEL_PIN:
            raise ConfigError(f"AI vision model must use the dedicated {VISION_MODEL_PIN} pin")
        allow = {h.lower() for h in self.ai_allowlist}
        for name, base in (("ai_base", self.ai_base), ("lit_base", self.lit_base)):
            if not base:
                continue
            host_port_of(base)
            if urlsplit(base).query:
                raise ConfigError(f"{name} must not contain a query")
            if host_port_of(base) not in allow:
                raise ConfigError(
                    f"{name}={base!r} host:port {host_port_of(base)!r} not in ai_allowlist"
                )

    def _check_weblookup(self) -> None:
        """The web-lookup gateway must be named in its own allowlist. The AI
        allowlist is deliberately not consulted."""
        if not self.weblookup_base:
            return
        destination = host_port_of(self.weblookup_base)
        if urlsplit(self.weblookup_base).query:
            raise ConfigError("weblookup_base must not contain a query")
        if destination not in {h.lower() for h in self.weblookup_allowlist}:
            raise ConfigError(
                f"weblookup_base={self.weblookup_base!r} host:port {destination!r} not in"
                " weblookup_allowlist"
            )

    # -------------------------------------------------- transport (H2)
    def egress_bases(self) -> tuple:
        """(what it is, env name, address) of every service BALM sends
        anything to on another machine. Speech is loopback-only by its own
        rule and is not listed; the anchor counts only when it broadcasts."""
        bases = [("model gateway", "BALM_AI_BASE", self.ai_base),
                 ("literature service", "BALM_LIT_BASE", self.lit_base),
                 ("web lookup gateway", "BALM_WEBLOOKUP_BASE", self.weblookup_base)]
        if self.anchor_mode != "prepare":
            bases += [("anchor broadcast service", "BALM_ANCHOR_ARC_URL", self.anchor_arc_url),
                      ("anchor lookup service", "BALM_ANCHOR_WOC_BASE", self.anchor_woc_base)]
        return tuple((label, name, base) for label, name, base in bases if base)

    def transport_warnings(self) -> list:
        """One plain sentence for each address that is reached unencrypted;
        empty when nothing is. Operator-facing: it names the setting and the
        host, never a key or anything a person stored."""
        out = []
        for label, name, base in self.egress_bases():
            if transport_encrypted(base):
                continue
            try:
                where = host_port_of(base)
            except ConfigError:
                where = "an address that cannot be read"
            out.append(
                f"The {label} ({name}) is reached over plain http at {where}: what BALM sends"
                " there is not encrypted on the network. Put TLS or a private tunnel in front"
                " of it, then set BALM_REQUIRE_HTTPS_EGRESS=1.")
        return out

    def _check_transport(self) -> None:
        if type(self.require_https_egress) is not bool:
            raise ConfigError("require_https_egress must be a boolean")
        if not self.require_https_egress:
            return
        for label, name, base in self.egress_bases():
            if not transport_encrypted(base):
                raise ConfigError(
                    f"{name} must be https (or a loopback address) while"
                    " BALM_REQUIRE_HTTPS_EGRESS is on")

    def _check_imaging_reads(self) -> None:
        n = self.imaging_picture_reads
        if type(n) is not int or not IMAGING_PICTURE_READS_MIN <= n <= IMAGING_PICTURE_READS_MAX:
            raise ConfigError(
                f"imaging_picture_reads must be a whole number from {IMAGING_PICTURE_READS_MIN} to "
                f"{IMAGING_PICTURE_READS_MAX}, got {n!r}")

    def _check_whole(self, name: str, low: int, high: int) -> None:
        n = getattr(self, name)
        if type(n) is not int or not low <= n <= high:
            raise ConfigError(f"{name} must be a whole number from {low} to {high}, got {n!r}")

    def _check_ai_limits(self) -> None:
        for role in AI_ROLES:
            self._check_whole(f"ai_{role}_max_output_tokens", AI_MAX_OUTPUT_TOKENS_MIN, AI_MAX_OUTPUT_TOKENS_MAX)
            self._check_whole(f"ai_{role}_timeout_s", AI_CALL_TIMEOUT_S_MIN, AI_CALL_TIMEOUT_S_MAX)

    def _check_swarm(self) -> None:
        self._check_whole("swarm_run_tokens", SWARM_RUN_TOKENS_MIN, SWARM_RUN_TOKENS_MAX)
        self._check_whole("swarm_max_rounds", SWARM_MAX_ROUNDS_MIN, SWARM_MAX_ROUNDS_MAX)
        self._check_whole("swarm_referee_runs", SWARM_REFEREE_RUNS_MIN, SWARM_REFEREE_RUNS_MAX)
        self._check_whole("swarm_parallel_chat", SWARM_PARALLEL_MIN, SWARM_PARALLEL_MAX)
        self._check_whole("swarm_parallel_reason", SWARM_PARALLEL_MIN, SWARM_PARALLEL_MAX)
        self._check_whole("swarm_tournament_rows", SWARM_TOURNAMENT_ROWS_MIN, SWARM_TOURNAMENT_ROWS_MAX)

    def _check_origin(self) -> None:
        if not self.public_origin.startswith("https://"):
            raise ConfigError(f"public_origin must be https in prod, got {self.public_origin!r}")

    def _check_voice_bases(self) -> None:
        allow = {h.lower() for h in self.ai_allowlist}
        for name, base in (("asr_base", self.asr_base), ("tts_base", self.tts_base),
                           ("interview_speech_base", self.interview_speech_base)):
            if base and (not is_local_voice_base(base) or host_port_of(base) not in allow):
                raise ConfigError(f"{name} must be a loopback HTTP(S) service in ai_allowlist")
        if type(self.onboard_retain_audio) is not bool:
            raise ConfigError("onboard_retain_audio must be a boolean")
        if self.interview_speech_base:
            if not self.conversations_config or self.onboard_retain_audio:
                raise ConfigError('private interview speech requires scheduling and retention off')
            target = urlsplit(self.interview_speech_base)
            if target.hostname != '127.0.0.1' or not target.port or target.port < 1024:
                raise ConfigError('interview speech requires IPv4 loopback and an explicit high port')
            if any(other and is_loopback_base(other) and host_port_of(other).rsplit(':', 1)[-1] == str(target.port)
                   for other in (self.asr_base, self.tts_base, self.ai_base, self.lit_base, self.weblookup_base)):
                raise ConfigError('interview speech requires a dedicated loopback port')

    def _check_proxy_trust(self) -> None:
        for peer in self.forwarded_allow_ips:
            try:
                network = ipaddress.ip_network(peer, strict=False)
                if network.prefixlen == 0:
                    raise ValueError("unbounded proxy trust")
            except ValueError:
                raise ConfigError("forwarded_allow_ips must contain explicit IPs/CIDRs, not wildcards or hostnames") from None

    def _check_anchor_egress(self) -> None:
        """ERRATA E9 (ANCHOR request): when the anchor actually broadcasts
        (anchor_mode != prepare) any configured anchor endpoint must be in
        the egress allowlist — the anchor never bypasses the choke point."""
        if self.anchor_mode == "prepare":
            return
        allow = {h.lower() for h in self.ai_allowlist}
        for name, base in (
            ("anchor_arc_url", self.anchor_arc_url),
            ("anchor_woc_base", self.anchor_woc_base),
        ):
            if not base:
                continue
            if host_port_of(base) not in allow:
                raise ConfigError(
                    f"{name}={base!r} host:port {host_port_of(base)!r} not in"
                    f" ai_allowlist (anchor_mode={self.anchor_mode!r})"
                )

    def validate_for_start(self) -> None:
        """Full fail-closed validation (run in prod; safe to run anywhere)."""
        if self.env not in ("prod", "dev", "test"):
            raise ConfigError(f"env must be prod|dev|test, got {self.env!r}")
        if self.env == "prod":
            self._check_master_key()
            self._check_ai_bases()
            self._check_origin()
        else:
            # dev/test still refuse an unusable allowlist mismatch when bases set
            self._check_ai_bases()
        self._check_anchor_egress()
        self._check_voice_bases()
        self._check_proxy_trust()
        self._check_weblookup()
        self._check_transport()
        self._check_imaging_reads()
        self._check_ai_limits()
        self._check_swarm()

    # ------------------------------------------------------------------ env
    @classmethod
    def from_env(cls, env: str | None = None) -> "Settings":
        g = os.environ.get
        v = {name: g(name, default) for name, default in ENV_DEFAULTS}
        if env is not None:
            v["BALM_ENV"] = env
        allowlist = tuple(
            h.strip().lower() for h in v["BALM_AI_ALLOWLIST"].split(",") if h.strip()
        )
        s = cls(
            env=v["BALM_ENV"].strip().lower(),
            data_dir=v["BALM_DATA_DIR"],
            master_key_file=v["BALM_MASTER_KEY_FILE"],
            bind_host=v["BALM_BIND_HOST"],
            bind_port=int(v["BALM_BIND_PORT"]),
            public_origin=v["BALM_PUBLIC_ORIGIN"].rstrip("/"),
            ai_base=v["BALM_AI_BASE"],
            ai_chat_model=v["BALM_AI_CHAT_MODEL"],
            ai_vision_model=v["BALM_AI_VISION_MODEL"],
            ai_key_file=v["BALM_AI_KEY_FILE"],
            lit_base=v["BALM_LIT_BASE"],
            asr_base=v["BALM_ASR_BASE"],
            tts_base=v["BALM_TTS_BASE"],
            conversations_config=v["BALM_CONVERSATIONS_CONFIG"],
            interview_speech_base=v["BALM_INTERVIEW_SPEECH_BASE"].rstrip('/'),
            onboard_retain_audio=_env_bool(v["BALM_ONBOARD_RETAIN_AUDIO"], "BALM_ONBOARD_RETAIN_AUDIO"),
            forwarded_allow_ips=tuple(p.strip() for p in v["BALM_FORWARDED_ALLOW_IPS"].split(",") if p.strip()),
            ai_allowlist=allowlist,
            require_https_egress=_env_bool(v["BALM_REQUIRE_HTTPS_EGRESS"], "BALM_REQUIRE_HTTPS_EGRESS"),
            anchor_mode=v["BALM_ANCHOR_MODE"],
            anchor_arc_url=v["BALM_ANCHOR_ARC_URL"],
            anchor_woc_base=v["BALM_ANCHOR_WOC_BASE"],
            upload_max_mb=int(v["BALM_UPLOAD_MAX_MB"]),
            session_idle_s=int(v["BALM_SESSION_IDLE_S"]),
            session_abs_s=int(v["BALM_SESSION_ABS_S"]),
            imaging_picture_reads=_env_int(v["BALM_IMAGING_PICTURE_READS"], "BALM_IMAGING_PICTURE_READS"),
            **{field: _env_int(v[name], name) for name, field in _WHOLE_NUMBER_ENV},
            weblookup_base=v["BALM_WEBLOOKUP_BASE"].strip(),
            weblookup_token_file=v["BALM_WEBLOOKUP_TOKEN_FILE"].strip(),
            weblookup_allowlist=tuple(
                h.strip().lower() for h in v["BALM_WEBLOOKUP_ALLOWLIST"].split(",") if h.strip()),
        )
        s.validate_for_start()
        return s


# Whole-number settings read straight from the environment: env name -> field.
_WHOLE_NUMBER_ENV: tuple[tuple[str, str], ...] = (
    ("BALM_AI_CHAT_MAX_OUTPUT_TOKENS", "ai_chat_max_output_tokens"),
    ("BALM_AI_CHAT_TIMEOUT_S", "ai_chat_timeout_s"),
    ("BALM_AI_VISION_MAX_OUTPUT_TOKENS", "ai_vision_max_output_tokens"),
    ("BALM_AI_VISION_TIMEOUT_S", "ai_vision_timeout_s"),
    ("BALM_AI_REASON_MAX_OUTPUT_TOKENS", "ai_reason_max_output_tokens"),
    ("BALM_AI_REASON_TIMEOUT_S", "ai_reason_timeout_s"),
    ("BALM_SWARM_RUN_TOKENS", "swarm_run_tokens"),
    ("BALM_SWARM_MAX_ROUNDS", "swarm_max_rounds"),
    ("BALM_SWARM_REFEREE_RUNS", "swarm_referee_runs"),
    ("BALM_SWARM_PARALLEL_CHAT", "swarm_parallel_chat"),
    ("BALM_SWARM_PARALLEL_REASON", "swarm_parallel_reason"),
    ("BALM_SWARM_TOURNAMENT_ROWS", "swarm_tournament_rows"),
)


# Every env var Settings.from_env() reads, with its default (ERRATA E9:
# `python -m balm.core.cli print-env` prints exactly this table, one
# NAME=<default> per line; key files appear as paths, never secrets).
# from_env() reads THROUGH this table so the two can never drift.
ENV_DEFAULTS: tuple[tuple[str, str], ...] = (
    ("BALM_ENV", "prod"),
    ("BALM_DATA_DIR", "/var/lib/balm"),
    ("BALM_MASTER_KEY_FILE", "/etc/balm/master.key"),
    ("BALM_BIND_HOST", "127.0.0.1"),
    ("BALM_BIND_PORT", "8700"),
    ("BALM_PUBLIC_ORIGIN", "https://balm.example.com"),
    ("BALM_AI_BASE", ""),
    ("BALM_AI_CHAT_MODEL", CHAT_MODEL_PINS[0]),
    ("BALM_AI_VISION_MODEL", VISION_MODEL_PIN),
    ("BALM_AI_KEY_FILE", ""),
    ("BALM_LIT_BASE", ""),
    ("BALM_ASR_BASE", ""),
    ("BALM_TTS_BASE", ""),
    ("BALM_CONVERSATIONS_CONFIG", ""),
    ("BALM_INTERVIEW_SPEECH_BASE", ""),
    ("BALM_ONBOARD_RETAIN_AUDIO", "0"),
    ("BALM_FORWARDED_ALLOW_IPS", ""),
    ("BALM_AI_ALLOWLIST", ""),
    ("BALM_REQUIRE_HTTPS_EGRESS", "0"),
    ("BALM_ANCHOR_MODE", "prepare"),
    ("BALM_ANCHOR_ARC_URL", ""),
    ("BALM_ANCHOR_WOC_BASE", ""),
    ("BALM_UPLOAD_MAX_MB", "512"),
    ("BALM_SESSION_IDLE_S", "1800"),
    ("BALM_SESSION_ABS_S", "43200"),
    ("BALM_IMAGING_PICTURE_READS", "3"),
    ("BALM_AI_CHAT_MAX_OUTPUT_TOKENS", str(AI_MAX_OUTPUT_TOKENS_DEFAULT)),
    ("BALM_AI_CHAT_TIMEOUT_S", str(AI_CALL_TIMEOUT_S_DEFAULT)),
    ("BALM_AI_VISION_MAX_OUTPUT_TOKENS", str(AI_MAX_OUTPUT_TOKENS_DEFAULT)),
    ("BALM_AI_VISION_TIMEOUT_S", str(AI_CALL_TIMEOUT_S_DEFAULT)),
    ("BALM_AI_REASON_MAX_OUTPUT_TOKENS", str(AI_MAX_OUTPUT_TOKENS_DEFAULT)),
    ("BALM_AI_REASON_TIMEOUT_S", str(AI_CALL_TIMEOUT_S_DEFAULT)),
    ("BALM_SWARM_RUN_TOKENS", str(SWARM_RUN_TOKENS_DEFAULT)),
    ("BALM_SWARM_MAX_ROUNDS", str(SWARM_MAX_ROUNDS_DEFAULT)),
    ("BALM_SWARM_REFEREE_RUNS", str(SWARM_REFEREE_RUNS_DEFAULT)),
    ("BALM_SWARM_PARALLEL_CHAT", str(SWARM_PARALLEL_DEFAULT)),
    ("BALM_SWARM_PARALLEL_REASON", str(SWARM_PARALLEL_DEFAULT)),
    ("BALM_SWARM_TOURNAMENT_ROWS", str(SWARM_TOURNAMENT_ROWS_DEFAULT)),
    ("BALM_WEBLOOKUP_BASE", ""),
    ("BALM_WEBLOOKUP_TOKEN_FILE", ""),
    ("BALM_WEBLOOKUP_ALLOWLIST", ""),
)
