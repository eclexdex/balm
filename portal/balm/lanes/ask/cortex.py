"""Opt-in evidence selection. No second copy of Atlas's vector index.

A bounded, transient rerank over typed card excerpts supplements lexical search
and the person's existing Atlas index. Only BALM source objects can be cited;
a model may change order, never author the excerpt, source link, or date.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace
import math
import threading

from balm.core import ai, db
from balm.core.web import BadRequest, RateLimited, today_for
from . import answer, corpus, desk, retrieve

LIMIT = 24
_LOCK = threading.Lock()
_BUSY = set()


def _load(rc, card):
    from .routes import record_source
    source = record_source(rc)
    cp = corpus.build(source, cards=(card,) if card else None)
    if card not in (None, 'records') or 'records' not in source.lanes:
        return cp
    # Atlas notes are labelled, never passed off as a clinician's words. Do
    # not feed the generic JSON walker saved searches or graph metadata.
    docs, why = corpus.load(source, 'records')
    if why:
        return cp
    overlay = corpus._doc(docs, 'atlas.json') or {}
    cp.atlas_rev = overlay.get('rev')
    for ident, note in (overlay.get('notes') or {}).items():
        if not corpus._id(ident) or not isinstance(note, dict) or len(cp.records) >= corpus.MAX_RECORDS:
            continue
        record = corpus.Record(ref='records:note:' + ident, card='records', kind='Personal Atlas note',
                               title=corpus.one_line(note.get('title')), date=corpus.day(note.get('date')),
                               text=corpus.clean(note.get('note'), 8000), open_type='atlas', open_id=ident)
        parts = corpus.split_excerpts(record.text) or [record.title]
        cp.records.append(record)
        cp.excerpts.extend(corpus.Excerpt(record, i, len(parts), text) for i, text in enumerate(parts, 1))
        cp.state['records']['records'] += 1
        cp.state['records']['state'] = corpus.SEARCHED
    return cp


class Evidence:
    """A request-local read set. Revalidate allows and sources around every hop."""
    def __init__(self, rc, card=None):
        if card is not None and (not isinstance(card, str) or card not in corpus.CARD_TITLES):
            raise BadRequest('Choose an available source.')
        self.rc, self.card = rc, card
        desk.validate(rc, ai=True)
        self.allow = desk.epoch(rc)
        self.cp = _load(rc, card)
        self.sig = desk.fingerprint(self.cp.records)
        self.check()
        self.mode = 'keyword'
        self.atlas_mode = 'unindexed'
        self.sampled = 0
        self.flags = []

    def check(self):
        desk.validate(self.rc, ai=True)
        if desk.epoch(self.rc) != self.allow:
            desk.stale()
        fresh = _load(self.rc, self.card)
        if fresh.atlas_rev != self.cp.atlas_rev or desk.fingerprint(fresh.records) != self.sig:
            desk.stale()

    def atlas(self, q, query):
        docs = {r.open_id: r for r in self.cp.records if r.open_type in ('document', 'atlas') and r.card == 'records'
                and (not query.when or query.when.holds(r.date))}
        if not docs:
            return []
        from balm.lanes.records import semantic
        if not hasattr(semantic, 'cortex_hits'):
            return []
        try:
            self.check()
            mode, hits = semantic.cortex_hits(self.rc, q[:320].strip(), list(docs), self.check)
            self.check()
        except ai.AIUnavailable:
            self.check()
            self.atlas_mode = 'unavailable'
            return []
        self.atlas_mode = mode
        candidates = []
        for h in hits:
            record = docs.get(h['id'])
            if not record or h.get('source') not in ('document', 'note'):
                continue
            text = corpus.clean(h.get('excerpt', ''), 1500)
            if not text:
                continue
            if h['source']=='note' and record.open_type=='document':
                record = replace(record, kind='Personal note on a document', date='')
                if query.when:
                    continue
            part = int(h.get('passage') or 1)
            candidates.append(corpus.Excerpt(record, part, max(part, int(h.get('parts') or part)), text))
        return candidates

    def retrieve(self, q, today, prior=None):
        old = prior or {}
        base = retrieve.search(self.cp, q, today, prior_question=old.get('question', ''),
                               keep_refs=list(old.get('in_view') or []))
        query = base.query or retrieve.parse(q, today)
        matched = [h for h in base.hits if not query.when or query.when.holds(h.excerpt.record.date)]
        if not self.cp.excerpts:
            return base
        candidates = {}
        def add(e, signal, value):
            key = (e.record.ref, e.text)
            if key not in candidates and len(candidates) == LIMIT:
                return
            pair = candidates.setdefault(key, (e, {}))
            pair[1][signal] = value
        # Allocate the strongest lexical/date matches before related candidates.
        by_score = sorted(matched, key=lambda h: (not h.carried, -h.score))
        for i,h in enumerate(by_score[:12]):
            add(h.excerpt, 'words', 1/(i+1))
        for i,e in enumerate(self.atlas(q, query)):
            add(e, 'atlas', 1/(i+1))
        for i,h in enumerate(by_score[12:], 12):
            add(h.excerpt, 'words', 1/(i+1))
        # No keyword hit is required for a paraphrase. Round-robin a bounded
        # sample across offered cards; never send the full library to a model.
        pools = defaultdict(list)
        for e in self.cp.excerpts:
            if e.part==1 and (not query.when or query.when.holds(e.record.date)):
                pools[e.record.card].append(e)
        for pool in pools.values():
            pool.sort(key=lambda e:(e.record.date,e.record.ref), reverse=not query.oldest)
        for pos in range(LIMIT):
            if len(candidates)>=LIMIT:
                break
            for pool in pools.values():
                if pos<len(pool):
                    add(pool[pos], 'sample', 0)
        rows = list(candidates.values())
        self.sampled = len(rows)
        scores = None
        if rows and hasattr(self.rc.ai, 'rerank'):
            self.check()
            try:
                texts = [(e.record.head()+'\n'+e.text)[:2100] for e,_ in rows]
                scores = self.rc.ai.rerank(q, texts, purpose='ask.cortex', user_id=self.rc.user.id)
                if len(scores)!=len(rows) or not all(type(v) in (int,float) and math.isfinite(v) and 0<=v<=1 for v in scores):
                    scores=None
            except ai.AIUnavailable:
                scores=None
            self.check()
        self.mode = ('hybrid' if scores is not None else 'index' if self.atlas_mode in ('reranked','cosine') else 'keyword')
        ranked = []
        for i, (e, signal) in enumerate(rows):
            rerank = scores[i] if scores is not None else 0
            if not ('words' in signal or 'atlas' in signal) and rerank<.2:
                continue  # never publish a random sample when the service is down
            score = .36*signal.get('words',0)+.35*signal.get('atlas',0)+.55*rerank
            if e.record.ai:
                score *= .72
            if e.record.ref in old.get('in_view', ()):
                score += .2
            ranked.append((score, i, e, signal))
        ordered=sorted(ranked,key=lambda t:(-t[0],t[1]))
        if query.newest or query.oldest:
            dated = [e.record.date for _,_,e,_ in ordered if e.record.date and not e.record.ai]
            if dated:
                focus = (max if query.newest else min)(dated)
                ordered.sort(key=lambda row:row[2].record.date!=focus)
        selected=[];counts=Counter();chars=0;seen=set()
        for score,i,e,signal in ordered:
            if len(selected)>=(retrieve.TOP_K_LIST if query.wants_list else retrieve.TOP_K):
                break
            size = len(e.text)+len(e.record.head())+40
            if chars+size>retrieve.MAX_CONTEXT_CHARS or counts[e.record.ref]>=retrieve.PER_RECORD:
                continue
            # Collapse duplicate wording within a record, never merge unrelated documents.
            signature=(e.record.ref, ' '.join(e.text.casefold().split()))
            if signature in seen:
                continue
            seen.add(signature);counts[e.record.ref]+=1;chars+=size
            selected.append(retrieve.Hit(replace(e,key='S'+str(len(selected)+1)), score, 'words' in signal))
            self.flags.append([k for k in signal if k!='sample']+(['reranked'] if scores is not None else []))
        self.check()
        return retrieve.Retrieval(selected,query,max(base.candidates,len(ranked)),len(selected))

    def info(self):
        return {'mode': self.mode, 'atlas':self.atlas_mode, 'examined':self.sampled,
                'records':len(self.cp.records), 'limited':len(self.cp.excerpts)>self.sampled or len(self.cp.records)>=corpus.MAX_RECORDS,
                'cards':self.cp.searched()}


def search(rc, q, *, card=None):
    try:
        q = answer.check_question(q)
    except answer.BadQuestion as ex:
        raise BadRequest(str(ex)) from ex
    screened = answer.screen(q)
    if (screened.get('emergency') or {}).get('level')=='now':
        return dict(screened, sources=[], mode='emergency')
    if screened.get('refusal'):
        return dict(screened, sources=[], mode='scope')
    uid=rc.user.id
    with _LOCK:
        if uid in _BUSY:
            raise RateLimited('Please wait for the current search to finish.')
        _BUSY.add(uid)
    try:
        evidence=Evidence(rc,card)
        result=evidence.retrieve(q,today_for(rc))
        sources=[dict(e.as_source(),via=via) for e,via in zip(result.excerpts,evidence.flags)]
        with db.tx(rc.db):
            evidence.check()
            rc.audit('ask.cortex',meta={'count':len(sources),'mode':evidence.mode})
        return dict(evidence.info(), sources=sources)
    finally:
        with _LOCK:
            _BUSY.discard(uid)


def handle(rc):
    body=rc.json()
    if set(body)-{'q','card'}:
        raise BadRequest('Unknown search option.')
    return search(rc,body.get('q'),card=body.get('card'))