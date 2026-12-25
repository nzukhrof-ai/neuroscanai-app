"""The sample files for trying the app are accepted and show what the README says they show."""

import pytest

from app.inference.contract import Hemisphere, TumorLabel
from app.inference.mock import MockAnalyzer
from app.models import InputType, UploadFormat
from app.worker.parsing.clean import clean_study, clean_upload
from tests.make_samples import samples


@pytest.fixture(scope="module")
def files() -> dict[str, bytes]:
    return samples()


@pytest.mark.parametrize(
    ("name", "upload_format", "input_type", "orientation_missing"),
    [
        ("head.png", UploadFormat.PNG, InputType.IMAGE_2D, False),
        ("head-series.zip", UploadFormat.DICOM_ZIP, InputType.VOLUME_3D, False),
        ("head-no-orientation.nii.gz", UploadFormat.NIFTI_GZ, InputType.VOLUME_3D, True),
    ],
)
def test_samples_with_a_tumor(
    files: dict[str, bytes],
    name: str,
    upload_format: UploadFormat,
    input_type: InputType,
    orientation_missing: bool,
) -> None:
    cleaned = clean_upload(upload_format, files[name])
    assert (cleaned.input_type, cleaned.orientation_missing) == (input_type, orientation_missing)
    finding = MockAnalyzer().analyze(cleaned.analysis_input).finding
    assert finding.label not in (None, TumorLabel.NO_TUMOR)
    if name == "head-series.zip":  # so that left and right can be compared in the viewer
        assert finding.hemisphere in (Hemisphere.LEFT, Hemisphere.RIGHT)


@pytest.mark.parametrize(
    ("upload_format", "t1c", "t2"),
    [
        (UploadFormat.DICOM_ZIP, "head-series.zip", "head-series-t2.zip"),
        (
            UploadFormat.NIFTI_GZ,
            "head-no-orientation.nii.gz",
            "head-no-orientation-t2.nii.gz",
        ),
    ],
)
def test_each_volume_has_a_t2_of_the_same_examination(
    files: dict[str, bytes], upload_format: UploadFormat, t1c: str, t2: str
) -> None:
    study = clean_study((upload_format, files[t1c]), (upload_format, files[t2]))
    assert not study.t2_empty


def test_the_blank_sample_is_refused(files: dict[str, bytes]) -> None:
    cleaned = clean_upload(UploadFormat.PNG, files["blank.png"])
    assert MockAnalyzer().analyze(cleaned.analysis_input).finding.is_brain_mri is False
