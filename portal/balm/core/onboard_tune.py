"""balm.core.onboard_tune — ONB-TUNE: the onboarding tuning hand.

Profile JSON (version 1; canonical schema owned by ONB-SCRIPT in
balm.core.onboard_profile) in, a BALM shaped for THAT user out:

* Home cards — the existing per-user home settings path (home_layout, the
  table PUT /api/home/layout writes; balm/core/home.py). focus_cards come
  first, then a small set of support cards the profile shows a need for
  (meds when medications were given, visit when a past event was given,
  watch when reminders were made, timeline always). A card the person has
  just put something in during onboarding is therefore not tucked away. Every other offered card is HIDDEN, not deleted: it is
  simply left out of the user's layout, stays in the offered catalog and is
  re-addable from the home edit mode. Nothing is removed from any lane.
* Comfort — tone (plain|clinical) + reading_level (4-12), sealed per user
  under the UDK. AI prompt builders thread it in with style_messages() /
  style_directive() (insights explain is the first consumer).
* Reminders — worry-driven rows written into the tree's existing
  date-anchored, snoozable storage: the WATCH lane (watch_items via
  balm.lanes.watch.engine.Store; snooze/done/archive are the watch lane's
  own routes). When the watch lane is not loaded, or `store` consent is not
  allowed, reminders are reported as such — never silently dropped.

Preview: POST /api/onboard/preview runs the same plan and returns the same
report without writing anything (no layout, no comfort, no reminder, no
snapshot, no audit row), so the setup screen can show what Apply will change
before the person presses it.

Idempotent: the desired state is computed and compared with the current
state inside one BEGIN IMMEDIATE transaction; re-applying the same profile
performs zero writes (no layout write, no re-seal, no snapshot, no audit
row). Every effective apply pushes a UDK-sealed pre-apply snapshot (card
order + comfort + the reminder operations it performed); undo pops it.

Audit: exactly one onboard.tuned event per effective apply. Its chain meta
carries ONLY two numbers, the profile version and how many focus cards were
applied, so nothing a person typed can ever reach the hash chain (the names
of the cards used to be written too; a name is taken from the request).
onboard.undo carries the snapshot id + remaining count only.

Owned tables (prefix "onboard_tune", registered with db.register_migrations
so the lane-migration authorizer gates them): onboard_tune_state,
onboard_tune_snapshots, onboard_tune_reminders. Plaintext columns are ids,
timestamps, a per-user sequence, an HMAC reminder key and a status; every
human-meaningful value is sealed.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import threading
from dataclasses import dataclass, field
from datetime import date as _date

from . import audit as audit_mod
from . import consent as consent_mod
from . import crypto as crypto_mod
from . import db as db_mod
from .lanes import Route

# ---------------------------------------------------------------- constants
PREFIX = "onboard_tune"
PROFILE_VERSION = 1
TONES = ("plain", "clinical")
READING_MIN, READING_MAX = 4, 12
KIND_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")     # card kind == lane id
TARGET_ID_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
META_VAL_RE = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")  # == audit._META_VAL_RE
MAX_FOCUS_IN = 32          # raw focus entries accepted (more -> 400)
MAX_REMINDERS_IN = 24      # raw reminder entries accepted (more -> 400)
MAX_LAYOUT = 24            # == balm.core.home.MAX_LAYOUT (pinned by a test)
SNAPSHOT_KEEP = 10         # undo depth per user
# Support cards kept visible after the focus cards when the profile shows
# the need (order = display order). Everything else offered is hidden.
SUPPORT_ORDER = ("meds", "visit", "watch", "timeline")
WATCH_CATEGORIES = ("lab", "imaging", "visit", "other")
CARD_TO_CATEGORY = {"labs": "lab", "imaging": "imaging", "visit": "visit"}
CADENCE_UNITS = ("d", "w", "m")
CADENCE_N_MAX = {"d": 3650, "w": 520, "m": 120}   # == watch engine bounds
DEFAULT_CADENCE = (12, "m")  # a reminder without a cadence = yearly check-in
TITLE_MAX = 200              # == watch engine TITLE_MAX
YEAR_MIN, YEAR_MAX = 1900, 9999
REMINDER_NOTE = ("Added from your onboarding answers. Snooze, edit or "
                 "archive it any time.")

MIGRATIONS: list[tuple[int, object]] = [
    (1, """
CREATE TABLE onboard_tune_state(
  user_id TEXT PRIMARY KEY,
  prefs_enc BLOB NOT NULL,
  applied_at TEXT NOT NULL,
  updated TEXT NOT NULL)"""),
    (2, """
CREATE TABLE onboard_tune_snapshots(
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  snap_enc BLOB NOT NULL,
  created TEXT NOT NULL,
  UNIQUE (user_id, seq))"""),
    (3, """
CREATE TABLE onboard_tune_reminders(
  user_id TEXT NOT NULL,
  rkey TEXT NOT NULL,
  watch_item_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active','parked')),
  created TEXT NOT NULL,
  updated TEXT NOT NULL,
  PRIMARY KEY (user_id, rkey))"""),
]
_TABLES = ("onboard_tune_state", "onboard_tune_snapshots",
           "onboard_tune_reminders")


# ------------------------------------------------------------------ errors
class ProfileError(ValueError):
    """Profile rejected before any storage call (-> 400). Messages name the
    offending FIELD only — never echo a value (values may be PHI)."""


class NothingToUndo(Exception):
    """No tuning snapshot left for this user (-> 409)."""


# ------------------------------------------------------------------ schema
_SCHEMA_LOCK = threading.Lock()


def _tables_present(con) -> bool:
    marks = ",".join("?" for _ in _TABLES)
    row = con.execute(
        f"SELECT COUNT(*) AS n FROM sqlite_master WHERE type='table'"
        f" AND name IN ({marks})", _TABLES).fetchone()
    return row["n"] == len(_TABLES)


def ensure_schema(con=None) -> None:
    """Register + apply this module's migrations if the current DB lacks
    them (normally they ran at startup; this heals a registry reset or a
    DB opened before this module was imported). Must not run inside a
    transaction (run_migrations uses executescript)."""
    con = con or db_mod.get_db()
    db_mod.register_migrations(PREFIX, MIGRATIONS)  # idempotent
    if _tables_present(con):
        return
    with _SCHEMA_LOCK:
        if not _tables_present(con):
            db_mod.run_migrations(con)


# --------------------------------------------------------- profile reading
@dataclass
class TuneInput:
    """The only parts of a Profile JSON the tuner consumes. Conditions,
    worries text and history notes are never stored or logged here."""

    version: int
    focus: list[str] = field(default_factory=list)  # charset-valid, deduped
    focus_invalid: int = 0
    tone: str | None = None
    reading_level: int | None = None
    reminders: list[dict] = field(default_factory=list)  # normalized specs
    reminders_invalid: int = 0
    has_medications: bool = False
    has_history: bool = False


def _dedupe(seq) -> list:
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def _card_kind(item) -> str | None:
    if isinstance(item, dict):
        item = item.get("kind", item.get("card"))
    if isinstance(item, str) and KIND_RE.fullmatch(item):
        return item
    return None


def _iso_date(v) -> str | None:
    if not isinstance(v, str) or not DATE_RE.fullmatch(v.strip()):
        return None
    try:
        d = _date.fromisoformat(v.strip())
    except ValueError:
        return None
    if not (YEAR_MIN <= d.year <= YEAR_MAX):
        return None
    return d.isoformat()


def _add_months(d: _date, n: int) -> _date:
    import calendar

    m = d.month - 1 + n
    year = d.year + m // 12
    month = m % 12 + 1
    return _date(year, month, min(d.day, calendar.monthrange(year, month)[1]))


def _shift(d: _date, n: int, unit: str) -> _date:
    if unit == "d":
        return _date.fromordinal(d.toordinal() + n)
    if unit == "w":
        return _date.fromordinal(d.toordinal() + 7 * n)
    return _add_months(d, n)


def _cadence(v) -> tuple[int, str] | None:
    """{n, unit} | "3m" | None -> (n, unit); invalid -> None."""
    if v is None:
        return DEFAULT_CADENCE
    n = unit = None
    if isinstance(v, dict):
        n, unit = v.get("n", v.get("cadence_n")), v.get("unit", v.get("cadence_unit"))
    elif isinstance(v, str):
        m = re.fullmatch(r"(\d{1,4})([dwm])", v.strip())
        if m:
            n, unit = int(m.group(1)), m.group(2)
    if isinstance(n, bool) or not isinstance(n, int) or unit not in CADENCE_UNITS:
        return None
    if not (1 <= n <= CADENCE_N_MAX[unit]):
        return None
    return n, unit


def _norm_reminder(r) -> dict | None:
    """One profile reminder -> a watch-item spec, or None when unusable.

    Date anchoring: `anchor_date` passes straight through as the watch
    anchor (next due = anchor + cadence, the watch lane's own rule); a bare
    first-due date (`due` / `date`) is back-computed to anchor = due - cadence
    so the watch board shows it due on that date."""
    if not isinstance(r, dict):
        return None
    title = r.get("title", r.get("label", r.get("text")))
    if not isinstance(title, str):
        return None
    title = " ".join(title.split())
    if not title or len(title) > TITLE_MAX:
        return None
    cad = _cadence(r.get("cadence", r.get("every")))
    if cad is None:
        return None
    n, unit = cad
    anchor = None
    if r.get("anchor_date") is not None:
        anchor = _iso_date(r.get("anchor_date"))
        if anchor is None:
            return None  # an explicit but bad anchor never falls back
    else:
        due = _iso_date(r.get("due", r.get("date")))
        if due is None:
            return None
        try:
            anchor_d = _shift(_date.fromisoformat(due), -n, unit)
        except (ValueError, OverflowError):
            return None
        if not (YEAR_MIN <= anchor_d.year <= YEAR_MAX):
            return None
        anchor = anchor_d.isoformat()
    category = r.get("category")
    if category not in WATCH_CATEGORIES:
        category = CARD_TO_CATEGORY.get(_card_kind(r.get("card")) or "", "other")
    return {"title": title, "category": category, "anchor_date": anchor,
            "cadence_n": n, "cadence_unit": unit}


def _canonical_check(profile: dict) -> None:
    """Defer to ONB-SCRIPT's canonical validator when it is installed
    (balm.core.onboard_profile). Duck-typed: a validator may raise or
    return a list of error strings; either rejects the profile. The
    error text is NOT echoed (it may quote values)."""
    try:
        from . import onboard_profile as op  # ONB-SCRIPT lane
    except ImportError:
        return
    fn = None
    for name in ("validate_profile", "validate"):
        cand = getattr(op, name, None)
        if callable(cand):
            fn = cand
            break
    if fn is None:
        return
    try:
        res = fn(profile)
    except Exception as e:  # noqa: BLE001 — any validator failure rejects
        raise ProfileError(
            f"profile failed canonical validation ({type(e).__name__})") from None
    if isinstance(res, (list, tuple)) and res and all(isinstance(x, str) for x in res):
        raise ProfileError(f"profile failed canonical validation ({len(res)} errors)")
    if res is False:
        raise ProfileError("profile failed canonical validation")


def read_profile(obj) -> TuneInput:
    """Validate the fields the tuner consumes; raise ProfileError (-> 400).

    Accepts the Profile JSON itself, or an envelope {"profile": {...}}."""
    if isinstance(obj, dict) and "version" not in obj and isinstance(
            obj.get("profile"), dict):
        obj = obj["profile"]
    if not isinstance(obj, dict):
        raise ProfileError("profile must be a JSON object")
    v = obj.get("version")
    if isinstance(v, bool) or v != PROFILE_VERSION:
        raise ProfileError(f"unsupported profile version (want {PROFILE_VERSION})")
    _canonical_check(obj)
    tin = TuneInput(version=PROFILE_VERSION)

    focus = obj.get("focus_cards", [])
    if focus is None:
        focus = []
    if not isinstance(focus, list):
        raise ProfileError("focus_cards must be a list")
    if len(focus) > MAX_FOCUS_IN:
        raise ProfileError(f"focus_cards: at most {MAX_FOCUS_IN} entries")
    kinds = []
    for item in focus:
        k = _card_kind(item)
        if k is None:
            tin.focus_invalid += 1
        else:
            kinds.append(k)
    tin.focus = _dedupe(kinds)

    comfort = obj.get("comfort")
    if comfort is not None:
        if not isinstance(comfort, dict):
            raise ProfileError("comfort must be an object")
        tone = comfort.get("tone")
        if tone is not None:
            if tone not in TONES:
                raise ProfileError("comfort.tone must be plain or clinical")
            tin.tone = tone
        lvl = comfort.get("reading_level")
        if lvl is not None:
            if isinstance(lvl, bool) or not isinstance(lvl, int) or not (
                    READING_MIN <= lvl <= READING_MAX):
                raise ProfileError(
                    f"comfort.reading_level must be an integer {READING_MIN}-{READING_MAX}")
            tin.reading_level = lvl

    rems = obj.get("reminders", [])
    if rems is None:
        rems = []
    if not isinstance(rems, list):
        raise ProfileError("reminders must be a list")
    if len(rems) > MAX_REMINDERS_IN:
        raise ProfileError(f"reminders: at most {MAX_REMINDERS_IN} entries")
    specs = []
    for r in rems:
        spec = _norm_reminder(r)
        if spec is None:
            tin.reminders_invalid += 1
        else:
            specs.append(spec)
    # identical reminders collapse (same key) — keeps re-apply a no-op
    seen, uniq = set(), []
    for s in specs:
        key = json.dumps(s, sort_keys=True)
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    tin.reminders = uniq

    meds = obj.get("medications")
    tin.has_medications = isinstance(meds, list) and len(meds) > 0
    hist = obj.get("history_notes")
    tin.has_history = isinstance(hist, list) and len(hist) > 0
    for name in ("conditions", "worries", "history_notes", "medications"):
        val = obj.get(name)
        if val is not None and not isinstance(val, list):
            raise ProfileError(f"{name} must be a list")
    return tin


# ------------------------------------------------------------ audit meta
def focus_meta(focus: list[str]) -> dict:
    """Chain-meta of the applied focus cards: how many, and nothing else.
    Which cards they were is in the person's own (sealed) tuning state."""
    return {"focus_n": len(focus)}


def tuned_meta(version: int, focus: list[str]) -> dict:
    meta = {"profile_version": int(version)}
    meta.update(focus_meta(focus))
    return meta


# ------------------------------------------------------------ state I/O
def _aad_prefs(uid: str) -> str:
    return f"onboard_tune_state:{uid}"


def _aad_snap(sid: str, uid: str) -> str:
    return f"onboard_tune_snap:{sid}:{uid}"


def _rkey(uid: str, spec: dict) -> str:
    """Stable, non-reversible reminder key (HMAC under a master-derived
    secret): equal specs -> equal keys, so re-apply is a no-op, and the
    plaintext column never carries reminder text."""
    msg = (uid + "\x00" + json.dumps(spec, sort_keys=True,
                                      separators=(",", ":"))).encode("utf-8")
    return hmac.new(crypto_mod.secret("onboard-tune-rkey"), msg,
                    hashlib.sha256).hexdigest()[:32]


def _get_layout(con, uid: str) -> list[str] | None:
    row = con.execute("SELECT kinds_json FROM home_layout WHERE user_id=?",
                      (uid,)).fetchone()
    if row is None:
        return None
    try:
        v = json.loads(row["kinds_json"])
    except ValueError:
        return None
    return v if isinstance(v, list) else None


def _set_layout(con, uid: str, kinds: list[str] | None) -> None:
    if kinds is None:
        con.execute("DELETE FROM home_layout WHERE user_id=?", (uid,))
        return
    # same statement as balm.core.home.h_layout_put (the settings path)
    con.execute(
        "INSERT INTO home_layout(user_id, kinds_json) VALUES(?,?)"
        " ON CONFLICT(user_id) DO UPDATE SET kinds_json=excluded.kinds_json",
        (uid, json.dumps(list(kinds))),
    )


def _norm_prefs(p: dict | None) -> dict | None:
    if not p:
        return None
    out = {"tone": p.get("tone"), "reading_level": p.get("reading_level"),
           "focus_cards": list(p.get("focus_cards") or [])}
    if out["tone"] is None and out["reading_level"] is None and not out["focus_cards"]:
        return None
    return out


def _get_prefs(con, uid: str, ukey) -> dict | None:
    row = con.execute("SELECT prefs_enc FROM onboard_tune_state WHERE user_id=?",
                      (uid,)).fetchone()
    if row is None:
        return None
    return _norm_prefs(ukey.open_json(row["prefs_enc"], _aad_prefs(uid)))


def _set_prefs(con, uid: str, ukey, prefs: dict | None) -> None:
    if prefs is None:
        con.execute("DELETE FROM onboard_tune_state WHERE user_id=?", (uid,))
        return
    now = db_mod.now_iso()
    con.execute(
        "INSERT INTO onboard_tune_state(user_id, prefs_enc, applied_at, updated)"
        " VALUES(?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET"
        " prefs_enc=excluded.prefs_enc, updated=excluded.updated",
        (uid, ukey.seal_json(prefs, _aad_prefs(uid)), now, now),
    )


def _get_maps(con, uid: str) -> dict[str, dict]:
    rows = con.execute(
        "SELECT rkey, watch_item_id, status FROM onboard_tune_reminders"
        " WHERE user_id=?", (uid,)).fetchall()
    return {r["rkey"]: {"rkey": r["rkey"], "item": r["watch_item_id"],
                        "status": r["status"]} for r in rows}


def _set_map(con, uid: str, rkey: str, item: str | None, status: str | None) -> None:
    if status is None:
        con.execute("DELETE FROM onboard_tune_reminders WHERE user_id=? AND rkey=?",
                    (uid, rkey))
        return
    now = db_mod.now_iso()
    con.execute(
        "INSERT INTO onboard_tune_reminders(user_id, rkey, watch_item_id,"
        " status, created, updated) VALUES(?,?,?,?,?,?)"
        " ON CONFLICT(user_id, rkey) DO UPDATE SET"
        " watch_item_id=excluded.watch_item_id, status=excluded.status,"
        " updated=excluded.updated",
        (uid, rkey, item, status, now, now),
    )


def _snap_count(con, uid: str) -> int:
    return con.execute("SELECT COUNT(*) AS n FROM onboard_tune_snapshots"
                       " WHERE user_id=?", (uid,)).fetchone()["n"]


def _push_snapshot(con, uid: str, ukey, snap: dict) -> str:
    sid = secrets.token_hex(8)
    seq = con.execute("SELECT COALESCE(MAX(seq),0)+1 AS s FROM"
                      " onboard_tune_snapshots WHERE user_id=?",
                      (uid,)).fetchone()["s"]
    con.execute(
        "INSERT INTO onboard_tune_snapshots(id, user_id, seq, snap_enc, created)"
        " VALUES(?,?,?,?,?)",
        (sid, uid, seq, ukey.seal_json(snap, _aad_snap(sid, uid)), db_mod.now_iso()),
    )
    # bounded undo depth: drop the oldest beyond SNAPSHOT_KEEP
    con.execute(
        "DELETE FROM onboard_tune_snapshots WHERE user_id=? AND seq <= ?",
        (uid, seq - SNAPSHOT_KEEP),
    )
    return sid


def _state(con, uid: str, ukey) -> dict:
    maps = _get_maps(con, uid)
    return {
        "layout": _get_layout(con, uid),
        "prefs": _get_prefs(con, uid, ukey),
        "reminders": sorted([m["rkey"], m["item"], m["status"]]
                            for m in maps.values()),
    }


def state_hash(state: dict) -> str:
    """sha256 over the canonical tuned state (layout + comfort + reminder
    map). Re-applying the same profile must leave it unchanged."""
    return hashlib.sha256(audit_mod.canonical(state).encode("ascii")).hexdigest()


# ------------------------------------------------------------ watch lane
def _watch_engine(app):
    """balm.lanes.watch.engine when the watch lane is LOADED in this app,
    else None (core never assumes a vertical is enabled)."""
    lanes = getattr(getattr(app, "state", None), "lanes", None) or []
    if not any(getattr(lane, "id", None) == "watch" for lane in lanes):
        return None
    try:
        from balm.lanes.watch import engine as watch_engine
    except Exception:  # noqa: BLE001 — a broken lane must not break tuning
        return None
    return watch_engine


def _watch_item(store, engine, item_id: str) -> dict | None:
    try:
        return store.get(item_id)
    except engine.NotFound:
        return None


def _watch_spec_ok(engine, spec: dict) -> bool:
    """Run the watch lane's OWN validators on a reminder spec at plan time,
    so a create can never fail half-way through the apply transaction."""
    try:
        engine.check_title(spec["title"])
        engine.check_category(spec["category"])
        engine.check_anchor(spec["anchor_date"])
        engine.check_cadence(spec["cadence_n"], spec["cadence_unit"])
    except Exception:  # noqa: BLE001 — engine.BadParam (or a drifted engine)
        return False
    return True


# ------------------------------------------------------------- planning
def _offered(app) -> list[str]:
    from . import home as home_mod  # lazy: home imports web

    installed = set(home_mod.valid_kinds(app))
    return [k for k in home_mod.get_offered(app) if k in installed]


def _plan_cards(offered: list[str], tin: TuneInput, reminders_on: bool) -> dict:
    focus = [k for k in tin.focus if k in offered][:MAX_LAYOUT]
    skipped = [k for k in tin.focus if k not in offered]
    support = []
    for k in SUPPORT_ORDER:
        if k not in offered:
            continue
        if k == "meds" and not tin.has_medications:
            continue
        if k == "visit" and not tin.has_history:
            continue
        if k == "watch" and not reminders_on:
            continue
        support.append(k)
    layout = _dedupe(focus + support)[:MAX_LAYOUT] if focus else None
    return {"focus": focus, "skipped": skipped, "layout": layout,
            "hidden": [k for k in offered if layout is not None and k not in layout]}


# ---------------------------------------------------------------- apply
def apply_profile(user_id: str, profile, *, app, actor_id: str | None = None,
                  ip: str | None = None, dry_run: bool = False) -> dict:
    """Apply a Profile JSON to user_id. Returns the diff report.

    Raises ProfileError (-> 400). Idempotent: the same profile applied again
    changes nothing (report.changed False, identical state_hash, no
    snapshot, no audit row).

    dry_run=True plans and reports but writes nothing: report.preview is
    True, report.changed says whether Apply would change anything, and
    report.reminders.planned counts what Apply would do to reminders."""
    tin = read_profile(profile)
    con = db_mod.get_db()
    ensure_schema(con)
    offered = _offered(app)
    engine = _watch_engine(app)
    actor_id = actor_id or user_id
    with db_mod.tx(con):
        ukey = crypto_mod.keyring.for_user(user_id)
        before = _state(con, user_id, ukey)
        maps = _get_maps(con, user_id)

        # ---- reminders: plan operations against the watch lane (reads only)
        rem = {"status": "ok", "changed": False, "created": 0, "restored": 0,
               "parked": 0, "kept": 0, "dismissed": 0,
               "invalid": tin.reminders_invalid, "item_ids": []}
        ops: list[dict] = []
        any_active = any(m["status"] == "active" for m in maps.values())
        if engine is None:
            rem["status"] = ("watch_unavailable" if (tin.reminders or any_active)
                             else "none")
        else:
            store = engine.Store(user_id, con, ukey)
            desired = {}
            for spec in tin.reminders:
                if _watch_spec_ok(engine, spec):
                    desired[_rkey(user_id, spec)] = spec
                else:
                    rem["invalid"] += 1
            for rk, spec in desired.items():
                m = maps.get(rk)
                if m is None:
                    ops.append({"op": "created", "rkey": rk, "spec": spec})
                elif m["status"] == "parked":
                    item = _watch_item(store, engine, m["item"])
                    if item is not None:
                        ops.append({"op": "unparked", "rkey": rk, "item": m["item"],
                                    "unarchived": bool(item["archived"])})
                    # a parked row whose item the user deleted stays deleted
                else:
                    item = _watch_item(store, engine, m["item"])
                    if item is None:
                        # the user deleted it: respected, never re-created
                        rem["dismissed"] += 1
                    else:
                        rem["kept"] += 1
                        rem["item_ids"].append(m["item"])
            for rk, m in maps.items():
                if rk in desired or m["status"] != "active":
                    continue
                item = _watch_item(store, engine, m["item"])
                ops.append({"op": "parked", "rkey": rk, "item": m["item"],
                            "archived": bool(item is not None and not item["archived"])})
            if not desired and not maps:
                rem["status"] = "none"
            elif ops and not consent_mod.is_allowed(user_id, "store"):
                # same gate as every watch write route; cards/comfort still apply
                rem["status"] = "consent_required"
                ops = []
        reminders_on = rem["kept"] > 0 or rem["dismissed"] > 0 or any(
            op["op"] in ("created", "unparked") for op in ops)

        # ---- cards + comfort
        cards = _plan_cards(offered, tin, reminders_on)
        new_layout = cards["layout"] if cards["layout"] is not None else before["layout"]
        prefs = dict(before["prefs"] or {"tone": None, "reading_level": None,
                                         "focus_cards": []})
        if tin.tone is not None:
            prefs["tone"] = tin.tone
        if tin.reading_level is not None:
            prefs["reading_level"] = tin.reading_level
        if cards["layout"] is not None:
            prefs["focus_cards"] = cards["focus"]
        new_prefs = _norm_prefs(prefs)

        layout_changed = new_layout != before["layout"]
        prefs_changed = new_prefs != before["prefs"]
        changed = layout_changed or prefs_changed or bool(ops)
        report: dict = {
            "changed": changed,
            "profile_version": tin.version,
            "cards": {
                "changed": layout_changed,
                "before": before["layout"],
                "after": new_layout,
                "focus": cards["focus"],
                "hidden": cards["hidden"],
                "skipped": cards["skipped"],
                "invalid": tin.focus_invalid,
                "layout_untouched": cards["layout"] is None,
            },
            "comfort": {
                "changed": prefs_changed,
                "before": _comfort_view(before["prefs"]),
                "after": _comfort_view(new_prefs),
            },
            "reminders": rem,
            "snapshot_id": None,
        }
        if dry_run:
            rem["planned"] = {
                "create": sum(1 for op in ops if op["op"] == "created"),
                "restore": sum(1 for op in ops if op["op"] == "unparked"),
                "park": sum(1 for op in ops if op["op"] == "parked"),
            }
            report["preview"] = True
        if not changed or dry_run:
            report["state_hash"] = state_hash(before)
            report["undo_available"] = _snap_count(con, user_id) > 0
            report["audit_seq"] = None
            return report  # zero writes: the tx commits nothing

        # ---- writes (one transaction; watch Store joins it)
        if layout_changed:
            _set_layout(con, user_id, new_layout)
        if prefs_changed:
            _set_prefs(con, user_id, ukey, new_prefs)
        done_ops = []
        if ops:
            assert engine is not None  # ops are only planned with the lane loaded
            store = engine.Store(user_id, con, ukey)
            for op in ops:
                if op["op"] == "created":
                    spec = dict(op["spec"])
                    item = store.create({**spec, "note": REMINDER_NOTE,
                                         "artifact_ref": None})
                    _set_map(con, user_id, op["rkey"], item["id"], "active")
                    rem["created"] += 1
                    rem["item_ids"].append(item["id"])
                    done_ops.append({"op": "created", "rkey": op["rkey"],
                                     "item": item["id"]})
                elif op["op"] == "unparked":
                    if op["unarchived"]:
                        store.update(op["item"], {"archived": False})
                    _set_map(con, user_id, op["rkey"], op["item"], "active")
                    rem["restored"] += 1
                    rem["item_ids"].append(op["item"])
                    done_ops.append(op)
                else:  # parked
                    if op["archived"]:
                        store.update(op["item"], {"archived": True})
                    _set_map(con, user_id, op["rkey"], op["item"], "parked")
                    rem["parked"] += 1
                    done_ops.append(op)
        rem["changed"] = bool(done_ops)
        sid = _push_snapshot(con, user_id, ukey, {
            "v": 1, "layout": before["layout"], "prefs": before["prefs"],
            "ops": done_ops,
        })
        after = _state(con, user_id, ukey)
        report["snapshot_id"] = sid
        report["state_hash"] = state_hash(after)
        report["undo_available"] = True
    # audit AFTER commit: a rolled-back apply must never leave a mirror line
    report["audit_seq"] = audit_mod.record(
        actor_id, "onboard.tuned", subject_user_id=user_id,
        meta=tuned_meta(tin.version, report["cards"]["focus"]), ip=ip)
    return report


def _comfort_view(prefs: dict | None) -> dict | None:
    if prefs is None:
        return None
    return {"tone": prefs.get("tone"), "reading_level": prefs.get("reading_level")}


# ----------------------------------------------------------------- undo
def undo_profile(user_id: str, *, app, actor_id: str | None = None,
                 ip: str | None = None) -> dict:
    """Pop the latest tuning snapshot: restore the pre-apply card order and
    comfort, revert that apply's reminder operations (a reminder it created
    is deleted when untouched — no done-log entries — else archived).
    Raises NothingToUndo (-> 409)."""
    con = db_mod.get_db()
    ensure_schema(con)
    engine = _watch_engine(app)
    actor_id = actor_id or user_id
    with db_mod.tx(con):
        row = con.execute(
            "SELECT id, seq, snap_enc FROM onboard_tune_snapshots WHERE user_id=?"
            " ORDER BY seq DESC LIMIT 1", (user_id,)).fetchone()
        if row is None:
            raise NothingToUndo("nothing to undo")
        ukey = crypto_mod.keyring.for_user(user_id)
        snap = ukey.open_json(row["snap_enc"], _aad_snap(row["id"], user_id))
        before = _state(con, user_id, ukey)
        _set_layout(con, user_id, snap.get("layout"))
        _set_prefs(con, user_id, ukey, _norm_prefs(snap.get("prefs")))
        rem = {"deleted": 0, "archived": 0, "restored": 0, "reparked": 0,
               "unreverted": 0}
        ops = snap.get("ops") or []
        store = engine.Store(user_id, con, ukey) if engine is not None else None
        for op in reversed(ops):
            if store is None:
                rem["unreverted"] += 1
                continue
            item = _watch_item(store, engine, op["item"])
            if op["op"] == "created":
                if item is None:
                    _set_map(con, user_id, op["rkey"], None, None)
                elif not item.get("n_events"):
                    store.delete(op["item"])
                    _set_map(con, user_id, op["rkey"], None, None)
                    rem["deleted"] += 1
                else:  # the user logged it done: keep their history
                    if not item["archived"]:
                        store.update(op["item"], {"archived": True})
                    _set_map(con, user_id, op["rkey"], op["item"], "parked")
                    rem["archived"] += 1
            elif op["op"] == "unparked":
                if op.get("unarchived") and item is not None and not item["archived"]:
                    store.update(op["item"], {"archived": True})
                _set_map(con, user_id, op["rkey"], op["item"], "parked")
                rem["reparked"] += 1
            else:  # parked -> active again
                if op.get("archived") and item is not None and item["archived"]:
                    store.update(op["item"], {"archived": False})
                _set_map(con, user_id, op["rkey"], op["item"], "active")
                rem["restored"] += 1
        con.execute("DELETE FROM onboard_tune_snapshots WHERE id=? AND user_id=?",
                    (row["id"], user_id))
        left = _snap_count(con, user_id)
        after = _state(con, user_id, ukey)
    seq = audit_mod.record(actor_id, "onboard.undo", subject_user_id=user_id,
                           meta={"snapshot": row["id"], "left": left}, ip=ip)
    return {
        "undone": True,
        "snapshot_id": row["id"],
        "cards": {"before": before["layout"], "after": after["layout"]},
        "comfort": {"before": _comfort_view(before["prefs"]),
                    "after": _comfort_view(after["prefs"])},
        "reminders": rem,
        "undo_available": left > 0,
        "state_hash": state_hash(after),
        "audit_seq": seq,
    }


# ---------------------------------------------------------------- reads
def tuning_state(user_id: str, *, app=None) -> dict:
    """What the tuner has applied for user_id (GET /api/onboard/tuning)."""
    con = db_mod.get_db()
    ensure_schema(con)
    ukey = crypto_mod.keyring.for_user(user_id)
    st = _state(con, user_id, ukey)
    prefs = st["prefs"] or {}
    statuses = [r[2] for r in st["reminders"]]
    return {
        "tuned": st["prefs"] is not None or bool(st["reminders"]),
        "comfort": _comfort_view(st["prefs"]),
        "focus_cards": prefs.get("focus_cards", []),
        "layout": st["layout"],
        "reminders": {"active": statuses.count("active"),
                      "parked": statuses.count("parked")},
        "snapshots": _snap_count(con, user_id),
        "undo_available": _snap_count(con, user_id) > 0,
        "state_hash": state_hash(st),
        "style": style_directive(user_id),
    }


# ----------------------------------------------- AI prompt style (consumers)
def style_for(user_id: str) -> dict | None:
    """{"tone": plain|clinical|None, "reading_level": int|None} or None when
    the user has no tuned comfort. Never raises (an AI call must not break
    because of a style lookup)."""
    try:
        con = db_mod.get_db()
        if not _tables_present(con):
            return None
        row = con.execute("SELECT prefs_enc FROM onboard_tune_state WHERE"
                          " user_id=?", (user_id,)).fetchone()
        if row is None:
            return None
        prefs = _norm_prefs(crypto_mod.keyring.for_user(user_id).open_json(
            row["prefs_enc"], _aad_prefs(user_id)))
    except Exception:  # noqa: BLE001 — shredded key, bad row, no db
        return None
    if prefs is None or (prefs["tone"] is None and prefs["reading_level"] is None):
        return None
    return {"tone": prefs["tone"], "reading_level": prefs["reading_level"]}


def directive_for(style: dict | None) -> str:
    """Pure: the system-prompt line for a style (empty string = no change)."""
    if not style:
        return ""
    tone, lvl = style.get("tone"), style.get("reading_level")
    grade = (f" at about a grade-{int(lvl)} reading level"
             if isinstance(lvl, int) and not isinstance(lvl, bool) else "")
    if tone == "clinical":
        return ("Reader preference (set by this person during onboarding): "
                "standard clinical terminology is welcome — it replaces any "
                f"'plain language' instruction in this conversation; write{grade}. "
                "All other rules still apply.")
    if tone == "plain" or grade:
        return ("Reader preference (set by this person during onboarding): "
                f"use plain, everyday words{grade}; short sentences; when a "
                "medical term is needed, explain it in simple words right "
                "after. All other rules still apply.")
    return ""


def style_directive(user_id: str) -> str:
    return directive_for(style_for(user_id))


def style_messages(user_id: str, messages: list[dict]) -> list[dict]:
    """Return a NEW messages list with the user's reading preference
    appended to the first system message (or prepended as one). Unchanged
    copy when the user has no tuned comfort. Drop-in for any rc.ai.chat
    caller: rc.ai.chat(style_messages(rc.user.id, [...]), ...)."""
    out = [dict(m) for m in messages]
    line = style_directive(user_id)
    if not line:
        return out
    for m in out:
        if m.get("role") == "system" and isinstance(m.get("content"), str):
            m["content"] = m["content"].rstrip() + "\n\n" + line
            return out
    return [{"role": "system", "content": line}] + out


# --------------------------------------------------------------- routes
def on_user_delete(user_id: str) -> int:
    """Account-delete hygiene (QC-10 class): drop this module's rows for the
    user. Their sealed values are already unreadable once the UDK is
    shredded; this also removes the plaintext ids/HMAC keys/timestamps.
    Watch reminder rows belong to the watch lane and go with its data.
    Returns the number of rows deleted. Safe to call for unknown users."""
    con = db_mod.get_db()
    ensure_schema(con)
    n = 0
    with db_mod.tx(con):
        for t in _TABLES:
            n += con.execute(f"DELETE FROM {t} WHERE user_id=?", (user_id,)).rowcount
    # the onboarding progress row (what the person typed, sealed) goes too
    from . import onboard_flow  # lazy: onboard_flow imports web

    return n + onboard_flow.on_user_delete(user_id)


def _target_user(rc) -> str:
    """Always the signed-in person. These routes write reminders and the home
    layout into an account, so nobody acts on another one, an administrator
    included (review 2026-11-10: the admin-only ?user_id= is gone). A request
    that still names someone else is refused with the same uniform 404 as
    before, never quietly applied to the caller instead. The body is NEVER
    read for identity."""
    from . import web as web_mod

    want = rc.query.get("user_id")
    if want not in (None, "", rc.user.id):
        raise web_mod.NotFoundE("no such user")
    return rc.user.id


def h_apply(rc):
    """POST /api/onboard/apply — body = Profile JSON (or {"profile": ...}),
    for the signed-in person. Returns the diff report."""
    from . import web as web_mod

    uid = _target_user(rc)
    try:
        return apply_profile(uid, rc.json(), app=rc.app, actor_id=rc.user.id,
                             ip=rc.ip)
    except ProfileError as e:
        raise web_mod.BadRequest(str(e)) from None


def h_preview(rc):
    """POST /api/onboard/preview — body = Profile JSON (or {"profile": ...}).
    The report Apply would return, with nothing written."""
    from . import web as web_mod

    uid = _target_user(rc)
    try:
        return apply_profile(uid, rc.json(), app=rc.app, actor_id=rc.user.id,
                             ip=rc.ip, dry_run=True)
    except ProfileError as e:
        raise web_mod.BadRequest(str(e)) from None


def h_undo(rc):
    """POST /api/onboard/undo — restore the previous card order + comfort
    (and revert that apply's reminders). 409 when nothing is left."""
    from . import web as web_mod

    uid = _target_user(rc)
    try:
        return undo_profile(uid, app=rc.app, actor_id=rc.user.id, ip=rc.ip)
    except NothingToUndo:
        raise web_mod.ApiError("conflict", 409, "nothing to undo") from None


def h_tuning(rc):
    """GET /api/onboard/tuning — the applied tuning (no profile text)."""
    return tuning_state(_target_user(rc), app=rc.app)


def build_routes() -> list[Route]:
    return [
        Route("POST", "/api/onboard/apply", h_apply, role="member"),
        Route("POST", "/api/onboard/preview", h_preview, role="member"),
        Route("POST", "/api/onboard/undo", h_undo, role="member"),
        Route("GET", "/api/onboard/tuning", h_tuning, role="member"),
    ]


# registered at import so startup (create_app lifespan) creates the tables;
# ensure_schema() heals any later registry reset.
db_mod.register_migrations(PREFIX, MIGRATIONS)
