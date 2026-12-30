"""Read-only runtime adapter. An outage/malformed/truncated response is never zero cases."""
from __future__ import annotations
import re
from datetime import datetime
from typing import Literal
import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

STATUS_LABELS = {
    'intake': ('Your case was opened', 'No review has run yet.'),
    'consent_pending': ('Waiting for your permission', 'Review cannot start until permission is recorded.'),
    'ready': ('Ready for review', 'Your case is in the queue. Review has not started yet.'),
    'running': ('Review is underway', 'The review service reports that work is running.'),
    'awaiting_human': ('Waiting for a person to review', 'A person needs to check the next step.'),
    'halted_flagged': ('Review is paused', 'A concern needs attention before work can continue.'),
    'resolved': ('Review finished', 'The review service marked this case complete. This is not a diagnosis.'),
    'revoked': ('Permission withdrawn', 'This case is marked as withdrawn.'),
}
class Case(BaseModel):
    model_config = ConfigDict(extra='ignore')
    case_id: str = Field(pattern=r'^BS-\d{8}-[0-9a-fA-F]{4}$')
    created_ts: datetime
    status: Literal['intake','consent_pending','ready','running','awaiting_human','halted_flagged','resolved','revoked']
    patient_ref: str = Field(pattern=r'^Patient/[A-Za-z0-9.-]+$')
    consent_id: str | None
    interview_id: str | None
    questionnaire_response_refs: list[str]
    observation_refs: list[str]
    document_refs: list[str]
    phase: str | None
    fsm_chain_head: str | None = Field(pattern=r'^[0-9a-f]{64}$')
    updated_ts: datetime

class RuntimeUnavailable(Exception):
    pass

class Runtime:
    def __init__(self, token='', transport=None):
        self.client = httpx.Client(base_url='http://127.0.0.1:18911', timeout=8,
            trust_env=False, follow_redirects=False, transport=transport,
            headers={'Authorization': 'Bearer ' + token} if token else {})

    def cases(self, patient_ref):
        try:
            r = self.client.get('/cases')
            r.raise_for_status()
            body = r.json()
            if isinstance(body, list):
                rows = body
            elif isinstance(body, dict) and isinstance(body.get('cases'), list):
                rows = body['cases']
                if body.get('has_more') or body.get('next') or body.get('next_cursor'):
                    raise ValueError('Unspecified pagination')
                for key in ('total', 'count', 'case_count'):
                    if key in body and body[key] != len(rows):
                        raise ValueError('Incomplete runtime response')
            else:
                raise ValueError('Undocumented runtime response')
            if any(not isinstance(x, dict) or not isinstance(x.get('patient_ref'), str) for x in rows):
                raise ValueError('Invalid case ownership')
            # Never send another subject's data to the browser, even if upstream ignores filtering.
            cases = [Case.model_validate(x) for x in rows if x['patient_ref'] == patient_ref]
            if len({x.case_id for x in cases}) != len(cases):
                raise ValueError('Duplicate cases')
            for case in cases:
                if case.created_ts.tzinfo is None or case.updated_ts.tzinfo is None or case.updated_ts < case.created_ts:
                    raise ValueError('Invalid timeline timestamps')
            cases.sort(key=lambda c: (c.created_ts, c.case_id), reverse=True)
            return [self.render(c) for c in cases]
        except (httpx.HTTPError, ValueError, ValidationError, TypeError) as e:
            raise RuntimeUnavailable() from e

    @staticmethod
    def render(case):
        label, notice = STATUS_LABELS[case.status]
        created = case.created_ts.isoformat()
        updated = case.updated_ts.isoformat()
        events = [{'ts': created, 'label': 'Your case was opened'}]
        if case.status != 'intake':
            events.append({'ts': updated, 'label': label})
        return {'case_id': case.case_id, 'status': case.status, 'label': label, 'notice': notice,
                'created_ts': created, 'updated_ts': updated, 'timeline': events}
