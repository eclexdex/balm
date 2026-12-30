"""Explicit lane-owned account cleanup; no schema discovery or migrations.

Call only through account deletion, which holds BEGIN IMMEDIATE across all
hooks and the UDK shred. Child tables precede parents. Table/owner names are
reviewed constants from each lane's schema, never request input. The retained
core audit/consent history and shared reference catalogs are NOT user data
owned by these hooks. Ordinary per-record ledger retention still applies;
whole-account erasure removes the owner's private ledger, not core audit.
"""
from balm.core import db


def user_delete_hook(*tables: str | tuple[str, str]):
    """Build a cleanup hook; a tuple names a nonstandard ownership column."""
    def cleanup(user_id: str) -> None:
        with db.tx() as con:
            for owned in tables:
                table, owner = (owned, "user_id") if isinstance(owned, str) else owned
                con.execute(f"DELETE FROM {table} WHERE {owner}=?", (user_id,))
    return cleanup
