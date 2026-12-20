"""Build the app's 12-region map in SRI24 space from the SRI24 atlas files (D137 to D140).

Reads ml/atlas/raw/ (run download_sri24.py first) and writes, into backend/app/cgvm/atlas/:
  sri24_regions12.nii.gz        label = region code x 10 + side (1 left, 2 right), RAS+ order
  sri24_regions12_flags.nii.gz  bit 0 = filled by the nearest-region step, bit 1 = midline structure
  regions12.json                label table, midline plane, sources, size of every region
The same input always gives the same bytes (no time stamp in the gzip header).

Run from the repository root:
    uv run --project backend python ml/atlas/build_regions.py

How a voxel gets its region, first rule that applies wins:
  1. ventricles: lateral and third ventricle (tzo116plus); fourth ventricle derived (CSF between
     brainstem and cerebellum below the tentorium)
  2. corpus callosum: the tzo116plus midline strip, widened to white matter within 10 mm of
     the plane
  3. basal ganglia: caudate, putamen, pallidum (AAL); caudate, putamen (LPBA40)
  4. thalamus (AAL)
  5. brainstem: pons (tzo116plus), brainstem (LPBA40)
  6. sellar region: a box under the front-bottom tip of the third ventricle (no source label)
  7. cerebellum: vermis and hemispheres (AAL), cerebellum (LPBA40)
  8. insula (AAL, then LPBA40)
  9. lobes (AAL, then LPBA40)
 10. every other brain voxel: the nearest region from rules 3-9 (not ventricles, corpus callosum or
     sellar region), flagged
Left and right come from one midsagittal plane, fitted to AAL's left and right labels.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import sys
from pathlib import Path

import nibabel as nib
import numpy as np
import numpy.typing as npt
from scipy import ndimage

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app.cgvm.atlas import (
    ATLAS_DIR,
    FLAG_FILLED,
    FLAG_MIDLINE,
    FLAGS_FILE,
    MAP_FILE,
    REGION_CODES,
    TABLE_FILE,
    Side,
    label_value,
)
from app.inference.contract import Region

RAW = Path(__file__).resolve().parent / "raw"
SOURCE_COMMIT = "222b69cf39ca98fb9c583f069c6173bf0ac98ed1"

CC_HALF_WIDTH_MM = 10.0
FOURTH_VENTRICLE_HALF_WIDTH_MM = 10.0
SELLAR_HALF_WIDTH_MM = 10.0  # left-right, around the plane
SELLAR_HALF_DEPTH_MM = 10.0  # front-back, around the anchor
SELLAR_HEIGHT_MM = 20.0  # downwards from the anchor

# tissues.nii.gz: 1 CSF, 2 grey matter, 3 white matter
CSF, WM = 1, 3

# AAL (tzo116plus 1-116) -> region. Limbic parts go to the lobe they sit in (D138). Two AAL
# labels straddle the frontal/parietal border and are left out here: the paracentral lobule
# (69, 70) and the middle cingulum (33, 34). LPBA40 (precentral -> frontal; postcentral,
# precuneus -> parietal) and the nearest-region fill decide those voxels.
AAL: dict[Region, list[int]] = {
    Region.FRONTAL_LOBE: [*range(1, 29), 31, 32],  # incl. anterior cingulum
    Region.PARIETAL_LOBE: [*range(57, 69), 35, 36],  # incl. posterior cingulum
    Region.TEMPORAL_LOBE: [
        *range(37, 43),
        55,
        56,
        *range(79, 91),
    ],  # incl. hippocampus, amygdala
    Region.OCCIPITAL_LOBE: list(range(43, 55)),
    Region.INSULA: [29, 30],
    Region.BASAL_GANGLIA: list(range(71, 77)),
    Region.THALAMUS: [77, 78],
    Region.CEREBELLUM: list(range(91, 117)),
}
AAL_VERMIS = list(range(109, 117))
# LPBA40 -> region. Lingual gyrus is occipital, as in AAL. Cingulate (121, 122) has no single lobe:
# it is left to the nearest-region fill.
LPBA: dict[Region, list[int]] = {
    Region.FRONTAL_LOBE: list(range(21, 35)),
    Region.PARIETAL_LOBE: list(range(41, 51)),
    Region.TEMPORAL_LOBE: [81, 82, 83, 84, 85, 86, 87, 88, 91, 92, 165, 166],
    Region.OCCIPITAL_LOBE: [*range(61, 69), 89, 90],
    Region.INSULA: [101, 102],
    Region.BASAL_GANGLIA: [161, 162, 163, 164],
    Region.CEREBELLUM: [181],
    Region.BRAINSTEM: [182],
}

Mask = npt.NDArray[np.bool_]


def load_canonical(name: str) -> tuple[npt.NDArray[np.int32], npt.NDArray[np.float64]]:
    image = nib.load(RAW / name)
    data = np.asarray(image.dataobj)
    if data.ndim == 4:
        data = data[..., 0]
    image3d = nib.Nifti1Image(data, image.affine)
    canon = nib.as_closest_canonical(image3d)
    return np.asarray(canon.dataobj).astype(np.int32), np.asarray(
        canon.affine, dtype=np.float64
    )


def tzo_names() -> dict[int, str]:
    names: dict[int, str] = {}
    for line in (RAW / "SRI24-tzo116plus.txt").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if parts and parts[0].isdigit():
            names[int(parts[0])] = parts[1]
    return names


def fit_midline(left: Mask, right: Mask) -> float:
    """The plane x = p (halfway between voxels) that puts the fewest left voxels right and right
    voxels left.

    RAS+: the first index grows towards the right.
    """
    nx = left.shape[0]
    left_per_x = left.sum(axis=(1, 2))
    right_per_x = right.sum(axis=(1, 2))
    best: tuple[int, float] | None = None
    for i in range(nx - 1):
        plane = i + 0.5
        errors = int(left_per_x[i + 1 :].sum() + right_per_x[: i + 1].sum())
        if best is None or errors < best[0]:
            best = (errors, plane)
    assert best is not None
    print(f"midline plane x = {best[1]} (voxels on the wrong side: {best[0]})")
    return best[1]


def ahead(mask: Mask, axis: int) -> Mask:
    """True where mask is True at some larger index along axis (same other coordinates)."""
    flipped = np.flip(mask, axis=axis)
    seen = np.logical_or.accumulate(flipped, axis=axis)
    shifted = np.roll(seen, 1, axis=axis)
    index = [slice(None)] * mask.ndim
    index[axis] = slice(0, 1)
    shifted[tuple(index)] = False
    return np.flip(shifted, axis=axis)


def behind(mask: Mask, axis: int) -> Mask:
    """True where mask is True at some smaller index along axis."""
    seen = np.logical_or.accumulate(mask, axis=axis)
    shifted = np.roll(seen, 1, axis=axis)
    index = [slice(None)] * mask.ndim
    index[axis] = slice(0, 1)
    shifted[tuple(index)] = False
    return shifted


def largest_component(mask: Mask) -> Mask:
    components, count = ndimage.label(mask)
    if count == 0:
        return mask
    sizes = np.bincount(components.ravel())
    sizes[0] = 0
    return np.asarray(components == int(np.argmax(sizes)))


def write_nifti(
    data: npt.NDArray[np.uint8], affine: npt.NDArray[np.float64], path: Path
) -> str:
    image = nib.Nifti1Image(data, affine)
    image.set_qform(affine, code=1)
    image.set_sform(affine, code=1)
    raw = gzip.compress(image.to_bytes(), compresslevel=9, mtime=0)
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def main() -> int:
    missing = [
        n
        for n in (
            "lpba40.nii.gz",
            "tzo116plus.nii.gz",
            "tissues.nii.gz",
            "suptent.nii.gz",
        )
        if not (RAW / n).exists()
    ]
    if missing:
        print(f"Missing in {RAW}: {missing}. Run download_sri24.py first.")
        return 1

    lpba, affine = load_canonical("lpba40.nii.gz")
    tzo, a2 = load_canonical("tzo116plus.nii.gz")
    tissue, a3 = load_canonical("tissues.nii.gz")
    suptent, a4 = load_canonical("suptent.nii.gz")
    for other in (a2, a3, a4):
        if not np.allclose(affine, other):
            raise SystemExit("source files are not on one grid")
    spacing = np.linalg.norm(affine[:3, :3], axis=0)
    if not np.allclose(spacing, 1.0):
        raise SystemExit(f"expected 1 mm voxels, got {spacing}")
    shape = lpba.shape
    names = tzo_names()

    def tzo_prefix(prefix: str) -> Mask:
        ids = [k for k, v in names.items() if v.startswith(prefix)]
        return np.isin(tzo, ids)

    # Left/right plane from AAL's own left and right labels.
    aal_left = np.isin(
        tzo, [k for k in range(1, 117) if names.get(k, "").endswith("_L")]
    )
    aal_right = np.isin(
        tzo, [k for k in range(1, 117) if names.get(k, "").endswith("_R")]
    )
    midline_x = fit_midline(aal_left, aal_right)
    x = np.arange(shape[0], dtype=np.float64)[:, None, None]
    dist_plane = np.broadcast_to(np.abs(x - midline_x), shape)

    brain = (tissue > 0) | (lpba > 0) | ((tzo > 0) & (tzo <= 116))
    region = np.zeros(shape, dtype=np.uint8)
    midline = np.zeros(shape, dtype=bool)
    sources: dict[str, list[str]] = {r.value: [] for r in Region}

    def assign(
        target: Region, mask: Mask, source: str, is_midline: bool = False
    ) -> None:
        free = mask & (region == 0)
        region[free] = REGION_CODES[target]
        midline[free] = is_midline
        if free.any():
            sources[target.value].append(f"{source}: {free.sum() / 1000:.1f} mL")

    # Source masks needed for the derived structures.
    brainstem_src = tzo_prefix("Pons") | (lpba == 182)
    cerebellum_src = np.isin(tzo, AAL[Region.CEREBELLUM]) | (lpba == 181)
    third = tzo_prefix("ThirdVentricle")

    # 1. ventricles
    assign(
        Region.VENTRICLES,
        tzo_prefix("LateralVentricle"),
        "tzo116plus LateralVentricle_L/R",
    )
    assign(Region.VENTRICLES, third, "tzo116plus ThirdVentricle_L/R", is_midline=True)
    infratentorial = brain & (suptent == 0)
    between = ahead(brainstem_src, axis=1) & behind(
        cerebellum_src, axis=1
    )  # brainstem in front
    fourth = largest_component(
        (tissue == CSF)
        & infratentorial
        & between
        & (dist_plane <= FOURTH_VENTRICLE_HALF_WIDTH_MM)
        & ~brainstem_src
        & ~cerebellum_src
    )
    print(f"fourth ventricle (derived): {fourth.sum() / 1000:.2f} mL")
    assign(
        Region.VENTRICLES,
        fourth,
        "derived fourth ventricle (CSF between brainstem and cerebellum)",
        is_midline=True,
    )

    # 2. corpus callosum: the midline strip, widened along x to white matter within 10 mm of
    # the plane.
    cc_strip = tzo_prefix("CorpusCallosum")
    strip_yz = cc_strip.any(axis=0)[None, :, :]
    widened = (strip_yz & (tissue == WM) & (dist_plane <= CC_HALF_WIDTH_MM)) | cc_strip
    components, _ = ndimage.label(widened)
    keep = np.unique(components[cc_strip])
    cc = np.isin(components, keep[keep > 0])
    assign(
        Region.CORPUS_CALLOSUM, cc_strip, "tzo116plus CorpusCallosum", is_midline=True
    )
    assign(
        Region.CORPUS_CALLOSUM,
        cc,
        f"white matter within {CC_HALF_WIDTH_MM:g} mm of the plane, same height as the strip",
        is_midline=True,
    )

    # 3-5. deep grey matter, brainstem
    assign(
        Region.BASAL_GANGLIA,
        np.isin(tzo, AAL[Region.BASAL_GANGLIA]),
        "AAL caudate, putamen, pallidum",
    )
    assign(
        Region.BASAL_GANGLIA,
        np.isin(lpba, LPBA[Region.BASAL_GANGLIA]),
        "LPBA40 caudate, putamen",
    )
    assign(Region.THALAMUS, np.isin(tzo, AAL[Region.THALAMUS]), "AAL thalamus")
    assign(Region.BRAINSTEM, tzo_prefix("Pons"), "tzo116plus Pons", is_midline=True)
    assign(Region.BRAINSTEM, lpba == 182, "LPBA40 brainstem", is_midline=True)

    # 6. sellar region: a box under the front-bottom tip of the third ventricle.
    pts = np.argwhere(third)
    tip = pts[
        np.argmax(pts[:, 1] - pts[:, 2])
    ]  # most anterior (y up) and inferior (z down)
    ay, az = int(tip[1]), int(tip[2])
    y = np.arange(shape[1])[None, :, None]
    z = np.arange(shape[2])[None, None, :]
    box = (
        (dist_plane <= SELLAR_HALF_WIDTH_MM)
        & (np.abs(y - ay) <= SELLAR_HALF_DEPTH_MM)
        & (z <= az)
        & (z >= az - SELLAR_HEIGHT_MM)
    )
    print(f"sellar anchor (voxel) y={ay} z={az}")
    assign(
        Region.SELLAR_REGION,
        box,
        f"defined box: {SELLAR_HALF_WIDTH_MM:g} mm each side of the plane, "
        f"{SELLAR_HALF_DEPTH_MM:g} mm in front of and behind the front-bottom tip of the third ventricle, "
        f"{SELLAR_HEIGHT_MM:g} mm down from it",
        is_midline=True,
    )

    # 7-9. cerebellum, insula, lobes
    assign(Region.CEREBELLUM, np.isin(tzo, AAL_VERMIS), "AAL vermis", is_midline=True)
    assign(
        Region.CEREBELLUM,
        np.isin(tzo, AAL[Region.CEREBELLUM]),
        "AAL cerebellar hemispheres",
    )
    assign(Region.CEREBELLUM, lpba == 181, "LPBA40 cerebellum")
    assign(Region.INSULA, np.isin(tzo, AAL[Region.INSULA]), "AAL insula")
    assign(Region.INSULA, np.isin(lpba, LPBA[Region.INSULA]), "LPBA40 insular cortex")
    lobes = (
        Region.FRONTAL_LOBE,
        Region.PARIETAL_LOBE,
        Region.TEMPORAL_LOBE,
        Region.OCCIPITAL_LOBE,
    )
    for lobe in lobes:
        assign(lobe, np.isin(tzo, AAL[lobe]), "AAL")
    for lobe in lobes:
        assign(lobe, np.isin(lpba, LPBA[lobe]), "LPBA40")

    # 10. nearest-region fill for every other brain voxel. Ventricles, the sellar box and the corpus
    # callosum (its width is a definition, D138) are not sources.
    no_fill = {
        REGION_CODES[r]
        for r in (Region.VENTRICLES, Region.SELLAR_REGION, Region.CORPUS_CALLOSUM)
    }
    source = (region > 0) & ~np.isin(region, list(no_fill))
    todo = brain & (region == 0)
    _, nearest = ndimage.distance_transform_edt(~source, return_indices=True)
    ix, iy, iz = (n[todo] for n in nearest)
    region[todo] = region[ix, iy, iz]
    midline[todo] = midline[ix, iy, iz]
    filled = todo
    for r in Region:
        n = int((filled & (region == REGION_CODES[r])).sum())
        if n:
            sources[r.value].append(f"nearest-region fill: {n / 1000:.1f} mL")

    # Sides from the plane.
    side = np.where(x > midline_x, int(Side.RIGHT), int(Side.LEFT))
    labels = np.where(region > 0, region.astype(np.int32) * 10 + side, 0).astype(
        np.uint8
    )
    flags = (filled.astype(np.uint8) * FLAG_FILLED) | (
        midline.astype(np.uint8) * FLAG_MIDLINE
    )
    flags[labels == 0] = 0

    ATLAS_DIR.mkdir(parents=True, exist_ok=True)
    map_sha = write_nifti(labels, affine, ATLAS_DIR / MAP_FILE)
    flags_sha = write_nifti(flags, affine, ATLAS_DIR / FLAGS_FILE)

    table_labels = []
    for r in Region:
        for s in Side:
            value = label_value(r, s)
            here = labels == value
            n = int(here.sum())
            table_labels.append(
                {
                    "value": value,
                    "region": r.value,
                    "side": s.name.lower(),
                    "volume_ml": round(n / 1000, 2),
                    "filled_ml": round(int((here & filled).sum()) / 1000, 2),
                    "midline_structure_ml": round(
                        int((here & midline).sum()) / 1000, 2
                    ),
                }
            )
    table = {
        "atlas": "SRI24 (Rohlfing et al. 2010), CC-BY-SA; see README.md",
        "source": f"github.com/neuroconductor/sri24 at commit {SOURCE_COMMIT}, inst/extdata",
        "grid": {"shape": list(shape), "spacing_mm": [1.0, 1.0, 1.0], "order": "RAS+"},
        "label_value": "region code x 10 + side (1 left, 2 right); 0 = no region",
        "flags": {
            "bit0": "filled by the nearest-region step",
            "bit1": "midline structure",
        },
        "midline_x": midline_x,
        "midline_structures": (
            "corpus callosum, third and fourth ventricles, sellar region, brainstem, cerebellar vermis"
        ),
        "settings": {
            "corpus_callosum_half_width_mm": CC_HALF_WIDTH_MM,
            "fourth_ventricle_half_width_mm": FOURTH_VENTRICLE_HALF_WIDTH_MM,
            "sellar_box_mm": {
                "half_width": SELLAR_HALF_WIDTH_MM,
                "half_depth": SELLAR_HALF_DEPTH_MM,
                "height": SELLAR_HEIGHT_MM,
                "anchor_voxel_yz": [ay, az],
            },
        },
        "sources": sources,
        "labels": table_labels,
        "files_sha256": {MAP_FILE: map_sha, FLAGS_FILE: flags_sha},
    }
    # Bytes, not text: LF line ends on every OS, so a rebuild matches the committed file.
    (ATLAS_DIR / TABLE_FILE).write_bytes(
        (json.dumps(table, indent=2) + "\n").encode("utf-8")
    )

    brain_ml = brain.sum() / 1000
    print(
        f"brain {brain_ml:.0f} mL; filled {filled.sum() / 1000:.0f} mL ({filled.sum() / brain.sum():.0%})"
    )
    for row in table_labels:
        print(
            f"  {row['value']:>3} {row['region']:<16} {row['side']:<5} {row['volume_ml']:>7.1f} mL"
            f"  filled {row['filled_ml']:>6.1f}  midline {row['midline_structure_ml']:>5.1f}"
        )
    print(
        f"written: {MAP_FILE} {map_sha[:12]}, {FLAGS_FILE} {flags_sha[:12]}, {TABLE_FILE}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
