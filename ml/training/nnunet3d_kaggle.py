# NeuroScanAI Phase 1, step 4 (3D segmentation): nnU-Net v2 on Kaggle.
# MODE = "preprocess": CPU notebook. Builds the nnU-Net dataset (links, no copies), plans and preprocesses,
#                      saves nnUNet_preprocessed to the output if it fits (so GPU time is not spent on it).
# MODE = "train":      GPU T4 x2 notebook. Trains two folds at once (one per GPU), stops itself before the
#                      12 h limit and saves checkpoints; the next run attaches this output and resumes.
# Inputs: download notebooks (brats_gli, brats_men), prep3d notebook, and (train) the preprocess notebook
#         and, when resuming, this notebook's own previous output.
MODE = globals().get("MODE", "preprocess")
FOLDS = globals().get("FOLDS", [0, 1])
HOURS = globals().get("HOURS", 11.0)          # wall-clock budget for training in this session
DATASET_ID, DATASET = 501, "Dataset501_NeuroScan3D"

import glob, json, os, shutil, subprocess, sys, time
from pathlib import Path
import pandas as pd

T0 = time.time()
def sh(cmd, **kw):
    print("$", cmd if isinstance(cmd, str) else " ".join(cmd), flush=True)
    return subprocess.run(cmd, shell=isinstance(cmd, str), check=True, **kw)

def find(name, kind="dir"):
    for depth in range(1, 7):
        for h in glob.glob("/kaggle/input/" + "*/" * depth + name):
            if (kind == "dir" and os.path.isdir(h)) or (kind == "file" and os.path.isfile(h)):
                return Path(h)
    return None

# ---------- 0. check every input first, so a missing one fails in seconds, not hours ----------
need = [("prep3d notebook output (notebookd42d619b52)", find("prep3d")),
        ("BraTS glioma download (notebook36e17d7bcf)", find("brats_gli")),
        ("BraTS meningioma download (notebook0d5e0280cb)", find("brats_men"))]
if MODE == "train":
    nparts = len({h for d in range(1, 8) for h in glob.glob("/kaggle/input/" + "*/" * d + f"nnUNet_preprocessed/{DATASET}") if os.path.isdir(h)})
    need.append(("BOTH preprocessed parts (notebookf708ef2b22 and notebookc8adef96e8), found %d" % nparts, nparts >= 2))
    try:
        import torch; ngpu = torch.cuda.device_count()
    except Exception:
        ngpu = 0
    if not os.environ.get("NSA_TEST"):
        need.append((f"GPU T4 x2 accelerator (found {ngpu} GPU)", ngpu >= len(FOLDS)))
missing = [m for m, ok in need if not ok]
if missing:
    raise SystemExit("MISSING INPUTS: " + "; ".join(missing))
print("inputs OK | mode", MODE, "| folds", FOLDS, flush=True)
if not os.environ.get("NSA_TEST"):
    sh([sys.executable, "-m", "pip", "install", "-q", "nnunetv2==2.8.1"])
RAW, PRE = Path("/kaggle/temp/nnUNet_raw"), Path("/kaggle/temp/nnUNet_preprocessed")
RES = Path("/kaggle/working/nnUNet_results")
for p in (RAW, PRE, RES): p.mkdir(parents=True, exist_ok=True)
os.environ.update(nnUNet_raw=str(RAW), nnUNet_preprocessed=str(PRE), nnUNet_results=str(RES),
                  nnUNet_compile="f")

# extra trainer: 250 epochs, checkpoint every 10 epochs (so a stopped session loses little)
import nnunetv2
tdir = Path(nnunetv2.__file__).parent / "training/nnUNetTrainer/variants/training_length"
(tdir / "nnUNetTrainer_NSA.py").write_text(
    "from nnunetv2.training.nnUNetTrainer.nnUNetTrainer import nnUNetTrainer\n"
    "import torch\n"
    "class nnUNetTrainer_NSA250(nnUNetTrainer):\n"
    "    def __init__(self, plans: dict, configuration: str, fold: int, dataset_json: dict, device: torch.device = torch.device('cuda')):\n"
    "        super().__init__(plans, configuration, fold, dataset_json, device)\n"
    "        self.num_epochs = 250\n"
    "        self.save_every = 10\n")

# ---------- build the raw dataset from links ----------
prep = find("prep3d")
assert prep, "attach the prep3d notebook output"
cases = pd.read_csv(prep / "cases.csv")
# audit (dup_3d): two pituitary scans were uploaded twice under different IDs (corr 0.9999998):
# PIT-124 = PIT-125 and PIT-2 = PIT-87. Keep one copy of each so no scan sits in two places.
EXCLUDE = globals().get("EXCLUDE", ["PIT_125", "PIT_87"])
cases = cases[~cases.case.isin(EXCLUDE)].reset_index(drop=True)
print("excluded duplicate scans:", EXCLUDE, flush=True)
roots = {ds: find(ds) for ds in ["brats_gli", "brats_men"]}

def resolve(p, ds):
    p = str(p)
    if p.startswith("prep3d/"): return prep / p[len("prep3d/"):]
    if os.path.exists(p): return Path(p)
    rel = p.split(f"/{ds}/", 1)[1]           # mount path changed: re-anchor on the dataset folder
    return roots[ds] / rel

D = RAW / DATASET
for sub in ["imagesTr", "labelsTr", "imagesTs", "labelsTs"]:
    (D / sub).mkdir(parents=True, exist_ok=True)
for r in cases.itertuples():
    tr = r.split == "trainval"
    idir, ldir = D / ("imagesTr" if tr else "imagesTs"), D / ("labelsTr" if tr else "labelsTs")
    for ch, col in [(0, "img0"), (1, "img1")]:
        dst = idir / f"{r.case}_{ch:04d}.nii.gz"
        if not dst.exists(): os.symlink(resolve(getattr(r, col), r.dataset), dst)
    dst = ldir / f"{r.case}.nii.gz"
    if not dst.exists(): os.symlink(prep / "labels" / f"{r.case}.nii.gz", dst)
n_tr = int((cases.split == "trainval").sum())
json.dump({
    "channel_names": {"0": "T1C", "1": "T2"},
    # region-based training: whole tumor = core + edema, and tumor core (the BraTS way)
    "labels": {"background": 0, "whole_tumor": [1, 2], "tumor_core": 1},
    "regions_class_order": [2, 1],
    "numTraining": n_tr, "file_ending": ".nii.gz",
    "overwrite_image_reader_writer": "NibabelIOWithReorient",
    "description": "NeuroScanAI: BraTS2023 GLI + MEN (FIX-V4) + pituitary (Pandit 2025), T1C+T2, labels 1 core 2 edema",
}, open(D / "dataset.json", "w"), indent=1)
print(f"dataset: {n_tr} train cases, {len(cases) - n_tr} locked test cases", flush=True)

# ---------- preprocess (or reuse saved) ----------
# preprocessed data can be saved in PARTS (Kaggle keeps at most ~20 GB per notebook output):
# each preprocess notebook keeps every case whose index % NPARTS == PART, plus all plan/json files.
PART, NPARTS = globals().get("PART", 0), globals().get("NPARTS", 2)
parts = sorted({Path(h) for d in range(1, 8) for h in glob.glob("/kaggle/input/" + "*/" * d + f"nnUNet_preprocessed/{DATASET}")
                if os.path.isdir(h)})
if MODE == "train" and parts:
    dst = PRE / DATASET; dst.mkdir(parents=True, exist_ok=True)
    for p in parts:                      # merge the parts by links (no copying)
        for f in p.rglob("*"):
            if f.is_file():
                t = dst / f.relative_to(p); t.parent.mkdir(parents=True, exist_ok=True)
                if not t.exists(): os.symlink(f, t)
    n = len(list((dst / "nnUNetPlans_3d_fullres").glob("*.pkl")))
    print(f"using saved preprocessed data from {len(parts)} part(s): {n} cases", flush=True)
    assert n >= n_tr, f"only {n} preprocessed cases for {n_tr} training cases: attach every preprocess part"
else:
    sh(f"nnUNetv2_plan_and_preprocess -d {DATASET_ID} -c 3d_fullres --verify_dataset_integrity -np 4")
    sp = json.load(open(prep / "splits_final.json"))
    sp = [{k: [c for c in v if c not in EXCLUDE] for k, v in f.items()} for f in sp]
    json.dump(sp, open(PRE / DATASET / "splits_final.json", "w"))

if MODE == "preprocess":
    src = PRE / DATASET; out = Path("/kaggle/working/nnUNet_preprocessed") / DATASET
    order = sorted(cases[cases.split == "trainval"].case)
    mine = {c for i, c in enumerate(order) if i % NPARTS == PART}
    size = 0
    for f in src.rglob("*"):
        if not f.is_file(): continue
        case = f.name.split(".")[0].removesuffix("_seg")
        if f.parent.name == "nnUNetPlans_3d_fullres" and case not in mine: continue   # another part's case
        if f.parent.name == "gt_segmentations" and case not in mine: continue
        t = out / f.relative_to(src); t.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(f, t); size += f.stat().st_size
    print(f"saved part {PART + 1} of {NPARTS}: {len(mine)} cases, {size/1e9:.1f} GB", flush=True)
    assert size < 19.5e9, "part too big: raise NPARTS"
    print(f"DONE preprocess in {time.time()-T0:.0f}s", flush=True)
    raise SystemExit

# ---------- train: resume from a previous run of this notebook if attached ----------
prev = find(f"nnUNet_results/{DATASET}")
if prev and not (RES / DATASET).exists():
    shutil.copytree(prev, RES / DATASET)
    print("resuming from", prev, flush=True)
budget = HOURS * 3600 - (time.time() - T0)
procs = []
for gpu, fold in enumerate(FOLDS):
    fdir = RES / DATASET / "nnUNetTrainer_NSA250__nnUNetPlans__3d_fullres" / f"fold_{fold}"
    if (fdir / "checkpoint_final.pth").exists():
        print(f"fold {fold} already finished", flush=True); continue
    resume = ["--c"] if (fdir / "checkpoint_latest.pth").exists() else []
    env = dict(os.environ, CUDA_VISIBLE_DEVICES=str(gpu), nnUNet_n_proc_DA="2")
    log = open(f"/kaggle/working/train_fold{fold}.log", "a")
    procs.append((fold, subprocess.Popen(["nnUNetv2_train", str(DATASET_ID), "3d_fullres", str(fold),
                                          "-tr", "nnUNetTrainer_NSA250"] + resume, env=env,
                                         stdout=log, stderr=subprocess.STDOUT)))
    print(f"fold {fold} on GPU {gpu} {'(resumed)' if resume else '(new)'}", flush=True)

while procs and time.time() - T0 < HOURS * 3600:
    time.sleep(600)
    for fold, p in procs:
        tail = open(f"/kaggle/working/train_fold{fold}.log").read().splitlines()[-3:]
        print(f"[{(time.time()-T0)/3600:.1f} h] fold {fold}: {' | '.join(tail)}", flush=True)
    if all(p.poll() is not None for _, p in procs): break
for fold, p in procs:
    if p.poll() is None:
        p.terminate(); p.wait(timeout=120)
        print(f"fold {fold}: stopped for time; resume next session (checkpoint every 10 epochs)", flush=True)
    else:
        print(f"fold {fold}: exit code {p.returncode}", flush=True)
# keep output small: drop per-case validation probabilities
for f in (RES / DATASET).rglob("*.npz"): f.unlink()
print(f"DONE train session in {(time.time()-T0)/3600:.2f} h", flush=True)
