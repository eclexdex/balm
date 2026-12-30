"""AI read assist and report concordance for the imaging lane.

All AI access goes through balm.core.ai (jobs get it on JobContext.ai);
prompts are built here, model output is parsed defensively — a malformed
reply degrades to a labelled parse error, never a crash, never a fake.

ERRATA E19 — the threaded read (second half of this module) is what the read
job runs: the prompts of one conversation, the parsers of its replies, the
frozen pictures-only verdict, and the code that compares where the record puts
a problem with what that verdict showed.

ERRATA E18 — the connected image read (first half). Every series was read twice
by the same model: once from the pictures alone and once with the person's own
record attached; each finding's BASIS came from comparing the two reads in code
(`reconcile`). The job no longer runs it. Its prompt, parser and basis rules
stay here because drafts it stored carry a basis that the page, the report
check (`concordance_view`) and the swarm still put into words.

There are no confidence numbers in either: on real cases the model's stated
confidence tracked nothing, so it is neither asked for nor stored.
"""
from __future__ import annotations

import json
import re

DRAFT_NOTE = "AI draft — review before acting. Not a diagnosis."
BASES = ("both", "history_only", "pictures_only", "not_compared")
BASIS_METHOD = "rules-1"          # place + picture numbers + wording, compared in code
MAX_FINDINGS_PER_READ = 24        # findings kept from one reply
MAX_SLICES = 40                   # picture numbers kept on one finding

_MODALITY_WORDS = {
    "CR": "X-ray", "DX": "X-ray", "MG": "mammogram", "CT": "CT", "MR": "MRI",
    "US": "ultrasound", "NM": "nuclear medicine scan", "PT": "PET", "XA": "X-ray angiography",
    "RF": "fluoroscopy", "IO": "dental X-ray", "PX": "dental panoramic X-ray",
}
_BODY_WORDS = {
    "CSPINE": "cervical spine", "TSPINE": "thoracic spine", "LSPINE": "lumbar spine",
    "SSPINE": "sacral spine", "TLSPINE": "thoracolumbar spine", "LSSPINE": "lumbosacral spine",
    "CTSPINE": "cervicothoracic spine", "IAC": "internal auditory canals", "TMJ": "jaw joint",
}

_READ_HEAD = (
    "You are reading one series of a medical imaging study and writing a first-pass draft. "
    "A doctor will check it. It is not a report and not a diagnosis.")

_READ_STEPS = """\
How to read it:
1. Go through the structures in turn (bones and joints, soft tissues, organs, vessels, fluid spaces and anything else in view) and follow each one across the pictures.
2. For every abnormal finding give its location (the anatomy, and the side if the pictures show it), the picture numbers that show it, and its appearance: size, shape, margins, and how bright or dark it is next to what surrounds it.
3. If the series looks normal, say so plainly: set "normal" to true and leave "findings" empty. A normal series is a complete answer.
4. Report only what these pictures show. Do not guess, and do not name a cause the pictures cannot show. Anything that cannot be judged from these pictures goes under "limits".
5. A skin marker (a small bright capsule or dot the technologist put on the skin) points at a spot of interest. It is not pathology: do not list it as a finding.

Reply with ONLY a JSON object, no prose, in this shape:
{"normal": true or false,
 "findings": [{"region": "short anatomy area", "slices": [picture numbers], "finding": "what it looks like, in one or two plain sentences"}],
 "limits": "what could not be judged from these pictures, or an empty string"}"""

_RECORD_LEAD = ("From this person's own record, attached for context. "
                "It may be incomplete or out of date:")
_RECORD_RULE = (
    "The record says what the study was for. It is not a finding. List something only if you can "
    "see it in these pictures. If the record mentions something these pictures do not show, say so "
    "under \"limits\" and do not list it as a finding.")

CONCORDANCE_SYSTEM = """\
You compare a radiologist's report with an AI draft for the same study.
Reply with ONLY JSON, no prose, in this shape:
{"agreements": [{"item": "...", "report_quote": "short quote from the report",
                 "draft_quote": "short quote from the AI draft"}],
 "disagreements": [{"item": "...", "report_quote": "...", "draft_quote": "...",
                    "note": "why they conflict"}],
 "missed": [{"item": "...", "report_quote": "in the report but absent from the draft"}]}
Every entry MUST quote from both texts where both exist. Never invent quotes."""


# ------------------------------------------------------------------ prompts
def expand_shorthand(text: str) -> str:
    """Radiology shorthand in a description, spelled out ("W WO" -> "with and
    without"). The rule lives with the swarm's content reader (ERRATA E17) so
    both say the same thing; without that module the text is left as written."""
    try:
        from balm.lanes.swarm.engine.sources import expand_imaging_shorthand  # noqa: PLC0415
    except Exception:  # noqa: BLE001 — an install without the swarm lane
        return str(text or "")
    return expand_imaging_shorthand(str(text or ""))


def _plain(text, cap: int = 200) -> str:
    out = "".join(ch if ch.isprintable() else " " for ch in str(text or ""))
    return " ".join(out.split())[:cap]


def modality_name(code: str) -> str:
    code = str(code or "").upper()
    return _MODALITY_WORDS.get(code, code)


def modality_words(code: str) -> str:
    code = str(code or "").upper()
    name = _MODALITY_WORDS.get(code)
    return f"{name} ({code})" if name else (code or "not recorded")


def body_part_words(raw: str) -> str:
    raw = _plain(raw, 64)
    return _BODY_WORDS.get(raw.upper().replace(" ", ""), raw.replace("_", " ").lower())


def build_read_prompt(facts: dict, numbers: list[int], total: int, record: str = "") -> str:
    """The prompt for ONE read of ONE series. `facts`: modality, body_part,
    desc, plane, view, laterality, stack — nothing else, so the read without
    `record` knows only what the scanner wrote about the series. `numbers` are
    the picture numbers sent (1-based positions in the series, each picture
    captioned "Picture N of total"). With `record` (the person's own record,
    plain text) this is the connected read; without it the context-free one."""
    lines = [_READ_HEAD, "", f"Modality: {modality_words(facts.get('modality'))}"]
    body = body_part_words(facts.get("body_part"))
    if body:
        lines.append(f"Body part: {body}")
    desc = _plain(expand_shorthand(facts.get("desc")), 200)
    lines.append(f"Series: {desc}" if desc else "Series: no description recorded")
    for label, key in (("Plane", "plane"), ("View", "view"), ("Side", "laterality")):
        value = _plain(facts.get(key), 60)
        if value:
            lines.append(f"{label}: {value}")
    count = len(numbers)
    if total <= 1:
        lines.append("Pictures: this series has one picture. It follows, labelled \"Picture 1 of 1\".")
    elif count <= 1:
        lines.append(f"Pictures: this series has {total} pictures; one of them follows, labelled with "
                     f"its own number, \"Picture N of {total}\".")
    else:
        which = (f"all {total} pictures of this series follow in order" if count >= total
                 else f"this series has {total} pictures; {count} evenly spaced ones follow in order")
        kind = "" if facts.get("stack", True) else " They are separate views of the same area, not slices through it."
        lines.append(f"Pictures: {which}. Each is labelled with its own number, \"Picture N of {total}\"; "
                     f"use N to say where a finding is.{kind}")
    record = str(record or "").strip()
    if record:
        lines += ["", _RECORD_LEAD, "<<<RECORD", record, "RECORD>>>", _RECORD_RULE]
    lines += ["", _READ_STEPS]
    return "\n".join(lines)


def build_concordance_user_prompt(report_text: str, draft_findings: list[dict]) -> str:
    findings = json.dumps(concordance_view(draft_findings), ensure_ascii=True, indent=1)
    return (
        "RADIOLOGIST REPORT (pasted by the person):\n<<<REPORT\n"
        f"{report_text[:20000]}\nREPORT>>>\n\n"
        f"AI DRAFT FINDINGS (model output, labelled AI draft):\n<<<DRAFT\n{findings}\nDRAFT>>>\n"
        "List agreements, disagreements, and items the draft missed."
    )


_BASIS_WORDS = {
    "both": "reported with and without the person's history attached",
    "history_only": "reported only when the person's history was attached",
    "pictures_only": "reported only without the person's history attached",
    "not_compared": "read without the person's history; no second read to compare with",
}


def concordance_view(findings: list[dict]) -> list[dict]:
    """A draft's findings as the report check should see them: the words, and
    which read reported each — no ids, no picture references, no numbers."""
    out = []
    for f in findings or []:
        if not isinstance(f, dict) or not str(f.get("finding") or "").strip():
            continue
        row = {"region": str(f.get("region") or "unspecified"), "finding": str(f.get("finding"))}
        if f.get("with_history"):
            row["with_history_attached"] = str(f["with_history"])
        if f.get("basis") in _BASIS_WORDS:
            row["basis"] = _BASIS_WORDS[f["basis"]]
        out.append(row)
    return out


# ------------------------------------------------------------------ parsing
def _strip_fences(text: str) -> str:
    t = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if m:
        t = m.group(1).strip()
    # tolerate a leading/trailing prose sentence around a JSON object
    start, end = t.find("{"), t.rfind("}")
    if start >= 0 and end > start:
        t = t[start:end + 1]
    return t


_RANGE = re.compile(r"^\s*(\d{1,5})\s*(?:-|–|—|to|through)\s*(\d{1,5})\s*$", re.I)
_SLICE_KEYS = ("slices", "pictures", "frames", "images", "slice", "picture", "frame", "image")


def _numbers(value, out: list[int], depth: int = 0) -> None:
    if isinstance(value, bool) or value is None or depth > 2:
        return
    if isinstance(value, int):
        out.append(value)
    elif isinstance(value, float):
        if value.is_integer():
            out.append(int(value))
    elif isinstance(value, str):
        for part in re.split(r"[,;]", value):
            m = _RANGE.match(part)
            if m:
                lo, hi = sorted((int(m.group(1)), int(m.group(2))))
                out.extend(range(lo, min(hi, lo + 4 * MAX_SLICES) + 1))
            elif part.strip().isdigit():
                out.append(int(part.strip()))
    elif isinstance(value, (list, tuple)):
        for v in value[:4 * MAX_SLICES]:
            _numbers(v, out, depth + 1)


def parse_slices(item: dict, allowed=None) -> list[int]:
    """Picture numbers a finding names, as integers: [12, 13], "12-15" and
    [[12, 15]] all work. With `allowed` (the numbers actually sent) anything
    else is dropped — a finding never points at a picture the model was not shown."""
    found: list[int] = []
    for key in _SLICE_KEYS:
        if key in item:
            _numbers(item.get(key), found)
            break
    keep = sorted({n for n in found if (n in allowed if allowed is not None else n >= 0)})
    return keep[:MAX_SLICES]


def parse_read(text: str, numbers=None) -> dict:
    """One read's reply -> {status, normal, findings[{region, finding, slices}],
    limits, raw}. Anything that is not the asked-for JSON is a parse_error with
    no findings. `normal` is True only when the reply says so AND lists nothing."""
    raw = text or ""
    bad = {"status": "parse_error", "normal": None, "findings": [], "limits": "", "raw": raw[:4000]}
    try:
        obj = json.loads(_strip_fences(raw))
    except (ValueError, TypeError):
        return bad
    stated, limits = None, ""
    if isinstance(obj, dict) and (isinstance(obj.get("findings"), list)
                                  or isinstance(obj.get("normal"), bool)):
        items = obj["findings"] if isinstance(obj.get("findings"), list) else []
        stated = obj["normal"] if isinstance(obj.get("normal"), bool) else None
        limits = _plain(obj.get("limits") if isinstance(obj.get("limits"), str) else "", 400)
    elif isinstance(obj, list) and obj:
        items = obj
    else:
        return bad
    allowed = set(numbers) if numbers is not None else None
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        finding = str(it.get("finding") or it.get("text") or "").strip()
        if not finding:
            continue
        out.append({
            "region": str(it.get("region") or "unspecified").strip()[:120] or "unspecified",
            "finding": finding[:800],
            "slices": parse_slices(it, allowed),
        })
        if len(out) >= MAX_FINDINGS_PER_READ:
            break
    if isinstance(obj, list) and not out:
        return bad
    if out:
        normal = False
    else:
        normal = stated  # True, False, or None when the reply did not say
    return {"status": "ok", "normal": normal, "findings": out, "limits": limits, "raw": raw[:4000]}


def parse_findings(text: str) -> dict:
    """Kept name (pre-E18 callers): parse_read without a picture-number check."""
    return parse_read(text)


# ------------------------------------------------------------------ basis
# Which read reported a finding: decided here, by comparing the two reads of
# one series. Two findings are the SAME finding when they are at the same place
# (anatomy words agree; side, position and numbered levels do not conflict),
# on the same or neighbouring pictures when both reads named pictures, say the
# same kind of thing (their wording shares content beyond the place words), and
# agree on whether it is present. Naming the same pictures of a multi-picture
# series is evidence of its own, so the wording then has less to prove; when
# picture numbers cannot tell places apart (one X-ray, or a read that named no
# pictures) the wording carries it alone. The rules lean towards NOT matching:
# a missed match shows two rows that quote each other (`other_read_said`); a
# false match would claim a history-prompted finding was seen in the pictures alone.
REGION_MIN = 0.5
TEXT_MIN = 0.34            # share of the shorter sentence's content words that must agree
TEXT_MIN_SAME_PICTURES = 0.2

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an the of in on at to and or with without for from by is are was were be been there this "
    "that these those which it its as than then also but".split())
_VAGUE = frozenset(
    "mild mildly moderate moderately severe severely marked markedly small large tiny slight "
    "slightly subtle minimal minimally focal diffuse possible possibly probable probably likely "
    "suspected suspicious consistent suggestive suggesting suggest compatible represent "
    "representing may could appear appearing seen noted visible identified present demonstrated "
    "show showing shown measuring measure approximately about area region aspect portion part "
    "level side near adjacent along within involving involve known new old acute chronic finding "
    "change abnormal abnormality signal intensity density mm cm".split())
_AXES = (
    ({"left"}, {"right"}),
    ({"proximal"}, {"distal"}),
    ({"anterior", "ventral", "volar", "palmar"}, {"posterior", "dorsal"}),
    ({"medial"}, {"lateral"}),
    ({"upper", "superior", "cranial"}, {"middle", "mid"}, {"lower", "inferior", "caudal"}),
)
_POSITION = frozenset().union(*(g for axis in _AXES for g in axis)) | {"bilateral", "central", "peripheral"}
_GENERIC = frozenset("bone joint tissue soft space body structure wall surface margin".split())
_SYN: dict[str, str] = {}
for _canon, _words in (
    ("lesion", "lesion mass nodule tumor tumour neoplasm focus foci growth"),
    ("fracture", "fracture fractured break broken"),
    ("edema", "edema oedema edematous swelling swollen"),
    ("bright", "bright hyperintense hyperintensity hyperdense hyperdensity hyperechoic"),
    ("dark", "dark hypointense hypointensity hypodense hypodensity hypoechoic lucent lucency"),
    ("fluid", "fluid effusion collection"),
    ("narrow", "narrow narrowing narrowed stenosis stenotic"),
    ("wear", "degenerative degeneration arthritis osteoarthritis arthrosis arthropathy spondylosis"),
    ("tear", "tear torn rupture ruptured"),
    ("shift", "displaced displacement dislocation dislocated subluxation subluxed malalignment"),
    ("thick", "thick thickening thickened enlarged enlargement"),
    ("dense", "sclerosis sclerotic calcification calcified"),
    ("bulge", "bulge bulging protrusion protruding herniation herniated extrusion extruded"),
    ("cyst", "cyst cystic ganglion"),
    ("opacity", "opacity opacification consolidation infiltrate infiltration"),
    ("enhance", "enhance enhancing enhancement enhanced"),
    ("erosion", "erosion erosive eroded"),
):
    for _w in _words.split():
        _SYN[_w] = _canon
_BRIGHT = re.compile(r"\b(?:high|increased|elevated)\s+(?:t[12]\s+|stir\s+)?signal(?:\s+intensity)?")
_DARK = re.compile(r"\b(?:low|decreased|reduced)\s+(?:t[12]\s+|stir\s+)?signal(?:\s+intensity)?")
_SPINE = re.compile(r"\b([ctls])(\d{1,2})\s*[-/–]\s*([ctls]?)(\d{1,2})\b")
# A sentence that says something is absent or normal. Only its opening, or its
# closing verdict, decides: "a lesion with no surrounding edema" is a finding.
_NEGATIVE = re.compile(
    r"^\W*(?:no|normal|unremarkable|intact|preserved|negative|without|within normal)\b"
    r"|^\W*there (?:is|are) no\b"
    r"|\b(?:is|are|appears?|looks?|remains?) (?:normal|intact|unremarkable|preserved)\W*$"
    r"|\bnot (?:seen|identified|visualized|visualised|present|evident)\W*$", re.I)


def _singular(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("sses", "uses", "xes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _tokens(text: str) -> set[str]:
    text = str(text or "").lower()
    text = _SPINE.sub(lambda m: f"{m.group(1)}{m.group(2)} {m.group(3) or m.group(1)}{m.group(4)}", text)
    text = _DARK.sub(" dark ", _BRIGHT.sub(" bright ", text))
    out = set()
    for word in _WORD.findall(text):
        word = _singular(word)
        if word not in _STOP:
            out.add(_SYN.get(word, word))
    return out


class _Finding:
    """One parsed finding plus what the matcher needs from it."""

    def __init__(self, item: dict):
        self.item = item
        region = str(item.get("region") or "")
        self.text = _tokens(item.get("finding"))
        # The stated region; a finding without one is placed by its own sentence.
        self.region = _tokens(region) if region.strip().lower() not in ("", "unspecified") else set()
        self.place = self.region or set(self.text)
        self.slices = [int(n) for n in item.get("slices") or []]
        self.negative = bool(_NEGATIVE.search(str(item.get("finding") or "")))


def _place_score(a: set[str], b: set[str]) -> float:
    """0..1: how well two place descriptions agree; 0 when they conflict."""
    for axis in _AXES:
        ia = {i for i, group in enumerate(axis) if a & group}
        ib = {i for i, group in enumerate(axis) if b & group}
        if ia and ib and ia.isdisjoint(ib):
            return 0.0                      # left vs right, distal vs proximal, …
    na = {t for t in a if any(ch.isdigit() for ch in t)}
    nb = {t for t in b if any(ch.isdigit() for ch in t)}
    if na and nb and na != nb:
        return 0.0                          # L4-L5 is not L5-S1; rib 5 is not rib 6
    core_a, core_b = a - _POSITION - _VAGUE, b - _POSITION - _VAGUE
    spec_a, spec_b = core_a - _GENERIC, core_b - _GENERIC
    if spec_a and spec_b:
        core_a, core_b = spec_a, spec_b     # "joint" alone does not make two joints one
    shared = core_a & core_b
    if not shared:
        return 0.0
    return len(shared) / min(len(core_a), len(core_b))


def _text_score(a: _Finding, b: _Finding) -> float:
    """0..1: shared content of the two sentences, with the words of the stated
    regions, position words, vague words and bare numbers left out — agreeing on
    WHERE is not agreeing on WHAT."""
    drop = a.region | b.region | _POSITION | _VAGUE
    ta = {t for t in a.text - drop if not t.isdigit()}
    tb = {t for t in b.text - drop if not t.isdigit()}
    if not ta and not tb:
        return 1.0      # neither says more than "this place is abnormal"
    if not ta or not tb:
        return 0.0      # one names a finding, the other only the place
    return len(ta & tb) / min(len(ta), len(tb))


def _near(a: _Finding, b: _Finding, informative: bool, tolerance: int):
    """True/False when both reads named pictures of a multi-picture series, else None."""
    if not informative or not a.slices or not b.slices:
        return None
    return min(abs(x - y) for x in a.slices for y in b.slices) <= tolerance


def _same_place(a: _Finding, b: _Finding, informative: bool, tolerance: int) -> float:
    score = _place_score(a.place, b.place)
    if score < REGION_MIN or _near(a, b, informative, tolerance) is False:
        return 0.0
    return score


def _same_finding(a: _Finding, b: _Finding, informative: bool, tolerance: int) -> float:
    place = _same_place(a, b, informative, tolerance)
    if not place or a.negative != b.negative:
        return 0.0
    near = _near(a, b, informative, tolerance)
    text = _text_score(a, b)
    if text < (TEXT_MIN_SAME_PICTURES if near else TEXT_MIN):
        return 0.0
    return place + text + (0.25 if near else 0.0)


def _norm(text) -> str:
    return " ".join(str(text or "").lower().split()).rstrip(".")


def reconcile(without: list[dict], with_history: list[dict], *, informative: bool = True,
              tolerance: int = 2) -> list[dict]:
    """The findings of one series with their basis, from its two reads.

    `without` — findings of the read from the pictures alone; `with_history` —
    findings of the read with the record attached (both as parse_read gives
    them). `informative`: picture numbers tell places apart (a multi-picture
    series); `tolerance`: how many pictures apart still counts as the same place.

    -> [{region, finding, slices, basis, with_history?, other_read_said?}]
    basis "both": the two reads reported the same finding (`finding` is the
    wording of the read without history; `with_history` the other wording when
    it differs). "pictures_only" / "history_only": only that read reported it;
    `other_read_said` carries what the other read wrote about the same place,
    when it wrote something different there."""
    a_list = [_Finding(f) for f in without or []]
    b_list = [_Finding(f) for f in with_history or []]
    scored = []
    for i, a in enumerate(a_list):
        for j, b in enumerate(b_list):
            s = _same_finding(a, b, informative, tolerance)
            if s:
                scored.append((s, i, j))
    scored.sort(key=lambda t: (-t[0], t[1], t[2]))
    pair_a: dict[int, int] = {}
    pair_b: dict[int, int] = {}
    for _s, i, j in scored:
        if i not in pair_a and j not in pair_b:
            pair_a[i], pair_b[j] = j, i

    def other_said(x: _Finding, others: list[_Finding]):
        best = max(others, key=lambda o: _same_place(x, o, informative, tolerance), default=None)
        if best is None or not _same_place(x, best, informative, tolerance):
            return None
        said = str(best.item.get("finding") or "")
        return said[:400] if _norm(said) != _norm(x.item.get("finding")) else None

    out = []
    for i, a in enumerate(a_list):
        row = {"region": a.item.get("region") or "unspecified", "finding": a.item.get("finding") or "",
               "slices": list(a.slices)}
        if i in pair_a:
            b = b_list[pair_a[i]]
            row["basis"] = "both"
            row["slices"] = sorted(set(a.slices) | set(b.slices))[:MAX_SLICES]
            if _norm(b.item.get("finding")) != _norm(a.item.get("finding")):
                row["with_history"] = str(b.item.get("finding") or "")[:800]
        else:
            row["basis"] = "pictures_only"
            said = other_said(a, b_list)
            if said:
                row["other_read_said"] = said
        out.append((min(row["slices"]) if row["slices"] else 10 ** 9, 0, i, row))
    for j, b in enumerate(b_list):
        if j in pair_b:
            continue
        row = {"region": b.item.get("region") or "unspecified", "finding": b.item.get("finding") or "",
               "slices": list(b.slices), "basis": "history_only"}
        said = other_said(b, a_list)
        if said:
            row["other_read_said"] = said
        out.append((min(row["slices"]) if row["slices"] else 10 ** 9, 1, j, row))
    out.sort(key=lambda t: t[:3])
    return [row for *_k, row in out]


def single_read(findings: list[dict]) -> list[dict]:
    """Findings of a series that got one read only: nothing to compare with."""
    return [{"region": f.get("region") or "unspecified", "finding": f.get("finding") or "",
             "slices": list(f.get("slices") or []), "basis": "not_compared"} for f in findings or []]


def mark_elsewhere(findings: list[dict], limit: int = 4) -> None:
    """For a finding only the read WITH history reported: name the other series
    in which the read WITHOUT history flagged the same area (in place). On an
    MRI the context-free read tends to see a lesion on one or two fluid-sensitive
    series only; this keeps the rest from looking unsupported."""
    seen = [(f, _Finding(f)) for f in findings if f.get("basis") in ("both", "pictures_only", "not_compared")]
    for f in findings:
        if f.get("basis") != "history_only":
            continue
        me = _Finding(f)
        names: list[str] = []
        for other, o in seen:
            if other.get("series") == f.get("series") or o.negative != me.negative:
                continue
            name = str(other.get("series_name") or "")
            if name and name not in names and _place_score(me.place, o.place) >= REGION_MIN:
                names.append(name)
        if names:
            f["also_without_history"] = names[:limit]


# ------------------------------------------------------------------ concordance
def _cited(entry: dict) -> dict:
    keep = {}
    for k in ("item", "report_quote", "draft_quote", "note"):
        v = entry.get(k)
        if v is not None and str(v).strip() != "":
            keep[k] = str(v)[:600]
    return keep


def parse_concordance(text: str) -> dict:
    """Chat model output -> {status, agreements, disagreements, missed}."""
    raw = text or ""
    try:
        obj = json.loads(_strip_fences(raw))
    except (ValueError, TypeError):
        return {"status": "parse_error", "agreements": [], "disagreements": [],
                "missed": [], "raw": raw[:4000]}
    if not isinstance(obj, dict):
        return {"status": "parse_error", "agreements": [], "disagreements": [],
                "missed": [], "raw": raw[:4000]}

    def bucket(name):
        v = obj.get(name)
        if not isinstance(v, list):
            return []
        out = []
        for it in v:
            if isinstance(it, dict) and (it.get("item") or it.get("report_quote")):
                out.append(_cited(it))
        return out[:50]

    res = {
        "status": "ok",
        "agreements": bucket("agreements"),
        "disagreements": bucket("disagreements"),
        "missed": bucket("missed"),
        "raw": raw[:4000],
    }
    if not (res["agreements"] or res["disagreements"] or res["missed"]):
        return {"status": "parse_error", "agreements": [], "disagreements": [],
                "missed": [], "raw": raw[:4000]}
    return res


# ================================================================== the threaded read (ERRATA E19)
# ONE conversation: the model looks at lesion-centred batches of slices, series
# by series, comparing across series, and gives a verdict from the pictures
# alone. That verdict is frozen. Only then is it shown the person's record, and
# asked only what fits, what conflicts and how soon the person should be seen.
# What the read measured on a real study, and what each rule here answers:
#   - the model could not tell left from right, or back from palm, in any run:
#     directions come from the scan file (engine/orient.py) or are not named;
#   - it said "no stalk" in every run, about a structure it had not been shown:
#     absence may be claimed only for what the shown slices cover, and the code
#     keeps such statements apart from what was seen;
#   - given the history, its final verdict copied the history's location, a
#     deliberately false one included: the verdict is frozen before any history,
#     and the code, not the model, compares the record's location with it.
THREAD_METHOD = "threaded-1"
LOCATION_METHOD = "words-1"
HOW_SOON = ("emergency today", "within days", "within 1-2 weeks", "routine, weeks to months",
            "no follow-up needed", "cannot say")
MAX_FEATURES = 16
MAX_ANSWER_CHARS = 4000

_THREAD_HEAD = (
    "You are looking at one person's own medical pictures and writing a first-pass draft that a doctor "
    "will check. It is not a report and not a diagnosis.")
_THREAD_RULES = (
    "Describe only what you can actually see in the pictures shown in this conversation. When you cannot "
    "tell something from the pictures, say so plainly; do not guess and do not fill in what is merely "
    "typical. You are shown only some of the pictures of some of the series: never say that a structure or "
    "a sign is absent (for example \"no stalk\" or \"no fracture\") unless the pictures you were shown cover "
    "the place where it would be; otherwise say that it was not shown. Do not read out any text printed "
    "on the pictures.")
_MARKER_TEXT = (
    "Before a scan, a marker is sometimes taped on the skin over the area of concern: a small capsule that "
    "shows as a small bright oval or round spot sitting on the skin surface, outside the body. A marker only "
    "points at the area of concern. It is not a finding: never list it as one.")
_HOW_SHOWN = (
    "You will be shown one series at a time: a few neighbouring slices chosen around the marker when one "
    "was found, otherwise slices spread evenly across the series. Every picture is labelled with its series "
    "number and its picture number in that series. Pictures from earlier turns stay in this conversation, "
    "so you can compare series with each other.")
_HOW_SHOWN_VIEWS = (
    "Every picture of the examination is shown together. Each is labelled with its series number and its "
    "picture number in that series.")
_NO_SIDES = (
    "Which way the pictures face is NOT recorded in these files, and it cannot be told reliably from the "
    "pictures. So do not say that anything is on the left or the right, radial or ulnar, dorsal or volar "
    "(thumb side, little-finger side, palm side, back), medial or lateral, front or back. ")
_NO_SIDES_MARKER = (
    "Say where something is relative to the marker and to structures you can see, for example \"between "
    "the marker and the bone under it\".")
_NO_SIDES_PLAIN = (
    "Say where something is relative to structures you can see, for example \"at the end of the bone "
    "nearest the joint\".")
_FILE_SIDES = (
    "Which way the pictures face comes from the scan files and is stated with each series when it is "
    "shown. Use those stated directions and no others; where none is stated for a series, do not name "
    "sides for it. Do not turn the stated directions into thumb side or little-finger side, palm side or "
    "back (radial, ulnar, volar, dorsal): the files do not record how a limb was turned in the scanner.")

LOCATE_PURPOSE = "imaging_read_locate"
LOOK_PURPOSE = "imaging_read_look"
CHOOSE_PURPOSE = "imaging_read_choose"
VERDICT_PURPOSE = "imaging_read_verdict"
RECORD_PURPOSE = "imaging_read_record"
MARK_PURPOSE = "imaging_read_mark"
SUBTRACTION_PURPOSE = "imaging_read_subtraction"


def _kind_words(modalities) -> str:
    names = []
    for code in modalities or []:
        name = modality_name(code)
        if name and name not in names:
            names.append(name)
    return " and ".join(names) or "medical imaging"


def series_line(number: int, name: str, plane: str, total: int, stack: bool) -> str:
    """One line of the series list the model chooses from. `name` is the series
    description with radiology shorthand spelled out (ERRATA E17)."""
    count = (f"{total} slice{'' if total == 1 else 's'}" if stack
             else f"{total} separate picture{'' if total == 1 else 's'}")
    return f"  [{number}] {_plain(name, 120)}" + (f" - {plane} plane" if plane else "") + f", {count}"


def thread_system(*, modalities, body_part: str, laterality: str, lines: list[str], volumes: bool,
                  marker: bool, sides: str) -> str:
    """The conversation's standing instructions. `lines`: series_line() of each
    series. `volumes`: the study has slices to go through (else every picture is
    shown at once). `marker`: a skin marker is looked for. `sides`: "file" when
    at least one series' file says which way its pictures face, else "none"."""
    body = body_part_words(body_part)
    exam = f"This examination: {_kind_words(modalities)}" + (f" of the {body}" if body else "") + "."
    if laterality:
        exam += f" The scan file says the side of the body examined is: {laterality}."
    count = len(lines)
    parts = [_THREAD_HEAD, "", _THREAD_RULES, "",
             exam + f" It has {count} series:" if count != 1 else exam + " It has one series:",
             "\n".join(lines)]
    if marker:
        parts += ["", _MARKER_TEXT]
    parts += ["", _HOW_SHOWN if volumes else _HOW_SHOWN_VIEWS, "",
              _FILE_SIDES if sides == "file" else _NO_SIDES + (_NO_SIDES_MARKER if marker else _NO_SIDES_PLAIN)]
    return "\n".join(parts)


def locate_lead(count: int, modality: str, plane: str, sampled: bool) -> str:
    """The marker search, before its pictures: a separate one-turn conversation
    on small pictures of one series, as cheap as a call with pictures gets."""
    which = (f"These are {count} pictures spread evenly through one series" if sampled
             else f"These are all {count} pictures of one series")
    return (f"{which} of {_kind_words([modality])} pictures" + (f" ({plane} plane)" if plane else "")
            + ", in order, shown small. " + _MARKER_TEXT.replace("A marker only points", "It only points"))


LOCATE_QUESTION = (
    "On which picture numbers is such a marker visible? Look only for the marker; do not describe the "
    "anatomy.\n"
    'Reply with ONLY JSON: {"marker_pictures": [picture numbers], "where_in_picture": "a few words"}. '
    "If you cannot see a marker on any picture, give an empty list.")


def look_head(number: int, name: str, plane: str, shown: int, total: int, *, marker: bool | None,
              directions: str, sides: str, stack: bool = True) -> str:
    """The line before the pictures of one series. `marker`: True when its
    slices were chosen around the skin marker, False when one was looked for and
    not found, None when none was looked for. `stack` False: separate pictures."""
    head = f"Series {number} ({_plain(name, 120)}" + (f", {plane} plane" if plane else "") + "): "
    if not stack:
        head += f"{shown} separate picture{'' if shown == 1 else 's'}, not slices."
    elif shown >= total:
        head += f"all {total} of its slices."
    else:
        head += (f"{shown} of its {total} slices, "
                 + ("chosen around the skin marker." if marker else "spread evenly across the series."))
    if marker is False:
        head += " No skin marker was found on this series."
    if directions:
        head += f" Directions for this series, from the scan file: {directions}."
    elif sides == "file":
        head += " The scan file does not record which way this series faces: do not name sides for it."
    return head


FIRST_QUESTION_MARKER = (
    "One question: what lies directly under the marker? Say whether something abnormal is present there or "
    "not. If it is: on which pictures, where it sits (how deep: skin, fat under the skin, or deeper; next to "
    "which structures), its shape, its margins, and how bright or dark it is compared with muscle and "
    "compared with fat. If you see no marker on these pictures, say so and answer for the whole picture "
    "instead. If you cannot tell, say so.")
FIRST_QUESTION = (
    "One question: is anything abnormal visible on these pictures? If so: on which pictures, where it sits "
    "(how deep: skin, fat under the skin, or deeper; next to which structures), its shape, its margins, and "
    "how bright or dark it is compared with muscle and compared with fat. If nothing looks abnormal, say so "
    "plainly. If you cannot tell, say so.")
VIEWS_QUESTION = (
    "Look at every picture. Go through the structures in turn (bones and joints, soft tissues, and anything "
    "else in view). Is anything abnormal visible? If so: on which pictures, where it sits relative to "
    "structures you can see, and what it looks like. If the pictures look normal, say so plainly: a normal "
    "examination is a complete answer. If you cannot tell, say so.")
DEFAULT_QUESTION = "What does the area of concern look like on this series?"


def choose_question(left: int) -> str:
    return (
        f"Which series do you want next, and what question should it answer? You can look at up to {left} more "
        'series. Reply with ONLY JSON: {"series": <a series number from the list>, "question": "<the one '
        'question those pictures should answer>", "why": "<one sentence>"}. If no further series would '
        'change your answer, reply {"series": null, "why": "<one sentence>"}.')


def choose_again(reason: str, left: int) -> str:
    return (f"{reason} The series that exist are those in the list you were given; nothing else is "
            f"available. {choose_question(left)}")


def pre_first_question(post_number: int) -> str:
    """Asked of the matching pre-contrast series, shown before the post-contrast one."""
    return (
        f"You asked for series {post_number}, which was taken after contrast injection. A before-and-after "
        "comparison needs the matching series taken before contrast in the same plane, so that one is shown "
        "first: these pictures. Describe the area of concern on them: how bright its CENTRE and its RIM are "
        f"compared with muscle. Series {post_number} follows next.")


# How enhancement is judged (general radiology practice, and what the measured
# read got wrong when asked only "is it brighter than before?"): by its PATTERN
# on the pictures taken after contrast, each part of the area against muscle on
# the same picture. A before-and-after brightness comparison is asked for only
# when the pair is known to be like-for-like.
_PATTERN = (
    "Judge enhancement by its PATTERN on these pictures, not by how bright the area looks overall and not "
    "against the fat around it.\n"
    "1. First say whether fat (under the skin, in the bone marrow) is bright or dark on these pictures; dark "
    "means they are fat-suppressed. Either way the yardstick is MUSCLE on the same picture: tissue that takes "
    "up contrast becomes clearly brighter than muscle (vessels are the brightest), and fluid does not. On "
    "fat-suppressed pictures everything that is not fat stands out against the dark fat: that alone is not "
    "enhancement. On pictures with bright fat, the fat next to the area can make it look brighter than it is."
    "{siblings}\n"
    "2. Then describe the CENTRE of the abnormal area and its EDGE separately, each compared with muscle. A "
    "centre that stays dark or grey, no brighter than muscle, with a thin brighter edge is rim enhancement "
    "only, which is typical of a fluid-filled lesion. A centre that is clearly brighter than muscle "
    "throughout is solid enhancement.\n"
    "3. Say \"cannot tell\" if the area is too small on these slices or its centre cannot be told from its "
    "edge.")
_SIBLINGS = (
    " This series and series {numbers} are two image types of the SAME acquisition after contrast (their "
    "descriptions do not say which is which), not two scans. They show the same contrast uptake: if they seem "
    "to disagree about the centre, the difference is the image type, not the lesion, so say that enhancement "
    "is not settled rather than letting one set overrule the other.")


def post_contrast_note(pre: list[str], across: list[tuple[str, str]] = (), siblings=()) -> str:
    """Added to the question of a post-contrast series.

    `pre`: pre-contrast series in the conversation that are KNOWN to be
    like-for-like with it ("4, SAG T1 DIXON IN"): only against these may
    "brighter than before" be judged. `across`: (series, why) for pre-contrast
    series of the same plane in the conversation that are not: another image
    type, an unstated one, or another kind of sequence. `siblings`: numbers of
    other post-contrast series that are image types of the same acquisition."""
    twins = _SIBLINGS.format(numbers=" and ".join(siblings)) if siblings else ""
    note = "This series was taken after contrast injection. " + _PATTERN.format(siblings=twins)
    if pre:
        note += ("\nA before-and-after comparison is also possible here: series " + " and ".join(pre)
                 + " was taken before contrast and is the same plane, kind of sequence and image type. For the "
                 "centre and for the edge, say whether each is brighter compared with muscle than it was before "
                 "contrast, unchanged, or cannot be judged. Picture numbers may not line up exactly between the "
                 "two series; match by anatomy and by the marker.")
    for series, why in across:
        note += (f"\nDo NOT judge enhancement by \"brighter than before\" against series {series}: {why}. "
                 "Across image types, tissue that is not fat can look brighter or darker with no contrast "
                 "uptake at all. Use that series only to find the same place.")
    return note


def pair_offer(asked: str, unlike: list[str], pre: str, post: str, siblings=()) -> str:
    """Put to the model when it asks for a post-contrast series that has no
    like-for-like partner in its own plane while another plane has a true pair.
    Each argument is "N (description)"; the reply is a choice, as for choose_question."""
    why = (f"The only series of its plane taken before contrast, series {' and '.join(unlike)}, is a different "
           "kind of sequence" if unlike else "No series of its plane and kind was taken before contrast")
    twins = (f" (series {post.split(' ')[0]} and series {' and '.join(x.split(' ')[0] for x in siblings)} are "
             "two image types of the same acquisition)" if siblings else "")
    return (
        f"You asked for series {asked}, which was taken after contrast injection. {why}, so a "
        "before-and-after comparison there would not be like-for-like. A like-for-like pair exists in another "
        f"plane: series {pre} before contrast and series {post} after{twins}. Which do you want? Reply with "
        'ONLY JSON: {"series": <the series number to look at next>, "question": "<the one question those '
        'pictures should answer>", "why": "<one sentence>"}.')


# ------------------------------------------------------------------ the measuring turns
# The model finds the lesion; BALM measures it (engine/measure.py). The model is
# asked only for a box, in the coordinates this model family gives natively:
# thousandths of the picture's width and height from the top-left corner.
MEASURE_LOOK_QUESTION = (
    "These pictures are shown so that the area of concern can be measured on them. In one or two sentences: "
    "on which of these pictures is the abnormal area visible, and where in the picture does it sit?")


def mark_question(series_number: int) -> str:
    return (
        f"BALM will now measure the abnormal area itself, on series {series_number}, which was taken after "
        f"contrast. On which ONE picture of series {series_number} that you were shown is the abnormal area "
        "clearest? Draw one box around the whole area on that picture, its edge included, as tight as you can. "
        "Do not box the skin marker.\n"
        'Reply with ONLY JSON: {"picture": <the picture number>, "bbox_2d": [x1, y1, x2, y2]}, where x runs '
        "from 0 at the left edge of the picture to 1000 at its right edge and y from 0 at the top edge to 1000 "
        f"at the bottom edge. If you cannot find the area on series {series_number}, reply "
        '{"picture": null, "why": "<one sentence>"}.')


def parse_mark(text: str, numbers) -> dict:
    """The model's mark -> {status "ok" | "none" | "parse_error", picture, box,
    why}. `box` is [x1, y1, x2, y2] in thousandths, kept only when it is four
    numbers from 0 to 1000 with x1 < x2 and y1 < y2 on a picture that was shown
    (`numbers`). "none": the model said it could not find the area."""
    obj = _first_object(text)
    bad = {"status": "parse_error", "picture": None, "box": None, "why": ""}
    if obj is None or "picture" not in obj:
        return bad
    why = _plain(obj.get("why") if isinstance(obj.get("why"), str) else "", 300)
    raw = obj.get("picture")
    if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "null", "none")):
        return {"status": "none", "picture": None, "box": None, "why": why}
    found: list[int] = []
    _numbers(raw, found)
    box = obj.get("bbox_2d")
    if len(found) != 1 or found[0] not in set(numbers or []) or not isinstance(box, (list, tuple)) or len(box) != 4:
        return bad
    try:
        x1, y1, x2, y2 = (float(v) for v in box)
    except (TypeError, ValueError):
        return bad
    if any(isinstance(v, bool) for v in box) or not all(0 <= v <= 1000 for v in (x1, y1, x2, y2)) \
            or x2 <= x1 or y2 <= y1:
        return bad
    return {"status": "ok", "picture": found[0], "box": [x1, y1, x2, y2], "why": why}


def subtraction_lead(count: int, after: int, before: int) -> str:
    return (
        f"The next {count} picture{'' if count == 1 else 's'} were made by BALM, not by the scanner. They are "
        f"SUBTRACTION pictures: a picture of series {after} (after contrast) minus the same slice of series "
        f"{before} (before contrast), after the two series were lined up and put on one brightness scale. Black "
        "means no gain. The brighter a point, the more signal it gained after contrast. A subtraction shows "
        "only change: tissue that did not change is black and cannot be seen in it. Thin bright lines along "
        "the borders of bones and skin are what a small misalignment looks like, not uptake.")


def subtraction_caption(after: int, picture_after: int, before: int, picture_before: int) -> str:
    return (f"Subtraction made by BALM: series {after} picture {picture_after} minus series {before} picture "
            f"{picture_before}")


def subtraction_question(measured: dict | None, after: int) -> str:
    """The turn that shows the subtraction pictures. `measured`: this read's
    measurement (measure.measure) or None when its region was not usable."""
    from . import measure as measure_mod  # noqa: PLC0415 — numpy stays out of this module's import

    if measured and measured.get("status") == "measured":
        told = (f"BALM measured the box you drew on series {after}, picture {measured.get('picture_after')}. "
                + " ".join(measure_mod.number_lines(measured)) + " " + measure_mod.RULE_LINE
                + f" By that rule the measured answer is: {measured['answer']}.")
    elif measured and measured.get("centre"):
        told = (f"BALM measured the box you drew on series {after}, picture {measured.get('picture_after')}. "
                + " ".join(measure_mod.number_lines(measured)) + " " + measure_mod.RULE_LINE
                + f" The numbers do not give one of the three answers: {measured.get('why')}.")
    else:
        why = (measured or {}).get("why") or "the area could not be marked the same way twice"
        told = f"BALM did not measure the area: {why}."
    return (
        told + "\nThis is arithmetic on the pictures, not a reading, and it can be wrong: the box may be on the "
        "wrong structure, or the two series may not be lined up at that spot. Look at the subtraction pictures "
        "yourself. In two or three sentences: does the CENTRE of the area gain signal, does its EDGE, and does "
        "that fit the measurement? You may disagree with it; if you do, say why.")


FIXED_FIELDS = (
    # name, label, the key the model answers under, the values it may give
    ("abnormal", "Anything abnormal", "abnormal", ("yes", "no", "cannot tell")),
    ("contents", "Contents", "contents", ("fluid-like", "solid", "mixed", "cannot tell")),
    ("fluid_bright", "Bright on fluid-sensitive pictures", "bright_on_fluid_sensitive_pictures",
     ("yes", "no", "not shown", "cannot tell")),
    ("enhancement", "Enhancement after contrast", "enhancement_after_contrast",
     ("none", "thin rim only", "solid or centre", "not comparable", "not shown", "cannot tell")),
    ("margins", "Margins", "margins", ("well defined", "ill defined", "cannot tell")),
    ("surrounding", "Swelling or fluid in the surrounding tissue", "swelling_or_fluid_around_it",
     ("yes", "no", "cannot tell")),
    ("leading_kind", "Leading kind", "leading_kind",
     ("cyst-like", "infection or abscess", "solid mass", "other", "cannot tell")),
)
# Values that say the pictures did not settle a field.
UNSETTLED = ("cannot tell", "not shown", "not comparable")


def verdict_question(sides: str, marker: bool = True) -> str:
    """Asks for the verdict from the pictures alone. `sides`: "file" when the
    scan files stated directions; `marker`: a skin marker was looked for. The
    "fixed" answers are what the code counts agreement between reads on."""
    seen = "the marker and structures you can see" if marker else "structures you can see"
    where = (f"relative to {seen}" if sides != "file"
             else f"using only the directions stated from the scan file, {seen}")
    fixed = ", ".join(f'"{key}": "{" | ".join(values)}"' for name, _label, key, values in FIXED_FIELDS
                      if name != "abnormal")
    return (
        "You have not been told anything about this person's history. Give your verdict from the pictures "
        "alone. Reply with ONLY JSON, no other text:\n"
        '{"abnormal": "yes | no | cannot tell",\n'
        f' "where": "where the abnormal area is, {where}; an empty string if nothing is abnormal",\n'
        ' "features_sure": [{"feature": "one thing you are sure you saw, in one plain sentence", '
        '"series": <the series number where you saw it>, "pictures": [picture numbers]}],\n'
        ' "most_likely": "the single most likely explanation, in plain words; or: nothing abnormal seen",\n'
        ' "alternatives": ["the second most likely explanation", "the third"],\n'
        ' "could_not_determine": ["each thing these pictures could not settle, and each thing you were not shown"],\n'
        ' "fixed": {' + fixed + "}}\n"
        "Under features_sure list only what you saw yourself in these pictures. Anything you are not sure "
        "of, and anything about a structure you were not shown, belongs under could_not_determine: do not "
        "write that it is absent.\n"
        "Under fixed, answer each point about the main abnormal area with exactly one of the values listed "
        "for it. Give \"cannot tell\" when the pictures do not settle it, and \"not shown\" when you were not "
        "shown pictures that could (no fluid-sensitive series, or no pictures after contrast). For "
        "enhancement_after_contrast go by the pattern on the pictures taken after contrast, each part compared "
        "with muscle: \"thin rim only\" when the centre is no brighter than muscle and only a thin edge is "
        "bright; \"solid or centre\" when the centre is clearly brighter than muscle throughout; \"none\" "
        "when neither is bright; \"not comparable\" when all you have is a before-and-after impression across "
        "different image types.")


def record_question(record: str, agreed: str = "", reads: int = 1) -> str:
    """The reconciliation turn: asked only after the pictures-only verdict is
    stored. `agreed`: agreed_text() of the verdict built from `reads` reads."""
    if agreed and reads > 1:
        lead = (f"These pictures were read {reads} times, each read on its own; yours is one of them. The reads "
                "were combined into one verdict, which is now fixed. It is stored as what the pictures alone "
                "showed, and nothing from here on changes it: do not restate it and do not revise it. It "
                f"reads:\n{agreed}\n\n")
    else:
        lead = ("Your verdict above is now fixed. It is stored as what the pictures alone showed, and nothing "
                "from here on changes it: do not restate it and do not revise it.\n\n")
    return (
        lead +
        "Here is what this person's own record says. It may be incomplete or out of date. It says what the "
        "person and their clinicians reported, not what these pictures show:\n"
        f"<<<RECORD\n{str(record or '').strip()}\nRECORD>>>\n\n"
        "Answer only these three things. Reply with ONLY JSON, no other text:\n"
        '{"fits": ["each point in the record that fits what you saw in the pictures, and why, in a few words"],\n'
        ' "conflicts": ["each point in the record that conflicts with what you saw, or that the pictures did '
        'not show"],\n'
        ' "how_soon": "' + " | ".join(HOW_SOON) + '",\n'
        ' "why_that_soon": "one or two plain sentences"}\n'
        "Do not take a location, a side or a diagnosis from the record. If the record says where something "
        "is and the pictures did not show that, list it under conflicts.")


JSON_AGAIN = ("Your reply could not be read as the JSON asked for. Reply again with ONLY the JSON object, "
              "in the shape asked for, and no other text.")


# ------------------------------------------------------------------ thread replies
def _closed(text: str):
    """The object a reply opens, when all it lacks is its closing brackets: the
    model sometimes stops one "}" short of a complete answer. None when the text
    stops anywhere else (inside a string, after a key, after a comma that
    promises more), or leaves nothing open: a reply cut short of its content is
    asked for again, never read as if it were whole."""
    start = text.find("{")
    if start < 0:
        return None
    body, stack, in_string, escaped = text[start:].rstrip(), [], False, False
    if body.endswith("```"):
        body = body[:-3].rstrip()
    for ch in body:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if not stack or stack.pop() != ch:
                return None
    if in_string or not stack:
        return None
    try:
        obj = json.loads(body + "".join(reversed(stack)))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def _first_object(text: str):
    """The JSON object of a reply, tolerant of what models wrap it in: code
    fences, prose before or after it, and a missing final bracket. The object
    the reply opens first is tried before any object nested inside it."""
    raw = text or ""
    try:
        obj = json.loads(_strip_fences(raw))
        if isinstance(obj, dict):
            return obj
    except (ValueError, TypeError):
        pass
    decoder = json.JSONDecoder()
    start = first = raw.find("{")
    while start != -1:
        try:
            obj, _end = decoder.raw_decode(raw[start:])
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        if start == first:
            obj = _closed(raw)
            if obj is not None:
                return obj
        start = raw.find("{", start + 1)
    return None


def _strings(value, cap: int, limit: int) -> list[str]:
    """Text items of a list, each at most `cap` characters, at most `limit` of
    them. An item given as an object ({"point": ..., "why": ...}) is its own
    words, joined (ERRATA E41): read as nothing, it showed "Nothing listed"."""
    items = value if isinstance(value, list) else [value] if isinstance(value, (str, dict)) else []
    out = []
    for it in items:
        if isinstance(it, dict):
            it = ": ".join(v.strip() for v in it.values() if isinstance(v, str) and v.strip())
        text = _plain(it, cap) if isinstance(it, (str, int, float)) and not isinstance(it, bool) else ""
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def parse_marker(text: str, numbers: list[int]) -> dict:
    """The marker search's reply -> {status, reported, where}. `reported` holds
    only picture numbers that were shown."""
    obj = _first_object(text)
    if obj is None or "marker_pictures" not in obj:
        return {"status": "parse_error", "reported": [], "where": ""}
    found: list[int] = []
    _numbers(obj.get("marker_pictures"), found)
    allowed = set(numbers)
    return {"status": "ok", "reported": sorted({n for n in found if n in allowed}),
            "where": _plain(obj.get("where_in_picture") if isinstance(obj.get("where_in_picture"), str) else "", 120)}


def parse_choice(text: str) -> dict:
    """The model's choice of next series -> {status, series, question, why}.
    `series` is None when it declined (no further series would change its answer)."""
    obj = _first_object(text)
    if obj is None or "series" not in obj:
        return {"status": "parse_error", "series": None, "question": "", "why": ""}
    raw = obj.get("series")
    series = None
    if isinstance(raw, bool):
        raw = None
    if isinstance(raw, (int, float)):
        series = int(raw)
    elif (isinstance(raw, str) and raw.strip().lower() not in ("", "null", "none")) or (isinstance(raw, list) and raw):
        found = _series_numbers(raw)
        series = found[0] if len(found) == 1 else -1    # no series number, or more than one: asked again
    return {"status": "ok", "series": series,
            "question": _plain(obj.get("question") if isinstance(obj.get("question"), str) else "", 400),
            "why": _plain(obj.get("why") if isinstance(obj.get("why"), str) else "", 300)}


# Which series a reply names (ERRATA E41): by its number as the series list
# writes it ("[4] COR T1 POST"), as "series 4", or bare ("4", "2 and 7", "4 (COR
# T1 POST)", "4 - COR T1 POST"). A digit inside a description ("COR T1 POST",
# "3D T1") is not a series number: such a reply names no series.
_SERIES_LIST = r"\d{1,4}(?:\s*(?:,|&|\band\b|\bor\b)\s*\d{1,4})*"
_SERIES_NAMED = re.compile(rf"\[\s*(\d{{1,4}})\s*\]|\bseries\s*(?:no\.?|number)?\s*#?\s*({_SERIES_LIST})\b", re.I)
_SERIES_BARE = re.compile(rf"\s*({_SERIES_LIST})\s*[.)]?\s*", re.I)
_SERIES_FIRST = re.compile(r"\s*(\d{1,4})\s*(?:[(:,–-]|$)")


def _series_numbers(value, depth: int = 0) -> list[int]:
    found: list[int] = []
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, int):
        found = [value]
    elif isinstance(value, float):
        found = [int(value)] if value.is_integer() else []
    elif isinstance(value, str):
        named = _SERIES_NAMED.findall(value)
        bare = _SERIES_BARE.fullmatch(value)
        first = _SERIES_FIRST.match(value)
        groups = [g for pair in named for g in pair if g] if named else [bare.group(1)] if bare else \
            [first.group(1)] if first else []
        found = [int(n) for g in groups for n in re.findall(r"\d+", g)]
    elif isinstance(value, (list, tuple)) and depth < 2:
        found = [n for v in value[:4 * MAX_SLICES] for n in _series_numbers(v, depth + 1)]
    return list(dict.fromkeys(found))


# Whether a "sure" feature only says that something is absent or normal
# (ERRATA E41). NOTHING SEEN MAY BECOME "SAID ABSENT": a sentence filed there
# leaves the findings, the report check and the Swarm. So a sentence is said
# absent only when all of this holds:
#   - it opens with a denial or closes with "is normal" or "not seen", the test
#     used before E41 (`_NEGATIVE`). E41 only takes sentences out of said absent:
#     one the earlier rule kept as a thing seen ("The lesion has no stalk", "The
#     mass does not invade the bone") stays one, whatever its words;
#   - it does not say "not intact", "not normal", "not preserved" or "no normal
#     ...": that is a thing seen, never an absence;
#   - every clause of it carries its own denial. A clause with none is a thing
#     seen, whatever words it is written in ("The tendon is torn; the bone is
#     normal.", "No fracture line but marrow edema in the lunate.");
#   - no clause describes something seen beside what it denies: a size, a look
#     (bright, round, well defined, ...), a lesion it puts there, calls normal
#     ("The cyst is intact.") or denies something of ("No dislocation; the
#     fracture does not reach the joint.").
_SEEN_WORDS = r"(?:seen|identified|visuali[sz]ed|present|evident|shown|visible|detected|demonstrated)"
_COPULA = r"(?:is|are|was|were|appears?|looks?|remains?|seems?)"
_DOES_NOT = r"\b(?:does|do|did)\s+not\b|\b(?:doesn|don|didn)['’]?t\b"
_ABSENCE = re.compile(rf"\b(?:no|none|nothing|absent|absence of|within normal limits|unremarkable)\b"
                      rf"|\bnot {_SEEN_WORDS}\b|{_DOES_NOT}", re.I)
_NOT_NORMAL = re.compile(
    r"(?:\b(?:not|no longer|never)|n['’]t)\s+(?:(?:entirely|completely|fully|quite|well|clearly|appear(?:ing)?|"
    r"look(?:s|ing)?|seem(?:s|ing)?|to be)\s+){0,2}(?:normal|intact|preserved|unremarkable|within normal limits)\b"
    r"|\bno longer\s+(?:\w+\s+)?(?:normal|intact|preserved)\b|\bno\s+normal\b", re.I)
# What a clause says of its subject: "the cortex is intact", "fracture of the
# radius is not seen", "stalk absent", "tendons intact" (not "higher than normal").
_SAID_OF_SUBJECT = re.compile(
    rf"(?:\b{_COPULA}\s+)?\bnot\s+{_SEEN_WORDS}\b|(?<=\w)\W+absent\b"
    rf"|\b{_COPULA}\s+(?:normal|intact|unremarkable|preserved)\b"
    r"|(?<!than )(?<!above )(?<!below )\b(?:normal|intact|unremarkable|preserved)\W*$", re.I)
# A word that denies what follows it ("no stalk", "without fat suppression",
# "normal-appearing tendon"), and the words where what it denies ends. "Or"
# does not end it ("no mass or cyst" denies both), nor does "with" ("no lesion
# with a stalk"): a clause that does not open with "no" was split there.
_DENIES = re.compile(r"\b(?:no|not|nothing|none|without|absent|absence of|lacks?|lacking|free of|negative for|"
                     r"normal|unremarkable|intact|preserved|(?:doesn|don|didn)['’]?t)\b", re.I)
_DENIAL_ENDS = re.compile(
    r"[,;:.()!?]|\b(?:and|but|beside|besides|next|over|under|above|below|near|at|in|on|inside|around|the|"
    r"this|while|whereas|although|is|are|was|were|has|have|had|shows?|showed|appears?|"
    r"looks?|measures?|measuring)\b", re.I)
_SIZE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:x\s*\d+(?:[.,]\d+)?\s*)*(?:mm|cm|millimet(?:re|er)s?|"
                   r"centimet(?:re|er)s?)\b", re.I)
_LOOKS = re.compile(
    r"\b(?:bright(?:er)?|dark(?:er)?|hyperintense|hypointense|hyperdense|hypodense|hyperechoic|hypoechoic|"
    r"anechoic|round(?:ed)?|oval|ovoid|lobulated|lobular|well[- ]defined|ill[- ]defined|circumscribed|septated|"
    r"loculated|fluid[- ]filled|cystic|solid|enhancing|enhancement|enhances|thickened|swollen|enlarged)\b"
    r"(?!\s+(?:skin\s+)?marker)", re.I)                          # the marker is bright; it is not a finding
_THING = re.compile(r"\b(?:lesion|lump|mass|cyst|nodule|ganglion|abscess|tumou?r|growth(?!\s+plates?\b)|collection|"
                    r"effusion|swelling|fracture|tear|erosion)s?\b", re.I)
_A_THING = re.compile(r"\b(?:a|an|one|two|three|several|multiple|some)\s+(?:[\w-]+\s+){0,3}?(?:area|spot|focus|"
                      r"foci|region|structure)s?\b", re.I)
_THE = re.compile(r"\b(?:the|its|this|that|their|his|her)\s+(?:[\w-]+\s+){0,3}$", re.I)
_DENIED_OF_IT = re.compile(r"\s+(?:(?:has|have|had|shows?|showed|contains?)\s+no|(?:is|are|was|were|does|do|did)"
                           r"\s+not|(?:isn|aren|wasn|weren|doesn|don|didn)['’]?t|lacks?)\b", re.I)
_SAID_OF_IT = re.compile(r"\s+(?:is|are|was|were|measures?|measuring|lies|lie|sits?|has|have|shows?|contains?|"
                         r"appears?|looks?|extends?|enhances?)\b", re.I)
# Where a clause ends: a full stop, a semicolon, a comma, a bracket, a spaced
# dash, a word that sets one statement against another, and a colon, "with",
# "which" and "and" where a new statement follows them (see `_clauses`).
_CLAUSE_ENDS = re.compile(r"[;!?():]|[.,](?!\d)|\s[-–—]\s|\b(?:but|while|whereas|although|though|however|despite|"
                          r"except|apart from|aside from|other than|besides|with|which|and)\b", re.I)
_ONLY_DENIAL = re.compile(rf"^\W*(?:{_COPULA}\s+)?(?:not\s+{_SEEN_WORDS}|absent|none|normal|intact|unremarkable|"
                          r"preserved)\W*$", re.I)
_OPENS_NO = re.compile(r"\W*(?:there (?:is|are|was|were) )?(?:no|without|negative for)\b", re.I)
_STATES = re.compile(r"\b(?:is|are|was|were|has|have|had|shows?|showed|appears?|looks?|seems?|remains?|lies|sits?|"
                     r"measures?|extends?|contains?|does|do|did)\b", re.I)
_SEEN_OR_NOT = re.compile(rf"\b(?:{_COPULA}|(?:has|have|had) been)\s+(?:not\s+)?(?:{_SEEN_WORDS}|found|noted|"
                          r"observed)\b", re.I)
_NEW_THING = re.compile(r"\s*(?:an?|there|some|several|multiple)\b", re.I)
_STOPS = (",", ";", ".", "!", "?")
# What follows a comma in a list under one "no": "No fracture, dislocation or
# effusion", "No mass, cyst, or collection is seen". Each item is a few words
# and none of them is a new thing ("a cyst") or a statement ("the tendon is torn").
_ITEM = r"(?!(?:an?|there|it|this|that|some)\b)(?:[\w/-]+\s+){0,2}[\w/-]+"
_LIST_GOES_ON = re.compile(rf"(?:\s*{_ITEM}\s*,)*\s*(?:{_ITEM}\s+)??(?:or|nor)\b", re.I)


def _denies(clause: str) -> bool:
    """True when a clause denies something or calls it normal."""
    return bool(_NEGATIVE.search(clause) or _ABSENCE.search(clause) or _SAID_OF_SUBJECT.search(clause))


def _to_the_stop(text: str) -> str:
    return re.split(r"[;,.!?():]", text, maxsplit=1)[0]


def _one_denial_goes_on(rest: str) -> bool:
    """True when what follows a comma is the rest of a list under one "no"."""
    found = _LIST_GOES_ON.match(rest)
    return bool(found) and not _STATES.search(found.group(0)) and not _STATES.search(
        _SEEN_OR_NOT.sub(" ", _to_the_stop(rest[found.end():])))


def _clauses(text: str) -> list[str]:
    """A sentence in clauses.
      - After a clause that opens with "no" and has not yet said what it says
        ("No lesion ..."), "with" and "which" go on with what is denied ("No
        lesion with a stalk is seen"), and so does a comma inside a list that
        "or" closes ("No fracture, dislocation or effusion").
      - "And" ends a clause between two statements ("The tendon is frayed and
        the bone is normal") and before a new thing ("no fracture and a bulge
        ..."), not between two things ("the tendons and ligaments are intact").
      - A colon ends a clause that denies ("No fracture: marrow edema only"),
        not a heading ("Marrow: signal is normal").
      - A clause that only denies and follows a comma, a stop or a bracket
        ("..., not seen") is about the clause before it and is read with it."""
    pieces, clause, at, before = [], "", 0, ""
    for m in _CLAUSE_ENDS.finditer(text):
        clause += text[at:m.start()]
        at, end, rest = m.end(), m.group(0), text[m.end():]
        word = end.lower()
        opens = _OPENS_NO.match(clause)
        denying = bool(opens) and not _STATES.search(clause, opens.end())
        if end == "," and denying and _one_denial_goes_on(rest):
            clause += " or "
        elif (word in ("with", "which") and denying) or (end == ":" and not _denies(clause)) or (
                word == "and" and not _NEW_THING.match(rest)
                and not (_STATES.search(clause) and _STATES.search(_to_the_stop(rest)))):
            clause += end
        else:
            pieces.append((before, clause))
            before, clause = end, ""
    pieces.append((before, clause + text[at:]))
    out: list[str] = []
    for before, piece in pieces:
        if out and before in (*_STOPS, "(") and _ONLY_DENIAL.match(piece):
            out[-1] += ", " + piece.strip()
        elif re.search(r"\w", piece):
            out.append(piece)
    return out


def _seen_in(clause: str) -> bool:
    """True when a clause describes something that was seen."""
    denied = []
    said = _SAID_OF_SUBJECT.search(clause)
    # its subject is denied ("swelling around the tendon is not seen") or called normal ("the round
    # ligament is intact"); a lesion that is called normal is still there ("the cyst is intact")
    there = bool(said) and not re.search(r"\bnot\b|\babsent\b", said.group(0), re.I)
    for m in _DENIES.finditer(clause):
        end = _DENIAL_ENDS.search(clause, m.end())
        denied.append((m.start(), end.start() if end else len(clause)))
    for pattern in (_SIZE, _LOOKS, _THING, _A_THING):
        for m in pattern.finditer(clause):
            if any(a <= m.start() < b for a, b in denied):
                continue
            if said and m.start() < said.end():
                if there and pattern is _THING:
                    return True
                continue
            if pattern is _THING:
                after = clause[m.end():]
                if (_THE.search(clause[:m.start()]) and not _SAID_OF_IT.match(after)
                        and not _DENIED_OF_IT.match(after)):
                    continue                                    # "no septations within the cyst"
            return True                                         # also "the mass does not invade the bone"
    return False


def _said_absent(text: str) -> bool:
    words = str(text or "")
    if not _NEGATIVE.search(words) or _NOT_NORMAL.search(words):
        return False                # a thing seen before E41, or "not intact": a thing seen
    return all(_denies(c) and not _seen_in(c) for c in _clauses(words))


def parse_verdict(text: str, shown: dict[int, dict]) -> dict:
    """The pictures-only verdict -> {status, abnormal, where, features_sure,
    said_absent, most_likely, alternatives, could_not_determine}.

    `shown`: series number -> {"series": id, "name": str, "refs": {picture
    number: {"instance", "frame"}}} for every series the model was shown. A
    feature keeps only series and picture numbers that were shown. A feature
    that only says something is absent or normal (`_said_absent`) is not a thing
    seen: it goes to `said_absent`, in the model's own words (the read sees part
    of each series)."""
    obj = _first_object(text)
    keys = ("features_sure", "most_likely", "abnormal", "could_not_determine")
    if obj is None or not any(k in obj for k in keys):
        return {"status": "parse_error"}
    abnormal = fixed_value("abnormal", obj.get("abnormal"))    # "not sure" is not a "no"
    sure, absent = [], []
    items = obj.get("features_sure") if isinstance(obj.get("features_sure"), list) else []
    for it in items:
        if isinstance(it, str):
            it = {"feature": it}
        if not isinstance(it, dict):
            continue
        words = _plain(it.get("feature") or it.get("finding") or it.get("text") or "", 600)
        if not words:
            continue
        numbers = [n for n in _series_numbers(it.get("series")) if n in shown]
        row = {"feature": words, "series": [shown[n]["series"] for n in numbers],
               "series_names": [shown[n]["name"] for n in numbers], "pictures": []}
        if numbers:
            refs = shown[numbers[0]].get("refs") or {}
            row["pictures"] = parse_slices(it, set(refs))
            if row["pictures"]:
                ref = refs[row["pictures"][len(row["pictures"]) // 2]]
                row["frame_ref"] = {**ref, "series": shown[numbers[0]]["series"]}
        (absent if _said_absent(words) else sure).append(row)
        if len(sure) + len(absent) >= MAX_FEATURES:
            break
    given = obj.get("fixed") if isinstance(obj.get("fixed"), dict) else {}
    fixed = {name: fixed_value(name, given.get(key, obj.get(key))) for name, _label, key, _values in FIXED_FIELDS}
    fixed["abnormal"] = abnormal
    return {
        "status": "ok", "abnormal": abnormal,
        "where": _plain(obj.get("where") if isinstance(obj.get("where"), str) else "", 400),
        "features_sure": sure, "said_absent": absent,
        "most_likely": _plain(obj.get("most_likely") if isinstance(obj.get("most_likely"), str) else "", 300),
        "alternatives": _strings(obj.get("alternatives"), 300, 2),
        "could_not_determine": _strings(obj.get("could_not_determine"), 300, 12),
        "fixed": fixed,
    }


# A model's own word becomes a stored value only when it IS one of the listed
# values. An answer that merely BEGINS like one is a different answer: "not
# sure", "none seen clearly" and "no clear answer" begin like "no", "solid or
# cystic" like "solid", and "yes | no | cannot tell" like "yes". Reading those
# by their first letters stored a doubt as "Anything abnormal: no (3 of 3
# reads)". So: the words of the answer must be the words of a listed value;
# after them only a word of emphasis may follow ("yes, clearly").
_EMPHASIS = frozenset("clearly definitely certainly obviously strongly very".split())
# The one other plain "no" to "anything abnormal?": the question's own word, denied.
_NO_ABNORMALITY = re.compile(
    r"no (?:abnormality|abnormalities|abnormal findings?)"
    r"(?: (?:(?:is|are|was|were) )?(?:seen|found|visible|present|identified|detected|noted))?")


def _said(text) -> str:
    """A model's short answer as bare words: case, spacing, hyphens, quotes and
    full stops aside."""
    return " ".join(re.findall(r"[a-z0-9]+", str(text).lower()))


def fixed_value(name: str, raw) -> str:
    """One of the values a fixed field may take; anything else is "cannot tell"
    (ERRATA E19). The answer has to be a listed value, not start like one: see
    the note above. A question mark, a second value, a hedge or any other word
    after it makes it "cannot tell"; so does an answer that is not text."""
    values = next(v for n, _label, _key, v in FIXED_FIELDS if n == name)
    if not isinstance(raw, str) or "?" in raw:
        return "cannot tell"
    said = _said(raw.lower().replace("center", "centre"))
    for value in values:
        plain = _said(value)
        if said == plain:
            return value
        if said.startswith(plain + " ") and all(word in _EMPHASIS for word in said[len(plain):].split()):
            return value
    if name == "abnormal" and _NO_ABNORMALITY.fullmatch(said):
        return "no"
    return "cannot tell"


def field_line(f: dict) -> str:
    """One agreed-verdict field in words: "Contents: fluid-like (2 of 3 reads;
    solid: 1)", or that the reads did not agree and what each gave."""
    votes = [v for v in f.get("votes") or []]
    if f.get("agreed"):
        rest = "; ".join(f"{v['value']}: {v['count']}" for v in votes if v["value"] != f["value"])
        return f"{f['label']}: {f['value']} ({f['count']} of {f['of']} reads" + (f"; {rest}" if rest else "") + ")"
    if f.get("of") == 1:
        return f"{f['label']}: {f['value']} (one read)"
    return f"{f['label']}: the reads did not agree (" + ", ".join(f"{v['value']}: {v['count']}" for v in votes) + ")"


def reads_said(f: dict) -> str:
    """What the reads gave for one field, without its label: "thin rim only: 2
    of 3 reads; cannot tell: 1"."""
    votes = f.get("votes") or []
    if not votes:
        return "nothing"
    first = f"{votes[0]['value']}: {votes[0]['count']} of {f.get('of')} read{'' if f.get('of') == 1 else 's'}"
    return "; ".join([first] + [f"{v['value']}: {v['count']}" for v in votes[1:]])


def agree(verdicts: list[dict], measured: dict | None = None) -> dict:
    """ONE pictures-only verdict from several independent reads, built in code.

    `measured`: BALM's own measurement of enhancement (measure.agree), when one
    was made on a sound pair: {"status": "measured", "answer": ...}. The
    enhancement field then shows the measured answer (`source: "measured"`) and,
    apart from it, what the reads said (`votes`, `count`, `agreed` and
    `reads_value` stay the reads' own). Without one the field is the reads' vote.

    `verdicts`: parse_verdict() of each read in order, or {"status": "failed",
    "reason"} for a read that gave none. For every fixed field the value most
    reads gave is taken with how many gave it; it is `agreed` only when at least
    two reads gave it and more reads gave it than any other value (ERRATA E41:
    an even split, 2 and 2 of 4 reads, is not agreed). The free text (where,
    the things seen, the explanations) is taken whole from ONE read: of the
    reads that gave the agreed answer to "Anything abnormal", the one that
    matches the agreed values on the most fields, the earliest on a tie. When
    that answer is not agreed, the read is taken from those that said "yes", if
    any did: what one read saw is not passed over for the words of a read that
    saw nothing (the field still says the reads did not agree). No model is
    asked.
    -> {status, reads, reads_ok, chosen_read, fields[], failed_reads[], abnormal,
        where, features_sure, said_absent, most_likely, alternatives,
        could_not_determine}; {status: "failed", reason, reads, reads_ok: 0}
       when no read gave a verdict."""
    ok = [(i + 1, v) for i, v in enumerate(verdicts) if isinstance(v, dict) and v.get("status") == "ok"]
    failed = [{"read": i + 1, "reason": str((v or {}).get("reason") or "it gave no verdict")}
              for i, v in enumerate(verdicts) if not (isinstance(v, dict) and v.get("status") == "ok")]
    if not ok:
        return {"status": "failed", "reason": failed[0]["reason"] if failed else "no read was made",
                "reads": len(verdicts), "reads_ok": 0}
    fields = []
    for name, label, _key, values in FIXED_FIELDS:
        given = [(v.get("fixed") or {}).get(name, "cannot tell") for _i, v in ok]
        votes = sorted(((value, given.count(value)) for value in values if value in given),
                       key=lambda t: (-t[1], values.index(t[0])))
        top, count = votes[0]
        agreed = count >= 2 and (len(votes) == 1 or votes[1][1] < count)
        field = {"name": name, "label": label, "value": top if agreed or len(ok) == 1 else "",
                 "count": count if agreed or len(ok) == 1 else 0, "of": len(ok), "agreed": agreed,
                 "votes": [{"value": value, "count": n} for value, n in votes]}
        field["line"] = field_line(field)
        if name == "enhancement" and measured and measured.get("status") == "measured" and measured.get("answer"):
            field.update(source="measured", reads_value=field["value"], value=measured["answer"],
                         reads_line=field["line"])
            field["line"] = (f"{label}: {measured['answer']} (measured by BALM on the lined-up pictures, not "
                             f"judged by the AI). What the reads said: {reads_said(field)}")
        fields.append(field)

    def matches(v: dict) -> int:
        return sum(1 for f in fields if (f["agreed"] or f.get("source") == "measured")
                   and (v.get("fixed") or {}).get(f["name"]) == f["value"])
    whether = fields[0]
    # the words shown never say the opposite of the agreed "Anything abnormal"; when it is not
    # agreed they are those of a read that saw something, never of one that saw nothing (ERRATA E41)
    answer = whether["value"] if whether["agreed"] else "yes"
    agreeing = [t for t in ok if t[1].get("abnormal") == answer]
    chosen, best = max(agreeing or ok, key=lambda t: (matches(t[1]), -t[0]))
    return {
        "status": "ok", "reads": len(verdicts), "reads_ok": len(ok), "chosen_read": chosen,
        "fields": fields, "failed_reads": failed,
        "abnormal": whether["value"] or "cannot tell",
        "where": best.get("where") or "", "features_sure": list(best.get("features_sure") or []),
        "said_absent": list(best.get("said_absent") or []), "most_likely": best.get("most_likely") or "",
        "alternatives": list(best.get("alternatives") or []),
        "could_not_determine": list(best.get("could_not_determine") or []),
    }


def agreed_text(verdict: dict) -> str:
    """The agreed verdict as the lines the model is shown before the record."""
    lines = [f["line"] for f in verdict.get("fields") or []]
    if verdict.get("most_likely"):
        lines.append(f"Most likely, in the words of read {verdict.get('chosen_read')}: {verdict['most_likely']}")
    return "\n".join(f"- {line}" for line in lines)


_RECORD_KEYS = {
    "fits": ("fits", "fit"),
    "conflicts": ("conflicts", "conflict"),
    "how_soon": ("how_soon", "how soon", "howsoon", "urgency"),
    "why_that_soon": ("why_that_soon", "why that soon", "why"),
}
RECORD_AGAIN = (
    "Your reply could not be read as the JSON asked for. Reply again with ONLY this JSON object, complete "
    "with its closing brace, and no other text:\n"
    '{"fits": ["..."], "conflicts": ["..."], "how_soon": "' + " | ".join(HOW_SOON) + '", '
    '"why_that_soon": "..."}')


def _named(obj: dict) -> dict:
    return {" ".join(str(k).lower().replace("-", "_").split()): v for k, v in obj.items()}


def _has_record_keys(obj) -> bool:
    if not isinstance(obj, dict):
        return False
    named = _named(obj)
    return any(k in named for field in ("fits", "conflicts", "how_soon") for k in _RECORD_KEYS[field])


def _reconciliation_object(text: str):
    """The comparison a reply holds, whatever it is wrapped in. An object is
    taken as it is; a list of objects where one object was asked for is read as
    that object in pieces; an object that only wraps the answer under one more
    name is opened. A list of plain sentences is NOT guessed at: nothing says
    which of them fit and which conflict, so that reply is asked for again."""
    raw = text or ""
    brace, bracket = raw.find("{"), raw.find("[")
    if bracket != -1 and (brace == -1 or bracket < brace):
        try:
            whole, _end = json.JSONDecoder().raw_decode(raw[bracket:])
        except ValueError:
            whole = None
        if isinstance(whole, list) and any(isinstance(item, dict) for item in whole):
            merged: dict = {}
            for item in whole:
                if isinstance(item, dict):
                    merged.update(item)
            return merged
    obj = _first_object(raw)
    if isinstance(obj, dict) and not _has_record_keys(obj):
        obj = next((inner for inner in obj.values() if _has_record_keys(inner)), obj)
    return obj


# An urgent answer in the model's own words (ERRATA E41): "Emergency",
# "Emergency - go now", "today", "urgent", "within 1-2 days", "within a week".
# Read by its first words, like the listed urgent values it stands whatever
# follows. It is no urgent answer at all when those first words hold a denial
# ("not urgent", "emergency department not needed", "emergency care isn't
# needed", "emergency unlikely") or a reassurance ("today is fine"), when they
# are a question ("Emergency? No."), or when all that follows them is a denial
# ("Emergency: no"). A stated time is placed by its shortest figure: under 24
# hours is today, and so are "within 24 hours" and "within a day"; up to 3 days
# (72 hours) or 7 days is within days, up to 14 days or 2 weeks is within 1-2
# weeks, longer is none. "Urgent" alone is within days; "urgent" with an
# emergency, today, now or immediately word anywhere after it is today
# ("Urgent - go to the emergency department today"), unless a denial comes
# before that word ("urgent, but not an emergency") or the answer hangs on a
# condition ("urgent; emergency department if you get a fever").
_SOON_TODAY = re.compile(r"(?:(?:as )?an? )?(?:emergency|emergent|emergently|today|immediately|same day)\b"
                         r"|(?:within |in )?(?:a few )?hours\b")
_SOON_SPAN = re.compile(r"(?:within |in )?(?:the next )?(?:(\d+)(?: (\d+))?|(a couple of|a few|few|several|an?|one|"
                        r"two|three)) (hour|day|week)s?\b")
_SOON_COUNT = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "a couple of": 2, "a few": 3, "few": 3, "several": 4}
_SOON_LIMITS = {"hour": ((23, "emergency today"), (72, "within days")), "day": ((7, "within days"),
                (14, "within 1-2 weeks")), "week": ((2, "within 1-2 weeks"),)}
_SOON_URGENT = re.compile(r"urgent(?:ly)?\b ?")
# In bare words (`_said`): "A&E" is "a e", "isn't" is "isn t", "today's" is "today s".
_SOON_NOW = re.compile(r"\b(?:emergency|emergent|emergently|a e|today(?! s\b)|tonight|(?<!for )now|immediately|"
                       r"right away|straight away|at once|same day)\b")
_SOON_NOT_NOW = re.compile(r"\b(?:not|no|non|never|nothing|without|unlikely|unnecessary|needless|cannot|\w+n t)\b")
_SOON_IF = re.compile(r"\b(?:if|unless)\b")
_SOON_FIRST_WORDS = re.compile(r"[,;:.!?()\[\]]|\s[-–—]\s|\b(?:if|unless|or|but|otherwise)\b", re.I)
_SOON_DENIAL = re.compile(r"\b(?:not|no|non|never|nothing|without|unnecessary|needless|unlikely|cannot|fine|ok|"
                          r"okay)\b|n['’]t\b", re.I)
_SOON_ONLY_DENIED = re.compile(r"\W*(?:no|none|not (?:needed|required|necessary|indicated|likely)|unlikely|"
                               r"unnecessary)\W*", re.I)          # all that follows the first words


def _soon_in_own_words(words: str) -> str:
    """The urgent HOW_SOON value bare words (`_said`) give, or ""."""
    if _SOON_TODAY.match(words):
        return "emergency today"
    span = _SOON_SPAN.match(words)
    if span:
        count, unit = int(span.group(1)) if span.group(1) else _SOON_COUNT[span.group(3)], span.group(4)
        if not span.group(2) and (count, unit) in ((24, "hour"), (1, "day")):
            return "emergency today"                      # "within 24 hours", "within a day"; not "24-48 hours"
        return next((value for most, value in _SOON_LIMITS[unit] if count <= most), "")
    if re.match(r"(?:(?:within|in) )?days\b|tomorrow\b", words):
        return "within days"
    if _SOON_URGENT.match(words):                         # "urgent", "urgent - today", "urgent, within 1-2 weeks"
        rest = _SOON_URGENT.sub("", words, count=1)
        now = _SOON_NOW.search(rest)
        if now and not _SOON_NOT_NOW.search(rest[:now.start()]) and not _SOON_IF.search(rest):
            return "emergency today"                      # "urgent - go to the emergency department today"
        return _soon_in_own_words(rest) or "within days"
    return ""


def how_soon_value(raw) -> str:
    """One of HOW_SOON; anything else is "cannot say". Read as `fixed_value`
    reads a verdict's points, by whole words and never by how the answer
    begins, with the two directions kept apart. An answer that sends the person
    to be seen (the first three) stands whatever is added to it ("emergency
    today: go now", "within days to weeks"): an alarm is not dropped over a
    remark. A reassuring one ("routine", "no follow-up needed") counts only
    when it is the whole answer: "no follow-up needed unless it grows" and
    "routine if it stays small" are conditions, and are "cannot say". An urgent
    answer in the model's own words ("Emergency", "within 1-2 days") is the
    listed value it means (`_soon_in_own_words`, ERRATA E41)."""
    text = raw if isinstance(raw, str) else ""
    words = _said(text).split()
    for value in HOW_SOON:
        for form in dict.fromkeys((value, value.split(",")[0])):     # "routine" is "routine, weeks to months"
            want = _said(form).split()
            if words == want or (value in HOW_SOON[:3] and words[:len(want)] == want):
                return value
    end = _SOON_FIRST_WORDS.search(text)
    first, more = (text[:end.start()], text[end.end():]) if end else (text, "")
    if (not words or _SOON_DENIAL.search(first) or (end and end.group(0) == "?")
            or _SOON_ONLY_DENIED.fullmatch(more)):
        return "cannot say"
    return _soon_in_own_words(" ".join(words)) or "cannot say"


def parse_reconciliation(text: str) -> dict:
    """The reconciliation reply -> {status, fits, conflicts, how_soon,
    why_that_soon}. Only these four are read: whatever else the reply carries
    (a restated finding, a new location, a diagnosis) is dropped. As tolerant of
    the reply's wrapping as the verdict's parser: code fences, prose around the
    object, a missing closing brace, a list holding the object, and keys in
    another case; any of the four may be missing as long as one of fits,
    conflicts or how_soon is there."""
    obj = _reconciliation_object(text)
    if not isinstance(obj, dict):
        return {"status": "parse_error"}
    named = _named(obj)
    got = {field: next((named[k] for k in keys if k in named), None) for field, keys in _RECORD_KEYS.items()}
    if not _has_record_keys(obj):
        return {"status": "parse_error"}
    return {"status": "ok", "fits": _strings(got["fits"], 400, 12),
            "conflicts": _strings(got["conflicts"], 400, 12), "how_soon": how_soon_value(got["how_soon"]),
            "why_that_soon": _plain(got["why_that_soon"] if isinstance(got["why_that_soon"], str) else "", 400)}


# ------------------------------------------------------------------ the frozen verdict
_VERDICT_KEYS = ("status", "abnormal", "where", "features_sure", "said_absent", "most_likely",
                 "alternatives", "could_not_determine", "direction_words", "fixed", "reads", "reads_ok",
                 "chosen_read", "fields", "failed_reads")


def _verdict_digest(verdict: dict) -> str:
    import hashlib  # noqa: PLC0415

    body = {k: verdict.get(k) for k in _VERDICT_KEYS if k in verdict}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=True,
                                     separators=(",", ":")).encode("ascii")).hexdigest()


def freeze(verdict: dict) -> dict:
    """A deep copy of the pictures-only verdict, stamped with a digest of its
    content. Made before the model is told anything about the person; nothing
    later may change it, and `frozen_intact` proves it at save time."""
    copy = json.loads(json.dumps(verdict))
    copy["frozen"] = {"sha256": _verdict_digest(copy), "before_record": True}
    return copy


def frozen_intact(verdict: dict) -> bool:
    stamp = verdict.get("frozen") if isinstance(verdict, dict) else None
    return isinstance(stamp, dict) and stamp.get("sha256") == _verdict_digest(verdict)


# ------------------------------------------------------------------ direction words
# Fixed names of structures that happen to contain a direction word.
_NAMED_STRUCTURE = re.compile(
    r"\b(?:ulnar|radial|median|medial|lateral|anterior|posterior|dorsal|volar|palmar)\s+"
    r"(?:nerve|artery|arteries|vein|styloid|head|notch|collateral|cruciate|meniscus|malleolus|condyle|"
    r"epicondyle|tunnel|tuberosity|tubercle|bursa|horn|ventricle|plate|root)s?\b"
    r"|\b(?:left|right)\s+(?:ventricle|ventricular|atrium|atrial)\b"
    r"|\b(?:extensor|flexor)\s+carpi\s+\w+\b|\blateral\s+(?:view|projection)\b"
    r"|\bright\s+(?:away|now|angle)\b", re.I)
_DIRECTION_WORD = re.compile(
    r"\b(left|right|radial|radially|ulnar|ulnarly|dorsal|dorsally|dorsum|volar|volarly|palmar|medial|"
    r"medially|lateral|laterally|anterior|anteriorly|posterior|posteriorly)\b", re.I)


def _verdict_text(verdict: dict) -> str:
    parts = [verdict.get("where") or "", verdict.get("most_likely") or ""]
    parts += [f.get("feature") or "" for f in (verdict.get("features_sure") or []) + (verdict.get("said_absent") or [])]
    parts += list(verdict.get("alternatives") or [])
    return " . ".join(str(p) for p in parts if p)


def direction_words(verdict: dict, laterality: str = "") -> list[str]:
    """Side and direction words in a pictures-only verdict (left, ulnar, dorsal,
    …), fixed structure names aside. When the scan files give no orientation the
    model was told not to use them, and any it used cannot be relied on.
    `laterality`: the side of the body the file itself names ("left"); the model
    was told it, so repeating that word is not a claim of its own."""
    text = _NAMED_STRUCTURE.sub(" ", _verdict_text(verdict))
    found = dict.fromkeys(m.group(1).lower() for m in _DIRECTION_WORD.finditer(text))
    return [w for w in found if w != str(laterality or "").lower()]


# ------------------------------------------------------------------ where the record puts it
# Positions a record can state, by axis. The code reads them out of the record
# block and holds them against the frozen verdict; the model is not asked to.
#
# The words for a position are also everyday words, and a notice built on one
# is shown to the person as checked by BALM. So a word counts only where the
# text ties it to the body, and where the code cannot tell it says nothing: a
# missing notice is better than a false one.
#   - Named things that are not a place (a radial pulse, a lateral flow test, a
#     lateral view, the ulnar nerve) are left out by the word that follows.
#   - "Left" and "right" are a verb, an adverb and half of "all right" far more
#     often than a side: see `_side`.
_STRUCTURE_AFTER = (r"(?!\s+(?:nerve|artery|arteries|vein|styloid|head|notch|collateral|cruciate|meniscus|"
                    r"malleolus|condyle|epicondyle|tunnel|tuberosity|tubercle|bursa|horn|ventricle|plate|"
                    r"root|view|projection|pulse|deviation|variance|flow|thinking|decubitus|recumbent|"
                    r"drawer|chamber|fossa))")
_LIMB = r"(?:hand|ankle|forearm|arm|elbow|knee|thigh|leg|calf|ankle|foot|heel|neck|head|shoulder|finger|thumb)"
# A body part or structure a side can belong to. Not "back" ("came right
# back"), and not the heart's chambers or a vessel: "left ventricle" names a
# structure, not the side the problem is on.
_PARTS = (
    "hands?|ankles?|forearms?|arms?|elbows?|shoulders?|fingers?|thumbs?|palms?|carpal tunnels?|knees?|"
    "thighs?|legs?|calf|calves|shins?|ankles?|foot|feet|heels?|toes?|hips?|groins?|buttocks?|necks?|heads?|"
    "faces?|jaws?|cheeks?|eyes?|ears?|temples?|chest|breasts?|lungs?|lobes?|ribs?|flanks?|abdomen|"
    "quadrants?|kidneys?|ovary|ovaries|testicles?|testis|radius|ulna|scaphoid|humerus|clavicle|collarbone|"
    "scapula|femur|tibia|fibula|patella|kneecap|limbs?|extremity|extremities|side")
_BODY_PART = f"(?i:{_PARTS})"
_BODY_PART_CAPS = f"(?:{_PARTS.upper()})"       # as a study description writes it: "MRI ANKLE LT"
# Words that may stand between the side and the part: "left index finger".
_PART_WORDS = (r"(?:(?i:upper|lower|distal|proximal|mid|middle|index|ring|little|small|big|great|long|inner|"
               r"outer|dorsal|volar|palmar|medial|lateral|anterior|posterior|first|second|third|fourth|fifth|"
               r"\d(?:st|nd|rd|th))[\s-]+){0,2}")
# Which hand someone uses says "left" or "right" beside a body part and places
# nothing. Taken out of the text before a side is looked for.
_HANDEDNESS = re.compile(
    r"\b(?:left|right)[\s-]?(?:hand|foot)(?:ed(?:ness)?|ers?)\b"                           # right-handed
    r"|\b(?:left|right)[\s-](?:(?:hand|arm|eye|foot|leg|side)[\s-])?dominan(?:t|ce)\b"      # right-hand dominant
    r"|\b(?:left|right)\s+(?:hand|arm|side)\s+(?:is|was)\s+(?:the\s+)?(?:non[\s-]?)?dominant\b"
    r"|\b(?:non[\s-]?)?dominant\s+(?:(?:hand|arm|side|limb|eye|foot|leg)\s*)?(?:(?:is|was)\s+)?[:=(,-]?\s*"
    r"(?:the\s+)?(?:left|right)\b\)?"                                                      # dominant hand: right
    r"|\bhandedness\s*(?:(?:is|was)\s+)?[:=(,-]?\s*(?:left|right)\b\)?"
    r"|\bwrit(?:e|es|ing)\s+with\s+(?:the|his|her|their|my)\s+(?:left|right)(?:\s+hand)?\b", re.I)


def _side(word: str, short: str, letter: str) -> re.Pattern:
    """Where a text ties `word` ("left") to the body. Only these count:
      - the word straight before a body part: "left ankle", "right index
        finger", "on the left side", "left and right ankles";
      - "left-sided";
      - the word after a body part and a comma, colon, dash or bracket, closing
        a clause: "ankle, left", "ankle (left)";
      - what a study description writes, in capitals after a body part in
        capitals: "ANKLE LEFT" where the description ends or goes on as one
        ("KNEE RIGHT 3 VIEWS"), "KNEE RT", "LT ANKLE"; and "knee (R)".
    Not the verb ("she left before the scan", "he left hand therapy", "her
    ankle left her unable to work"), not "all right", "right after" or "right
    away" ("PAIN IN KNEE RIGHT AFTER SURGERY"), not what remains ("one kidney
    left"), not a tag ("the knee, right?"), not radiotherapy ("breast RT"),
    not "Tylenol(R)", and not a bare "on the right", which in a description of
    pictures is the picture's right."""
    w, either = f"(?i:{word})", "(?i:left|right)"
    # After a pronoun, or "patient", the word is the verb ("she left hand therapy"); "all right knee" is
    # "all right". "I" only before "left": it is also the numeral of "grade I right ankle sprain".
    subjects = ("she", "he", "they", "we", "you", "who", "patient", "pt", "all") + (("i",) if word == "left" else ())
    not_verb = "".join(rf"(?<!\b(?i:{p})\s)" for p in subjects)
    # The two sides named together, "left and right ankles", "left knee > right": each of them has to count.
    the = r"(?i:(?:the|my|his|her|their)\s+)?"
    link = (r"(?:\s+(?i:and|or|versus|vs\.?|(?:(?:more|greater|worse|less|better|larger|smaller)\s+)?than)\s+"
            r"|\s*[&/<>+]\s*)" + the)
    link_or_not = rf"(?:\s+(?i:not)\s+{the}|{link})"                  # "left, not right, ankle" names both too
    # "left side effects", "the top right-hand corner", "the left arm of the trial"; "the left side of the
    # picture" is where it is in a picture, not a side of the body.
    part = (rf"{_PART_WORDS}{_BODY_PART}" + r"\b(?!\s+(?i:effects?|corner|column|margin|drive|(?:side\s+)?of\s+"
            r"(?:the\s+)?(?:picture|image|slice|screen|frame|film|page|form|marker|trial|study))\b)")
    clause_end = r"(?=\s*(?:[.,;:)\]]|$))"
    # How a study description goes on after the side: "KNEE RIGHT 3 VIEWS", "ANKLE LT WITHOUT CONTRAST".
    described = (r"(?=\s*(?:[.,;:()\]]|$)|\s+(?i:with|without|w|wo|contrast|views?|\d+|ap|pa|lat|lateral|obl|"
                 r"oblique|complete|limited|min|minimum|routine|portable|standing|unilateral|arthrogram)\b)")
    not_adverb = r"(?!\s+(?i:after|before|away|now|then|when|above|below|over|under|behind|next|back|up|down)\b)"
    return re.compile("|".join((
        rf"(?<![\w-]){not_verb}{w}(?:{link_or_not}{either})?[\s-]+{part}",            # left ankle, left and right ankles
        rf"(?<![\w-]){not_verb}{either}[\s-]+{part}{link}{w}\b{not_adverb}",          # right knee > left
        rf"(?<![\w-]){w}[\s-]sided\b",                                                # left-sided
        rf"\b{_BODY_PART}\s*[,(:–-]\s*{w}\b{clause_end}",                             # ankle, left
        rf"\b{_BODY_PART_CAPS}(?:\s+|\s*[,(:–-]\s*)(?:{word.upper()}|{short})\b{described}",   # ANKLE LT
        rf"\b{short}\s+{_BODY_PART_CAPS}\b",                                          # LT ANKLE
        rf"\b{_BODY_PART}\s*\({letter}\)|\({letter}\)\s*{_BODY_PART}\b",              # knee (L), (L) knee
    )), re.M)


_PLACES = (
    ("side", (
        ("the left", _side("left", "LT", "L"), None),
        ("the right", _side("right", "RT", "R"), None))),
    ("surface", (
        ("the palm side", re.compile(
            r"\b(?:palmar|volar(?:ly)?)\b" + _STRUCTURE_AFTER
            + r"|\bpalm\b(?!\s+(?:oil|trees?|springs|sunday|beach|sugar|kernel|off)\b)", re.I), None),
        ("the back (dorsal) side", re.compile(
            r"\bdors(?:al|ally|um)\b" + _STRUCTURE_AFTER
            + r"|(?<!like the )\bback of (?:the |my |his |her |their )?(?:left |right )?" + _LIMB + r"\b",
            re.I), None))),
    ("edge", (
        ("the thumb (radial) side", re.compile(
            r"\bradial(?:ly)?\b" + _STRUCTURE_AFTER + r"|\bthumb side\b|\btowards? the thumb\b", re.I), None),
        ("the little-finger (ulnar) side", re.compile(
            r"\bulnar(?:ly)?\b" + _STRUCTURE_AFTER
            + r"|\b(?:little|small|pinky|fifth)[- ]finger side\b|\bpinky side\b"
              r"|\btowards? the (?:little|small|fifth) finger\b|\btowards? the pinky\b", re.I), None))),
    ("midline", (
        ("the inner (medial) side", re.compile(r"\bmedial(?:ly)?\b" + _STRUCTURE_AFTER, re.I), None),
        ("the outer (lateral) side", re.compile(r"\blateral(?:ly)?\b" + _STRUCTURE_AFTER, re.I), None))),
    ("depth", (
        ("the front (anterior)", re.compile(r"\banterior(?:ly)?\b" + _STRUCTURE_AFTER, re.I), None),
        ("the back (posterior)", re.compile(r"\bposterior(?:ly)?\b" + _STRUCTURE_AFTER, re.I), None))),
)
# Lists in the record block that are not about this study's complaint, and
# stored documents that are not linked to this study (context.OTHER_DOCUMENT).
_NOT_THIS_STUDY = ("Active problems:", "Current medicines:", "Past procedures:", "Past problems",
                   "Other document in Records")
# The parts of the record block (context.gather) that can say where THIS
# study's problem is (ERRATA E41): the study's own line and what came with the
# scan, the person's notes on this study, and a report linked to it. A visit
# near the study date is about whatever the person was seen for ("Right ankle
# sprain follow-up" says nothing about a ankle), so of a visit only this counts:
#   - the whole visit, when the only body part it names is this study's (its
#     reason and its summary are written one after the other and are read
#     together: "Ankle lump. Right side, firm, grew over two weeks.");
#   - else a sentence that names this study's body part and no other;
#   - else a side the sentence ties to this study's body part, whatever else
#     the sentence names ("Right ankle and forearm pain": "Right ankle").
# A note on an earlier study is about that study and never counts. A line the
# code does not know says nothing.
_THIS_STUDY = "This study:"
_SCAN_FACTS = ("Reason given with the scan:", "History given with the scan:", "Diagnosis recorded with the scan:",
               "Procedure requested:")
_VISITS = ("Visits near the study date:", "Most recent visits:")
_NOTES = "The person's own notes on this and earlier imaging:"
_NOTE_ON_THIS_STUDY = "- On this study:"
_LINKED_REPORT = "Report stored in Records for this study (a document linked to it):"
_SENTENCE_END = re.compile(r"(?<=[.;!?])\s+")
# The body parts a sentence names, in the words of `_PARTS`. The hand, the ankle
# and their parts are one place: a record names places on them by those parts
# ("the palm side of my ankle", "toward the little-finger side"). The radius
# and the ulna count with a study of the ankle ("distal radius fracture"), not
# with one of a finger.
_NAMES_A_PART = re.compile(rf"\b(?:{_PARTS})\b", re.I)
_SAME_PART = {"feet": "foot", "calves": "calf", "ovaries": "ovary", "testis": "testicle", "kneecap": "patella",
              "collarbone": "clavicle", "extremities": "extremity"}
_HAND_AND_ANKLE = frozenset(("hand", "ankle", "finger", "thumb", "palm", "carpal tunnel", "scaphoid"))
_ANKLE_BONES = frozenset(("radius", "ulna"))
_NOT_A_PLACE = frozenset(("side", "limb", "extremity"))


def _part_words(text: str) -> set[str]:
    out = set()
    for m in _NAMES_A_PART.finditer(str(text or "")):
        word = " ".join(m.group(0).lower().split())
        out.add(_SAME_PART.get(word) or (word[:-1] if word.endswith("s") and word not in ("radius", "humerus")
                                         else word))
    return out - _NOT_A_PLACE


def _parts_named(text: str) -> set[str]:
    return {"hand and ankle" if word in _HAND_AND_ANKLE else word for word in _part_words(text)}


def _visit_says(line: str, study: set[str]) -> list[str]:
    """What one visit line says about the body part this study is of."""
    named = _parts_named(line)
    if not (named and study):
        return []
    if named <= study:
        return [line]
    kept = []
    for sentence in _SENTENCE_END.split(line):
        if (here := _parts_named(sentence)) and here <= study:
            kept.append(sentence)
        else:           # which hand the person uses is no side of the body: out before a side is looked for
            kept += [m.group(0) for _label, side, _exact in _PLACES[0][1]
                     for m in side.finditer(_HANDEDNESS.sub(" ; ", sentence)) if _parts_named(m.group(0)) & study]
    return kept


def _about_this_study(record_text: str) -> str:
    """The lines and sentences of a record block that can place this study's
    problem. Text that is not a record block (one always opens with the study's
    own line) is taken whole, the lists aside, as it always was."""
    lines = str(record_text or "").splitlines()
    if not any(ln.startswith(_THIS_STUDY) for ln in lines):
        return "\n".join(ln for ln in lines if not ln.startswith(_NOT_THIS_STUDY))
    kept, part, study = [], "", set()
    for ln in lines:
        if ln.startswith(_THIS_STUDY):
            part, study = "study", _parts_named(ln)
            if "ankle" in _part_words(ln):
                study |= _ANKLE_BONES
            kept.append(ln)
        elif ln.startswith(_VISITS):
            part = "visits"
        elif ln.startswith(_NOTES):
            part = "notes"
        elif ln.startswith(_LINKED_REPORT):
            part = "report"
        elif part == "study" and ln.startswith(_SCAN_FACTS):
            kept.append(ln)
        elif part == "notes" and ln.startswith("- "):
            if ln.startswith(_NOTE_ON_THIS_STUDY):
                kept.append(ln)
        elif part == "report" and ln.startswith("- "):
            kept.append(ln)
        elif part == "visits" and ln.startswith("- "):
            kept += _visit_says(ln, study)
        else:
            part = ""              # a list, another document, or a line the code does not know
    return "\n".join(kept)


def places_in(text: str) -> dict[str, list[str]]:
    """axis -> the positions a text states on it, in order of first mention."""
    text = _HANDEDNESS.sub(" ; ", str(text or ""))
    out: dict[str, list[str]] = {}
    for axis, options in _PLACES:
        for label, pattern, exact in options:
            if pattern.search(text) or (exact is not None and exact.search(text)):
                out.setdefault(axis, []).append(label)
    return out


def _listed(labels: list[str]) -> str:
    return labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]


def location_check(record_text: str, verdict: dict, *, sides_from_file: bool, laterality: str = "") -> dict:
    """Does the record put the problem somewhere the pictures alone did not?
    Worked out here, in code, from the record block and the FROZEN verdict.

    Only what the record says about this study counts (`_about_this_study`). A
    position counts for the record only when the record states exactly one on
    that axis (a record naming both ankles does not say which this study is of).
    A position counts for the pictures only when the scan files gave the
    directions (`sides_from_file`); the side of the body examined is taken from
    the file (`laterality`), never from the model.
    -> {method, record, pictures, notices}: `notices` are plain sentences."""
    stated = {axis: labels[0] for axis, labels in places_in(_about_this_study(record_text)).items()
              if len(labels) == 1}
    seen = places_in(_NAMED_STRUCTURE.sub(" ", _verdict_text(verdict))) if sides_from_file else {}
    notices, unshown, pictures = [], [], {}
    for axis, label in stated.items():
        if axis == "side" and laterality in ("left", "right"):
            pictures[axis] = f"the {laterality}"
            if label != pictures[axis]:
                notices.append(f"Your record says {label} side; the scan file says {pictures[axis]} side.")
            continue
        got = seen.get(axis) or []
        if not got:
            unshown.append(label)
            continue
        pictures[axis] = got[0]
        if got != [label]:
            notices.append(f"Your record places the problem on {label}; the pictures alone were read as "
                           f"{_listed(got)}. These do not agree.")
    if unshown:
        note = f"Your record places the problem on {_listed(unshown)}; the pictures alone did not show that."
        if not sides_from_file:
            note += (" These picture files do not record which way the pictures face, so the AI cannot "
                     "tell sides from them.")
        notices.append(note)        # after any outright disagreement
    return {"method": LOCATION_METHOD, "record": stated, "pictures": pictures, "notices": notices}


# ------------------------------------------------------------------ a threaded draft for other readers
def draft_findings(verdict: dict) -> list[dict]:
    """The things a frozen verdict is sure it saw, as `findings` rows (the shape
    earlier drafts used): what the report check and the swarm look for."""
    rows = []
    for f in (verdict or {}).get("features_sure") or []:
        row = {"region": "unspecified", "finding": f.get("feature") or "", "slices": list(f.get("pictures") or []),
               "series": (f.get("series") or [""])[0], "series_name": (f.get("series_names") or [""])[0]}
        if f.get("frame_ref"):
            row["frame_ref"] = f["frame_ref"]
        rows.append(row)
    return rows


def report_check_findings(draft: dict) -> list[dict]:
    """What the report check compares a radiologist's report with. A threaded
    draft adds the frozen verdict's leading explanation to the things it saw;
    an earlier draft is its findings, as before."""
    findings = [f for f in (draft or {}).get("findings") or [] if isinstance(f, dict)]
    verdict = (draft or {}).get("pictures_only")
    if isinstance(verdict, dict) and verdict.get("status") == "ok" and verdict.get("most_likely"):
        others = "; ".join(verdict.get("alternatives") or [])
        findings = findings + [{"region": "overall, from the pictures alone",
                                "finding": f"Most likely: {verdict['most_likely']}."
                                           + (f" Alternatives: {others}." if others else "")}]
    return findings
