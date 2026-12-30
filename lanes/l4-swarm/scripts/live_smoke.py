"""Live smoke for S4-L4: stub FSM + the REAL read-only tools.
Run with the LANE venv: .venv/bin/python scripts/live_smoke.py
- P3: subprocess BALM core (BALM-copy .venv) on PUBLIC ClinVar rs113993960 (deterministic, --no-llm path)
- P4: POST http://127.0.0.1:8090/search (read-only)
Chain: logs/smoke.jsonl (rewritten each run)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from attending import (Attending, BalmCoreP3Worker, EzraChain, LitSearchP4Worker,
                       Phase, SwarmConfig)  # noqa: E402

LOG = Path(__file__).resolve().parent.parent / "logs" / "smoke.jsonl"
if LOG.exists():
    LOG.unlink()

att = Attending("s4l4-live-smoke",
                workers={Phase.P3_INTERPRET: BalmCoreP3Worker(),
                         Phase.P4_HYPOTHESIZE: LitSearchP4Worker()},
                cfg=SwarmConfig(max_wetlab_rounds=3), log_path=LOG)
r = att.run()
print(json.dumps({
    "status": r.status, "phase": r.phase, "rounds": r.rounds, "flags": r.flags,
    "emitted": r.emitted, "escalation_reason": r.escalation_reason,
    "core": r.artifacts.get("balm_core"),
    "lit": r.artifacts.get("lit_service"),
    "chain_ok": EzraChain.verify_chain(r.chain_path), "chain_head": r.chain_head,
    "n_chain_events": len(EzraChain.events(r.chain_path)),
}, indent=2, default=str))
