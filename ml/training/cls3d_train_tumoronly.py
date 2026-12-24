# NeuroScanAI Task B2: a trained 3D tumor-type classifier (glioma, meningioma, pituitary).
# Kaggle or Colab (NSA_IN = folder with prep3d/cases.csv, NSA_TMP = folder with the packed cubes, NSA_OUT = Drive folder).
# Kaggle notebook, GPU T4, Internet on. Inputs (Add Input): nueroscanai/notebook36e17d7bcf (brats_gli),
# nueroscanai/notebook0d5e0280cb (brats_men), nueroscanai/notebookd42d619b52 (prep3d).
#
# Change from the first brief (agreed in Phase 1 notes): the model sees a 96 mm cube CENTRED ON THE TUMOR,
# not the whole head. The three tumor types come from three different datasets (different scanners, field of
# view, and the pituitary scans keep a band of non-brain tissue). A whole-head model can learn "which dataset"
# instead of "which tumor". A tumor-centred crop removes most of that. In the app, the crop comes from the
# segmentation model's mask, which runs first. "No tumor" is decided by the segmentation (empty mask), not here.
import os, glob, json, time, random
from pathlib import Path
import numpy as np, pandas as pd

SEED, CUBE, CACHE, BS, MAX_EPOCHS, PATIENCE = 42, 96, 112, 8, 60, 12
TEST_MODE = bool(os.environ.get("NSA_TEST"))
IN = Path(os.environ.get("NSA_IN") or os.environ.get("NSA_TEST") or "/kaggle/input")
OUT = Path(os.environ.get("NSA_OUT", "/kaggle/working/cls3d")); OUT.mkdir(parents=True, exist_ok=True)
TMP = Path(os.environ.get("NSA_TMP", "/kaggle/temp/cls3d_cache" if Path("/kaggle/temp").exists() else "/tmp/cls3d_cache")); TMP.mkdir(parents=True, exist_ok=True)
if TEST_MODE: CUBE, CACHE, BS, MAX_EPOCHS, PATIENCE = 32, 40, 2, 2, 2
TUM = ["glioma", "meningioma", "pituitary"]
TUMOR_ONLY = int(os.environ.get("NSA_TUMOR_ONLY", "0"))   # >0: zero everything outside tumor + this many voxels

import torch, torch.nn as nn, nibabel as nib
from scipy import ndimage
from monai.networks.nets import DenseNet121
random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
dev = "cuda" if torch.cuda.is_available() else "cpu"
if dev == "cpu" and not TEST_MODE: raise SystemExit("No GPU: Settings -> Accelerator -> GPU T4")

# ---------- 1. cases and files (same patient-level split as the 3D segmentation: no test patient is trained on) ----------
def find(pattern, what):
    hits = sorted(glob.glob(str(IN / "**" / pattern), recursive=True))
    if not hits: raise SystemExit(f"{what} not found ({pattern}): check Add Input")
    return hits[0]
prep = Path(find("prep3d/cases.csv", "prep3d cases.csv")).parent; cases = pd.read_csv(prep / "cases.csv")
brats = {}
for ds in ["brats_gli", "brats_men"]:
    for d in glob.glob(str(IN / "**" / ds), recursive=True):
        for c in Path(d).rglob("BraTS-*"):
            if c.is_dir(): brats.setdefault(c.name, c)
def files(r):
    if r.dataset == "pituitary": img = prep / "images_pit" / f"{r.case}_0000.nii.gz"
    else:
        tag, num, tp = r.case.split("_"); img = next(iter(brats[f"BraTS-{tag}-{num}-{tp}"].glob("*-t1c.nii*")))
    return img, prep / "labels" / f"{r.case}.nii.gz"
print(pd.crosstab(cases.tumor_type, cases.split).to_string(), flush=True)

# ---------- 2. preprocess once: 1 mm voxels, cube around the tumor, z-score inside the brain ----------
def prep_case(r):
    out = TMP / f"{r.case}.npz"
    if out.exists(): return
    img_p, msk_p = files(r)
    im = nib.as_closest_canonical(nib.load(img_p)); mk = nib.as_closest_canonical(nib.load(msk_p))
    v = np.asanyarray(im.dataobj).astype(np.float32); m = (np.asanyarray(mk.dataobj) > 0).astype(np.float32)
    z = np.array(im.header.get_zooms()[:3], float)
    if np.abs(z - 1).max() > 0.05:   # resample to 1 mm (BraTS already is)
        v = ndimage.zoom(v, z, order=1); m = ndimage.zoom(m, z, order=0)
    brain = v > 0
    v = (v - v[brain].mean()) / (v[brain].std() + 1e-6) * brain        # z-score inside the brain, 0 outside
    c = np.round(np.argwhere(m > 0).mean(0)).astype(int)               # centre of the tumor
    h = CACHE // 2; pad = [(h, h)] * 3
    v, m = np.pad(v, pad), np.pad(m, pad); c = c + h
    sl = tuple(slice(ci - h, ci + h) for ci in c)
    np.savez_compressed(out, x=v[sl].astype(np.float16), m=m[sl].astype(np.uint8))
t0 = time.time()
from concurrent.futures import ThreadPoolExecutor
with ThreadPoolExecutor(max(1, (os.cpu_count() or 2))) as ex:
    for i, _ in enumerate(ex.map(prep_case, cases.itertuples())):
        if i % 200 == 0: print(f"preprocessed {i}/{len(cases)}, {time.time() - t0:.0f} s", flush=True)

# ---------- 3. data ----------
val_fold = 0
trn = cases[(cases.split == "trainval") & (cases.fold != val_fold)].reset_index(drop=True)
val = cases[(cases.split == "trainval") & (cases.fold == val_fold)].reset_index(drop=True)
test = cases[cases.split == "test"].reset_index(drop=True)
print(f"train {len(trn)}, validation {len(val)}, test {len(test)}", flush=True)
class DS(torch.utils.data.Dataset):
    def __init__(s, d, aug, blackout=False): s.d, s.aug, s.blackout = d, aug, blackout
    def __len__(s): return len(s.d)
    def __getitem__(s, i):
        r = s.d.iloc[i]; a = np.load(TMP / f"{r.case}.npz"); x, m = a["x"].astype(np.float32), a["m"]
        o = np.random.randint(0, CACHE - CUBE + 1, 3) if s.aug else np.full(3, (CACHE - CUBE) // 2)   # random shift
        sl = tuple(slice(k, k + CUBE) for k in o); x, m = x[sl], m[sl]
        if s.blackout: x = x * ~ndimage.binary_dilation(m > 0, iterations=3)
        if TUMOR_ONLY: x = x * ndimage.binary_dilation(m > 0, iterations=TUMOR_ONLY)   # keep only tumor + margin
        if s.aug:
            for ax in range(3):
                if random.random() < 0.5: x = np.flip(x, ax)
            x = x * random.uniform(0.9, 1.1) + random.uniform(-0.1, 0.1)
        return torch.from_numpy(np.ascontiguousarray(x))[None], TUM.index(r.tumor_type)
y_trn = np.array([TUM.index(t) for t in trn.tumor_type])
w = 1.0 / np.bincount(y_trn, minlength=3)[y_trn]                       # balanced sampling: pituitary is rare
sampler = torch.utils.data.WeightedRandomSampler(torch.tensor(w, dtype=torch.double), len(trn), replacement=True, generator=torch.Generator().manual_seed(SEED))
L = lambda d, aug=False, blackout=False, sampler=None: torch.utils.data.DataLoader(DS(d, aug, blackout), batch_size=BS, sampler=sampler,
                                                                                   shuffle=False, num_workers=2, pin_memory=True)

# ---------- 4. model and training ----------
model = DenseNet121(spatial_dims=3, in_channels=1, out_channels=3).to(dev)
opt = torch.optim.AdamW(model.parameters(), lr=1e-4, weight_decay=1e-4)
sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=MAX_EPOCHS)
scaler = torch.amp.GradScaler(enabled=dev == "cuda"); crit = nn.CrossEntropyLoss()
def predict(d, blackout=False):
    model.eval(); P = []
    with torch.no_grad(), torch.autocast(dev, enabled=dev == "cuda"):
        for x, _ in L(d, blackout=blackout):
            x = x.to(dev); P.append(torch.softmax(((model(x) + model(x.flip(2))) / 2).float(), 1).cpu().numpy())   # left-right flip TTA
    return np.concatenate(P)
def bacc(y, p): return float(np.mean([(p[y == k] == k).mean() for k in range(3) if (y == k).any()]))
yv = np.array([TUM.index(t) for t in val.tumor_type])
best, bad, log = -1, 0, []
ck = OUT / "last.pt"
start = 0
if ck.exists():   # resume after a cut-off session
    c = torch.load(ck, map_location=dev, weights_only=False); model.load_state_dict(c["model"]); opt.load_state_dict(c["opt"]); sched.load_state_dict(c["sched"])
    start, best, bad, log = c["epoch"] + 1, c["best"], c["bad"], c["log"]; print("resumed at epoch", start, flush=True)
for ep in range(start, MAX_EPOCHS):
    model.train(); t0, tl = time.time(), []
    for x, y in L(trn, aug=True, sampler=sampler):
        x, y = x.to(dev), y.to(dev); opt.zero_grad(set_to_none=True)
        with torch.autocast(dev, enabled=dev == "cuda"): loss = crit(model(x), y)
        scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); tl.append(loss.item())
    sched.step()
    vb = bacc(yv, predict(val).argmax(1))
    log.append(dict(epoch=ep, train_loss=float(np.mean(tl)), val_bacc=vb, seconds=round(time.time() - t0, 1)))
    print(f"epoch {ep}: train loss {np.mean(tl):.4f}, validation balanced accuracy {vb:.4f}, {time.time() - t0:.0f} s", flush=True)
    if vb > best: best, bad = vb, 0; torch.save(model.state_dict(), OUT / "model_cls3d.pt")
    else: bad += 1
    torch.save(dict(model=model.state_dict(), opt=opt.state_dict(), sched=sched.state_dict(), epoch=ep, best=best, bad=bad, log=log), ck)
    if bad >= PATIENCE: print("no gain for", PATIENCE, "epochs: stop", flush=True); break
pd.DataFrame(log).to_csv(OUT / "train_log.csv", index=False)

# ---------- 5. test ONCE, plus the tumor-blackout shortcut check ----------
model.load_state_dict(torch.load(OUT / "model_cls3d.pt", map_location=dev, weights_only=True))
yt = np.array([TUM.index(t) for t in test.tumor_type]); pt = predict(test); pb = predict(test, blackout=True)
P = test[["case", "dataset", "tumor_type"]].copy()
for k, c in enumerate(TUM): P[f"p_{c}"] = pt[:, k]
P["pred"] = [TUM[k] for k in pt.argmax(1)]; P["pred_blackout"] = [TUM[k] for k in pb.argmax(1)]
P.to_csv(OUT / "predictions_test.csv", index=False)
cm = pd.crosstab(P.tumor_type, P.pred).reindex(index=TUM, columns=TUM, fill_value=0); cm.to_csv(OUT / "confusion_matrix.csv")
res = {"model": f"MONAI DenseNet121 3D, T1 contrast, {CUBE} mm cube centred on the tumor" + (f", TUMOR-ONLY input (outside tumor + {TUMOR_ONLY} mm set to 0)" if TUMOR_ONLY else "") + f" (1 mm voxels), z-score in brain, "
                "balanced sampling, flips + shift + intensity augmentation, left-right flip TTA",
       "seed": SEED, "epochs_run": len(log), "best_validation_balanced_accuracy": best,
       "n_test": len(P), "n_test_per_class": P.tumor_type.value_counts().to_dict(),
       "test_balanced_accuracy": bacc(yt, pt.argmax(1)),
       "test_recall_per_class": {c: float((pt.argmax(1)[yt == k] == k).mean()) for k, c in enumerate(TUM)},
       "test_balanced_accuracy_tumor_blacked_out": bacc(yt, pb.argmax(1)),
       "confusion_matrix": cm.to_dict(),
       "note": "Tumor crop uses the ground-truth mask here; in the app it uses the segmentation model's mask. "
               "Blackout = tumor + 3 voxels set to 0: if accuracy stays high, the model reads the surroundings/dataset, not the tumor. "
               "Chance level is 0.333."}
json.dump(res, open(OUT / "results_cls3d.json", "w"), indent=2); print(json.dumps(res, indent=2), flush=True)
try:
    import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(4.5, 4)); ax.imshow(cm.values, cmap="Blues")
    ax.set_xticks(range(3), TUM, rotation=30); ax.set_yticks(range(3), TUM); ax.set_xlabel("predicted"); ax.set_ylabel("true")
    for a in range(3):
        for b in range(3): ax.text(b, a, int(cm.values[a, b]), ha="center", va="center")
    ax.set_title("3D classifier, test split"); fig.tight_layout(); fig.savefig(OUT / "confusion_matrix.png", dpi=150)
except Exception as e: print("plot skipped:", e)
print("done. Files in", OUT, ": model_cls3d.pt, results_cls3d.json, predictions_test.csv, confusion_matrix.*, train_log.csv", flush=True)
