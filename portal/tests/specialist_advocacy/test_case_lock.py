"""Deterministic real-SQL schedule: human halt commits after read, before write lock."""
from contextlib import contextmanager
import pytest
from balm.core import crypto, db
from balm.lanes.case import engine
from .test_boundaries import data, new_case


@pytest.mark.parametrize('operation', ['meta', 'step', 'link_add', 'link_delete', 'note_add', 'note_flag', 'note_delete', 'sheet_save', 'sheet_release', 'status',
    # the case runtime's writes (2026-11-10) keep the same rule: a halt that lands first wins
    'step_hand_back', 'sheet_update', 'state_save', 'event_add'])
def test_human_halt_between_read_and_write_lock_cannot_be_waived(production, monkeypatch, operation):
    member = production.member()
    case = new_case(member)
    con = db.get_db()
    store = engine.Store(member.uid, con, crypto.keyring.for_user(member.uid))
    note = store.add_note(case['id'], 'SYNTHETIC preexisting concern', False)
    link = store.add_link(case['id'], 5, 'blob', 'synthetic-opaque-ref', 'Synthetic label')
    sheet = store.save_sheet(case['id'], {'questions': ['Synthetic source question']})
    real_tx = db.tx
    intervened = False
    before = {}

    @contextmanager
    def at_lock(target=None):
        nonlocal intervened, before
        if target is con and not intervened:
            intervened = True
            # This is a real committed intervening status transition, not a fake
            # query result; writer already read active. No threads/sleep needed.
            store.set_status(case['id'], 'halted', 'Human holds this case')
            for table in ('case_cases', 'case_steps', 'case_links', 'case_notes', 'case_sheets'):
                before[table] = [tuple(row) for row in con.execute(f'SELECT * FROM {table} WHERE user_id=? ORDER BY id', (member.uid,))]
        with real_tx(target) as connection:
            yield connection

    calls = {
        'meta': lambda: store.update_meta(case['id'], title='SYNTHETIC late title'),
        'step': lambda: store.set_step(case['id'], 5, 'done', 'SYNTHETIC late conclusion'),
        'link_add': lambda: store.add_link(case['id'], 5, 'blob', 'late-synthetic-ref', 'Late'),
        'link_delete': lambda: store.delete_link(link['id']),
        'note_add': lambda: store.add_note(case['id'], 'SYNTHETIC late note', True),
        'note_flag': lambda: store.set_note_on_sheet(note['id'], True),
        'note_delete': lambda: store.delete_note(note['id']),
        'sheet_save': lambda: store.save_sheet(case['id'], {'questions': ['SYNTHETIC late draft']}),
        'sheet_release': lambda: store.release_sheet(sheet['id']),
        'status': lambda: store.set_status(case['id'], 'gate'),
        'step_hand_back': lambda: store.set_step(case['id'], 5, 'todo', None, manual=False),
        'sheet_update': lambda: store.update_sheet(sheet['id'], {'questions': ['SYNTHETIC late edit']}),
        'state_save': lambda: store.save_state(case['id'], {'question': 'SYNTHETIC late question'}),
        'event_add': lambda: store.add_event(case['id'], 'plan_approved', 'SYNTHETIC late history line'),
    }
    monkeypatch.setattr(db, 'tx', at_lock)
    with pytest.raises(engine.TransitionError):
        calls[operation]()
    assert intervened
    assert store.get(case['id'])['status'] == 'halted'
    for table, rows in before.items():
        assert [tuple(row) for row in con.execute(f'SELECT * FROM {table} WHERE user_id=? ORDER BY id', (member.uid,))] == rows, 'late writer modified halted case'
