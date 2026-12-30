"""ERRATA E19, the measuring layer — "Measured by BALM, not the AI".

What each series is (file, description, pixels), true before-and-after pairs,
alignment, subtraction, the region the model marks and the rule that turns the
numbers into "none", "thin rim only" or "solid or centre" — or into nothing
when any step is unsound.

Everything here is a phantom made in this file: a limb in cross-section with
fat under the skin, muscle, two bones, one lesion that takes up contrast along
a thin rim and one that takes it up throughout. No real pictures."""
from __future__ import annotations

import json

import numpy as np
import pytest
from pydicom.uid import generate_uid

import imaging_synthetic as synth
from balm.lanes.imaging.engine import airead, measure, orient, readplan, seqfacts, store, threaded
from imaging_conftest import upload_files, wait_job

SIDE, SLICES = 128, 12
MUSCLE, FAT = 400.0, 840.0
RIM_AT, SOLID_AT = (44, 60), (84, 66)        # (x, y) of the two lesions
RIM_R, SOLID_R = 11, 10


def phantom(z: int, *, kind: str = "in-phase", after: bool = False, shift=(0, 0), seed: int = 0) -> np.ndarray:
    """One slice. `kind`: "in-phase" (fat bright), "opposed-phase" (fat bright,
    every fat/water border one pixel black) or "water" (fat dark). `after`:
    contrast given - muscle gains a tenth, the rim lesion's wall and the whole
    of the solid lesion gain 0.8 of muscle. `shift`: (rows, columns) the body moved."""
    rng = np.random.default_rng(1000 * seed + z)
    yy, xx = np.mgrid[0:SIDE, 0:SIDE]
    yy, xx = yy - shift[0], xx - shift[1]
    cx, cy = 64 + 1.5 * np.sin(z / 2.0), 64 + 0.8 * z            # the limb is not the same on any two slices
    body = np.sqrt(((xx - cx) / (46 + z)) ** 2 + ((yy - cy) / 40.0) ** 2)
    fat = (body <= 1.0) & (body > 0.86)
    img = np.zeros((SIDE, SIDE))
    img[body <= 1.0] = MUSCLE * (1.1 if after else 1.0)
    bones = np.zeros((SIDE, SIDE), dtype=bool)
    for bx, by, br in ((64 + 3 * z % 9, 40, 9), (70, 86 - z, 8)):
        d = np.sqrt((xx - bx) ** 2 + (yy - by) ** 2)
        img[d <= br + 1.5] = 40.0                                 # cortex
        bones |= d <= br
    fat |= bones
    rim_d = np.sqrt((xx - RIM_AT[0]) ** 2 + (yy - RIM_AT[1]) ** 2)
    solid_d = np.sqrt((xx - SOLID_AT[0]) ** 2 + (yy - SOLID_AT[1]) ** 2)
    img[rim_d <= RIM_R] = 0.7 * MUSCLE
    img[solid_d <= SOLID_R] = 1.0 * MUSCLE
    if after:
        img[(rim_d <= RIM_R) & (rim_d > RIM_R - 2.5)] = 1.5 * MUSCLE
        img[solid_d <= SOLID_R] = 1.8 * MUSCLE
    if kind == "water":
        img[fat] = 0.2 * MUSCLE
    else:
        img[fat] = FAT * (0.75 if kind == "opposed-phase" else 1.0)
    if kind == "opposed-phase":
        f = fat.astype(int)
        edge = np.zeros_like(fat)
        edge[:, 1:] |= f[:, 1:] != f[:, :-1]
        edge[1:, :] |= f[1:, :] != f[:-1, :]
        img[edge & (body <= 1.0)] = 30.0
    img += rng.normal(0.0, 9.0, img.shape)
    return np.clip(img + 12.0, 0, 4095)


def volume(count=SLICES, first=0, **kw) -> list[np.ndarray]:
    return [phantom(first + i, **kw) for i in range(count)]


def series(pictures, number=1, name="SAG T1", kind="in-phase", geometry=None) -> measure.Series:
    return measure.Series(number=number, name=name, total=len(pictures), load=lambda n: pictures[n - 1],
                          kind=kind, geometry=geometry)


def box(at, radius, side=SIDE, margin=2.0):
    """A box round a lesion, in thousandths of the picture, as the model gives it."""
    return [1000.0 * (at[0] - radius - margin) / side, 1000.0 * (at[1] - radius - margin) / side,
            1000.0 * (at[0] + radius + margin) / side, 1000.0 * (at[1] + radius + margin) / side]


@pytest.fixture(scope="module")
def pair() -> measure.Pair:
    """Before: 12 slices. After: 11 slices starting one slice later, the body
    moved 2 rows down and 3 columns left, early after the injection."""
    pre = series(volume(), 1, "SAG T1 DIXON IN")
    post = series(volume(SLICES - 1, first=1, after=True, shift=(2, -3), seed=1), 2, "SAG T1 DIXON POST")
    p = measure.pair_up(pre, post)
    p.minutes, p.order = 2.0, 1
    return p


# ------------------------------------------------------------------ what a series is
def test_the_pixels_tell_bright_fat_from_dark_fat_and_see_the_opposed_phase_outline():
    plain = seqfacts.from_pixels(volume(6, first=3))
    assert (plain["fat"], plain["etched"]) == ("bright", False) and plain["under_skin"] >= 1.8
    assert plain["fat_confidence"] == "high"
    opposed = seqfacts.from_pixels(volume(6, first=3, kind="opposed-phase"))
    assert opposed["etched"] is True and opposed["dark_lines"] >= seqfacts.ETCHED_SHARE
    water = seqfacts.from_pixels(volume(6, first=3, kind="water"))
    assert (water["fat"], water["etched"]) == ("dark", False) and water["under_skin"] <= 1.0


def test_pixels_that_cannot_be_judged_are_not_determined_rather_than_guessed():
    small = seqfacts.from_pixels([np.full((24, 24), 300.0)])
    assert small["status"] == "not_determined" and small["fat"] == "" and small["etched"] is None
    assert "too small" in small["why"]
    flat = seqfacts.from_pixels([np.full((96, 96), 300.0)])
    assert flat["status"] == "not_determined" and "flat" in flat["why"]
    noise = seqfacts.from_pixels([np.random.default_rng(3).uniform(0, 1000, (96, 96))])
    assert noise["fat"] == "" and noise["status"] == "not_determined"


def test_the_file_says_what_the_series_is_before_anything_else_is_asked():
    h = {"sequence": {"scanning": ["GR"], "image_type": ["DERIVED", "PRIMARY", "DIXON", "IN_PHASE"], "te": 2.4,
                      "tr": 6.1}, "contrast": True, "contrast_start": 36000.0, "acquired": 36000.0 + 150}
    got = seqfacts.from_header(h)
    assert got == {"weighting": "T1", "family": "Dixon", "image_type": "in-phase", "fat": "bright",
                   "contrast": True, "contrast_minutes": 2.5}
    stir = seqfacts.from_header({"sequence": {"scanning": ["SE", "IR"], "ti": 160.0, "te": 40.0, "tr": 4000.0}})
    assert stir["weighting"] == "STIR" and stir["fat"] == "dark"
    assert seqfacts.from_header({"sequence": {"image_type": ["ORIGINAL", "PRIMARY", "W", "W"]}})["image_type"] == "water"
    # a single letter means nothing where the file does not mark a Dixon series
    assert "image_type" not in seqfacts.from_header({"sequence": {"image_type": ["ORIGINAL", "PRIMARY", "M", "F"]}})
    assert seqfacts.from_header({}) == {} and seqfacts.from_header(None) == {}


def test_the_header_reader_carries_sequence_timing_and_slice_positions():
    uid = generate_uid(prefix="2.25.7000.")
    files = dicom_series(uid, volume(4), number=1, desc="SAG T1", orientation=[0, 1, 0, 0, 0, -1], tags={
        "ScanningSequence": "GR", "ImageType": ["ORIGINAL", "PRIMARY", "DIXON", "WATER"], "EchoTime": 2.4,
        "RepetitionTime": 6.0, "ContrastBolusAgent": "Gd", "ContrastBolusStartTime": "101500",
        "AcquisitionTime": "101730"})
    first, last = orient.header(files[0][1]), orient.header(files[-1][1])
    assert first["sequence"]["image_type"][-1] == "WATER" and first["acquired"] - first["contrast_start"] == 150
    got = orient.series_orientation(first, last, len(files))
    assert got["file"] == {"weighting": "T1", "family": "Dixon", "image_type": "water", "fat": "dark",
                           "contrast": True, "contrast_minutes": 2.5}
    assert got["geometry"]["step"] == pytest.approx(3.0) and got["geometry"]["spacing"] == [0.7, 0.7]
    assert orient.series_orientation(first, last, 0)["geometry"] is None
    assert orient.series_orientation({})["file"] == {} and orient.header(b"junk") == {}


def test_file_outranks_description_which_outranks_pixels_and_a_contradiction_is_withdrawn():
    px_in = seqfacts.from_pixels(volume(6, first=3))
    px_opp = seqfacts.from_pixels(volume(6, first=3, kind="opposed-phase"))
    silent = {"weighting": "T1", "family": "Dixon", "image_type": ""}
    filled = seqfacts.combine({}, silent, px_in)
    assert (filled["image_type"], filled["image_type_from"], filled["kind"]) == ("in-phase", "pixels", "in-phase")
    assert filled["kind_from"] == "pixels"
    assert filled["image_type_confidence"] == "medium"
    stated = seqfacts.combine({}, {**silent, "image_type": "in-phase"}, px_in)
    assert (stated["image_type_from"], stated["image_type_confidence"], stated["kind"]) == (
        "description", "high", "in-phase")
    from_file = seqfacts.combine({"image_type": "water", "family": "Dixon", "weighting": "T1"},
                                 {**silent, "image_type": "in-phase"}, None)
    assert (from_file["image_type"], from_file["image_type_from"]) == ("water", "file")
    clash = seqfacts.combine({}, {**silent, "image_type": "in-phase"}, px_opp)
    assert clash["kind"] == "" and "opposed-phase" in clash["conflicts"][0]
    assert "not relied on" in seqfacts.sentence(clash)
    # no words about fat and no pixels: not determined, never "plain" by default
    assert seqfacts.combine({}, {"weighting": "T1", "family": "", "image_type": ""}, None)["kind"] == ""
    assert seqfacts.combine({}, {"weighting": "T2", "family": "Dixon", "image_type": "water"}, None)["kind"] == ""
    assert readplan.described("SAG T1") == {"weighting": "T1", "family": "", "image_type": ""}


# ------------------------------------------------------------------ alignment
def test_a_true_pair_is_lined_up_by_slice_offset_and_in_plane_shift(pair):
    al = pair.alignment
    assert pair.sound and (al["status"], al["by"], al["offset"], al["shift"]) == ("ok", "pictures", -1, [-2, 3])
    assert al["correlation"] >= measure.MIN_CORRELATION and pair.reference == "fat"
    assert pair.partner(5) == 4 and pair.pre_number(4) == 5 and pair.partner(1) is None
    assert pair.muscle_gain() == pytest.approx(0.10, abs=0.03)
    delta, muscle = pair.subtraction(6), pair.scaled(6)["muscle"]
    assert int(muscle.sum()) > 500 and abs(float(np.median(delta[muscle])) - 0.10) < 0.04   # muscle gains a tenth
    words = " ".join(measure.pair_lines(pair.facts()))
    assert "picture N before contrast against picture N-1 after" in words and "against fat" in words


def test_slice_positions_from_the_files_are_used_when_both_give_them():
    row, col, normal = [0, 1, 0], [0, 0, -1], [1.0, 0, 0]
    g = lambda first: {"row": row, "col": col, "normal": normal, "first": first, "step": 3.0,  # noqa: E731
                       "spacing": [0.7, 0.7]}
    pre = series(volume(), geometry=g([0.0, 0.0, 0.0]))
    post = series(volume(SLICES - 1, first=1, after=True, seed=1), 2, geometry=g([3.0, 0.0, 0.0]))
    p = measure.pair_up(pre, post)
    assert p.sound and (p.alignment["by"], p.alignment["offset"], p.alignment["tried"].keys()) == (
        "file", -1, {"-1": 0}.keys())
    halfway = measure.pair_up(pre, series(volume(SLICES - 1, first=1, after=True, seed=1), 2,
                                          geometry=g([1.5, 0.0, 0.0])))
    assert not halfway.sound and "different positions" in halfway.why
    coarse = measure.pair_up(pre, series(volume(SLICES - 1, first=1, after=True, seed=1), 2,
                                         geometry={**g([3.0, 0, 0]), "spacing": [0.9, 0.9]}))
    assert not coarse.sound and "pixel sizes" in coarse.why


def test_pairs_that_are_not_the_same_kind_or_do_not_line_up_are_rejected():
    pre = series(volume())
    other_type = measure.pair_up(pre, series(volume(SLICES - 1, first=1, kind="opposed-phase", after=True, seed=1), 2))
    assert not other_type.sound and "not alike enough" in other_type.why
    far = measure.pair_up(pre, series(volume(SLICES, after=True, shift=(0, 14), seed=1), 2))
    assert not far.sound
    fewer = measure.pair_up(pre, series(volume(5, first=4, after=True, seed=1), 2))
    assert not fewer.sound and "different numbers of slices" in fewer.why
    sized = measure.pair_up(pre, series([np.zeros((96, 96))] * SLICES, 2))
    assert not sized.sound and "not the same size" in sized.why
    tiny = measure.pair_up(series([np.zeros((24, 24))] * 6), series([np.zeros((24, 24))] * 6, 2))
    assert not tiny.sound and "too small" in tiny.why
    assert measure.measure(far, 5, box(RIM_AT, RIM_R)) == {
        "status": "not_measurable", "why": far.why, "answer": "", "method": measure.METHOD}


def test_two_images_of_one_scan_are_recognised_as_siblings():
    a, b = series(volume()), series(volume(kind="opposed-phase"), 2)
    assert measure.siblings(a, b) is True
    assert measure.siblings(a, series(volume(shift=(0, 2)), 3)) is False
    assert measure.siblings(a, series(volume(SLICES - 1), 4)) is False


# ------------------------------------------------------------------ the measurement and the rule
def test_a_rim_is_measured_as_thin_rim_only_and_a_solid_lesion_as_solid(pair):
    rim = measure.measure(pair, 5, box(RIM_AT, RIM_R))
    assert (rim["status"], rim["answer"]) == ("measured", "thin rim only"), rim
    # the centre gained nothing: less than muscle did, so its gain beyond muscle's is a little below zero
    assert -0.2 <= rim["centre"]["gain"] <= measure.NO_UPTAKE_MAX and rim["centre"]["before"] == pytest.approx(0.7, abs=0.06)
    assert rim["centre"]["after"] == pytest.approx(rim["centre"]["before"], abs=0.05)
    assert rim["edge"]["gain"] >= measure.UPTAKE_MIN and rim["edge"]["directions_up"] >= measure.SECTORS_NEEDED
    assert rim["edge"]["loss"] < 0.1 and rim["local"]["ok"] and rim["picture_before"] == 6
    assert [n["answer"] for n in rim["neighbours"]] == ["thin rim only", "thin rim only"]
    solid = measure.measure(pair, 5, box(SOLID_AT, SOLID_R))
    assert (solid["status"], solid["answer"]) == ("measured", "solid or centre"), solid
    assert solid["centre"]["gain"] == pytest.approx(0.7, abs=0.1)        # 0.8 less the tenth muscle gained
    muscle = measure.measure(pair, 5, box((58, 100), 9))
    assert (muscle["status"], muscle["answer"]) == ("measured", "none"), muscle
    lines = " ".join(measure.number_lines(rim))
    assert "Centre of the area: 0.7" in lines and "Reference muscle: 1.00 before" in lines


def test_a_gain_in_the_centre_is_not_called_solid_when_the_pictures_are_late_or_untimed(pair):
    before = (pair.minutes, pair.order)
    try:
        for minutes, order, words in ((None, 1, "a time after the injection that the files do not record"),
                                      (12.0, 1, "about 12 minutes after the injection"),
                                      (None, 3, "series number 3 of those taken after contrast")):
            pair.minutes, pair.order = minutes, order
            got = measure.measure(pair, 5, box(SOLID_AT, SOLID_R))
            assert (got["status"], got["answer"]) == ("not_measurable", ""), got
            assert words in got["why"] and "seeps into fluid" in got["why"]
            assert got["centre"]["gain"] >= measure.UPTAKE_MIN          # the numbers are kept
            # a rim does not depend on when the pictures were taken
            assert measure.measure(pair, 5, box(RIM_AT, RIM_R))["answer"] == "thin rim only"
    finally:
        pair.minutes, pair.order = before
    assert pair.early is True


def test_nothing_is_measured_for_a_region_that_is_too_small_too_large_or_off_the_picture(pair):
    small = measure.measure(pair, 5, [300, 300, 340, 340])
    assert small["status"] == "not_measurable" and "too small to measure" in small["why"]
    large = measure.measure(pair, 5, [100, 100, 900, 900])
    assert large["status"] == "not_measurable" and "too much of the picture" in large["why"]
    for bad in ([10, 10, 5, 50], [0, 0, 1200, 500], ["a", 1, 2, 3], None):
        got = measure.measure(pair, 5, bad)
        assert got["status"] == "not_measurable" and "not given as a box" in got["why"]
    gone = measure.measure(pair, 12, box(RIM_AT, RIM_R))
    assert gone["status"] == "not_measurable" and "no partner" in gone["why"]


def test_a_pair_that_is_out_of_line_at_the_area_is_not_measured(pair):
    """The whole series lines up; at the marked area it does not."""
    pre = volume()
    post = volume(SLICES - 1, first=1, after=True, seed=1)
    moved = [p.copy() for p in post]
    for p in moved:
        p[40:82, 22:66] = np.roll(p[40:82, 22:66], 6, axis=1)        # the rim lesion's neighbourhood slid 6 px
    slid = measure.pair_up(series(pre), series(moved, 2))
    slid.minutes = 2.0
    assert slid.sound
    got = measure.measure(slid, 5, box(RIM_AT, RIM_R))
    assert got["status"] == "not_measurable" and got["answer"] == "", got
    # and where the surroundings themselves are out of line, that is the reason given
    off = measure.Pair(pair.pre, pair.post, {**pair.alignment, "shift": [pair.alignment["shift"][0] + 9,
                                                                        pair.alignment["shift"][1] - 9]})
    assert off.sound
    got = measure.measure(off, 5, box(RIM_AT, RIM_R))
    assert got["status"] == "not_measurable" and "at the marked area the two series do not line up" in got["why"]
    assert got["local"]["ok"] is False and "centre" not in got


def test_the_rule_states_its_thresholds_and_refuses_what_falls_between():
    d = measure.decide
    assert d(0.5, 0.6, 0.0, 8, 8, 0.5, early=True) == ("solid or centre", "")
    assert d(0.02, 0.6, 0.0, 6, 8, 0.05) == ("thin rim only", "")
    assert d(0.02, 0.04, 0.0, 0, 8, 0.02) == ("none", "")
    assert d(0.15, 0.6, 0.0, 8, 8, 0.1)[0] == "" and "between" in d(0.15, 0.6, 0.0, 8, 8, 0.1)[1]
    assert "out of line" in d(0.0, 0.5, 0.4, 6, 8, 0.0)[1]            # gained on one side what it lost on the other
    assert "thick or uneven rim" in d(0.0, 0.5, 0.0, 6, 8, 0.4)[1]
    assert "less than a rim all the way round" in d(0.0, 0.5, 0.0, 3, 8, 0.0)[1]
    assert f"{measure.UPTAKE_MIN:.2f}" in measure.RULE_LINE and f"{measure.NO_UPTAKE_MAX:.2f}" in measure.RULE_LINE


def test_two_marks_must_point_at_one_region_and_measurements_must_agree():
    a = {"picture": 5, "box": [300, 400, 400, 520]}
    near = {"picture": 6, "box": [305, 410, 395, 515]}
    same = measure.same_region([a, near])
    assert same["stable"] and same["picture"] == 5 and same["box"] == [302.5, 405.0, 397.5, 517.5]
    apart = measure.same_region([a, {"picture": 5, "box": [300, 520, 400, 640]}])
    assert not apart["stable"] and "did not mark the same region" in apart["why"]
    far = measure.same_region([a, {"picture": 9, "box": a["box"]}])
    assert not far["stable"] and "not next to each other" in far["why"]
    assert not measure.same_region([a])["stable"] and not measure.same_region([])["stable"]
    rim = {"status": "measured", "answer": "thin rim only"}
    assert measure.agree([rim, None, rim]) == {"status": "measured", "answer": "thin rim only", "why": "",
                                               "made": 2, "agreeing": 2, "chosen": 0}
    mixed = measure.agree([rim, {"status": "measured", "answer": "none"}])
    assert mixed["status"] == "not_measurable" and "measured differently" in mixed["why"]
    nothing = measure.agree([None, {"status": "not_measurable", "why": "too small"}])
    assert (nothing["status"], nothing["why"]) == ("not_measurable", "too small")


def test_the_subtraction_pictures_keep_no_gain_black_and_a_loss_recoverable():
    delta = np.array([[-0.5, 0.0, 0.6, 5.0, np.nan]])
    assert measure.subtraction_8bit(delta).tolist() == [[0, 0, 128, 255, 0]]
    assert measure.subtraction_stored(delta).tolist() == [[500, 1000, 1600, 4095, 1000]]


# ------------------------------------------------------------------ the model's mark and the agreed field
def test_the_mark_is_a_box_on_a_picture_that_was_shown_or_it_is_refused():
    ok = airead.parse_mark('```json\n{"picture": 7, "bbox_2d": [120, 300, 260, 480]}\n```', [6, 7, 8])
    assert ok == {"status": "ok", "picture": 7, "box": [120.0, 300.0, 260.0, 480.0], "why": ""}
    assert airead.parse_mark('{"picture": null, "why": "not visible on this series"}', [7])["status"] == "none"
    for bad in ('{"picture": 3, "bbox_2d": [1, 2, 3, 4]}', '{"picture": 7, "bbox_2d": [300, 2, 100, 4]}',
                '{"picture": 7, "bbox_2d": [1, 2, 3]}', '{"picture": 7, "bbox_2d": [1, 2, 3, 2000]}',
                '{"picture": 7, "box_2d": [1, 2, 3, 4]}', "the area is in the middle", '{"picture": [6, 7], "bbox_2d": [1, 2, 3, 4]}'):
        assert airead.parse_mark(bad, [6, 7, 8])["status"] == "parse_error", bad
    q = airead.mark_question(4)
    assert "series 4" in q and "bbox_2d" in q and "1000" in q and "skin marker" in q


def _verdict(enhancement: str) -> dict:
    fixed = {name: "cannot tell" for name, *_rest in airead.FIXED_FIELDS}
    fixed.update(abnormal="yes", enhancement=enhancement)
    return {"status": "ok", "fixed": fixed, "where": f"said {enhancement}", "features_sure": [],
            "most_likely": "", "alternatives": [], "could_not_determine": []}


def test_a_measured_answer_leads_the_enhancement_field_and_the_reads_votes_stay_beside_it():
    reads = [_verdict("solid or centre"), _verdict("solid or centre"), _verdict("thin rim only")]
    voted = airead.agree(reads)
    field = next(f for f in voted["fields"] if f["name"] == "enhancement")
    assert field["value"] == "solid or centre" and "source" not in field and voted["chosen_read"] == 1
    measured = airead.agree(reads, {"status": "measured", "answer": "thin rim only"})
    field = next(f for f in measured["fields"] if f["name"] == "enhancement")
    assert (field["value"], field["source"], field["reads_value"]) == ("thin rim only", "measured", "solid or centre")
    assert field["votes"] == [{"value": "thin rim only", "count": 1}, {"value": "solid or centre", "count": 2}] \
        or field["votes"] == [{"value": "solid or centre", "count": 2}, {"value": "thin rim only", "count": 1}]
    assert field["agreed"] is True and field["count"] == 2             # still what the reads did
    assert "measured by BALM" in field["line"] and "solid or centre: 2 of 3 reads" in field["line"]
    assert measured["chosen_read"] == 3                                # the read whose words match the measurement
    assert airead.frozen_intact(airead.freeze(measured))
    # no measurement, or one without an answer: the field is the reads' vote
    for none in (None, {"status": "not_measurable", "answer": ""}):
        field = next(f for f in airead.agree(reads, none)["fields"] if f["name"] == "enhancement")
        assert field["value"] == "solid or centre" and "source" not in field


# ------------------------------------------------------------------ through the job
def dicom_series(study_uid, pictures, *, number, desc, orientation=None, tags=None, spacing=3.0):
    series_uid = generate_uid(prefix="2.25.7100.")
    out = []
    for i, arr in enumerate(pictures):
        ds = synth._base("MR", study_uid, series_uid, generate_uid(prefix="2.25.7200."), SIDE, SIDE,
                         study_date="20261001", body_part="ANKLE", series_desc=desc,
                         study_desc="MRI ANKLE W WO CONTRAST", patient_id="SYN-E19M", series_number=number,
                         instance_number=i + 1, bits=16, sop_class="1.2.840.10008.5.1.4.1.1.4")
        if orientation:
            normal = np.cross(orientation[:3], orientation[3:])
            ds.ImageOrientationPatient = orientation
            ds.ImagePositionPatient = [float(x) for x in normal * spacing * i]
        for key, value in (tags or {}).items():
            setattr(ds, key, value)
        out.append((f"m{number}-{i}.dcm", synth._encode(ds, np.asarray(arr, dtype=np.uint16))))
    return out


def _upload(ac, groups) -> dict:
    files = [f for g in groups for f in g]
    job, _ = upload_files(ac, files)
    assert job["status"] == "done" and job["result"]["ok"] == len(files), job
    return ac.get(f"/api/imaging/studies/{job['result']['studies'][0]['study_id']}").json()["data"]


def _script(harness, *replies):
    for reply in replies:
        harness.fake_ai.add_script(reply if isinstance(reply, str) else json.dumps(reply))


def _read(ac, study_id) -> dict:
    r = ac.post(f"/api/imaging/studies/{study_id}/ai-read")
    assert r.status_code == 200, r.text
    return wait_job(ac, r.json()["data"]["job_id"], timeout=180)


@pytest.fixture()
def one_read(harness):
    from balm.core import jobs as jobs_mod

    settings = jobs_mod._APP.state.settings
    before = settings.imaging_picture_reads
    object.__setattr__(settings, "imaging_picture_reads", 1)
    yield
    object.__setattr__(settings, "imaging_picture_reads", before)


@pytest.fixture()
def seen(harness, monkeypatch):
    calls: list[dict] = []
    real = harness.fake_ai.vision

    def vision(png, prompt, **kw):
        calls.append({"purpose": kw.get("purpose"), "prompt": prompt,
                      "captions": [it[0] if isinstance(it, tuple) else "" for it in png],
                      "lead": getattr(png, "lead", "")})
        return real(png, prompt, **kw)
    monkeypatch.setattr(harness.fake_ai, "vision", vision)
    return calls


def _purposes(seen) -> list[str]:
    """The read's calls from the pictures alone (the record is brought in after them)."""
    return [c["purpose"] for c in seen if c["purpose"] != "imaging_read_record"]


VERDICT = {"abnormal": "yes", "where": "next to the bone", "features_sure": [
    {"feature": "A round area with a bright edge after contrast.", "series": 2, "pictures": [5]}],
    "most_likely": "a fluid-filled cyst", "alternatives": [], "could_not_determine": [],
    "fixed": {"contents": "fluid-like", "enhancement_after_contrast": "cannot tell", "margins": "well defined"}}
NO_MARKER = {"marker_pictures": [], "where_in_picture": ""}


def _wrapped_study(ac):
    """A before-and-after pair as a JPG export wrapped in DICOM comes: no
    orientation, no sequence tags, and the post-contrast description does not
    say which Dixon image it is. Its opposed-phase sibling is there too."""
    uid = generate_uid(prefix="2.25.7000.")
    return _upload(ac, [
        dicom_series(uid, volume(), number=11, desc="SAG T1 DIXON_in"),
        dicom_series(uid, volume(SLICES - 1, first=1, after=True, shift=(2, -3), seed=1), number=25,
                     desc="SAG T1 DIXON POST"),
        dicom_series(uid, volume(SLICES - 1, first=1, after=True, shift=(2, -3), seed=1, kind="opposed-phase"),
                     number=26, desc="SAG T1 DIXON POST")])


def test_the_job_types_pairs_measures_and_shows_the_subtraction_before_the_verdict(harness, ac, one_read, seen):
    study = _wrapped_study(ac)
    mark = {"picture": 5, "bbox_2d": box(RIM_AT, RIM_R)}
    _script(harness, NO_MARKER, "A round area next to the bone.",
            {"series": 2, "question": "Does it take up contrast?", "why": "to tell fluid from solid"},
            NO_MARKER, "Its edge is bright.", {"series": None, "why": "enough"},
            mark, {"picture": 5, "bbox_2d": [v + 6 for v in mark["bbox_2d"]]},
            "The subtraction shows a bright ring with a dark middle, which fits the measurement.", VERDICT)
    job = _read(ac, study["id"])
    assert job["status"] == "done" and job["result"]["measured"] == "measured", job
    assert _purposes(seen) == [
        "imaging_read_locate", "imaging_read_look", "imaging_read_choose", "imaging_read_locate",
        "imaging_read_look", "imaging_read_choose", "imaging_read_mark", "imaging_read_mark",
        "imaging_read_subtraction", "imaging_read_verdict"]
    first_mark, second_mark, sub = seen[6], seen[7], seen[8]
    assert first_mark["prompt"] == second_mark["prompt"] == airead.mark_question(2) and not first_mark["captions"]
    assert sub["captions"][0] == "Subtraction made by BALM: series 2 picture 3 minus series 1 picture 4"
    assert len(sub["captions"]) == 5 and "made by BALM, not by the scanner" in sub["lead"]
    assert "By that rule the measured answer is: thin rim only" in sub["prompt"] and "You may disagree" in sub["prompt"]
    detail = ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]
    draft = next(d["draft"] for d in detail["ai_drafts"] if d["id"] == job["result"]["draft_id"])
    m = draft["measured"]
    assert (m["status"], m["answer"], m["method"]) == ("measured", "thin rim only", "measure-1")
    assert [(t["number"], t["kind"]) for t in m["types"]] == [(1, "in-phase"), (2, "in-phase"), (3, "opposed-phase")]
    assert "from the description" in m["types"][0]["what"] and "from the pixels, high confidence" in m["types"][1]["what"]
    assert m["types"][1]["sibling"] == 3
    assert (m["pair"]["before"], m["pair"]["after"], m["pair"]["offset"], m["pair"]["shift"]) == (1, 2, -1, [-2, 3])
    assert m["pair"]["sound"] and m["pair"]["early"] is None and m["numbers"]["answer"] == "thin rim only"
    assert m["reads"][0]["region"]["stable"] and m["reads"][0]["subtraction"]["status"] == "answered"
    text = " ".join(m["lines"])
    assert "was paired with series 1" in text and "Measured answer: thin rim only" in text and m["caveats"]
    field = next(f for f in draft["pictures_only"]["fields"] if f["name"] == "enhancement")
    assert (field["value"], field["source"]) == ("thin rim only", "measured")
    assert field["votes"] == [{"value": "cannot tell", "count": 1}]
    assert airead.frozen_intact(draft["pictures_only"])
    # the subtraction is in the viewer as a derived series, and is not counted or read as a scan
    derived = [s for s in detail["series"] if s["derived"]]
    assert len(derived) == 1 and derived[0]["id"] == m["subtraction"]["series"]
    assert derived[0]["desc"].startswith("Derived by BALM: subtraction") and len(derived[0]["instances"]) == 11
    assert (detail["series_count"], detail["frame_count"]) == (3, 34)
    png = ac.get(f"/api/imaging/frame/{derived[0]['instances'][5]['id']}")
    assert png.status_code == 200 and png.headers["X-Rescale-Intercept"] == "-1000.0"
    plan = readplan.thread_plan(detail)
    assert [s.number for s in plan.series] == [1, 2, 3] and plan.series_total == 3
    import io
    import zipfile
    exported = zipfile.ZipFile(io.BytesIO(ac.get(f"/api/imaging/studies/{study['id']}/export").content))
    assert len([n for n in exported.namelist() if n.endswith(".dcm")]) == 34
    # a second read replaces the derived series instead of adding one
    _script(harness, NO_MARKER, "A round area.", {"series": None, "why": "enough"},
            NO_MARKER, "Its edge is bright.", {"picture": None, "why": "I cannot find it on this series"},
            {"picture": None, "why": "I cannot find it"}, VERDICT)
    again = _read(ac, study["id"])
    assert again["status"] == "done" and again["result"]["measured"] == "no_answer", again
    detail = ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]
    assert len([s for s in detail["series"] if s["derived"]]) == 1
    second = next(d["draft"] for d in detail["ai_drafts"] if d["id"] == again["result"]["draft_id"])
    m2 = second["measured"]
    assert m2["answer"] == "" and "could not find the area" in m2["reads"][0]["why"]
    assert m2["reads"][0]["subtraction"] is None                     # nothing measured, nothing shown
    field = next(f for f in second["pictures_only"]["fields"] if f["name"] == "enhancement")
    assert "source" not in field and field["value"] == "cannot tell"


def test_marks_that_disagree_measure_nothing_and_the_field_stays_the_reads_vote(harness, ac, one_read, seen):
    study = _wrapped_study(ac)
    _script(harness, NO_MARKER, "A round area.", {"series": 2, "question": "Contrast?", "why": "to tell"},
            NO_MARKER, "Its edge is bright.", {"series": None, "why": "enough"},
            {"picture": 5, "bbox_2d": box(RIM_AT, RIM_R)}, {"picture": 5, "bbox_2d": box(SOLID_AT, SOLID_R)}, VERDICT)
    job = _read(ac, study["id"])
    assert job["status"] == "done" and job["result"]["measured"] == "no_answer"
    assert _purposes(seen)[-3:] == ["imaging_read_mark", "imaging_read_mark", "imaging_read_verdict"]
    draft = ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]["ai_drafts"][0]["draft"]
    m = draft["measured"]
    assert m["status"] == "no_answer" and "did not mark the same region" in m["why"] and m["numbers"] is None
    assert "No measured answer" in m["lines"][-1] and "what the reads said" in m["lines"][-1]
    assert "source" not in next(f for f in draft["pictures_only"]["fields"] if f["name"] == "enhancement")


def test_a_study_with_nothing_to_pair_makes_no_extra_call_and_says_why(harness, ac, one_read, seen):
    uid = generate_uid(prefix="2.25.7000.")
    study = _upload(ac, [dicom_series(uid, volume(), number=3, desc="SAG T1 DIXON_in"),
                         dicom_series(uid, volume(SLICES - 1, first=1, after=True, kind="opposed-phase", seed=1),
                                      number=9, desc="SAG T1 DIXON POST")])
    _script(harness, NO_MARKER, "A round area.", {"series": None, "why": "enough"}, VERDICT)
    job = _read(ac, study["id"])
    assert job["status"] == "done" and job["result"]["measured"] == "not_run"
    assert _purposes(seen) == ["imaging_read_locate", "imaging_read_look", "imaging_read_choose",
                               "imaging_read_verdict"]
    detail = ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]
    m = detail["ai_drafts"][0]["draft"]["measured"]
    assert m["status"] == "not_run" and m["pair"] is None and m["caveats"] == []
    assert "no series taken before contrast is known to be the same plane and the same kind" in m["why"]
    assert m["lines"] == [f"BALM measured nothing: {m['why']}."]
    assert [t["kind"] for t in m["types"]] == ["in-phase", "opposed-phase"]
    assert not [s for s in detail["series"] if s["derived"]]


def test_the_files_own_facts_pair_series_and_time_the_contrast(harness, ac, one_read):
    """With headers: plane, Dixon image type, slice positions and minutes since
    the injection all come from the file, and a solid lesion is called solid."""
    uid = generate_uid(prefix="2.25.7000.")
    sag = [0, 1, 0, 0, 0, -1]
    tags = {"ScanningSequence": "GR", "EchoTime": 2.4, "RepetitionTime": 6.0}
    study = _upload(ac, [
        dicom_series(uid, volume(), number=4, desc="t1_vibe_dixon_sag", orientation=sag,
                     tags={**tags, "ImageType": ["DERIVED", "PRIMARY", "DIXON", "IN_PHASE"]}),
        dicom_series(uid, volume(SLICES, after=True, seed=1), number=9, desc="t1_vibe_dixon_sag", orientation=sag,
                     tags={**tags, "ImageType": ["DERIVED", "PRIMARY", "DIXON", "IN_PHASE"], "ContrastBolusAgent": "Gd",
                           "ContrastBolusStartTime": "101500", "AcquisitionTime": "101800"})])
    mark = {"picture": 6, "bbox_2d": box(SOLID_AT, SOLID_R)}
    _script(harness, NO_MARKER, "A round area.", {"series": 2, "question": "Contrast?", "why": "to tell"},
            NO_MARKER, "It is bright throughout.", mark, mark, "The whole area is bright on the subtraction.",
            {**VERDICT, "fixed": {**VERDICT["fixed"], "enhancement_after_contrast": "solid or centre"}})
    job = _read(ac, study["id"])
    assert job["status"] == "done" and job["result"]["measured"] == "measured", job
    m = ac.get(f"/api/imaging/studies/{study['id']}").json()["data"]["ai_drafts"][0]["draft"]["measured"]
    assert m["answer"] == "solid or centre" and m["pair"]["by"] == "file" and m["pair"]["offset"] == 0
    assert (m["pair"]["minutes"], m["pair"]["early"]) == (3.0, True)
    assert "from the file" in m["types"][0]["what"] and "by the slice positions in the files" in " ".join(m["lines"])
    assert "about 3 minutes after the injection (from the file)" in " ".join(m["lines"])


def test_like_for_like_uses_established_facts_and_never_a_contradicted_series():
    def ts(number, desc, post, facts):
        return readplan.ThreadSeries(number=number, series_id=f"s{number}", modality="MR", body_part="",
                                     desc=desc, flat=[("i", 0)] * 4, stack=True, plane="sagittal",
                                     post_contrast=post, facts=facts)
    pre = ts(1, "SAG T1 DIXON IN", False, {"kind": "in-phase", "kind_from": "description"})
    post = ts(2, "SAG T1 DIXON POST", True, {"kind": "in-phase", "kind_from": "file"})
    assert readplan.like_for_like(pre, post) is True                  # the description alone left the type unstated
    assert readplan.like_for_like(pre, ts(3, "SAG T1 DIXON POST", True,
                                          {"kind": "opposed-phase", "kind_from": "file"})) is False
    # a type read off the pixels alone is for BALM's measurement, not for what the model is asked to compare
    assert readplan.like_for_like(pre, ts(7, "SAG T1 DIXON POST", True,
                                          {"kind": "in-phase", "kind_from": "pixels"})) is False
    assert readplan.like_for_like(pre, ts(4, "SAG T1 DIXON IN POST", True,
                                          {"kind": "", "conflicts": ["the description says in-phase, but ..."]})) is False
    # without facts the descriptions decide, as before
    assert readplan.like_for_like(ts(5, "SAG T1", False, {}), ts(6, "SAG T1 POST", True, {})) is True
    assert readplan.like_for_like(ts(5, "SAG T1 DIXON IN", False, {}), ts(6, "SAG T1 DIXON POST", True, {})) is False


def test_the_derived_series_is_marked_by_its_uid_and_removed_with_its_files(harness, ac):
    uid = generate_uid(prefix="2.25.7000.")
    study = _upload(ac, [dicom_series(uid, volume(3), number=1, desc="SAG T1")])
    from balm.core import blobs as blobs_mod
    from balm.core import crypto as crypto_mod
    user = ac.user["id"]
    ukey, blobs = crypto_mod.keyring.for_user(user), blobs_mod.BlobStore(harness.settings.data_dir)
    pictures = [np.full((SIDE, SIDE), 1000 + i, dtype=np.uint16) for i in range(4)]
    sid = store.save_derived(user, ukey, blobs, study["id"], "Derived by BALM: subtraction", pictures, (600, 1200),
                             intercept=-1000.0)
    detail = store.study_detail(user, ukey, study["id"])
    assert [s["derived"] for s in detail["series"]] == [False, True] and detail["series"][1]["id"] == sid
    assert (detail["series_count"], detail["frame_count"]) == (1, 3)
    again = store.save_derived(user, ukey, blobs, study["id"], "Derived by BALM: subtraction", pictures[:2],
                               (600, 1200), intercept=-1000.0)
    detail = store.study_detail(user, ukey, study["id"])
    assert [s["id"] for s in detail["series"] if s["derived"]] == [again] and again != sid
    assert store.delete_derived(user, blobs, study["id"]) == 1
    assert [s["derived"] for s in store.study_detail(user, ukey, study["id"])["series"]] == [False]
    with pytest.raises(ValueError):
        store.save_derived(user, ukey, blobs, study["id"], "x", [], (600, 1200))


def test_the_measured_section_reaches_reviewed_swarm_seats_in_words():
    from balm.lanes.swarm.engine import sources
    draft = {"version": 3, "method": "threaded-1", "label": "aiDraft", "status": "ok",
             "pictures_only": airead.agree([_verdict("cannot tell"), _verdict("thin rim only")],
                                           {"status": "measured", "answer": "thin rim only"}),
             "coverage": {"series_read": 2, "series_total": 3}, "reconciliation": {"status": "not_run", "reason": ""},
             "measured": {"status": "measured", "answer": "thin rim only", "lines": [
                 "Series 2 (SAG T1 POST), taken after contrast, was paired with series 1 (SAG T1), taken before.",
                 "Measured answer: thin rim only."], "caveats": list(measure.CAVEATS)}}
    text = sources._render_threaded_draft(draft, "unreviewed AI draft")
    assert "MEASURED BY BALM, NOT THE AI" in text and "Measured answer: thin rim only" in text
    assert "Measured by the software, not judged by the model: Enhancement after contrast: thin rim only" in text
    assert "Limits: This is arithmetic on the pictures, not a reading" in text
    before = {k: v for k, v in draft.items() if k != "measured"}
    assert "MEASURED BY BALM" not in sources._render_threaded_draft(before, "unreviewed AI draft")
