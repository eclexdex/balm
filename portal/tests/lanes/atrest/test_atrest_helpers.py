"""balm.lanes.atrest: the shared pieces behave as the lanes rely on.

  * ordered() gives exactly the order SQLite's ORDER BY gives (checked against
    SQLite itself on random rows: NULLs, numbers, text, ties, mixed directions);
  * a tag is keyed, per field, and empty for no value;
  * open_facts() fails closed: another row's, another person's or no sealed
    value is an error, never an answer;
  * the keyring hands the backfill an EXISTING key only.
"""
from __future__ import annotations

import os
import random
import sqlite3

import pytest

from balm.core import crypto, db
from balm.lanes import atrest
from balm.testing import make_harness


@pytest.fixture(scope="module")
def harness():
    h = make_harness(lanes=[])
    yield h
    h.close()


def _random_rows(rng, n):
    days = [None, "", "2026-01-01", "2026-01-01T10:00:00+00:00", "2025-12-31", "2026-01-02", "1999-07-07"]
    return [(i, rng.choice(days), rng.choice([None, 1, 2, 2, 10, 1e9]), f"2026-0{rng.randint(1, 3)}-01")
            for i in range(n)]


@pytest.mark.parametrize("order_sql,keys", [
    ("d DESC, id DESC", [(lambda r: r[1], "desc"), (lambda r: r[0], "desc")]),
    ("d ASC, c ASC, id", [(lambda r: r[1], "asc"), (lambda r: r[3], "asc"), (lambda r: r[0], "asc")]),
    ("d DESC, c DESC, id", [(lambda r: r[1], "desc"), (lambda r: r[3], "desc"), (lambda r: r[0], "asc")]),
    ("COALESCE(d, c) DESC, id DESC",
     [(lambda r: r[1] if r[1] is not None else r[3], "desc"), (lambda r: r[0], "desc")]),
    ("COALESCE(d,'') DESC, c DESC, id",
     [(lambda r: r[1] if r[1] is not None else "", "desc"), (lambda r: r[3], "desc"), (lambda r: r[0], "asc")]),
    ("COALESCE(n, 1e9), c, id",
     [(lambda r: r[2] if r[2] is not None else 1e9, "asc"), (lambda r: r[3], "asc"), (lambda r: r[0], "asc")]),
    ("n DESC, d ASC, id DESC", [(lambda r: r[2], "desc"), (lambda r: r[1], "asc"), (lambda r: r[0], "desc")]),
])
def test_ordered_is_sqlite_order(order_sql, keys):
    rng = random.Random(order_sql)
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, d TEXT, n, c TEXT)")
    for _ in range(20):
        rows = _random_rows(rng, 60)
        con.execute("DELETE FROM t")
        con.executemany("INSERT INTO t VALUES(?,?,?,?)", rows)
        want = [r[0] for r in con.execute(f"SELECT id FROM t ORDER BY {order_sql}")]
        shuffled = rows[:]
        rng.shuffle(shuffled)
        assert [r[0] for r in atrest.ordered(shuffled, *keys)] == want


def test_ordered_refuses_an_unknown_direction():
    with pytest.raises(ValueError):
        atrest.ordered([1, 2], (lambda r: r, "down"))


def test_tags_are_keyed_per_field_and_empty_for_nothing():
    key_a, key_b = os.urandom(32), os.urandom(32)
    tag = atrest.tag(key_a, "group", "glu_serum")
    assert isinstance(tag, bytes) and len(tag) == 16
    assert tag == atrest.tag(key_a, "group", "glu_serum")            # the same value is found again
    assert tag != atrest.tag(key_b, "group", "glu_serum")            # another person's key
    assert tag != atrest.tag(key_a, "study_uid", "glu_serum")        # another field
    assert tag != atrest.tag(key_a, "group", "glu_serun")
    assert atrest.tag(key_a, "group", None) is None and atrest.tag(key_a, "group", "") is None
    with pytest.raises(atrest.SealedRowError):
        atrest.tag(b"short", "group", "x")
    # the construction Genomics uses, byte for byte
    from balm.lanes.genomics.engine import storage
    assert tag == storage.tag(key_a, "group", "glu_serum")


def test_open_facts_fails_closed(harness):
    a, b = harness.login("member"), harness.login("member")
    ka, kb = crypto.keyring.for_user(a.user["id"]), crypto.keyring.for_user(b.user["id"])
    blob = atrest.seal(ka, "visit", "visits", a.user["id"], "row1", {"visit_date": "2026-01-01"})
    assert atrest.open_facts(ka, "visit", "visits", a.user["id"], "row1", blob) == {"visit_date": "2026-01-01"}
    for args in ((ka, "visit", "visits", a.user["id"], "row2", blob),        # another row
                 (ka, "visit", "followups", a.user["id"], "row1", blob),     # another table
                 (ka, "meds", "visits", a.user["id"], "row1", blob),         # another lane
                 (kb, "visit", "visits", a.user["id"], "row1", blob),        # another person's key
                 (ka, "visit", "visits", b.user["id"], "row1", blob),        # another owner
                 (ka, "visit", "visits", a.user["id"], "row1", None),        # nothing sealed
                 (ka, "visit", "visits", a.user["id"], "row1", b""),
                 (None, "visit", "visits", a.user["id"], "row1", blob)):
        with pytest.raises(atrest.SealedRowError):
            atrest.open_facts(*args)
    not_an_object = ka.seal_json(["2026-01-01"], atrest.aad("visit", "visits", a.user["id"], "row1"))
    with pytest.raises(atrest.SealedRowError):
        atrest.open_facts(ka, "visit", "visits", a.user["id"], "row1", not_an_object)
    with pytest.raises(atrest.SealedRowError):
        atrest.seal(None, "visit", "visits", a.user["id"], "row1", {})


def test_the_keyring_gives_a_backfill_only_a_key_that_exists(harness):
    con = db.get_db()
    ac = harness.login("member")
    uid = ac.user["id"]
    key = crypto.keyring.for_user(uid)
    sealed = key.seal(b"synthetic", "probe")
    assert crypto.keyring.existing(uid).open(sealed, "probe") == b"synthetic"
    # a disabled account: new writes are refused, the stored key is still found
    con.execute("UPDATE users SET disabled=1 WHERE id=?", (uid,))
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.for_user(uid)
    assert crypto.keyring.existing(uid).open(sealed, "probe") == b"synthetic"
    con.execute("UPDATE users SET disabled=0 WHERE id=?", (uid,))
    # an account with no key: none is made
    fresh = harness.login("member")
    con.execute("DELETE FROM user_keys WHERE user_id=?", (fresh.user["id"],))
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.existing(fresh.user["id"])
    assert not crypto.keyring.has_key(fresh.user["id"])
    # a deleted account, and an account that never was
    crypto.keyring.shred(uid)
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.existing(uid)
    with pytest.raises(crypto.KeyShredded):
        crypto.keyring.existing("nobody")


def test_index_key_is_per_person_and_not_made_for_a_dead_account(harness):
    con = db.get_db()
    con.execute("CREATE TABLE IF NOT EXISTS probe_secrets(user_id TEXT PRIMARY KEY, index_key_enc BLOB NOT NULL)")
    a, b = harness.login("member"), harness.login("member")
    ka, kb = crypto.keyring.for_user(a.user["id"]), crypto.keyring.for_user(b.user["id"])
    first = atrest.index_key(con, ka, a.user["id"], "probe")
    assert first == atrest.index_key(con, ka, a.user["id"], "probe") and len(first) == 32
    assert first != atrest.index_key(con, kb, b.user["id"], "probe")
    stored = con.execute("SELECT index_key_enc FROM probe_secrets WHERE user_id=?", (a.user["id"],)).fetchone()[0]
    assert first not in bytes(stored), "the tag key is itself sealed"
    with pytest.raises(atrest.SealedRowError):
        atrest.index_key(con, kb, a.user["id"], "probe")     # another person's key cannot open it
    c = harness.login("member")
    kc = crypto.keyring.for_user(c.user["id"])
    con.execute("UPDATE users SET disabled=1 WHERE id=?", (c.user["id"],))
    with pytest.raises(crypto.KeyShredded):
        atrest.index_key(con, kc, c.user["id"], "probe")
    assert con.execute("SELECT COUNT(*) FROM probe_secrets WHERE user_id=?", (c.user["id"],)).fetchone()[0] == 0
    assert len(atrest.index_key(con, kc, c.user["id"], "probe", active_only=False)) == 32   # the backfill's path
    with pytest.raises(ValueError):
        atrest.index_key(con, ka, a.user["id"], "probe; DROP TABLE users")
