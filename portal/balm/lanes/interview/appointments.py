"""Private scheduled interviews. No ordinary Commons session, calendar title,
medical text or user identifier crosses the authenticated scheduling boundary.
Unconfirmed drafts are process-local. The owner ledger and approved changes
are transactional; a restart requires a fresh join, not a second Apply.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import secrets
import threading
import time

from balm.core import auth, crypto, db, sessions
from balm.core.security import cookie_name_for
from balm.core.web import ApiError, BadRequest, NotFoundE
from .commons_client import Client, identifier

MIGRATIONS = [
    (14, 'CREATE TABLE interview_conversation_link(user_id TEXT PRIMARY KEY, body_enc BLOB NOT NULL)'),
    (15, 'CREATE TABLE interview_conversation_receipts(user_id TEXT NOT NULL, slot TEXT NOT NULL, body_enc BLOB NOT NULL, PRIMARY KEY(user_id,slot))'),
    (16, 'CREATE TABLE interview_conversation_next(user_id TEXT PRIMARY KEY, body_enc BLOB NOT NULL)'),
]


def configure(settings):
    path = Path(settings.conversations_config)
    if not path.is_absolute() or path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o022:
        raise ValueError('a protected private calendar settings file is required')
    return Coordinator(Client(json.loads(path.read_bytes())))


def _session(rc):
    raw = rc.request.cookies.get(cookie_name_for(rc.settings), '')
    s = sessions.get_valid(raw, idle_s=rc.settings.session_idle_s,
                           abs_s=rc.settings.session_abs_s, touch=False)
    if not s or s['user_id'] != rc.user.id:
        raise NotFoundE()
    return sessions.hash_sid(raw)


def _epoch(rc):
    for scope in ('store', 'ai_processing'):
        rc.consent.require(scope)
    return rc.db.execute("SELECT COALESCE(MAX(id),0) FROM consent_events WHERE user_id=? AND scope IN ('store','ai_processing')", (rc.user.id,)).fetchone()[0]


def _aad(uid):
    return 'interview:link:v1:' + uid


def _link(rc):
    row = rc.db.execute('SELECT body_enc FROM interview_conversation_link WHERE user_id=?', (rc.user.id,)).fetchone()
    return rc.ukey.open_json(row[0], _aad(rc.user.id)) if row else None


def _slot(item):
    keys = {'slot', 'mode', 'start', 'end', 'zone', 'series', 'open', 'rev'}
    if (not isinstance(item, dict) or not keys <= item.keys() or not identifier(item['slot'])
            or item['mode'] not in ('welcome','checkin') or type(item['open']) is not bool
            or any(type(item[k]) is not int for k in ('rev','start','end'))
            or not isinstance(item['zone'],str) or not 0 < len(item['zone']) <= 64
            or (item['series'] is not None and not identifier(item['series']))
            or item['end'] - item['start'] != (1500 if item['mode']=='welcome' else 600)):
        raise ApiError('calendar_unavailable',503)
    return {k:item[k] for k in keys}


@dataclass
class Live:
    uid: str
    sid: str
    slot: str
    deadline: int
    room: object
    timer: threading.Timer | None = None


class Coordinator:
    def __init__(self, transport):
        self.peer = transport
        self.pending = {}
        self.calls = {}
        self.lock = threading.RLock()

    def binding(self, rc):
        row = _link(rc)
        if not row or row.get('issuer') != self.peer.identity or not identifier(row.get('binding')):
            raise NotFoundE()
        return row['binding']

    def status(self, rc):
        result = dict(enabled=True, linked=False, portal=self.peer.portal, slots=[])
        if not _link(rc):
            return result
        binding = self.binding(rc)
        try:
            slots = self.peer.exchange('list',binding=binding)['slots']
        except ApiError:
            return dict(result,linked=True,unavailable=True)
        if not isinstance(slots,list) or binding != self.binding(rc):
            raise ApiError('calendar_unavailable',503)
        _session(rc)
        return dict(result,linked=True,slots=[_slot(x) for x in slots])

    def pair(self,rc,body):
        uid, sid = rc.user.id, _session(rc)
        epoch = _epoch(rc)
        if _link(rc):
            raise ApiError('already_linked',409)
        with self.lock:
            now = time.monotonic()
            for k in [k for k,v in self.pending.items() if v[0] <= now]:
                self.pending.pop(k)
            if body == {'op':'pair_start'}:
                if len(self.pending) >= 256:
                    raise ApiError('busy',429)
                starter = secrets.token_hex(32)
                self.pending[uid] = (now+300,sid,epoch,starter)
                return {'starter':starter}
            if (set(body) != {'op','code','password','confirm'} or body['op']!='pair_finish'
                    or body['confirm'] is not True or not identifier(body['code'])
                    or not isinstance(body['password'],str) or not 1 <= len(body['password']) <= 1024):
                raise BadRequest()
            current = self.pending.get(uid)
            if not current or current[1:3]!=(sid,epoch):
                raise ApiError('pair_expired',409)
        with auth._recheck(rc) as attempt:
            row = auth.user_by_id(uid)
            if not auth.verify_password(row['password_hash'],body['password']):
                raise auth.ReauthFailed(auth.REAUTH_PASSWORD)
            auth._reauth_passed(uid,attempt)
        with self.lock:
            if self.pending.get(uid)!=current or current[0]<=time.monotonic():
                raise ApiError('pair_expired',409)
            self.pending.pop(uid)
        peer = self.peer.exchange('pair',starter=current[3],code=body['code'])
        if not identifier(peer.get('binding')):
            raise ApiError('calendar_unavailable',503)
        binding = peer['binding']
        try:
            with db.tx(rc.db):
                crypto.require_active_user(uid,rc.db)
                if _session(rc)!=sid or _epoch(rc)!=epoch or _link(rc):
                    raise ApiError('pair_expired',409)
                enc = rc.ukey.seal_json(dict(binding=binding,issuer=self.peer.identity),_aad(uid))
                rc.db.execute('INSERT INTO interview_conversation_link(user_id,body_enc) VALUES(?,?)',(uid,enc))
                rc.audit('interview.private_pair')
        except Exception:
            # A failed local write must not leave a usable half-pair.
            try:
                self.peer.exchange('unlink',binding=binding)
            except ApiError:
                pass  # recovery: revoke the orphan in signed-in Commons
            raise
        return {'linked':True}

    def expire(self, key, expected=None):
        with self.lock:
            live = self.calls.get(key)
            if live is None or (expected is not None and live.timer is not expected):
                return
            self.calls.pop(key)
            if live.timer:
                live.timer.cancel()
        with live.room.lock:
            live.room.wipe()

    def arm(self, key, live):
        with self.lock:
            if self.calls.get(key) is not live:
                raise ApiError('closed',409)
            if live.timer:
                live.timer.cancel()
            timer = threading.Timer(max(0,min(300,live.deadline-time.time())),lambda:self.expire(key,timer))
            timer.daemon = True
            live.timer = timer
            timer.start()

    def unlink(self, rc, body):
        if set(body)!={'op','confirm'} or body['confirm'] is not True:
            raise BadRequest()
        uid = rc.user.id
        link = _link(rc)
        if link and link['issuer']==self.peer.identity:
            try:
                self.peer.exchange('unlink',binding=link['binding'])
            except ApiError as exc:
                if exc.status not in (403,404,410):
                    raise
        with db.tx(rc.db):
            _session(rc)
            crypto.require_active_user(uid,rc.db)
            if _link(rc) != link:
                raise ApiError('changed',409)
            rc.db.execute('DELETE FROM interview_conversation_next WHERE user_id=?',(uid,))
            rc.db.execute('DELETE FROM interview_conversation_link WHERE user_id=?',(uid,))
            rc.audit('interview.private_unlink')
        with self.lock:
            self.pending.pop(uid,None)
            keys = [k for k,v in self.calls.items() if v.uid == uid]
        for key in keys:
            self.expire(key)
        return {'linked':False}

    def join(self, rc, body):
        from .conversation import Room
        if set(body)!={'op','code','agree'} or body['agree'] is not True or not identifier(body['code']):
            raise BadRequest()
        uid, sid, epoch = rc.user.id, _session(rc), _epoch(rc)
        binding = self.binding(rc)
        allow = self.peer.exchange('redeem',binding=binding,code=body['code'])
        info = _slot(allow)
        if (not info['open'] or not info['start']<=time.time()<info['end'] or not identifier(allow.get('lease'))):
            raise ApiError('closed',409)
        scope = dict(binding=binding,slot=info['slot'],rev=info['rev'],lease=allow['lease'])
        deadline, slot = info['end'],info['slot']
        def authorize(ctx, fence=False):
            if (ctx.user.id!=uid or sid!=_session(ctx) or epoch!=_epoch(ctx)
                    or self.binding(ctx)!=binding or time.time()>=deadline):
                raise ApiError('closed',409)
            result = self.peer.exchange('fence' if fence else 'check',**scope)
            if fence:
                until = result.get('until')
                if type(until) is not int or not time.time()+0.25<until<=min(deadline,time.time()+9):
                    raise ApiError('closed',409)
                return until
            if result.get('ok') is not True:
                raise ApiError('closed',409)
            return deadline
        room = Room(uid,sid,binding,slot,info['rev'],info['mode'],deadline,authorize)
        view = room.handle(rc,{'op':'join','agree':True})
        rc.audit('interview.private_join')
        key = secrets.token_hex(32)
        live = Live(uid,sid,slot,deadline,room)
        with self.lock:
            if len(self.calls)>=64:
                room.wipe()
                raise ApiError('busy',429)
            stale = [k for k,v in self.calls.items() if v.uid==uid]
            self.calls[key] = live
            self.arm(key,live)
        for old in stale:
            self.expire(old)
        return dict(view,call=key)

    def step(self, rc):
        body = rc.json()
        op = body.get('op')
        if not isinstance(op,str):
            raise BadRequest()
        if op in ('pair_start','pair_finish'):
            return self.pair(rc,body)
        if op=='unlink':
            return self.unlink(rc,body)
        if op=='join':
            return self.join(rc,body)
        if op=='receipt':
            if set(body)!={'op','slot'} or not identifier(body['slot']):
                raise BadRequest()
            from .conversation import receipt
            _epoch(rc)
            _session(rc)
            saved = receipt(rc,body['slot'])
            if saved is None:
                raise NotFoundE()
            return saved
        key = body.pop('call',None)
        if not identifier(key):
            raise NotFoundE()
        with self.lock:
            live = self.calls.get(key)
        if not live or live.uid!=rc.user.id or live.sid!=_session(rc):
            raise NotFoundE()
        if op=='stop':
            self.expire(key)
            return {'phase':'closed'}
        try:
            result = live.room.handle(rc,body)
            if live.room.phase=='closed':
                self.expire(key)
            else:
                self.arm(key,live)
            return result
        except ApiError as exc:
            # A busy/offline recognizer failed this clip, not the appointment.
            # Preserve the existing timer only. The next typed turn must pass
            # the full allow, owner, session, consent and revision checks again.
            asr_outage = op == 'hear' and exc.status == 503 and exc.code == 'ai_unavailable'
            if (live.room.phase == 'closed' or exc.status in (401, 403, 404, 410)
                    or (exc.status == 503 and not asr_outage)):
                self.expire(key)
            raise


def status(rc):
    if rc.query:
        raise BadRequest()
    c = getattr(rc.app.state,'appointments',None)
    return c.status(rc) if c else {'enabled':False}


def step(rc):
    c = getattr(rc.app.state,'appointments',None)
    if not c or rc.query:
        raise NotFoundE()
    return c.step(rc)
