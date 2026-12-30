"""An explicit comparison is its own owner-held run; viewing never calls this route."""
from __future__ import annotations

import hashlib
from balm.core import consent, db, jobs
from balm.core.crypto import require_active_user
from balm.core.web import ApiError, BadRequest, NotFoundE, ok
from . import store
from . import run as engine

SCOPES = ('store', 'ai_processing', 'swarm')
ROLES = {'standard': None, 'chat_panel': 'chat', 'reason_panel': 'reason'}


def revision(uid):
    return db.get_db().execute(
        "SELECT COALESCE(MAX(id),0) FROM consent_events WHERE user_id=? "
        "AND scope IN ('store','ai_processing','swarm','literature')", (uid,)).fetchone()[0]


def parent_for(uid, key):
    try:
        parent = store.get(uid, key)
    except store.RunNotFound:
        raise NotFoundE('review not found') from None
    if parent['status'] not in ('held','released'):
        raise ApiError('run_state', 409, 'Choose a completed review that has not been discarded.')
    return parent


def digest(records, blocks):
    if not records or blocks.title_only or blocks.exists or blocks.cut or any(not blocks.get(r.id) for r in records):
        raise engine.SwarmRunError('records_gone')
    return hashlib.sha256('\n'.join(blocks[r.id] for r in records).encode('utf-8')).hexdigest()


def inspect_packet(uid, parent, tz, omit):
    # Re-read through the ordinary owner-scoped content hooks, never the last assistant answer.
    runner = engine.SwarmRunner(ai=None, lit=None, content=engine._content_source(uid, quiet=True), tz=tz)
    rows = parent.get('records') or []
    ids = [str(r['id']) for r in rows]
    if not 1 <= len(ids) <= 20 or len(set(ids)) != len(ids) or parent['n_records'] != len(ids):
        raise engine.SwarmRunError('records_gone')
    if not parent.get('question') or any((parent.get('content') or {}).get(f) for f in ('title_only','exists_only','cut')):
        raise engine.SwarmRunError('records_gone')
    records = runner._collect(uid, ids)
    if [r.as_dict() for r in records] != rows:
        raise engine.SwarmRunError('records_gone')
    blocks = runner._content_blocks(records)
    original = digest(records, blocks)
    if not any(s.get('records') == len(ids) and s.get('sha256') == original
               for s in (parent.get('reading') or {}).get('subsets', [])):
        raise engine.SwarmRunError('records_gone')
    chosen = [r for r in records if r.id != omit]
    return chosen, digest(chosen, blocks)


def create_variant(rc):
    from ..routes import engines_serving
    uid, key = rc.user.id, rc.path['id']
    for scope in SCOPES:
        rc.consent.require(scope)
    version = revision(uid)
    parent = parent_for(uid, key)
    body = rc.json()
    if not isinstance(body, dict) or body.get('confirm') is not True:
        raise BadRequest('Explicit confirmation is required.')
    profile = body.get('profile')
    if not isinstance(profile, str) or profile not in ROLES:
        raise BadRequest('Choose an available routing profile.')
    omit = body.get('exclude_id')
    if profile == 'standard':
        if set(body) != {'profile','confirm','exclude_id'} or not isinstance(omit, str) or not omit:
            raise BadRequest('Select exactly one record to leave out.')
        if len(parent['records']) < 2 or omit not in {str(r['id']) for r in parent['records']}:
            raise BadRequest('Select a record in this review and retain at least one.')
    elif set(body) != {'profile','confirm'}:
        raise BadRequest('Change routing or remove one record, not both.')
    previous = (parent.get('variant') or {}).get('routing','standard')
    routing = previous if omit else profile
    if routing not in ROLES:
        raise BadRequest('The earlier routing is no longer available.')
    try:
        selected, fingerprint = inspect_packet(uid, parent, rc.tz, omit)
    except engine.SwarmRunError:
        raise ApiError('source_changed', 409, 'The original selection cannot be matched in full. Start a fresh review.') from None
    ids = [r.id for r in selected]
    meta = dict(parent_id=key, profile=profile, exclude_id=omit, routing=routing)
    # The job submission, encrypted link, audit entry and child are one SQLite transaction.
    # The same recent request can be retried after a response loss, without billing twice.
    with db.tx(rc.db) as con:
        require_active_user(uid, con)
        parent_for(uid, key)
        for scope in SCOPES:
            rc.consent.require(scope)
        if revision(uid) != version:
            raise ApiError('consent_changed', 409, 'Permissions changed. Confirm again.')
        recent = con.execute("SELECT id FROM swarm_runs WHERE user_id=? AND status IN ('running','held','released') "
                             "AND (status='running' OR julianday(created)>=julianday('now','-60 seconds')) "
                             "ORDER BY created DESC LIMIT 24", (uid,)).fetchall()
        for row in recent:
            old = store.get(uid, row['id'])
            if old.get('variant') == meta:
                return ok({'run_id':old['id'], 'job_id':old['job_id'], 'status':old['status'], 'reused':True})
        rid = store.new_run(uid, question=parent['question'], records=[r.as_dict() for r in selected], job_id=None)
        initial = store.get(uid, rid)
        seed = {k:initial[k] for k in ('question','records','roster','claims','groups','dropped','lit_hits','synthesis')}
        store.update_payload(uid, rid, dict(seed, variant=meta))
        job = jobs.submit('swarm.run', uid, {'run_id':rid,'question':parent['question'],'record_ids':ids,
                          'engines':engines_serving(rc.settings),'tz':rc.tz,'variant':meta,
                          'expected_digest':fingerprint,'allow_version':version})
        con.execute('UPDATE swarm_runs SET job_id=? WHERE id=? AND user_id=?', (job,rid,uid))
        rc.audit('swarm.variant', target_type='swarm_run', target_id=rid,
                 meta={'records':len(ids),'profile':profile,'excluded':bool(omit)})
        rc.timeline.emit(uid, card='swarm', kind='run', occurred_at=db.now_iso(),
                         title='Separate comparison review',ref_type='swarm_run',ref_id=rid)
    return ok({'run_id':rid,'job_id':job,'status':'running'},status=201)


def check_context(uid, payload):
    if revision(uid) != payload['allow_version'] or not all(consent.is_allowed(uid,s) for s in SCOPES):
        raise engine.SwarmRunError('consent_revoked')
    row = db.get_db().execute('SELECT status FROM swarm_runs WHERE id=? AND user_id=?',
                              (payload['variant']['parent_id'],uid)).fetchone()
    if not row or row['status'] not in ('held','released'):
        raise engine.SwarmRunError('records_gone')


def verify_current(uid, payload):
    check_context(uid, payload)
    meta = payload['variant']
    parent = store.get(uid,meta['parent_id'])
    chosen, value = inspect_packet(uid,parent,payload.get('tz'),meta.get('exclude_id'))
    if (value != payload['expected_digest'] or [r.id for r in chosen] != payload['record_ids']
            or parent['question'] != payload['question']):
        raise engine.SwarmRunError('records_gone')
    return [r.as_dict() for r in chosen]
