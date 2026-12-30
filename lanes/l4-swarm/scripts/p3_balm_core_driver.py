"""Runs UNDER BALM-copy's own .venv. Read-only w.r.t. the core; every core
write (Ezra case log + evidence cache) is redirected into THIS lane dir by
passing a custom Config (balm.attending.classify takes cfg: Config).
Usage: p3_balm_core_driver.py <variant_id> <lane_cache_dir> <lane_logs_dir>
"""
import json
import sys
from pathlib import Path

variant_id, cache_dir, log_dir = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
cache_dir.mkdir(parents=True, exist_ok=True)
log_dir.mkdir(parents=True, exist_ok=True)

from balm.config import Config          # noqa: E402
from balm.attending import classify     # noqa: E402

cfg = Config()
cfg.cache_dir = cache_dir               # lane-local writes only
cfg.log_dir = log_dir                   # lane-local Ezra writes only

res = classify(variant_id, use_llm=False, hub=False, cfg=cfg)
out = {
    "variant": variant_id,
    "arbiter": res.arbiter.decision.value if res.arbiter else None,
    "competence_ok": res.arbiter.competence_ok if res.arbiter else None,
    "reasons": list(res.arbiter.reasons) if res.arbiter else [],
    "classification": res.moderator.classification.value if res.moderator else None,
    "criteria": [c.code for c in res.moderator.applied] if res.moderator else [],
    "n_evidence": len(res.evidence),
    "emitted": res.emitted,
}
print(json.dumps(out))
