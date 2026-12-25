# NeuroScanAI: 2D tumor-type classifier that reads the tumor ("cut, then name").
# Why: the current 2D classifier (cls4) is right ~98% of the time, but with the tumor blacked out it still says
# pituitary 100% / glioma 93% (blackout2d). This model only sees a crop around the tumor with everything outside
# the tumor (+ a thin rim) set to black, like the 3D tumor-only model (0.986, passes its blackout test).
# In the app: cls4 decides tumor / no tumor, the 2D segmentation draws the outline, this model names the type.
# Train: Cheng trainval + BRISC train (tumor images with masks), 5 folds. Masks are jittered in training so the
#        model copes with the segmentation model's outlines.
# Test (once, at the end): Cheng locked test + BRISC test, three ways:
#   expert_mask  : crop from the expert outline
#   seg_mask     : crop from the 2D segmentation model's outline (the real app path)
#   tumor_hidden : expert-outline crop with the tumor itself blacked out (only the rim left) -> should fall to ~chance
# Inputs (env): NSA_INPUT (prep2d + BRISC), NSA_SEG (model_seg2d.pt), NSA_OUT (Drive folder). T4 GPU. Resumes per fold.
import os, re, glob, json, time, random
from pathlib import Path
import numpy as np, pandas as pd
from PIL import Image
from scipy import ndimage
import torch, torch.nn as nn, torch.nn.functional as F, timm

TEST_MODE = bool(os.environ.get("NSA_TEST"))
SEED, IMG, BS, EPOCHS, PATIENCE, FOLDS = 42, 224, 48, 25, 6, 5
if TEST_MODE: IMG, BS, EPOCHS, PATIENCE, FOLDS = 64, 4, 1, 1, 2
OUT = Path(os.environ.get("NSA_OUT", "/content/drive/MyDrive/NeuroScanAI/cls2d_crop")); OUT.mkdir(parents=True, exist_ok=True)
INPUT = os.environ.get("NSA_INPUT", "/content/input")
TUM = ["glioma", "meningioma", "pituitary"]
dev = "cuda" if torch.cuda.is_available() else "cpu"
if dev == "cpu" and not TEST_MODE: raise SystemExit("No GPU: Runtime > Change runtime type > T4 GPU")
random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)

def find(name):
    for depth in range(0, 7):
        for h in glob.glob(INPUT + "/" + "*/" * depth + name):
            if os.path.isdir(h): return Path(h)
PREP, BCLS, BSEG = find("prep2d"), find("classification_task"), find("segmentation_task")
assert PREP and BCLS and BSEG, f"missing inputs: prep2d={PREP} classification_task={BCLS} segmentation_task={BSEG}"

# ---------- 1. one table: image, mask, type, source, split, fold ----------
rows, rng = [], np.random.default_rng(SEED)
ch = pd.read_csv(PREP / "cheng_cases.csv"); ch = ch[ch.split.isin(["trainval", "test"])]
for c, t, s, f in zip(ch.case, ch.tumor_type, ch.split, ch.fold.fillna(-1)):
    rows.append(dict(image=str(PREP / "cheng/images" / f"{c}.png"), mask=str(PREP / "cheng/masks" / f"{c}.png"), mask_scale=1,
                     label=t, source="cheng", split=s, fold=int(f) if s == "trainval" else -1, plane=""))
br = pd.read_csv(PREP / "brisc_external.csv"); br = br[br.use & br.tumor_type.isin(TUM)]
for _, r in br.iterrows():
    img = BCLS / r.path.split("/classification_task/", 1)[1] if "/classification_task/" in r.path else Path(r.path)
    m = next(iter(BSEG.glob(f"*/masks/{Path(r.path).stem}.png")), None)
    if m is None: continue
    s = "trainval" if r.source_split == "train" else "test"
    rows.append(dict(image=str(img), mask=str(m), mask_scale=255, label=r.tumor_type, source="brisc", split=s,
                     fold=int(rng.integers(FOLDS)) if s == "trainval" else -1, plane=r.get("plane", "") if isinstance(r.get("plane", ""), str) else ""))
df = pd.DataFrame(rows)
if TEST_MODE: df.loc[df.fold >= FOLDS, "fold"] = 0
print(pd.crosstab([df.source, df.split], df.label).to_string(), flush=True)

# ---------- 2. the crop: tumor + rim, everything else black, square box with margin ----------
def load(r):
    g = np.asarray(Image.open(r["image"]).convert("L"))
    m = np.asarray(Image.open(r["mask"]).convert("L").resize((g.shape[1], g.shape[0]), Image.NEAREST)) >= (1 if r["mask_scale"] == 1 else 128)
    return g, m
def crop(g, m, train=False, hide_tumor=False):
    """g uint8 HxW, m bool HxW -> float tensor (3, IMG, IMG), ImageNet-normalized. None if the mask is empty."""
    if not m.any(): return None
    H, W = g.shape; rim = max(2, round(0.015 * max(H, W)))
    if train:   # simulate a segmentation outline that is a bit too big or too small
        k = random.randint(-rim, 2 * rim)
        m2 = ndimage.binary_dilation(m, iterations=k) if k > 0 else (ndimage.binary_erosion(m, iterations=-k) if k < 0 else m)
        m = m2 if m2.any() else m
    keep = ndimage.binary_dilation(m, iterations=rim)
    if hide_tumor: keep = keep & ~m
    a = np.where(keep, g, 0).astype(np.float32) / 255.0
    ys, xs = np.where(ndimage.binary_dilation(m, iterations=rim))
    cy, cx = (ys.min() + ys.max()) / 2, (xs.min() + xs.max()) / 2
    side = max(ys.max() - ys.min(), xs.max() - xs.min()) * 1.25 + 16
    if train: side *= random.uniform(0.9, 1.2); cy += random.uniform(-0.08, 0.08) * side; cx += random.uniform(-0.08, 0.08) * side
    y0, x0 = int(round(cy - side / 2)), int(round(cx - side / 2)); s = int(round(side))
    pad = np.zeros((s, s), np.float32)
    sy0, sx0, sy1, sx1 = max(y0, 0), max(x0, 0), min(y0 + s, H), min(x0 + s, W)
    pad[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = a[sy0:sy1, sx0:sx1]
    x = F.interpolate(torch.from_numpy(pad)[None, None], size=(IMG, IMG), mode="bilinear", align_corners=False)[0]
    if train:
        if random.random() < 0.5: x = x.flip(-1)
        if random.random() < 0.3: x = x.flip(-2)
        x = torch.rot90(x, random.randint(0, 3), (1, 2)) if random.random() < 0.3 else x
        x = (x * random.uniform(0.85, 1.15) + random.uniform(-0.05, 0.05)).clamp(0, 1) * (x > 0)
    x = x.repeat(3, 1, 1)
    return (x - torch.tensor([0.485, 0.456, 0.406]).view(3, 1, 1)) / torch.tensor([0.229, 0.224, 0.225]).view(3, 1, 1)

# a few example crops to look at (training-style jitter off)
(OUT / "examples").mkdir(exist_ok=True)
for _, r in df[df.split == "trainval"].groupby("label").head(2).iterrows():
    g, m = load(r); x = crop(g, m)
    if x is not None:
        a = (x[0] * 0.229 + 0.485).clamp(0, 1).numpy(); Image.fromarray((a * 255).astype(np.uint8)).save(OUT / "examples" / f"{r.label}_{Path(r['image']).stem}.png")

class DS(torch.utils.data.Dataset):
    def __init__(s, d, train): s.d, s.train = d.reset_index(drop=True), train
    def __len__(s): return len(s.d)
    def __getitem__(s, i):
        r = s.d.iloc[i]; g, m = load(r); x = crop(g, m, s.train)
        if x is None: x = torch.zeros(3, IMG, IMG)
        return x, TUM.index(r.label)
mk = lambda d, train: torch.utils.data.DataLoader(DS(d, train), batch_size=BS, shuffle=train, num_workers=2 if not TEST_MODE else 0, drop_last=train and len(d) > BS)
def new_model(pretrained=True):
    return timm.create_model("convnext_tiny.fb_in22k_ft_in1k", pretrained=pretrained and not TEST_MODE, num_classes=3, drop_path_rate=0.1).to(dev)
def bacc(y, p): return float(np.mean([(p[y == c] == c).mean() for c in np.unique(y)]))

# ---------- 3. train 5 folds (each saved to Drive; a fold already done is skipped) ----------
df.to_csv(OUT / "images.csv", index=False)
tv = df[df.split == "trainval"]
for f in range(FOLDS):
    d = OUT / f"fold{f}"; d.mkdir(exist_ok=True)
    if (d / "model.pt").exists() and (d / "done.txt").exists(): print(f"fold {f} already done, skipping", flush=True); continue
    tr, va = tv[tv.fold != f], tv[tv.fold == f]
    w = tr.label.map(1.0 / tr.label.value_counts()).values   # balanced sampling (pituitary/meningioma/glioma)
    dl = torch.utils.data.DataLoader(DS(tr, True), batch_size=BS, num_workers=2 if not TEST_MODE else 0, drop_last=len(tr) > BS,
                                     sampler=torch.utils.data.WeightedRandomSampler(w, len(tr), replacement=True))
    model = new_model(); opt = torch.optim.AdamW(model.parameters(), lr=1e-4, weight_decay=0.05)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, max_lr=2e-4, total_steps=EPOCHS * len(dl), pct_start=0.1)
    scaler = torch.amp.GradScaler(enabled=dev == "cuda"); best, bad, log = -1, 0, []
    for ep in range(EPOCHS):
        t = time.time(); model.train(); tl = 0
        for x, y in dl:
            x, y = x.to(dev), y.to(dev); opt.zero_grad()
            with torch.autocast(dev, enabled=dev == "cuda"): loss = F.cross_entropy(model(x), y, label_smoothing=0.05)
            scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); sched.step(); tl += loss.item()
        model.eval(); P = []
        with torch.no_grad(), torch.autocast(dev, enabled=dev == "cuda"):
            for x, _ in mk(va, False): P.append(model(x.to(dev)).float().argmax(1).cpu().numpy())
        vb = bacc(va.label.map(TUM.index).values, np.concatenate(P)); log.append(dict(epoch=ep, loss=tl / len(dl), val_bacc=vb))
        print(f"fold {f} epoch {ep}: loss {tl / len(dl):.4f}, validation balanced accuracy {vb:.4f}, {time.time() - t:.0f} s", flush=True)
        if vb > best: best, bad = vb, 0; torch.save(model.state_dict(), d / "model.pt")
        else:
            bad += 1
            if bad >= PATIENCE: print(f"fold {f}: no gain for {PATIENCE} epochs, stop", flush=True); break
    pd.DataFrame(log).to_csv(d / "train_log.csv", index=False); (d / "done.txt").write_text(f"best validation balanced accuracy {best:.4f}\n")

# ---------- 4. test once: expert outline, segmentation outline, tumor hidden ----------
models = []
for f in range(FOLDS):
    m = new_model(False); m.load_state_dict(torch.load(OUT / f"fold{f}" / "model.pt", map_location=dev)); models.append(m.eval())
@torch.no_grad()
def classify(x):
    x = x[None].to(dev); return torch.stack([(m(x) + m(x.flip(-1))) / 2 for m in models]).softmax(-1).mean(0)[0].cpu().numpy()

seg = None
if not TEST_MODE:
    import segmentation_models_pytorch as smp
    seg = smp.Unet("resnet34", encoder_weights=None, in_channels=3, classes=1).to(dev)
    seg.load_state_dict(torch.load(os.environ.get("NSA_SEG", "/content/drive/MyDrive/NeuroScanAI/seg2d/model_seg2d.pt"), map_location=dev)); seg.eval()
@torch.no_grad()
def seg_mask(g):
    if seg is None: return None
    x = torch.from_numpy(np.asarray(Image.fromarray(g).resize((256, 256), Image.BILINEAR), np.float32) / 255.0)[None, None].repeat(1, 3, 1, 1).to(dev)
    mean = torch.tensor([0.485, 0.456, 0.406], device=dev).view(1, 3, 1, 1); std = torch.tensor([0.229, 0.224, 0.225], device=dev).view(1, 3, 1, 1)
    fw = lambda z: torch.sigmoid(seg((z - mean) / std)); p = ((fw(x) + fw(x.flip(-1)).flip(-1)) / 2)[0, 0].cpu().numpy() > 0.5
    lab, n = ndimage.label(p)
    if n > 1: p = lab == (1 + np.argmax(ndimage.sum(p, lab, range(1, n + 1))))   # keep the largest piece
    return np.asarray(Image.fromarray(p.astype(np.uint8) * 255).resize((g.shape[1], g.shape[0]), Image.NEAREST)) > 127

te = df[df.split == "test"].reset_index(drop=True); res, t0 = [], time.time()
for i, r in te.iterrows():
    g, m = load(r); row = dict(image=Path(r["image"]).name, source=r.source, plane=r.plane, label=r.label)
    for name, mm, hide in [("expert_mask", m, False), ("tumor_hidden", m, True), ("seg_mask", seg_mask(g), False)]:
        x = crop(g, mm, hide_tumor=hide) if mm is not None else None
        row[name] = TUM[int(classify(x).argmax())] if x is not None else "no_outline"
    if seg is not None:
        sm = seg_mask(g); row["seg_dice"] = float(2 * (sm & m).sum() / max(sm.sum() + m.sum(), 1))
    res.append(row)
    if i % 300 == 0: print(f"test {i}/{len(te)}, {time.time() - t0:.0f} s", flush=True)
R = pd.DataFrame(res); R.to_csv(OUT / "test_predictions.csv", index=False)
def score(d, col):
    ok = d[d[col] != "no_outline"]
    if not len(ok): return None
    return dict(n=len(d), no_outline=int((d[col] == "no_outline").sum()), balanced_accuracy=round(bacc(ok.label.values, ok[col].values), 4),
                recall={c: round(float((ok[ok.label == c][col] == c).mean()), 3) for c in TUM if (ok.label == c).any()})
out = {"model": "ConvNeXt-T, 3 tumor types, input = crop around the tumor with everything outside tumor + thin rim set to black; 5 folds; flip TTA",
       "note": "expert_mask = crop from the expert outline; seg_mask = crop from the 2D segmentation model (app path); "
               "tumor_hidden = tumor blacked out inside the crop, only the rim left: should fall toward chance (0.333) if the model reads the tumor.",
       "folds_best_validation": {f: (OUT / f"fold{f}" / "done.txt").read_text().strip() for f in range(FOLDS)}}
for src in ["cheng", "brisc"]:
    d = R[R.source == src]
    if len(d): out[src] = {c: score(d, c) for c in ["expert_mask", "seg_mask", "tumor_hidden"]}
b = R[(R.source == "brisc") & (R.plane != "")]
if len(b): out["brisc_by_plane_expert_mask"] = {p: score(b[b.plane == p], "expert_mask") for p in sorted(b.plane.unique())}
json.dump(out, open(OUT / "results_cls2d_crop.json", "w"), indent=2); print(json.dumps(out, indent=2))
print("done. Files in", OUT)
