"""Personal workspaces. No raw PHI in URLs, audit fields or plaintext columns.

The lane handler runs a local pure transformation. The server, not a client,
selects the member, eligible evidence, version and sealed section. Nothing in
these workspaces becomes a clinical fact or an implicit model input.
"""
from __future__ import annotations

from hashlib import sha256
from importlib import import_module
import json
import secrets

from balm.core import crypto, db
from balm.core.web import ApiError, BadRequest, NotFoundE
from . import corpus


NAMES = ('guard', 'reconcile', 'rewind', 'roundtable')
HANDLERS = {name: None for name in NAMES}
CAP = 3 * 1024 * 1024


def _encoded(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':'), sort_keys=True).encode()


def fingerprint(records):
    digest = sha256()
    for record in sorted(records, key=lambda x: x.ref):
        digest.update(_encoded([record.ref, record.title, record.date, record.kind, record.text, record.ai]))
    return digest.hexdigest()


def epoch(rc):
    return rc.db.execute("SELECT coalesce(max(id),0) FROM consent_events WHERE user_id=? "
                         "AND scope IN ('store','swarm','ai_processing')", (rc.user.id,)).fetchone()[0]


def stale():
    raise ApiError('workspace_changed', 409, 'Your records or permissions changed. Reopen the workspace to continue.')


def validate(rc, *, ai=False):
    rc.consent.require('store')
    rc.consent.require('swarm')
    if ai:
        rc.consent.require('ai_processing')
    with db.tx(rc.db):
        try:
            uid = rc.user.id
            crypto.require_active_user(uid, rc.db)
            cached = rc.ukey  # first authorised use may create the per-owner key
            key = crypto.keyring.existing(uid)
            aad = 'desk-active:' + uid
            key.open(cached.seal(b'check', aad), aad)
        except crypto.CryptoError:
            stale()


def _read(rc):
    uid = rc.user.id
    row = rc.db.execute('SELECT body_enc FROM ask_desk WHERE user_id=?', (uid,)).fetchone()
    return {} if row is None else rc.ukey.open_json(row[0], 'ask-desk:v1:' + uid)


def _rev(uid, name, allow, evidence, section):
    # An optimistic precondition is neither auth nor a public content hash.
    import hmac
    return hmac.new(crypto.secret('desk-revision'),
                    _encoded([uid, name, allow, evidence, section.get('version')]), 'sha256').hexdigest()


def workspace(rc):
    from .routes import record_source
    name = rc.path['feature']
    if name not in NAMES:
        raise NotFoundE()
    body = rc.json()
    op = body.get('op')
    if not isinstance(op, str) or not op or len(op) > 48:
        raise BadRequest('Choose a workspace action.')
    validate(rc)
    allow = epoch(rc)
    uid = rc.user.id
    # Load and transform outside the writer lock; serialize only the final
    # compare-and-swap. A change during the read cannot be silently accepted.
    cp = corpus.build(record_source(rc))
    evidence = fingerprint(cp.records)
    original = _read(rc).get(name, {})
    space = original.get('data', {})
    before = _encoded(space)
    expected = _rev(uid, name, allow, evidence, original)
    if op != 'view' and body.get('rev') != expected:
        stale()
    if op == 'clear_workspace':
        space = {}
        result = {'cleared': True}
    else:
        # 'guard' already names Ask's grounding filter, not the care workspace.
        module = 'guardian' if name == 'guard' else name
        handler = HANDLERS[name] or import_module('.' + module, __package__).handle
        # Only the authenticated outer revision is accepted from the browser.
        if name == 'rewind':
            body = dict(body, rev=space.get('rev'))
        result = handler(rc, body, cp.records, space)
    try:
        after = _encoded(space)
    except (ValueError, TypeError, UnicodeError) as exc:
        raise BadRequest('Invalid workspace values.') from exc
    if len(after) > CAP:
        raise BadRequest('This workspace is full. Export and remove older entries before saving.')
    changed = before != after
    if changed and op == 'view':
        raise RuntimeError('A workspace view attempted to save data')
    with db.tx(rc.db):
        validate(rc)
        doc = _read(rc)
        if _rev(uid, name, epoch(rc), evidence, doc.get(name, {})) != expected:
            stale()
        if fingerprint(corpus.build(record_source(rc)).records) != evidence:
            stale()
        if changed:
            doc[name] = {'data': space, 'version': secrets.token_hex(16)}
            sealed = rc.ukey.seal_json(doc, 'ask-desk:v1:' + uid)
            rc.db.execute('INSERT INTO ask_desk(user_id,body_enc) VALUES (?,?) ON CONFLICT(user_id) '
                          'DO UPDATE SET body_enc=excluded.body_enc', (uid, sealed))
        rc.audit('ask.workspace', meta={'workspace': name, 'changed': changed})
        return dict(result, rev=_rev(uid, name, allow, evidence, doc.get(name, {})),
                    scope=cp.searched(), source_limit=len(cp.records) >= corpus.MAX_RECORDS)


def visit_clip(rc):
    """Short local-only appointment dictation; never call a retention-capable route."""
    from balm.core import onboard_voice as voice
    body = rc.json()
    if (set(body) != {'participants_agree', 'retain_audio', 'audio_b64', 'sample_rate'} or
            body.get('participants_agree') is not True or body.get('retain_audio') is not False or
            type(body.get('sample_rate')) is not int):
        raise BadRequest('Everyone present must agree. Audio retention is not supported.')
    validate(rc, ai=True)
    allow = epoch(rc)
    config = voice.voice_config(rc.settings)
    if voice.local_problem(config.asr_base):
        raise ApiError('voice_unavailable', 503, 'Local transcription is unavailable. Type notes instead.')
    safe_config = voice.VoiceConfig(config.asr_base, '', False)
    if epoch(rc) != allow:
        stale()
    outcome, text, kept = voice._voice_clip(rc, safe_config, body)
    with db.tx(rc.db):
        validate(rc, ai=True)
        if epoch(rc) != allow or kept:
            stale()
        rc.audit('ask.visit_clip', meta={'understood': outcome == 'ok'})
    return {'outcome': 'ok' if outcome == 'ok' else 'unclear', 'text': text or '', 'kept': False}


def export_workspace(rc):
    # Explicitly not a clinical JSON export: other readers ingest JSON as evidence.
    data = {k: v['data'] for k, v in _read(rc).items() if v.get('data')}
    if not data:
        return None
    return ('BALM • personal workspaces. Notes and decisions, not verified findings.\n\n' +
            json.dumps(data, indent=2, ensure_ascii=False)).encode()