"""balm.lanes.interview.conversation — the private review Room (CONTRACT §8/§10).

The production port of the approved offline pilot room: one scheduled private
conversation, one owner, one occurrence. Everything sensitive is either
in-memory (cleared by ``wipe()``) or sealed with the owner's own key at rest.

Trust model (no fake tenant, no test-environment check in production):

* **Owner + session.** ``sid_hash`` is ``sessions.hash_sid`` of the raw
  ``__Host-balm_s`` cookie; every request must carry that cookie, hash to it,
  resolve to a live session of ``uid`` and carry no query string (codes never
  ride a URL). Another member's request is a 404, never a 403.
* **Service + binding.** The parent-supplied ``authorize(rc, fence=False)``
  closure rechecks the Commons service side and the opaque binding on every
  request and returns a numeric UNIX expiry upper bound; it raises ApiError on
  denial. It is a remote recheck, so it is NEVER called inside a db.tx: the
  Room validates locally inside transactions and reserves the commit fence
  (``authorize(rc, fence=True)``) just before opening one.
* **Native consent + epoch.** ``store`` and ``ai_processing`` must be allowed;
  the consent-events epoch is pinned and a change mid-call wipes the room.
* **Deadlines.** ``deadline`` (epoch seconds UTC) and the authorize expiry are
  checked before work and, for commits, the fence deadline is checked as the
  last statement before COMMIT.
* **Audio.** The server caller holds no lock during speech: the slow
  synthesize/transcribe runs outside the room lock and outside any transaction,
  then session/consent/epoch and the captured (rev, media_version) are
  re-verified before the answer is returned.
* **Durable decisions.** Only approved (kept/edited) decisions are stored, in
  ``interview_conversation_receipts`` / ``interview_conversation_next`` (parent
  migrations; ``ensure_schema`` heals a missing table with the same DDL),
  sealed with the owner's UDK and an owner-bound AAD. No full draft, no
  transcript, no rejected text, no raw tickets.

Audit names: only the existing native atlas (``records.atlas_edit`` via
atlas.write) and tuning (``onboard.tuned``) events, plus the core's own
``onboard.asr`` from the voice clip path. No new names here.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time

from balm.core import crypto, db as db_mod, home, onboard_tune as tune, sessions
from balm.core.web import ApiError, BadRequest, NotFoundE
from balm.lanes.records import atlas

from . import conversation_flow as F

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_COOKIE = "__Host-balm_s"
_MODES = ("welcome", "checkin")
_TURN_WORDS_MAX = 400

# The two tables the parent registers (contract line 10). The child owns the
# SQL that consumes them; ensure_schema() creates the identical shape only
# when it is missing, so production registration stays the parent's.
_RECEIPTS_DDL = (
    "CREATE TABLE IF NOT EXISTS interview_conversation_receipts("
    " user_id TEXT NOT NULL, slot TEXT NOT NULL, body_enc BLOB NOT NULL,"
    " PRIMARY KEY(user_id, slot))")
_NEXT_DDL = (
    "CREATE TABLE IF NOT EXISTS interview_conversation_next("
    " user_id TEXT PRIMARY KEY, body_enc BLOB NOT NULL)")
_SCHEMA_LOCK = threading.Lock()

# Human labels for the approved-outcome readback (storage keeps the kind).
_LABEL = {'goal': 'Goal', 'change': 'Change', 'conditions': 'Health concern',
          'medications': 'Medication', 'history': 'Past event',
          'next': 'Next question', 'resolve': 'Closed follow-up',
          'unresolved': 'Unresolved', 'medicine': 'Medication',
          'visit': 'Visit', 'records': 'Records', 'meds': 'Medications',
          'style': 'Language', 'focus': 'First card'}


def _receipts_aad(uid: str, slot: str) -> str:
    return f"interview_conversation_receipts:v1:{uid}:{slot}"


def _next_aad(uid: str) -> str:
    return f"interview_conversation_next:v1:{uid}"


def _label(kind: str) -> str:
    return _LABEL.get(kind, kind)


def digest(obj) -> bytes:
    """Canonical digest of a stored atlas object (pilot rule)."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest().encode()


def ensure_schema(con=None) -> None:
    """Idempotent CREATE TABLE IF NOT EXISTS for the two conversation tables.

    Normally they were created by the parent's registered migrations at
    startup; this heals a DB opened without them (same DDL, same names).
    Must not run inside a transaction.
    """
    con = con or db_mod.get_db()
    with _SCHEMA_LOCK:
        con.execute(_RECEIPTS_DDL)
        con.execute(_NEXT_DDL)


def _hex64(value, what: str) -> str:
    if not isinstance(value, str) or not _HEX64.fullmatch(value):
        raise ValueError(f"{what} must be 64 lowercase hex")
    return value


def _voice_config(settings):
    """The local speech pair, or None for text-only.

    The app connects only to loopback adapters. The separate SOCII adapter
    uses a protected voice host processor; it never receives onboarding traffic.
    """
    from balm.core import onboard_voice as V
    cfg = V.voice_config(settings)
    if cfg.retain_allowed:
        raise ApiError('voice_unavailable', 503, 'audio_retention_must_be_disabled')
    if base := getattr(settings, 'interview_speech_base', ''):
        settings._check_voice_bases()
        cfg = V.VoiceConfig(base.rstrip('/'), base.rstrip('/'), False)
    if not cfg.asr_base and not cfg.tts_base:
        return None
    if V.local_problem(cfg.asr_base) or V.local_problem(cfg.tts_base):
        raise ApiError("voice_unavailable", 503, "local_speech_pair_required")
    return cfg


# --------------------------------------------------------------- durable store
def _seal_next(rc, ref: dict) -> None:
    rc.db.execute(
        "INSERT INTO interview_conversation_next(user_id, body_enc) VALUES(?,?)"
        " ON CONFLICT(user_id) DO UPDATE SET body_enc=excluded.body_enc",
        (rc.user.id, rc.ukey.seal_json(ref, _next_aad(rc.user.id))))


def _load_next(rc):
    """The owner's stored follow-up reference, or None (unreadable row: the
    reference carries no authority, so it is dropped, not trusted)."""
    row = rc.db.execute(
        "SELECT body_enc FROM interview_conversation_next WHERE user_id=?",
        (rc.user.id,)).fetchone()
    if row is None:
        return None
    try:
        return rc.ukey.open_json(row["body_enc"], _next_aad(rc.user.id))
    except (crypto.CryptoError, ValueError):
        rc.db.execute("DELETE FROM interview_conversation_next WHERE user_id=?",
                      (rc.user.id,))
        return None


def _load_receipt(rc, slot: str):
    row = rc.db.execute(
        "SELECT body_enc FROM interview_conversation_receipts"
        " WHERE user_id=? AND slot=?", (rc.user.id, slot)).fetchone()
    if row is None:
        return None
    return rc.ukey.open_json(row["body_enc"], _receipts_aad(rc.user.id, slot))


def _outcome(obj, notes):
    # The member's report has a single home. Never serve deleted or superseded
    # wording from a copy kept for idempotency or settings undo.
    note = notes.get(obj.get('note'))
    current = bool(note and digest(note).hex() == obj.get('note_hash'))
    items = json.loads(note['note'])['items'] if current else []
    items.extend(e for e in obj.get('entries', []) if e['kind'] in ('style', 'focus'))
    return {'phase': obj['phase'], 'note': obj['note'] if current else None,
            'settings_changed': bool(obj['settings_changed']),
            'entries': [{'label': _label(e['kind']), 'value': e['value']} for e in items]}


def receipt(rc, slot: str):
    """The minimal approved outcome for one slot — the durable, encrypted
    decision, owner only. Safe after a restart; None when nothing was
    approved for this slot. Never returns raw tickets, drafts or transcripts.
    """
    _hex64(slot, "slot")
    ensure_schema(rc.db)
    obj = _load_receipt(rc, slot)
    if obj is None:
        return None
    return _outcome(obj, atlas._load(rc)['notes'] if obj.get('note') else {})


def export_files(rc) -> dict:
    """Approved history as one JSON file: {relative path: bytes}.

    Only approved decisions — no keys, no raw tickets, no rejected data.
    """
    ensure_schema(rc.db)
    rows = rc.db.execute(
        "SELECT slot, body_enc FROM interview_conversation_receipts"
        " WHERE user_id=? ORDER BY rowid", (rc.user.id,)).fetchall()
    out = []
    notes = atlas._load(rc)['notes'] if rows else {}
    for r in rows:
        obj = rc.ukey.open_json(r["body_enc"], _receipts_aad(rc.user.id, r["slot"]))
        out.append({'slot': r['slot'], **_outcome(obj, notes)})
    active = None
    row = rc.db.execute('SELECT body_enc FROM interview_conversation_next WHERE user_id=?',
                        (rc.user.id,)).fetchone()
    if row is not None:
        ref = rc.ukey.open_json(row[0], _next_aad(rc.user.id))
        note = notes.get(ref.get('note'))
        epoch = rc.db.execute("SELECT COALESCE(MAX(id),0) FROM consent_events WHERE user_id=?"
                              " AND scope IN ('store','ai_processing')", (rc.user.id,)).fetchone()[0]
        if note and epoch == ref.get('epoch') and digest(note).hex() == ref.get('hash'):
            active = next(({'note': ref['note'], 'question': x['value']}
                           for x in json.loads(note['note'])['items'] if x['kind'] == 'next'), None)
    payload = json.dumps({'version': 1, 'conversations': out, 'open_followup': active},
                         ensure_ascii=False, indent=2)
    return {'interview-conversations.json': payload.encode("utf-8")}


# ------------------------------------------------------------------------- Room
class Room:
    """One scheduled private conversation. ``handle`` returns plain dicts;
    the parent route owns the HTTP envelope, the call id and the join code.
    """

    ops = frozenset({'join', 'look', 'stop', 'turn', 'preview', 'unpreview',
                     'apply', 'undo', 'readback', 'voice', 'hear', 'speak',
                     'receipt'})

    def __init__(self, uid, sid_hash, binding, slot, revision, mode, deadline,
                 authorize):
        if not isinstance(uid, str) or not uid:
            raise ValueError("uid")
        _hex64(sid_hash, "sid_hash")
        _hex64(binding, "binding")
        _hex64(slot, "slot")
        if type(revision) is not int or revision < 0:
            raise ValueError("revision")
        if mode not in _MODES:
            raise ValueError("mode")
        if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
            raise ValueError("deadline")
        if not callable(authorize):
            raise ValueError("authorize")
        self.uid = uid
        self.sid_hash = sid_hash
        self.binding = binding
        self.slot = slot
        self.rev = revision
        self.mode = mode
        self.deadline = float(deadline)
        self._authorize = authorize
        # volatile state — everything here leaves with wipe()
        self.phase = 'ready'
        self.items: list = []
        self.queue: list = []
        self.lock = threading.RLock()
        self.epoch = None
        self.prior = None
        self.preview = None
        self.receipt = None            # (ticket, result, snapshot_id, fingerprint)

        self.saved_hash = None
        self.clarified = False
        self.mic = False
        self.media_version = 0
        self.speech_scope = None

    # ------------------------------------------------------------ validation
    def _sid(self, rc) -> str:
        try:
            return rc.request.cookies.get(_COOKIE, '')
        except Exception:  # noqa: BLE001 — duck-typed contexts in tests
            return ''

    def _validate_local(self, rc) -> None:
        """Owner, native session, slot window, consent epoch and the open
        follow-up. Local reads only — never calls the authorize callback, so
        it is safe inside a db.tx (no transport inside a transaction)."""
        sid = self._sid(rc)
        if (rc.user is None or rc.user.id != self.uid or not sid
                or sessions.hash_sid(sid) != self.sid_hash or rc.query):
            raise NotFoundE()
        s = sessions.get_valid(sid, idle_s=rc.settings.session_idle_s,
                               abs_s=rc.settings.session_abs_s, touch=False)
        if not s or s['user_id'] != self.uid:
            self.wipe()
            raise ApiError('permission_changed', 409)
        if time.time() >= self.deadline:
            if self.phase != 'ready':
                self.wipe()
            raise ApiError('closed', 409)
        if not (rc.consent.allowed('store') and rc.consent.allowed('ai_processing')):
            self.wipe()
            raise ApiError('permission_changed', 409)
        event = rc.db.execute(
            "SELECT COALESCE(MAX(id),0) FROM consent_events"
            " WHERE user_id=? AND scope IN ('store','ai_processing')",
            (self.uid,)).fetchone()[0]
        if self.epoch not in (None, event):
            self.wipe()
            raise ApiError('permission_changed', 409)
        self.epoch = event
        if self.prior is not None and self.followup(rc) != self.prior:
            self.wipe()
            raise ApiError('changed', 409)

    def validate(self, rc) -> None:
        """Full check including the service-side recheck. Never inside a tx:
        ``authorize`` is a remote call."""
        self._validate_local(rc)
        try:
            expiry = self._authorize(rc)
            # Scheduling can block. Reconcile the original allow again after I/O.
            self._validate_local(rc)
        except ApiError as e:
            # a denial closes the room (fail-safe); a 5xx is retryable and
            # leaves the volatile state alone
            if e.status < 500 and self.phase != 'ready':
                self.wipe()
            raise
        if isinstance(expiry, bool) or not isinstance(expiry, (int, float)):
            raise ApiError('closed', 409)
        if time.time() >= float(expiry):
            if self.phase != 'ready':
                self.wipe()
            raise ApiError('expired', 409)

    def wipe(self) -> None:
        """Clear all sensitive in-memory material (pilot rule)."""
        self.mic = False
        self.media_version += 1
        self.phase = 'closed'
        self.rev += 1
        self.items.clear()
        self.queue.clear()
        self.preview = None
        self.prior = None
        self.receipt = None

        self.saved_hash = None
        self.clarified = False

    # ---------------------------------------------------------------- dispatch
    def handle(self, rc, body):
        """Plain-dict entry point. ``body`` includes ``op`` and excludes the
        call id and any external code/secret (the parent route strips them);
        unknown or stray keys die on the exact-key checks in each op."""
        if not isinstance(body, dict):
            raise BadRequest()
        op = body.get('op')
        if not isinstance(op, str) or op not in self.ops:
            raise BadRequest()
        b = {k: v for k, v in body.items() if k != 'op'}
        if op in ('hear', 'speak'):
            return self.audio(rc, op, b)
        with self.lock:
            self.validate(rc)
            return getattr(self, 'do_' + op)(rc, b)

    def view(self) -> dict:
        """Same keys/values as the pilot view."""
        q = self.queue[0]
        return dict(q=q, prompt=F.ASK[q], rev=self.rev, phase=self.phase,
                    **({'speech_scope': self.speech_scope} if self.speech_scope else {}),
                    prior=self.prior if q == 'follow' else None,
                    items=self.items if q == 'review' else [])

    # -------------------------------------------------------------------- ops
    def do_join(self, rc, b):
        if set(b) != {'agree'}:
            raise BadRequest()
        if self.phase != 'ready' or b['agree'] is not True:
            raise ApiError('not_ready', 409)
        ensure_schema(rc.db)
        if _load_receipt(rc, self.slot) is not None:
            raise ApiError('already_applied', 409)
        if self.mode == 'checkin':
            self.prior = self.followup(rc)
        self.queue = F.agenda(self.mode, self.prior)
        self.speech_scope = 'socii-v1' if getattr(rc.settings, 'interview_speech_base', '') else None
        self.phase = 'talk'
        return self.view()

    def do_look(self, rc, b):
        if b:
            raise BadRequest()
        if self.phase not in ('talk', 'review'):
            raise ApiError('closed', 409)
        return self.view()

    def do_stop(self, rc, b):
        if b:
            raise BadRequest()
        self.wipe()
        return {'phase': 'closed'}

    def do_turn(self, rc, b):
        if set(b) != {'words', 'rev'} or type(b['rev']) is not int:
            raise BadRequest()
        if self.phase != 'talk' or b['rev'] != self.rev:
            raise ApiError('stale', 409)
        s = b['words']
        if not isinstance(s, str) or not s.strip() or len(s) > _TURN_WORDS_MAX \
                or not s.isprintable():
            raise BadRequest()
        notice = F.emergency_notice(s)
        if notice:
            self.wipe()
            return {'phase': 'closed', 'notice': notice}
        self.mic = False
        self.media_version += 1
        q = self.queue.pop(0)
        self.rev += 1
        self.items.extend(F.propose(q, s, self.rev, db_mod.now_iso()))
        extra = F.branch(q, s)
        if extra != ['clarify'] or not self.clarified:
            self.queue[:0] = extra
            self.clarified |= extra == ['clarify']
        if self.queue[0] == 'review':
            self.phase = 'review'
        return self.view()

    def do_voice(self, rc, b):
        if self.speech_scope and b.get('allow') is True:
            if b.get('speech_scope') != self.speech_scope:
                raise ApiError('speech_disclosure_required', 409)
            b = {k:v for k,v in b.items() if k != 'speech_scope'}
        # contract line 8: {op:'voice', allow, rev} — the rev is the client's
        # current view revision; a stale one is refused, never applied.
        if set(b) != {'allow', 'rev'} or type(b['allow']) is not bool \
                or type(b['rev']) is not int:
            raise BadRequest()
        if self.phase != 'talk':
            raise ApiError('closed', 409)
        if b['rev'] != self.rev:
            raise ApiError('stale', 409)
        self.mic = b['allow']
        self.media_version += 1
        return {'enabled': self.mic}

    # ------------------------------------------------------- preview / apply
    def snapshot(self, rc):
        st = tune._state(rc.db, rc.user.id, rc.ukey)
        offered = home.get_offered(rc.app)
        return (tune.state_hash(st), atlas._load(rc)['rev'], tuple(offered)), st

    def _plan(self, rows, st, stamp):
        layout = list(st['layout'] or stamp[2])
        prefs = st['prefs'] or {}
        before = {'cards': layout, 'tone': prefs.get('tone')}
        after = {'cards': list(layout), 'tone': before['tone']}
        for p in rows:
            if p['kind'] == 'style':
                after['tone'] = p['value']
            if p['kind'] == 'focus':
                k = p['value']
                if k not in stamp[2]:
                    raise ApiError('unavailable', 409)
                after['cards'] = [k] + [x for x in layout if x != k]
                if len(after['cards']) > home.MAX_LAYOUT:
                    raise ApiError('full', 409)
        return before, after

    def do_preview(self, rc, b):
        if self.phase != 'review':
            raise ApiError('closed', 409)
        self.preview = None
        if set(b) != {'choices'}:
            raise BadRequest()
        try:
            rows = F.choose(self.items, b['choices'])
        except ValueError:
            raise BadRequest() from None
        if not rows:
            raise BadRequest('Choose at least one item or leave without saving.')
        tune.ensure_schema(rc.db)
        stamp, st = self.snapshot(rc)
        before, after = self._plan(rows, st, stamp)
        ticket = secrets.token_hex(16)
        self.preview = (ticket, stamp, rows, before, after)
        return dict(ticket=ticket, before=before, after=after,
                    keep=[{'kind': p['kind'], 'value': p['value']} for p in rows])

    def do_unpreview(self, rc, b):
        if set(b) != {'ticket'} or self.phase != 'review':
            raise BadRequest()
        if self.preview and self.preview[0] == b['ticket']:
            self.preview = None
        return {'phase': 'review'}

    def report(self, rc, rows, rev, ticket):
        """The approved self-report note (existing native atlas write)."""
        from balm.core.web import RequestContext
        lines = [dict(kind=p['kind'], value=p['value'], turn=p['id'], time=p['when'],
                      speaker='member', corrected=p['edited'])
                 for p in rows if p['kind'] not in ('style', 'focus')]
        if not lines:
            return None
        payload = json.dumps({'version': 1, 'source': 'Member report, not verified',
                              'ref': hashlib.sha256(ticket.encode()).hexdigest()[:16],
                              'items': lines}, ensure_ascii=False, indent=2)
        if len(payload) > 8000:
            raise BadRequest('Reduce selection; nothing saved.')
        patch = dict(title='Conversation · self-report', note=payload, category='Notes',
                     tags=['conversation'], review=True)
        r = RequestContext(rc.request, settings=rc.settings, app=rc.app, user=rc.user,
                           body=json.dumps(dict(op='new', rev=rev, patch=patch)).encode())
        return atlas.write(r)['id']

    def settings_delta(self, rc, st, before, after):
        if before == after:
            return None
        con, uid, key = rc.db, rc.user.id, rc.ukey
        prefs = dict(st['prefs'] or {})
        if after['cards'] != before['cards']:
            tune._set_layout(con, uid, after['cards'])
        if after['tone'] != before['tone']:
            prefs['tone'] = after['tone']
            tune._set_prefs(con, uid, key, tune._norm_prefs(prefs))
        sid = tune._push_snapshot(con, uid, key, dict(v=1, layout=st['layout'],
                                                      prefs=st['prefs'], ops=[]))
        focus = after['cards'][:1] if after['cards'] != before['cards'] else []
        rc.audit('onboard.tuned', meta={'profile_version': 1, 'focus_n': len(focus)})
        return sid

    def _persist_decision(self, rc, rows, note, saved_hash, settings_changed) -> None:
        """Store ONLY the approved decisions, in the caller's transaction."""
        kinds = {p['kind'] for p in rows}
        entries = [{'kind': p['kind'], 'value': p['value']} for p in rows
                   if p['kind'] in ('style', 'focus')]
        body = {'v': 2, 'phase': 'applied', 'note': note,
                'note_hash': saved_hash.hex() if saved_hash else None,
                'settings_changed': bool(settings_changed), 'entries': entries}
        rc.db.execute(
            "INSERT INTO interview_conversation_receipts(user_id, slot, body_enc)"
            " VALUES(?,?,?)",
            (self.uid, self.slot, rc.ukey.seal_json(body, _receipts_aad(self.uid, self.slot))))
        if 'resolve' in kinds:
            rc.db.execute("DELETE FROM interview_conversation_next WHERE user_id=?",
                          (self.uid,))
        if 'next' in kinds and note:
            _seal_next(rc, {'v': 1, 'note': note,
                            'hash': saved_hash.hex() if saved_hash else None,
                            'epoch': self.epoch})

    def do_apply(self, rc, b):
        # Only the reviewed snapshot can be applied. A lost reply is retryable,
        # but a separate call or another ticket cannot replace a decision.
        if set(b) != {'ticket', 'confirm'}:
            raise BadRequest()
        if b['confirm'] is not True or not isinstance(b['ticket'], str):
            raise ApiError('confirm', 409)
        if self.phase == 'applied' and self.receipt and b['ticket'] == self.receipt[0]:
            return self.receipt[1]
        if self.phase != 'review' or not self.preview or b['ticket'] != self.preview[0]:
            raise ApiError('stale', 409)
        ticket, stamp, rows, before, after = self.preview

        ensure_schema(rc.db)
        # reserve the exclusive commit window BEFORE opening the transaction
        # (the fence is a remote reservation: never inside a db.tx)
        fence_deadline = self._authorize(rc, fence=True)
        if isinstance(fence_deadline, bool) or not isinstance(fence_deadline, (int, float)):
            raise ApiError('closed', 409)
        with db_mod.tx(rc.db):
            # local re-validation inside the transaction (no transport here)
            self._validate_local(rc)
            crypto.require_active_user(rc.user.id, rc.db)
            if _load_receipt(rc, self.slot) is not None:
                raise ApiError('already_applied', 409)
            actual, st = self.snapshot(rc)
            if actual != stamp:
                self.preview = None
                raise ApiError('changed', 409)
            note = self.report(rc, rows, actual[1], ticket)
            sid = self.settings_delta(rc, st, before, after)
            self._validate_local(rc)
            fingerprint = self.snapshot(rc)[0][0]
            saved_hash = digest(atlas._load(rc)['notes'][note]) if note else None
            self._persist_decision(rc, rows, note, saved_hash, bool(sid))
            # the deadline is the last word before COMMIT
            if time.time() >= float(fence_deadline):
                raise ApiError('expired', 409)
        self.wipe()
        self.phase = 'applied'
        self.saved_hash = saved_hash
        result = {'phase': 'applied', 'note': note, 'settings_changed': bool(sid)}
        self.receipt = (ticket, result, sid, fingerprint)
        return result

    def do_undo(self, rc, b):
        if set(b) != {'confirm'} or b['confirm'] is not True \
                or self.phase != 'applied' or not self.receipt or not self.receipt[2]:
            raise ApiError('nothing_to_undo', 409)
        ensure_schema(rc.db)
        fence_deadline = self._authorize(rc, fence=True)
        if isinstance(fence_deadline, bool) or not isinstance(fence_deadline, (int, float)):
            raise ApiError('closed', 409)
        with db_mod.tx(rc.db):
            self._validate_local(rc)
            crypto.require_active_user(rc.user.id, rc.db)
            top = rc.db.execute(
                'SELECT id FROM onboard_tune_snapshots WHERE user_id=?'
                ' ORDER BY seq DESC LIMIT 1', (rc.user.id,)).fetchone()
            if not top or top[0] != self.receipt[2] or self.snapshot(rc)[0][0] != self.receipt[3]:
                raise ApiError('changed', 409)
            tune.undo_profile(rc.user.id, app=rc.app, ip=rc.ip)
            obj = _load_receipt(rc, self.slot)
            if not obj or obj.get('phase') != 'applied':
                raise ApiError('changed', 409)
            obj.update(phase='undone', settings_changed=False, entries=[])
            rc.db.execute('UPDATE interview_conversation_receipts SET body_enc=? WHERE user_id=? AND slot=?',
                          (rc.ukey.seal_json(obj, _receipts_aad(self.uid, self.slot)), self.uid, self.slot))
            self._validate_local(rc)
            if time.time() >= float(fence_deadline):
                raise ApiError('expired', 409)
        self.phase = 'undone'
        return {'phase': 'undone'}

    def do_readback(self, rc, b):
        if b or self.phase not in ('applied', 'undone') or not self.receipt:
            raise ApiError('closed', 409)
        st = tune._state(rc.db, rc.user.id, rc.ukey)
        note = self.receipt[1]['note']
        report = []
        if note:
            obj = atlas._load(rc)['notes'].get(note)
            if not obj or digest(obj) != self.saved_hash:
                raise ApiError('changed', 409)
            report = json.loads(obj['note'])['items']
        return dict(cards=st['layout'] or home.get_offered(rc.app),
                    tone=(st['prefs'] or {}).get('tone'), report=report)

    def do_receipt(self, rc, b):
        if set(b) != {'slot'}:
            raise BadRequest()
        try:
            _hex64(b['slot'], "slot")
        except ValueError:
            raise BadRequest() from None
        if b['slot'] != self.slot:
            raise BadRequest()
        out = receipt(rc, self.slot)
        return out if out is not None else {'phase': None, 'note': None,
                                            'settings_changed': False, 'entries': []}

    # ---------------------------------------------------------------- followup
    def followup(self, rc):
        """The durable follow-up question, if the saved note still exists
        unmodified under the same owner and allow. Never discover authority
        by note title: a saved and unmodified question with the original
        owner and allow must still exist."""
        ref = _load_next(rc)
        if not ref:
            return None
        obj = atlas._load(rc)['notes'].get(ref.get('note'))
        if (self.epoch != ref.get('epoch') or not obj
                or digest(obj).hex() != ref.get('hash')):
            rc.db.execute("DELETE FROM interview_conversation_next WHERE user_id=?",
                          (rc.user.id,))
            return None
        return next((x['value'] for x in json.loads(obj['note'])['items']
                     if x['kind'] == 'next'), None)

    # ------------------------------------------------------------------ audio
    def audio(self, rc, op, b):
        """hear/speak: no lock and no transaction during the slow speech work;
        session/consent/epoch and the captured revision are re-verified after."""
        from balm.core import onboard_voice as V
        with self.lock:
            self.validate(rc)
            if self.phase != 'talk' or not self.mic \
                    or type(b.get('rev')) is not int or b['rev'] != self.rev:
                raise ApiError('stale', 409)
            if set(b) != ({'rev'} if op == 'speak' else {'rev', 'audio_b64', 'sample_rate'}):
                raise BadRequest()
            captured = (self.rev, self.media_version)
            if bool(getattr(rc.settings, 'interview_speech_base', '')) != bool(self.speech_scope):
                raise ApiError('permission_changed', 409)
            question = F.ASK[self.queue[0]]
            cfg = _voice_config(rc.settings)
            if not cfg:
                return {'outcome': 'text_only'}
        if op == 'speak':
            t = V.synthesize(cfg, question)
            answer = {'outcome': t.outcome, 'audio_b64': t.audio_b64, 'mime': t.mime}
        else:
            if type(b['sample_rate']) is not int:
                raise BadRequest()
            outcome, text, kept = V._voice_clip(rc, cfg, {**b, 'retain_audio': False})
            if kept:
                raise ApiError('retention_violation', 503)
            answer = {'outcome': outcome, 'text': text or '', 'kept': False}
        with self.lock:
            self.validate(rc)
            if self.phase != 'talk' or not self.mic \
                    or captured != (self.rev, self.media_version):
                raise ApiError('stale', 409)
            if op == 'hear' and (notice := F.emergency_notice(answer['text'])):
                self.wipe()
                return {'phase': 'closed', 'notice': notice}
            return answer