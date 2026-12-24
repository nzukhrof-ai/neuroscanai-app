"""How long the nnU-Net 3D segmentation takes on this computer (M-3D step 1, D171).

Runs the app's checked loader (backend/app/inference/real3d/loading.py) and nnU-Net's own
sliding-window prediction on one case, with several settings, fastest first, and prints for each:
seconds, peak memory of the process, whole-tumor and tumor-core volume, Dice against the case's
label when it has one, and Dice against the full setting (2 folds, mirroring on all 3 axes, as in
nnU-Net's validation).

Numbers only are printed; nothing is written. The case stays outside the repository.

Run from backend/ (PowerShell):
    uv run python ..\\ml\\evaluation\\seg3d\\time_inference.py `
        --t1c <t1c.nii.gz> --t2 <t2.nii.gz> [--label <seg.nii.gz>] `
        [--scheme brats2023|dataset501] [--device cpu|cuda] [--threads 4] [--only A,B]

Settings (nnU-Net's data order is z, y, x, so left-right is mirroring axis 2):
    D  1 fold (fold 0), no mirroring
    C  2 folds, no mirroring
    B  2 folds, left-right mirroring only
    A  2 folds, mirroring on all 3 axes (nnU-Net's default and its validation setting)
"""

import argparse
import ctypes
import os
import sys
import time
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3] / "backend"
sys.path.insert(0, str(BACKEND))

import nibabel as nib
import numpy as np
import torch
from app.core.config import get_settings
from app.inference.real3d.loading import Segmentation, load_segmentation
from nibabel.orientations import io_orientation
from nnunetv2.inference.predict_from_raw_data import nnUNetPredictor

SETTINGS = {
    "D": ("1 fold, no mirroring", 1, ()),
    "C": ("2 folds, no mirroring", 2, ()),
    "B": ("2 folds, left-right mirroring", 2, (2,)),
    "A": ("2 folds, mirroring on 3 axes", 2, (0, 1, 2)),
}


def peak_memory_gb() -> float:
    """Peak working set of this process (Windows), or peak resident size (Linux)."""
    if sys.platform == "win32":

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel32, psapi = ctypes.windll.kernel32, ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = (
            ctypes.c_void_p
        )  # a 64-bit handle, not an int
        psapi.GetProcessMemoryInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(Counters),
            ctypes.c_ulong,
        ]
        psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        )
        return counters.PeakWorkingSetSize / 1e9
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6


def read_ras(path: Path) -> tuple[np.ndarray, tuple[float, ...]]:
    image = nib.load(path)
    image = image.as_reoriented(
        io_orientation(image.affine)
    )  # as NibabelIOWithReorient
    return np.asarray(image.dataobj, dtype=np.float32), tuple(
        float(z) for z in image.header.get_zooms()[:3]
    )


def dice(a: np.ndarray, b: np.ndarray) -> float:
    total = a.sum() + b.sum()
    return float("nan") if total == 0 else float(2 * np.logical_and(a, b).sum() / total)


def predictor_for(
    model: Segmentation, folds: int, axes: tuple[int, ...], device: torch.device
) -> nnUNetPredictor:
    predictor = nnUNetPredictor(
        tile_step_size=0.5,
        use_gaussian=True,
        use_mirroring=bool(axes),
        perform_everything_on_device=device.type == "cuda",
        device=device,
        verbose=False,
        allow_tqdm=False,
    )
    predictor.manual_initialization(
        model.network.to(device),
        model.plans_manager,
        model.configuration_manager,
        list(model.fold_weights[:folds]),
        model.dataset_json,
        model.trainer_name,
        axes or None,
    )
    return predictor


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--t1c", type=Path, required=True)
    parser.add_argument("--t2", type=Path, required=True)
    parser.add_argument("--label", type=Path)
    parser.add_argument(
        "--scheme", choices=["brats2023", "dataset501"], default="brats2023"
    )
    parser.add_argument("--model-dir", type=Path, default=None)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--only", default="D,C,B,A")
    args = parser.parse_args()

    torch.set_num_threads(args.threads)
    device = torch.device(args.device)
    started = time.perf_counter()
    model = load_segmentation(args.model_dir or get_settings().seg3d_model_dir)
    print(
        f"models checked and loaded in {time.perf_counter() - started:.1f} s; "
        f"peak memory {peak_memory_gb():.2f} GB",
        flush=True,
    )

    t1c, zooms = read_ras(args.t1c)
    t2, zooms2 = read_ras(args.t2)
    if t1c.shape != t2.shape or not np.allclose(zooms, zooms2):
        raise SystemExit("T1C and T2 are not on the same grid")
    data = np.stack(
        [t1c.transpose(2, 1, 0), t2.transpose(2, 1, 0)]
    )  # nnU-Net order: c, z, y, x
    properties = {"spacing": list(zooms[::-1])}
    voxel_ml = float(np.prod(zooms)) / 1000.0
    print(
        f"case: shape {t1c.shape}, voxel {zooms} mm; device {device}, {args.threads} threads; "
        f"cpu count {os.cpu_count()}",
        flush=True,
    )

    truth = None
    if args.label:
        label, _ = read_ras(args.label)
        label = np.rint(label).astype(np.int16)
        core = np.isin(label, (1, 3)) if args.scheme == "brats2023" else label == 1
        truth = (label > 0, core)

    results: dict[str, tuple[np.ndarray, np.ndarray]] = {}
    for key in [k.strip() for k in args.only.split(",")]:
        name, folds, axes = SETTINGS[key]
        predictor = predictor_for(model, folds, axes, device)
        t0 = time.perf_counter()
        seg = predictor.predict_single_npy_array(data, properties)
        seconds = time.perf_counter() - t0
        seg = np.asarray(seg).transpose(2, 1, 0)  # back to RAS x, y, z
        whole, core = seg > 0, seg == 1
        results[key] = (whole, core)
        line = (
            f"{key} {name}: {seconds:.1f} s ({seconds / 60:.1f} min); "
            f"peak memory {peak_memory_gb():.2f} GB; "
            f"whole tumor {whole.sum() * voxel_ml:.2f} mL, "
            f"tumor core {core.sum() * voxel_ml:.2f} mL; "
            f"labels {sorted(np.unique(seg).tolist())}"
        )
        if truth is not None:
            line += f"; Dice vs label WT {dice(whole, truth[0]):.3f} TC {dice(core, truth[1]):.3f}"
        print(line, flush=True)
    if "A" in results:
        for key, (whole, core) in results.items():
            if key != "A":
                print(
                    f"{key} vs A: Dice WT {dice(whole, results['A'][0]):.4f} "
                    f"TC {dice(core, results['A'][1]):.4f}",
                    flush=True,
                )


if __name__ == "__main__":
    main()
