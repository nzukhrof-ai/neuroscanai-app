# NeuroScanAI Phase 1, step 6 (2D "no tumor" fix): 4-class ConvNeXt-T (glioma, meningioma, pituitary, no_tumor).
# Train: Cheng train/val (3 tumor classes) + BRISC train split (all 4 classes, overlaps with Cheng removed)
#        + IXI healthy slices (no_tumor, 80% of subjects).  5 folds, temperature from out-of-fold logits.
# Test:  locked Cheng test (3 classes), BRISC test split (4 classes), IXI held-out subjects (no_tumor).
# Key numbers: missed-tumor rate (tumor called "no tumor") and no-tumor recall, per source.
# Google Colab version (one T4 GPU). Data comes from Kaggle in the download cell; checkpoints, models and results go to Google Drive.
# Same data, same model, same settings as the Kaggle script cls4_kaggle.py. Folds run one after another; a session can stop and resume.
ARCH = globals().get("ARCH", "convnext_tiny.fb_in22k_ft_in1k")
EPOCHS, IMG, BS = globals().get("EPOCHS", 20), 256, 32
import glob, json, os, subprocess, sys, time
from pathlib import Path
import numpy as np, pandas as pd
T0 = time.time()
OUT = Path(os.environ.get("NSA_OUT", "/content/drive/MyDrive/NeuroScanAI/cls4")); OUT.mkdir(parents=True, exist_ok=True)
TMP = Path(os.environ.get("NSA_TMP", "/content/temp/cls4")); TMP.mkdir(parents=True, exist_ok=True)
INPUT = os.environ.get("NSA_INPUT", "/content/input")
CLASSES = ["glioma", "meningioma", "pituitary", "no_tumor"]
rng = np.random.default_rng(42)

def find(name):
    for depth in range(1, 7):
        for h in glob.glob(INPUT + "/" + "*/" * depth + name):
            if os.path.isdir(h): return Path(h)

# ---------- 0. check every input first, so a missing one fails in seconds ----------
PREP, IXI, BRISC = find("prep2d"), find("ixi"), find("classification_task")
missing = [m for m, ok in [("prep2d data (step 2 cell: notebook7a72f0d10f)", PREP),
                           ("IXI data (step 2 cell: notebook87651a7503)", IXI and any(IXI.glob("IXI*_T1.nii.gz"))),
                           ("BRISC 2025 data (step 2 cell: briscdataset/brisc2025)", BRISC)] if not ok]
import torch
if not torch.cuda.is_available() and not os.environ.get("NSA_TEST"):
    missing.append("a GPU (Runtime > Change runtime type > T4 GPU; this script refuses to train on CPU)")
if missing:
    raise SystemExit("MISSING INPUTS: " + "; ".join(missing))
print("inputs OK:", PREP, IXI, BRISC, "| GPUs:", torch.cuda.device_count(), flush=True)
if not os.environ.get("NSA_TEST"):
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "timm"], check=True)

# ---------- 1. one table of every image: path, label, source, split, fold ----------
cheng = pd.read_csv(PREP / "cheng_cases.csv")
cheng = cheng[cheng.split.isin(["trainval", "test"])]
rows = [dict(path=str(PREP / "cheng/images" / f"{c}.png"), label=t, source="cheng", split=s,
             fold=int(f) if s == "trainval" else -1) for c, t, s, f in zip(cheng.case, cheng.tumor_type, cheng.split, cheng.fold.fillna(-1))]

br = pd.read_csv(PREP / "brisc_external.csv"); br = br[br.use]
br["path"] = [str(BRISC / p.split("/classification_task/", 1)[1]) if "/classification_task/" in p else p for p in br.path]
for p, t, s in zip(br.path, br.tumor_type, br.source_split):
    rows.append(dict(path=p, label=t, source="brisc", split="trainval" if s == "train" else "test",
                     fold=int(rng.integers(5)) if s == "train" else -1))

import nibabel as nib
from PIL import Image
def to_u8(a):
    lo, hi = np.percentile(a, [0.5, 99.5]); return (np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1) * 255).astype(np.uint8)
subs = sorted({f.name.split("_")[0] for f in IXI.glob("IXI*_T1.nii.gz")}); subs = [subs[i] for i in rng.permutation(len(subs))]
cut = int(len(subs) * 0.8)
for i, sid in enumerate(subs):
    v = np.asanyarray(nib.as_closest_canonical(nib.load(IXI / f"{sid}_T1.nii.gz")).dataobj).astype(np.float32)
    test = i >= cut; fold = int(i % 5)
    for ax in range(3):   # one sagittal, coronal and axial slice through the middle of the brain (Cheng has all three planes)
        k = int(v.shape[ax] * rng.uniform(0.35, 0.65))
        p = TMP / f"{sid}_ax{ax}.png"
        Image.fromarray(to_u8(np.rot90(np.take(v, k, axis=ax)))).resize((512, 512), Image.BILINEAR).save(p)
        rows.append(dict(path=str(p), label="no_tumor", source="ixi", split="test" if test else "trainval", fold=-1 if test else fold))
df = pd.DataFrame(rows)
assert df.label.isin(CLASSES).all(), df.label.unique()
key = ["label", "source", "split", "fold"]
if (OUT / "images.csv").exists():
    old = pd.read_csv(OUT / "images.csv")
    same = len(old) == len(df) and (old[key].reset_index(drop=True) == df[key].reset_index(drop=True)).all().all()
    if not same: raise SystemExit("STOP: the image table differs from the one saved in Drive, so folds would not match. Delete the Drive folder to start over.")
    print("same image table as earlier sessions: resuming", flush=True)
df.to_csv(OUT / "images.csv", index=False)
print(pd.crosstab([df.source, df.split], df.label).to_string(), flush=True)

# ---------- 2. train 5 folds, two at a time (one per GPU) ----------
WORKER = r'''
import sys, json, time, numpy as np, pandas as pd, torch, timm, torch.nn as nn
from pathlib import Path
from PIL import Image
import torchvision.transforms as T
arch, fold, out, epochs, img, bs = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]), int(sys.argv[6])
CLASSES = ["glioma", "meningioma", "pituitary", "no_tumor"]
torch.manual_seed(fold); np.random.seed(fold)
dev = "cuda" if torch.cuda.is_available() else "cpu"
df = pd.read_csv(out / "images.csv")
tv = df[df.split == "trainval"]; tr, va = tv[tv.fold != fold], tv[tv.fold == fold]
norm = T.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])
t_train = T.Compose([T.RandomResizedCrop(img, scale=(0.75, 1.0), ratio=(0.9, 1.1)), T.RandomHorizontalFlip(),
                     T.RandomRotation(10), T.ColorJitter(0.2, 0.2), T.ToTensor(), norm])
t_eval = T.Compose([T.Resize((img, img)), T.ToTensor(), norm])
class DS(torch.utils.data.Dataset):
    def __init__(s, d, tf): s.p, s.y, s.tf = list(d.path), [CLASSES.index(t) for t in d.label], tf
    def __len__(s): return len(s.p)
    def __getitem__(s, i): return s.tf(Image.open(s.p[i]).convert("RGB")), s.y[i]
dl = lambda d, tf, sh: torch.utils.data.DataLoader(DS(d, tf), batch_size=bs, shuffle=sh, num_workers=2, drop_last=sh, pin_memory=True)
model = timm.create_model(arch, pretrained="NSA_TEST" not in __import__("os").environ, num_classes=4).to(dev)
opt = torch.optim.AdamW(model.parameters(), lr=1e-4, weight_decay=0.05)
train_dl = dl(tr, t_train, True)
sched = torch.optim.lr_scheduler.OneCycleLR(opt, 1e-4, total_steps=epochs * len(train_dl), pct_start=0.1)
scaler = torch.amp.GradScaler(enabled=dev == "cuda")
cnt = np.bincount([CLASSES.index(t) for t in tr.label], minlength=4)
w = torch.tensor(1.0 / np.maximum(cnt, 1), dtype=torch.float32); w = w / w.sum() * 4
crit = nn.CrossEntropyLoss(weight=w.to(dev), label_smoothing=0.05)
def predict(d):
    model.eval(); outs = []
    with torch.no_grad(), torch.autocast(dev, enabled=dev == "cuda"):
        for x, _ in dl(d, t_eval, False):
            x = x.to(dev); outs.append(((model(x) + model(torch.flip(x, [3]))) / 2).float().cpu())
    return torch.cat(outs).numpy()
yv = np.array([CLASSES.index(t) for t in va.label])
best, best_state, hist, start = -1, None, [], 0
d = out / f"fold{fold}"; d.mkdir(parents=True, exist_ok=True)
ck = d / "ckpt.pt"
if ck.exists():
    c = torch.load(ck, map_location=dev, weights_only=False)
    model.load_state_dict(c["model"]); opt.load_state_dict(c["opt"]); sched.load_state_dict(c["sched"]); scaler.load_state_dict(c["scaler"])
    best, hist, start = c["best"], c["hist"], c["epoch"] + 1
    best_state = torch.load(d / "best.pt", map_location="cpu") if (d / "best.pt").exists() else None
    print(f"f{fold} resuming after epoch {c['epoch']} (best val bacc {best:.4f})", flush=True)
for ep in range(start, epochs):
    model.train(); t = time.time(); tl = 0
    for x, y in train_dl:
        x, y = x.to(dev), y.to(dev)
        with torch.autocast(dev, enabled=dev == "cuda"):
            loss = crit(model(x), y)
        opt.zero_grad(); scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); sched.step(); tl += loss.item()
    lv = predict(va)
    bacc = float(np.mean([(lv.argmax(1)[yv == k] == k).mean() for k in range(4) if (yv == k).any()]))
    hist.append(dict(epoch=ep, loss=tl / len(train_dl), val_bacc=bacc, sec=time.time() - t))
    if bacc >= best:
        best, best_state = bacc, {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        torch.save(best_state, d / "best.pt.tmp"); __import__("os").replace(d / "best.pt.tmp", d / "best.pt")
    torch.save(dict(model=model.state_dict(), opt=opt.state_dict(), sched=sched.state_dict(), scaler=scaler.state_dict(),
                    epoch=ep, best=best, hist=hist), d / "ckpt.pt.tmp"); __import__("os").replace(d / "ckpt.pt.tmp", ck)
    print(f"f{fold} ep{ep} loss {tl/len(train_dl):.3f} val_bacc {bacc:.4f} {time.time()-t:.0f}s", flush=True)
model.load_state_dict(best_state)
torch.save(best_state, d / "model.pt")
np.save(d / "val_logits.npy", predict(va)); np.save(d / "test_logits.npy", predict(df[df.split == "test"]))
json.dump(dict(history=hist, best_val_bacc=best), open(d / "log.json", "w"))
ck.unlink(missing_ok=True)
print(f"DONE fold {fold} best val bacc {best:.4f}", flush=True)
'''
Path(TMP / "w4.py").write_text(WORKER)
for f in range(5):
    if (OUT / f"fold{f}" / "test_logits.npy").exists():
        print(f"fold {f} already done (saved in Drive), skipping", flush=True); continue
    print(f"[{time.time()-T0:.0f}s] start fold {f}", flush=True)
    with open(OUT / f"log_f{f}.txt", "a") as log:
        p = subprocess.Popen([sys.executable, "-u", str(TMP / "w4.py"), ARCH, str(f), str(OUT), str(EPOCHS), str(IMG), str(BS)],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout:
            log.write(line); log.flush()
            if line.startswith(("f", "DONE", "Traceback")) or "Error" in line: print(line.rstrip(), flush=True)
        p.wait()
    if p.returncode != 0: raise SystemExit(f"fold {f} failed; see {OUT}/log_f{f}.txt")

# ---------- 3. evaluate ----------
from scipy.optimize import minimize_scalar
from sklearn.metrics import balanced_accuracy_score, confusion_matrix
sm = lambda z, T=1.0: (lambda e: e / e.sum(1, keepdims=True))(np.exp(z / T - (z / T).max(1, keepdims=True)))
tv = df[df.split == "trainval"]
oz = np.concatenate([np.load(OUT / f"fold{f}/val_logits.npy") for f in range(5)])
oy = np.concatenate([tv[tv.fold == f].label.map(CLASSES.index).values for f in range(5)])
Tb = minimize_scalar(lambda T: -np.log(sm(oz, T)[np.arange(len(oy)), oy] + 1e-12).mean(), bounds=(0.3, 10), method="bounded").x
te = df[df.split == "test"].reset_index(drop=True)
pt = sm(np.mean([np.load(OUT / f"fold{f}/test_logits.npy") for f in range(5)], 0), Tb)
yt, pr = te.label.map(CLASSES.index).values, pt.argmax(1)
NT = 3
def ece(p, y, bins=10):
    conf, pred, e = p.max(1), p.argmax(1), 0.0
    for lo in np.linspace(0, 1, bins + 1)[:-1]:
        m = (conf > lo) & (conf <= lo + 1 / bins)
        if m.any(): e += m.mean() * abs((pred[m] == y[m]).mean() - conf[m].mean())
    return e
lines = ["# 2D 4-class classifier (ConvNeXt-T): glioma, meningioma, pituitary, no tumor", "",
         f"Temperature (from out-of-fold logits): {Tb:.3f}. Out-of-fold balanced accuracy: {balanced_accuracy_score(oy, oz.argmax(1)):.4f}", "",
         "| Test set | Images | Balanced accuracy (4 classes) | Missed tumor (tumor called no tumor) | No-tumor recall | ECE |", "|---|---|---|---|---|---|"]
res = dict(T=float(Tb), oof_bacc=float(balanced_accuracy_score(oy, oz.argmax(1))))
for src in ["cheng", "brisc", "ixi"]:
    m = (te.source == src).values; y, p = yt[m], pr[m]; tum = y != NT
    r = dict(n=int(m.sum()), bacc=float(balanced_accuracy_score(y, p)) if len(set(y)) > 1 else None,
             missed_tumor=float((p[tum] == NT).mean()) if tum.any() else None,
             notumor_recall=float((p[~tum] == NT).mean()) if (~tum).any() else None, ece=float(ece(pt[m], y)),
             confusion=confusion_matrix(y, p, labels=list(range(4))).tolist())
    res[src] = r
    f = lambda v: "n/a" if v is None else f"{v:.4f}"
    lines.append(f"| {src} | {r['n']} | {f(r['bacc'])} | {f(r['missed_tumor'])} | {f(r['notumor_recall'])} | {r['ece']:.4f} |")
json.dump(res, open(OUT / "results.json", "w"), indent=1)
lines += ["", "Missed tumor is the clinically dangerous error and should be close to 0.",
          "BRISC test has tumor and no-tumor images from the same source, so its no-tumor recall is the fair one;",
          "IXI no-tumor images come from a different source than all tumor images (risk of a source shortcut).",
          f"Runtime: {(time.time()-T0)/60:.0f} min"]
(OUT / "cls4_report.md").write_text("\n".join(lines)); print("\n".join(lines)); print("DONE cls4", flush=True)
