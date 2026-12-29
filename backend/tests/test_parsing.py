"""Reading and cleaning uploads (app/worker/parsing), in-process. Synthetic data only.

The de-identification tests search the cleaned output's bytes for every synthetic identifying
value (tests/synthetic.py IDENTIFYING): none may survive.
"""

import gzip
import io
import zipfile

import nibabel as nib
import numpy as np
import numpy.typing as npt
import pytest
from PIL import Image

from app.models import InputType, UploadFormat
from app.worker import limits
from app.worker.errors import ErrorCode, ParseError
from app.worker.parsing.archives import dicom_files_from_zip, gunzip_limited
from app.worker.parsing.clean import (
    GRID_ORIGIN_TOLERANCE_MM,
    Cleaned,
    ImageFormat,
    clean_study,
    clean_upload,
    image_format_for,
)
from app.worker.parsing.dicom import volume_from_dicom
from tests import synthetic
from tests.synthetic import IDENTIFYING


def _no_identifying_bytes(blob: bytes) -> None:
    found = [value for value in IDENTIFYING if value in blob]
    assert found == [], f"identifying values survived cleaning: {found}"


def _load(cleaned: Cleaned) -> nib.Nifti1Image:
    assert cleaned.image_format is ImageFormat.NIFTI_GZ
    raw = gzip.decompress(cleaned.image)
    _no_identifying_bytes(raw)
    image = nib.Nifti1Image.from_bytes(raw)
    header = image.header
    for field in ("descrip", "aux_file", "intent_name", "db_name"):
        assert bytes(header[field]).strip(b"\x00 ") == b"", field
    assert list(header.extensions) == []
    return image


def _refused(upload_format: UploadFormat, data: bytes) -> ErrorCode:
    with pytest.raises(ParseError) as info:
        clean_upload(upload_format, data)
    return info.value.code


# ---------------------------------------------------------------- DICOM


def test_dicom_series_becomes_one_clean_volume_in_the_right_order() -> None:
    files = synthetic.dicom_series(5)
    files = [files[i] for i in (3, 0, 4, 1, 2)]  # file order must not matter
    archive = synthetic.zip_of([(f"series/IM{i:04d}.dcm", f) for i, f in enumerate(files)])
    cleaned = clean_upload(UploadFormat.DICOM_ZIP, archive)
    assert cleaned.input_type is InputType.VOLUME_3D
    assert cleaned.burned_in_text is False

    image = _load(cleaned)
    data = np.asarray(image.dataobj)
    assert data.shape == (5, 6, 5)  # columns, rows, slices
    assert np.allclose(image.header.get_zooms(), (1.1, 0.9, 2.0))
    assert np.all(np.diag(image.affine)[:3] > 0)  # RAS+: left-right and front-back as everywhere
    # Slices from foot to head: values 100, 110, ... (the marker 999 aside).
    background = data[2, 2, :]
    assert list(background) == [100, 110, 120, 130, 140]
    # Geometry: the marker (row 0, column 0) is at DICOM LPS (-10, -20, z) = RAS (10, 20, z).
    for k in range(5):
        i, j = np.argwhere(data[:, :, k] == 999)[0]
        world = image.affine @ np.array([i, j, k, 1.0])
        assert np.allclose(world[:3], (10.0, 20.0, 2.0 * k)), (k, world)


def _codes(nifti_gz: bytes) -> tuple[int, int]:
    """The qform and sform codes; 0 means "not known"."""
    header = nib.Nifti1Image.from_bytes(gzip.decompress(nifti_gz)).header
    return int(header["qform_code"]), int(header["sform_code"])


def test_single_dicom_file_is_a_2d_image_without_identifying_data() -> None:
    cleaned = clean_upload(UploadFormat.DICOM, synthetic.dicom_slice())
    assert cleaned.input_type is InputType.IMAGE_2D
    image = _load(cleaned)
    assert image.shape == (5, 6, 1)


def test_dicom_without_geometry_is_still_read_as_2d() -> None:
    cleaned = clean_upload(UploadFormat.DICOM, synthetic.dicom_slice(geometry=False))
    assert cleaned.input_type is InputType.IMAGE_2D
    # Stored the same way round as a plain axial slice, so a viewer does not show it turned by
    # 180 degrees (the marker is in the first row and column of the original picture).
    with_geometry = clean_upload(UploadFormat.DICOM, synthetic.dicom_slice())
    pixels = np.asarray(_load(cleaned).dataobj)
    assert np.array_equal(pixels, np.asarray(_load(with_geometry).dataobj))
    assert len(np.argwhere(pixels == pixels.max())) == 1
    # The orientation is assumed, and both the result and the stored file say so (D122).
    assert (cleaned.orientation_missing, _codes(cleaned.image)) == (True, (0, 0))
    assert (with_geometry.orientation_missing, _codes(with_geometry.image)) == (False, (1, 1))


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"burned_in": "YES"}, True),
        ({"burned_in": "NO"}, False),
        ({"sop_class": synthetic.SECONDARY_CAPTURE}, True),
        ({"image_type": ("DERIVED", "SECONDARY", "SCREEN SAVE")}, True),
        ({}, False),
    ],
)
def test_burned_in_text_warning(changes: dict[str, object], expected: bool) -> None:
    cleaned = clean_upload(UploadFormat.DICOM, synthetic.dicom_slice(**changes))  # type: ignore[arg-type]
    assert cleaned.burned_in_text is expected


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (synthetic.dicom_slice(modality="CT"), ErrorCode.NOT_MRI),
        (synthetic.dicom_slice(frames=3), ErrorCode.MULTIFRAME_DICOM),
        (synthetic.dicom_slice(compressed=True), ErrorCode.COMPRESSED_UNREADABLE),
        (synthetic.dicom_slice(photometric="RGB"), ErrorCode.NOT_GRAYSCALE),
        (synthetic.dicom_slice(with_pixels=False), ErrorCode.NO_IMAGE_DATA),
        (synthetic.dicom_slice()[:-10], ErrorCode.UNREADABLE),  # pixel data cut short
        # pydicom reads lazily: garbage after the marker is "a file without an image".
        (bytes(128) + b"DICM" + b"\xff" * 50, ErrorCode.NO_IMAGE_DATA),
    ],
)
def test_dicom_refusals(data: bytes, expected: ErrorCode) -> None:
    assert _refused(UploadFormat.DICOM, data) is expected


def test_a_series_must_be_one_series_with_regular_slices() -> None:
    other_series = synthetic.dicom_slice(index=9, series_uid="1.2.826.0.1.3680043.8.498.556")
    mixed = [*synthetic.dicom_series(3), other_series]
    gaps = [synthetic.dicom_slice(index=i, z=z) for i, z in enumerate([0.0, 2.0, 4.0, 9.0])]
    twice = [synthetic.dicom_slice(index=i, z=0.0) for i in range(3)]
    shapes = [synthetic.dicom_slice(index=0), synthetic.dicom_slice(index=1, rows=7)]
    for files, expected in [
        (mixed, ErrorCode.MULTIPLE_SERIES),
        (gaps, ErrorCode.IRREGULAR_SLICES),
        (twice, ErrorCode.IRREGULAR_SLICES),
        (shapes, ErrorCode.IRREGULAR_SLICES),
    ]:
        archive = synthetic.zip_of([(f"{i}.dcm", f) for i, f in enumerate(files)])
        assert _refused(UploadFormat.DICOM_ZIP, archive) is expected


def test_series_over_the_voxel_limit_stops_early(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_VOLUME_VOXELS", 70)  # one slice is 30 voxels
    archive = synthetic.zip_of([(f"{i}.dcm", f) for i, f in enumerate(synthetic.dicom_series(4))])
    assert _refused(UploadFormat.DICOM_ZIP, archive) is ErrorCode.VOLUME_TOO_LARGE


# ---------------------------------------------------------------- zip


def test_other_files_in_the_zip_are_ignored() -> None:
    entries = [(f"IM{i}.dcm", f) for i, f in enumerate(synthetic.dicom_series(3))]
    entries += [
        ("README.txt", b"exported by a viewer"),
        ("__MACOSX/._IM0.dcm", b"\x00\x05\x16\x07 resource fork"),
        ("folder/", b""),
    ]
    assert len(dicom_files_from_zip(synthetic.zip_of(entries))) == 3


@pytest.mark.parametrize(
    "name",
    [
        "../escape.dcm",
        "a/../../escape.dcm",
        "/etc/escape.dcm",
        "\\windows\\escape.dcm",
        "C:/escape.dcm",
        "a\\..\\..\\escape.dcm",
    ],
)
def test_path_tricks_are_refused(name: str) -> None:
    archive = synthetic.zip_of([("ok.dcm", synthetic.dicom_slice()), (name, b"x")])
    assert _refused(UploadFormat.DICOM_ZIP, archive) is ErrorCode.ARCHIVE_PATHS


def test_links_password_entries_and_nested_archives_are_refused() -> None:
    dicom = synthetic.dicom_slice()
    link = synthetic.zip_of([("ok.dcm", dicom), ("link.dcm", b"/etc/passwd")], link="link.dcm")
    locked = synthetic.zip_of([("ok.dcm", dicom)], encrypted_flag="ok.dcm")
    nested = synthetic.zip_of([("ok.dcm", dicom), ("inner.zip", synthetic.zip_of([("a", b"b")]))])
    nested_gz = synthetic.zip_of([("ok.dcm", dicom), ("inner.gz", synthetic.gz(b"hello"))])
    for archive, reason in (
        (link, ErrorCode.ARCHIVE_PATHS),
        (locked, ErrorCode.ARCHIVE_PASSWORD),
        (nested, ErrorCode.ARCHIVE_NESTED),
        (nested_gz, ErrorCode.ARCHIVE_NESTED),
    ):
        assert _refused(UploadFormat.DICOM_ZIP, archive) is reason


GLI, MEN = "BraTS-GLI-00000-000", "BraTS-MEN-00010-000"


@pytest.mark.parametrize(
    ("names", "reason"),
    [
        (["g1/case_0000.nii.gz", "g1/case_0001.nii.gz"], ErrorCode.ZIP_OF_NIFTI),
        (["case/T1C/a.nii.gz", "case/T2/b.nii.gz"], ErrorCode.ZIP_OF_NIFTI),
        ([f"{GLI}-t1c.nii.gz", f"{GLI}-t2w.nii.gz", f"{GLI}-seg.nii.gz"], ErrorCode.ZIP_OF_NIFTI),
        (["case_0000.nii.gz", "case_0001.nii.gz", "case.nii.gz"], ErrorCode.ZIP_OF_NIFTI),
        (["T1C.nii", "T2.nii"], ErrorCode.ZIP_OF_NIFTI),
        (["one.nii.gz", "other.nii.gz"], ErrorCode.ZIP_OF_NIFTI),  # the names say nothing
        (["3d/g1/case_0000.nii.gz", "3d/g2/case_0000.nii.gz"], ErrorCode.SEVERAL_CASES),
        ([f"{GLI}-t1c.nii.gz", f"{MEN}-t1c.nii.gz"], ErrorCode.SEVERAL_CASES),
        (["a/T2.nii", "b/T2.nii"], ErrorCode.SEVERAL_CASES),
    ],
)
def test_a_zip_of_nifti_files_says_what_to_upload(names: list[str], reason: ErrorCode) -> None:
    plain = synthetic.nifti()  # D244
    files = [(n, synthetic.gz(plain) if n.endswith(".gz") else plain) for n in names]
    assert _refused(UploadFormat.DICOM_ZIP, synthetic.zip_of(files)) is reason


def test_the_safety_checks_come_before_the_several_cases() -> None:
    packed = synthetic.gz(synthetic.nifti())
    cases = [("a/case_0000.nii.gz", packed), ("b/case_0000.nii.gz", packed)]
    for extra, reason in (
        (("../x", b"x"), ErrorCode.ARCHIVE_PATHS),
        (("inner.zip", synthetic.zip_of([("a", b"b")])), ErrorCode.ARCHIVE_NESTED),
        (("zeros.bin", bytes(5_000_000)), ErrorCode.ARCHIVE_COMPRESSION),
    ):
        archive = synthetic.zip_of([*cases, extra])
        assert _refused(UploadFormat.DICOM_ZIP, archive) is reason


def test_an_empty_volume_may_pass_the_ratio() -> None:
    """An all-zero T2 of a real size packs far over 100:1 and is no bomb (D181)."""
    shape = (251, 201, 172)
    t2 = synthetic.empty_t2(shape)
    unpacked = gunzip_limited(t2)
    assert len(unpacked) > limits.MAX_COMPRESSION_RATIO * len(t2)
    t1c = np.random.default_rng(0).uniform(1, 100, shape).astype(np.float32)
    header = nib.Nifti1Image.from_bytes(unpacked)
    t1c_file = nib.Nifti1Image(t1c, header.affine, header.header).to_bytes()
    study = clean_study((UploadFormat.NIFTI, t1c_file), (UploadFormat.NIFTI_GZ, t2))
    assert study.t2_empty is True


def test_zip_bomb_is_refused_by_ratio() -> None:
    bomb = synthetic.zip_of([("bomb.dcm", bytes(20 * 1024 * 1024))])  # ~1000:1
    assert _refused(UploadFormat.DICOM_ZIP, bomb) is ErrorCode.ARCHIVE_COMPRESSION


def test_zip_limits_on_count_and_total_size(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [(f"IM{i}.dcm", f) for i, f in enumerate(synthetic.dicom_series(4))]
    monkeypatch.setattr(limits, "MAX_ZIP_ENTRIES", 3)
    assert (
        _refused(UploadFormat.DICOM_ZIP, synthetic.zip_of(entries)) is ErrorCode.ARCHIVE_TOO_LARGE
    )
    monkeypatch.setattr(limits, "MAX_ZIP_ENTRIES", 2000)
    monkeypatch.setattr(limits, "MAX_UNPACKED_BYTES", 1000)
    assert (
        _refused(UploadFormat.DICOM_ZIP, synthetic.zip_of(entries)) is ErrorCode.ARCHIVE_TOO_LARGE
    )


def test_entry_bigger_than_its_header_says_is_refused() -> None:
    """A zip whose header under-states an entry's size (stored entries can be patched)."""
    content = synthetic.dicom_slice()
    archive = bytearray(synthetic.zip_of([("a.dcm", content)], compression=zipfile.ZIP_STORED))
    declared = len(content).to_bytes(4, "little")
    smaller = (len(content) - 100).to_bytes(4, "little")
    archive = archive.replace(declared, smaller)  # local and central headers
    assert _refused(UploadFormat.DICOM_ZIP, bytes(archive)) in (
        ErrorCode.ARCHIVE_COMPRESSION,
        ErrorCode.UNREADABLE,
    )


@pytest.mark.parametrize("data", [b"PK\x03\x04 not really a zip", b"PK\x03\x04" + bytes(100)])
def test_damaged_zip_is_unreadable(data: bytes) -> None:
    assert _refused(UploadFormat.DICOM_ZIP, data) is ErrorCode.UNREADABLE


def test_zip_without_dicom_images() -> None:
    archive = synthetic.zip_of([("notes.txt", b"nothing here")])
    assert _refused(UploadFormat.DICOM_ZIP, archive) is ErrorCode.NO_IMAGE_DATA


# ---------------------------------------------------------------- NIfTI


@pytest.mark.parametrize("version", [1, 2])
def test_nifti_text_fields_and_extensions_are_dropped(version: int) -> None:
    upload = synthetic.nifti(version=version)
    assert b"SYNTHETIC" in upload  # the test file really carries them
    cleaned = clean_upload(UploadFormat.NIFTI, upload)
    assert cleaned.input_type is InputType.VOLUME_3D
    image = _load(cleaned)
    expected = np.arange(6 * 7 * 5, dtype=np.float32).reshape(6, 7, 5)
    assert np.array_equal(np.asarray(image.dataobj), expected)
    assert np.allclose(image.header.get_zooms(), (1.0, 1.0, 2.0))


def test_nifti_is_turned_to_ras() -> None:
    flipped = np.diag([-1.0, 1.0, 2.0, 1.0])  # LAS: first axis runs right-to-left
    cleaned = clean_upload(UploadFormat.NIFTI, synthetic.nifti(affine=flipped, secrets=False))
    image = _load(cleaned)
    assert np.all(np.diag(image.affine)[:3] > 0)
    expected = np.arange(6 * 7 * 5, dtype=np.float32).reshape(6, 7, 5)[::-1]
    assert np.array_equal(np.asarray(image.dataobj), expected)
    # The analyzer sees exactly the stored voxels (RAS+, so "left" means the same everywhere),
    # with the voxel size from the affine (1 x 1 x 2 mm), and masks share the stored grid.
    assert np.array_equal(cleaned.analysis_input.pixels, expected)
    assert cleaned.analysis_input.input_type is InputType.VOLUME_3D
    assert cleaned.analysis_input.voxel_volume_mm3 == pytest.approx(2.0)
    assert np.allclose(cleaned.affine, image.affine)


@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize(
    ("codes", "missing"), [((0, 0), True), ((1, 0), False), ((0, 1), False), ((1, 1), False)]
)
def test_a_nifti_without_orientation_codes_is_marked(
    codes: tuple[int, int], missing: bool, version: int
) -> None:
    upload = synthetic.nifti(codes=codes, version=version)
    cleaned = clean_upload(UploadFormat.NIFTI, upload)
    assert cleaned.orientation_missing is missing
    assert _codes(cleaned.image) == ((0, 0) if missing else (1, 1))
    assert clean_upload(UploadFormat.NIFTI_GZ, synthetic.gz(upload)).orientation_missing is missing


def test_only_the_qform_also_turns_the_volume() -> None:
    flipped = np.diag([-1.0, 1.0, 2.0, 1.0])
    upload = synthetic.nifti(affine=flipped, codes=(1, 0), secrets=False)
    expected = np.arange(6 * 7 * 5, dtype=np.float32).reshape(6, 7, 5)[::-1]
    cleaned = clean_upload(UploadFormat.NIFTI, upload)
    assert np.array_equal(cleaned.analysis_input.pixels, expected)


def test_nifti_gz_and_2d_and_4d_with_one_time_point() -> None:
    assert clean_upload(UploadFormat.NIFTI_GZ, synthetic.gz(synthetic.nifti())).input_type is (
        InputType.VOLUME_3D
    )
    assert clean_upload(UploadFormat.NIFTI, synthetic.nifti((6, 7))).input_type is (
        InputType.IMAGE_2D
    )
    assert clean_upload(UploadFormat.NIFTI, synthetic.nifti((6, 7, 1))).input_type is (
        InputType.IMAGE_2D
    )
    assert clean_upload(UploadFormat.NIFTI, synthetic.nifti((6, 7, 5, 1))).input_type is (
        InputType.VOLUME_3D
    )


def test_nifti_shape_refusals(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _refused(UploadFormat.NIFTI, synthetic.nifti((6, 7, 5, 3))) is (
        ErrorCode.UNSUPPORTED_SHAPE
    )
    monkeypatch.setattr(limits, "MAX_VOLUME_VOXELS", 100)
    assert _refused(UploadFormat.NIFTI, synthetic.nifti()) is ErrorCode.VOLUME_TOO_LARGE


def test_nifti_header_claiming_a_huge_volume_is_refused_before_reading() -> None:
    upload = bytearray(synthetic.nifti(secrets=False))
    # dim[1..3] are int16 at byte 42: claim 1000 x 1000 x 1000.
    upload[42:48] = np.array([1000, 1000, 1000], dtype="<i2").tobytes()
    assert _refused(UploadFormat.NIFTI, bytes(upload)) is ErrorCode.VOLUME_TOO_LARGE


@pytest.mark.parametrize(
    "data",
    [
        synthetic.nifti()[:400],  # voxels cut off
        b"\x5c\x01\x00\x00" + bytes(100),  # NIfTI size, nothing else
    ],
)
def test_damaged_nifti_is_unreadable(data: bytes) -> None:
    assert _refused(UploadFormat.NIFTI, data) is ErrorCode.UNREADABLE


def test_gzip_limits() -> None:
    # About 200:1 or more, and past the size up to which any ratio is allowed (D181).
    bomb = gzip.compress(bytes(limits.GZIP_ANY_RATIO_BYTES + 1), compresslevel=1)
    assert len(bomb) * limits.MAX_COMPRESSION_RATIO < limits.GZIP_ANY_RATIO_BYTES
    assert _refused(UploadFormat.NIFTI_GZ, bomb) is ErrorCode.ARCHIVE_COMPRESSION
    good = synthetic.gz(synthetic.nifti())
    assert _refused(UploadFormat.NIFTI_GZ, good[:-12]) is ErrorCode.UNREADABLE  # cut off
    assert _refused(UploadFormat.NIFTI_GZ, good + good) is ErrorCode.UNREADABLE  # two members
    assert _refused(UploadFormat.NIFTI_GZ, synthetic.gz(b"not a nifti" * 20)) is (
        ErrorCode.UNREADABLE
    )


def test_gzip_total_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "MAX_UNPACKED_BYTES", 1000)
    data = synthetic.gz(np.random.default_rng(1).bytes(3000))  # incompressible: ratio ~1
    with pytest.raises(ParseError) as info:
        gunzip_limited(data)
    assert info.value.code is ErrorCode.ARCHIVE_TOO_LARGE


# ---------------------------------------------------------------- PNG and JPEG


def _png_out(cleaned: Cleaned) -> Image.Image:
    assert cleaned.image_format is ImageFormat.PNG
    _no_identifying_bytes(cleaned.image)
    image = Image.open(io.BytesIO(cleaned.image))
    assert image.format == "PNG"
    assert image.mode == "L"
    assert image.info == {} or set(image.info) <= {"dpi"}  # no text, exif or icc
    assert not image.getexif()
    return image


def test_png_metadata_is_dropped_and_pixels_kept() -> None:
    upload = synthetic.png()
    assert b"SYNTHETIC" in upload
    cleaned = clean_upload(UploadFormat.PNG, upload)
    assert cleaned.input_type is InputType.IMAGE_2D
    assert cleaned.burned_in_text is True  # always for PNG/JPEG
    image = _png_out(cleaned)
    assert image.size == (16, 12)
    assert np.array_equal(np.asarray(image), synthetic.png_pixels((16, 12)))
    # The analyzer gets the same pixels, as (rows, columns, 1) with no physical size.
    assert cleaned.analysis_input.pixels.shape == (12, 16, 1)
    assert np.array_equal(cleaned.analysis_input.pixels[:, :, 0], synthetic.png_pixels((16, 12)))
    assert cleaned.analysis_input.voxel_volume_mm3 is None


def test_jpeg_becomes_a_clean_png_with_exif_orientation_applied() -> None:
    upload = synthetic.jpeg(size=(16, 12), orientation=6)  # "rotate 90 degrees"
    assert b"SYNTHETIC" in upload
    image = _png_out(clean_upload(UploadFormat.JPEG, upload))
    assert image.size == (12, 16)


@pytest.mark.parametrize("mode", ["I;16", "RGB", "RGBA", "P"])
def test_other_png_modes_become_greyscale(mode: str) -> None:
    image = _png_out(clean_upload(UploadFormat.PNG, synthetic.png(mode=mode, metadata=False)))
    assert image.size == (16, 12)


@pytest.mark.parametrize(("width", "height"), [(20000, 10), (10, 9000), (7000, 7000)])
def test_image_size_is_checked_before_decoding(width: int, height: int) -> None:
    upload = synthetic.png_header_claiming(width, height)
    assert _refused(UploadFormat.PNG, upload) is ErrorCode.IMAGE_TOO_LARGE


def test_damaged_images_are_unreadable() -> None:
    assert _refused(UploadFormat.PNG, synthetic.png()[:60]) is ErrorCode.UNREADABLE
    assert _refused(UploadFormat.JPEG, synthetic.jpeg()[:100]) is ErrorCode.UNREADABLE
    # Magic bytes said PNG, but it is a JPEG: the format must match what was detected.
    assert _refused(UploadFormat.PNG, synthetic.jpeg()) is ErrorCode.UNREADABLE


def test_stored_image_format_follows_the_upload_format() -> None:
    assert image_format_for(UploadFormat.PNG) is ImageFormat.PNG
    assert image_format_for(UploadFormat.JPEG) is ImageFormat.PNG
    for fmt in (
        UploadFormat.DICOM,
        UploadFormat.DICOM_ZIP,
        UploadFormat.NIFTI,
        UploadFormat.NIFTI_GZ,
    ):
        assert image_format_for(fmt) is ImageFormat.NIFTI_GZ


# ---------------------------------------------------------------- 3D studies (D177)


def _affine_with(shift: float) -> npt.NDArray[np.float64]:
    affine = np.diag([1.0, 1.0, 2.0, 1.0])
    affine[:3, 3] += shift
    return affine


@pytest.mark.parametrize(
    ("shift", "same"),
    [(0.0, True), (GRID_ORIGIN_TOLERANCE_MM / 2, True), (GRID_ORIGIN_TOLERANCE_MM * 2, False)],
)
def test_study_files_may_differ_in_float_precision_only(shift: float, same: bool) -> None:
    t1c = (UploadFormat.NIFTI, synthetic.nifti())
    t2 = (UploadFormat.NIFTI, synthetic.nifti(offset=1000.0, affine=_affine_with(shift)))
    if not same:
        with pytest.raises(ParseError) as refused:
            clean_study(t1c, t2)
        assert refused.value.code is ErrorCode.STUDY_DIFFERENT_GRID
        return
    study = clean_study(t1c, t2)
    t1c_image = nib.Nifti1Image.from_bytes(gzip.decompress(study.t1c_image))
    assert study.t2_image is not None
    t2_image = nib.Nifti1Image.from_bytes(gzip.decompress(study.t2_image))
    assert np.array_equal(t2_image.affine, t1c_image.affine)  # written on exactly one grid
    assert t2_image.shape == t1c_image.shape
    assert study.match_checked is False
    for image in (study.t1c_image, study.t2_image):
        assert [v for v in IDENTIFYING if v in gzip.decompress(image)] == []


@pytest.mark.parametrize("value", [0.0, 7.0])
def test_an_empty_t2_is_accepted_and_given_to_the_models_as_zeros(value: float) -> None:
    t1c, _ = synthetic.study_niftis()
    study = clean_study(
        (UploadFormat.NIFTI_GZ, t1c), (UploadFormat.NIFTI_GZ, synthetic.empty_t2(value=value))
    )
    assert study.t2_empty is True
    assert study.t2_voxels.shape == study.t1c.pixels.shape
    assert not study.t2_voxels.any()
    assert study.t2_image is not None  # kept as uploaded
    stored = nib.Nifti1Image.from_bytes(gzip.decompress(study.t2_image))
    assert set(np.unique(np.asarray(stored.dataobj)).tolist()) == {value}


def test_a_t2_with_one_different_voxel_is_not_empty() -> None:
    t1c, t2 = synthetic.study_niftis()
    study = clean_study((UploadFormat.NIFTI_GZ, t1c), (UploadFormat.NIFTI_GZ, t2))
    assert study.t2_empty is False
    assert study.t2_voxels.any()


def test_a_study_without_a_t2_is_the_t1c_and_zeros() -> None:
    t1c, t2 = synthetic.study_niftis()
    alone = clean_study((UploadFormat.NIFTI_GZ, t1c), None)
    both = clean_study((UploadFormat.NIFTI_GZ, t1c), (UploadFormat.NIFTI_GZ, t2))
    assert alone.t2_image is None
    assert alone.match_checked is None  # nothing to match
    assert alone.t2_empty is False
    assert not alone.t2_voxels.any()
    assert alone.t2_voxels.shape == alone.t1c.pixels.shape
    assert alone.t1c_image == both.t1c_image
    assert np.array_equal(alone.t1c.pixels, both.t1c.pixels)
    assert np.array_equal(alone.affine, both.affine)


def test_a_slice_is_no_study_without_a_t2_either() -> None:
    one_slice = synthetic.series_zip([synthetic.dicom_slice()])
    with pytest.raises(ParseError) as refused:
        clean_study((UploadFormat.DICOM_ZIP, one_slice), None)
    assert refused.value.code is ErrorCode.STUDY_NOT_3D


@pytest.mark.parametrize("field", ["patient_id", "study_uid", "frame_uid"])
def test_a_series_that_mixes_patients_or_studies_is_not_one_series(field: str) -> None:
    files = synthetic.dicom_series(4)
    other = "1.2.3.999"
    if field == "patient_id":
        files[2] = synthetic.dicom_slice(index=2, patient_id=other)
    elif field == "study_uid":
        files[2] = synthetic.dicom_slice(index=2, study_uid=other)
    else:
        files[2] = synthetic.dicom_slice(index=2, frame_uid=other)
    with pytest.raises(ParseError) as refused:
        volume_from_dicom(files)
    several = field == "patient_id"  # D244
    assert refused.value.code is (ErrorCode.SEVERAL_CASES if several else ErrorCode.MULTIPLE_SERIES)


def test_a_dicom_series_keeps_its_identity_only_in_memory() -> None:
    volume = volume_from_dicom(synthetic.dicom_series(4))
    assert volume.identity is not None
    assert (volume.identity.patient, volume.identity.study, volume.identity.frame) == (
        synthetic.PATIENT_ID,
        synthetic.STUDY_UID,
        synthetic.FRAME_UID,
    )
