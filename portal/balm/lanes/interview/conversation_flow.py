"""balm.lanes.interview.conversation_flow — the adaptive private-conversation
reducer (CONTRACT §8, ported from the approved offline pilot flow.py).

Synthetic-input only. Nothing here stores, sends or selects: proposals stay
unselected until the member explicitly chooses, and spoken content is data to
propose, never an instruction to act on. Pure functions over the question
agenda; no db, no request, no network, no clock reads.
"""
from __future__ import annotations

import re

from balm.core.onboard_voice import draft_entries, emergency_notice

ASK = {'goal': 'What would you most like help keeping track of?',
       'change': 'What has changed since we last spoke?',
       'follow': 'There is an open question from last time. Has anything changed?',
       'conditions': 'Which health concerns or allergies should we discuss?',
       'medications': 'Which medicines would you like to mention, if any?',
       'clarify': 'What do you know for sure? It is fine to leave the rest unresolved.',
       'history': 'Any visit, result or past event you want to remember?',
       'next': 'What should we ask about next time?',
       'style': 'Would you prefer plain or clinical language? You can skip this.',
       'focus': 'Which card would you like first: Records or Medications?',
       'review': 'Here is what I understood. Nothing is selected or saved yet.'}


def opening(mode, prior):
    if mode not in ('welcome', 'checkin'):
        raise ValueError('mode')
    q = 'goal' if mode == 'welcome' else ('follow' if prior else 'change')
    return q, ASK[q]


def agenda(mode, prior):
    first = opening(mode, prior)[0]
    more = (['conditions', 'medications', 'history'] if mode == 'welcome'
            else (['change'] if prior else []))
    return [first, *more, 'next', 'style', 'focus', 'review']


def branch(q, words):
    if q == 'change' and re.search(r'\b(medication|medicine|dose|prescription)s?\b', words, re.I):
        return ['medications']
    if q in ('medications', 'conditions', 'history') and re.search(
            r'\b(unsure|think|maybe|not sure|probably)\b', words, re.I):
        return ['clarify']
    return []


def propose(q, words, turn, when):
    s = words.strip()
    if not s or s.casefold() in ('skip', 'none', 'no change', 'no changes'):
        return []
    if q in ('style', 'focus'):
        options = {'style': {'plain': 'plain', 'clinical': 'clinical'},
                   'focus': {'records': 'records', 'medications': 'meds'}}
        v = options[q].get(s.casefold().rstrip('.'))
        pairs = [(q, v)] if v else []
    elif q == 'follow' and s.casefold().rstrip('.') == 'resolved':
        pairs = [('resolve', 'Close the previous follow-up')]
    elif q in ('medications', 'conditions', 'history'):
        qualifier = re.search(
            r"\b(my (?:father|dad|mother|mom|parent|sister|brother|son|daughter|child|"
            r"wife|husband|partner|grand\w+)|family history|they|he|she|stopped|"
            r"discontinued|no longer|never took|don['’]t take|not taking|used to take)\b",
            s, re.I)
        if branch(q, s) or qualifier:
            pairs = [('unresolved', s)]
        else:
            pairs = [(d['kind'], d['text']) for d in draft_entries({q: s}, [q])]
    else:
        pairs = [(q, s)]
    return [dict(id=f'{turn}:{i}', kind=k, value=v, source=s, who='member',
                 selected=False, when=when, question=q) for i, (k, v) in enumerate(pairs)]


def choose(items, choices):
    if not isinstance(choices, dict) or set(choices) - {p['id'] for p in items}:
        raise ValueError('unknown proposal')
    out = []
    for p in items:
        pair = choices.get(p['id'], ['defer', ''])
        if not isinstance(pair, list) or len(pair) != 2 or not all(isinstance(x, str) for x in pair):
            raise ValueError('decision')
        op, replacement = pair
        if op not in ('keep', 'edit', 'reject', 'defer') or (op != 'edit' and replacement):
            raise ValueError('decision')
        if op in ('reject', 'defer'):
            continue
        value = replacement.strip() if op == 'edit' else p['value']
        if p['kind'] == 'resolve' and op != 'keep':
            raise ValueError('confirm resolution separately')
        if not value or len(value) > 400 or not value.isprintable() or emergency_notice(value):
            raise ValueError('review wording')
        allowed = {'style': ('plain', 'clinical'), 'focus': ('records', 'meds')}
        if p['kind'] in allowed and value not in allowed[p['kind']]:
            raise ValueError('unsupported preference')
        out.append({**p, 'value': value, 'edited': op == 'edit'})
    return out