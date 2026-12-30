"""balm.core.weblookup — the web-lookup egress choke point.

One small client for the operator's own search gateway (GET /v1/search,
POST /v1/ask-pack, POST /v1/fetch, bearer token). It is the only code that
reaches the gateway, and it cannot carry free text:

  * a search is built HERE from medicine names plus words of a fixed
    vocabulary (build_query). A name is a `Name`: text that passed the shape
    rules (letters, a few digits, at most six short words). Searches take only
    names the name lookup confirmed (`resolved`); a name as the person typed
    it may go to the name lookup and nowhere else;
  * a fetch goes to one of a fixed set of public drug-information addresses
    (FETCH_SOURCES) whose only variable part is a medicine name, an RxNorm
    number or a MedlinePlus drug page address.

So nothing else about a person (their name, dates, conditions, notes) has a
way into a request. Egress is its own decision: the gateway's host:port must
be in settings.weblookup_allowlist — the AI allowlist is never consulted. No
base address or no readable token -> NotSetUp ("web lookup is not set up on
this server"). Requests go one at a time (the gateway runs a single worker),
with short timeouts and one retry; a 429 waits for Retry-After first. Every
outbound request is written to the audit log BEFORE it is sent (web.search /
web.fetch); if that write fails nothing is sent. The audit entry says that a
lookup left, of which kind, for which purpose, to which fixed source and
about how many medicine names. It never holds a name or an RxNorm number:
the audit log is plain text and is kept after the account is deleted.
"""
from __future__ import annotations

import json
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote, urlencode

import httpx

from . import audit
from .config import ConfigError, host_port_of

NOT_SET_UP = "web lookup is not set up on this server"

SEARCH_TIMEOUT_S = 20.0
FETCH_TIMEOUT_S = 30.0
CONNECT_TIMEOUT_S = 5.0
RETRY_PAUSE_S = 0.5
RETRY_AFTER_MAX_S = 10.0
SEARCH_MIN_INTERVAL_S = 1.05        # the gateway allows 60 searches a minute
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
FETCH_MAX_CHARS = 50000             # the gateway's own ceiling for one page
MAX_HITS = 10

NAME_MAX_CHARS = 60
NAME_MAX_WORDS = 6
NAME_MAX_DIGITS = 3                 # per word: "B12", "omega-3", never a date or a number


class LookupUnavailable(Exception):
    """The gateway could not be used for this request. Callers show a partial
    result that says which lookup failed; nothing is made up in its place."""

    code = "lookup_unavailable"


class NotSetUp(LookupUnavailable):
    """No gateway address or no readable token on this server."""

    code = "lookup_not_set_up"


class EgressRefused(LookupUnavailable):
    """The destination is not on the web-lookup allowlist (or it redirected)."""

    code = "lookup_refused"


class LookupTimeout(LookupUnavailable):
    code = "lookup_timeout"


class RateLimited(LookupUnavailable):
    code = "lookup_rate_limited"


class QueryRefused(ValueError):
    """The query builder refused a term: only medicine names and the fixed
    vocabulary may leave."""


# ------------------------------------------------------------------- names
_MINT = object()
_NAME_CHARS = re.compile(r"[A-Za-z0-9 .'\-]+")
_NOT_NAME_CHARS = re.compile(r"[^A-Za-z0-9 .'\-]+")


class Name(str):
    """A medicine name that passed the shape rules. Made only by
    candidate_name() and resolved_name()."""

    resolved: bool

    def __new__(cls, text: str, resolved: bool = False, _mint: object = None):
        if _mint is not _MINT:
            raise QueryRefused("a name is made by candidate_name() or resolved_name()")
        self = super().__new__(cls, text)
        self.resolved = bool(resolved)
        return self


_BRAND_MARKS = re.compile(r"[\u00a9\u00ae\u2120\u2122]")   # © ® ℠ ™


def _tidy(text) -> str:
    """NFKC, straight apostrophes, no ® or ™, and letters without accents
    ("Losartán" is "Losartan"): the shape rules then read a name in the
    letters they allow. ERRATA E41."""
    if not isinstance(text, str):
        raise QueryRefused("a medicine name must be text")
    text = unicodedata.normalize("NFKC", _BRAND_MARKS.sub(" ", text)).replace("’", "'").replace("‘", "'")
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text) if unicodedata.category(ch) != "Mn")
    return " ".join(text.split())


def _shape(text: str) -> str:
    if not (2 <= len(text) <= NAME_MAX_CHARS):
        raise QueryRefused("a medicine name is 2 to 60 characters")
    if not _NAME_CHARS.fullmatch(text):
        raise QueryRefused("a medicine name is letters, digits, spaces, hyphens, apostrophes and full stops")
    words = text.split(" ")
    if len(words) > NAME_MAX_WORDS:
        raise QueryRefused("a medicine name is at most six words")
    for word in words:
        letters = sum(ch.isalpha() for ch in word)
        digits = sum(ch.isdigit() for ch in word)
        if not letters or digits > NAME_MAX_DIGITS or not word[0].isalnum():
            raise QueryRefused("every word of a medicine name has a letter and at most three digits")
    return text


def candidate_name(text, *, forbid=()) -> Name:
    """A name as the person typed it, if it has the shape of a medicine name.
    `forbid` holds words that must never leave (the person's own name): a
    candidate containing one of them is refused."""
    shaped = _shape(_tidy(text))
    banned = {str(word).casefold().strip(".'-") for word in forbid if len(str(word).strip(".'-")) >= 3}
    parts = {part for part in re.split(r"[ .'\-]+", shaped.casefold()) if part}   # "Pat's" -> pat, s
    if banned & parts:
        raise QueryRefused("the name contains a word that must not be sent")
    return Name(shaped, False, _MINT)


def resolved_name(text) -> Name:
    """A name the name lookup returned (an ingredient, a product, a label's
    generic name). Punctuation outside the allowed set becomes a space."""
    return Name(_shape(" ".join(_NOT_NAME_CHARS.sub(" ", _tidy(text)).split())), True, _MINT)


def slug(name) -> str:
    """A name in the form the audit log accepts ([A-Za-z0-9_.:-], 64 at most)."""
    return re.sub(r"[^a-z0-9]+", "_", str(name).casefold()).strip("_")[:64] or "name"


# ----------------------------------------------------------- query builder
VOCABULARY = frozenset({
    "interaction", "interactions", "drug", "medication", "supplement", "and",
    "with", "label", "warning", "warnings", "contraindications",
})
SEARCH_DOMAINS = frozenset({"dailymed.nlm.nih.gov", "api.fda.gov", "medlineplus.gov"})


def build_query(names, words=("interaction",)) -> str:
    """The text of a search: one to three resolved medicine names, then words
    of the fixed vocabulary. Anything else is refused."""
    names, words = list(names), list(words)
    if not 1 <= len(names) <= 3:
        raise QueryRefused("a search names one to three medicines")
    for name in names:
        if not isinstance(name, Name) or not name.resolved:
            raise QueryRefused("a search takes only names the name lookup confirmed")
    if len(words) > 4 or any(not isinstance(word, str) or word not in VOCABULARY for word in words):
        raise QueryRefused("a search takes only words of the fixed vocabulary")
    return " ".join([*names, *words])


_NUMBER = re.compile(r"[0-9]{1,8}")
_MEDLINEPLUS_PAGE = re.compile(r"https://medlineplus\.gov/druginfo/(?:meds|natural)/[A-Za-z0-9]{1,24}\.html")
_LABEL = "https://api.fda.gov/drug/label.json?search=openfda.generic_name"
# source -> (address template, what fills it). "candidate": a name as typed
# (the name lookup only); "resolved": a confirmed name; "number": an RxNorm
# number; "page": a MedlinePlus drug page address.
FETCH_SOURCES: dict[str, tuple[str, str]] = {
    "rxnorm.id": ("https://rxnav.nlm.nih.gov/REST/rxcui.json?name={v}&search=2", "candidate"),
    "rxnorm.ingredients": ("https://rxnav.nlm.nih.gov/REST/rxcui/{v}/related.json?tty=IN", "number"),
    "label.terms": (_LABEL + ":%22{v}%22&count=openfda.generic_name.exact", "resolved"),
    "label": (_LABEL + ".exact:%22{v}%22+AND+_exists_:drug_interactions&limit=1&sort=effective_time:desc",
              "resolved"),
    "label.any": (_LABEL + ".exact:%22{v}%22&limit=1&sort=effective_time:desc", "resolved"),
    "medlineplus.link": ("https://connect.medlineplus.gov/service?mainSearchCriteria.v.cs=2.16.840.1.113883.6.88"
                         "&mainSearchCriteria.v.c={v}&knowledgeResponseType=application/json", "number"),
    "medlineplus.page": ("{v}", "page"),
}


def fetch_url(source: str, *, name=None, number=None, page=None) -> str:
    """The address of one fixed public source. Refuses any source it does not
    know and any value that is not what that source takes."""
    if source not in FETCH_SOURCES:
        raise QueryRefused("not a known public source")
    template, takes = FETCH_SOURCES[source]
    if takes in ("candidate", "resolved"):
        if not isinstance(name, Name) or (takes == "resolved" and not name.resolved):
            raise QueryRefused("this source takes a medicine name" + (" the name lookup confirmed" if takes == "resolved" else ""))
        value = quote(str(name), safe="")
    elif takes == "number":
        if not isinstance(number, str) or not _NUMBER.fullmatch(number):
            raise QueryRefused("this source takes an RxNorm number")
        value = number
    else:
        if not isinstance(page, str) or not _MEDLINEPLUS_PAGE.fullmatch(page):
            raise QueryRefused("this source takes a MedlinePlus drug page address")
        value = page
    return template.format(v=value)


# ------------------------------------------------------------------ results
@dataclass
class WebHit:
    title: str
    url: str
    snippet: str


@dataclass
class WebPage:
    url: str
    ok: bool
    status: int | None
    text: str
    cut: bool            # the page was longer than one fetch can return
    error: str = ""


def _hits(data: dict, limit: int) -> list[WebHit]:
    rows = data.get("results") or data.get("citations") or []
    hits: list[WebHit] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "")
        if not url.startswith(("https://", "http://")):
            continue
        passage = row.get("passage")
        text = (row.get("passage_text") or (passage.get("text") if isinstance(passage, dict) else None)
                or row.get("snippet") or row.get("content") or "")
        hits.append(WebHit(title=" ".join(str(row.get("title") or "").split())[:200], url=url[:500],
                           snippet=" ".join(str(text).split())[:1200]))
        if len(hits) >= limit:
            break
    return hits


# ---------------------------------------------------------------- transport
_ONE_AT_A_TIME = threading.Lock()   # the gateway runs a single worker
_last_search = 0.0
_sleep = time.sleep


def _send(method: str, url: str, *, headers: dict, json_body=None, timeout: float) -> tuple[int, dict, bytes]:
    """THE outbound HTTP call of this module: no redirects followed, no proxy
    settings from the environment, a bounded answer."""
    limits = httpx.Timeout(timeout, connect=min(timeout, CONNECT_TIMEOUT_S))
    try:
        with httpx.Client(follow_redirects=False, trust_env=False, timeout=limits) as http:
            with http.stream(method, url, json=json_body, headers=headers) as reply:
                body = bytearray()
                for chunk in reply.iter_bytes():
                    if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise LookupUnavailable("the gateway's answer is too large")
                    body.extend(chunk)
                return reply.status_code, {k.lower(): v for k, v in reply.headers.items()}, bytes(body)
    except httpx.ConnectTimeout:
        raise LookupUnavailable("the gateway could not be reached") from None
    except httpx.TimeoutException:
        raise LookupTimeout("the gateway did not answer in time") from None
    except httpx.HTTPError as exc:
        raise LookupUnavailable(f"the gateway could not be reached ({type(exc).__name__})") from None


def _retry_after(headers: dict) -> float:
    try:
        seconds = float(str(headers.get("retry-after") or "").strip())
    except ValueError:
        seconds = 1.0
    return max(0.0, min(seconds, RETRY_AFTER_MAX_S))


def active_settings():
    """The Settings the application was started with (create_app hands them to
    balm.core.ai.configure)."""
    from . import ai

    return ai._SETTINGS


def client() -> "WebLookup":
    return WebLookup(active_settings())


class WebLookup:
    def __init__(self, settings):
        self.settings = settings

    # ------------------------------------------------------------- set-up
    def _base(self) -> str:
        base = str(getattr(self.settings, "weblookup_base", "") or "").rstrip("/")
        if not base:
            raise NotSetUp(NOT_SET_UP)
        return base

    def _token(self) -> str:
        path = str(getattr(self.settings, "weblookup_token_file", "") or "")
        try:
            token = open(path, "r", encoding="utf-8").read().strip() if path else ""
        except (OSError, UnicodeError):
            token = ""
        if not token:
            raise NotSetUp(NOT_SET_UP)
        return token

    def _check_allowed(self, url: str) -> None:
        try:
            destination = host_port_of(url)
        except ConfigError:
            raise EgressRefused("the web lookup address is not usable") from None
        allowed = {str(h).lower() for h in getattr(self.settings, "weblookup_allowlist", ()) or ()}
        if destination not in allowed:
            raise EgressRefused(f"{destination} is not in the web-lookup allowlist")

    def state(self) -> dict:
        """{"available", "reason"}: can this server look things up at all?"""
        try:
            self._check_allowed(self._base())
            self._token()
        except LookupUnavailable as exc:
            return {"available": False, "reason": str(exc)}
        return {"available": True, "reason": ""}

    # ------------------------------------------------------------ one call
    def _call(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None,
              timeout: float, action: str, meta: dict, user_id: str) -> dict:
        base = self._base()
        url = base + path + ("?" + urlencode(params) if params else "")
        self._check_allowed(url)
        headers = {"Authorization": "Bearer " + self._token(), "Accept": "application/json",
                   "X-Aether-Client": "balm"}
        global _last_search
        last: LookupUnavailable = LookupUnavailable("the lookup did not complete")
        for attempt in (1, 2):
            try:  # the audit entry comes first: nothing leaves unrecorded
                audit.record(user_id, action, subject_user_id=user_id, meta={**meta, "attempt": attempt})
            except Exception:  # noqa: BLE001 — fail closed, whatever the reason
                raise LookupUnavailable("the audit log could not be written, so nothing was sent") from None
            with _ONE_AT_A_TIME:
                if action == "web.search":
                    wait = _last_search + SEARCH_MIN_INTERVAL_S - time.monotonic()
                    if wait > 0:
                        _sleep(wait)
                    _last_search = time.monotonic()
                try:
                    status, reply_headers, raw = _send(method, url, headers=headers, json_body=body, timeout=timeout)
                except LookupUnavailable as exc:
                    last = exc
                    if attempt == 1:
                        _sleep(RETRY_PAUSE_S)
                        continue
                    raise
            if status == 429:
                last = RateLimited("the gateway is busy")
                if attempt == 1:
                    _sleep(_retry_after(reply_headers))
                    continue
                raise last
            if status in (301, 302, 303, 307, 308):
                raise EgressRefused("the gateway answered with a redirect")
            if status in (401, 403):
                raise LookupUnavailable("the gateway did not accept this server's token")
            if status >= 500:
                last = LookupUnavailable(f"the gateway answered {status}")
                if attempt == 1:
                    _sleep(RETRY_PAUSE_S)
                    continue
                raise last
            if status >= 400:
                raise LookupUnavailable(f"the gateway answered {status}")
            try:
                data = json.loads(raw)
            except (ValueError, UnicodeError):
                raise LookupUnavailable("the gateway's answer could not be read") from None
            if not isinstance(data, dict):
                raise LookupUnavailable("the gateway's answer could not be read")
            return data
        raise last

    @staticmethod
    def _names_meta(kind: str, purpose: str, names=(), **extra) -> dict:
        """The audit detail of one outbound request: fixed codes and counts.
        How many medicine names it carries, never which."""
        meta: dict = {"kind": kind, "purpose": slug(purpose), "names": len(list(names))}
        meta.update(extra)
        return meta

    # ------------------------------------------------------------- lookups
    def search(self, names, words=("interaction",), *, limit: int = 6, include_domains=(),
               user_id: str, purpose: str) -> list[WebHit]:
        """GET /v1/search for medicine names + vocabulary words."""
        query = build_query(names, words)
        domains = list(include_domains)
        if any(domain not in SEARCH_DOMAINS for domain in domains):
            raise QueryRefused("a search may only be limited to the known public sources")
        limit = max(1, min(int(limit), MAX_HITS))
        params = {"q": query, "limit": limit, "rerank": "true", "language": "en"}
        if domains:
            params["include_domains"] = ",".join(domains)
        data = self._call("GET", "/v1/search", params=params, timeout=SEARCH_TIMEOUT_S, action="web.search",
                          meta=self._names_meta("search", purpose, names, words=len(list(words))),
                          user_id=user_id)
        return _hits(data, limit)

    def ask_pack(self, names, words=("interaction",), *, limit: int = 6, fetch_top: int = 3,
                 include_domains=(), user_id: str, purpose: str) -> list[WebHit]:
        """POST /v1/ask-pack: a search whose top pages the gateway reads; each
        hit carries the passage of its page that fits the query."""
        query = build_query(names, words)
        domains = list(include_domains)
        if any(domain not in SEARCH_DOMAINS for domain in domains):
            raise QueryRefused("a search may only be limited to the known public sources")
        limit = max(1, min(int(limit), MAX_HITS))
        body: dict = {"q": query, "limit": limit, "fetch_top": max(0, min(int(fetch_top), 4)),
                      "language": "en", "rerank": True}
        if domains:
            body["include_domains"] = domains
        data = self._call("POST", "/v1/ask-pack", body=body, timeout=FETCH_TIMEOUT_S, action="web.search",
                          meta=self._names_meta("ask_pack", purpose, names, words=len(list(words))),
                          user_id=user_id)
        return _hits(data, limit)

    def fetch(self, source: str, *, name=None, number=None, page=None, about=None,
              max_chars: int = FETCH_MAX_CHARS, user_id: str, purpose: str) -> WebPage:
        """POST /v1/fetch of one fixed public source. `about` is the medicine a
        number or page address belongs to (for the audit entry)."""
        url = fetch_url(source, name=name, number=number, page=page)
        subject = name if name is not None else about
        if not isinstance(subject, Name):
            raise QueryRefused("a fetch is always about one medicine name")
        max_chars = max(200, min(int(max_chars), FETCH_MAX_CHARS))
        meta = self._names_meta("fetch", purpose, [subject], source=source)
        data = self._call("POST", "/v1/fetch", body={"url": url, "max_chars": max_chars},
                          timeout=FETCH_TIMEOUT_S, action="web.fetch", meta=meta, user_id=user_id)
        text = data.get("text") if isinstance(data.get("text"), str) else ""
        status = data.get("status") if type(data.get("status")) is int else None
        return WebPage(url=url, ok=bool(data.get("ok")) and bool(text.strip()), status=status, text=text,
                       cut=len(text) >= max_chars, error=str(data.get("error") or "")[:120])
