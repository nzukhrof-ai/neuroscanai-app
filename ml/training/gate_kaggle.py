# NeuroScanAI Phase 1: Gate 2 "is this a brain MRI?" (2D). GPU notebook, internet on.
# Inputs: prep2d notebook output (Cheng PNGs + BRISC list); optional: ixi notebook output (healthy slices).
# Brain = Cheng, BRISC train split, IXI slices.  Not brain = MedMNIST (X-ray, CT, skin photos, pathology) + CIFAR-10 photos.
# Honest test: brain = BRISC test split (+ held-out IXI), not brain = modalities NEVER seen in training
# (breast ultrasound, retina photos, blood microscopy, retinal OCT, CIFAR-100 photos).
import glob, json, os, subprocess, sys, time, urllib.request
from pathlib import Path
import numpy as np, pandas as pd
from PIL import Image
T0 = time.time()
OUT = Path("/kaggle/working/gate"); OUT.mkdir(parents=True, exist_ok=True)
TMP = Path("/kaggle/temp/gate"); TMP.mkdir(parents=True, exist_ok=True)
SZ, PER_SET, SEED = 128, globals().get("PER_SET", 3000), 42
rng = np.random.default_rng(SEED)
if not os.environ.get("NSA_TEST"):
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "timm"], check=True)

def find(name):
    for depth in range(1, 7):
        for h in glob.glob("/kaggle/input/" + "*/" * depth + name):
            if os.path.isdir(h): return Path(h)

def to_u8(a):
    a = np.asarray(a, np.float32)
    lo, hi = np.percentile(a, [0.5, 99.5])
    return (np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1) * 255).astype(np.uint8)
def norm_img(im):   # any image -> SZ x SZ grayscale uint8 (MRI is grayscale; colour inputs are judged in grey too)
    im = Image.fromarray(im) if isinstance(im, np.ndarray) else im
    return np.asarray(im.convert("L").resize((SZ, SZ), Image.BILINEAR), np.uint8)

# ---------- brain MRI ----------
P = find("prep2d"); assert P, "attach the prep2d notebook output"
cheng = pd.read_csv(P / "cheng_cases.csv"); brisc = pd.read_csv(P / "brisc_external.csv")
pick = lambda lst, n: [lst[i] for i in rng.permutation(len(lst))[:n]]
brain_tr = [norm_img(Image.open(P / "cheng/images" / f"{c}.png")) for c in pick(list(cheng.case), PER_SET)]
brain_tr += [norm_img(Image.open(p)) for p in pick(list(brisc[brisc.source_split == "train"].path), PER_SET)]
brain_te = [norm_img(Image.open(p)) for p in brisc[brisc.source_split == "test"].path]
ixi = find("ixi")
if ixi:
    import nibabel as nib
    subs = sorted({f.name.split("_")[0] for f in ixi.glob("IXI*_T1.nii.gz")}); subs = pick(subs, len(subs))
    def slices(sid):
        v = np.asanyarray(nib.as_closest_canonical(nib.load(ixi / f"{sid}_T1.nii.gz")).dataobj).astype(np.float32)
        out = []
        for ax in range(3):   # sagittal, coronal, axial middle-ish slices
            k = int(v.shape[ax] * rng.uniform(0.35, 0.65))
            out.append(norm_img(to_u8(np.rot90(np.take(v, k, axis=ax)))))
        return out
    cut = int(len(subs) * 0.8)
    for s in subs[:cut]: brain_tr += slices(s)
    for s in subs[cut:]: brain_te += slices(s)
print(f"brain: train {len(brain_tr)}, test {len(brain_te)}  (IXI {'yes' if ixi else 'not attached'})", flush=True)

# ---------- not brain ----------
MM = "https://zenodo.org/records/10519652/files/{}_128.npz?download=1"
TRAIN_NEG = {"pneumoniamnist": "chest X-ray", "organamnist": "abdominal CT", "dermamnist": "skin photo", "pathmnist": "pathology"}
TEST_NEG = {"breastmnist": "breast ultrasound", "retinamnist": "retina photo", "bloodmnist": "blood microscopy", "octmnist": "retinal OCT"}
def medmnist(name, split, n):
    f = TMP / f"{name}.npz"
    if not f.exists(): urllib.request.urlretrieve(MM.format(name), f)
    x = np.load(f)[f"{split}_images"]
    return [norm_img(x[i]) for i in rng.permutation(len(x))[:n]]
def cifar(which, n):
    import torchvision
    ds = (torchvision.datasets.CIFAR10 if which == 10 else torchvision.datasets.CIFAR100)(str(TMP), train=(which == 10), download=True)
    return [norm_img(ds.data[i]) for i in rng.permutation(len(ds.data))[:n]]
neg_tr, neg_te, neg_te_src = [], [], []
for k in TRAIN_NEG: neg_tr += medmnist(k, "train", PER_SET // 2)
neg_tr += cifar(10, PER_SET // 2)
for k, v in TEST_NEG.items():
    x = medmnist(k, "test", 500); neg_te += x; neg_te_src += [v] * len(x)
x = cifar(100, 1000); neg_te += x; neg_te_src += ["photo (CIFAR-100)"] * len(x)
print(f"not brain: train {len(neg_tr)}, test {len(neg_te)}  {time.time()-T0:.0f}s", flush=True)

# ---------- train a small pretrained model ----------
import torch, timm, torch.nn as nn
import torchvision.transforms as T
dev = "cuda" if torch.cuda.is_available() else "cpu"
X = brain_tr + neg_tr; Y = [1] * len(brain_tr) + [0] * len(neg_tr)
idx = rng.permutation(len(X)); nva = len(X) // 10
va_i, tr_i = idx[:nva], idx[nva:]
tf_tr = T.Compose([T.ToPILImage(), T.RandomResizedCrop(SZ, scale=(0.6, 1)), T.RandomHorizontalFlip(), T.RandomRotation(15),
                   T.ColorJitter(0.3, 0.3), T.Grayscale(3), T.ToTensor(), T.Normalize([0.5] * 3, [0.25] * 3)])
tf_ev = T.Compose([T.ToPILImage(), T.Grayscale(3), T.ToTensor(), T.Normalize([0.5] * 3, [0.25] * 3)])
class DS(torch.utils.data.Dataset):
    def __init__(s, xs, ys, tf): s.x, s.y, s.tf = xs, ys, tf
    def __len__(s): return len(s.x)
    def __getitem__(s, i): return s.tf(s.x[i]), s.y[i]
dl = lambda xs, ys, tf, sh: torch.utils.data.DataLoader(DS(xs, ys, tf), batch_size=64, shuffle=sh, num_workers=2)
model = timm.create_model("resnet18.a1_in1k", pretrained="NSA_TEST" not in os.environ, num_classes=1).to(dev)
opt = torch.optim.AdamW(model.parameters(), 3e-4, weight_decay=0.05)
EPOCHS = globals().get("EPOCHS", 4)
def scores(xs):
    model.eval(); out = []
    with torch.no_grad():
        for x, _ in dl(xs, [0] * len(xs), tf_ev, False): out.append(torch.sigmoid(model(x.to(dev))).squeeze(1).cpu())
    return torch.cat(out).numpy()
for ep in range(EPOCHS):
    model.train()
    for x, y in dl([X[i] for i in tr_i], [Y[i] for i in tr_i], tf_tr, True):
        loss = nn.functional.binary_cross_entropy_with_logits(model(x.to(dev)).squeeze(1), y.float().to(dev))
        opt.zero_grad(); loss.backward(); opt.step()
    sv = scores([X[i] for i in va_i]); yv = np.array([Y[i] for i in va_i])
    print(f"epoch {ep}: val acc {((sv > 0.5) == yv).mean():.4f}  {time.time()-T0:.0f}s", flush=True)
# threshold: keep 99.5% of real brain MRIs (rejecting a real scan is the costlier mistake here)
thr = float(np.quantile(sv[yv == 1], 0.005))
sb, sn = scores(brain_te), scores(neg_te)
res = {"threshold": thr, "brain_test_kept": float((sb >= thr).mean()), "brain_test_n": len(sb),
       "unseen_non_brain_rejected": float((sn < thr).mean()), "unseen_non_brain_n": len(sn),
       "rejected_by_source": {s: float((sn[np.array(neg_te_src) == s] < thr).mean()) for s in sorted(set(neg_te_src))}}
torch.save(model.state_dict(), OUT / "gate2_resnet18.pt")
json.dump(res, open(OUT / "gate_results.json", "w"), indent=1)
rep = ["# Gate 2: is this a brain MRI?", "",
       f"Threshold {thr:.3f} (set to keep 99.5% of validation brain MRIs).", "",
       f"- Brain MRI test (BRISC test split{' + held-out IXI' if ixi else ''}): {res['brain_test_kept']:.1%} accepted of {len(sb)}",
       f"- Non-brain images from types never seen in training: {res['unseen_non_brain_rejected']:.1%} rejected of {len(sn)}", "",
       "| Unseen image type | Rejected |", "| --- | --- |"] + [f"| {k} | {v:.1%} |" for k, v in res["rejected_by_source"].items()] + [
       "", "Not covered yet: brain CT, non-brain MRI (knee, spine). Add them before claiming the gate handles all medical images.",
       f"Runtime: {(time.time()-T0)/60:.0f} min"]
(OUT / "gate_report.md").write_text("\n".join(rep)); print("\n".join(rep)); print("DONE gate", flush=True)
