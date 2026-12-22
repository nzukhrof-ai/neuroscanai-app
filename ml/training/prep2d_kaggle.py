# NeuroScanAI Phase 1, step 3 (2D): Cheng (Figshare) -> PNG + masks, patient-level splits that respect the
# confirmed duplicates, and a clean BRISC external test list (overlaps with Cheng removed).
# CPU notebook. Inputs: Cheng download notebook, BRISC 2025 dataset.
import glob, os, re, json, time
from pathlib import Path
import numpy as np, pandas as pd, h5py
from PIL import Image

T0 = time.time()
OUT = Path("/kaggle/working/prep2d")
for d in ["images", "masks"]: (OUT / "cheng" / d).mkdir(parents=True, exist_ok=True)
SEED = 42
LABELS = {1: "meningioma", 2: "glioma", 3: "pituitary"}

def find(name, kind="dir"):
    for depth in range(1, 7):
        for h in glob.glob("/kaggle/input/" + "*/" * depth + name):
            if (kind == "dir") == os.path.isdir(h): return Path(h)
    return None

def to_u8(a):
    lo, hi = np.percentile(a, [0.5, 99.5])
    return (np.clip((a - lo) / max(hi - lo, 1e-6), 0, 1) * 255).astype(np.uint8)

# ---------- 1. Cheng: .mat -> PNG (same 8-bit form as BRISC JPGs, so external testing is fair) ----------
cheng = find("cheng"); assert cheng, "attach the Cheng download notebook"
rows = []
for p in sorted(cheng.rglob("*.mat"), key=lambda x: (len(x.stem), x.stem)):
    if p.name.startswith("._") or "__MACOSX" in str(p): continue
    try: f = h5py.File(p, "r")
    except OSError: continue
    with f:
        if "cjdata" not in f: continue
        cj = f["cjdata"]
        lab = int(np.array(cj["label"]).squeeze())
        pid = "".join(chr(int(c)) for c in np.array(cj["PID"]).flatten())
        img, msk = np.array(cj["image"]).T.astype(np.float32), np.array(cj["tumorMask"]).T > 0
    case = f"CH_{int(p.stem):04d}"
    Image.fromarray(to_u8(img)).save(OUT / "cheng/images" / f"{case}.png")
    Image.fromarray(msk.astype(np.uint8)).save(OUT / "cheng/masks" / f"{case}.png")   # 0/1
    ys, xs = np.nonzero(msk)
    rows.append(dict(case=case, src=p.stem, patient_id=f"CHENG-{pid}", tumor_type=LABELS[lab],
                     h=img.shape[0], w=img.shape[1], tumor_px=int(msk.sum()),
                     cy=float(ys.mean() / img.shape[0]) if len(ys) else np.nan,
                     cx=float(xs.mean() / img.shape[1]) if len(xs) else np.nan))
df = pd.DataFrame(rows)
print(f"Cheng: {len(df)} slices, {df.patient_id.nunique()} patients  {time.time()-T0:.0f}s", flush=True)
print(df.tumor_type.value_counts().to_string(), flush=True)

# ---------- 2. duplicates: strict check (the audit's 64-bit dHash gave tens of thousands of false pairs,
# because MRI slices share a dark background and a similar layout) ----------
# candidate: 256-bit dHash within 20 bits (also left-right flipped); confirmed: correlation >= 0.985 of
# 64x64 z-scored thumbnails cropped to the head. Only confirmed pairs are used.
def thumb(a):
    a = a.astype(np.float32)
    m = a > np.percentile(a, 5) + 1e-3
    ys, xs = np.nonzero(m)
    if len(ys): a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    t = np.asarray(Image.fromarray(a).resize((64, 64), Image.BILINEAR), dtype=np.float32)
    return (t - t.mean()) / (t.std() + 1e-6)
def dh(t):
    s = np.asarray(Image.fromarray(t).resize((17, 16), Image.BILINEAR))
    return np.packbits((s[:, 1:] > s[:, :-1]).flatten()).view(np.uint64)   # 4 x uint64
brisc_cls = find("classification_task")
items = []  # (dataset, case, label, thumbnail)
for r in df.itertuples():
    items.append(("cheng", r.case, r.tumor_type, thumb(np.asarray(Image.open(OUT / "cheng/images" / f"{r.case}.png")))))
for p in sorted(brisc_cls.rglob("*.jp*g")):
    items.append(("brisc", p.stem, p.parent.name.lower().replace("notumor", "no_tumor"), thumb(np.asarray(Image.open(p).convert("L")))))
T = np.stack([it[3] for it in items]); TF = T[:, :, ::-1].copy()
H = np.stack([dh(t) for t in T]); HF = np.stack([dh(t) for t in TF])
LUT8 = np.array([bin(i).count("1") for i in range(256)], np.uint8)
def dist(A, B):  # A (n,4) uint64, B (m,4) -> (n,m) Hamming distance
    x = A[:, None, :] ^ B[None, :, :]
    return LUT8[x.view(np.uint8)].reshape(len(A), len(B), -1).sum(-1)
pairs = []
Tf = T.reshape(len(T), -1) / T[0].size; TFf = TF.reshape(len(T), -1)
for i0 in range(0, len(H), 512):
    d = np.minimum(dist(H[i0:i0 + 512], H), dist(H[i0:i0 + 512], HF))
    for a, b in zip(*np.nonzero(d <= 20)):
        a += i0
        if b <= a: continue
        c = max(float(Tf[a] @ T[b].ravel()), float(Tf[a] @ TFf[b]))
        if c >= 0.985: pairs.append((a, b, c))
print(f"confirmed near-duplicate pairs: {len(pairs)}  {time.time()-T0:.0f}s", flush=True)
cid = {it[1]: it for it in items}
pid_of = dict(zip(df.case, df.patient_id))
dup = pd.DataFrame([dict(a_dataset=items[a][0], a_case=items[a][1], a_label=items[a][2],
                         b_dataset=items[b][0], b_case=items[b][1], b_label=items[b][2], corr=round(c, 4))
                    for a, b, c in pairs])
if len(dup):
    dup["a_patient"] = dup.a_case.map(pid_of); dup["b_patient"] = dup.b_case.map(pid_of)
    dup["label_conflict"] = dup.a_label != dup.b_label
else:
    dup = pd.DataFrame(columns=["a_dataset", "a_case", "a_label", "b_dataset", "b_case", "b_label", "corr",
                                "a_patient", "b_patient", "label_conflict"])
dup.to_csv(OUT / "duplicates_2d_confirmed.csv", index=False)
kinds = np.where((dup.a_dataset == dup.b_dataset), dup.a_dataset + "-" + dup.b_dataset, "cheng-brisc")
print(pd.Series(kinds).value_counts().to_string() if len(dup) else "none", flush=True)
# same image under two Cheng patient IDs -> treat as one patient group (union-find), so they share a split
parent = {p: p for p in df.patient_id}
def root(x):
    while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
    return x
same = dup[(dup.a_dataset == "cheng") & (dup.b_dataset == "cheng") & (dup.a_patient != dup.b_patient)]
for a, b in zip(same.a_patient, same.b_patient):
    if a in parent and b in parent: parent[root(a)] = root(b)
df["group"] = df.patient_id.map(root)
print(f"patient groups after merging duplicates: {df.group.nunique()} (merged {df.patient_id.nunique() - df.group.nunique()})", flush=True)
conf = dup[(dup.a_dataset == "cheng") & (dup.b_dataset == "cheng") & dup.label_conflict.astype(bool)]
bad = set(pd.concat([conf.a_case, conf.b_case])) if len(conf) else set()
df["drop"] = df.case.isin(bad)   # same picture, two different tumor types: cannot trust either label
print("Cheng slices dropped for label conflict:", len(bad), flush=True)

# ---------- 3. split by patient group: 20% locked test + 5 folds ----------
from sklearn.model_selection import StratifiedGroupKFold
keep = df[~df["drop"]].reset_index(drop=True)
_, te = next(StratifiedGroupKFold(5, shuffle=True, random_state=SEED).split(keep, keep.tumor_type, keep.group))
test_groups = set(keep.group.iloc[te])
df["split"] = np.where(df["drop"], "dropped", np.where(df.group.isin(test_groups), "test", "trainval"))
df["fold"] = -1
tv = df[df.split == "trainval"].reset_index()
for k, (_, va) in enumerate(StratifiedGroupKFold(5, shuffle=True, random_state=SEED)
                            .split(tv, tv.tumor_type, tv.group)):
    df.loc[tv.loc[va, "index"], "fold"] = k
assert df[df.split != "dropped"].groupby("group").split.nunique().max() == 1
print(pd.crosstab(df.tumor_type, df.split).to_string(), flush=True)
df.to_csv(OUT / "cheng_cases.csv", index=False)

# ---------- 4. BRISC external test (never trained on), overlaps with Cheng removed ----------
brisc = find("classification_task"); seg = find("segmentation_task")
plane = {"ax": "axial", "co": "coronal", "sa": "sagittal"}
cls = {"glioma": "glioma", "meningioma": "meningioma", "pituitary": "pituitary", "no_tumor": "no_tumor", "notumor": "no_tumor"}
br = []
for img in sorted(brisc.rglob("*.jp*g")):
    m = re.search(r"_(ax|co|sa)_", img.name)
    stem = img.stem
    mask = None
    if seg:
        cand = list(seg.glob(f"*/masks/{stem}.png"))
        mask = str(cand[0]) if cand else None
    br.append(dict(case=stem, path=str(img), tumor_type=cls.get(img.parent.name.lower(), img.parent.name),
                   source_split=img.parent.parent.name, plane=plane.get(m.group(1), "") if m else "", mask=mask))
br = pd.DataFrame(br)
cross = dup[((dup.a_dataset == "cheng") & (dup.b_dataset == "brisc")) | ((dup.a_dataset == "brisc") & (dup.b_dataset == "cheng"))]
ov = set(np.where(cross.a_dataset == "brisc", cross.a_case, cross.b_case))
br["overlaps_cheng"] = br.case.isin(ov)
bd = dup[(dup.a_dataset == "brisc") & (dup.b_dataset == "brisc")]
br["dup_within_brisc"] = br.case.isin(set(bd.b_case))   # keep the first of each pair
br["use"] = ~br.overlaps_cheng & ~br.dup_within_brisc
br.to_csv(OUT / "brisc_external.csv", index=False)
print(f"BRISC: {len(br)} images, {int(br.overlaps_cheng.sum())} overlap Cheng, "
      f"{int(br.dup_within_brisc.sum())} repeated inside BRISC, {int(br.use.sum())} kept; with masks: {br['mask'].notna().sum()}",
      flush=True)

rep = ["# Phase 1 step 3: 2D preparation report", "",
       f"Cheng: {len(df)} slices, {df.patient_id.nunique()} patients, {df.group.nunique()} patient groups after duplicate merge.",
       f"Dropped for label conflict: {int(df['drop'].sum())}.", "",
       "## Cheng split (by patient group)", pd.crosstab(df.tumor_type, df.split).to_markdown(), "",
       "## BRISC external test", br.groupby(["tumor_type", "use"]).size().unstack(fill_value=0).to_markdown(), "",
       f"Overlap with Cheng removed: {int(br.overlaps_cheng.sum())}. Repeats inside BRISC removed: {int(br.dup_within_brisc.sum())}.",
       "Note: BRISC has no patient IDs, so slices of one patient may repeat; dHash catches only near-identical images.",
       f"Runtime: {time.time()-T0:.0f}s"]
(OUT / "prep2d_report.md").write_text("\n".join(rep))
print("\n".join(rep)); print("DONE prep2d", flush=True)
