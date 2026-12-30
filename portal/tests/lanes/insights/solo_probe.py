"""Fresh-process probe for the degraded (source-less) insights lane.

Run by test_insights_api.py in a subprocess: anyio's threadpool is
process-global, so an in-process second harness with a different schema
would read the FIRST harness's tables through recycled worker threads.
A subprocess makes the degraded path deterministic.
"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "..", "..")))

from balm.lanes.insights import LANE as INSIGHTS  # noqa: E402
from balm.testing import make_harness  # noqa: E402


def main() -> int:
    h = make_harness(lanes=[INSIGHTS])
    u = h.login("member")
    try:
        d = u.get("/api/insights/overview").json()["data"]
        assert d["sources_missing"] == ["labs", "meds", "records"], d
        assert all(v["available"] is False
                   for v in d["sources"].values()), d
        assert d["current_input_hash"] is None
        assert d["analytes"] == [] and d["open_flags"] == 0

        r = u.post("/api/insights/run", json={})
        assert r.status_code == 400, r.text

        co = u.get("/api/insights/cooccurrence").json()["data"]
        assert co["rows"] == [] and "labs" in co["sources_missing"]

        s = u.get("/api/insights/summary").json()["data"]
        assert s["sources_missing"] == ["labs", "meds", "records"]
        assert s["open_flags"] == 0

        tile = next(c for c in u.get("/api/home/cards")
                    .json()["data"]["cards"] if c["kind"] == "insights")
        labels = {row["label"]: row["value"] for row in tile["rows"]}
        assert labels["Open flags"] == "0"
        assert "labs" in labels.get("Sources", "")
        assert tile["error"] is None
        print("SOLO_OK")
        return 0
    except AssertionError as e:
        print("SOLO_BAD", e)
        return 1
    finally:
        h.close()


if __name__ == "__main__":
    sys.exit(main())
