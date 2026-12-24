# NeuroScanAI Phase 1, step 3 (3D): harmonize labels, skull-strip pituitary, make patient-level splits.
# Runs on Kaggle with GPU (HD-BET). Inputs: the 3 download notebooks (brats_gli, brats_men, pituitary).
# Output: /kaggle/working/prep3d/  (small: labels + stripped pituitary + tables; BraTS images are NOT copied,
# the training notebook links to them directly).
import glob, os, re, json, subprocess, sys, time
from pathlib import Path
import numpy as np, pandas as pd, nibabel as nib
from scipy import ndimage

T0 = time.time()
OUT = Path("/kaggle/working/prep3d")
for d in ["labels", "images_pit", "brainmask_pit"]:
    (OUT / d).mkdir(parents=True, exist_ok=True)
SEED = 42
KEEP_MIN = 0.99          # a brain mask must keep >= 99% of the tumor
SHARE_OK = 0.98          # ... in at least 98% of pituitary cases

def find_dir(name):
    for depth in range(1, 6):
        hits = [h for h in glob.glob("/kaggle/input/" + "*/" * depth + name) if os.path.isdir(h)]
        if hits: return Path(hits[0])
    raise SystemExit(f"input folder {name} not found: attach the download notebook")

# ---------- 1. list cases ----------
rows = []
case_re = re.compile(r"^BraTS-([A-Z]+)-(\d{5})-(\d{3})$")
for ds, ttype in [("brats_gli", "glioma"), ("brats_men", "meningioma")]:
    root = find_dir(ds)
    for c in sorted(p for p in root.rglob("BraTS-*") if p.is_dir() and case_re.match(p.name)):
        tag, pnum, tp = case_re.match(c.name).groups()
        f = lambda s: next(iter(c.glob(f"*-{s}.nii*")), None)
        rows.append(dict(case=f"{tag}_{pnum}_{tp}", dataset=ds, tumor_type=ttype, patient_id=f"{tag}-{pnum}",
                         t1c=str(f("t1c") or ""), t2=str(f("t2w") or ""), seg=str(f("seg") or "")))
pit_root = find_dir("pituitary")
for t1 in sorted(pit_root.rglob("*_T1.nii*")):
    pid = t1.name.split("_T1")[0]
    t2 = next(iter(t1.parent.glob(f"{pid}_T2.nii*")), None)
    seg = next(iter(t1.parent.glob(f"{pid}_tumour.nii*")), None)
    rows.append(dict(case=f"PIT_{pid}", dataset="pituitary", tumor_type="pituitary", patient_id=f"PIT-{pid}",
                     t1c=str(t1), t2=str(t2 or ""), seg=str(seg or "")))
df = pd.DataFrame(rows)
df["has_t2"] = df.t2 != ""
print(df.groupby("dataset").agg(cases=("case", "size"), patients=("patient_id", "nunique"),
                                with_t2=("has_t2", "sum")).to_string(), flush=True)
assert (df.seg != "").all() and (df.t1c != "").all(), "case without T1C or mask: fix before training"

# ---------- 2. patient-level split: 20% locked test + 5 folds ----------
from sklearn.model_selection import StratifiedGroupKFold
pat = df.groupby("patient_id").tumor_type.first().reset_index()
sg = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEED)
_, test_idx = next(sg.split(pat, pat.tumor_type, groups=pat.patient_id))
test_pat = set(pat.patient_id.iloc[test_idx])
df["split"] = np.where(df.patient_id.isin(test_pat), "test", "trainval")
df["fold"] = -1
tv = df[df.split == "trainval"].reset_index()
for k, (_, va) in enumerate(StratifiedGroupKFold(5, shuffle=True, random_state=SEED)
                            .split(tv, tv.tumor_type, groups=tv.patient_id)):
    df.loc[tv.loc[va, "index"], "fold"] = k
# sanity: no patient in two places
assert df.groupby("patient_id").split.nunique().max() == 1
assert df[df.split == "trainval"].groupby("patient_id").fold.nunique().max() == 1
print(pd.crosstab(df.tumor_type, df.split).to_string(), flush=True)

# ---------- 3. labels: unify to 0 background, 1 tumor core, 2 edema ----------
# BraTS GLI: 1 NCR, 2 ED, 3 ET.  BraTS MEN: 1 NETC, 2 SNFH, 3 ET.  -> core = {1,3}, edema = {2}
# Pituitary: tumor -> 1 (no edema label exists)
LUT = np.array([0, 1, 2, 1], dtype=np.uint8)
facts = []
for i, r in df.iterrows():
    img = nib.load(r.seg)
    a = np.rint(np.asanyarray(img.dataobj)).astype(np.int16)
    if r.dataset == "pituitary":
        lab = (a > 0).astype(np.uint8)
    else:
        bad = set(np.unique(a)) - {0, 1, 2, 3}
        assert not bad, f"{r.case}: unexpected labels {bad}"
        lab = LUT[a]
    nib.save(nib.Nifti1Image(lab, img.affine), OUT / "labels" / f"{r.case}.nii.gz")
    vox = float(np.prod(img.header.get_zooms()[:3]))
    core = np.argwhere(lab == 1)
    allt = np.argwhere(lab > 0)
    c = nib.affines.apply_affine(img.affine, allt.mean(0)) if len(allt) else [np.nan] * 3
    facts.append(dict(case=r.case, core_ml=len(core) * vox / 1000, edema_ml=int((lab == 2).sum()) * vox / 1000,
                      centroid_x=c[0], centroid_y=c[1], centroid_z=c[2],
                      orientation="".join(nib.aff2axcodes(img.affine)), empty_mask=len(allt) == 0))
    if i % 300 == 0: print(f"labels {i}/{len(df)}  {time.time()-T0:.0f}s", flush=True)
df = df.merge(pd.DataFrame(facts), on="case")
print("empty masks:", int(df.empty_mask.sum()), flush=True)

# ---------- 4. pituitary: brain extraction with a tumor-kept check ----------
if not os.environ.get("NSA_TEST"):
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "hd-bet==2.0.1"], check=True)
import torch
from HD_BET.checkpoint_download import maybe_download_parameters
from HD_BET.hd_bet_prediction import get_hdbet_predictor, hdbet_predict
maybe_download_parameters()
pit = df[df.dataset == "pituitary"]
tmp_in, tmp_out = Path("/kaggle/temp/bet_in"), Path("/kaggle/temp/bet_out")
tmp_in.mkdir(parents=True, exist_ok=True)
for r in pit.itertuples():
    dst = tmp_in / f"{r.case}.nii.gz"
    if not dst.exists(): os.symlink(r.t1c, dst)
dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
print("HD-BET on", dev, flush=True)
hdbet_predict(str(tmp_in), str(tmp_out), get_hdbet_predictor(use_tta=dev.type == "cuda", device=dev),
              keep_brain_mask=True, compute_brain_extracted_image=False)

# how much tumor does each brain mask keep, if we grow the mask by d mm?
D = list(range(0, 31, 2))
kept = {}
for r in pit.itertuples():
    bm = np.asanyarray(nib.load(tmp_out / f"{r.case}_bet.nii.gz").dataobj) > 0
    tu = np.asanyarray(nib.load(OUT / "labels" / f"{r.case}.nii.gz").dataobj) > 0
    zooms = nib.load(r.t1c).header.get_zooms()[:3]
    dist = ndimage.distance_transform_edt(~bm, sampling=zooms)  # mm from the brain mask
    kept[r.case] = [float((tu & (dist <= d)).sum() / max(tu.sum(), 1)) for d in D]
K = pd.DataFrame(kept, index=D).T
share = (K >= KEEP_MIN).mean()
print("share of pituitary cases keeping >=99% tumor, by margin (mm):\n" + share.round(3).to_string(), flush=True)
ok = [d for d in D if share[d] >= SHARE_OK]
MARGIN = ok[0] if ok else D[-1]
print(f"chosen margin: {MARGIN} mm (same for every case; never uses the tumor mask)", flush=True)

for r in pit.itertuples():
    t1 = nib.load(r.t1c)
    bm = np.asanyarray(nib.load(tmp_out / f"{r.case}_bet.nii.gz").dataobj) > 0
    if MARGIN:
        bm = ndimage.distance_transform_edt(~bm, sampling=t1.header.get_zooms()[:3]) <= MARGIN
    nib.save(nib.Nifti1Image(bm.astype(np.uint8), t1.affine), OUT / "brainmask_pit" / f"{r.case}.nii.gz")
    a1 = np.asanyarray(t1.dataobj).astype(np.float32) * bm
    nib.save(nib.Nifti1Image(a1, t1.affine), OUT / "images_pit" / f"{r.case}_0000.nii.gz")
    if r.t2:
        a2 = np.asanyarray(nib.load(r.t2).dataobj).astype(np.float32) * bm
    else:
        a2 = np.zeros_like(a1)  # missing T2: zero channel (flagged in has_t2)
    nib.save(nib.Nifti1Image(a2, t1.affine), OUT / "images_pit" / f"{r.case}_0001.nii.gz")
df["tumor_kept"] = df.case.map(K[MARGIN]) if MARGIN in K else np.nan

# where the training images live (BraTS: original download; pituitary: stripped copy)
df["img0"] = np.where(df.dataset == "pituitary", "prep3d/images_pit/" + df.case + "_0000.nii.gz", df.t1c)
df["img1"] = np.where(df.dataset == "pituitary", "prep3d/images_pit/" + df.case + "_0001.nii.gz", df.t2)
df.to_csv(OUT / "cases.csv", index=False)
K.to_csv(OUT / "pituitary_tumor_kept_by_margin.csv")

# nnU-Net splits (train/val per fold, test cases excluded)
tvd = df[df.split == "trainval"]
splits = [dict(train=tvd[tvd.fold != k].case.tolist(), val=tvd[tvd.fold == k].case.tolist()) for k in range(5)]
json.dump(splits, open(OUT / "splits_final.json", "w"))

rep = [
    "# Phase 1 step 3: 3D harmonization report", "",
    f"Cases: {len(df)} ({df.patient_id.nunique()} patients). Seed {SEED}.", "",
    "## Cases by dataset", df.groupby("dataset").agg(cases=("case", "size"), patients=("patient_id", "nunique"),
                                               with_t2=("has_t2", "sum")).to_markdown(), "",
    "## Split (patient-level)", pd.crosstab(df.tumor_type, df.split).to_markdown(), "",
    "## Orientation on disk", df.groupby(["dataset", "orientation"]).size().to_markdown(), "",
    f"## Pituitary brain mask: margin {MARGIN} mm",
    f"Cases keeping >= 99% of tumor at this margin: {share[MARGIN]:.1%}. Lowest kept: {K[MARGIN].min():.3f}.", "",
    "Worst 5 cases:", K[MARGIN].sort_values().head(5).to_frame("kept").to_markdown(), "",
    "## Tumor volume (ml) by type", df.groupby("tumor_type")[["core_ml", "edema_ml"]].agg(["median", "min", "max"]).round(1).to_markdown(), "",
    f"Empty masks: {int(df.empty_mask.sum())}.", f"Runtime: {time.time()-T0:.0f}s",
]
(OUT / "prep_report.md").write_text("\n".join(rep))
print("\n".join(rep), flush=True)
print("DONE prep3d", flush=True)
