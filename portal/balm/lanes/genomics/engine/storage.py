"""Sealed per-user genomics storage and additive legacy backfill.

Legacy columns remain for schema compatibility but are never populated by new
writes. Search uses per-user keyed, purpose-separated equality tags (128-bit
HMAC); no genomic coordinates, calls or labels are stored in clear. Tags leak
only equality within one user's field, not a public dictionary or cross-user
linkage. The index key itself is sealed by the existing UDK.
"""
from __future__ import annotations

import hmac
import json
import secrets

from balm.core import crypto, db

VARIANT_FIELDS = ("chrom", "pos", "ref", "alt", "rsid", "gene", "hgvs_c", "hgvs_p",
                  "zygosity", "phased", "genotype", "significance", "impact",
                  "consequence", "vaf", "depth", "symbolic", "filter", "annotation")
TAG_FIELDS = ("gene", "zygosity", "impact", "significance")

MIGRATION = """
ALTER TABLE genomics_files ADD COLUMN payload_enc BLOB;
ALTER TABLE genomics_variants ADD COLUMN payload_enc BLOB;
ALTER TABLE genomics_variants ADD COLUMN gene_tag BLOB;
ALTER TABLE genomics_variants ADD COLUMN zygosity_tag BLOB;
ALTER TABLE genomics_variants ADD COLUMN impact_tag BLOB;
ALTER TABLE genomics_variants ADD COLUMN significance_tag BLOB;
ALTER TABLE genomics_rna_sets ADD COLUMN payload_enc BLOB;
ALTER TABLE genomics_comparisons ADD COLUMN payload_enc BLOB;
CREATE TABLE genomics_secrets(user_id TEXT PRIMARY KEY, index_key_enc BLOB NOT NULL);
CREATE INDEX genomics_tag_gene ON genomics_variants(user_id, gene_tag, id);
CREATE INDEX genomics_tag_zygosity ON genomics_variants(user_id, zygosity_tag, id);
CREATE INDEX genomics_tag_impact ON genomics_variants(user_id, impact_tag, id);
CREATE INDEX genomics_tag_significance ON genomics_variants(user_id, significance_tag, id);
"""

# Reject accidental regressions to the old INSERT/UPDATE shapes at the DB
# boundary too. Existing rows are preserved until the authenticated backfill.
SEALED_GUARDS = ""
for _table, _condition in (
    ("files", "NEW.name<>'' OR NEW.sample IS NOT NULL OR NEW.meta<>'{}'"),
    ("variants", " OR ".join(f"NEW.{field} IS NOT NULL" for field in VARIANT_FIELDS)),
    ("rna_sets", "NEW.name<>'' OR NEW.units<>'' OR NEW.samples<>'[]' OR NEW.warnings IS NOT NULL"),
    ("comparisons", "NEW.group_a<>'[]' OR NEW.group_b<>'[]'"),
):
    for _event in ("INSERT", "UPDATE"):
        SEALED_GUARDS += (f"CREATE TRIGGER genomics_sealed_{_table}_{_event.lower()} "
                          f"BEFORE {_event} ON genomics_{_table} "
                          f"WHEN NEW.payload_enc IS NULL OR ({_condition}) "
                          "BEGIN SELECT RAISE(ABORT, 'genomics_sealed_required'); END;\n")


class StorageMigrationError(RuntimeError):
    def __init__(self):
        super().__init__("genomics_migration_failed")


def require_active(con, user_id):
    if con.execute("SELECT 1 FROM users WHERE id=? AND disabled=0 AND NOT EXISTS"
                   " (SELECT 1 FROM user_shredded WHERE user_id=users.id)",
                   (user_id,)).fetchone() is None:
        raise ValueError("account_unavailable")


def aad(table, user_id, row_id, file_id=None):
    base = f"genomics:{table}:{user_id}:{row_id}"
    return base + (f":{file_id}" if file_id is not None else "")


def index_key(con, ukey, user_id):
    with db.tx(con):
        require_active(con, user_id)
        row = con.execute("SELECT index_key_enc FROM genomics_secrets WHERE user_id=?",
                          (user_id,)).fetchone()
        if row is not None:
            return ukey.open(row["index_key_enc"], f"genomics:index:{user_id}")
        key = secrets.token_bytes(32)
        con.execute("INSERT INTO genomics_secrets(user_id,index_key_enc) VALUES(?,?)",
                    (user_id, ukey.seal(key, f"genomics:index:{user_id}")))
        return key


def tag(key, field, value):
    if value is None or value == "":
        return None
    return hmac.digest(key, field.encode() + b"\0" + str(value).encode(), "sha256")[:16]


def _tags(key, values):
    d = dict(zip(VARIANT_FIELDS, values))
    d["significance"] = d["significance"] or d["annotation"].get("significance")
    return tuple(tag(key, field, d[field]) for field in TAG_FIELDS)


def seal_record(ukey, table, user_id, row_id, payload):
    return ukey.seal_json(payload, aad(table, user_id, row_id))


def open_record(ukey, table, row):
    payload = ukey.open_json(row["payload_enc"], aad(table, row["user_id"], row["id"]))
    if not isinstance(payload, dict):
        raise ValueError("genomics_invalid_payload")
    return {k: row[k] for k in row.keys() if k != "payload_enc"} | payload


def open_variant(ukey, row):
    values = ukey.open_json(row["payload_enc"],
                           aad("variant", row["user_id"], row["id"], row["file_id"]))
    if not isinstance(values, list) or len(values) != len(VARIANT_FIELDS):
        raise ValueError("genomics_invalid_payload")
    out = {"id": row["id"], "file_id": row["file_id"], "user_id": row["user_id"]}
    out.update(zip(VARIANT_FIELDS, values))
    out["phased"] = bool(out["phased"])
    out["symbolic"] = bool(out["symbolic"])
    return out


def insert_variants(con, rows, *, ukey, key, budget):
    if ukey is None or not key:
        raise ValueError("genomics_encryption_required")
    if not rows:
        return
    with db.tx(con):
        user_id, file_id = rows[0][1], rows[0][0]
        require_active(con, user_id)
        if con.execute("SELECT 1 FROM genomics_files WHERE id=? AND user_id=?"
                       " AND status='parsing'", (file_id, user_id)).fetchone() is None:
            raise ValueError("genomics_file_unavailable")
        seq = con.execute("SELECT seq FROM sqlite_sequence WHERE name='genomics_variants'").fetchone()
        start = (seq[0] if seq else 0) + 1
        sealed = []
        for vid, row in enumerate(rows, start):
            budget.check()
            if row[:2] != (file_id, user_id):
                raise ValueError("genomics_owner_mismatch")
            values = list(row[2:])
            values[-1] = json.loads(values[-1]) if isinstance(values[-1], str) else values[-1]
            enc = ukey.seal_json(values, aad("variant", user_id, vid, file_id))
            sealed.append((vid, file_id, user_id, enc, *_tags(key, values)))
        con.executemany("INSERT INTO genomics_variants(id,file_id,user_id,payload_enc,"
                        "gene_tag,zygosity_tag,impact_tag,significance_tag)"
                        " VALUES(?,?,?,?,?,?,?,?)", sealed)
        budget.check()


def _existing_key(user_id):
    # Never silently replace a missing legacy key with a new UDK.
    if not crypto.keyring.has_key(user_id):
        raise StorageMigrationError()
    return crypto.keyring.for_user(user_id)


def migrate_at_rest():
    """Backfill atomically, preserve row ids, abort startup on any failure.

    SQL v9 is additive. Backfill is idempotent (no resealing of completed rows),
    uses only lane writes and existing keyring APIs, and never drops records.
    secure_delete clears old cells/index entries; a checked checkpoint removes
    historical plaintext WAL frames before startup may continue.
    """
    con = db.get_db()
    changed = False
    con.execute("PRAGMA secure_delete=ON")
    try:
        with db.tx(con):
            for table, fields, blanks in (
                ("files", ("name", "sample", "meta"), ("", None, "{}")),
                ("rna_sets", ("name", "units", "samples", "warnings"), ("", "", "[]", None)),
                ("comparisons", ("group_a", "group_b"), ("[]", "[]")),
            ):
                for row in con.execute(f"SELECT * FROM genomics_{table} WHERE payload_enc IS NULL"):
                    ukey = _existing_key(row["user_id"])
                    payload = {field: row[field] for field in fields}
                    for field in ("meta", "samples", "warnings", "group_a", "group_b"):
                        if field in payload:
                            raw = payload[field]
                            payload[field] = json.loads(raw) if raw is not None else []
                            wanted = dict if field == "meta" else list
                            if not isinstance(payload[field], wanted):
                                raise StorageMigrationError()
                    enc = seal_record(ukey, table, row["user_id"], row["id"], payload)
                    sets = ",".join(f"{field}=?" for field in fields)
                    con.execute(f"UPDATE genomics_{table} SET payload_enc=?,{sets} WHERE id=? AND user_id=?",
                                (enc, *blanks, row["id"], row["user_id"]))
                    changed = True
            # Cursor streaming, not a multi-million-row fetchall.
            keys = {}
            for row in con.execute("SELECT * FROM genomics_variants WHERE payload_enc IS NULL"):
                uid = row["user_id"]
                if uid not in keys:
                    ukey = _existing_key(uid)
                    keys[uid] = (ukey, index_key(con, ukey, uid))
                ukey, key = keys[uid]
                parent = con.execute("SELECT 1 FROM genomics_files WHERE id=? AND user_id=?",
                                     (row["file_id"], uid)).fetchone()
                if parent is None:
                    raise StorageMigrationError()
                values = [row[field] for field in VARIANT_FIELDS]
                values[-1] = json.loads(values[-1]) if values[-1] else {}
                if not isinstance(values[-1], dict):
                    raise StorageMigrationError()
                enc = ukey.seal_json(values, aad("variant", uid, row["id"], row["file_id"]))
                blanks = ",".join(f"{field}=NULL" for field in VARIANT_FIELDS)
                con.execute("UPDATE genomics_variants SET payload_enc=?,gene_tag=?,zygosity_tag=?,"
                            f"impact_tag=?,significance_tag=?,{blanks} WHERE id=? AND user_id=?",
                            (enc, *_tags(key, values), row["id"], uid))
                changed = True
        # Also checkpoint on retry after a previously busy checkpoint.
        result = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if result[0] != 0:
            raise StorageMigrationError()
    except Exception:
        raise StorageMigrationError() from None
    return changed


def on_user_delete(user_id):
    con = db.get_db()
    with db.tx(con):
        for table in ("variants", "comparisons", "rna_sets", "pgx_reports", "files", "secrets"):
            con.execute(f"DELETE FROM genomics_{table} WHERE user_id=?", (user_id,))
