from copy import deepcopy

import pytest
from balm.lanes.ask.echo import analyze

TEXT = ("On 2025-03-12 the 2.5 mg patch on the left arm was still in place "
        "after less than 6 hours of wear.")


def note(i, text=TEXT, **fields):
    before, match, after = text.partition("patch")
    row = dict(doc=f"opaque-local-ZX-{i:03d}", date="", before=before,
               match=match, after=after, flags=[], label="unmarked",
               cut_left=False, cut_right=False, card="visit", kind="note",
               title="Wear log", href=f"#passage-{i}")
    row.update(fields)
    return row


def check(rows):
    saved = deepcopy(rows)
    out = analyze(rows)
    assert rows == saved
    assert set(out) == {"records", "groups", "near", "repeated"}
    groups, edges = out["groups"], out["near"]
    assert isinstance(groups, list) and isinstance(edges, list)
    docs = [r.get("doc") for r in rows]
    assert all(not d or d not in repr(out) for d in docs)
    n = len(rows)

    def count(value, ids):
        known = len({d for d in ids if d})
        assert type(value) is int and known <= value <= known + sum(not d for d in ids)

    count(out["records"], docs)
    parts = []
    for g in groups:
        assert set(g) == {"members", "documents", "kind"}
        m = g["members"]
        assert isinstance(m, list) and m
        assert all(type(i) is int and 0 <= i < n for i in m)
        assert m == sorted(m)
        assert g["kind"] == ("exact" if len(m) > 1 else "single")
        count(g["documents"], [docs[i] for i in m])
        parts.append(m)
    assert sorted(i for m in parts for i in m) == list(range(n))
    assert parts == sorted(parts)
    assert type(out["repeated"]) is int
    assert out["repeated"] == sum(g["documents"] > 1 for g in groups)
    assert len(edges) <= n * (n - 1) // 2
    seen = set()
    for edge in edges:
        assert set(edge) == {"a", "b"}
        a, b = edge["a"], edge["b"]
        assert all(type(i) is int and 0 <= i < n for i in (a, b))
        pair = tuple(sorted((a, b)))
        assert a != b and pair not in seen
        seen.add(pair)
    return parts


def test_records_and_mentions():
    assert check([note(i, date=f"2025-04-0{3-i}") for i in range(3)]) == [[0, 1, 2]]
    assert check([note(0), note(0), note(1), note(2)]) == [[0, 1, 2, 3]]
    check([note(0), note(0)])


@pytest.mark.parametrize("old,new", [
    ("2025-03-12", "2025-03-13"), ("2.5", "5"), ("2.5", "25"),
    ("2.5", "2.05"), ("left", "right"), ("still in place", "already detached"),
    ("was still", "was not"), ("less than", "greater than"), ("<", ">"),
    ("the 2.5", "a family member's 2.5"),
])
def test_contrast(old, new):
    text = TEXT.replace("less than", "<") if old == "<" else TEXT
    assert check([note(0, text), note(1, text.replace(old, new))]) == [[0], [1]]


@pytest.mark.parametrize("change", [{"flags": ["possible"]}, {"label": "family"},
                                    {"label": "negated"}, {"label": "historical"}])
def test_context(change):
    assert check([note(0), note(1, **change)]) == [[0], [1]]


def test_ineligible():
    rows = [note(0), note(1, cut_left=True), note(2, cut_left=True),
            note(3, cut_right=True), note(4, cut_right=True),
            note(5, doc=""), note(6, doc=""), note(7), note(8)]
    for row in rows[-2:]:
        row.pop("doc")
    assert check(rows) == [[i] for i in range(len(rows))]
    assert check([note(i, "patch unchanged.") for i in range(3)]) == [[0], [1], [2]]

def test_no_transitive_exact():
    b = TEXT.replace("left", "right")
    c = b.replace("2.5", "25")
    assert check([note(0), note(1, b), note(2, c), note(3, b), note(4)]) == [[0, 4], [1, 3], [2]]

@pytest.mark.parametrize("n", [0, 1, 80])
def test_bounds(n):
    check([note(i, TEXT.replace("6 hours", f"{i + 10} minutes")) for i in range(n)])
