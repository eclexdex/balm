"""Fakes for the interaction check tests: a lookup gateway, a literature
service and a reasoning model that never leave the test process.

Every medicine, label, page and paper here is invented (the names are not
real drugs), so no real interaction fact is written into a test.
"""
from __future__ import annotations

import json
import re
import time

from balm.core import ai as ai_mod
from balm.core import consent as consent_mod
from balm.core import weblookup
from balm.lanes.meds import interactions
from balm.testing import AIResult, LitHit

SET_ID = "0a1b2c3d-1111-2222-3333-444455556666"

# typed name (lowercase) -> (RxNorm number, [(ingredient, number), ...])
RXNORM = {
    "brandolex": ("900001", [("fictamine", "900011")]),
    "fictamine": ("900011", [("fictamine", "900011")]),
    "zytoquixinamine": ("900002", [("zytoquixinamine", "900002")]),
    "duoflex pm": ("900003", [("fictamine", "900011"), ("somnarol", "900013")]),
    "moonleaf": ("900004", [("moonleaf extract", "900004")]),
    "megavit": ("900005", [(f"vitafake {c}", f"90002{i}") for i, c in enumerate("abcdef")]),
    "calmora": ("900006", [("calmorine", "900016")]),
}
LABEL_TERMS = {
    "fictamine": [{"term": "FICTAMINE AND SOMNAROL", "count": 60}, {"term": "FICTAMINE SODIUM", "count": 40},
                  {"term": "FICTAMINE SODIUM 5 MG", "count": 3}],
    "zytoquixinamine": [{"term": "ZYTOQUIXINAMINE", "count": 12}],
    "calmorine": [{"term": "CALMORINE", "count": 9}],
}
FICTAMINE_LABEL = {
    "boxed_warning": ["WARNING: INVENTED RISK Synthetic boxed warning text about fictamine sodium."],
    "contraindications": ["4 CONTRAINDICATIONS Synthetic label text. Do not use fictamine sodium with calmorine."],
    "drug_interactions": [
        "7 DRUG INTERACTIONS Synthetic label text, not a real drug. Zytoquixinamine: in an invented study, "
        "taking zytoquixinamine with fictamine sodium raised fictamine levels. Avoid the combination or "
        "monitor closely for unusual bruising. Moonleaf extract lowered fictamine levels in an invented report."],
    "set_id": SET_ID,
    "openfda": {"generic_name": ["FICTAMINE SODIUM"], "brand_name": ["Brandolex"]},
}
ZYTO_LABEL = {
    "warnings": ["Warnings Synthetic label text. This invented product may cause drowsiness."],
    "ask_doctor_or_pharmacist": ["Ask a doctor or pharmacist before use if you are taking fictamine."],
    "set_id": "not-a-set-id",
    "openfda": {"generic_name": ["ZYTOQUIXINAMINE"]},
}
CALMORINE_LABEL = {
    "warnings": ["Warnings Synthetic label text that names no other medicine."],
    "set_id": SET_ID, "openfda": {"generic_name": ["CALMORINE"]},
}
LABELS = {"FICTAMINE SODIUM": FICTAMINE_LABEL, "CALMORINE": CALMORINE_LABEL}   # labels with an interactions section
LABELS_ANY = {"ZYTOQUIXINAMINE": ZYTO_LABEL}                                   # found only without that filter
MEDLINEPLUS = {"900013": "https://medlineplus.gov/druginfo/meds/a000013.html"}
PAGES = {"https://medlineplus.gov/druginfo/meds/a000013.html":
         "Somnarol (invented). Before taking somnarol, tell your doctor and pharmacist if you are taking "
         "zytoquixinamine. Your doctor may need to watch you more carefully for sleepiness."}
NOT_FOUND = '"error": {\n"code": "NOT_FOUND",\n"message": "No matches found!"'
SEARCH = {
    frozenset({"fictamine", "zytoquixinamine"}): [
        {"title": "Fictamine and zytoquixinamine interaction (synthetic page)",
         "url": "https://drugs.example.test/fictamine-zytoquixinamine",
         "snippet": "Invented page text: fictamine with zytoquixinamine is listed as a major interaction. "
                    "Watch for unusual bruising."},
        {"title": "A page about something else", "url": "https://other.example.test/",
         "snippet": "Mentions fictamine only, so it is not about the pair."},
    ],
}


def label_json(record: dict) -> str:
    return json.dumps({"meta": {"results": {"skip": 0, "limit": 1, "total": 1}}, "results": [record]}, indent=2)


class FakeWeb:
    """Stands where balm.core.weblookup.WebLookup stands. Every request is
    built with the REAL builders (fetch_url / build_query), so an engine that
    hands over anything but a medicine name fails exactly as it would live."""

    def __init__(self):
        self.available = True
        self.calls: list[dict] = []
        self.fail_sources: set[str] = set()
        self.fail_search = False
        self.fail_all = False
        self.cut_label = False       # hand back the label cut off, as a long one arrives

    def state(self) -> dict:
        return {"available": self.available, "reason": "" if self.available else weblookup.NOT_SET_UP}

    def sent(self) -> str:
        """Everything that 'left', as one string (for leak checks)."""
        return "\n".join(c["wire"] for c in self.calls)

    def fetch(self, source, *, name=None, number=None, page=None, about=None, max_chars=50000,
              user_id, purpose):
        url = weblookup.fetch_url(source, name=name, number=number, page=page)
        subject = name if name is not None else about
        assert isinstance(subject, weblookup.Name), "a fetch is always about one medicine name"
        self.calls.append({"kind": "fetch", "source": source, "name": str(name) if name is not None else None,
                           "number": number, "page": page, "about": str(subject), "wire": url,
                           "user_id": user_id, "purpose": purpose})
        if self.fail_all or source in self.fail_sources:
            raise weblookup.LookupUnavailable("synthetic gateway failure")
        text = self._answer(source, name, number, page)
        cut = source in ("label", "label.any") and self.cut_label and "monitor closely" in text
        if cut:  # stop in the middle of the interactions section, before the label's own ids
            text = text[: text.index("monitor closely") + 30]
        return weblookup.WebPage(url=url, ok=bool(text), status=200, text=text, cut=cut)

    def _answer(self, source, name, number, page) -> str:
        key = str(name or "").casefold()
        if source == "rxnorm.id":
            hit = RXNORM.get(key)
            return json.dumps({"idGroup": {"rxnormId": [hit[0]]} if hit else {}})
        if source == "rxnorm.ingredients":
            for rxcui, ingredients in RXNORM.values():
                if rxcui == number:
                    return json.dumps({"relatedGroup": {"conceptGroup": [
                        {"tty": "BN", "conceptProperties": [{"name": "Ignored brand", "rxcui": "1"}]},
                        {"tty": "IN", "conceptProperties": [{"name": n, "rxcui": r} for n, r in ingredients]}]}})
            return json.dumps({"relatedGroup": {}})
        if source == "label.terms":
            rows = LABEL_TERMS.get(key)
            return json.dumps({"results": rows}) if rows else NOT_FOUND
        if source == "label":
            return label_json(LABELS[str(name)]) if str(name) in LABELS else NOT_FOUND
        if source == "label.any":
            both = {**LABELS, **LABELS_ANY}
            return label_json(both[str(name)]) if str(name) in both else NOT_FOUND
        if source == "medlineplus.link":
            address = MEDLINEPLUS.get(number)
            entries = [{"title": {"_value": "x"}, "link": [{"href": address + "?utm_source=test"}]}] if address else []
            return json.dumps({"feed": {"entry": entries}})
        if source == "medlineplus.page":
            return PAGES.get(page, "")
        raise AssertionError(f"unexpected source {source}")

    def search(self, names, words=("interaction",), *, limit=6, include_domains=(), user_id, purpose):
        query = weblookup.build_query(names, words)
        self.calls.append({"kind": "search", "source": "search", "names": [str(n) for n in names], "words": list(words),
                           "wire": query, "user_id": user_id, "purpose": purpose})
        if self.fail_all or self.fail_search:
            raise weblookup.LookupUnavailable("synthetic gateway failure")
        rows = SEARCH.get(frozenset(str(n).casefold() for n in names), [])
        return [weblookup.WebHit(title=r["title"], url=r["url"], snippet=r["snippet"]) for r in rows[:limit]]


class PairLit:
    """The literature service: papers by the pair of names in the query."""

    def __init__(self):
        self.calls: list[dict] = []
        self.papers: dict[frozenset, list[LitHit]] = {}
        self.fail = False

    def add(self, a: str, b: str, *, pmid="70000001", title=None, snippet=None) -> None:
        self.papers.setdefault(frozenset({a.casefold(), b.casefold()}), []).append(LitHit(
            pmid=pmid, title=title or f"Invented study of {a} taken with {b}", journal="Journal of Tests",
            year=2025, snippet=snippet or f"Synthetic abstract: {a} with {b} changed an invented measure.",
            score=0.9))

    def search(self, query, *, k=10, user_id, purpose):
        self.calls.append({"query": query, "k": k, "user_id": user_id, "purpose": purpose})
        if self.fail:
            raise ai_mod.AIUnavailable("synthetic literature failure")
        low = query.casefold()
        for names, hits in self.papers.items():
            if all(n in low for n in names):
                return hits[:k]
        return [LitHit(pmid="70000099", title="An unrelated invented paper", journal="Journal of Tests",
                       year=2024, snippet="Nothing about the medicines asked for.", score=0.1)]


class EchoAI:
    """The reasoning model: for each pair in the prompt one "what" statement
    citing that pair's first excerpt, plus whatever a test adds."""

    def __init__(self):
        self.calls: list[dict] = []
        self.fail: str | None = None          # "unavailable" | "timeout" | "truncated"
        self.extra: dict[str, list[dict]] = {}  # pair id -> more statements
        self.raw: str | None = None           # a fixed reply instead
        self.hold = None                      # a threading.Event the reply waits for

    def chat(self, messages, *, role="chat", max_tokens=ai_mod.MAX_OUTPUT_TOKENS, temperature=0.2,
             json_mode=False, purpose, user_id):
        self.calls.append({"messages": messages, "role": role, "json_mode": json_mode, "purpose": purpose,
                           "user_id": user_id, "max_tokens": max_tokens})
        if self.hold is not None:
            self.hold.wait(20)
        if self.fail == "timeout":
            raise ai_mod.AITimeout("synthetic timeout")
        if self.fail == "truncated":
            raise ai_mod.AITruncated("synthetic cut-off")
        if self.fail:
            raise ai_mod.AIUnavailable("synthetic gate failure")
        if self.raw is not None:
            return AIResult(text=self.raw, model=ai_mod.MODELS["reason"], tokens_in=10, tokens_out=5)
        pairs = []
        for block in re.split(r"(?m)^PAIR ", messages[-1]["content"])[1:]:
            pid = block.split(":", 1)[0].strip()
            first = re.search(r"(?m)^\[(S\d+)\]", block).group(1)
            pairs.append({"pair": pid, "statements": [
                {"kind": "what", "text": f"Synthetic summary for {pid}.", "sources": [first]},
                *self.extra.get(pid, [])]})
        return AIResult(text=json.dumps({"pairs": pairs}), model=ai_mod.MODELS["reason"],
                        tokens_in=100, tokens_out=50)

    def prompt_text(self) -> str:
        return "\n".join(m["content"] for call in self.calls for m in call["messages"])


def install(harness, monkeypatch):
    """Put the three fakes behind the app: (web, lit, ai)."""
    web, lit, ai = FakeWeb(), PairLit(), EchoAI()
    monkeypatch.setattr(interactions, "web_client", lambda: web)
    harness.app.state.lit = lit
    harness.app.state.ai = ai
    return web, lit, ai


def offer_scope(monkeypatch) -> None:
    """Make the web-lookup consent one the server can record (it is until
    balm.core.consent lists it itself)."""
    if interactions.LOOKUP_SCOPE not in consent_mod.SCOPES:
        monkeypatch.setattr(consent_mod, "SCOPES", (*consent_mod.SCOPES, interactions.LOOKUP_SCOPE))


def allow(ac, scope, allowed=True) -> None:
    consent_mod.set_consent(ac.user["id"], scope, allowed, actor_id=ac.user["id"])


def add_med(ac, name, **more) -> dict:
    r = ac.post("/api/meds/meds", json={"name": name, "start_day": "2026-01-05", **more})
    assert r.status_code == 200, r.text
    return r.json()["data"]["med"]


def wait_job(ac, job_id, timeout=30.0) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        r = ac.get(f"/api/meds/interactions/jobs/{job_id}")
        assert r.status_code == 200, r.text
        job = r.json()["data"]
        if job["status"] in ("done", "failed"):
            return job
        assert time.monotonic() < deadline, f"check did not finish: {job}"
        time.sleep(0.05)


def run_check(ac, mode="web", extras=None) -> tuple[dict, dict]:
    """Start a check, wait for it -> (job view, GET /api/meds/interactions data)."""
    r = ac.post("/api/meds/interactions/check", json={"mode": mode, "extras": extras or []})
    assert r.status_code == 200, r.text
    job = wait_job(ac, r.json()["data"]["job_id"])
    return job, ac.get("/api/meds/interactions").json()["data"]
