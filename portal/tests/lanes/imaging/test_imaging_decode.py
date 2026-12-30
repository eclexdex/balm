"""Pixel decode + VOI window math + PNG encode/decode round-trips."""
from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

import imaging_synthetic as synth
from balm.lanes.imaging.engine import dicom


def _ds(data: bytes):
    return dicom.load_dataset(data)


def test_ct_volume_decodes_every_slice():
    files = synth.make_ct(slices=3)
    arrs = [dicom.pixel_frames(_ds(f)) for f in files]
    assert all(a.shape == (1, 48, 48) for a in arrs)
    # slices differ (lesion intensity carries the slice index)
    assert not np.array_equal(arrs[0][0], arrs[1][0])


def test_us_multiframe_decodes_all_frames():
    arr = dicom.pixel_frames(_ds(synth.make_us_multiframe(frames=5)[0]))
    assert arr.shape == (5, 32, 40)
    assert not np.array_equal(arr[0], arr[4])


def test_missing_pixel_data_is_per_file_error():
    ds = _ds(synth.make_ct(slices=1)[0])
    del ds.PixelData
    with pytest.raises(dicom.DicomError) as e:
        dicom.pixel_frames(ds)
    assert e.value.code == "no_pixel_data"


def test_corrupt_pixel_data_is_per_file_error():
    data = synth.make_ct(slices=1)[0]
    idx = data.find(b"\xe0\x7f\x10\x00")  # PixelData tag LE
    assert idx > 0
    truncated = data[:idx + 4 + 16]  # header claims far more bytes than left
    with pytest.raises(dicom.DicomError) as e:
        ds = dicom.load_dataset(truncated)
        dicom.pixel_frames(ds)
    assert e.value.code in ("decode_failed", "parse_failed")


def test_signed_pixels_remap_keeps_modality_values():
    ds = _ds(synth.make_signed_ct()[0])
    meta = dicom.parse_meta(ds)
    raw = dicom.pixel_frames(ds)[0]
    assert meta.signed is True
    assert raw.min() < 0  # genuinely signed stored values
    u16, slope, intercept = dicom.to_uint16(raw, meta.slope, meta.intercept, True)
    assert u16.dtype == np.uint16
    # modality value must survive the offset round-trip exactly
    modality = u16.astype(np.float64) * slope + intercept
    assert np.allclose(modality, raw.astype(np.float64), atol=1e-6)


def test_unsigned_passes_through_unchanged():
    ds = _ds(synth.make_ct(slices=1)[0])
    m = dicom.parse_meta(ds)
    raw = dicom.pixel_frames(ds)[0]
    u16, slope, intercept = dicom.to_uint16(raw, m.slope, m.intercept, False)
    assert np.array_equal(u16, raw)
    assert intercept == m.intercept


# ---------------------------------------------------------------- PS3.3 VOI
def test_voi_lower_bound_is_inclusive_per_ps33():
    c, w = 40.0, 400.0
    lo = c - 0.5 - (w - 1) / 2  # -159.5
    assert dicom.voi_linear(lo, c, w) == 0.0      # v <= lo -> ymin (boundary!)
    assert dicom.voi_linear(lo - 0.001, c, w) == 0.0
    assert dicom.voi_linear(lo + 0.001, c, w) > 0.0


def test_voi_upper_bound_is_exclusive_per_ps33():
    c, w = 40.0, 400.0
    hi = c - 0.5 + (w - 1) / 2  # 239.5
    assert dicom.voi_linear(hi, c, w) == 1.0
    assert dicom.voi_linear(hi - 0.001, c, w) < 1.0
    assert dicom.voi_linear(hi + 0.001, c, w) == 1.0


def test_voi_midpoint_is_half():
    c, w = 40.0, 400.0
    assert abs(dicom.voi_linear(40.0, c, w) - 0.5) < 0.01


def test_voi_degenerate_width_one_is_a_threshold():
    assert dicom.voi_linear(49.4, 50, 1) == 0.0  # threshold at center - 0.5
    assert dicom.voi_linear(49.6, 50, 1) == 1.0


def test_render_8bit_matches_voi_math_everywhere():
    u16 = np.array([[0, 500, 1100, 1063, 2000, 4095]], dtype=np.uint16)
    slope, intercept, c, w = 1.0, -1024.0, 40.0, 400.0
    out = dicom.render_8bit(u16, slope, intercept, c, w, invert=False)
    for i, v in enumerate(u16[0]):
        expected = round(255 * dicom.voi_linear(float(v) * slope + intercept, c, w))
        assert abs(int(out[0, i]) - expected) <= 1


def test_render_8bit_monochrome1_inverts():
    u16 = np.array([[0, 32768, 65535]], dtype=np.uint16)
    dark = dicom.render_8bit(u16, 1, 0, 128, 512, invert=False)
    inv = dicom.render_8bit(u16, 1, 0, 128, 512, invert=True)
    assert int(dark[0, 0]) < int(dark[0, 2])      # MONOCHROME2: 0 is black
    assert int(inv[0, 0]) > int(inv[0, 2])        # MONOCHROME1: 0 is white


def test_auto_window_flat_image_returns_min_width():
    flat = np.full((4, 4), 100, dtype=np.uint16)
    c, w = dicom.auto_window(flat, 1, 0)
    assert w >= 1


def test_auto_window_covers_the_bulk_of_values():
    u16 = np.zeros((10, 10), dtype=np.uint16)
    u16[5, 5] = 65535  # single outlier must not stretch the window much
    u16[:] = u16 + 100
    c, w = dicom.auto_window(u16, 1, 0)
    assert 0 < c < 300 and w < 1000


# ------------------------------------------------------------------ PNG IO
def test_png16_roundtrip_preserves_samples():
    u16 = np.array([[0, 1000], [32768, 65535]], dtype=np.uint16)
    png = dicom.encode_png16(u16, slope=1, intercept=-1024,
                             photometric="MONOCHROME1", window=(40, 400))
    img = Image.open(io.BytesIO(png))
    assert img.mode == "I;16"
    back = np.asarray(img)
    assert np.array_equal(back, u16)


def test_png16_text_chunks_carry_balm_metadata():
    u16 = np.zeros((2, 2), dtype=np.uint16)
    png = dicom.encode_png16(u16, slope=2, intercept=-1024,
                             photometric="MONOCHROME1", window=(-600, 1500),
                             pixel_spacing=(0.5, 0.6))
    img = Image.open(io.BytesIO(png))
    assert img.info["balm:rescale_slope"] == "2"
    assert img.info["balm:rescale_intercept"] == "-1024"
    assert img.info["balm:photometric"] == "MONOCHROME1"
    assert img.info["balm:wl"] == "-600,1500"
    assert img.info["balm:pixel_spacing"] == "0.5,0.6"


def test_png8_thumbnail_downscales():
    arr = np.zeros((480, 640), dtype=np.uint8)
    png = dicom.encode_png8(arr, max_width=256)
    img = Image.open(io.BytesIO(png))
    assert img.width == 256 and img.mode == "L"


def test_deidentified_export_strips_direct_identifiers():
    data = synth.make_ct(slices=1)[0]
    ds = dicom.dcmread(io.BytesIO(data), force=True)
    out = dicom.deidentified_bytes(ds)
    dd = dicom.dcmread(io.BytesIO(out), force=True)
    assert dd.get("PatientName") is None
    assert dd.get("PatientID") is None
    assert dd.get("InstitutionName") is None
    assert dd.get("AccessionNumber") is None
    assert str(dd.PatientIdentityRemoved) == "YES"
    # the file itself says what was done and that the picture was not changed
    # (each value fits the 64 characters of its type)
    assert list(dd.DeidentificationMethod) == [
        "BALM: identifying attributes and private tags removed",
        "Pixel data unchanged: text in the picture is not removed",
    ]
    assert all(len(v) <= 64 for v in dd.DeidentificationMethod)
    assert str(dd.StudyInstanceUID) == str(ds.StudyInstanceUID)  # clinical glue kept
    assert dd.get("Rows") is not None  # pixels kept



# ---------------------------------------------------------------- every level, and private tags
def _private_tags(ds) -> list:
    found = []
    ds.walk(lambda _d, elem: found.append(elem.tag) if elem.tag.is_private else None)
    return found


def test_every_rule_names_a_real_attribute():
    """A keyword that is not in the DICOM dictionary never matches anything:
    "OperatorName" and "InsurancePlanID" were on the list and removed nothing."""
    from pydicom.datadict import tag_for_keyword

    assert all(tag_for_keyword(k) is not None for k in dicom.DEID_DROP_TAGS + dicom.DEID_KEEP_TAGS)
    assert "OperatorsName" in dicom.DEID_DROP_TAGS and "InsurancePlanIdentification" in dicom.DEID_DROP_TAGS
    assert len(dicom.DEID_DROP_TAGS) == len(set(dicom.DEID_DROP_TAGS))


def test_the_rules_are_the_ones_that_were_decided():
    """Owner's decision, 2026-11-10: what the "name removed" export takes out
    and what it keeps (it is for sharing a study, not research anonymisation)."""
    from pydicom.datadict import tag_for_keyword

    def removed(keyword):
        return int(tag_for_keyword(keyword)) in dicom._DEID_DROP

    for keyword in (
        # birth names; free text about the person or the picture
        "PatientBirthName", "PatientMotherBirthName", "PatientComments", "AdditionalPatientHistory",
        "ImageComments", "FrameComments", "StudyComments", "VisitComments", "RequestedProcedureComments",
        "CommentsOnThePerformedProcedureStep", "CommentsOnTheScheduledProcedureStep",
        # every physician and operator name, and how they are identified
        "PhysiciansOfRecord", "NameOfPhysiciansReadingStudy", "ConsultingPhysicianName",
        "ScheduledPerformingPhysicianName", "PerformingPhysicianName", "RequestingPhysician",
        "ReferringPhysicianName", "OperatorsName", "VerifyingObserverName", "PersonName",
        "ReferringPhysicianIdentificationSequence", "OperatorIdentificationSequence",
        # visit and order identifiers
        "AdmissionID", "RequestedProcedureID", "ScheduledProcedureStepID", "PerformedProcedureStepID",
        "PlacerOrderNumberImagingServiceRequest", "FillerOrderNumberImagingServiceRequest",
        "ServiceEpisodeID", "StudyID", "AccessionNumber",
        # AE titles and station names
        "StationName", "PerformedStationName", "ScheduledStationName", "StationAETitle",
        "RetrieveAETitle", "PerformedStationAETitle", "ScheduledStationAETitle",
        # who issued the person's and the visit's numbers (the hospital or its
        # record system), and the qualifiers that name the issuer again
        "IssuerOfPatientID", "IssuerOfPatientIDQualifiersSequence", "TypeOfPatientID",
        "IssuerOfAccessionNumberSequence", "IssuerOfAdmissionID", "IssuerOfAdmissionIDSequence",
        "IssuerOfServiceEpisodeID", "IssuerOfServiceEpisodeIDSequence", "StudyIDIssuer",
        "IssuerOfTheContainerIdentifierSequence", "IssuerOfTheSpecimenIdentifierSequence",
        "IssuerOfClinicalTrialSubjectID", "IssuerOfClinicalTrialSiteID", "ResultsIDIssuer",
        "AssigningFacilitySequence", "AssigningJurisdictionCodeSequence",
        "AssigningAgencyOrDepartmentCodeSequence", "IdentifierTypeCode",
        "LocalNamespaceEntityID", "UniversalEntityID", "UniversalEntityIDType",
        # the hospital under its other headings, and where in it the person was
        "InstitutionName", "InstitutionAddress", "InstitutionalDepartmentName", "InstitutionCodeSequence",
        "ResponsibleOrganization", "CustodialOrganizationSequence", "VerifyingOrganization",
        "CurrentPatientLocation", "PatientInstitutionResidence", "ScheduledProcedureStepLocation",
        "PerformedLocation", "RequestedProcedureLocation", "OrderEntererLocation",
    ):
        assert removed(keyword), keyword
    # every issuer attribute the DICOM dictionary has, not only the ones named above
    from pydicom.datadict import DicomDictionary
    issuers = [entry[4] for entry in DicomDictionary.values() if "Issuer" in entry[4]]
    assert len(issuers) >= 20 and all(removed(keyword) for keyword in issuers)
    # kept on purpose: dates and times, age and sex, descriptions and protocol names, UIDs
    for keyword in dicom.DEID_KEEP_TAGS + ("PatientAge", "PatientSex", "ProtocolName", "StudyDescription",
                                           "SeriesDescription", "StudyDate", "AcquisitionDateTime",
                                           "StudyInstanceUID", "BodyPartExamined"):
        assert not removed(keyword), keyword
    assert "ProtocolName" not in dicom.DEID_DROP_TAGS


@pytest.mark.parametrize("implicit", [False, True])
def test_identifiers_are_removed_from_nested_sequences_and_private_tags(implicit):
    data = synth.with_nested_identifiers(synth.make_ct(slices=1)[0], implicit=implicit)
    before = dicom.dcmread(io.BytesIO(data), force=True)
    assert len(_private_tags(before)) == 6
    out = dicom.deidentified_bytes(dicom.dcmread(io.BytesIO(data), force=True))
    for marker in synth.NESTED_MARKERS + (b"SYNTHETIC^PATIENT", b"SYN-CT", b"BALM Synthetic Hospital"):
        assert marker not in out, marker
    dd = dicom.dcmread(io.BytesIO(out), force=True)
    assert _private_tags(dd) == []
    # the same rules at every depth, and nothing more: what the list does not name is kept
    (other,) = dd.OtherPatientIDsSequence
    assert len(other) == 0 and b"SYNTH-ISSUER" not in out, "the ID and who issued it are both gone"
    (request,) = dd.RequestAttributesSequence
    assert "AccessionNumber" not in request and "ReferringPhysicianName" not in request
    assert str(request.RequestedProcedureDescription) == "Synthetic request"
    (patient,) = request.ReferencedPatientSequence
    assert len(patient) == 0, "name, ID and date of birth are gone two levels down"
    assert str(dd.StudyInstanceUID) == str(before.StudyInstanceUID)
    assert np.array_equal(dicom.Pixels(dd).frame(0), dicom.Pixels(before).frame(0)), "the picture is untouched"


# Who issued a number names the hospital (or its record system) as surely as
# the institution name does. These were still written by the export: issuer of
# patient ID and its qualifiers, issuer of accession number, of admission ID,
# of service episode ID. All invented.
ISSUER_MARKERS = (
    b"SYN-HOSP-MRN-ISSUER", b"SYN-HOSP-UNIVERSAL", b"SYN-HOSP-FACILITY", b"SYN-HOSP-JURISDICTION",
    b"SYN-HOSP-AGENCY", b"SYN-HOSP-ACC-ISSUER", b"SYN-HOSP-ADM-ISSUER", b"SYN-HOSP-ADM-OLD",
    b"SYN-HOSP-VISIT-ISSUER", b"SYN-HOSP-VISIT-OLD", b"SYN-HOSP-STUDYID-ISSUER", b"SYN-TRIAL-ISSUER",
    b"SYN-HOSP-SPECIMEN-ISSUER", b"SYN-HOSP-CODE", b"SYN-HOSP-WARD", b"SYN-HOSP-ROOM",
    b"SYN-HOSP-OTHER-ISSUER", b"SYN-HOSP-REQ-ISSUER", b"SYN-HOSP-STEPRM", b"SYN-HOSP-DEEP-ISSUER",
    b"SYN-HOSP-STRAY",
)


def _with_issuers(data: bytes, *, implicit: bool) -> bytes:
    """The same file with issuer attributes at the top level and one, two and
    three levels down, the way a hospital system writes them."""
    from pydicom import dcmread
    from pydicom.dataset import Dataset
    from pydicom.uid import ImplicitVRLittleEndian

    def designator(text):           # the HL7 "hierarchic designator" every issuer sequence holds
        item = Dataset()
        item.LocalNamespaceEntityID = text
        item.UniversalEntityID = text + ".example.test"
        item.UniversalEntityIDType = "DNS"
        return item

    def code(meaning):
        item = Dataset()
        item.CodeValue, item.CodingSchemeDesignator, item.CodeMeaning = "SYN-1", "99SYN", meaning
        return item

    def qualifiers():
        item = Dataset()
        item.UniversalEntityID, item.UniversalEntityIDType, item.IdentifierTypeCode = "SYN-HOSP-UNIVERSAL", "DNS", "MR"
        item.AssigningFacilitySequence = [designator("SYN-HOSP-FACILITY")]
        item.AssigningJurisdictionCodeSequence = [code("SYN-HOSP-JURISDICTION")]
        item.AssigningAgencyOrDepartmentCodeSequence = [code("SYN-HOSP-AGENCY")]
        return item

    ds = dcmread(io.BytesIO(data))
    ds.IssuerOfPatientID, ds.TypeOfPatientID = "SYN-HOSP-MRN-ISSUER", "TEXT"
    ds.IssuerOfPatientIDQualifiersSequence = [qualifiers()]
    ds.IssuerOfAccessionNumberSequence = [designator("SYN-HOSP-ACC-ISSUER")]
    ds.IssuerOfAdmissionIDSequence = [designator("SYN-HOSP-ADM-ISSUER")]
    ds.IssuerOfAdmissionID = "SYN-HOSP-ADM-OLD"                      # the retired plain-text forms
    ds.IssuerOfServiceEpisodeIDSequence = [designator("SYN-HOSP-VISIT-ISSUER")]
    ds.IssuerOfServiceEpisodeID = "SYN-HOSP-VISIT-OLD"
    ds.StudyIDIssuer = "SYN-HOSP-STUDYID-ISSUER"
    ds.IssuerOfClinicalTrialSubjectID = "SYN-TRIAL-ISSUER"
    ds.InstitutionCodeSequence = [code("SYN-HOSP-CODE")]
    ds.CurrentPatientLocation, ds.PerformedLocation = "SYN-HOSP-WARD", "SYN-HOSP-ROOM"
    specimen = Dataset()
    specimen.IssuerOfTheSpecimenIdentifierSequence = [designator("SYN-HOSP-SPECIMEN-ISSUER")]
    specimen.SpecimenShortDescription = "Synthetic specimen"          # not on the rule list: stays
    ds.SpecimenDescriptionSequence = [specimen]
    other = Dataset()                                                 # one level down
    other.PatientID, other.IssuerOfPatientID, other.TypeOfPatientID = "SYN-OTHER-ID", "SYN-HOSP-OTHER-ISSUER", "TEXT"
    other.IssuerOfPatientIDQualifiersSequence = [qualifiers()]
    ds.OtherPatientIDsSequence = [other]
    deep = Dataset()                                                  # three levels down
    deep.IssuerOfPatientID, deep.PatientAge = "SYN-HOSP-DEEP-ISSUER", "050Y"
    deep.LocalNamespaceEntityID = "SYN-HOSP-STRAY"                    # a qualifier outside any issuer sequence
    step = Dataset()                                                  # two levels down
    step.ScheduledProcedureStepDescription = "Synthetic step"         # not on the rule list: stays
    step.ScheduledProcedureStepLocation = "SYN-HOSP-STEPRM"
    step.ReferencedPatientSequence = [deep]
    request = Dataset()
    request.IssuerOfAccessionNumberSequence = [designator("SYN-HOSP-REQ-ISSUER")]
    request.RequestedProcedureDescription = "Synthetic request"       # not on the rule list: stays
    request.ScheduledProcedureStepSequence = [step]
    ds.RequestAttributesSequence = [request]
    buf = io.BytesIO()
    if implicit:
        ds.file_meta.TransferSyntaxUID = ImplicitVRLittleEndian
        ds.save_as(buf, enforce_file_format=True, implicit_vr=True, little_endian=True)
    else:
        ds.save_as(buf, enforce_file_format=True)
    out = buf.getvalue()
    assert all(marker in out for marker in ISSUER_MARKERS)
    return out


@pytest.mark.parametrize("implicit", [False, True])
def test_who_issued_the_numbers_is_removed_at_every_level(implicit):
    data = _with_issuers(synth.make_ct(slices=1)[0], implicit=implicit)
    before = dicom.dcmread(io.BytesIO(data), force=True)
    out = dicom.deidentified_bytes(dicom.dcmread(io.BytesIO(data), force=True))
    for marker in ISSUER_MARKERS + (b"SYN-OTHER-ID", b"BALM Synthetic Hospital", b"example.test"):
        assert marker not in out, marker
    dd = dicom.dcmread(io.BytesIO(out), force=True)
    left = []
    dd.walk(lambda _d, elem: left.append(elem.keyword))
    for keyword in left:
        assert "Issuer" not in keyword and not keyword.startswith("Assigning"), keyword
        assert keyword not in ("LocalNamespaceEntityID", "UniversalEntityID", "UniversalEntityIDType",
                               "IdentifierTypeCode", "TypeOfPatientID", "InstitutionCodeSequence",
                               "CurrentPatientLocation", "PerformedLocation", "ScheduledProcedureStepLocation"), keyword
    # the same rules at every depth, and nothing more: what the list does not name is kept
    (other,) = dd.OtherPatientIDsSequence
    assert len(other) == 0
    (specimen,) = dd.SpecimenDescriptionSequence
    assert {e.keyword for e in specimen} == {"SpecimenShortDescription"}
    (request,) = dd.RequestAttributesSequence
    assert {e.keyword for e in request} == {"RequestedProcedureDescription", "ScheduledProcedureStepSequence"}
    (step,) = request.ScheduledProcedureStepSequence
    assert {e.keyword for e in step} == {"ScheduledProcedureStepDescription", "ReferencedPatientSequence"}
    (deep,) = step.ReferencedPatientSequence
    assert {e.keyword for e in deep} == {"PatientAge"} and str(deep.PatientAge) == "050Y"
    for keyword in ("StudyDescription", "SeriesDescription", "StudyDate", "StudyInstanceUID", "SOPInstanceUID"):
        assert str(dd.get(keyword)) == str(before.get(keyword)) != "None", keyword
    assert str(dd.PatientIdentityRemoved) == "YES"
    assert np.array_equal(dicom.Pixels(dd).frame(0), dicom.Pixels(before).frame(0)), "the picture is untouched"


def test_the_readme_and_the_manifest_say_the_issuers_were_removed():
    from balm.lanes.imaging.engine import store

    line = ("who issued your ID, accession, admission and visit numbers (the hospital or its "
            "record system, by name or by code), and where in the hospital you were")
    assert line in store.EXPORT_REMOVED
    readme = " ".join(store.export_readme(False, False).split())
    removed = readme[readme.index("What was removed"):readme.index("What is still inside")]
    assert line in removed
    assert "the names of the hospital and its departments" in removed


def test_a_sequence_that_cannot_be_read_is_removed_not_passed_on(monkeypatch):
    """What cannot be opened cannot be checked for names."""
    data = synth.with_nested_identifiers(synth.make_ct(slices=1)[0])
    ds = dicom.dcmread(io.BytesIO(data), force=True)
    request_tag = ds.data_element("RequestAttributesSequence").tag
    real = type(ds).__getitem__

    def broken(self, key):
        if key == request_tag:
            raise ValueError("unreadable sequence")
        return real(self, key)

    monkeypatch.setattr(type(ds), "__getitem__", broken)
    dicom._strip_identifiers(ds)
    monkeypatch.undo()
    assert "RequestAttributesSequence" not in ds and "OtherPatientIDsSequence" in ds


# ---------------------------------------------------------------- the identity flag is honest
def _exported(data: bytes):
    return dicom.dcmread(io.BytesIO(dicom.deidentified_bytes(dicom.dcmread(io.BytesIO(data), force=True))),
                         force=True)


def test_identity_removed_is_yes_only_when_nothing_suggests_text_in_the_picture():
    """Patient Identity Removed vouches for the attributes and the pixel data,
    and the export never touches the pixel data."""
    for data in (synth.make_ct(slices=1)[0], synth.make_mr(slices=1)[0], synth.make_cr_monochrome1()[0]):
        assert str(_exported(data).PatientIdentityRemoved) == "YES"
    assert str(_exported(synth.edited(synth.make_mr(slices=1)[0], BurnedInAnnotation="NO")).PatientIdentityRemoved) == "YES"


@pytest.mark.parametrize("why", ["ultrasound", "colour", "burned in", "saved screen", "no kind stated"])
def test_identity_removed_is_no_when_the_picture_may_show_text(why):
    mr = synth.make_mr(slices=1)[0]
    data = {
        "ultrasound": lambda: synth.make_us_multiframe()[0],                       # grey, nothing in its header
        "colour": lambda: synth.edited(synth.make_colour_native("RGB")[0], Modality="CT"),
        "burned in": lambda: synth.edited(mr, BurnedInAnnotation="YES"),
        "saved screen": lambda: synth.edited(mr, Modality="SC"),
        "no kind stated": lambda: synth.edited(mr, Modality=""),
    }[why]()
    ds = dicom.dcmread(io.BytesIO(data), force=True)
    assert dicom.text_may_be_in_picture(ds) is True
    dd = _exported(data)
    assert str(dd.PatientIdentityRemoved) == "NO"
    # the attributes were still removed, and the file says what was and was not done
    assert dd.get("PatientName") is None and dd.get("PatientID") is None
    assert list(dd.DeidentificationMethod) == [
        "BALM: identifying attributes and private tags removed",
        "Pixel data unchanged: text in the picture is not removed",
    ]


# ---------------------------------------------------------------- the decided removals, at depth
def _groups(ds) -> set:
    return {tag.group for tag in ds.keys()}


@pytest.mark.parametrize("implicit", [False, True])
def test_the_decided_removals_reach_every_level_and_the_kept_attributes_stay(implicit):
    data = synth.with_decided_identifiers(
        synth.with_nested_identifiers(synth.make_ct(slices=1)[0]), implicit=implicit)
    before = dicom.dcmread(io.BytesIO(data), force=True)
    assert {0x6000, 0x6002} <= _groups(before)
    out = dicom.deidentified_bytes(dicom.dcmread(io.BytesIO(data), force=True))
    for marker in synth.DECIDED_MARKERS + synth.NESTED_MARKERS:
        assert marker not in out, marker
    dd = dicom.dcmread(io.BytesIO(out), force=True)
    # overlay planes are gone whole, and the AE title in the file's own header
    assert not {g for g in _groups(dd) if 0x6000 <= g <= 0x60FF}
    assert dd.file_meta.get("SourceApplicationEntityTitle") is None
    # two levels down: the step and the patient under it keep only what is not identifying
    (step,) = dd.ScheduledProcedureStepSequence
    assert {e.keyword for e in step} == {"ScheduledProcedureStepDescription", "ScheduledProcedureStepStartDate",
                                         "ReferencedPatientSequence"}
    (deep,) = step.ReferencedPatientSequence
    assert {e.keyword for e in deep} == {"PatientAge"}
    assert "ReferringPhysicianIdentificationSequence" not in dd
    # kept on purpose: dates and times, age and sex, descriptions, protocol name, UIDs
    for keyword, value in synth.DECIDED_KEPT.items():
        assert str(dd.get(keyword)) == value, keyword
    for keyword in ("StudyDescription", "SeriesDescription", "BodyPartExamined", "StudyInstanceUID",
                    "SeriesInstanceUID", "SOPInstanceUID"):
        assert str(dd.get(keyword)) == str(before.get(keyword)) != "None", keyword
    assert np.array_equal(dicom.Pixels(dd).frame(0), dicom.Pixels(before).frame(0)), "the picture is untouched"


def test_a_name_under_a_tag_the_dictionary_does_not_know_is_removed_by_its_type():
    from pydicom.datadict import DicomDictionary

    # a public (even) group the DICOM dictionary has no entries for
    tag = next(g << 16 | 0x0010 for g in range(0x0600, 0x0800, 2)
               if not any(g << 16 | e in DicomDictionary for e in (0x10, 0x11, 0x12)))
    ds = dicom.dcmread(io.BytesIO(synth.make_ct(slices=1)[0]), force=True)
    ds.add_new(tag, "PN", "SYNTHETIC^UNLISTED")
    ds.add_new(tag + 1, "AE", "SYN_AE_UNLISTED")
    ds.add_new(tag + 2, "LO", "Synthetic unlisted text")
    # and the other way round: a name attribute the file wrote with the wrong
    # type (text instead of person name) is removed by its tag
    from pydicom.datadict import tag_for_keyword
    ds.add_new(tag_for_keyword("ResponsiblePerson"), "LO", "SYNTHETIC^MISTYPED")
    ds.add_new(tag_for_keyword("ReceivingAE"), "LO", "SYN_AE_MISTYPED")
    buf = io.BytesIO()
    ds.save_as(buf, enforce_file_format=True)
    assert b"SYNTHETIC^MISTYPED" in buf.getvalue()
    out = dicom.deidentified_bytes(dicom.dcmread(io.BytesIO(buf.getvalue()), force=True))
    assert b"SYNTHETIC^UNLISTED" not in out and b"SYN_AE_UNLISTED" not in out
    assert b"SYNTHETIC^MISTYPED" not in out and b"SYN_AE_MISTYPED" not in out
    assert b"Synthetic unlisted text" in out, "only names and AE titles go by type"

