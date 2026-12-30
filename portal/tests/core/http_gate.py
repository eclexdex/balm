"""Synthetic HTTP fixture lifecycle with optional worker port/PID receipts."""
from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from http.server import ThreadingHTTPServer
from pathlib import Path


@contextmanager
def loopback_server(handler):
    server = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("BALM_CORE_TEST_PORT", "0"))), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    receipt = os.environ.get("BALM_CORE_TEST_SERVER_LOG", "")
    def record(event):
        if receipt:
            with Path(receipt).open("a") as stream:
                stream.write(json.dumps({"event": event, "pid": os.getpid(), "host": "127.0.0.1", "port": server.server_address[1]}) + "\n")
    try:
        thread.start()
        record("start")
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        record("stopped")
