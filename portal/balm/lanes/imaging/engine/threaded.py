"""The threaded image read (ERRATA E19): the driver.

One read is ONE conversation with the vision model, run one call at a time:

  1. look       a pre-contrast anatomical series first; then the model chooses
                the next series and the question it should answer, for at most
                readplan.MAX_PICTURE_TURNS picture turns. Each turn shows about
                16 slices centred on the skin marker (found by a separate cheap
                call on small pictures) or spread evenly when there is none.
                Enhancement after contrast is judged by its pattern on the
                post-contrast pictures, each part against muscle. A
                before-and-after comparison is asked for only with a
                pre-contrast partner KNOWN to be like-for-like (same plane,
                kind, sequence family and image type); that partner is shown
                first when the conversation lacks it, and when the plane has
                none and another plane has such a pair the model is told and
                may choose it. Stand-alone pictures (X-rays) all go in one turn.
  2. verdict    from the pictures alone: free text plus fixed fields

A single read varies from run to run, so a draft is built from PICTURE_READS
independent reads (default 3), one after another:

  3. agree      in code, no model call: per fixed field the value most reads
                gave and how many gave it. That agreed verdict is FROZEN, before
                anything about the person is read.
  4. record     once, only with the cross-card consent: the connected record
                block (engine/context.py) and three questions - what fits, what
                conflicts, how soon. Stored apart. The code, not the model,
                compares the record's stated location with the frozen verdict.

A turn that fails is written down in plain words and its conversation carries
on without it. The read fails as a job only when the AI answered for no
picture turn at all. Every call's time and tokens are added up.
"""
from __future__ import annotations

import copy
import sys
import time
from dataclasses import dataclass, field

import numpy as np

from balm.core import ai as ai_mod
from balm.core import consent as consent_mod
from balm.core.ai import AIUnavailable

from . import airead, context, measure, orient, readplan, seqfacts, store

DRAFT_VERSION = 3
# How many independent pictures-only reads one draft is built from. One read is
# a coin with a good side: on a real study the same model called the same
# pictures a cyst in most runs and a solid mass in some. The number is the
# install's setting (Settings.imaging_picture_reads, BALM_IMAGING_PICTURE_READS,
# 1 to 5); PICTURE_READS is what is used where there is no running app.
PICTURE_READS = 3
MAX_PICTURE_READS = 5
# After this many calls in a row that the AI did not answer at all, no further
# series are tried: with a 600 s deadline per call a gate that has stopped
# answering would otherwise hold the job for hours.
STOP_AFTER_FAILURES = 2

WHY = {
    "ai_timeout": "the AI took too long to answer",
    "ai_truncated": "the AI's answer was cut off before it finished",
    "ai_unavailable": "the AI was not available",
    "parse": "the AI answered, but not in a form BALM could read",
    "pictures": "its pictures could not be opened",
}
_NO_RECORD = {
    "consent": "Your record was not compared with the pictures: reading across cards needs the Swarm "
               "review consent, which is off.",
    "consent_withdrawn": "Your record was not compared with the pictures: the Swarm review consent was "
                         "switched off during the read.",
    "nothing": "There was nothing in your record to compare the pictures with.",
    "no_verdict": "Your record was not brought in: without a verdict from the pictures alone there is "
                  "nothing to hold it against.",
}
_SIDE_NOTES = {
    "none": "Side could not be determined from these pictures: the scan files do not record which way the "
            "pictures face, so the AI was told not to name left or right, thumb side or little-finger side, "
            "palm side or back.",
    "some": "The scan files record which way the pictures face for some series only. For the others the "
            "side could not be determined from the pictures, and the AI was told not to name sides.",
    "all": "Directions come from the scan files, not from the AI. They are the directions of the body as "
           "it lay in the scanner; the files do not record how a limb was turned, so thumb side, "
           "little-finger side, palm side and back are not stated.",
}


def picture_reads() -> int:
    """The number of independent reads a draft is built from: the running
    app's `imaging_picture_reads` setting, else PICTURE_READS; held to 1 to
    MAX_PICTURE_READS."""
    from balm.core import jobs as jobs_mod  # noqa: PLC0415

    settings = getattr(getattr(getattr(jobs_mod, "_APP", None), "state", None), "settings", None)
    for wanted in (getattr(settings, "imaging_picture_reads", None), PICTURE_READS):
        try:
            return max(1, min(MAX_PICTURE_READS, int(wanted)))
        except (TypeError, ValueError):
            continue
    return 3


@dataclass
class ReadResult:
    draft: dict
    models: set[str] = field(default_factory=set)
    # The subtraction BALM made, for the viewer: {name, pictures: [uint16 arrays],
    # window} or None when no pair of series could be lined up.
    derived: dict | None = None


# ------------------------------------------------------------------ what BALM establishes itself
MEASURED_MODALITY = "MR"      # before-and-after pairs are measured on MRI only
FACT_PICTURES = 6             # pictures of a series its pixel facts are taken from
MAX_PAIRS_TRIED = 4
MAX_DERIVED_PICTURES = 200
_KIND_ORDER = {"water": 0, "in-phase": 1, "fat-suppressed": 2, "plain": 3}


class _Measuring:
    """The measuring layer's part that needs no model (ERRATA E19): what each
    series is, which post-contrast series has a true pre-contrast partner, and
    whether the two line up. Never raises: what cannot be established is
    written down as not determined."""

    def __init__(self, study: "_Study"):
        self.study = study
        self.pairs: list[dict] = []          # every candidate pair tried, sound or not
        self.pair: measure.Pair | None = None
        self.why = ""
        try:
            self._facts()
            self._pair_up()
        except Exception as e:  # noqa: BLE001 — measuring is an extra: the read goes on without it
            print(f"balm.imaging read: measuring layer stopped ({type(e).__name__})", file=sys.stderr)
            self.pair, self.why = None, "BALM could not open the pictures to measure them"

    def _series(self, s: readplan.ThreadSeries) -> measure.Series:
        ctx = self.study.ctx

        def load(n: int):
            inst, frame = s.flat[n - 1]
            u16, imeta = store.frame_data(ctx.user_id, ctx.ukey, ctx.blobs, inst, frame)
            if getattr(u16, "ndim", 2) != 2:
                raise ValueError("a colour picture is not measured")
            return (np.asarray(u16, dtype=np.float64) * float(imeta.get("slope", 1.0) or 1.0)
                    + float(imeta.get("intercept", 0.0) or 0.0))
        return measure.Series(number=s.number, name=s.name, total=s.total, load=load,
                              geometry=s.orientation.get("geometry"), kind=s.facts.get("kind") or "")

    def _volumes(self) -> list[readplan.ThreadSeries]:
        return [s for s in self.study.plan.stacks if s.modality == MEASURED_MODALITY and s.total >= 3]

    def _facts(self) -> None:
        loaded = {}
        volumes = {s.number for s in self._volumes()}
        for s in self.study.plan.series:
            pixels = None
            if s.number in volumes:
                try:
                    loaded[s.number] = self._series(s)
                    pixels = seqfacts.from_pixels([loaded[s.number].picture(n)
                                                   for n in measure.middle_numbers(s.total, FACT_PICTURES)])
                except Exception as e:  # noqa: BLE001 — one unreadable series is "not determined"
                    print(f"balm.imaging read: series pixels unreadable ({type(e).__name__})", file=sys.stderr)
            s.facts = seqfacts.combine(s.orientation.get("file"), readplan.described(s.desc), pixels)
        # Two Dixon images of ONE acquisition tell each other apart: the
        # opposed-phase one carries the black outlines, its sibling does not.
        dixon = [s for s in self._volumes() if s.facts.get("family") == "Dixon" and s.number in loaded
                 and s.facts.get("pixels") and s.facts["pixels"].get("dark_lines") is not None]
        for i, a in enumerate(dixon):
            for b in dixon[i + 1:]:
                if (a.plane != b.plane or a.post_contrast != b.post_contrast or a.total != b.total
                        or not measure.siblings(loaded[a.number], loaded[b.number])):
                    continue
                self._siblings(a, b)

    @staticmethod
    def _siblings(a: readplan.ThreadSeries, b: readplan.ThreadSeries) -> None:
        lines = {x.number: float(x.facts["pixels"]["dark_lines"]) for x in (a, b)}
        more, less = (a, b) if lines[a.number] >= lines[b.number] else (b, a)
        told = (lines[more.number] >= seqfacts.ETCHED_SHARE
                and lines[more.number] >= seqfacts.SIBLING_LINES_RATIO * max(lines[less.number], 1e-6))
        for x, other in ((more, less), (less, more)):
            if x.facts.get("image_type_from") != "pixels":
                continue
            if told and x.facts["image_type"] == ("opposed-phase" if x is more else "in-phase"):
                x.facts["image_type_confidence"] = "high"
                x.facts["sibling"] = other.number
            elif x.facts["image_type"] == other.facts.get("image_type"):
                # Two images of one acquisition cannot be the same Dixon image.
                x.facts["image_type_confidence"] = ""
                x.facts["conflicts"] = x.facts["conflicts"] + [
                    f"it and series {other.number} are two images of one scan, yet the pixels of both look like "
                    f"the {x.facts['image_type']} image"]
            x.facts["kind"] = seqfacts.kind_of(x.facts)
            x.facts["kind_from"] = "pixels" if x.facts["kind"] else ""

    def _order(self, post: readplan.ThreadSeries) -> int:
        """Which scan after contrast `post` is, in the study's order: series
        that are images of one scan (same plane, same number of pictures, next
        to each other) count as one."""
        order, last = 0, None
        for s in self.study.plan.stacks:
            if not s.post_contrast:
                continue
            if last is None or (s.plane, s.total) != (last.plane, last.total) or s.number != last.number + 1:
                order += 1
            last = s
            if s.number == post.number:
                return order
        return 0

    def _pair_up(self) -> None:
        volumes = self._volumes()
        posts = [s for s in volumes if s.post_contrast]
        pres = [s for s in volumes if not s.post_contrast]
        if not volumes:
            self.why = "this study has no MRI series of slices, which is all BALM measures"
            return
        if not posts:
            self.why = "no series of this study is marked as taken after contrast"
            return
        candidates = [(post, pre) for post in posts for pre in pres
                      if post.plane and pre.plane == post.plane and post.facts.get("kind")
                      and post.facts["kind"] == pre.facts.get("kind")
                      and post.facts["kind"] in seqfacts.MEASURABLE_KINDS]
        candidates.sort(key=lambda c: (_KIND_ORDER[c[0].facts["kind"]], c[0].number, c[1].number))
        if not candidates:
            self.why = ("no series taken before contrast is known to be the same plane and the same kind of "
                        "picture as one taken after it")
            return
        for post, pre in candidates[:MAX_PAIRS_TRIED]:
            pair = measure.pair_up(self._series(pre), self._series(post))
            pair.minutes = post.facts.get("contrast_minutes")
            pair.order = self._order(post)
            self.pairs.append(pair.facts())
            if pair.sound and (self.pair is None or pair.alignment["correlation"] > self.pair.alignment["correlation"]):
                self.pair = pair
        if self.pair is None:
            self.why = "; ".join(dict.fromkeys(p["why"] for p in self.pairs if p["why"])) or \
                "the series taken before and after contrast could not be lined up"

    def types(self) -> list[dict]:
        return [{"series": s.series_id, "number": s.number, "name": s.name, "kind": s.facts.get("kind") or "",
                 "what": seqfacts.sentence(s.facts), "sibling": s.facts.get("sibling")}
                for s in self._volumes()]

    def derived(self) -> dict | None:
        """The subtraction of the lined-up pair as stored pictures for the viewer."""
        pair = self.pair
        if pair is None:
            return None
        numbers = pair.numbers()[:MAX_DERIVED_PICTURES]
        pictures = [measure.subtraction_stored(pair.subtraction(n)) for n in numbers]
        return {"name": f"Derived by BALM: subtraction, series {pair.post.number} after contrast minus series "
                        f"{pair.pre.number} before", "pictures": pictures, "window": measure.STORED_WINDOW,
                "before": pair.pre.number, "after": pair.post.number, "numbers": numbers}


class _Study:
    """What every read of one study shares: the plan, which way the pictures
    face, and the running cost of all the calls."""

    def __init__(self, ctx, detail: dict):
        self.ctx, self.detail = ctx, detail
        self.user_id = ctx.user_id
        orientations = {}
        for s in detail.get("series") or []:
            flat = [(inst["id"], 0) for inst in s.get("instances") or []]
            orientations[s["id"]] = orient.read_series(ctx.user_id, ctx.blobs, flat)
        self.plan = readplan.thread_plan(detail, orientations)
        known = [bool(s.orientation.get("known")) for s in self.plan.series]
        self.sides = "all" if known and all(known) else "some" if any(known) else "none"
        sides = {s.orientation.get("laterality") for s in self.plan.series} - {"", None}
        self.laterality = sides.pop() if len(sides) == 1 else ""
        self.marker = any(seeks_marker(s) for s in self.plan.series)
        self.measuring = _Measuring(self)       # no model call: what each series is, and a true pair
        self.reads = picture_reads()
        self.models: set[str] = set()
        self.notes: list[str] = []
        self.cost = {"calls": 0, "calls_failed": 0, "seconds": 0.0, "tokens_in": 0, "tokens_out": 0,
                     "largest_prompt": 0}
        # Whether the record may be brought in is asked again when it is needed;
        # this only tells "was off" from "was switched off during the read".
        self.record_allowed_at_start = consent_mod.is_allowed(self.user_id, context.CONSENT_SCOPE)

    @property
    def side_words(self) -> str:
        return "file" if self.sides != "none" else "none"

    def system_text(self) -> str:
        plan = self.plan
        return airead.thread_system(
            modalities=self.detail.get("modalities") or sorted({s.modality for s in plan.series}),
            body_part=self.detail.get("body_part") or plan.series[0].body_part,
            laterality=self.laterality,
            lines=[airead.series_line(s.number, s.name, s.plane, s.total, s.stack) for s in plan.series],
            volumes=bool(plan.stacks), marker=self.marker, sides=self.side_words)

    def call(self, pictures, prompt: str, purpose: str):
        """One model call -> (reply text | None, why it failed, the error). Time
        and tokens are added to the read's cost whether it worked or not."""
        if not consent_mod.is_allowed(self.user_id, "ai_processing"):
            raise consent_mod.ConsentRequired("ai_processing")
        t0 = time.monotonic()
        self.cost["calls"] += 1
        try:
            res = self.ctx.ai.vision(pictures, prompt, purpose=purpose, user_id=self.user_id)
        except AIUnavailable as e:
            self.cost["seconds"] += time.monotonic() - t0
            self.cost["calls_failed"] += 1
            self.cost["tokens_in"] += int(getattr(e, "tokens_in", 0) or 0)
            self.cost["tokens_out"] += int(getattr(e, "tokens_out", 0) or 0)
            code = getattr(e, "code", "") or "ai_unavailable"
            return None, WHY.get(code, WHY["ai_unavailable"]), e
        self.cost["seconds"] += time.monotonic() - t0
        self.cost["tokens_in"] += int(res.tokens_in or 0)
        self.cost["tokens_out"] += int(res.tokens_out or 0)
        self.cost["largest_prompt"] = max(self.cost["largest_prompt"], int(res.tokens_in or 0))
        if res.model:
            self.models.add(res.model)
        return res.text, "", None

    def progress(self, read: int, within: float, stage: str) -> None:
        """Stage "read<r>/<R>:<what>…" for the page; `within`: how far through its read (0..1)."""
        pct = 3 + int(80 * ((read - 1) + max(0.0, min(1.0, within))) / self.reads)
        self.ctx.progress(pct, f"read{read}/{self.reads}:{stage}")


def seeks_marker(s: readplan.ThreadSeries) -> bool:
    return s.stack and s.total > 1 and s.modality in readplan.MARKER_MODALITIES


class _Read:
    """One independent read: one conversation, its picture turns and its verdict."""

    def __init__(self, study: _Study, number: int):
        self.study, self.number = study, number
        self.ctx, self.user_id, self.plan = study.ctx, study.user_id, study.plan
        self.thread = ai_mod.VisionThread(system=study.system_text(), thinking=True)
        self.turns: list[dict] = []
        self.shown: dict[int, dict] = {}        # series number -> what the model saw of it
        self.failures = 0                        # AI calls in a row with no answer
        self.last_error: Exception | None = None
        self.calls = 0
        self.verdict: dict = {"status": "failed", "reason": "the read did not get that far"}
        self.measured: dict = {"read": number, "status": "not_run", "why": "", "marks": [], "region": None,
                               "measurement": None, "subtraction": None}

    # ------------------------------------------------------------------ calls
    @property
    def stopped(self) -> bool:
        return self.failures >= STOP_AFTER_FAILURES

    def _call(self, pictures, prompt: str, purpose: str):
        """One model call of this read -> (reply text | None, why it failed)."""
        self.calls += 1
        text, why, error = self.study.call(pictures, prompt, purpose)
        if text is None:
            self.failures += 1
            self.last_error = error
        else:
            self.failures = 0
        return text, why

    def ask(self, prompt: str, purpose: str):
        """A turn of the conversation -> (reply | None, why). A reply joins the
        thread; a failed turn is dropped from it, so the thread is never lost."""
        text, why = self._call(self.thread, prompt, purpose)
        if text is None:
            self.thread.drop()
        else:
            self.thread.keep(prompt, text)
        return text, why

    def _note(self, text: str) -> None:
        self.study.notes.append(f"Read {self.number}: {text}" if self.study.reads > 1 else text)

    # ------------------------------------------------------------------ picture turns
    @property
    def turns_left(self) -> int:
        return readplan.MAX_PICTURE_TURNS - len(self.turns)

    def _progress(self, what: str, number: int | None = None) -> None:
        """Stage "<what>:<picture turn>:<most turns>[:<series number>]"."""
        k = max(1, min(readplan.MAX_PICTURE_TURNS, len(self.turns)))
        within = ((k - 1) + {"locate": 0.0, "look": 0.35, "choose": 0.8}[what]) / (readplan.MAX_PICTURE_TURNS + 1)
        self.study.progress(self.number, within,
                            f"{what}:{k}:{readplan.MAX_PICTURE_TURNS}" + (f":{number}" if number else ""))

    def _budget(self) -> int:
        left = readplan.REQUEST_PICTURE_BYTES - self.thread.picture_bytes
        return max(1, left // max(1, self.turns_left))

    def _turn(self, s: readplan.ThreadSeries | None, chosen_by: str, why: str = "") -> dict:
        turn = {"read": self.number, "n": len(self.turns) + 1, "kind": "look" if s is not None and s.stack else "views",
                "series": s.series_id if s is not None else "", "series_number": s.number if s is not None else 0,
                "name": s.name if s is not None else "Every picture", "plane": s.plane if s is not None else "",
                "pictures_total": s.total if s is not None else self.plan.pictures_total, "pictures": [],
                "chosen_by": chosen_by, "why": why, "localisation": "", "marker_pictures": [],
                "directions": (s.orientation.get("text") or "") if s is not None else "", "question": "",
                "compared_with": [], "status": "failed", "reason": "", "answer": ""}
        self.turns.append(turn)
        return turn

    def _locate(self, s: readplan.ThreadSeries, turn: dict) -> list[int]:
        """Which slices of a series to show: around the skin marker when the
        marker search finds one, else spread evenly. Fills the turn's record:
        `localisation` says in plain words how the slices were chosen."""
        spread = "every slice" if s.total <= readplan.WINDOW_CAP else "spread evenly across the series"
        if not seeks_marker(s) or s.total <= 2:
            turn["localisation"] = spread
            return readplan.even_window(s.total)
        self._progress("locate", s.number)
        numbers, step = readplan.locate_numbers(s.total)
        try:
            small = readplan.render_slices(
                self.user_id, self.ctx.ukey, self.ctx.blobs, s, numbers,
                short_side=readplan.LOCATE_SHORT_SIDE, enlarge=False, caption=lambda n: f"Picture {n}")
        except Exception as e:  # noqa: BLE001 — the look itself will say the pictures cannot be opened
            print(f"balm.imaging read: marker search pictures unreadable ({type(e).__name__})", file=sys.stderr)
            turn["localisation"] = spread
            return readplan.even_window(s.total)
        shown_numbers = small.numbers(s.number)
        # A separate one-turn conversation on small pictures: not part of the read's thread.
        search = ai_mod.VisionThread(thinking=True).show(small.pictures, lead=airead.locate_lead(
            len(shown_numbers), s.modality, s.plane, len(shown_numbers) < s.total))
        text, why = self._call(search, airead.LOCATE_QUESTION, airead.LOCATE_PURPOSE)
        if text is None:
            turn["localisation"] = f"{spread}: the search for a skin marker failed ({why})"
            return readplan.even_window(s.total)
        reply = airead.parse_marker(text, shown_numbers)
        run = readplan.marker_run(reply["reported"], shown_numbers)
        if not run:
            turn["marker_searched"] = reply["status"] == "ok"
            turn["localisation"] = (f"{spread}: no skin marker was found on it" if reply["status"] == "ok"
                                    else f"{spread}: the search for a skin marker gave no usable answer")
            return readplan.even_window(s.total)
        turn["marker_pictures"] = run
        turn["marker_where"] = reply["where"]
        turn["localisation"] = "around the skin marker"
        return readplan.marker_window(run, s.total, step)

    def _look(self, s: readplan.ThreadSeries, question: str | None, chosen_by: str, why: str = "",
              pairing: str = "") -> bool:
        """One picture turn on one series. -> True when the AI answered."""
        budget = self._budget()
        turn = self._turn(s, chosen_by, why)
        if pairing:
            turn["pairing"] = pairing
        numbers = self._locate(s, turn) if s.stack else list(range(1, min(s.total, readplan.MAX_VIEWS) + 1))
        self._progress("look", s.number)
        try:
            if s.stack:
                shown = readplan.render_slices(self.user_id, self.ctx.ukey, self.ctx.blobs, s, numbers,
                                               budget=budget)
            else:
                turn["localisation"] = "every picture"
                shown = readplan.render_views(self.user_id, self.ctx.ukey, self.ctx.blobs,
                                              [(s, n) for n in numbers], budget)
        except Exception as e:  # noqa: BLE001 — one unreadable series must not end the read
            # the class name only: exception text can quote stored values
            print(f"balm.imaging read: series pictures unreadable ({type(e).__name__})", file=sys.stderr)
            turn["reason"] = WHY["pictures"]
            return False
        sent = shown.numbers(s.number)
        turn["pictures"] = sent
        turn["size"] = shown.side
        if question is None:
            question = airead.FIRST_QUESTION_MARKER if turn["marker_pictures"] else airead.FIRST_QUESTION
        asked = question
        if s.post_contrast and s.stack:
            asked += "\n\n" + self._contrast_note(s, turn)
        turn["question"] = asked
        head = airead.look_head(
            s.number, s.name, s.plane, len(sent), s.total,
            marker=True if turn["marker_pictures"] else False if turn.get("marker_searched") else None,
            directions=turn["directions"], sides=self.study.side_words, stack=s.stack)
        self.thread.show(shown.pictures, lead=head)
        text, failed = self.ask(asked, airead.LOOK_PURPOSE)
        if text is None:
            turn["reason"] = failed
            return False
        turn.update(status="answered", answer=text[:airead.MAX_ANSWER_CHARS])
        seen = self.shown.setdefault(s.number, {"series": s.series_id, "name": s.name, "refs": {}})
        seen["refs"].update(shown.refs(s.number))
        return True

    def _answered(self) -> set[int]:
        return {t["series_number"] for t in self.turns if t["status"] == "answered"}

    def _attempted(self) -> set[int]:
        return {t["series_number"] for t in self.turns}

    def _contrast_note(self, post: readplan.ThreadSeries, turn: dict) -> str:
        """How a post-contrast series is to be judged: by its pattern on its own
        pictures; against a pre-contrast series only when the pair is known to be
        like-for-like. Records on the turn what it was held against."""
        answered = self._answered()
        match = readplan.matching_pre(self.plan, post, answered)
        pre = [match] if match is not None and match.number in answered else []
        mine = readplan.dixon_component(post.desc)
        across = []
        for s in self.plan.stacks:
            if s.number not in answered or s.post_contrast or not s.plane or s.plane != post.plane or s in pre:
                continue
            if readplan.sequence_family(s.desc) == readplan.sequence_family(post.desc) == "Dixon" \
                    and s.weighting == post.weighting:
                theirs = readplan.dixon_component(s.desc)
                why = ((f"it is the {theirs} Dixon image" if theirs else "its description does not say which "
                        "Dixon image it is") + ", and " + (f"this series is the {mine} image" if mine
                                                           else "this series' description does not say which it is"))
            else:
                why = "it is a different kind of sequence"
            across.append((s, why))
        turn["compared_with"] = [s.number for s in pre]
        turn["like_for_like"] = bool(pre)
        turn["across_image_types"] = [s.number for s, _why in across]
        siblings = readplan.post_siblings(self.plan, post)
        label = lambda s: f"{s.number}, {s.name}"  # noqa: E731
        return airead.post_contrast_note([label(s) for s in pre], [(label(s), why) for s, why in across],
                                         [str(s.number) for s in siblings])

    def _unseen(self) -> list[readplan.ThreadSeries]:
        """Series no picture turn has tried yet: what the model can still choose."""
        attempted = self._attempted()
        return [s for s in self.plan.series if s.number not in attempted]

    def _pick(self, text: str):
        """A choice reply -> (series | None, question, why, problem). `problem`
        is "" for a usable choice or a plain decline (series None)."""
        choice = airead.parse_choice(text)
        if choice["status"] != "ok":
            return None, "", "", "Your reply could not be read as the JSON asked for."
        if choice["series"] is None:
            return None, "", choice["why"], ""
        s = self.plan.by_number(choice["series"])
        if s is None:
            return None, "", "", "There is no series with that number in this examination."
        if s.number in self._attempted():
            return None, "", "", (f"Series {s.number} has already been shown in this conversation. "
                                  "Choose a series not shown yet.")
        return s, choice["question"] or airead.DEFAULT_QUESTION, choice["why"], ""

    def _choose(self):
        """Ask the model which series it wants next -> (series, question, why) | None."""
        left = min(self.turns_left, len(self._unseen()))
        prompt = airead.choose_question(left)
        for attempt in (1, 2):
            self._progress("choose")
            text, why = self.ask(prompt, airead.CHOOSE_PURPOSE)
            if text is None:
                self._note(f"The AI was asked which series to look at next and did not answer ({why}).")
                return None
            s, question, said, problem = self._pick(text)
            if s is not None:
                return s, question, said
            if not problem:
                self._note("The AI said no further series would change its answer" + (f": {said}" if said else "."))
                return None
            if attempt == 2:
                self._note("The AI did not name a series that could be shown next, so no further series "
                           "was looked at.")
                return None
            prompt = airead.choose_again(problem, left)
        return None

    def _offer_true_pair(self, s: readplan.ThreadSeries, question: str, why: str):
        """The model asked for a post-contrast series that has no like-for-like
        partner in its own plane. When another plane has a true before/after
        pair, say so and let it choose -> (series, question, why, what happened)."""
        if any(t.get("like_for_like") and t["status"] == "answered" for t in self.turns):
            return s, question, why, ""         # this read has already made a like-for-like comparison
        pair = readplan.true_pair_elsewhere(self.plan, s, self._attempted(), self._answered())
        if pair is None:
            return s, question, why, ""
        pre, post = pair
        if pre.number not in self._answered() and self.turns_left < 2:
            return s, question, why, ""         # no room to show both halves of the pair
        label = lambda x: f"{x.number} ({x.name})"  # noqa: E731
        self._progress("choose")
        text, _failed = self.ask(airead.pair_offer(
            label(s), [label(x) for x in readplan.unlike_pre(self.plan, s)], label(pre), label(post),
            [label(x) for x in readplan.post_siblings(self.plan, post)]), airead.CHOOSE_PURPOSE)
        told = (f"The AI first asked for series {label(s)}. BALM told it a before-and-after comparison there "
                f"would not be like-for-like and offered series {label(post)} with series {label(pre)}")
        if text is None:
            return s, question, why, f"{told}; the AI did not answer, so its first choice was kept."
        picked, asked, said, _problem = self._pick(text)
        if picked is None or picked.number == s.number:
            return s, question, why, f"{told}; the AI kept series {s.number}."
        return picked, asked, said, f"{told}; the AI chose series {picked.number} instead."

    def _look_chosen(self, s: readplan.ThreadSeries, question: str, why: str) -> None:
        pairing = ""
        if s.post_contrast and s.stack and readplan.matching_pre(self.plan, s, self._answered()) is None:
            s, question, why, pairing = self._offer_true_pair(s, question, why)
            if self.stopped:
                return
        if s.post_contrast and s.stack and self.turns_left >= 2:
            pre = readplan.matching_pre(self.plan, s, self._answered())
            if pre is not None and pre.number not in self._attempted():
                # The comparison is only fair like-for-like: the matching
                # pre-contrast series goes in first.
                self._look(pre, airead.pre_first_question(s.number), "pairing",
                           f"shown before series {s.number} so that before and after contrast can be compared")
                if self.stopped:
                    return
        self._look(s, question, "ai", why, pairing)

    def _views(self) -> None:
        """A study of stand-alone pictures: every view in ONE turn."""
        plan = self.plan
        views = [(s, n) for s in plan.series for n in range(1, s.total + 1)]
        left_out = len(views) - readplan.MAX_VIEWS
        views = views[:readplan.MAX_VIEWS]
        turn = self._turn(None, "plan")
        turn.update(localisation="every picture", question=airead.VIEWS_QUESTION, views=[])
        self.study.progress(self.number, 0.3, "look:1:1")
        try:
            shown = readplan.render_views(self.user_id, self.ctx.ukey, self.ctx.blobs, views,
                                          readplan.REQUEST_PICTURE_BYTES)
        except Exception as e:  # noqa: BLE001
            print(f"balm.imaging read: pictures unreadable ({type(e).__name__})", file=sys.stderr)
            turn["reason"] = WHY["pictures"]
            return
        turn["size"] = shown.side
        turn["views"] = [{"series": s.series_id, "series_number": s.number, "name": s.name,
                          "pictures": shown.numbers(s.number), "pictures_total": s.total,
                          "directions": s.orientation.get("text") or ""}
                         for s in plan.series if shown.numbers(s.number)]
        turn["pictures"] = [n for v in turn["views"] for n in v["pictures"]]
        if left_out > 0 and self.number == 1:
            self.study.notes.append(f"{left_out} picture{'' if left_out == 1 else 's'} beyond the first "
                                    f"{readplan.MAX_VIEWS} were not shown to the AI.")
        directions = "; ".join(f"series {v['series_number']}: {v['directions']}" for v in turn["views"]
                               if v["directions"])
        head = f"All {len(shown.pictures)} pictures shown for this examination follow."
        if directions:
            head += f" Directions, from the scan files: {directions}."
        self.thread.show(shown.pictures, lead=head)
        text, failed = self.ask(airead.VIEWS_QUESTION, airead.LOOK_PURPOSE)
        if text is None:
            turn["reason"] = failed
            return
        turn.update(status="answered", answer=text[:airead.MAX_ANSWER_CHARS])
        for s in plan.series:
            if shown.numbers(s.number):
                self.shown[s.number] = {"series": s.series_id, "name": s.name, "refs": shown.refs(s.number)}

    def look(self) -> None:
        """The picture turns of this read."""
        first = readplan.first_series(self.plan)
        if first is None:
            self._views()
            return
        # Open with the pre-contrast anatomical series; when it cannot be shown,
        # with the next volume in the study's order.
        for s in [first] + [x for x in self.plan.stacks if x is not first]:
            if self.turns_left <= 0 or self.stopped or self._look(s, None, "plan"):
                break
        while self.shown and self.turns_left > 0 and not self.stopped and self._unseen():
            chosen = self._choose()
            if chosen is None:
                break
            self._look_chosen(*chosen)

    # ------------------------------------------------------------------ BALM measures (ERRATA E19, measuring layer)
    def measure(self) -> None:
        """The model marks the area, BALM measures it, the model looks at the
        subtraction. Runs after the picture turns and before the verdict, and
        only when a true before-and-after pair lines up. The model is asked for
        a box TWICE, each time without seeing its other answer; BALM measures
        only where both boxes mark the same region."""
        pair, out = self.study.measuring.pair, self.measured
        if pair is None or not self.shown or self.stopped:
            return
        post = self.plan.by_number(pair.post.number)
        if post is None:
            return
        out["status"] = "not_measured"
        if post.number not in self.shown:
            # The conversation must hold the pictures the area is marked on.
            self._look(post, airead.MEASURE_LOOK_QUESTION, "measure",
                       "shown so that BALM can measure the area on it")
            if post.number not in self.shown:
                out["why"] = f"series {post.number} could not be shown to the AI to mark the area on"
                return
        numbers = sorted(self.shown[post.number]["refs"])
        prompt, marks, first = airead.mark_question(post.number), [], None
        self.thread.drop()
        for _ask in (1, 2):
            self.study.progress(self.number, 0.86, "measure")
            text, _why = self._call(self.thread, prompt, airead.MARK_PURPOSE)
            if text is None:
                break
            first = text if first is None else first
            marks.append(airead.parse_mark(text, numbers))
        if first is not None:
            self.thread.keep(prompt, first)          # the conversation keeps its first mark
        out["marks"] = [{"status": m["status"], "picture": m["picture"], "box": m["box"]} for m in marks]
        if len(marks) < 2:
            out["why"] = "the AI did not answer when asked to mark the area"
        elif any(m["status"] == "none" for m in marks):
            out["why"] = f"the AI could not find the area on series {post.number}, the series BALM can measure"
        elif any(m["status"] != "ok" for m in marks):
            out["why"] = "the AI's mark could not be read as a box on one of the pictures it was shown"
        else:
            out["region"] = measure.same_region(marks)
            if not out["region"]["stable"]:
                out["why"] = out["region"]["why"]
        if out["why"]:
            return
        try:
            got = measure.measure(pair, out["region"]["picture"], out["region"]["box"])
        except Exception as e:  # noqa: BLE001 — a measurement that cannot be made is not made
            print(f"balm.imaging read: measurement stopped ({type(e).__name__})", file=sys.stderr)
            out["why"] = "BALM could not open the pictures to measure the area"
            return
        out["measurement"] = got
        out.update(status="measured" if got["status"] == "measured" else "not_measured", why=got["why"])
        if got.get("centre"):
            self._show_subtraction(pair, got)

    def _show_subtraction(self, pair: measure.Pair, got: dict) -> None:
        """One more turn: the subtraction pictures around the measured slice,
        labelled as made by BALM, with the numbers as a measurement the model
        may disagree with."""
        n = int(got["picture_before"])
        shift = tuple(got["local"]["shift"]) if got.get("local") else None
        pictures, shown = [], []
        for k in range(n - 2, n + 3):
            both = pair.scaled(k, shift=shift) if pair.partner(k) is not None else None
            if both is None:
                continue
            jpg = readplan._jpeg(measure.subtraction_8bit(both["after"] - both["before"]),
                                 readplan.LOOK_SHORT_SIDE, True)
            pictures.append((airead.subtraction_caption(pair.post.number, pair.partner(k), pair.pre.number, k), jpg))
            shown.append({"before": k, "after": pair.partner(k)})
        size = sum(len(jpg) for _caption, jpg in pictures)
        if not pictures or self.thread.picture_bytes + size > readplan.REQUEST_PICTURE_BYTES:
            return
        self.study.progress(self.number, 0.9, "measure")
        self.thread.show(pictures, lead=airead.subtraction_lead(len(pictures), pair.post.number, pair.pre.number))
        text, why = self.ask(airead.subtraction_question(got, pair.post.number), airead.SUBTRACTION_PURPOSE)
        self.measured["subtraction"] = {"pictures": shown, "status": "answered" if text is not None else "failed",
                                        "reason": why, "answer": (text or "")[:airead.MAX_ANSWER_CHARS]}

    # ------------------------------------------------------------------ this read's verdict
    def give_verdict(self) -> dict:
        """This read's verdict from the pictures alone (airead.parse_verdict), or
        {status: "failed", reason}. Not yet the draft's: the reads are combined."""
        if not self.shown:
            return {"status": "failed", "reason": "no pictures could be shown to the AI"}
        self.study.progress(self.number, 0.92, "verdict")
        prompt, reason = airead.verdict_question(self.study.side_words, self.study.marker), ""
        for attempt in (1, 2):
            text, why = self.ask(prompt, airead.VERDICT_PURPOSE)
            if text is None:
                reason = why
                if attempt == 2 or self.stopped:
                    break
                continue                          # one more try: the verdict is what the read is for
            verdict = airead.parse_verdict(text, self.shown)
            if verdict["status"] == "ok":
                return verdict
            reason = WHY["parse"]
            prompt = airead.JSON_AGAIN
        return {"status": "failed", "reason": reason}


def _record(study: _Study, verdict: dict, chosen: _Read | None) -> tuple[context.History, dict]:
    """The reconciliation with the record -> (history, section). Runs once,
    only after the agreed verdict is frozen, and never touches it. It continues
    the conversation of the read whose words the verdict carries, so the model
    still has those pictures in front of it."""
    section = {"status": "not_run", "reason": "", "fits": [], "conflicts": [], "how_soon": "",
               "why_that_soon": "", "location_check": None}
    if not consent_mod.is_allowed(study.user_id, context.CONSENT_SCOPE):
        history = context.History(False, "consent_withdrawn" if study.record_allowed_at_start else "consent")
    elif verdict.get("status") != "ok" or chosen is None:
        history = context.History(False, "no_verdict")
    else:
        study.ctx.progress(88, "record")
        history = context.gather(study.user_id, study.ctx.ukey, study.ctx.blobs, study.detail, allowed=True)
    if not history.attached:
        section["reason"] = _NO_RECORD.get(history.why_not, "")
        return history, section
    # Worked out in code from the record block and the frozen verdict, whether
    # or not the model's own reconciliation succeeds.
    section["location_check"] = airead.location_check(
        history.text, verdict, sides_from_file=study.sides != "none", laterality=study.laterality)
    prompt = airead.record_question(history.text, airead.agreed_text(verdict), verdict["reads_ok"])
    reply = {"status": "parse_error"}
    for attempt in (1, 2):
        text, why = chosen.ask(prompt, airead.RECORD_PURPOSE)
        if text is None:
            if attempt == 2:
                break                       # its one answer could not be read; asking again got none
            section.update(status="failed", reason=f"The AI did not answer when shown your record: {why}.")
            return history, section
        reply = airead.parse_reconciliation(text)
        if reply["status"] == "ok":
            break
        prompt = airead.RECORD_AGAIN        # asked once more, with the shape restated
    if reply["status"] != "ok":
        section.update(status="failed", reason="The AI was shown your record, but its answer was not in a "
                                               "form BALM could read.")
        return history, section
    section.update(status="ok", fits=reply["fits"], conflicts=reply["conflicts"],
                   how_soon=reply["how_soon"], why_that_soon=reply["why_that_soon"])
    return history, section


def _draft(study: _Study, reads: list[_Read], verdict: dict, history: context.History, section: dict) -> dict:
    plan = study.plan
    turns = [t for r in reads for t in r.turns]
    series_out = []
    for s in plan.series:
        mine = [t for t in turns if t["series_number"] == s.number or any(
            v["series_number"] == s.number for v in t.get("views") or [])]
        seen = {n for r in reads for n in (r.shown.get(s.number) or {}).get("refs") or {}}
        status = "looked" if seen else "failed" if mine else "not_looked"
        series_out.append({
            "series": s.series_id, "number": s.number, "name": s.name, "modality": s.modality,
            "plane": s.plane, "pictures_total": s.total, "pictures_read": len(seen), "status": status,
            "reason": next((t["reason"] for t in mine if t["reason"]), "") if status == "failed" else "",
            "after_contrast": bool(s.post_contrast), "kind": s.facts.get("kind") or ""})
    for skipped in plan.skipped:
        series_out.append({**skipped, "status": "skipped", "pictures_read": 0})
    looked = [s for s in series_out if s["status"] == "looked"]
    ok = verdict.get("status") == "ok"
    cost = {**study.cost, "seconds": round(study.cost["seconds"], 1), "reads": len(reads),
            "picture_turns": len(turns),
            "pictures_sent": sum(len(t["pictures"]) for t in turns if t["status"] == "answered")}
    note = _NO_RECORD.get(history.why_not, "") if not history.attached else (
        "After the verdict from the pictures alone was stored, the AI was shown your own record and "
        "asked what fits, what conflicts and how soon you should be seen.")
    return {
        "version": DRAFT_VERSION,
        "method": airead.THREAD_METHOD,
        "study_uid": study.detail["study_uid"],
        "label": "aiDraft",
        "note": airead.DRAFT_NOTE,
        "status": "ok" if ok else "empty",
        "pictures_only": verdict,
        "findings": airead.draft_findings(verdict) if ok else [],
        "orientation": {"from_file": study.sides, "laterality": study.laterality,
                        "note": _SIDE_NOTES[study.sides]},
        "history": {**history.as_dict(), "note": note},
        "reconciliation": section,
        "reads": [{"read": r.number, "status": r.verdict.get("status"), "reason": r.verdict.get("reason") or "",
                   "fixed": dict(r.verdict.get("fixed") or {}), "most_likely": r.verdict.get("most_likely") or "",
                   "picture_turns": len(r.turns), "calls": r.calls,
                   "series": sorted(r.shown)} for r in reads],
        "turns": turns,
        "notes": study.notes,
        "series": series_out,
        "coverage": {
            "series_total": plan.series_total, "series_read": len(looked),
            "pictures_total": plan.pictures_total,
            "pictures_read": sum(s["pictures_read"] for s in looked),
            "reads": study.reads, "turn_cap": readplan.MAX_PICTURE_TURNS, "window_cap": readplan.WINDOW_CAP,
        },
        "cost": cost,
    }


def _measured(study: _Study, reads: list[_Read], agreed: dict) -> dict:
    """The draft's "Measured by BALM, not the AI" section: what each series
    is, what was paired and how well it lined up, each read's region and
    numbers, the rule's answer, and the caveats, in plain words."""
    m = study.measuring
    pair = m.pair
    made = [r.measured for r in reads]
    numbers = next((x["measurement"] for x in made if x.get("measurement") and x["measurement"].get("centre")
                    and (agreed["status"] != "measured" or x["measurement"].get("answer") == agreed["answer"])),
                   None)
    if pair is None:
        status, why = "not_run", m.why
        lines = [f"BALM measured nothing: {m.why}."]
    else:
        status = "measured" if agreed["status"] == "measured" else "no_answer"
        why = agreed["why"]
        lines = measure.pair_lines(pair.facts())
        lines.append(f"The pictures after contrast were taken {pair.timing_words()}.")
        for x in made:
            who = f"Read {x['read']}: " if len(made) > 1 else ""
            got = x.get("measurement")
            if x["status"] == "not_run":
                continue
            if got and got.get("centre"):
                region = x.get("region") or {}
                lines.append(f"{who}the AI marked the area twice on picture {got['picture_after']} of series "
                             f"{pair.post.number}; the two boxes overlapped {region.get('overlap', 0):.2f} "
                             f"(1.00 is the same box). BALM measured the average box, "
                             f"{got['size'][0]} by {got['size'][1]} pixels.")
                lines += measure.number_lines(got)
                lines.append(f"{who}by the rule: " + (got["answer"] if got["answer"]
                                                    else f"no answer, because {got['why']}") + ".")
            else:
                lines.append(f"{who}nothing was measured: {x['why'] or 'the area was not marked'}.")
        if status == "measured":
            lines.append(f"Measured answer: {agreed['answer']}"
                         + (f" (the same in all {agreed['agreeing']} regions measured)."
                            if agreed["agreeing"] > 1 else "."))
        else:
            lines.append(f"No measured answer: {why}. Enhancement above is therefore what the reads said.")
    section = {
        "status": status, "method": measure.METHOD, "answer": agreed["answer"] if status == "measured" else "",
        "why": why, "types": m.types(), "pairs": m.pairs, "pair": pair.facts() if pair is not None else None,
        "reads": made, "numbers": numbers, "lines": lines, "rule": measure.RULE_LINE,
        "caveats": list(measure.CAVEATS) if pair is not None else [],
        "subtraction": {"series": "", "pictures": len(pair.numbers()) if pair is not None else 0,
                        "before": pair.pre.number if pair is not None else 0,
                        "after": pair.post.number if pair is not None else 0},
    }
    return section


def run(ctx, detail: dict) -> ReadResult:
    """Run the threaded read of one study (store.study_detail) for the job's
    person: the independent reads one after another, the agreed verdict frozen,
    then the record. Raises ValueError("no pictures to read"),
    consent.ConsentRequired when AI processing is switched off mid-read, or the
    AI's own error when it answered for no picture turn at all; otherwise
    returns the draft to store."""
    study = _Study(ctx, detail)
    if not study.plan.series:
        raise ValueError("no pictures to read")
    reads: list[_Read] = []
    for number in range(1, study.reads + 1):
        read = _Read(study, number)
        reads.append(read)
        read.look()
        if not read.shown and read.last_error is not None:
            if not any(r.shown for r in reads):
                raise read.last_error       # the AI answered for nothing: fail visibly, save nothing
            # An earlier read was answered and this one was not: the AI has
            # stopped answering, so no further read is started.
            code = getattr(read.last_error, "code", "") or "ai_unavailable"
            read.verdict = {"status": "failed", "reason": WHY.get(code, WHY["ai_unavailable"])}
            break
        read.measure()                      # the model marks, BALM measures; before the verdict
        read.verdict = read.give_verdict()
    verdicts = [r.verdict for r in reads]
    verdicts += [{"status": "failed", "reason": "not started, because the AI had stopped answering"}
                 ] * (study.reads - len(reads))
    measured = measure.agree([r.measured.get("measurement")
                              or {"status": "not_measurable", "why": r.measured.get("why") or ""} for r in reads])
    verdict = airead.agree(verdicts, measured)        # in code; no model is asked
    chosen = None
    if verdict["status"] == "ok":
        chosen = reads[verdict["chosen_read"] - 1]
        if study.sides == "none":
            # Words the files cannot support, noted at freeze time.
            verdict["direction_words"] = airead.direction_words(verdict, study.laterality)
        verdict = airead.freeze(verdict)    # frozen here, before anything about the person is read
    for r in reads:
        if r is not chosen:
            r.thread = None                 # their pictures are no longer needed
    sealed = copy.deepcopy(verdict)
    history, section = _record(study, verdict, chosen)
    if verdict != sealed or (sealed.get("status") == "ok" and not airead.frozen_intact(sealed)):
        raise RuntimeError("the pictures-only verdict changed after it was frozen")
    draft = _draft(study, reads, sealed, history, section)
    draft["measured"] = _measured(study, reads, measured)
    derived = None
    try:
        derived = study.measuring.derived()
    except Exception as e:  # noqa: BLE001 — the viewer's extra series is never worth a failed read
        print(f"balm.imaging read: subtraction series not made ({type(e).__name__})", file=sys.stderr)
    return ReadResult(draft, study.models, derived)
