"""Lane registry (CORE owns). ENABLED lists the vertical lanes; missing lanes
are skipped (and logged), never fatal. A lane whose migrations violate the
<prefix>_ table rule is skipped with a loud log — it must not take the whole
platform down, but its absence is visible in stderr and admin health."""
from __future__ import annotations

import sys

ENABLED = [
    "account", "imaging", "labs", "genomics", "swarm", "ask", "timeline", "anchor", "meds",
    "library", "case", "visit", "interview", "records", "trials", "watch", "proof",
    "insights", "careteam", "advocacy", "helper",
]


def _migrations_ok(lane) -> bool:
    from balm.core import db as db_mod

    if not lane.migrations:
        return True
    try:
        db_mod.validate_migrations(lane.id, lane.migrations)
        return True
    except ValueError as e:
        print(
            f"balm.lanes: DROPPING lane {lane.id!r}: migration validation failed: {e}",
            file=sys.stderr,
        )
        return False


def load_lanes() -> list:
    from balm.core.lanes import Lane

    lanes: list[Lane] = []
    for lane_id in ENABLED:
        try:
            mod = __import__(f"balm.lanes.{lane_id}", fromlist=["LANE"])
            lane = mod.LANE
        except ImportError as e:
            print(f"balm.lanes: skipping missing lane {lane_id!r}: {e}",
                  file=sys.stderr)
            continue
        except AttributeError as e:
            print(f"balm.lanes: lane {lane_id!r} has no LANE: {e}", file=sys.stderr)
            continue
        if not _migrations_ok(lane):
            continue
        lanes.append(lane)
    return lanes
