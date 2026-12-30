"""Atlas retrieval. Only explicit requests can dispatch to the private model gate.

The two index tiers are rebuildable, owner-key-encrypted material, not account
exports. A post-call barrier rechecks owner, consent history, revision and source
versions before publishing. Nothing carries a query across requests.

Every readable stored passage is indexed: long items are embedded in bounded,
resumable batches and the per-item progress travels inside the existing
owner-bound encrypted blob columns (no schema changes). Vectors are reused only
when the source version stamp matches. Extraction incompleteness (text BALM
cannot read yet) is reported separately from indexing progress.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import threading

import numpy as np

from balm.core import ai, crypto, db
from balm.core.web import ApiError, BadRequest, NotFoundE
from . import atlas, engine, reader

DIM = ai.ATLAS_DIM
PREFIX = 512
BATCH = 16
STRIDE = 1300
WINDOW = 1450
MAX_PASSAGE = 4096
FINALISTS = 12
VERSION = 'atlas-text-v2:' + ai.RETRIEVAL_IDS[ai.MODELS['embed']]
_BUSY = set()
_LOCK = threading.Lock()
_WORD = re.compile(r'[^\W_]{2,}', re.UNICODE)


def _epoch(rc):
    return rc.db.execute("SELECT COALESCE(MAX(id),0) FROM consent_events WHERE user_id=? "
                         "AND scope IN ('store','ai_processing')", (rc.user.id,)).fetchone()[0]


def _allowed(rc):
    with db.tx(rc.db):
        rc.consent.require('store')
        rc.consent.require('ai_processing')
        try:
            uid = rc.user.id
            crypto.require_active_user(uid, rc.db)
            # RequestContext caches the data key. Prove it still matches the
            # account's existing key after every dispatch, without creating a
            # replacement key or persisting a key fingerprint.
            current = crypto.keyring.existing(uid)
            aad = 'atlas-key-check:' + uid
            current.open(rc.ukey.seal(b'', aad), aad)
        except crypto.CryptoError:
            _changed()


def _changed():
    raise ApiError('atlas_changed', 409, 'The library or its permissions changed. Refresh Atlas.')


def _stamp(row, doc):
    # Record text blobs are immutable. Retain no reusable plaintext content hash.
    fields = [VERSION, row['title'], row['date'], row['category'], row['tags'], row['collections'],
              row['note'], row['kind'], doc.get('text_blob'), doc.get('text_chars'), doc.get('read_state')]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=True).encode()).digest()


def _label(row):
    return ' · '.join(x for x in (row['title'], row['category'], row['date'],
                         ' '.join(row['tags']), ' '.join(row['collections'])) if x)[:384]


def _readable(doc):
    """Stored text is not fully available yet (queue running or read in part)."""
    if not doc:
        return False
    if not doc.get('text_blob'):
        return True
    return bool((doc.get('text_info') or {}).get('in_part'))


def _passages(rc, row, doc):
    """(chunks, extraction_incomplete). A chunk is (source, text, start) and the
    full readable text of the item is covered: one chunk per STRIDE window."""
    original = ''
    if doc.get('text_blob'):
        got = reader.load_text(rc.blobs, rc.user.id, doc)
        if not got:
            _changed()
        original = got['text']
    chunks = []
    for name, value in [('note', row['note']), ('document', original)]:
        clean = ' '.join(value.split())
        for start in range(0, len(clean), STRIDE):
            chunks.append((name, _label(row) + '\n' + clean[start:start + WINDOW], start))
            if start + WINDOW >= len(clean):
                break
    return chunks or [('metadata', _label(row), 0)], _readable(doc)


def _unit(matrix):
    m = np.asarray(matrix, dtype='<f4')
    norm = np.linalg.norm(m, axis=1, keepdims=True)
    if not np.all(np.isfinite(norm)) or np.any(norm == 0):
        raise ai.AIUnavailable('Unusable retrieval vector')
    return m / norm


def _embed(rc, texts, purpose):
    vectors = rc.ai.semantic_embed(texts, purpose=purpose, user_id=rc.user.id)
    if len(vectors) != len(texts) or not all(len(v) == DIM for v in vectors):
        raise ai.AIUnavailable('Unexpected embedding shape')
    return _unit(vectors)


class Library:
    def __init__(self, rc, body, ids=None, hook=None):
        self.rc = rc
        self.uid = rc.user.id
        self.hook = hook
        _allowed(rc)
        self.epoch = _epoch(rc)
        self.store = engine.Store(self.uid, rc.db, rc.ukey)
        self.space = atlas._load(rc)
        if body is not None:
            atlas.fresh(self.space, body)
        self.docs = {d['id']: d for d in self.store.list_documents()}
        self.rows = {key: atlas._row(key, self.space['docs'].get(key, {}), d) for key, d in self.docs.items()}
        self.rows.update({k: atlas._row(k, v) for k, v in self.space['notes'].items()})
        if ids is None and body is not None and 'ids' in body:
            ids = body['ids']
        if ids is not None:
            atlas.check(isinstance(ids, list) and len(ids) <= 7000 and all(type(i) is str for i in ids))
            if any(i not in self.rows for i in ids):
                raise NotFoundE()
            self.rows = {key: self.rows[key] for key in ids}
        self.stamps = {k: _stamp(row, self.docs.get(k, {})) for k, row in self.rows.items()}
        self.heads = {}
        self.progress = {}          # key -> (chunks done, chunks total)
        self.incomplete = {key for key in self.rows if _readable(self.docs.get(key))}
        self._chunks = {}
        self.check()
        cursor = rc.db.execute('SELECT item_id, prefix_enc FROM records_atlas_vectors WHERE user_id=?', (self.uid,))
        for rec in cursor:
            key = rec['item_id']
            if key not in self.rows:
                continue
            try:
                raw = rc.ukey.open(rec['prefix_enc'], self.aad(key, 'head'))
                if raw[:32] != self.stamps[key] or len(raw) < 40 or (len(raw) - 40) % (PREFIX * 4):
                    continue
                done, total = struct.unpack('<II', raw[32:40])
                if not 1 <= done <= total or len(raw) - 40 != done * PREFIX * 4:
                    continue
                heads = np.frombuffer(raw[40:], dtype='<f4').reshape(done, PREFIX)
                if not np.isfinite(heads).all():
                    continue
                self.heads[key] = heads
                self.progress[key] = (done, total)
            except (ValueError, IndexError, crypto.CryptoError):
                continue  # a damaged cache is not a source; refresh it on explicit indexing

    def aad(self, key, tier):
        return f'{VERSION}:{self.uid}:{key}:{tier}'

    def check(self, keys=()):
        if self.hook:
            self.hook()
        rc = self.rc
        _allowed(rc)
        if _epoch(rc) != self.epoch or atlas._load(rc)['rev'] != self.space['rev']:
            _changed()
        for key in keys:
            if key not in self.docs:
                continue
            try:
                doc = self.store.get_document(key)
            except engine.NotFound:
                _changed()
            current = atlas._row(key, self.space['docs'].get(key, {}), doc)
            if _stamp(current, doc) != self.stamps[key]:
                _changed()

    def stats(self):
        complete = sum(1 for k, (d, t) in self.progress.items() if k in self.heads and d >= t)
        partial = sum(1 for k, (d, t) in self.progress.items() if k in self.heads and 0 < d < t)
        return dict(indexed=complete, pending=len(self.rows) - complete, total=len(self.rows),
                    partial=partial, incomplete=len(self.incomplete & set(self.rows)),
                    limited=len(self.docs) >= engine.LIST_CAP)

    def chunks(self, key):
        if key not in self._chunks:
            self._chunks[key] = _passages(self.rc, self.rows[key], self.docs.get(key, {}))
        if self._chunks[key][1]:
            self.incomplete.add(key)
        return self._chunks[key]

    def full(self, key):
        rec = self.rc.db.execute('SELECT full_enc FROM records_atlas_vectors WHERE user_id=? AND item_id=?',
                                 (self.uid, key)).fetchone()
        if rec is None:
            _changed()
        done = self.progress[key][0]
        try:
            raw = self.rc.ukey.open(rec[0], self.aad(key, 'full'))
            if raw[:32] != self.stamps[key] or len(raw) != 32 + done * DIM * 4:
                _changed()
            matrix = np.frombuffer(raw[32:], dtype='<f4').reshape(done, DIM)
            if not np.isfinite(matrix).all():
                _changed()
            return matrix
        except (ValueError, crypto.CryptoError):
            raise ApiError('atlas_index', 409, 'Clear and rebuild the semantic index.') from None

    def evidence(self, ident, passage):
        """Actual stored words of one passage, for jumping to the evidence."""
        atlas.check(type(passage) is int and 1 <= passage <= MAX_PASSAGE)
        chunks = self.chunks(ident)[0]
        if passage > len(chunks):
            _changed()
        name, text, _ = chunks[passage - 1]
        label = _label(self.rows[ident]) + '\n'
        return dict(text=text[len(label):] if text.startswith(label) else text,
                    source=name, passage=passage, total=len(chunks))

    def index(self):
        """One bounded batch of at most BATCH chunk embeddings, resumable per item."""
        jobs = {}
        unique = {}
        budget = BATCH
        for key in self.rows:
            if budget <= 0:
                break
            chunks = self.chunks(key)[0]
            done, stored_total = self.progress.get(key, (0, 0))
            if done and stored_total != len(chunks):
                done = 0  # progress from another version of this text is not reused
            take = chunks[done:done + budget]
            if not take:
                continue
            jobs[key] = ([unique.setdefault(t, len(unique)) for _, t, _ in take], done, len(chunks))
            budget -= len(take)
        if not jobs:
            return
        self.check(jobs)
        first = _embed(self.rc, list(unique), 'atlas.index')
        self.check(jobs)
        # Independent, cache-disabled verification in reversed order. Reject a
        # wrong-batch vector or the same vector returned for unrelated inputs.
        second = _embed(self.rc, list(reversed(unique)), 'atlas.verify')[::-1]
        self.check(jobs)
        if np.any((first * second).sum(axis=1) < .995) or len({v.tobytes() for v in first}) != len(unique):
            raise ai.AIUnavailable('Index verification failed')
        small = _unit(first[:, :PREFIX])
        with db.tx(self.rc.db):
            self.check(jobs)
            for key, (idx, done, total) in jobs.items():
                if done:
                    small_rows = np.concatenate([self.heads[key], small[idx]], axis=0)
                    full_rows = np.concatenate([self.full(key), first[idx]], axis=0)
                else:
                    small_rows, full_rows = small[idx], first[idx]
                count = done + len(idx)
                head = self.stamps[key] + struct.pack('<II', count, total) \
                    + small_rows.astype('<f4').tobytes()
                full = self.stamps[key] + full_rows.astype('<f4').tobytes()
                self.rc.db.execute('INSERT INTO records_atlas_vectors(user_id,item_id,prefix_enc,full_enc) VALUES (?,?,?,?) '
                    'ON CONFLICT(user_id,item_id) DO UPDATE SET prefix_enc=excluded.prefix_enc, full_enc=excluded.full_enc',
                    (self.uid, key, self.rc.ukey.seal(head, self.aad(key, 'head')),
                     self.rc.ukey.seal(full, self.aad(key, 'full'))))
                self.heads[key] = small_rows
                self.progress[key] = (count, total)

    def _hit(self, key, source, passage, total):
        hit = dict(id=key, source=source, passage=passage)
        if source == 'document' and total > 1:
            hit['section'] = f'Part {passage} of {total}'
        return hit

    def rank(self, body):
        seed = None
        if body['op'] == 'related':
            seed = atlas.text(body.get('seed'), 80)
            if seed not in self.rows:
                raise NotFoundE()
            if seed not in self.heads:
                return 'unindexed', []
            query = self.chunks(seed)[0][0][1]
        else:
            query = atlas.text(body.get('q'), 320)
        choices = [key for key in self.heads if key != seed]
        if not choices:
            return 'unindexed', []
        terms = set(_WORD.findall(query.casefold()))
        def literal(key):
            row = self.rows[key]
            words = set(_WORD.findall((_label(row) + ' ' + row['note']).casefold()))
            return len(terms & words) / max(1, len(terms))
        lexical = {k: literal(k) for k in choices}
        exact = sorted((k for k in choices if lexical[k]), key=lambda k: (-lexical[k], k))[:4]
        self.check([seed] if seed else [])
        try:
            v = self.full(seed)[0] if seed else _embed(self.rc, [query], 'atlas.query')[0]
            coarse = _unit(v[None, :PREFIX])[0]
        except ai.AIUnavailable:
            self.check(exact + ([seed] if seed else []))
            return 'keyword', [dict(id=k, source='metadata', passage=None) for k in exact]
        self.check()
        shortlist = sorted(choices, key=lambda k: (-float((self.heads[k] @ coarse).max()), k))[:FINALISTS * 5]
        best = {}
        for key in dict.fromkeys(shortlist + exact):
            scores = self.full(key) @ v
            best[key] = (float(scores.max()), int(scores.argmax()))
        ordered = sorted(best, key=lambda k: (-best[k][0], k))
        # Reserve places for the strongest exact-word matches. Full-vector
        # order remains the fallback when the cross-encoder is unavailable.
        chosen = list(dict.fromkeys(ordered[:FINALISTS - 4] + exact + ordered))[:FINALISTS]
        chosen.sort(key=ordered.index)
        check_ids = chosen + ([seed] if seed else [])
        self.check(check_ids)
        passages = [self.chunks(k)[0][best[k][1]] for k in chosen]
        self.check(check_ids)
        try:
            scores = self.rc.ai.rerank(query, [t for _, t, _ in passages], purpose='atlas.rerank', user_id=self.uid)
            if len(scores) != len(chosen) or not all(math.isfinite(x) for x in scores):
                raise ai.AIUnavailable('Incomplete rerank')
            # This model can assign very small scores even to a correct result.
            # Bound its contribution. A negligible margin cannot erase a strong
            # vector lead; a decisive cross-encoder can resolve a close contest.
            order = sorted(range(len(chosen)), key=lambda i: (-(best[chosen[i]][0] + .35 * scores[i]), i))
            mode = 'reranked'
        except ai.AIUnavailable:
            mode = 'cosine'
            order = range(len(chosen))
        self.check(check_ids)
        return mode, [self._hit(chosen[i], passages[i][0], best[chosen[i]][1] + 1,
                                self.progress[chosen[i]][1]) for i in list(order)[:8]]


def cortex_hits(rc, question, ids, check):
    """Read-only ranked search over the owner's existing scoped Atlas library.

    Never indexes, never writes vectors and never broadens the scope: ``ids``
    must be a list of already-owned item ids (empty means no search). The
    parent supplies ``check``, required at every model dispatch and result
    boundary. Hits carry id, source, passage, the excerpt from the actual
    source words, and a section label when the passage sits inside a long
    document. Returns ``(mode, hits)``.
    """
    if not callable(check):
        raise BadRequest('A verification check is required.')
    atlas.check(isinstance(ids, list) and len(ids) <= 7000 and all(type(i) is str for i in ids))
    atlas.check(isinstance(question, str) and question.strip() and len(question) <= 320
                and all(c.isprintable() for c in question))
    uid = rc.user.id
    with _LOCK:
        if uid in _BUSY:
            raise ApiError('atlas_busy', 429, 'One search at a time.')
        _BUSY.add(uid)
    try:
        check()
        if not ids:
            return 'empty', []
        lib = Library(rc, None, ids=list(dict.fromkeys(ids)), hook=check)
        mode, hits = lib.rank({'op': 'search', 'q': question})
        out = []
        for hit in hits:
            chunks = lib.chunks(hit['id'])[0]
            index = min(max((hit.get('passage') or 1) - 1, 0), len(chunks) - 1)
            name, text, _ = chunks[index]
            label = _label(lib.rows[hit['id']]) + '\n'
            entry = dict(id=hit['id'], source=hit['source'] or name, passage=hit.get('passage'), parts=len(chunks),
                         excerpt=text[len(label):] if text.startswith(label) else text)
            if hit.get('section'):
                entry['section'] = hit['section']
            out.append(entry)
        with db.tx(rc.db):
            lib.check([e['id'] for e in out])
            rc.audit('records.atlas_semantic', meta={'op': 'cortex', 'count': len(out), 'mode': mode})
        check()
        return mode, out
    finally:
        with _LOCK:
            _BUSY.discard(uid)


def handle(rc):
    body = rc.json()
    op = body.get('op')
    uid = rc.user.id
    atlas.check(op in ('index', 'status', 'clear', 'search', 'related', 'evidence'))
    with _LOCK:
        if uid in _BUSY:
            raise ApiError('atlas_busy', 429, 'One search at a time.')
        _BUSY.add(uid)
    try:
        if op == 'clear':
            with db.tx(rc.db):
                rc.consent.require('store')
                state = atlas._load(rc)
                atlas.fresh(state, body)
                rc.db.execute('DELETE FROM records_atlas_vectors WHERE user_id=?', (uid,))
                atlas._store(rc, state)
                rc.audit('records.atlas_semantic', meta={'op': op, 'count': 0, 'mode': 'cleared'})
            return dict(mode='cleared', rev=state['rev'])
        lib = Library(rc, body)
        mode = 'ready'
        hits = []
        if op == 'index':
            try:
                lib.index()
            except ai.AIUnavailable:
                mode = 'unavailable'
        elif op in ('search', 'related'):
            mode, hits = lib.rank(body)
        elif op == 'evidence':
            ident = atlas.text(body.get('id'), 80)
            if ident not in lib.rows:
                raise NotFoundE()
            payload = lib.evidence(ident, body.get('passage'))
            with db.tx(rc.db):
                lib.check([ident])
                rc.audit('records.atlas_semantic', meta={'op': 'evidence', 'count': 1, 'mode': 'ready'})
            return dict(payload)
        with db.tx(rc.db):
            lib.check([e['id'] for e in hits] + ([body['seed']] if op == 'related' else []))
            rc.audit('records.atlas_semantic', meta={'op': op, 'count': len(hits), 'mode': mode})
        return dict(lib.stats(), mode=mode, hits=hits)
    finally:
        with _LOCK:
            _BUSY.discard(uid)