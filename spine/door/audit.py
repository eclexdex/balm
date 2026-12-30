"""Adapted from l4-swarm/attending/chain.py (read-only vendor reference).

Ezra canonical json.dumps(sort_keys=True, default=str) hashing is preserved.
Frozen spine contract changes GENESIS to 64 zeros. Locking, fsync, validation
and tail re-read added so separate request threads cannot fork this lane log.
"""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

GENESIS = '0' * 64

def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')

def digest(record):
    return hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()

def verify_lines(lines):
    prev, count = GENESIS, 0
    for line in lines:
        if not line.strip():
            raise ValueError('Blank audit entry')
        rec = json.loads(line)
        if set(rec) != {'case_id', 'ts', 'event', 'payload', 'prev', 'hash'}:
            raise ValueError('Invalid audit shape')
        claimed = rec.pop('hash')
        if rec['prev'] != prev or digest(rec) != claimed or not isinstance(rec['payload'], dict):
            raise ValueError('Invalid audit chain')
        prev, count = claimed, count + 1
    return prev, count

class Chain:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, subject_id, event, payload):
        with self.path.open('a+', encoding='utf-8') as f:
            os.chmod(self.path, 0o600)
            fcntl.flock(f, fcntl.LOCK_EX)
            f.seek(0)
            prev, _ = verify_lines(f)
            rec = {'case_id': subject_id, 'ts': now(), 'event': event, 'payload': payload, 'prev': prev}
            rec['hash'] = digest(rec)
            f.seek(0, os.SEEK_END)
            f.write(json.dumps(rec, sort_keys=True) + '\n')
            f.flush()
            os.fsync(f.fileno())
            return rec

    def verify(self):
        if not self.path.exists():
            return GENESIS, 0
        with self.path.open(encoding='utf-8') as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            return verify_lines(f)
