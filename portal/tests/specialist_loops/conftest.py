"""Synthetic prod/full18 fixture. Real app/auth/encryption/workers; HTTP transport double only."""
from __future__ import annotations
import copy
import json
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import tempfile
import threading
import time

import httpx
import pytest
from starlette.testclient import TestClient
from balm import lanes
from balm.core import ai, audit, auth, consent, crypto, db, jobs, sessions, timeline, web
from balm.core.config import Settings
from balm.core import lit_team
from balm.lanes.litteam import engine as team_engine, store as team_store
from balm.lanes.litteam.privacy import redact_query
from balm.lanes.swarm.engine import run as swarm_run, store as swarm_store

QUESTION = 'What is the evidence for metformin in diabetes?'
HITS = [{'pmid': '91000001', 'title': 'Synthetic null-result canary', 'journal': 'Synthetic only',
         'year': 2026, 'snippet': 'SYNTHETIC CANARY. In the planted experiment the variant had no measured effect. This is not clinical evidence.', 'score': 1.0}]

# ---- swarm fixture (ERRATA E13-E16, E26) --------------------------------------
# One record from the records lane, every consent allowed: the roster rules make
# the record historian, the clinical integrator, the literature scout, the
# care-visit coordinator, the devil's advocate, the skeptic and the evidence
# grader eligible. The scripted planner seats them all and asks for one round of
# deliberation. This fixture runs the swarm one call at a time and with one
# write-up (Settings below), so the model calls come in a fixed order and the
# transport's replies can be listed in it: planner, read (historian, literature),
# the first table (integrator), round 1 (historian, literature, coordinator, then
# the advocate), the table after the round (integrator), the check of every claim
# against the record (text model), then skeptic and grader, referee. Calls made at the same time are covered by
# test_parallel_swarm.py, whose transport answers by what each call asks.
SWARM_QUESTION = 'Does the synthetic variant have an effect?'
SWARM_READERS = ('historian', 'literature')
SWARM_RESPONDERS = SWARM_READERS + ('coordinator',)
SWARM_PROCESS = ('integrator', 'advocate')
SWARM_CRITICS = ('skeptic', 'grader')
SWARM_SEATED = ('historian', 'integrator', 'literature', 'coordinator', 'advocate', 'skeptic', 'grader')
SWARM_READ_CALLS = 1 + len(SWARM_READERS)  # the planner, then the read round
SWARM_DELIBERATION_CALLS = 1 + len(SWARM_RESPONDERS) + 1 + 1  # table, responses, advocate, update
SWARM_CALLS = SWARM_READ_CALLS + SWARM_DELIBERATION_CALLS + 1 + len(SWARM_CRITICS) + 1
# the planner, the integrator (twice), the advocate, skeptic, grader and referee think on the reason
# model; call 9, the check of every claim against the record, is the text model's
SWARM_REASON_CALLS = (0, 3, 7, 8, 10, 11, 12)
# the pairwise comparison of the explanations is switched off here (its calls are covered by
# test_parallel_swarm.py and by tests/lanes/swarm/test_swarm_synergy.py)
SWARM_SERIAL = dict(swarm_parallel_chat=1, swarm_parallel_reason=1, swarm_referee_runs=1, swarm_tournament_rows=0)


def swarm_plan():
    """The planner's reply: every eligible seat, each with a reason, and one round."""
    return {'seats': [{'role': role, 'why': f'synthetic reason for {role}'} for role in SWARM_SEATED],
            'gaps': ['Synthetic gap: one note only.'], 'note': 'Synthetic plan.', 'rounds': 1,
            'focus': ['whether the note shows an effect']}


def swarm_referee(synthesis='Synthetic source reports no measured effect.'):
    return {'synthesis': synthesis, 'points': [], 'open_questions': ['Human review is needed.'],
            'gaps': ['A second synthetic record would help.'], 'follow_up': None,
            'leading': 'D1', 'urgency': 'routine', 'seek_care': 'Raise it at your next planned appointment.'}


def swarm_table():
    return {'claims': [], 'differential': [
        {'explanation': 'The note reports no measured effect', 'standing': 'leading', 'for': 'the note says so',
         'for_claims': [0], 'against': '', 'against_claims': [], 'confirm_or_exclude': 'a second record',
         'urgency_if_true': 'routine'},
        {'explanation': 'The records cannot settle this', 'standing': 'possible', 'for': 'one note only',
         'for_claims': [], 'against': '', 'against_claims': [], 'confirm_or_exclude': 'a second record',
         'urgency_if_true': 'routine'}],
        'issues': [{'title': 'Is one note enough?', 'question': 'Can one synthetic note settle it?', 'claims': [0],
                    'seats': ['historian'], 'status': 'open'}], 'note': 'Synthetic first table.'}


def swarm_table_update():
    return {'claims': [], 'differential': [], 'issues': [
        {'id': 'I1', 'status': 'left_open', 'resolution': 'One synthetic note cannot settle it.'}],
        'note': 'Synthetic update.'}


def swarm_replies(rid, *, text='The variant has no measured effect.', confidence=0.4,
                  synthesis='Synthetic source reports no measured effect.'):
    """Every model reply of one run, in call order (SWARM_CALLS of them)."""
    def claims(**extra):
        return {'claims': [dict(text=text, cites=[f'record:{rid}'], confidence=confidence,
                                stance='support', **extra)], 'memo': 'Synthetic memo.', 'could_not_determine': []}

    def response(role):
        # an answer to the claim of another reader: the historian's is claim 0, the scout's claim 1
        to = 1 if role == 'historian' else 0
        return {'claims': [], 'responses': [dict(to=to, position='agree', text=text, cites=[f'record:{rid}'],
                                                 confidence=confidence)],
                'issues': [{'id': 'I1', 'position': 'One note only.', 'cites': [f'record:{rid}']}], 'changed_mind': []}

    replies: list = [swarm_plan()]
    replies += [claims() for _ in SWARM_READERS]
    replies.append(swarm_table())
    replies += [response(role) for role in SWARM_RESPONDERS]
    replies.append({'claims': [dict(text='A single note could be mistaken.', cites=[f'record:{rid}'],
                                    confidence=0.3, stance='dissent')],
                    'alternative': 'D2', 'case': 'Synthetic case for the alternative.', 'unexplained': [],
                    'decider': 'a second record', 'verdict': 'weak'})
    replies.append(swarm_table_update())
    kept = len(SWARM_READERS) + len(SWARM_RESPONDERS) + 1
    replies.append({'checks': [{'claim': i, 'verdict': 'supported', 'record_says': 'no measured effect', 'note': ''}
                               for i in range(kept)]})
    replies.append({'claims': [dict(text='One synthetic note cannot establish this.', cites=[f'record:{rid}'],
                                    confidence=0.3, stance='dissent', about=SWARM_READERS[0])]})
    kept += 1
    replies.append({'grades': [{'claim': i, 'grade': 'low', 'note': 'synthetic grade'} for i in range(kept)],
                    'overall': 'Synthetic grading.'})
    replies.append(swarm_referee(synthesis))
    assert len(replies) == SWARM_CALLS == 13
    return replies


def team_replies(*, false_input=False):
    text = ('The variant definitely causes the outcome [E1].' if false_input else
            'The synthetic excerpt reports no measured effect [E1].')
    replies: list[dict] = [dict(message=text, citations=['E1']) for _ in range(7)]
    for i in (4, 5):
        replies[i].update(approve=True, challenge='The synthetic design may be incomplete.', issues=[])
    replies[4]['attempted_refutation'] = True
    replies[5]['grade'] = 'moderate'
    return replies

class Transport:
    """Double only the network boundary; production model pins/parsers/audit execute.
    Replies are taken in order from `replies`; with `router` set, each model call
    is answered by router(body) instead (calls that are made at the same time
    cannot be scripted in order)."""
    def __init__(self):
        self.replies = []
        self.router = None
        self.delay = 0.0          # seconds a model call takes (lets calls overlap)
        self.in_flight = {}       # model -> calls being answered now
        self.peak = {}            # model -> the most at once
        self.hits = copy.deepcopy(HITS)
        self.calls = []
        self.after = None
        self.usage = {'prompt_tokens': 80, 'completion_tokens': 40}
        self.model = None
        self.lock = threading.Lock()

    def request(self, client, method, url, **kw):
        body = kw.get('json') or {}
        model = body.get('model') if '/chat/' in str(url) else None
        if model is None:
            return self._answer(method, url, body)
        with self.lock:
            self.in_flight[model] = self.in_flight.get(model, 0) + 1
            self.peak[model] = max(self.peak.get(model, 0), self.in_flight[model])
        try:
            if self.delay:
                time.sleep(self.delay)
            return self._answer(method, url, body)
        finally:
            with self.lock:
                self.in_flight[model] -= 1

    def _answer(self, method, url, body):
        req = httpx.Request(method, url)
        with self.lock:
            self.calls.append({'method': method, 'url': str(url), 'body': copy.deepcopy(body)})
            if str(url).endswith('/search'):
                data = {'hits': copy.deepcopy(self.hits)}
            elif '/cite/' in str(url):
                return httpx.Response(200, text='@article{synthetic, title={Synthetic canary only}}', request=req)
            else:
                if self.router is not None:
                    reply = self.router(body)
                elif not self.replies:
                    raise AssertionError('unscripted model transport')
                else:
                    reply = self.replies.pop(0)
                if isinstance(reply, BaseException):
                    raise reply
                text = reply if isinstance(reply, str) else json.dumps(reply)
                data = {'model': self.model or body['model'], 'choices': [{'message': {'content': text}}], 'usage': dict(self.usage)}
        if self.after:
            self.after(url, body)
        return httpx.Response(200, json=data, request=req,
                              headers={'x-litellm-model-id': ai.CHAT_DEPLOYMENT_ID})

class Account:
    def __init__(self, fixture):
        self.fixture = fixture
        user = auth._create_user('synthetic-' + secrets.token_hex(8) + '@loops.fixture.test', 'member',
                                 'Synthetic loops owner', 'synthetic-loops-password-9')
        self.uid = user['id']
        db.get_db().execute('UPDATE users SET totp_enrolled=1 WHERE id=?', (self.uid,))
        for scope in consent.SCOPES:
            consent.set_consent(self.uid, scope, True, actor_id=self.uid)
        session = sessions.create(self.uid, idle_s=1800, abs_s=43200)
        self.headers = {'Cookie': f"__Host-balm_s={session['id']}", 'X-BALM-CSRF': session['csrf'],
                        'Origin': fixture.settings.public_origin}
        crypto.keyring.for_user(self.uid)

    def get(self, path):
        return self.fixture.client.get(path, headers=self.headers)

    def post(self, path, body=None):
        return self.fixture.client.post(path, json=body, headers=self.headers)

class Production:
    def __init__(self, monkeypatch, **settings):
        self.runtime = Path(tempfile.mkdtemp(prefix='owned-loops-'))
        self.runtime.chmod(0o700)
        key = self.runtime / 'generated-synthetic-master.key'
        key.write_bytes(secrets.token_bytes(32))
        key.chmod(0o400)
        self.settings = Settings(env='prod', data_dir=str(self.runtime / 'data'), master_key_file=str(key),
                                 public_origin='https://loops.fixture.test', ai_base='http://synthetic-ai.invalid:8443',
                                 lit_base='http://synthetic-lit.invalid:8443', ai_key_file='',
                                 ai_allowlist=('synthetic-ai.invalid:8443', 'synthetic-lit.invalid:8443'),
                                 **(settings or SWARM_SERIAL))
        self.transport = Transport()
        transport = self.transport
        original_init = httpx.Client.__init__
        def initialize(client, *args, **kw):
            # Preserve TestClient's real ASGI transport; attach a strict HTTP
            # transport only to actual outbound clients, including .stream().
            if kw.get('transport') is None:
                def handle(request):
                    body = json.loads(request.content) if request.content else None
                    return transport.request(client, request.method, str(request.url), json=body)
                kw['transport'] = httpx.MockTransport(handle)
            return original_init(client, *args, **kw)
        monkeypatch.setattr(httpx.Client, '__init__', initialize)
        self.app = web.create_app(self.settings)
        assert [lane.id for lane in self.app.state.lanes] == lanes.ENABLED and len(lanes.ENABLED) == 21
        assert type(self.app.state.ai) is ai.AIClient and type(self.app.state.lit) is ai.LitClient
        self.client = TestClient(self.app, base_url=self.settings.public_origin)
        self.client.__enter__()
        self.owner = Account(self)

    original_request = httpx.Client.request

    def close(self):
        self.client.__exit__(None, None, None)
        jobs.stop()
        assert not any(thread.is_alive() for thread in jobs._THREADS)
        db.close_all()
        shutil.rmtree(self.runtime)

    def swarm(self, replies: list | None = None, *, question: str = SWARM_QUESTION, **script):
        """Start one swarm run. `replies` scripts the model transport outright (a
        callable receives the record id); otherwise `script` shapes swarm_replies."""
        # A real records item stands behind the timeline entry: a run whose records
        # have nothing to read fails instead of answering from titles.
        from balm.lanes.records import engine as records_engine
        item = records_engine.Store(self.owner.uid, db.get_db(), crypto.keyring.for_user(self.owner.uid)).create_item(
            {'kind': 'problem', 'display': 'SYNTHETIC CANARY: variant has no measured effect.'})
        rid = timeline.emit(self.owner.uid, card='records', kind='note', occurred_at='2026-01-01',
                            title='SYNTHETIC CANARY: variant has no measured effect.', ref_type='records_item', ref_id=item['id'])
        if callable(replies):
            replies = replies(rid)
        elif replies is None:
            replies = swarm_replies(rid, **script)
        self.transport.replies = replies
        response = self.owner.post('/api/swarm/runs', {'question': question, 'records': [str(rid)]})
        assert response.status_code == 201, response.text
        return response.json()['data']['run_id']

    def wait(self, path, active):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            response = self.owner.get(path)
            assert response.status_code == 200, response.text
            value = response.json()['data']
            if value['status'] not in active:
                # Run close precedes the worker's job-row close; wait for both.
                if value.get('job_id'):
                    j = jobs.get(value['job_id'], self.owner.uid)
                    if j.status in {'queued', 'running'}:
                        time.sleep(0.01)
                        continue
                return value
            time.sleep(0.01)
        raise AssertionError('bounded worker wait expired')

@pytest.fixture
def production(monkeypatch):
    fixture = Production(monkeypatch)
    try:
        yield fixture
    finally:
        fixture.close()


@pytest.fixture
def parallel_production(monkeypatch):
    """The same production fixture with the swarm's default limits: three calls
    in flight on each model, three independent write-ups."""
    from balm.core import config
    fixture = Production(monkeypatch, swarm_parallel_chat=config.SWARM_PARALLEL_DEFAULT,
                         swarm_parallel_reason=config.SWARM_PARALLEL_DEFAULT,
                         swarm_referee_runs=config.SWARM_REFEREE_RUNS_DEFAULT)
    try:
        yield fixture
    finally:
        fixture.close()


def pytest_sessionfinish(session, exitstatus):
    """Public code provenance only; never serialize accounts or runtime files."""
    import sys
    target = os.environ.get('LOOPS_IMPORT_REPORT')
    if target:
        names = ('balm.core.ai', 'balm.core.lit_team', 'balm.lanes.litteam.engine',
                 'balm.lanes.litteam.store', 'balm.lanes.swarm.engine.run',
                 'balm.lanes.swarm.engine.claims', 'balm.lanes.swarm.engine.store', 'balm.lanes.swarm.routes')
        origins = {}
        root = Path(__file__).resolve().parents[2]
        for name in names:
            module = sys.modules.get(name)
            module_file = getattr(module, '__file__', None)
            if isinstance(module_file, str):
                path = Path(module_file).resolve()
                origins[name] = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                                 'inside_candidate': path.is_relative_to(root)}
        Path(target).write_text(json.dumps({'exit': exitstatus, 'root': str(root), 'imports': origins}, indent=2) + '\n')
