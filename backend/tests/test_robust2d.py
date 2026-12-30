"""The 2D models behind ROBUST_2D_PREPROCESS=on (D258), the models themselves replaced: what is done
to the picture and the result."""

import dataclasses

import numpy as np
import pytest
from scipy import ndimage

from app.inference.contract import Finding, TumorLabel
from app.inference.real2d import robust
from app.inference.real2d.canonical import canonicalise
from app.inference.real2d.predict import Real2dResult, Refusal
from app.inference.real2d.slices import U8Image
from tests.test_canonical import head, turned

TUMOR = Finding(is_brain_mri=True, label=TumorLabel.GLIOMA, confidence=0.9)


def answer(finding: Finding | None, with_mask: bool = True) -> Real2dResult:
    details = {
        "gate": {"probability": 0.999, "threshold": 0.9975},
        "outline": {"area_percent": 9.0, "pieces": 1} if with_mask else None,
        "processing": {"device": "cpu", "steps": [{"step": "mri_check", "seconds": 0.1}]},
    }
    return Real2dResult(finding, details)


def run(
    monkeypatch: pytest.MonkeyPatch, picture: U8Image, result: Real2dResult, spot: bool = True
) -> tuple[Real2dResult, U8Image, list[U8Image]]:
    given: list[U8Image] = []

    def analyze(_: object, seen: U8Image) -> Real2dResult:
        given.append(seen)
        mask = np.zeros_like(seen)
        mask[200:240, 300:340] = 1
        return dataclasses.replace(result, mask=mask) if spot else result

    monkeypatch.setattr(robust, "analyze_picture", analyze)
    out, seen = robust.analyze_any_picture(None, picture)  # type: ignore[arg-type]
    return out, seen, given


def test_a_picture_in_the_training_form_gives_the_same_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = head()
    out, seen, given = run(monkeypatch, picture, answer(TUMOR))
    assert given[0] is picture and seen is picture
    assert out.finding == TUMOR
    assert out.details["outline"]["area_percent"] == 9.0
    assert out.mask is not None and out.mask[210, 310] == 1
    assert out.details["canonical"]["changed"] is False
    steps = [s["step"] for s in out.details["processing"]["steps"]]
    assert steps == ["prepare_image", "mri_check"]


def test_the_outline_and_its_share_belong_to_the_uploaded_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    picture = np.pad(turned(head(), 25), ((0, 0), (0, 300)))
    out, seen, given = run(monkeypatch, picture, answer(TUMOR))
    assert np.array_equal(given[0], canonicalise(picture).picture) and seen is given[0]
    assert out.mask is not None and out.mask.shape == picture.shape
    assert out.details["outline"]["area_percent"] == pytest.approx(100 * out.mask.mean())
    assert out.finding == TUMOR  # nothing else about the finding is changed


@pytest.mark.parametrize("label", [TumorLabel.GLIOMA, TumorLabel.NO_TUMOR])
def test_what_does_not_look_axial_is_always_uncertain(
    monkeypatch: pytest.MonkeyPatch, label: TumorLabel
) -> None:
    finding = Finding(is_brain_mri=True, label=label, confidence=0.99)
    blank = np.zeros((300, 300), np.uint8)  # no head: the view is unknown
    out, _, _ = run(monkeypatch, blank, answer(finding, with_mask=False), spot=False)
    assert out.finding is not None and out.finding.always_uncertain
    assert (out.finding.label, out.finding.confidence) == (label, 0.99)


def test_a_skull_stripped_upload_is_refused_whatever_the_conversion_made_of_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Brain right up to the edge, on black: no dark skull ring.
    bare = np.where(ndimage.binary_fill_holes(head() > 60), 120, 0).astype(np.uint8)
    bare = np.pad(bare, ((0, 0), (0, 600)))
    assert canonicalise(bare).changed
    out, seen, _ = run(monkeypatch, bare, answer(TUMOR))
    assert (out.finding, out.mask, out.refusal) == (None, None, Refusal.SKULL_STRIPPED)
    assert out.details["skull_check"]["skull_stripped"] is True
    assert seen.shape == (512, 512)


def test_a_refusal_stays_a_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    blank = np.zeros((300, 300), np.uint8)
    no_brain = answer(Finding(is_brain_mri=False), with_mask=False)
    out, _, _ = run(monkeypatch, blank, no_brain, spot=False)
    assert out.finding == Finding(is_brain_mri=False)
    refused = dataclasses.replace(answer(None, False), refusal=Refusal.SKULL_STRIPPED)
    out, _, _ = run(monkeypatch, blank, refused, spot=False)
    assert (out.finding, out.refusal) == (None, Refusal.SKULL_STRIPPED)
