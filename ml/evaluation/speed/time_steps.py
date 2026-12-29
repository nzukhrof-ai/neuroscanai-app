"""How long every step of one 2D and one 3D analysis takes on this computer (D241).

Runs the app's own code with the checked models, as the worker does, and prints times and results.
Nothing is stored and no database is needed. The scans stay where they are: never copy them into the
repository. Stop the worker first, or both compete for the memory.

From backend/ (PowerShell; on a GPU computer set $env:UV_NO_SYNC="1" first, see the README):
    uv run python ..\\ml\\evaluation\\speed\\time_steps.py `
        --image <picture.jpg> --study <case folder> `
        [--device auto|cuda|cpu] [--mirroring auto|on|off] [--no-report]

<case folder> holds two files ending in _0000.nii.gz (T1C) and _0001.nii.gz (T2). Without --device
and --mirroring the settings in .env are used.
"""

import argparse
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))

import torch
from app.cgvm.checker import CgvmReportChecker
from app.cgvm.placement import Placement
from app.core.config import Settings, get_settings
from app.inference.contract import Finding, build_facts_card
from app.models import InputType, UploadFormat
from app.reports.build import build_report
from app.reports.interfaces import MaskFile, ReportWriter
from app.reports.llm_writer import LlmReportWriter
from app.reports.registry import make_writer
from app.worker.parsing.volume import nifti_gz

T = TypeVar("T")
ToReport = tuple[InputType, Finding, MaskFile | None, bool]
rows: list[tuple[str, str, float]] = []


def timed(part: str, step: str, work: Callable[[], T]) -> T:
    started = time.perf_counter()
    result = work()
    rows.append((part, step, time.perf_counter() - started))
    return result


def add_steps(part: str, details: dict) -> None:  # type: ignore[type-arg]
    rows.extend((part, s["step"], s["seconds"]) for s in details["processing"]["steps"])


def image(path: Path, settings: Settings) -> ToReport | None:
    from app.inference.real2d import loading
    from app.inference.real2d.predict import analyze_picture
    from app.worker.parsing.images import clean_image

    kind = "PNG" if path.suffix.lower() == ".png" else "JPEG"
    paths = loading.ModelPaths(
        settings.gate2_model_dir,
        settings.cls4_model_dir,
        settings.seg2d_model_path,
        settings.cls2d_crop_model_dir,
    )
    models = timed("2D", "load models (once)", lambda: loading.load_models(paths))
    picture = timed(
        "2D", "reading file", lambda: clean_image(path.read_bytes(), expected_format=kind)
    )  # fmt: skip
    result = analyze_picture(models, picture.pixels)
    add_steps("2D", result.details)
    finding = result.finding
    print("2D result:", result.refusal or (finding and finding.label))
    if finding is None or not finding.is_brain_mri:
        return None
    return InputType.IMAGE_2D, finding, None, False


def study(folder: Path, settings: Settings, device: str, mirroring: str) -> ToReport:
    from app.inference.real3d import predict
    from app.inference.real3d.loading import (
        load_brain_mask,
        load_classifier,
        load_segmentation,
    )
    from app.worker.parsing.clean import clean_study

    files = [next(folder.glob(f"*_000{k}.nii.gz")).read_bytes() for k in (0, 1)]
    models = timed(
        "3D",
        "load models (once)",
        lambda: predict.Models(
            load_segmentation(settings.seg3d_model_dir),
            load_classifier(settings.cls3d_model_dir),
            load_brain_mask(settings.hdbet_model_dir),
        ),
    )
    clean = timed(
        "3D",
        "reading files",
        lambda: clean_study(
            (UploadFormat.NIFTI_GZ, files[0]), (UploadFormat.NIFTI_GZ, files[1])
        ),
    )
    on_gpu = torch.cuda.is_available() and device != "cpu"
    if on_gpu:
        torch.cuda.reset_peak_memory_stats()
    result = predict.analyze_study(
        models, clean.t1c.pixels, clean.t2_voxels, clean.affine, clean.orientation_known,
        options=predict.Options(device, mirroring),
    )  # fmt: skip
    details = result.details
    add_steps("3D", details)
    seg, location = details["segmentation"], details["location"] or {}
    print(f"3D result: {result.finding.label}, {details['volumes']}")
    print(
        f"  side {result.finding.hemisphere}, {[r.value for r in result.finding.regions]}"
    )
    print(f"  outline on {seg['device']}, {seg['description']}, note: {seg['note']}")
    print(
        f"  brain mask {details['brain_mask']}; alignment {location.get('alignment')}"
    )
    if on_gpu:
        used = torch.cuda.max_memory_allocated() / 2**30
        print(f"  most GPU memory used by the 3D models: {used:.1f} GB")
    mask = None
    if result.labels.any():
        packed = nifti_gz(
            result.labels, clean.affine, orientation_known=clean.orientation_known
        )
        stored = location.get("placement")
        mask = MaskFile(
            path=Path("memory"),
            read=lambda: packed,
            labels="dataset501",
            placement=Placement.from_json(stored) if stored else None,
            misplaced=location.get("misplaced") is True,
        )
    return InputType.VOLUME_3D, result.finding, mask, not clean.orientation_known


def report(writer: ReportWriter, about: ToReport, threshold: float) -> None:
    input_type, finding, mask, no_orientation = about
    facts = build_facts_card(
        input_type,
        finding,
        mask_id=uuid.uuid4() if mask else None,
        uncertain_threshold=threshold,
        orientation_missing=no_orientation,
    )
    if isinstance(writer, LlmReportWriter):
        timed("report", "load language model", writer.warm)
    marks = [time.perf_counter()]
    stored = build_report(
        writer,
        CgvmReportChecker(),
        facts,
        mask,
        on_checking=lambda: marks.append(time.perf_counter()),
    )
    marks.append(time.perf_counter())
    rows.append(("report", "write report", marks[1] - marks[0]))
    rows.append(("report", "claim check", marks[2] - marks[1]))
    where = writer.runtime().get("device")
    print(f"Report: fixed sentences used: {stored.fallback or 'no'}; model on: {where}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", type=Path)
    ap.add_argument("--study", type=Path)
    ap.add_argument("--device", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--mirroring", choices=["auto", "on", "off"])
    ap.add_argument("--no-report", action="store_true")
    args = ap.parse_args()
    if not args.image and not args.study:
        ap.error("give --image, --study or both")
    settings = get_settings()
    torch.set_num_threads(4)  # as the worker's processes
    print(f"PyTorch {torch.__version__}, GPU usable: {torch.cuda.is_available()}")
    if torch.cuda.is_available():
        card = torch.cuda.get_device_properties(0)
        print(f"GPU: {card.name}, {card.total_memory / 2**30:.1f} GB")
    writer = make_writer(settings)
    if isinstance(writer, LlmReportWriter):
        writer.release()  # as the worker does before a 3D study

    about = image(args.image, settings) if args.image else None
    if args.study:
        about = study(
            args.study,
            settings,
            args.device or settings.inference_device,
            args.mirroring or settings.inference_mirroring,
        )
    if about and not args.no_report:
        report(writer, about, settings.uncertain_threshold)

    print(f"\n{'part':8}{'step':24}{'seconds':>9}")
    for part, step, seconds in rows:
        print(f"{part:8}{step:24}{seconds:9.1f}")


if __name__ == "__main__":
    main()
