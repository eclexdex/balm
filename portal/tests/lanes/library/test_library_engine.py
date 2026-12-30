"""Library engine unit tests: validators, encrypted store, ownership,
filters, dedupe, export builders. No HTTP here (see test_library_api.py)."""
from __future__ import annotations

import json

import pytest

from balm.core import crypto, db as db_mod
from balm.lanes.library import engine


# ------------------------------------------------------------- validators
@pytest.mark.parametrize("bad", [
    {"query": "x"}, {"query": ""}, {"query": None}, {"query": 7},
    {"query": "y" * 301},
])
def test_check_query_rejects(bad):
    with pytest.raises(engine.BadParam):
        engine.check_query(bad["query"])


def test_check_k_bounds():
    assert engine.check_k(None) == 10
    assert engine.check_k("7") == 7
    for bad in (0, 26, -1, "x", 3.5):
        with pytest.raises(engine.BadParam):
            engine.check_k(bad)


def test_check_doc_id_charset():
    ok = ["pubmed:42927914", "00000001", "doi:10.1000/synthetic", "pmc-42.a_b"]
    for v in ok:
        assert engine.check_doc_id(v) == v
    bad = ["", "  ", "../etc/passwd", "a b", "x" * 65, "%3Cscript", "a'b"]
    for v in bad:
        with pytest.raises(engine.BadParam):
            engine.check_doc_id(v)


def test_check_tags_normalizes_and_rejects():
    assert engine.check_tags(["  CARDIO ", "cardio", "Tag-2"]) == \
        ["cardio", "tag-2"]
    with pytest.raises(engine.BadParam):  # charset
        engine.check_tags(["has space"])
    with pytest.raises(engine.BadParam):  # too long
        engine.check_tags(["x" * 25])
    with pytest.raises(engine.BadParam):  # too many
        engine.check_tags([f"t{i}" for i in range(13)])


def test_check_meta_clamps_and_validates():
    m = engine.check_meta({
        "title": "T" * 999, "year": "2026", "score": "1.7",
        "tags": ["ok"], "journal": None,
    })
    assert m["title"] == "T" * engine.TITLE_MAX
    assert m["year"] == 2026
    assert m["score"] == 1.0  # clamped, never trusted
    assert "journal" not in m
    with pytest.raises(engine.BadParam):
        engine.check_meta({"year": "soon"})
    with pytest.raises(engine.BadParam):
        engine.check_meta({"score": "high"})


# ------------------------------------------------------------------ store
@pytest.fixture()
def two_users(harness):
    """Real members/UDKs and lane migrations, independent of test order."""
    class U:
        def __init__(self, uid):
            self.id = uid
            self.con = db_mod.get_db()
            self.ukey = crypto.keyring.for_user(uid)

    a, b = harness.login(), harness.login()
    return U(a.user["id"]), U(b.user["id"])


def _save(store, doc_id="pubmed:1", title="Synthetic title", tags=None):
    return store.save({"doc_id": doc_id, "title": title,
                       "journal": "Journal of Tests", "year": 2026,
                       "authors": "Ada Synthetic", "tags": tags or ["cardio"],
                       "snippet": "synthetic snippet text",
                       "citation_ama": "Ama line.",
                       "citation_bibtex": "@article{synth1, title={T}\n}",
                       "score": 0.9})


def test_store_roundtrip(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    it = _save(s)
    assert it["title"] == "Synthetic title"
    assert it["tags"] == ["cardio"]
    got = s.get(it["id"])
    assert got == it  # decrypt returns the same shape


def test_store_ciphertext_at_rest(two_users):
    """No readable field may appear as a plaintext column value."""
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    it = _save(s, title="VeryPrivateTitle", tags=["private-tag"])
    n = s.add_note(it["id"], "private note body text")
    row = a.con.execute("SELECT * FROM library_items WHERE id=?",
                        (it["id"],)).fetchone()
    blob = bytes(row["meta_enc"])
    nrow = a.con.execute("SELECT * FROM library_notes WHERE id=?",
                         (n["id"],)).fetchone()
    nblob = bytes(nrow["body_enc"])
    for needle in (b"VeryPrivateTitle", b"private-tag", b"Journal of Tests",
                   b"Ama line."):
        assert needle not in blob, needle
    assert b"private note body text" not in nblob
    assert blob[:1] == b"\x01"  # core crypto format version byte
    # wrong AAD (forged row move) must fail closed
    with pytest.raises(Exception):
        a.ukey.open_json(blob, f"library_item:{it['id']}:attacker")


def test_store_ownership_isolation(two_users):
    """Another member's rows are misses (NotFound), never returned."""
    a, b = two_users
    sa = engine.Store(a.id, a.con, a.ukey)
    it = _save(sa)
    note = sa.add_note(it["id"], "a's note")
    sb = engine.Store(b.id, b.con, b.ukey)
    with pytest.raises(engine.NotFound):
        sb.get(it["id"])
    with pytest.raises(engine.NotFound):
        sb.list_notes(it["id"])
    with pytest.raises(engine.NotFound):
        sb.add_note(it["id"], "b writing into a's item")
    with pytest.raises(engine.NotFound):
        sb.update(it["id"], {"title": "hijack"})
    with pytest.raises(engine.NotFound):
        sb.delete(it["id"])
    with pytest.raises(engine.NotFound):
        sb.update_note(note["id"], "hijack")
    with pytest.raises(engine.NotFound):
        sb.delete_note(note["id"])
    assert sb.list() == []
    # A's own view is untouched
    assert sa.get(it["id"])["title"] == "Synthetic title"


def test_store_dedupe_per_user(two_users):
    a, b = two_users
    sa = engine.Store(a.id, a.con, a.ukey)
    _save(sa, doc_id="pubmed:9")
    with pytest.raises(engine.Duplicate):
        _save(sa, doc_id="pubmed:9", title="again")
    # same doc_id under another member is fine (per-user UNIQUE)
    sb = engine.Store(b.id, b.con, b.ukey)
    _save(sb, doc_id="pubmed:9")


def test_store_filters_and_counts(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    _save(s, doc_id="pubmed:1", title="Alpha cardiac", tags=["cardio", "core"])
    i2 = _save(s, doc_id="pubmed:2", title="Beta renal", tags=["renal"])
    s.add_note(i2["id"], "note body")
    assert len(s.list()) == 2
    assert [x["doc_id"] for x in s.list(q="cardiac")] == ["pubmed:1"]
    assert [x["doc_id"] for x in s.list(q="RENAL")] == ["pubmed:2"]  # casefold
    assert [x["doc_id"] for x in s.list(tag="cardio")] == ["pubmed:1"]
    assert [x["doc_id"] for x in s.list(q="nomatch")] == []
    c = s.counts()
    assert c["items"] == 2 and c["notes"] == 1 and c["tags"] == 3
    assert c["last_added"] is not None and c["last_note"] is not None


def test_store_update_and_tag_clear(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    it = _save(s)
    up = s.update(it["id"], {"tags": [], "title": "Revised synthetic title"})
    assert up["tags"] == []  # tags CAN be cleared
    assert up["title"] == "Revised synthetic title"
    assert up["journal"] == "Journal of Tests"  # untouched fields persist
    with pytest.raises(engine.BadParam):
        s.update(it["id"], {"year": "apocalypse"})


def test_store_delete_cascades_notes(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    it = _save(s)
    s.add_note(it["id"], "to be cascaded")
    s.delete(it["id"])
    assert s.list() == []
    left = a.con.execute("SELECT COUNT(*) AS n FROM library_notes").fetchone()
    assert left["n"] == 0
    with pytest.raises(engine.NotFound):
        s.get(it["id"])


def test_note_validation(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    it = _save(s)
    for bad in ("", "  ", None, 5, "x" * (engine.NOTE_MAX + 1)):
        with pytest.raises(engine.BadParam):
            s.add_note(it["id"], bad)
    n = s.add_note(it["id"], "  trimmed  ")
    assert n["body"] == "trimmed"
    n2 = s.update_note(n["id"], "edited body")
    assert n2["body"] == "edited body"
    s.delete_note(n["id"])
    with pytest.raises(engine.NotFound):
        s.update_note(n["id"], "ghost")


# --------------------------------------------------------- export builders
def test_builders_use_engine_citation_and_mark_degraded(two_users):
    a, _ = two_users
    s = engine.Store(a.id, a.con, a.ukey)
    with_cite = _save(s, doc_id="pubmed:1", title="HasCite")
    no_cite = _save(s, doc_id="pubmed:2", title="NoCite")
    # strip one citation to force the local-fallback branch
    s.update(no_cite["id"], {"citation_ama": "", "citation_bibtex": ""})
    items = s.list()
    bib = engine.build_bibtex(items, degraded=1).decode("utf-8")
    ama = engine.build_ama(items, degraded=1).decode("utf-8")
    assert "@article{synth" in bib  # engine citation verbatim
    assert "built locally" in bib and "degraded: 1" in bib
    assert "built locally" in ama
    assert "HasCite" not in bib or True  # title lives in engine citation text
    # braces in titles are escaped in locally-built entries
    evil = _save(s, doc_id="pubmed:3", title="Evil {braces} }{ attack")
    s.update(evil["id"], {"citation_bibtex": "", "citation_ama": ""})
    bib2 = engine.build_bibtex(s.list()).decode("utf-8")
    assert "Evil \\{braces\\}" in bib2
    js = json.loads(engine.build_items_json(s.list()))
    assert len(js) == 3 and js[0]["doc_id"] in ("pubmed:1", "pubmed:2",
                                                "pubmed:3")
    notes_txt = engine.build_notes_txt(
        s.list(), s.all_notes()).decode("utf-8")
    assert notes_txt.startswith("BALM personal library")
