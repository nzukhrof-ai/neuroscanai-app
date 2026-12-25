# NeuroScanAI Task A: 2D tumor segmentation (one MRI image in, tumor outline out).
# Runs on Kaggle (Add Input briscdataset/brisc2025) or Colab (NSA_BRISC=folder with the downloaded dataset, NSA_OUT=Drive folder).
# Saves last.pt every epoch: run again after a disconnect and it resumes.
# Model: U-Net with an ImageNet ResNet34 encoder. Test set: BRISC official test split, used once at the end.
import os, re, json, time, random, glob
from pathlib import Path
import numpy as np, pandas as pd
from PIL import Image

SEED, IMG, BS, MAX_EPOCHS, PATIENCE = 42, 256, 8, 100, 15
TEST_MODE = bool(os.environ.get("NSA_TEST"))           # tiny fake data, only for checking the code
OUT = Path(os.environ.get("NSA_OUT", "/kaggle/working/seg2d")); OUT.mkdir(parents=True, exist_ok=True)
if TEST_MODE: MAX_EPOCHS, PATIENCE = 2, 2

import torch, torch.nn as nn, torch.nn.functional as F
import segmentation_models_pytorch as smp
random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
dev = "cuda" if torch.cuda.is_available() else "cpu"
if dev == "cpu" and not TEST_MODE:
    raise SystemExit("No GPU. In Kaggle: Settings -> Accelerator -> GPU T4 x2, then restart.")
print("device:", dev, torch.cuda.get_device_name(0) if dev == "cuda" else "", flush=True)

# ---------- 1. find the BRISC segmentation images and masks ----------
def find_seg_root():
    if TEST_MODE: return Path(os.environ["NSA_TEST"])
    base = os.environ.get("NSA_BRISC", "/kaggle/input")
    hits = [Path(h) for h in glob.glob(f"{base}/**/segmentation_task", recursive=True) if os.path.isdir(h)]
    if not hits: raise SystemExit("segmentation_task not found: Add Input -> Datasets -> briscdataset/brisc2025")
    return hits[0]
root = find_seg_root(); print("BRISC segmentation folder:", root, flush=True)
CLS = {"gl": "glioma", "me": "meningioma", "pi": "pituitary", "nt": "no_tumor"}
rows = []
for split in ["train", "test"]:
    imgs = sorted(p for p in (root / split).rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png") and "mask" not in p.parent.name.lower())
    for p in imgs:
        m = next(iter((root / split).rglob(f"masks/{p.stem}.png")), None)
        code = re.search(r"_(gl|me|pi|nt)_", p.name)
        rows.append(dict(split=split, image=str(p), mask=str(m) if m else "", tumor_type=CLS[code.group(1)] if code else "unknown"))
df = pd.DataFrame(rows)
print(pd.crosstab(df.tumor_type, df.split).to_string(), flush=True)
print("images without a mask file (treated as empty mask):", int((df["mask"] == "").sum()), flush=True)
assert len(df[df.split == "train"]) and len(df[df.split == "test"]), "train or test images missing"

# ---------- 2. near-duplicate check between train and test (BRISC repeats images) ----------
def dhash(path, n=8):
    a = np.asarray(Image.open(path).convert("L").resize((n + 1, n), Image.BILINEAR), dtype=np.int16)
    return np.packbits((a[:, 1:] > a[:, :-1]).ravel())
H = np.stack([dhash(p) for p in df.image]); bits = np.unpackbits(H, axis=1)
tr_idx, te_idx = np.where(df.split == "train")[0], np.where(df.split == "test")[0]
dup = np.zeros(len(df), bool)
for i in te_idx:   # Hamming distance <= 2 of 64 bits = practically the same picture
    if ((bits[tr_idx] != bits[i]).sum(1) <= 2).any(): dup[i] = True
df["test_copy_of_train"] = dup
print(f"test images that are near-copies of a training image: {int(dup.sum())} of {len(te_idx)}", flush=True)

# ---------- 3. validation split: 10% of train, stratified by tumor type ----------
tr = df[df.split == "train"].copy(); te = df[df.split == "test"].copy()
tr["val"] = False
for t, g in tr.groupby("tumor_type"):
    k = max(1, int(round(0.1 * len(g)))); tr.loc[g.sample(k, random_state=SEED).index, "val"] = True
trn, val = tr[~tr.val], tr[tr.val]
df.to_csv(OUT / "split.csv", index=False)
print(f"train {len(trn)}, validation {len(val)}, test {len(te)}", flush=True)

# ---------- 4. data ----------
def load(img_p, mask_p, size=IMG):
    x = np.asarray(Image.open(img_p).convert("L").resize((size, size), Image.BILINEAR), np.float32) / 255.0
    if mask_p:
        y = (np.asarray(Image.open(mask_p).convert("L").resize((size, size), Image.NEAREST)) > 127).astype(np.float32)
    else:
        y = np.zeros((size, size), np.float32)
    return x, y
class DS(torch.utils.data.Dataset):
    def __init__(s, d, aug): s.d, s.aug = d.reset_index(drop=True), aug
    def __len__(s): return len(s.d)
    def __getitem__(s, i):
        r = s.d.iloc[i]; x, y = load(r.image, r["mask"])
        x, y = torch.from_numpy(x)[None], torch.from_numpy(y)[None]
        if s.aug:
            if random.random() < 0.5: x, y = x.flip(-1), y.flip(-1)
            if random.random() < 0.5: x, y = x.flip(-2), y.flip(-2)
            ang = random.uniform(-15, 15) * np.pi / 180
            th = torch.tensor([[np.cos(ang), -np.sin(ang), 0], [np.sin(ang), np.cos(ang), 0]], dtype=torch.float32)[None]
            g = F.affine_grid(th, (1, 1, IMG, IMG), align_corners=False)
            x = F.grid_sample(x[None], g, align_corners=False)[0]; y = (F.grid_sample(y[None], g, mode="nearest", align_corners=False)[0] > 0.5).float()
            x = (x * random.uniform(0.9, 1.1) + random.uniform(-0.05, 0.05)).clamp(0, 1)
        return x.repeat(3, 1, 1), y   # grayscale copied to 3 channels for the ImageNet encoder
mk = lambda d, aug, sh: torch.utils.data.DataLoader(DS(d, aug), batch_size=BS, shuffle=sh, num_workers=2, drop_last=sh)

# ---------- 5. model, loss, optimizer ----------
model = smp.Unet("resnet34", encoder_weights=None if TEST_MODE else "imagenet", in_channels=3, classes=1).to(dev)
mean = torch.tensor([0.485, 0.456, 0.406], device=dev).view(1, 3, 1, 1); std = torch.tensor([0.229, 0.224, 0.225], device=dev).view(1, 3, 1, 1)
fwd = lambda x: model((x - mean) / std)
dice_loss = smp.losses.DiceLoss("binary", from_logits=True)
bce = nn.BCEWithLogitsLoss()
opt = torch.optim.AdamW([{"params": model.encoder.parameters(), "lr": 1e-4},
                         {"params": list(model.decoder.parameters()) + list(model.segmentation_head.parameters()), "lr": 1e-3}],
                        weight_decay=1e-4)
sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=MAX_EPOCHS)
scaler = torch.amp.GradScaler(enabled=dev == "cuda")

def predict(d):
    model.eval(); P = []
    with torch.no_grad(), torch.autocast(dev, enabled=dev == "cuda"):
        for x, _ in mk(d, False, False):
            x = x.to(dev); p = (torch.sigmoid(fwd(x)) + torch.sigmoid(fwd(x.flip(-1))).flip(-1)) / 2   # flip TTA
            P.append(p.float().cpu().numpy()[:, 0])
    return np.concatenate(P)
def dice_iou(p, y):
    if p.sum() == 0 and y.sum() == 0: return 1.0, 1.0
    inter = (p & y).sum(); return 2 * inter / (p.sum() + y.sum()), inter / (p | y).sum()

# ---------- 6. train: keep the best validation Dice, stop after PATIENCE epochs without gain ----------
best, bad, log, start = -1, 0, [], 0
ck = OUT / "last.pt"
if ck.exists():   # resume after a disconnect: model, optimizer, scheduler, early-stop counters
    c = torch.load(ck, map_location=dev, weights_only=False)
    model.load_state_dict(c["model"]); opt.load_state_dict(c["opt"]); sched.load_state_dict(c["sched"]); scaler.load_state_dict(c["scaler"])
    best, bad, log, start = c["best"], c["bad"], c["log"], c["epoch"] + 1
    random.setstate(c["py_rng"]); np.random.set_state(c["np_rng"]); torch.set_rng_state(c["torch_rng"])
    print(f"resumed after epoch {c['epoch']} (best validation Dice {best:.4f})", flush=True)
for ep in range(start, MAX_EPOCHS):
    if bad >= PATIENCE: break
    model.train(); t0, tl = time.time(), []
    for x, y in mk(trn, True, True):
        x, y = x.to(dev), y.to(dev); opt.zero_grad(set_to_none=True)
        with torch.autocast(dev, enabled=dev == "cuda"):
            o = fwd(x); loss = dice_loss(o, y) + bce(o, y)
        scaler.scale(loss).backward(); scaler.step(opt); scaler.update(); tl.append(loss.item())
    sched.step()
    pv = predict(val) > 0.5; yv = np.stack([load(r.image, r.mask)[1] for r in val.itertuples()]) > 0.5
    vd = float(np.mean([dice_iou(a, b)[0] for a, b in zip(pv, yv) if b.sum() > 0]))   # tumor images only
    log.append(dict(epoch=ep, train_loss=float(np.mean(tl)), val_dice_tumor=vd, seconds=round(time.time() - t0, 1)))
    print(f"epoch {ep}: train loss {np.mean(tl):.4f}, validation Dice (tumor images) {vd:.4f}, {time.time() - t0:.0f} s", flush=True)
    if vd > best:
        best, bad = vd, 0; torch.save(model.state_dict(), OUT / "model_seg2d.pt")
    else:
        bad += 1
    torch.save(dict(model=model.state_dict(), opt=opt.state_dict(), sched=sched.state_dict(), scaler=scaler.state_dict(),
                    epoch=ep, best=best, bad=bad, log=log, py_rng=random.getstate(), np_rng=np.random.get_state(),
                    torch_rng=torch.get_rng_state()), ck)
    if bad >= PATIENCE: print("no gain for", PATIENCE, "epochs: stop", flush=True); break
pd.DataFrame(log).to_csv(OUT / "train_log.csv", index=False)

# ---------- 7. test ONCE on the BRISC test split ----------
model.load_state_dict(torch.load(OUT / "model_seg2d.pt", map_location=dev, weights_only=True))
pt = predict(te) > 0.5
from scipy import ndimage
def hd95(p, y):
    if p.sum() == 0 or y.sum() == 0: return np.nan
    sp = p ^ ndimage.binary_erosion(p); sy = y ^ ndimage.binary_erosion(y)
    dy = ndimage.distance_transform_edt(~sy); dp = ndimage.distance_transform_edt(~sp)
    return float(np.percentile(np.concatenate([dy[sp], dp[sy]]), 95))
res = []
for r, p in zip(te.itertuples(), pt):
    y = load(r.image, r.mask)[1] > 0.5; d, i = dice_iou(p, y)
    res.append(dict(image=Path(r.image).name, tumor_type=r.tumor_type, copy_of_train=r.test_copy_of_train,
                    has_tumor=bool(y.sum()), predicted_pixels=int(p.sum()), dice=d, iou=i, hd95_px=hd95(p, y)))
R = pd.DataFrame(res); R.to_csv(OUT / "test_per_image.csv", index=False)
def summary(R):
    tum = R[R.has_tumor]; out = {"n_images": len(R), "n_tumor_images": len(tum),
        "dice_mean": float(tum.dice.mean()), "iou_mean": float(tum.iou.mean()), "hd95_px_median": float(tum.hd95_px.median()), "per_class": {}}
    for t, g in tum.groupby("tumor_type"):
        out["per_class"][t] = dict(n=len(g), dice=float(g.dice.mean()), iou=float(g.iou.mean()), hd95_px_median=float(g.hd95_px.median()))
    nt = R[~R.has_tumor]
    out["no_tumor_images"] = len(nt); out["no_tumor_false_alarms"] = int((nt.predicted_pixels > 0).sum())
    return out
results = {"model": "U-Net, ResNet34 encoder (ImageNet), 256 px, Dice+BCE, flip TTA, threshold 0.5",
           "seed": SEED, "best_validation_dice": best, "epochs_run": len(log),
           "test_all": summary(R), "test_without_copies_of_train": summary(R[~R.copy_of_train]),
           "note": "Dice and IoU are over images that have a tumor; false alarms are no-tumor images with any predicted pixel."}
json.dump(results, open(OUT / "results_seg2d.json", "w"), indent=2)
print(json.dumps(results, indent=2), flush=True)

# ---------- 8. ten example pictures: image, true outline (green), predicted outline (red) ----------
ex = OUT / "examples"; ex.mkdir(exist_ok=True)
pick = R[R.has_tumor].sample(min(10, int(R.has_tumor.sum())), random_state=SEED).index
for j in pick:
    r = te.iloc[j]; x, y = load(r.image, r["mask"]); p = pt[j]
    rgb = np.repeat((x * 255).astype(np.uint8)[..., None], 3, 2)
    for m, col in [(y > 0.5, (0, 255, 0)), (p, (255, 0, 0))]:
        edge = m ^ ndimage.binary_erosion(m); rgb[edge] = col
    Image.fromarray(rgb).resize((512, 512), Image.NEAREST).save(ex / f"{Path(r.image).stem}_dice{R.loc[j, 'dice']:.2f}.png")
print("done. Files in", OUT, ": model_seg2d.pt, results_seg2d.json, test_per_image.csv, train_log.csv, split.csv, examples/", flush=True)
