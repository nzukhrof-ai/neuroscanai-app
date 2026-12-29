"""What the scan API shows of a real 3D result and of a scan in progress (D178)."""

from __future__ import annotations

import pytest

from app.models import Analysis, Scan, ScanStatus
from app.schemas.scans import (
    GPU_OUT_OF_MEMORY_NOTICE,
    NO_T2_LOCATION_NOTICE,
    NOT_ALIGNED_NOTICE,
    NOT_ATLAS_GRID_NOTICE,
    POSITION_NOT_EXACT_NOTICE,
    analyzer_out,
    progress_text,
)

FILE = {"model": "seg3d", "version": "1", "file": "fold_0.pth", "sha256": "0" * 64}


def details(**changes: object) -> dict[str, object]:
    stored: dict[str, object] = {
        "analyzer": "nnunet3d-cls3d-v1",
        "files": [FILE],
        "segmentation": {
            "setting": "B",
            "description": "2 folds, left-right mirroring",
            "folds": [0, 1],
            "mirroring_axes": [2],
            "device": "cpu",
            "note": None,
            "seconds": 355.0,
            "max_whole_tumor_probability": 0.99,
        },
        "volumes": {"tumor_core_ml": 44.3, "whole_tumor_ml": 57.6},
        "location": {"verified": True, "reason": None},
        "classifier": {
            "probabilities": {"glioma": 0.62, "meningioma": 0.08, "pituitary": 0.30},
            "calibrated": False,
        },
        "gate": None,
    }
    return stored | changes


def test_a_3d_result_shows_its_setting_and_both_volumes() -> None:
    out = analyzer_out(Analysis(model_name="nnunet3d-cls3d-v1", model_details=details()))
    assert out.mock is False
    assert out.gate is None
    assert out.segmentation is not None
    assert (out.segmentation.setting, out.segmentation.device) == ("B", "cpu")
    assert out.segmentation.note is None
    assert out.volumes is not None
    assert (out.volumes.tumor_core_ml, out.volumes.whole_tumor_ml) == (44.3, 57.6)
    assert out.location_note is None


def test_the_classes_come_most_likely_first_and_say_whether_they_are_calibrated() -> None:
    out = analyzer_out(Analysis(model_name="nnunet3d-cls3d-v1", model_details=details()))
    assert [(c.label.value, c.probability) for c in out.classes] == [
        ("glioma", 0.62),
        ("pituitary", 0.30),
        ("meningioma", 0.08),
    ]
    assert out.calibrated is False
    # The 2D models store the temperature they were calibrated with (D153). A result from before
    # the outline (D185): its cls4 classes stay as they were.
    two_d = {"temperature": 0.611, "probabilities": {"no_tumor": 0.9, "glioma": 0.1}}
    out = analyzer_out(
        Analysis(
            model_name="gate2-cls4-v1",
            model_details={"files": [FILE], "gate": None, "classifier": two_d},
        )
    )
    assert [c.label.value for c in out.classes] == ["no_tumor", "glioma"]
    assert out.calibrated is True


def test_without_a_classifier_there_are_no_classes() -> None:
    """A 3D scan without a tumor: the classifier does not run (D178)."""
    out = analyzer_out(
        Analysis(model_name="nnunet3d-cls3d-v1", model_details=details(classifier=None))
    )
    assert out.classes == []
    assert out.calibrated is None


def test_a_gpu_out_of_memory_rerun_is_shown_in_words() -> None:
    stored = details()
    segmentation = dict(stored["segmentation"])  # type: ignore[call-overload]
    segmentation["note"] = "gpu_out_of_memory"
    out = analyzer_out(
        Analysis(model_name="nnunet3d-cls3d-v1", model_details=details(segmentation=segmentation))
    )
    assert out.segmentation is not None
    assert out.segmentation.note == GPU_OUT_OF_MEMORY_NOTICE


@pytest.mark.parametrize(
    ("reason", "note"),
    [
        ("not_atlas_grid", NOT_ATLAS_GRID_NOTICE),  # results from before D240
        ("not_aligned", NOT_ALIGNED_NOTICE),
        ("position_not_exact", POSITION_NOT_EXACT_NOTICE),
        ("no_t2", NO_T2_LOCATION_NOTICE),
        ("orientation_missing", None),
        (None, None),
    ],
)
def test_why_a_3d_result_has_no_location(reason: str | None, note: str | None) -> None:
    location = {"verified": reason is None, "reason": reason}
    out = analyzer_out(
        Analysis(model_name="nnunet3d-cls3d-v1", model_details=details(location=location))
    )
    assert out.location_note == note  # a missing orientation has its own warning


@pytest.mark.parametrize(
    ("status", "step", "text"),
    [
        (ScanStatus.PROCESSING, "checking_files", "Checking the files"),
        (ScanStatus.PROCESSING, "segmenting", "Segmenting: outlining the tumor"),
        (ScanStatus.PROCESSING, "classifying", "Classifying the tumor type"),
        (ScanStatus.PROCESSING, "measuring", "Measuring side, regions and volume"),
        (ScanStatus.PROCESSING, "something else", None),
        (ScanStatus.PROCESSING, None, None),
        (ScanStatus.DONE, "measuring", None),  # only while processing
    ],
)
def test_the_progress_text(status: ScanStatus, step: str | None, text: str | None) -> None:
    assert progress_text(Scan(status=status, progress_step=step)) == text
