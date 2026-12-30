"""Full semantic coverage: no 8-passage blind spot, resumable batches,
evidence jumps and read-only cortex search. Synthetic fixtures only."""
from __future__ import annotations
import hashlib
import time
import pytest
from balm.core import ai, consent, db, web
from balm.lanes.records import semantic

BASE = '/api/records/atlas'
SEM = BASE + '/semantic'
DOC_PATH = '/api/records/documents'
WORDS = ('alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike '
         'november oscar papa quebec romeo sierra tango uniform victor whiskey xray yankee zulu').split()
NEEDLE = 'needleword'
NEEDLE_SLOT = int(hashlib.sha256(NEEDLE.encode()).hexdigest(), 16) % 3072
ROWS = 140  # ~27,600 characters of stored text


def slot(word):
    return int(hashlib.sha256(word.encode()).hexdigest(), 16) % 3072


def long_text():
    rows = []
    for r in range(ROWS):
        body = ' '.join(WORDS[(r + j) % len(WORDS)] for j in range(len(WORDS)))
        rows.append(body + ' row%d' % r)
    text = ' '.join(rows)
    pad = 27500 - len(text)
    assert pad > 0
    text += ' ' + ' '.join('pad%d' % i for i in range(max(1, pad // 7)))
    text += ' ' + NEEDLE + ' ' + ' '.join('end%d' % i for i in range(20))
    return ' '.join(text.split())


def build_case():
    """Deterministic long text whose needle sits only in chunk 21 (passage 22)."""
    text = long_text()
    pos = text.find(NEEDLE)
    assert 21 * 1300 <= pos < 22 * 1300, (pos, len(text))
    # no other token may collide into the needle slot (fixture self-guard)
    tokens = set(WORDS) | {'row%d' % r for r in range(ROWS)} | {'end%d' % i for i in range(20)}
    tokens |= {'pad%d' % i for i in range(max(1, (27500 - ROWS * 246) // 7))} | {'long', 'report'}
    assert all(slot(t) != NEEDLE_SLOT for t in tokens - {NEEDLE})
    assert NEEDLE_SLOT == slot(NEEDLE)
    return text, pos


class Engines:
    """Sparse per-word vector fixture: cosine isolates the token a query shares."""
    def __init__(self):
        self.calls = []
        self.after = None
        self.fail = ''

    def semantic_embed(self, texts, *, purpose, user_id):
        self.calls.append((purpose, user_id, texts))
        if self.fail == purpose:
            raise ai.AIUnavailable('synthetic unavailable')
        if self.after:
            self.after(purpose)

        def vec(t):
            v = [0.0] * 3072
            for w in set(semantic._WORD.findall(t.casefold())):
                v[slot(w)] = max(v[slot(w)], 0.9)
            return v
        return [vec(t) for t in texts]

    def rerank(self, query, documents, *, purpose, user_id):
        self.calls.append((purpose, user_id, documents))
        if self.fail == purpose:
            raise ai.AIUnavailable('synthetic unavailable')
        if self.after:
            self.after(purpose)
        return [.99 if NEEDLE in s else .02 for s in documents]


@pytest.fixture
def worker(harness):
    e = Engines()
    harness.app.state.ai = e
    return e


def state(c):
    return c.get(BASE).json()['data']


def run(c, op, code=200, **kw):
    r = c.post(SEM, json=dict(op=op, rev=state(c)['rev'], **kw))
    assert r.status_code == code, (r.status_code, r.text[:200])
    return r.json().get('data')


def count(c):
    return db.get_db().execute('SELECT COUNT(*) FROM records_atlas_vectors WHERE user_id=?',
                               (c.user['id'],)).fetchone()[0]


def rc_for(harness, c):
    u = c.user
    return web.RequestContext(None, settings=harness.settings, app=harness.app,
                              user=web.User(u['id'], u['email'], u['display_name'], u['role']))


def settle(harness, client, item, want, until_s=30, stable_s=1.0):
    """The read jobs may re-read and re-swap the sealed text blob after the
    first publish; the semantic stamp binds to that blob id. Wait until the
    readable state AND the actual text version stop changing."""
    from balm.lanes.records import engine
    def snap():
        d = client.get(DOC_PATH + '/' + item).json()['data']['document']
        doc = engine.Store(client.user['id'], db.get_db(), rc_for(harness, client).ukey)
        try:
            doc = doc.get_document(item)
        except engine.NotFound:
            doc = {}
        return d, (doc.get('text_blob'), d.get('read_state'), doc.get('text_chars'))
    last = None
    stable_since = None
    until = time.monotonic() + until_s
    d, key = snap()
    while time.monotonic() < until:
        d, key = snap()
        busy = db.get_db().execute(
            "SELECT COUNT(*) FROM jobs WHERE user_id=? AND status IN ('queued','running')",
            (client.user['id'],)).fetchone()[0]
        if d.get('read_state') in want and last == key and not busy:
            if stable_since is None:
                stable_since = time.monotonic()
            elif time.monotonic() - stable_since >= stable_s:
                return d
        else:
            stable_since = None
        last = key
        time.sleep(.1)
    raise AssertionError('document never settled: ' + str(d.get('read_state')))


def wait_doc(harness, client, item):
    return settle(harness, client, item, ('text_read',))


@pytest.fixture
def long_doc(member):
    text, pos = build_case()
    added = member.upload(DOC_PATH, files=[('file', ('long-report.txt',
                                text.encode(), 'text/plain'))])
    assert added.status_code == 200
    item = added.json()['data'][0]['document']['id']
    return item, text


# ------------------------------------------------------- blind spot, batches
def test_needle_after_20_passages_over_multiple_batches(member, worker, harness, long_doc):
    item, text = long_doc
    wait_doc(harness, member, item)
    first = run(member, 'index')
    assert first['indexed'] == 0 and first['partial'] == 1 and first['pending'] == 1
    assert not first['incomplete']
    second = run(member, 'index')
    assert second['indexed'] == 1 and second['partial'] == 0 and second['pending'] == 0
    assert count(member) == 1
    embedded = [c for c in worker.calls if c[0] in ('atlas.index', 'atlas.verify')]
    assert all(len(c[-1]) <= 16 for c in embedded)          # bounded batches
    assert sum(len(c[-1]) for c in embedded if c[0] == 'atlas.index') == 22  # every passage once
    data = run(member, 'search', q=NEEDLE)
    assert data['mode'] == 'reranked'
    assert data['hits'][0]['id'] == item and data['hits'][0]['passage'] == 22
    assert data['hits'][0]['source'] == 'document'
    n = len([c for c in worker.calls if c[0] == 'atlas.index'])
    run(member, 'index')
    assert len([c for c in worker.calls if c[0] == 'atlas.index']) == n  # reuse, nothing re-embedded


def test_resume_across_batches_embeds_each_chunk_once(member, worker, harness, long_doc):
    wait_doc(harness, member, long_doc[0])
    run(member, 'index')
    run(member, 'index')
    seen = []
    for p, _, texts in worker.calls:
        if p == 'atlas.index':
            seen.extend(texts)
    assert len(seen) == len(set(seen)) == 22


def test_failed_second_batch_publishes_nothing_and_partial_survives(member, worker, harness, long_doc):
    wait_doc(harness, member, long_doc[0])
    run(member, 'index')
    assert run(member, 'status')['partial'] == 1
    worker.fail = 'atlas.verify'
    st = run(member, 'index')
    assert st['mode'] == 'unavailable'
    st = run(member, 'status')
    assert st['indexed'] == 0 and st['partial'] == 1  # only the verified first batch is stored
    worker.fail = ''
    assert run(member, 'index')['indexed'] == 1
    assert run(member, 'search', q=NEEDLE)['hits'][0]['passage'] == 22


def test_stale_source_during_batch_rebuilds_from_zero(member, worker, harness, long_doc):
    item, _ = long_doc
    wait_doc(harness, member, item)
    run(member, 'index')

    def edit(purpose):
        if purpose == 'atlas.verify':
            r = member.post(BASE, json=dict(op='save', rev=state(member)['rev'], id=item,
                                            patch=dict(note='verified during batch')))
            assert r.status_code == 200
    worker.after = edit
    run(member, 'index', 409)
    worker.after = None
    # no reuse across versions: the changed source rebuilds every chunk from zero
    run(member, 'index')
    run(member, 'index')
    assert run(member, 'status')['indexed'] == 1
    # 16 (batch 1) + 6 (aborted) + 16 + 7 (rebuild incl. the new note chunk)
    def index_texts():
        return [t for c in worker.calls if c[0] == 'atlas.index' for t in c[-1]]
    assert len(index_texts()) == 45
    assert len(set(index_texts())) == 23  # 22 document chunks + one note chunk


def test_extraction_incomplete_is_not_indexing_progress(member, worker, harness, long_doc):
    item, _ = long_doc
    bad = member.upload(DOC_PATH, files=[('file', ('unreadable.bin',
                              bytes([0, 1, 2, 3, 255, 254]) * 64, 'application/octet-stream'))])
    assert bad.status_code == 200
    bin_item = bad.json()['data'][0]['document']['id']
    settle(harness, member, bin_item, ('could_not_read', 'no_text'))
    # the fixture embeds per-word spikes; give the metadata chunk a word that
    # lands in the coarse prefix range so its prefix vector is usable
    k = 0
    while slot('zq%d' % k) >= 512:
        k += 1
    r = member.post(BASE, json=dict(op='save', rev=state(member)['rev'], id=bin_item,
                    patch=dict(title='unreadable zq%d bin' % k)))
    assert r.status_code == 200
    wait_doc(harness, member, item)
    st = run(member, 'status')
    assert st['incomplete'] == 1 and st['partial'] == 0 and st['pending'] == 2
    run(member, 'index')
    st = run(member, 'status')
    # indexing progress (partial) and extraction incompleteness are distinct counts
    # document list order is by id, so batch 1 may start with either row
    assert st['partial'] == 1 and st['incomplete'] == 1 and st['pending'] in (1, 2)
    run(member, 'index')
    st = run(member, 'status')
    assert st['indexed'] == 2 and st['partial'] == 0 and st['incomplete'] == 1


def test_evidence_returns_actual_matching_text(member, worker, harness, long_doc):
    item, text = long_doc
    wait_doc(harness, member, item)
    run(member, 'index')
    run(member, 'index')
    ev = run(member, 'evidence', id=item, passage=22)
    assert NEEDLE in ev['text'] and ev['source'] == 'document' and ev['total'] == 22
    assert ev['text'] in text
    run(member, 'evidence', id=item, passage=999, code=409)
    run(member, 'evidence', id=item, passage='x', code=400)
    run(member, 'evidence', id=item, passage=True, code=400)
    run(member, 'evidence', id='missing', passage=1, code=404)


# ---------------------------------------------------------------- cortex_hits
def test_cortex_hits_needle_excerpt_and_boundaries(member, other, worker, harness, long_doc):
    item, text = long_doc
    wait_doc(harness, member, item)
    run(member, 'index')
    run(member, 'index')
    checks = []
    mark = len(worker.calls)
    mode, hits = semantic.cortex_hits(rc_for(harness, member), NEEDLE, [item], lambda: checks.append(1))
    assert mode == 'reranked' and hits[0]['id'] == item and hits[0]['passage'] == 22
    hit = hits[0]
    assert set(hit) >= {'id', 'source', 'passage', 'excerpt'}
    assert NEEDLE in hit['excerpt'] and hit['excerpt'] in text  # actual source words
    assert hit.get('section') == 'Part 22 of 22'
    assert len(checks) >= 4  # dispatch and result boundaries
    purposes = {p for p, _, _ in worker.calls[mark:]}
    assert 'atlas.index' not in purposes and 'atlas.verify' not in purposes  # no auto-indexing


def test_cortex_hits_honors_empty_and_validates_input(member, worker, harness, long_doc):
    n0 = len(worker.calls)
    mode, hits = semantic.cortex_hits(rc_for(harness, member), NEEDLE, [], lambda: None)
    assert mode == 'empty' and hits == [] and len(worker.calls) == n0
    for bad in ({}, 'x', None):
        with pytest.raises(web.BadRequest):
            semantic.cortex_hits(rc_for(harness, member), NEEDLE, bad, lambda: None)
    with pytest.raises(web.BadRequest):
        semantic.cortex_hits(rc_for(harness, member), NEEDLE, [1], lambda: None)
    with pytest.raises(web.BadRequest):
        semantic.cortex_hits(rc_for(harness, member), NEEDLE, ['x'], None)
    with pytest.raises(web.BadRequest):
        semantic.cortex_hits(rc_for(harness, member), '   ', ['x'], lambda: None)


def test_cortex_hits_wrong_account_unknown_id(member, other, worker, harness, long_doc):
    item, _ = long_doc
    wait_doc(harness, member, item)
    run(member, 'index')
    run(member, 'index')
    added = other.post(BASE, json=dict(op='new', rev=state(other)['rev'],
                        patch=dict(title='Foreign chart', note='private other words')))
    foreign = added.json()['data']['id']
    with pytest.raises(web.NotFoundE):
        semantic.cortex_hits(rc_for(harness, member), NEEDLE, [foreign], lambda: None)
    with pytest.raises(web.NotFoundE):
        semantic.cortex_hits(rc_for(harness, member), NEEDLE, ['n' + '0' * 24], lambda: None)


def test_cortex_hits_revoked_key_and_stale_source(member, worker, harness, long_doc):
    item, _ = long_doc
    wait_doc(harness, member, item)
    run(member, 'index')
    run(member, 'index')
    uid = member.user['id']

    def revoke(purpose):
        if purpose == 'atlas.query':
            consent.set_consent(uid, 'ai_processing', False, actor_id=uid)
    worker.after = revoke
    with pytest.raises((web.ApiError, consent.ConsentRequired)):
        semantic.cortex_hits(rc_for(harness, member), NEEDLE, [item], lambda: None)
    assert worker.calls[-1][0] == 'atlas.query'  # stopped before any further dispatch
    consent.set_consent(uid, 'ai_processing', True, actor_id=uid)
    worker.after = None


def test_cortex_hits_keyword_fallback_uses_only_owner_rows(member, other, worker, harness, long_doc):
    item, _ = long_doc
    wait_doc(harness, member, item)
    run(member, 'index')
    run(member, 'index')
    other.post(BASE, json=dict(op='new', rev=state(other)['rev'],
                   patch=dict(title='Report chart', note='needleword in a foreign note')))
    worker.fail = 'atlas.query'
    mode, hits = semantic.cortex_hits(rc_for(harness, member), 'report txt', [item], lambda: None)
    assert mode == 'keyword' and [h['id'] for h in hits] == [item]
    assert 'foreign note' not in str(worker.calls)  # foreign text never dispatched