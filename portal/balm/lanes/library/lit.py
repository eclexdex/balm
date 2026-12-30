"""balm.lanes.library.lit — litsearch engine wrapper (CONTRACT §3 choke point).

The fleet litsearch contract (reference/litsearch-openapi.json) exposes
/search, /doc/{doc_id}, /similar, /cite/{doc_id}, /export and /stats.
Core's LitClient today implements only search(query, k=..., user_id=...,
purpose=...); the extended endpoints are requested from CORE on the BOARD
(exact signatures below) and, until they land, are reached through the SAME
balm.core.ai choke-point helpers (_http_get/_http_post) LitClient itself
uses — never by importing httpx/urllib in this lane.

Requested core LitClient additions (BOARD -> CORE):
    doc(doc_id: str, *, user_id: str, purpose: str, full: bool = False) -> dict
    similar(doc_id: str, *, k: int = 10, user_id: str, purpose: str) -> list[LitHit]
    cite(doc_id: str, *, fmt: str = "bibtex", user_id: str, purpose: str) -> str
    stats(*, user_id: str, purpose: str) -> dict
LitSearch uses them automatically the moment the injected client grows them
(duck-typed, same names); the HTTP fallback then goes quiet.

Engine shapes this module normalizes (measured against the live engine
2026-11-09, not assumed):
  /search hits are CHUNKS, not papers: {doc_id, text, rerank_score,
    provenance:{pmid,title,journal,pub_date,section,...}}. One paper can
    come back several times, so search() keeps the best-ranked chunk per
    paper. `text` may carry HTML (<h4>Background</h4>, &nbsp;).
  /doc has NO abstract/authors/year keys: the year is `pub_date`, the
    abstract is the "Abstract" chunk (or the labelled sections of a
    structured abstract) and its full text only arrives with ?full=true
    (`chunk_texts`); without it only 120-char previews are present.
  /stats nests the paper count under `totals.documents`.
"""
from __future__ import annotations

import html
import inspect
import re
import time
from dataclasses import asdict, is_dataclass
from urllib.parse import quote

from balm.core import ai as ai_mod
from balm.core import audit as audit_mod
from balm.core.ai import AIUnavailable

# Per-call deadlines, sized from the live engine (CPU rerank + brute-force
# KNN): search 9-20 s, similar ~8 s, stats ~10 s (12-15 s under load),
# doc/cite ~10 ms. An explicit LitSearch(timeout=...) overrides all of them.
DEADLINES = {
    "search": 45.0,   # operator-directed 2026-11-08 (see core ai.py LIT_TIMEOUT_S)
    "similar": 30.0,
    "stats": 20.0,
    "doc": 10.0,
    "cite": 10.0,
}
FALLBACK_TIMEOUT_S = DEADLINES["search"]  # kept for importers of the old name
CITE_KEYS = ("citation", "text", "content", "bibtex", "ama")  # defensive parse

ABSTRACT_MAX = 8000
TOPICS_MAX = 12
# Indexers tick these on almost every paper; as "topics" they say nothing.
_GENERIC_TOPICS = frozenset({
    "humans", "animals", "male", "female", "adult", "young adult",
    "middle aged", "aged", "aged, 80 and over", "adolescent", "child",
    "child, preschool", "infant", "infant, newborn"})
# Chunk sections that are the paper's body, never part of its abstract.
_BODY_SECTIONS = frozenset({"title", "body", "html", "pdf", "text", "fulltext",
                            "full text", "full_text", "figure", "table",
                            "references", "supplement"})

# A tag is only treated as markup when it is a known HTML name and anything
# after the name is real attributes (name="value"). That keeps running text
# such as "p<0.05" or "a<b when n>10" intact.
_ATTRS = r"""(?:\s+[A-Za-z_:][-A-Za-z0-9_:.]*\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'<>=]+))*\s*/?>"""
_HEADING_RE = re.compile(r"<h[1-6]" + _ATTRS + r"\s*(.*?)\s*</h[1-6]\s*>",
                         re.I | re.S)
_INLINE_TAG_RE = re.compile(
    r"</?(?:sub|i|b|u|em|strong|span|mark|small|a)" + _ATTRS, re.I)
# <sup> is dropped like the other inline tags, with one exception (ERRATA
# E41): a superscript made of digits that stands on something. Dropping the
# tag ran it into what came before, and a number changed meaning:
# "10<sup>5</sup> copies/mL" read "105 copies/mL", "p < 10<sup>-5</sup>" read
# "p < 10-5". Such a superscript is written after "^": 10^5, 10^-5, m^2. A
# reference mark set as a superscript ("12<sup>3,4</sup>") gets the same, so
# it is never read as part of the number before it. Everything else reads as
# it did: a charge (Ca2+), an ordinal (10th), an isotope written before its
# element (18F), and every subscript (CO2, HbA1c).
_SUP_TAG_RE = re.compile(r"</?sup" + _ATTRS, re.I)
_SUP_RE = re.compile(r"<sup" + _ATTRS + r"([^<]*)</sup\s*>", re.I)
# A number, with or without a sign (hyphen, plus, minus sign, en dash, plus-
# minus), or several joined by a comma, a full stop, a hyphen or an en dash.
_SUP_DIGITS_RE = re.compile(
    r"[-+\u2212\u2013\u00b1]?\s?\d+(?:[.,\u2013-]\s?\d+)*")
_SUP_STANDS_ON = frozenset(")]%")  # besides any letter or digit
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|br|div|ul|ol|li|section|article|table|tr|td|th|h[1-6]|blockquote"
    r"|figure|figcaption|img)" + _ATTRS, re.I)
_SPACE_RE = re.compile(r"[ \t\r\f\v]+")


def _raised(m: re.Match) -> str:
    """One <sup>...</sup> as text: "^" and the digits when it is a number
    standing on a letter, a digit, a closing bracket or a percent sign;
    otherwise its content as it is. Entities are still encoded here (the
    text is decoded once, later): what stands before is decoded only to
    look, and the digits are safe to hand back decoded (no "&" or "<")."""
    inner = m.group(1)
    digits = html.unescape(inner).strip()
    before = html.unescape(m.string[max(0, m.start() - 12):m.start()])[-1:]
    if (_SUP_DIGITS_RE.fullmatch(digits)
            and (before.isalnum() or before in _SUP_STANDS_ON)):
        return "^" + digits
    return inner


def plain_text(value, *, paragraphs: bool = False) -> str:
    """Engine text -> text a person can read: markup removed, entities
    decoded, whitespace collapsed. Structured-abstract headings become
    "Background: ..." (their own paragraph when `paragraphs`). Only known
    HTML tags are stripped, so "p<0.05" and "a<b when n>10" survive. A
    superscript number keeps its meaning: "10<sup>5</sup>" is "10^5"."""
    s = str(value or "")
    if not s:
        return ""
    brk = "\n\n" if paragraphs else " "
    s = _HEADING_RE.sub(
        lambda m: f"{brk}{m.group(1).strip().rstrip(':.')}: ", s)
    s = _INLINE_TAG_RE.sub("", s)
    s = _SUP_RE.sub(_raised, s)
    s = _SUP_TAG_RE.sub("", s)
    s = _BLOCK_TAG_RE.sub(brk, s)
    s = html.unescape(s).replace(" ", " ")
    if not paragraphs:
        return " ".join(s.split())
    paras = [_SPACE_RE.sub(" ", " ".join(p.split("\n"))).strip()
             for p in re.split(r"\n\s*\n", s)]
    return "\n\n".join(p for p in paras if p)


_DOUBLE_STOP_RE = re.compile(r"(?<!\.)\.\.(?!\.)")


def tidy_citation(text: str, fmt: str) -> str:
    """The engine's plain-text citation appends a full stop to a title that
    already ends in one ("...and Ankle.. Journal..."). Collapse exactly-two
    stops; an ellipsis and BibTeX are left alone."""
    if fmt != "ama":
        return text
    return _DOUBLE_STOP_RE.sub(".", text)


def _year(*values) -> int | None:
    for v in values:
        y = str(v or "")[:4]
        if y.isdigit() and int(y) > 0:
            return int(y)
    return None


def _doc_id(h: dict, prov: dict, pmid: str) -> str:
    """The id every other library call needs. Engine hits carry `doc_id`
    ("pubmed:41562834"); core's LitHit keeps only `pmid`, so a bare PubMed
    number is given its prefix back. Anything else is passed through as the
    engine's own id (it accepts bare pmid/pmcid/doi too)."""
    raw = str(h.get("doc_id") or "").strip()
    if raw:
        return raw[:64]
    pm = str(pmid or prov.get("pmcid") or prov.get("doi") or "").strip()
    if pm.isdigit():
        return f"pubmed:{pm}"[:64]
    return pm[:64]


def _authors(value) -> list[str]:
    if isinstance(value, str):
        value = [a.strip() for a in value.split(";")]
    if not isinstance(value, (list, tuple)):
        return []
    return [str(a).strip()[:128] for a in value if str(a).strip()][:32]


def _same_text(a: str, b: str) -> bool:
    """True when a passage is just the title again (a "Title" chunk hit)."""
    na = re.sub(r"\W+", " ", a).strip().lower()
    nb = re.sub(r"\W+", " ", b).strip().lower()
    if not na or not nb:
        return False
    return na == nb or (len(na) >= 24 and (nb.startswith(na) or na.startswith(nb)))


def _hit(h: dict) -> dict:
    """Normalize one engine hit dict defensively (never raises on junk)."""
    if not isinstance(h, dict):
        return {"doc_id": "", "pmid": "", "title": "(unreadable hit)",
                "journal": "", "year": None, "authors": [], "snippet": "",
                "score": 0.0}
    # Engine hits carry bibliographic fields under 'provenance' (hotpatch
    # 2026-11-08); top-level keys stay the fallback for LitHit dicts and for
    # /similar hits (pub_date at top level).
    prov = h.get("provenance") if isinstance(h.get("provenance"), dict) else {}
    try:
        # NOTE: the engine's rerank_score is a raw cross-encoder logit
        # (e.g. 15.4, or negative), not a 0..1 relevance; the clamp below
        # only keeps the stored field well-formed. The page shows rank
        # order, never this number.
        score = max(0.0, min(1.0, float(h.get("rerank_score") or h.get("score")
                                        or h.get("fused_score") or 0.0)))
    except (TypeError, ValueError):
        score = 0.0
    pmid = str(h.get("pmid") or prov.get("pmid") or h.get("doc_id") or "")[:64]
    title = plain_text(h.get("title") or prov.get("title"))[:512]
    snippet = plain_text(h.get("snippet") or h.get("text")
                         or prov.get("abstract"))[:1024]
    if _same_text(snippet, title):
        snippet = ""  # a "Title" chunk matched: nothing to add under the title
    return {
        "doc_id": _doc_id(h, prov, pmid),
        "pmid": pmid,
        "title": title,
        "journal": plain_text(h.get("journal") or prov.get("journal"))[:256],
        "year": _year(prov.get("pub_date"), h.get("pub_date"), h.get("year")),
        "authors": _authors(h.get("authors") or prov.get("authors")),
        "snippet": snippet,
        "score": round(score, 4),
    }


def _as_dict(h) -> dict:
    if isinstance(h, dict):
        return h
    if is_dataclass(h) and not isinstance(h, type):
        return asdict(h)
    return {}


def _one_per_paper(hits: list[dict]) -> list[dict]:
    """Keep the best-ranked passage of each paper (engine hits are chunks)."""
    seen: set[str] = set()
    out = []
    for h in hits:
        key = h["doc_id"]
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        out.append(h)
    return out


def corpus_documents(stats) -> int | None:
    """Paper count from an engine /stats body. The live engine nests it
    under `totals`; older shapes had it at top level."""
    if not isinstance(stats, dict):
        return None
    for src in (stats.get("totals"), stats):
        if not isinstance(src, dict):
            continue
        for key in ("documents", "docs", "total"):
            v = src.get(key)
            if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                return v
    return None


def is_timeout(exc: BaseException, elapsed_s: float, deadline_s: float) -> bool:
    """Did this engine failure come from running out of time (as opposed to
    the engine being down or refusing)?

    A core that classifies its own failures (ERRATA E17: AITimeout carries
    code "ai_timeout"; failing to even connect is reachability, not a slow
    answer) is simply believed. An older core raises a bare AIUnavailable
    for everything: there the time spent is the reliable signal and the
    wording a second one."""
    code = getattr(exc, "code", None)
    if code is not None:
        return code == "ai_timeout"
    if deadline_s > 0 and elapsed_s >= 0.9 * deadline_s:
        return True
    text = str(exc).lower()
    if "connecttimeout" in text:
        return False
    return "timeout" in text or "time budget" in text or "in time" in text


class LitSearch:
    """One per request: wraps the injected lit client (rc.lit) + the
    settings; every failure surfaces as AIUnavailable (-> 503 degraded),
    never as a silent empty success."""

    def __init__(self, client, settings, *, user_id: str,
                 audit_fn=None, http_get=None, http_post=None,
                 timeout: float | None = None):
        self.client = client
        self.settings = settings
        self.uid = user_id
        self._audit = audit_fn
        self._timeout = None if timeout is None else float(timeout)
        self._get = http_get or ai_mod._http_get
        self._post = http_post or ai_mod._http_post

    def deadline(self, kind: str) -> float:
        """Seconds this instance allows one `kind` of engine call."""
        return self._timeout if self._timeout is not None else DEADLINES[kind]

    # ---- audit the fallback HTTP calls like LitClient audits /search
    def _record(self, action: str, purpose: str, latency_ms: float, ok: bool,
                meta_extra: dict | None = None) -> None:
        meta = {"purpose": purpose[:64], "ok": ok,
                "latency_ms": int(latency_ms), **(meta_extra or {})}
        if self._audit is not None:
            try:
                self._audit(action, meta=meta)
            except Exception:  # noqa: BLE001 — audit must never mask results
                pass
            return
        try:
            audit_mod.record(self.uid, action, subject_user_id=self.uid,
                             meta=meta)
        except Exception:  # noqa: BLE001 — audit must never mask results
            pass

    def _base(self) -> str:
        return self.settings.lit_base.rstrip("/")

    # ------------------------------------------------------------ search
    def search(self, query: str, *, k: int = 10, min_year: int | None = None,
               purpose: str = "library.search") -> list[dict]:
        """client.search only takes (query, k); a min_year filter over-fetches
        (5x, capped at 100 — same policy the engine applies internally per
        its /search description) and filters in-lane. The query goes to the
        engine exactly as typed. Hits are passages, so the result is trimmed
        to one (the best-ranked) per paper and can be shorter than k."""
        fetch = k if min_year is None else min(100, k * 5)
        kw = {"k": fetch, "user_id": self.uid, "purpose": purpose}
        if "timeout" in inspect.signature(self.client.search).parameters:
            kw["timeout"] = self.deadline("search")
        hits = self.client.search(query, **kw)
        out = _one_per_paper([_hit(_as_dict(hh)) for hh in hits])
        if min_year is not None:
            out = [x for x in out if (x["year"] or 0) >= min_year]
        return out[:k]

    # ------------------------------------------- extended (duck-typed path)
    def _client_call(self, name: str, kind: str, *args, **kw):
        fn = getattr(self.client, name, None)
        if fn is None:
            return None, False
        params = inspect.signature(fn).parameters
        if "timeout" not in kw and "timeout" in params:
            kw["timeout"] = self.deadline(kind)
        for opt in [o for o in ("full",) if o in kw and o not in params]:
            del kw[opt]  # optional extras only reach clients that take them
        return fn(*args, user_id=self.uid, **kw), True

    def doc(self, doc_id: str, *, purpose: str = "library.doc") -> dict:
        got, native = self._client_call("doc", "doc", doc_id, purpose=purpose,
                                        full=True)
        if native:
            out = self._norm_doc(got)
            if out["abstract_partial"]:
                out = self._full_abstract(doc_id, out)
            return out
        t0 = time.monotonic()
        try:
            data = self._get(
                f"{self._base()}/doc/{quote(doc_id, safe='')}?full=true",
                timeout=self.deadline("doc"),
            )
        except AIUnavailable:
            self._record("lit.doc", purpose,
                         (time.monotonic() - t0) * 1000.0, False)
            raise
        self._record("lit.doc", purpose, (time.monotonic() - t0) * 1000.0, True)
        return self._norm_doc(data)

    def _full_abstract(self, doc_id: str, partial: dict) -> dict:
        """The client returned previews only (it does not pass ?full=true
        yet): fetch the texts once through the choke point. Best effort —
        any failure keeps the honest, clearly-partial preview."""
        t0 = time.monotonic()
        try:
            data = self._get(
                f"{self._base()}/doc/{quote(doc_id, safe='')}?full=true",
                timeout=self.deadline("doc"),
            )
            full = self._norm_doc(data)
        except AIUnavailable:
            self._record("lit.doc", "library.doc_text",
                         (time.monotonic() - t0) * 1000.0, False)
            return partial
        self._record("lit.doc", "library.doc_text",
                     (time.monotonic() - t0) * 1000.0, True)
        if full["abstract"] and not full["abstract_partial"]:
            return {**partial, "abstract": full["abstract"],
                    "abstract_partial": False}
        return partial

    @staticmethod
    def _abstract(data: dict) -> tuple[str, bool]:
        """(abstract, partial). A plain `abstract` key wins; otherwise the
        abstract is rebuilt from the paper's chunks — the "Abstract" chunk,
        or the labelled sections of a structured abstract — and is `partial`
        when only the engine's short previews were available."""
        direct = data.get("abstract")
        if isinstance(direct, str) and direct.strip():
            return plain_text(direct, paragraphs=True)[:ABSTRACT_MAX], False
        chunks = [c for c in (data.get("chunks") or []) if isinstance(c, dict)]
        if not chunks:
            return "", False
        texts = {str(c.get("chunk_id")): c.get("text")
                 for c in (data.get("chunk_texts") or []) if isinstance(c, dict)}

        def section(c) -> str:
            return str(c.get("section") or "").strip()

        picked = [c for c in chunks if section(c).lower() == "abstract"]
        labelled = False
        if not picked:
            if any(section(c).lower() in ("body", "html", "pdf") for c in chunks):
                return "", False  # full text without an abstract chunk
            picked = [c for c in chunks
                      if section(c) and section(c).lower() not in _BODY_SECTIONS]
            labelled = True
        parts, partial = [], False
        for c in picked:
            text = texts.get(str(c.get("chunk_id")))
            if not isinstance(text, str) or not text.strip():
                text = str(c.get("preview") or "")
                chars = c.get("chars")
                if isinstance(chars, int) and chars > len(text):
                    partial = True
                    text = text.rstrip() + "…"
            body = plain_text(text, paragraphs=True)
            if not body:
                continue
            named = labelled and section(c).lower() not in ("unlabelled", "unlabeled")
            parts.append(f"{section(c)}: {body}" if named else body)
        return "\n\n".join(parts)[:ABSTRACT_MAX], partial

    @classmethod
    def _norm_doc(cls, data) -> dict:
        if not isinstance(data, dict):
            raise AIUnavailable("engine /doc returned junk")
        abstract, partial = cls._abstract(data)
        topics = data.get("mesh_terms") or data.get("topics") or []
        if not isinstance(topics, (list, tuple)):
            topics = []
        return {
            "doc_id": str(data.get("doc_id") or data.get("pmid") or "")[:64],
            "title": plain_text(data.get("title"))[:512],
            "journal": plain_text(data.get("journal"))[:256],
            "year": _year(data.get("year"), data.get("pub_date")),
            "authors": _authors(data.get("authors")),
            "abstract": abstract,
            "abstract_partial": partial,
            "topics": [str(t).strip()[:80] for t in topics
                       if str(t).strip()
                       and str(t).strip().lower() not in _GENERIC_TOPICS
                       ][:TOPICS_MAX],
        }

    def similar(self, doc_id: str, *, k: int = 10,
                purpose: str = "library.similar") -> list[dict]:
        got, native = self._client_call("similar", "similar", doc_id, k=k,
                                        purpose=purpose)
        if native:
            raw = got.get("hits", []) if isinstance(got, dict) else list(got)
            return _one_per_paper([_hit(_as_dict(h)) for h in raw])[:k]
        t0 = time.monotonic()
        try:
            data = self._post(
                f"{self._base()}/similar",
                json_body={"doc_id": doc_id, "k": k},
                timeout=self.deadline("similar"),
            )
        except AIUnavailable:
            self._record("lit.similar", purpose,
                         (time.monotonic() - t0) * 1000.0, False)
            raise
        self._record("lit.similar", purpose,
                     (time.monotonic() - t0) * 1000.0, True,
                     {"hits": len(data.get("hits", [])) if isinstance(data, dict) else 0})
        raw = data.get("hits", []) if isinstance(data, dict) else []
        return _one_per_paper([_hit(h) for h in raw])[:k]

    def cite(self, doc_id: str, *, fmt: str = "bibtex",
             purpose: str = "library.cite") -> str:
        got, native = self._client_call("cite", "cite", doc_id, fmt=fmt,
                                        purpose=purpose)
        if native:
            return tidy_citation(str(got), fmt)
        t0 = time.monotonic()
        try:
            data = self._get(
                f"{self._base()}/cite/{quote(doc_id, safe='')}"
                f"?format={quote(fmt, safe='')}",
                timeout=self.deadline("cite"),
            )
        except AIUnavailable:
            self._record("lit.cite", purpose,
                         (time.monotonic() - t0) * 1000.0, False)
            raise
        self._record("lit.cite", purpose, (time.monotonic() - t0) * 1000.0, True)
        if isinstance(data, dict):
            for key in CITE_KEYS:
                v = data.get(key)
                if isinstance(v, str) and v.strip():
                    return tidy_citation(v, fmt)
            raise AIUnavailable("engine /cite returned no citation text")
        if isinstance(data, str) and data.strip():
            return tidy_citation(data, fmt)
        raise AIUnavailable("engine /cite returned junk")

    def stats(self, *, purpose: str = "library.stats") -> dict:
        got, native = self._client_call("stats", "stats", purpose=purpose)
        if native:
            return got if isinstance(got, dict) else {}
        t0 = time.monotonic()
        try:
            data = self._get(f"{self._base()}/stats",
                             timeout=self.deadline("stats"))
        except AIUnavailable:
            self._record("lit.stats", purpose,
                         (time.monotonic() - t0) * 1000.0, False)
            raise
        self._record("lit.stats", purpose, (time.monotonic() - t0) * 1000.0, True)
        if not isinstance(data, dict):
            raise AIUnavailable("engine /stats returned junk")
        return data
