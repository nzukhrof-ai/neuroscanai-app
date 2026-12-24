# NeuroScanAI Phase 1, step 4 (3D segmentation): nnU-Net v2 training on Google Colab (one T4 GPU).
# Same model and settings as the Kaggle script nnunet3d_kaggle.py: 3d_fullres, region-based (whole tumor, tumor core),
# T1C + T2, custom trainer 250 epochs with a checkpoint every 10 epochs, folds 0 and 1, the same splits.
# Data: the two preprocessed parts we already made on Kaggle (downloaded in the notebook's download cell).
# Results and checkpoints live in Google Drive, so a stopped session resumes where it stopped.
# Folds run one after another (one GPU).
import glob, json, os, subprocess, sys, time
from pathlib import Path

FOLDS = [0, 1]
DATASET_ID, DATASET = 501, "Dataset501_NeuroScan3D"
TRAINER = "nnUNetTrainer_NSA250"
INPUT = Path(os.environ.get("NSA_INPUT", "/content/input"))
RES = Path(os.environ.get("NSA_RESULTS", "/content/drive/MyDrive/NeuroScanAI/nnunet3d/nnUNet_results"))
PRE = Path(os.environ.get("NSA_PRE", "/content/nnUNet_preprocessed"))
RAW = Path(os.environ.get("NSA_RAW", "/content/nnUNet_raw"))
T0 = time.time()

# ---------- 0. check every input first ----------
parts = sorted({Path(h) for d in range(1, 8) for h in glob.glob(str(INPUT) + "/" + "*/" * d + f"nnUNet_preprocessed/{DATASET}")
                if os.path.isdir(h)})
missing = []
if len(parts) < 2:
    missing.append(f"BOTH preprocessed parts (download cell: notebookf708ef2b22 and notebookc8adef96e8), found {len(parts)}")
if not os.environ.get("NSA_TEST"):
    import torch
    if not torch.cuda.is_available():
        missing.append("a GPU (Runtime > Change runtime type > T4 GPU; this script refuses to train on CPU)")
if missing:
    raise SystemExit("MISSING INPUTS: " + "; ".join(missing))
for p in (PRE, RAW, RES): p.mkdir(parents=True, exist_ok=True)
os.environ.update(nnUNet_raw=str(RAW), nnUNet_preprocessed=str(PRE), nnUNet_results=str(RES),
                  nnUNet_compile="f", nnUNet_n_proc_DA=os.environ.get("nnUNet_n_proc_DA", str(max(2, (os.cpu_count() or 2) - 1))))
print("inputs OK:", [str(p) for p in parts], flush=True)

# ---------- 1. the custom trainer (identical to the Kaggle one) ----------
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

# ---------- 2. join the two parts by links (no copying) and check nothing is missing ----------
dst = PRE / DATASET; dst.mkdir(parents=True, exist_ok=True)
for p in parts:
    for f in p.rglob("*"):
        if f.is_file():
            t = dst / f.relative_to(p); t.parent.mkdir(parents=True, exist_ok=True)
            if not t.exists(): os.symlink(f, t)
splits = json.load(open(dst / "splits_final.json"))
need = set(splits[0]["train"]) | set(splits[0]["val"])
have = {f.name[:-4] for f in (dst / "nnUNetPlans_3d_fullres").glob("*.pkl")}
lack = sorted(need - have)
if lack:
    raise SystemExit(f"STOP: {len(lack)} training cases are missing from the preprocessed parts, e.g. {lack[:3]}")
print(f"preprocessed data: {len(have)} cases; {len(need)} in the cross-validation; folds {FOLDS}", flush=True)

# ---------- 3. train fold by fold, resuming from Drive ----------
for fold in FOLDS:
    fdir = RES / DATASET / f"{TRAINER}__nnUNetPlans__3d_fullres" / f"fold_{fold}"
    if (fdir / "checkpoint_final.pth").exists():
        print(f"fold {fold} already finished (in Drive), skipping", flush=True); continue
    latest = fdir / "checkpoint_latest.pth"
    if latest.exists():   # a session cut off while writing can leave a broken file: fall back to the best one
        try:
            import torch; torch.load(latest, map_location="cpu", weights_only=False)
        except Exception as e:
            print(f"fold {fold}: checkpoint_latest unreadable ({type(e).__name__}); using checkpoint_best", flush=True)
            latest.rename(latest.with_suffix(".broken"))
    resume = ["--c"] if any((fdir / n).exists() for n in ("checkpoint_latest.pth", "checkpoint_best.pth")) else []
    print(f"[{(time.time()-T0)/60:.0f} min] fold {fold} {'resumed' if resume else 'new'}", flush=True)
    log = fdir.parent / f"colab_fold{fold}.log"; log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a") as lf:
        p = subprocess.Popen(["nnUNetv2_train", str(DATASET_ID), "3d_fullres", str(fold), "-tr", TRAINER] + resume,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout:
            lf.write(line); lf.flush()
            if any(k in line for k in ("Epoch ", "Epoch time", "Pseudo dice", "train_loss", "val_loss", "Yayy",
                                       "Traceback", "Error", "error", "STUB")):
                print(line.rstrip(), flush=True)
        p.wait()
    if p.returncode != 0:
        raise SystemExit(f"fold {fold} stopped with an error; see {log}")
    print(f"[{(time.time()-T0)/60:.0f} min] DONE fold {fold}", flush=True)
print("DONE nnunet3d: all folds finished", flush=True)
