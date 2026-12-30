"""Offline synthetic-only test wall and actual candidate import provenance."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import socket
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]

@pytest.fixture(autouse=True)
def offline(monkeypatch):
    original = socket.socket.connect
    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise AssertionError("SYNTHETIC report tests prohibit INET")
        return original(sock, address)
    def refuse(*args, **kwargs):
        raise AssertionError("SYNTHETIC report tests prohibit DNS")
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    yield
    proof = {}
    for name, module in tuple(sys.modules.items()):
        if name == "balm" or name.startswith("balm."):
            origin = getattr(module, "__file__", None)
            assert origin is not None, "actual module must have a file origin"
            path = Path(origin).resolve()
            assert path.is_relative_to(ROOT), "actual import outside private candidate"
            proof[name] = {"origin": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    output = os.environ.get("REPORTS_ORIGINS")
    if output:
        Path(output).write_text(json.dumps(proof, indent=2, sort_keys=True) + "\n")
