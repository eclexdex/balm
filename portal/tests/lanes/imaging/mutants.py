"""Mutation kit for the imaging lane (CONTRACT §11).

>= 6 mutants on the security-relevant guards; each is applied on a PRIVATE
cp -R copy of the tree (never in place) and must be KILLED by its killer
test(s). Run:  .venv/bin/python tests/lanes/imaging/mutants.py
Exit code 0 iff every mutant is killed.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path("<ROOT>")
VENV_PY = ROOT / ".venv" / "bin" / "python"

# (name, file-under-root, exact old text, replacement text, killer pytest node)
MUTANTS = [
    (
        "ownership-frame-owner-only",
        "balm/lanes/imaging/engine/store.py",
        '''    row = db_mod.get_db().execute(
        "SELECT * FROM imaging_instances WHERE user_id=? AND id=?",
        (user_id, instance_id)).fetchone()''',
        '''    row = db_mod.get_db().execute(
        "SELECT * FROM imaging_instances WHERE id=?",
        (instance_id,)).fetchone()''',
        "tests/lanes/imaging/test_imaging_store.py::test_frame_lookup_is_user_scoped_at_store_level "
        "tests/lanes/imaging/test_imaging_api.py::test_frame_endpoint_is_owner_only",
    ),
    (
        "zip-ratio-cap",
        "balm/lanes/imaging/engine/zipsafe.py",
        "        if total > ratio_free + max_ratio * packed:",
        "        if False and total > ratio_free + max_ratio * packed:",
        "tests/lanes/imaging/test_imaging_zipsafe.py::test_ratio_cap_kills_the_classic_bomb",
    ),
    (
        # the old rule: the ratio of every entry by itself (one blank slice refuses the study)
        "zip-ratio-per-entry-again",
        "balm/lanes/imaging/engine/zipsafe.py",
        "            total += size\n",
        "            total += size\n"
        "            if size > max_ratio * max(info.compress_size, 1):\n"
        "                raise ZipRejected('zip_ratio', 'per entry')\n",
        "tests/lanes/imaging/test_imaging_zipsafe.py::test_a_3000_slice_study_with_blank_slices_is_read",
    ),
    (
        # a rule that looks only at large entries lets many small ones through
        "zip-ratio-large-entries-only",
        "balm/lanes/imaging/engine/zipsafe.py",
        "        if total > ratio_free + max_ratio * packed:",
        "        if any(i.file_size > ratio_free + max_ratio * max(i.compress_size, 1) for i in infos):",
        "tests/lanes/imaging/test_imaging_zipsafe.py::test_many_small_blank_entries_are_refused_together",
    ),
    (
        # believing the packed sizes the headers state instead of the bytes that were sent
        "zip-ratio-trusts-headers",
        "balm/lanes/imaging/engine/zipsafe.py",
        "        packed = max(len(data), 1)",
        "        packed = max(sum(i.compress_size for i in infos), 1)",
        "tests/lanes/imaging/test_imaging_zipsafe.py::"
        "test_the_ratio_counts_the_bytes_that_were_sent_not_what_the_headers_state",
    ),
    (
        "zip-entry-unpacked-past-its-stated-size",
        "balm/lanes/imaging/engine/zipsafe.py",
        "                    blob = member.read(info.file_size + 1)",
        "                    blob = member.read()",
        "tests/lanes/imaging/test_imaging_zipsafe.py::"
        "test_an_entry_that_understates_its_size_is_never_unpacked_past_it",
    ),
    (
        "zip-free-allowance-per-zip-not-per-upload",
        "balm/lanes/imaging/routes.py",
        "            ratio_free = zipsafe.ratio_free_left(ratio_free, unpacked, len(data))",
        "            pass",
        "tests/lanes/imaging/test_imaging_api.py::test_the_zips_of_one_upload_share_one_free_allowance",
    ),
    (
        "zip-entry-count-cap",
        "balm/lanes/imaging/engine/zipsafe.py",
        "        if len(infos) > max_entries:",
        "        if False and len(infos) > max_entries:",
        "tests/lanes/imaging/test_imaging_zipsafe.py::test_a_zip_over_the_entry_limit_is_refused_and_says_what_to_do",
    ),
    (
        "zip-total-size-cap",
        "balm/lanes/imaging/engine/zipsafe.py",
        "        if total > max_total:",
        "        if False and total > max_total:",
        "tests/lanes/imaging/test_imaging_zipsafe.py::test_total_uncompressed_cap",
    ),
    (
        "deflated-file-size-cap",
        "balm/lanes/imaging/engine/dicom.py",
        "                if total > MAX_INFLATED_BYTES:",
        "                if False:",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_a_small_deflated_file_that_unpacks_past_the_limit_is_refused_without_unpacking_it "
        "tests/lanes/imaging/test_imaging_compressed.py::test_the_deflated_limit_is_exact",
    ),
    (
        "deflated-file-not-measured-before-pydicom",
        "balm/lanes/imaging/engine/dicom.py",
        "    _check_deflated(data)\n    return _pydicom_dcmread(io.BytesIO(data), **kwargs)",
        "    return _pydicom_dcmread(io.BytesIO(data), **kwargs)",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_a_small_deflated_file_that_unpacks_past_the_limit_is_refused_without_unpacking_it",
    ),
    (
        "export-warning-ignores-the-burned-in-header",
        "balm/lanes/imaging/engine/dicom.py",
        "        burned_in=burned_in(ds),",
        "        burned_in=False,",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_a_file_whose_header_says_text_is_burned_in_flags_its_study",
    ),
    (
        "deid-top-level-only",
        "balm/lanes/imaging/engine/dicom.py",
        "        for item in items:\n            _strip_identifiers(item)",
        "        pass",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_identifiers_are_removed_from_nested_sequences_and_private_tags",
    ),
    (
        "deid-keeps-private-tags",
        "balm/lanes/imaging/engine/dicom.py",
        "        if tag.is_private or int(tag) in _DEID_DROP or 0x6000 <= tag.group <= 0x60FF:",
        "        if int(tag) in _DEID_DROP or 0x6000 <= tag.group <= 0x60FF:",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_identifiers_are_removed_from_nested_sequences_and_private_tags",
    ),
    (
        # in an implicit-VR file a sequence is only known by its tag until it is read
        "deid-misses-sequences-not-yet-decoded",
        "balm/lanes/imaging/engine/dicom.py",
        '        if vr in (None, "UN"):',
        "        if False:",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_identifiers_are_removed_from_nested_sequences_and_private_tags",
    ),
    (
        "deid-keeps-overlay-planes",
        "balm/lanes/imaging/engine/dicom.py",
        "        if tag.is_private or int(tag) in _DEID_DROP or 0x6000 <= tag.group <= 0x60FF:",
        "        if tag.is_private or int(tag) in _DEID_DROP:",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_the_decided_removals_reach_every_level_and_the_kept_attributes_stay",
    ),
    (
        "deid-keeps-comment-fields",
        "balm/lanes/imaging/engine/dicom.py",
        "              | _COMMENT_TAGS)",
        "              )",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_the_decided_removals_reach_every_level_and_the_kept_attributes_stay",
    ),
    (
        "deid-keeps-names-and-ae-titles-not-listed",
        "balm/lanes/imaging/engine/dicom.py",
        "              | frozenset(tag for tag, entry in DicomDictionary.items() if entry[0] in _NAME_VRS)\n",
        "",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_a_name_under_a_tag_the_dictionary_does_not_know_is_removed_by_its_type",
    ),
    (
        # names and AE titles are also removed by the type the file gives them
        "deid-keeps-names-and-ae-titles-under-unknown-tags",
        "balm/lanes/imaging/engine/dicom.py",
        "        if vr in _NAME_VRS:\n            del ds[tag]       # a name under a tag the dictionary does not know\n            continue\n",
        "",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_a_name_under_a_tag_the_dictionary_does_not_know_is_removed_by_its_type",
    ),
    (
        "deid-keeps-the-ae-title-in-the-file-header",
        "balm/lanes/imaging/engine/dicom.py",
        "        for tag in [t for t in meta.keys() if int(t) in _FILE_META_DROP]:\n            del meta[tag]",
        "        pass",
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_the_decided_removals_reach_every_level_and_the_kept_attributes_stay",
    ),
    (
        "identity-removed-always-yes",
        "balm/lanes/imaging/engine/dicom.py",
        '    ds.PatientIdentityRemoved = "NO" if in_picture else "YES"',
        '    ds.PatientIdentityRemoved = "YES"',
        "tests/lanes/imaging/test_imaging_decode.py::"
        "test_identity_removed_is_no_when_the_picture_may_show_text",
    ),
    (
        "export-says-nothing-about-the-pictures",
        "balm/lanes/imaging/engine/store.py",
        '        manifest["note"] += " " + EXPORT_CAUTION\n',
        "",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_a_grey_ct_export_carries_the_caution_without_the_warning",
    ),
    (
        "export-warning-not-for-ultrasound",
        "balm/lanes/imaging/engine/store.py",
        "            or any(m in _TEXT_IN_PICTURE_MODALITIES for m in modalities)\n",
        "",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_an_ultrasound_study_is_flagged_and_its_download_warns_first",
    ),
    (
        "compressed-picture-size-cap",
        "balm/lanes/imaging/engine/dicom.py",
        "                    or self.rows * self.cols * samples * depth > MAX_FRAME_BYTES:",
        "                    or False:",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_a_compressed_file_may_not_claim_a_picture_past_the_size_limit",
    ),
    (
        "compressed-stream-size-check",
        "balm/lanes/imaging/engine/dicom.py",
        "        if img.size != (self.cols, self.rows):",
        "        if False and img.size != (self.cols, self.rows):",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_a_stream_whose_size_is_not_the_stated_size_is_refused_before_decoding",
    ),
    (
        "rle-segment-output-bound",
        "balm/lanes/imaging/engine/dicom.py",
        "    while pos < end and len(out) < expected:",
        "    while pos < end:",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_an_rle_segment_is_never_decoded_past_the_picture",
    ),
    (
        "reupload-removes-cached-frames",
        "balm/lanes/imaging/engine/store.py",
        """            stale_blobs.extend(r["blob_id"] for r in con.execute(""",
        """            stale_blobs.extend(r["blob_id"] for r in () if con.execute(""",
        "tests/lanes/imaging/test_imaging_compressed.py::"
        "test_uploading_the_same_picture_again_leaves_no_cached_frames_behind",
    ),
    (
        "monochrome1-inversion",
        "balm/lanes/imaging/engine/dicom.py",
        """    y = np.rint(t * 255.0)
    if invert:
        y = 255.0 - y
    return np.clip(y, 0, 255).astype(np.uint8)""",
        """    y = np.rint(t * 255.0)
    return np.clip(y, 0, 255).astype(np.uint8)""",
        "tests/lanes/imaging/test_imaging_decode.py::test_render_8bit_monochrome1_inverts",
    ),
    (
        "voi-lower-bound-ps33",
        "balm/lanes/imaging/engine/dicom.py",
        """    lo = center - 0.5 - (width - 1) / 2.0
    hi = center - 0.5 + (width - 1) / 2.0
    if x <= lo:
        return 0.0""",
        """    lo = center - (width - 1) / 2.0
    hi = center - 0.5 + (width - 1) / 2.0
    if x <= lo:
        return 0.0""",
        "tests/lanes/imaging/test_imaging_decode.py::test_voi_lower_bound_is_inclusive_per_ps33",
    ),
    (
        "consent-ai-processing",
        "balm/lanes/imaging/routes.py",
        '''def ai_read(rc):
    study_id = rc.path["study_id"]
    rc.consent.require("ai_processing")''',
        '''def ai_read(rc):
    study_id = rc.path["study_id"]''',
        "tests/lanes/imaging/test_imaging_ai.py::test_ai_read_requires_ai_processing_consent",
    ),
    (
        "frame-cache-keyed-by-frame",
        "balm/lanes/imaging/engine/store.py",
        '''        "SELECT blob_id FROM imaging_frames WHERE instance_id=? AND frame=?"
        " AND user_id=?", (instance_id, frame, user_id)).fetchone()''',
        '''        "SELECT blob_id FROM imaging_frames WHERE instance_id=?"
        " AND user_id=?", (instance_id, user_id)).fetchone()''',
        "tests/lanes/imaging/test_imaging_store.py::test_frame_cache_is_keyed_by_instance_and_frame "
        "tests/lanes/imaging/test_imaging_store.py::test_frame_lookup_is_user_scoped_at_store_level",
    ),
    (
        "signed-pixel-offset-compensation",
        "balm/lanes/imaging/engine/dicom.py",
        "        return off.astype(np.uint16), meta_slope, meta_intercept - 32768.0 * meta_slope",
        "        return off.astype(np.uint16), meta_slope, meta_intercept",
        "tests/lanes/imaging/test_imaging_store.py::test_frame_png_carries_rescale_for_signed_ct",
    ),
]


def run_mutant(name: str, rel: str, old: str, new: str, killer: str) -> tuple[bool, str]:
    tmp = Path(tempfile.mkdtemp(prefix=f"im-mut-{name}-", dir=str(ROOT / "tmp" / "V-IMAGING")))
    try:
        (tmp / "balm").mkdir()
        shutil.copytree(ROOT / "balm", tmp / "balm", dirs_exist_ok=True)
        (tmp / "tests").mkdir()
        shutil.copytree(ROOT / "tests" / "lanes" / "imaging",
                        tmp / "tests" / "lanes" / "imaging", dirs_exist_ok=True)
        shutil.copy(ROOT / "pyproject.toml", tmp / "pyproject.toml")
        target = tmp / rel
        src = target.read_text()
        if src.count(old) != 1:
            return False, f"anchor not unique ({src.count(old)} matches)"
        target.write_text(src.replace(old, new))
        proc = subprocess.run(
            [str(VENV_PY), "-m", "pytest", *killer.split(), "-q", "--no-header", "-x"],
            cwd=tmp, capture_output=True, text=True, timeout=600,
        )
        lines = (proc.stdout or "").strip().splitlines()
        verdict = next((l for l in reversed(lines)
                        if "failed" in l or "passed" in l or "error" in l),
                       f"rc={proc.returncode}")
        killed = proc.returncode != 0
        return killed, verdict
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ok = True
    print(f"imaging mutation kit: {len(MUTANTS)} mutants\n")
    for name, rel, old, new, killer in MUTANTS:
        killed, info = run_mutant(name, rel, old, new, killer)
        print(f"{'KILLED' if killed else 'SURVIVED'}  {name:38s} killer={killer.split('::')[-1]}")
        print(f"         {info}")
        ok = ok and killed
    print("\nRESULT:", "all mutants killed" if ok else "AT LEAST ONE MUTANT SURVIVED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
