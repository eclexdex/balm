"""Runtime configuration. Endpoint- and model-agnostic by design (sovereignty:
runs against any OpenAI-compatible local stack). Defaults target the local inference host's LiteLLM."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Config:
    # OpenAI-compatible LLM endpoint. On the local inference host this is LiteLLM at :4000.
    base_url: str = _env("BALM_LLM_BASE_URL", "http://127.0.0.1:4000/v1")
    api_key: str = _env("BALM_LLM_API_KEY", _env("LITELLM_API_KEY", ""))
    timeout_s: float = float(_env("BALM_LLM_TIMEOUT", "180"))

    # Per-role model map.
    #   advocate/skeptic = primary reasoner (thinking model)
    #   verifier/redteam = should be a DISTINCT FAMILY (spec Class-C). Locally we only
    #   have a local model, so reasoning-model is a different SIZE, not family — a documented gap.
    #   Point these at an anthropic/openai alias to close it.
    # Non-thinking '-fast' alias for structured-JSON deliberation (thinking models
    # truncate before emitting content — see a local model).
    advocate_model: str = _env("BALM_ADVOCATE_MODEL", "chat-model")
    skeptic_model: str = _env("BALM_SKEPTIC_MODEL", "chat-model")
    verifier_model: str = _env("BALM_VERIFIER_MODEL", "reasoning-model")
    redteam_model: str = _env("BALM_REDTEAM_MODEL", "reasoning-model")

    # Evidence data layer (MyVariant.info aggregates ClinVar/gnomAD/dbNSFP).
    evidence_base: str = _env("BALM_MYVARIANT_URL", "https://myvariant.info/v1")
    assembly: str = _env("BALM_ASSEMBLY", "hg38")

    # Local GRCh38 reference FASTA for the ingest validator's REF-allele check
    # (S4-L5c). Empty string -> auto-discover staged references read-only
    # (discovery order lives in balm/ingest_validator.py).
    reference_fasta: str = _env("BALM_REFERENCE_FASTA", "")

    cache_dir: Path = ROOT / "cache"
    log_dir: Path = ROOT / "logs"

    # If 1, never touch the network — cache only (offline-first / Edge mode).
    offline: bool = _env("BALM_OFFLINE", "0") == "1"

    def __post_init__(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)


CONFIG = Config()
