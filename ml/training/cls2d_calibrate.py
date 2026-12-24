# NeuroScanAI: calibrate the 2D crop classifier (cls2d_crop, 5 folds) with temperature scaling.
# One temperature T for all 5 models: probabilities = mean over models of softmax(mean_logits_k / T),
# mean_logits_k = mean of normal + left-right flipped logits of model k (same TTA as training/test).
# T is fitted on OUT-OF-FOLD validation predictions (each image scored by the model that did NOT train on it),
# then checked once on the Cheng + BRISC test images (expert-outline crops). No training.
# Inputs: /content/input (BRISC + prep2d, same layout as training), NSA_OUT = Drive cls2d_crop (images.csv + fold*/model.pt).
import os, json, random
from pathlib import Path
import numpy as np, pandas as pd
from PIL import Image
from scipy import ndimage
import torch, torch.nn as nn, torch.nn.functional as F, timm
TEST_MODE = bool(os.environ.get("NSA_TEST"))
OUT = Path(os.environ.get("NSA_OUT", "/content/drive/MyDrive/NeuroScanAI/cls2d_crop"))
IMG = 64 if TEST_MODE else 224
TUM = ["glioma", "meningioma", "pituitary"]; THRESH = float(os.environ.get("NSA_THRESH", "0.70"))
dev = "cuda" if torch.cuda.is_available() else "cpu"
df = pd.read_csv(OUT / "images.csv")
missing = [p for p in df.image.head(20) if not os.path.exists(p)]
assert not missing, f"image paths from images.csv not found (run Step 2 first): {missing[:2]}"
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


def new_model():
    return timm.create_model("convnext_tiny.fb_in22k_ft_in1k", pretrained=False, num_classes=3).to(dev)
models = []
for f in range(5 if not TEST_MODE else 2):
    m = new_model(); m.load_state_dict(torch.load(OUT / f"fold{f}" / "model.pt", map_location=dev)); models.append(m.eval())
@torch.no_grad()
def logits(m, rows):
    Z, Y = [], []
    for _, r in rows.iterrows():
        g, mk = load(r); x = crop(g, mk)
        if x is None: continue
        x = x[None].to(dev); Z.append(((m(x) + m(x.flip(-1))) / 2).float().cpu()); Y.append(TUM.index(r.label))
    return torch.cat(Z), torch.tensor(Y)
# 1. out-of-fold validation logits
tv = df[df.split == "trainval"]
parts = [logits(models[f], tv[tv.fold == f]) for f in range(len(models))]
zv = torch.cat([p[0] for p in parts]); yv = torch.cat([p[1] for p in parts])
print("out-of-fold validation images:", len(yv), flush=True)
logT = torch.zeros(1, requires_grad=True); opt = torch.optim.LBFGS([logT], lr=0.1, max_iter=200)
def closure():
    opt.zero_grad(); loss = F.cross_entropy(zv / logT.exp(), yv); loss.backward(); return loss
opt.step(closure); T = float(logT.detach().exp())
def ece(p, y, bins=10):
    conf, pred = p.max(1); e = 0.0
    for lo in np.linspace(0, 1, bins + 1)[:-1]:
        s = (conf > lo) & (conf <= lo + 1 / bins)
        if s.any(): e += float(s.float().mean()) * abs(float((pred[s] == y[s]).float().mean()) - float(conf[s].mean()))
    return round(e, 4)
def summary(p, y):
    return dict(n=int(len(y)), nll=round(float(F.nll_loss(torch.log(p.clamp_min(1e-8)), y)), 4), ece=ece(p, y),
                mean_confidence=round(float(p.max(1).values.mean()), 4), accuracy=round(float((p.argmax(1) == y).float().mean()), 4),
                share_below_threshold=round(float((p.max(1).values < THRESH).float().mean()), 4))
out = {"method": "temperature scaling, one T for all 5 folds; probs = mean_k softmax(mean_flip_logits_k / T); fitted on out-of-fold validation, checked once on test",
       "temperature": round(T, 4), "threshold_for_uncertain": THRESH,
       "validation_oof_before": summary(torch.softmax(zv, 1), yv), "validation_oof_after": summary(torch.softmax(zv / T, 1), yv)}
# 2. test check: the 5-model ensemble, as in the app
for src in ["cheng", "brisc"]:
    rows = df[(df.split == "test") & (df.source == src)]
    if not len(rows): continue
    Zs = [logits(m, rows) for m in models]; y = Zs[0][1]
    for name, t in [("before", 1.0), ("after", T)]:
        p = torch.stack([torch.softmax(z / t, 1) for z, _ in Zs]).mean(0)
        out[f"test_{src}_{name}"] = summary(p, y)
out["note"] = "Crops from the expert outline. In the app the crop comes from the 2D segmentation outline. share_below_threshold = how often the app would show Uncertain."
json.dump(out, open(OUT / "calibration_cls2d_crop.json", "w"), indent=2); print(json.dumps(out, indent=2))
print("done. Saved", OUT / "calibration_cls2d_crop.json", flush=True)
