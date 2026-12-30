"""balm.lanes.labs.engine.modelvoter — voter B: the local model.

chat_rows(): ai.chat with json_mode over report/CSV text (PDF/CSV intake).
vision_rows(): ai.vision over a PNG/JPG (image intake) — run twice with two
independent prompts so images get a genuine two-voter agreement check.

All calls carry purpose + user_id (audited ai.call by core). Lanes never touch
httpx directly (CONTRACT §3). Model output is parsed defensively; any caller
that cannot produce rows raises AIUnavailable so the pipeline can degrade
visibly instead of inventing data.

Reply shape. chat_rows() runs in JSON-object mode, where the gate makes the
model answer with ONE JSON object: asked for a bare array there, the model
returned a single row object and every PDF was stored as "degraded". So the
text prompt asks for {"rows": [...]}. The vision call has no JSON mode and its
prompts ask for a bare array. Both go through the same reader (_row_items),
which takes every shape either path has produced: the {"rows": [...]} object,
a bare array, one bare row object, and any of them inside a markdown fence or
after a line of prose.
"""
from __future__ import annotations

import concurrent.futures
import json
import re

from balm.core.ai import AIUnavailable

from . import analytes
from .loinc_table import clean_label, section_specimen
from .rows import Row
from .values import match_phrase


class _Tok:
    """A word as values.match_phrase reads it."""

    def __init__(self, text: str):
        self.text = text

_CHAT_PROMPT = (
    "You are a careful medical lab report transcription engine. From the report "
    "text below, extract every lab result row as JSON. Reply with ONLY one JSON "
    'object of the form {"rows": [ ... ]} (no prose, no markdown fence), with one '
    'element in "rows" for each result row, in the order printed. Each element: '
    '{"name": string, "value": string (exactly as printed, including < or >), '
    '"unit": string or null, "reference_range": string or null, "flag": one of '
    '"H,L,HH,LL,null" (only if printed), "panel": string or null, '
    '"collected": "YYYY-MM-DD" or null, "note": string or null}. '
    "Transcribe values EXACTLY as printed. Skip column headers, patient data, "
    "footnotes and legend lines, and leave out a test that has no result yet "
    "(Pending, TNP, cancelled, see note). "
    'If there are no result rows, reply {"rows": []}. '
    "When a table prints one column per date, give one element per printed value "
    'with that column\'s date in "collected" (an empty cell is no element), and '
    'put a High/Low printed beside a value in its "flag". '
    "Text:\n"
)

_VISION_PROMPTS = (
    "This is a photo of a laboratory report page. Transcribe every result row "
    "to a JSON array only (no prose): each item "
    '{"name":"","value":"exactly as printed","unit":null,'
    '"reference_range":null,"flag":null,"panel":null,"collected":null,'
    '"note":null}. Include units from the column header when a value column '
    "has none. Do not guess unreadable values; omit them, and omit a test "
    "that has no result yet (Pending, TNP, cancelled).",
    "Read this lab report image carefully, row by row, right to left per row "
    "(flag, range, unit, value, then name). Output ONLY a JSON array of "
    '{"name","value","unit","reference_range","flag","panel","collected",'
    '"note"} objects. "value" must match the printed digits exactly. If a '
    "row is unreadable, or has no result yet (Pending, TNP), skip it.",
)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)
# The keys under which a reply object may carry its list of rows. "rows" is
# the one asked for; the others are what models have used unasked.
_ROW_LIST_KEYS = ("rows", "results", "data", "items")


def chat_rows(ai, text: str, *, purpose: str, user_id: str) -> list[Row]:
    """One model read of `text`, all of it (the caller keeps each piece small:
    chat_rows_pages)."""
    res = ai.chat(
        [{"role": "user", "content": _CHAT_PROMPT + text}],
        role="chat", json_mode=True, thinking=False, purpose=purpose, user_id=user_id)
    return _rows_from_model_text(res.text)


# A report is read in pieces of about this many characters (about 2,000
# tokens in, a few thousand out), whole pages together while they fit. The
# whole report is read however long it is; no piece has to carry the answer
# for more than a few pages, so none comes near one call's output ceiling.
# (ERRATA E36: one call for the whole report wrote until the gate's 32,768-
# token ceiling on an 11-page printout and the AI double-check was lost.)
PIECE_CHARS = 6000
PIECE_WORKERS = 3   # pieces read at the same time (the gate's guidance: 2-3 Flash calls)
_HEADER_LINES = 8   # a page's top lines, repeated before each later part of a long page

# The pieces are read on a small standing pool (as the Swarm's calls are, swarm/engine/
# limits.py). The AI client audits each call from the thread that makes it, and each
# thread keeps one database connection for that; a new pool for every report left three
# connections and their open files behind per report, until the process ran out of
# descriptors (bug hunt 24 November, P8). Two job workers can each read a report at once,
# each with PIECE_WORKERS pieces in flight.
_POOL = concurrent.futures.ThreadPoolExecutor(
    max_workers=PIECE_WORKERS * 2, thread_name_prefix="balm-labs")


def pieces(page_texts: list[str], limit: int = PIECE_CHARS,
           head_lines: int = _HEADER_LINES) -> list[tuple[list[int], str]]:
    """[(page numbers, text)]: consecutive pages joined while they fit in
    `limit`; a page longer than that alone is split at line ends, each later
    part opening with the page's first lines (its header: the dates of a
    table's columns). Nothing is left out."""
    out: list[tuple[list[int], str]] = []
    cur_pages: list[int] = []
    cur: list[str] = []
    size = 0
    for pno, text in enumerate(page_texts, start=1):
        text = text.strip()
        if not text:
            continue
        block = f"--- page {pno} ---\n{text}"
        if len(block) > limit:
            if cur:
                out.append((cur_pages, "\n\n".join(cur)))
                cur_pages, cur, size = [], [], 0
            lines = text.split("\n")
            head = "\n".join(lines[:head_lines])
            part: list[str] = []
            n = 0
            first = True
            for ln in lines:
                if part and n + len(ln) + 1 > limit:
                    out.append(([pno], _part_text(pno, head, part, first)))
                    first, part, n = False, [], len(head)
                part.append(ln)
                n += len(ln) + 1
            if part:
                out.append(([pno], _part_text(pno, head, part, first)))
            continue
        if cur and size + len(block) + 2 > limit:
            out.append((cur_pages, "\n\n".join(cur)))
            cur_pages, cur, size = [], [], 0
        cur_pages.append(pno)
        cur.append(block)
        size += len(block) + 2
    if cur:
        out.append((cur_pages, "\n\n".join(cur)))
    return out


def _part_text(pno: int, head: str, part: list[str], first: bool) -> str:
    if first:
        return f"--- page {pno} ---\n" + "\n".join(part)
    return (f"--- page {pno}, continued (its first lines repeated for the column "
            f"headings; do not transcribe them twice) ---\n{head}\n...\n" + "\n".join(part))


def chat_rows_pages(ai, page_texts: list[str], *, purpose: str, user_id: str,
                    progress=None, head_lines: int = _HEADER_LINES) -> tuple[list[Row], set[int], int]:
    """Voter B over a whole report, piece by piece (pieces()).
    -> (rows, pages whose piece could not be read, pieces read). A piece that
    fails leaves only its own pages without the model's check. At most
    PIECE_WORKERS pieces of one report are in flight, on the standing pool;
    every piece is waited for before this returns."""
    work = pieces(page_texts, head_lines=head_lines)
    if not work:
        return [], set(), 0
    results: dict[int, list[Row]] = {}
    failed: set[int] = set()
    done = 0

    def one(k):
        return k, chat_rows(ai, work[k][1], purpose=purpose, user_id=user_id)

    waiting = list(range(len(work)))
    running: dict = {}
    while waiting or running:
        while waiting and len(running) < PIECE_WORKERS:
            k = waiting.pop(0)
            running[_POOL.submit(one, k)] = k
        finished, _ = concurrent.futures.wait(
            running, return_when=concurrent.futures.FIRST_COMPLETED)
        for fut in finished:
            k = running.pop(fut)
            try:
                _k, rows = fut.result()
            except Exception:  # noqa: BLE001 — this piece's pages go without the check
                failed.update(work[k][0])
            else:
                # the report's own text, without the page markers this module adds
                printed_text = "\n".join(ln for ln in work[k][1].split("\n") if not ln.startswith("--- page "))
                for r in rows:
                    r.page = work[k][0][0]
                    r.printed = value_printed(r.value_raw, printed_text)
                results[k] = rows
            done += 1
            if progress is not None:
                progress(done, len(work))
    rows: list[Row] = []
    for k in sorted(results):
        if not set(work[k][0]) & failed:  # a page split into parts counts only when every part was read
            rows.extend(results[k])
    return rows, failed, len(work)


_NUM_IN_TEXT_RE = re.compile(r"(?<![\w])\d+(?:[.,]\d+)*|(?<![\w.])\.\d+")


def _as_number(tok: str) -> float | None:
    """A printed number as a number: '1,250' is 1250, '4,3' is 4.3, '.5' is 0.5."""
    t = tok.strip()
    if re.fullmatch(r"\d+,\d{1,2}", t):
        t = t.replace(",", ".")
    else:
        t = t.replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def value_printed(value: str, text: str) -> bool:
    """Is a value the model gave printed in the text it read? A number is found when the
    text prints that number (as '7.4', '7.4LL', '7.40'); a word (Negative, 1+) when the text
    prints the word. A row only the model returned with a value printed nowhere in its
    text is not a result of this report (a 'Potassium 7.4 HH' the report never printed
    became the latest potassium and a critical value, bug hunt 24 November, P14)."""
    v = " ".join(value.split())
    if not v:
        return False
    m = re.fullmatch(r"(?:<=|>=|=<|=>|<|>|≤|≥)?\s*([+-]?(?:\d+(?:[.,]\d+)*|\.\d+))(?:HH|LL|H|L|A|\*|!)?", v)
    if m:
        n = _as_number(m.group(1).lstrip("+-"))
        return n is not None and any(_as_number(t) == n for t in _NUM_IN_TEXT_RE.findall(text))
    flat = " ".join(text.split()).lower()
    return re.search(r"(?<![\w])" + re.escape(v.lower()) + r"(?![\w])", flat) is not None


def vision_rows(ai, png: bytes, *, purpose: str, user_id: str,
                which: int = 0) -> list[Row]:
    if which not in (0, 1):
        raise ValueError("which must be 0 or 1")
    res = ai.vision(png, _VISION_PROMPTS[which], purpose=purpose, user_id=user_id)
    return _rows_from_model_text(res.text)


def _printed(value) -> str:
    """A cell as text. A model that typed a number instead of a string still
    gave a value (0 is a result, not a missing one)."""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _rows_from_model_text(text: str) -> list[Row]:
    """The one reader of a model voter's reply, text and picture alike."""
    items = _row_items(text)
    if items is None:
        raise AIUnavailable("model voter returned unparseable output")
    rows: list[Row] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = _printed(it.get("name"))
        value = _printed(it.get("value"))
        if not name or not value:
            continue
        if match_phrase([_Tok(t) for t in value.split()], 0, kind="status"):
            # "Pending", "TNP", "test not performed": no result yet, as the line parser
            # skips them (it became the test's latest value)
            continue
        cl = clean_label(name)
        # strip a trailing footnote marker ("RDW 1") the same way voter A does
        m = re.match(r"^(.*?\S)\s+\d{1,2}$", cl.clean)
        if m and analytes.lookup_alias(m.group(1)):
            cl = clean_label(m.group(1))
        unit = it.get("unit")
        unit = str(unit).strip() if isinstance(unit, str) and unit.strip() else None
        if cl.unit_ucum and not unit:
            unit = cl.unit_raw
        cands = analytes.lookup_alias(cl.clean) or analytes.lookup_alias_fuzzy(cl.clean)
        conf = 0.92 if cands else 0.6
        flag = it.get("flag")
        flag = str(flag).strip().upper() if isinstance(flag, str) and flag.strip() else None
        if flag not in ("H", "L", "HH", "LL", "A", None):
            flag = None
        rng = it.get("reference_range")
        rng = str(rng).strip() if isinstance(rng, str) and rng.strip() else None
        panel = it.get("panel")
        panel = str(panel).strip() if isinstance(panel, str) and panel.strip() else None
        collected = it.get("collected")
        collected = str(collected).strip() if isinstance(collected, str) and collected.strip() else None
        if collected and not re.match(r"^\d{4}-\d{2}-\d{2}$", collected):
            collected = None
        note = it.get("note")
        note = str(note).strip()[:120] if isinstance(note, str) and note.strip() else None
        # the specimen the row's own label or its panel names ("Urinalysis", "Arterial Blood
        # Gas"), as the line parser takes it from a section heading: without one a urine
        # protein or creatinine was filed under the blood test of that name
        spec = cl.specimen_hint or section_specimen(panel)
        rows.append(Row(name_raw=cl.clean, value_raw=value, unit_raw=unit,
                        range_raw=rng, flag_raw=flag, conf=conf,
                        panel_hint=panel, specimen_hint=spec, collected=collected, note=note))
    return rows


def _is_row(obj) -> bool:
    return isinstance(obj, dict) and "name" in obj and "value" in obj


def _json_in_prose(s: str):
    """The JSON value of a reply that has prose around it, or None: the value
    that starts at the first brace or bracket, else the outermost array. A
    reply cut off mid-way holds neither, so no row is picked out of its
    remains."""
    starts = [i for i in (s.find("{"), s.find("[")) if i >= 0]
    if not starts:
        return None
    try:
        return json.JSONDecoder().raw_decode(s, min(starts))[0]
    except ValueError:
        pass
    i, j = s.find("["), s.rfind("]")
    if i < 0 or j <= i:
        return None
    try:
        return json.loads(s[i:j + 1])
    except ValueError:
        return None


def _row_items(text: str):
    """The row objects in a model reply, or None when it holds none of the
    shapes a voter may answer in (the caller then degrades visibly).

    Accepted, in a fence or not: {"rows": [...]} (also results / data / items),
    a bare array, and one bare row object. An object that is neither a list of
    rows nor a row (an apology, an error note) is not rows."""
    if not text or not text.strip():
        return None
    s = text.strip()
    m = _JSON_FENCE_RE.search(s)
    if m:
        s = m.group(1).strip()
    try:
        obj = json.loads(s)
    except ValueError:
        obj = _json_in_prose(s)
    if isinstance(obj, list):
        return obj
    if isinstance(obj, dict):
        for k in _ROW_LIST_KEYS:
            held = obj.get(k)
            if isinstance(held, list):
                return held
            if _is_row(held):
                return [held]
        if _is_row(obj):
            return [obj]
    return None
