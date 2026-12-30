"""Echo: count repeated wording, not independent observations. Request-local only."""
import re
from collections import defaultdict
from collections.abc import Mapping


_LABELS = ("family", "historical", "negated", "possible",
           "hypothetical", "unmarked")
_FILLER = frozenset(
    "the and that this for with from was were are has have been patient "
    "visit summary detail note record records chart reviewed review updated "
    "history documented information file details other see please above below"
    .split()
)
_REPORTING = ("documented", "noted", "recorded")
_PREFIX = re.compile(r"^\s*(?:Summary|Detail):\s*")
_WORD = re.compile(r"[^\W\d_]+")


def _get(row, name):
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _informative(text):
    if len(text) < 44:
        return False
    words = _WORD.findall(text)
    content = {w.casefold() for w in words if len(w) >= 3} - _FILLER
    return len(words) >= 8 and len(content) >= 4


def _key(row):
    if any(_get(row, name) is not False for name in ("cut_left", "cut_right")):
        return None
    label, flags = _get(row, "label"), _get(row, "flags")
    if label not in _LABELS or not isinstance(flags, (list, tuple)):
        return None
    if not all(isinstance(f, str) and f.strip() for f in flags):
        return None
    parts = [_get(row, name) for name in ("before", "match", "after")]
    if not all(isinstance(s, str) for s in parts):
        return None
    before, match, after = parts
    if not any(c.isalnum() for c in match):
        return None
    # Reconstruct literal boundaries before collapsing whitespace.
    tokens = tuple((_PREFIX.sub("", before, count=1) + match + after).split())
    text = " ".join(tokens)
    if not _informative(text) or any(mark in text for mark in ("...", "…", "?", "!")):
        return None
    context = (label, tuple(sorted(flags)), tuple(match.split()))
    return context, tokens


def _long(tokens):
    return (len(" ".join(tokens)) >= 72
            and sum(any(c.isalpha() for c in w) for w in tokens) >= 14)


def _variants(tokens):
    # One allowlisted edit preserves all but at most two adjacent bigrams.
    # Every other token, including punctuation and case, must match literally.
    for i, word in enumerate(tokens):
        if word == "the":
            yield tokens[:i] + tokens[i + 1:]
        elif word in _REPORTING:
            for other in _REPORTING:
                if word < other:
                    yield tokens[:i] + (other,) + tokens[i + 1:]


def _near(buckets, docs):
    eligible = {k: v for k, v in buckets.items() if _long(k[1])}
    pairs = set()
    for (context, tokens), members in eligible.items():
        for variant in _variants(tokens):
            others = eligible.get((context, variant), ())
            for a in members:
                for b in others:
                    if docs[a] != docs[b]:
                        pairs.add((min(a, b), max(a, b)))
    return [{"a": a, "b": b} for a, b in sorted(pairs)]


def analyze(rows):
    """Return mention-indexed wording groups and direct near pairs."""
    docs = []
    buckets = defaultdict(list)
    for i, row in enumerate(rows):
        doc = _get(row, "doc")
        doc = doc if isinstance(doc, str) and doc.strip() else None
        docs.append(doc)
        key = _key(row) if doc is not None else None
        if key is not None:
            buckets[key].append(i)

    groups = []
    grouped = set()
    for members in buckets.values():
        count = len({docs[i] for i in members})
        if count >= 2:
            groups.append(dict(members=members, documents=count, kind="exact"))
            grouped.update(members)

    repeated = len(groups)
    groups.extend(
        dict(members=[i], documents=int(doc is not None), kind="single")
        for i, doc in enumerate(docs) if i not in grouped
    )
    groups.sort(key=lambda group: group["members"][0])
    return {
        "records": len(set(docs) - {None}),
        "groups": groups,
        "near": _near(buckets, docs),
        "repeated": repeated,
    }

def repeated_lines(excerpts):
    """Bounded exact-line advisory for Ask's selected text, not a source ranking.

    Check complete displayed lines only, not semantic similarity or general
    agreement. A shared line could be a template. Keep identifiers in memory.
    """
    owner = {}
    for ex in excerpts:
        r = ex.record
        if r.ai or not r.ref or r.card not in ('visit', 'records', 'case'):
            continue
        for line in ex.text.splitlines():
            word = ' '.join(_PREFIX.sub('', line, count=1).split())
            if not _informative(word) or '…' in word or '...' in word:
                continue
            if owner.setdefault(word, r.ref) != r.ref:
                return True
    return False
