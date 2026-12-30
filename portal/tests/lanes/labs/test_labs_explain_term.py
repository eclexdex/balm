"""The literature search of a lab explanation is built from the term the route
hands the engine (the analyte table's own name), never from the fact.

A fact's name can be the label printed on a report, or what a person typed:
it can hold a name, a date, a record number. The engine used to build the
search from it. It now searches only for a `literature_term` that is a name in
the analyte table, and for nothing when there is none.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from balm.lanes.labs.engine import analytes, explain

LABEL = "Zzrombulin for Jane Synthetic 1960-01-02 record 0012345"


class _Lit:
    def __init__(self):
        self.calls = []

    def search(self, query, **kw):
        self.calls.append({"query": query, **kw})
        return [SimpleNamespace(pmid="00000001", title="Synthetic", journal="J", year=2026, snippet="s")]


def _rc(lit):
    ai = SimpleNamespace(chat=lambda *a, **k: SimpleNamespace(text="synthetic draft", model="synthetic"))
    return SimpleNamespace(consent=SimpleNamespace(require=lambda scope: None), ai=ai, lit=lit,
                           user=SimpleNamespace(id="u_0123456789abcdef"), audit=lambda *a, **k: None)


def _payload(**over):
    fact = {"name": LABEL, "name_raw": LABEL, "canonical_value": 42, "canonical_unit": "mg/dL",
            "range_text": "1-9", "flag": "H", "fact_id": "f_0123456789abcdef0123"}
    fact.update(over)
    return fact


def test_with_no_term_nothing_is_searched_whatever_the_fact_says():
    lit = _Lit()
    out = explain.explain_fact(_rc(lit), _payload())
    assert lit.calls == [] and out["citations"] == []
    assert out["analyte"] == LABEL and out["ai_draft"] is True      # the draft itself is unchanged


def test_the_search_is_the_fixed_sentence_around_the_table_name():
    name = sorted(explain.table_names())[0]
    lit = _Lit()
    out = explain.explain_fact(_rc(lit), _payload(), literature_term=name)
    (call,) = lit.calls
    assert call["query"] == f"{name} reference range clinical significance"
    assert call["purpose"] == "labs.explain" and call["k"] == 4
    for part in LABEL.split() + ["42", "mg/dL", "1-9", "f_0123456789abcdef0123"]:
        assert part not in call["query"], part
    assert len(out["citations"]) == 1


@pytest.mark.parametrize("term", [LABEL, "", "Glucose; Jane Synthetic", 7, "glucose reference"])
def test_a_term_that_is_not_a_name_in_the_table_is_not_searched(term):
    assert term not in explain.table_names()
    lit = _Lit()
    out = explain.explain_fact(_rc(lit), _payload(), literature_term=term)
    assert lit.calls == [] and out["citations"] == []


def test_the_table_names_are_the_tables_own():
    names = explain.table_names()
    assert len(names) >= 20
    assert all(any(e.display.split("[")[0].strip() == n for e in analytes.BY_KEY.values()) for n in names)
