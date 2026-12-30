#!/usr/bin/env python3
"""Boot the canonical ASGI entry in-process, never bind a socket or call AI."""
import os
from pathlib import Path
import sys

from starlette.testclient import TestClient


def main():
    # Running as a script does not place the release root on sys.path.
    current = Path(os.environ.get("DESTDIR", "") + os.environ.get("BALM_CURRENT", "/opt/balm/current"))
    root = current if (current / "balm/core/web.py").is_file() else Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root))
    os.environ["BALM_DATA_DIR"] = sys.argv[1]
    from deploy.asgi import app
    from balm.core import db
    from balm.lanes import ENABLED
    try:
        actual = {lane.id for lane in app.state.lanes}
        assert actual == set(ENABLED), "canonical release dropped configured lanes"
        with TestClient(app, base_url="https://balm.example.com") as client:
            session = client.get("/api/auth/session")
            assert session.status_code == 401 and session.json()["ok"] is False
            login = client.get("/login")
            assert login.status_code == 200
            for response in (session, login):
                for name in ("Content-Security-Policy", "Strict-Transport-Security", "X-Content-Type-Options", "Referrer-Policy", "Permissions-Policy"):
                    assert len(response.headers.get_list(name)) == 1
            assert session.headers["Cache-Control"] == "no-store"
    finally:
        db.close_all()
    print(f"canonical ASGI validated in-process lanes={len(actual)}")


if __name__ == "__main__":
    main()
