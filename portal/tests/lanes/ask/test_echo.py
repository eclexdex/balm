from itertools import permutations
from types import SimpleNamespace

from balm.lanes.ask.echo import analyze


TEXT = (
    "The clerk recorded the amber marker beside the notes "
    "from the morning review of the archive register."
)
SHORTER = TEXT.replace("beside the", "beside")


def row(doc, text=TEXT, **changes):
    before, match, after = text.partition("amber")
    return dict(
        doc=doc, date="2025-01-01", before=before, match=match,
        after=after, flags=[], label="unmarked", cut_left=False,
        cut_right=False, card="visit", kind="", title="", href="",
    ) | changes


def separate(a, b):
    result = analyze([a, b])
    assert result["repeated"] == 0
    assert result["near"] == []
    assert [g["members"] for g in result["groups"]] == [[0], [1]]
    assert all(g["kind"] == "single" for g in result["groups"])


def test_empty_and_exact():
    assert analyze([]) == dict(records=0, groups=[], near=[], repeated=0)
    rows = [
        row("x", "Summary: " + TEXT),
        row("z", cut_left=True),
        SimpleNamespace(**row("y", "Detail: " + TEXT.replace(" ", "  "))),
        row("x"),
    ]
    assert analyze(rows) == {
        "records": 3, "repeated": 1, "near": [],
        "groups": [
            {"members": [0, 2, 3], "documents": 2, "kind": "exact"},
            {"members": [1], "documents": 1, "kind": "single"},
        ],
    }


def test_ineligible_and_context_boundaries():
    separate(row("x"), row("x"))
    separate(row("x"), row("x", SHORTER))
    for change in (
        {"label": "family"}, {"label": "historical"},
        {"flags": ["relative"]}, {"cut_left": True}, {"cut_right": True},
        {"label": "unknown"}, {"match": ""}, {"doc": ""},
    ):
        for text in (TEXT, SHORTER):
            separate(row("x"), row("y", text) | change)
    for text in ("The amber marker.", "amber " * 30,
                 "The amber record was reviewed and the note was updated."):
        separate(row("x", text), row("y", text))
    result = analyze([row(""), row(" "), row("x")])
    assert result["records"] == 1
    assert [g["documents"] for g in result["groups"]] == [0, 0, 1]


def test_protected_differences():
    for left, right in (
        ("no marker", "marker"), ("1.5", "15"), ("<5", ">5"),
        ("10/2", "102"), ("left", "right"), ("5 mg", "50 mg"),
        ("mg", "mcg"), ("mL", "ml"), ("marker", "maker"),
    ):
        separate(row("x", TEXT.replace("marker", left)),
                 row("y", TEXT.replace("marker", right)))


def test_permutations_and_nontransitive_near():
    edited = SHORTER.replace("recorded", "documented")
    rows = [row("x"), row("y", SHORTER), row("z", edited), row("y")]
    for order in permutations(range(4)):
        result = analyze([rows[i] for i in order])
        pos = order.index
        expected = sorted([sorted([pos(0), pos(3)]), [pos(1)], [pos(2)]])
        assert [g["members"] for g in result["groups"]] == expected
        assert result["records"] == 3 and result["repeated"] == 1
        edges = sorted(tuple(sorted((pos(a), pos(b))))
                       for a, b in ((0, 1), (1, 2)))
        assert [(p["a"], p["b"]) for p in result["near"]] == edges
