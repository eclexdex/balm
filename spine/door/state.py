"""Lane-local durable registration saga and hashed, expiring door sessions."""
from __future__ import annotations
import hashlib
import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

class State:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / 'door.sqlite3'
        with self.db() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS subjects (
                subject_id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL,
                data TEXT NOT NULL, ready INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY, subject_id TEXT NOT NULL,
                expires REAL NOT NULL);
            ''')
        os.chmod(self.path, 0o600)

    def db(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        return db

    def reserve(self, fields):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT data, ready FROM subjects WHERE email=?', (fields['email'],)).fetchone()
            if row:
                obj = json.loads(row['data'])
                if row['ready'] or any(obj[k] != fields[k] for k in fields):
                    raise ValueError('This demo email is already registered. Use your open tab or a new SYN demo email.')
                return obj
            # ANKLE-GATE round 4: synthetic fixtures keep SYN-* ids; real-subject registrations
            # (the operator's own) get REAL-* ids. Both are door-local handles; the FHIR identity
            # is the Medplum Patient UUID either way (ERRATA-2 §2).
            prefix = 'REAL-' if fields.get('subject_mode', 'synthetic') == 'real' else 'SYN-'
            obj = dict(fields, subject_id=prefix + secrets.token_hex(12))
            db.execute('INSERT INTO subjects VALUES (?, ?, ?, 0)', (obj['subject_id'], obj['email'], json.dumps(obj)))
            return obj

    def save(self, subject, ready=False):
        with self.db() as db:
            db.execute('UPDATE subjects SET data=?, ready=? WHERE subject_id=?', (json.dumps(subject), int(ready), subject['subject_id']))

    def session(self, subject_id):
        token = secrets.token_urlsafe(32)
        with self.db() as db:
            db.execute('DELETE FROM sessions WHERE expires < ?', (time.time(),))
            db.execute('INSERT INTO sessions VALUES (?, ?, ?)', (self.hash(token), subject_id, time.time() + 86400))
        return token

    @staticmethod
    def hash(token):
        return hashlib.sha256(token.encode()).hexdigest()

    def subject(self, token):
        with self.db() as db:
            row = db.execute('''SELECT s.data FROM sessions t JOIN subjects s USING(subject_id)
                WHERE t.token_hash=? AND t.expires>? AND s.ready=1''', (self.hash(token), time.time())).fetchone()
        return json.loads(row['data']) if row else None

    def logout(self, token):
        with self.db() as db:
            db.execute('DELETE FROM sessions WHERE token_hash=?', (self.hash(token),))
