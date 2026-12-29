# The 12-region map in SRI24 space

Files:
- `sri24_regions12.nii.gz`: one label per voxel. Label = region code × 10 + side (1 left, 2 right); 0 = no region.
  Region codes follow the app's region list: 1 frontal lobe, 2 parietal lobe, 3 temporal lobe, 4 occipital lobe,
  5 insula, 6 basal ganglia, 7 thalamus, 8 corpus callosum, 9 ventricles, 10 brainstem, 11 cerebellum,
  12 sellar region.
- `sri24_regions12_flags.nii.gz`: bit 0 = the voxel got its region from the nearest-region fill, not from a
  source label; bit 1 = midline structure (corpus callosum, third and fourth ventricles, sellar region,
  brainstem, cerebellar vermis).
- `sri24_tissues.nii.gz`: SRI24's own tissue map (0 outside, 1 fluid, 2 grey matter, 3 white matter) on the same
  grid. A 3D scan is aligned to it before its side and regions are measured (D240). Built by
  `ml/atlas/build_template.py`; only the axes are reordered and the numbers stored as bytes. Its SHA-256 is
  `8e55283567d2f1570abfae37a3a26bcf53f939e98d26b5f2ecb57f3c315aaffe`.
- `mni_sella_t1.nii.gz` and `mni_sella.json`: the part of the MNI ICBM 152 head (2009c, symmetric, T1 with its
  skull) round the sella, and where it lies on this map. For a tumor near the sella that part of the scan is
  aligned to it (D242). Built by `ml/atlas/build_sella_template.py`; source, licence and SHA-256 are in the JSON.
- `regions12.json`: label table with the size of every region and side, the midline plane, where every
  region came from, and the files' SHA-256.

Grid: 240 × 240 × 155 voxels at 1 mm, stored in RAS+ order. This is the grid the BraTS data are
co-registered to. Pictures: `docs/figures/sri24_regions12_*.png`.

Built by `ml/atlas/build_regions.py` from files fetched by `ml/atlas/download_sri24.py`. The README in
`ml/atlas/` explains how to rebuild it. The decisions are D137 to D140 in `docs/decisions.md`.

## What is defined, not taken from a source label
- Fourth ventricle: CSF between the brainstem and the cerebellum, below the tentorium, within 10 mm of
  the midline (0.56 mL).
- Corpus callosum: the atlas's midline strip, widened to white matter within 10 mm of the midline at the
  same height.
- Sellar region: a box 10 mm each side of the midline, 10 mm in front of and behind the front-bottom tip
  of the third ventricle, reaching 20 mm down from it. It is a box, not an outline of the sella, and it
  reaches outside the brain. This is the only definition of the region. Laid on the MNI head it holds the
  pituitary gland, its stalk, the optic chiasm and the fluid space above the sella, and not the pons, the clivus or
  the temporal lobes (`backend/tests/test_cgvm_sella.py`).
- Left and right: one midsagittal plane (x = 119.5 in voxels), fitted to the AAL left and right labels.
- About 15% of the brain (deep white matter, cingulate, unlabelled edges) takes the nearest region's
  label; flag bit 0 marks these voxels.

## Source and licence

The two `mni_sella` files are not derived from SRI24. MNI ICBM 152 nonlinear 2009c symmetric: V. S. Fonov,
A. C. Evans, K. Botteron, C. R. Almli, R. C. McKinstry, D. L. Collins. Unbiased average age-appropriate atlases for
pediatric studies. NeuroImage 54(1):313-327, 2011. doi:10.1016/j.neuroimage.2010.07.033. Copyright (C) 1993-2004 Louis
Collins, McConnell Brain Imaging Centre, Montreal Neurological Institute, McGill University. Free to use, copy,
modify and distribute for any purpose as long as that notice is in all copies; the full text is in
`mni_sella.json`. Everything below is about the other files.

SRI24 atlas: T. Rohlfing, N. M. Zahr, E. V. Sullivan, A. Pfefferbaum. The SRI24 multichannel atlas of
normal adult human brain structure. Human Brain Mapping 31(5):798-819, 2010. doi:10.1002/hbm.20906.
https://www.nitrc.org/projects/sri24

The atlas includes parcellations based on LPBA40 (Shattuck et al., NeuroImage 2008) and on the AAL
atlas (Tzourio-Mazoyer et al., NeuroImage 2002), both as provided in SRI24 space by the SRI24 release.

Files used: as packaged in github.com/neuroconductor/sri24 at commit
222b69cf39ca98fb9c583f069c6173bf0ac98ed1 (`inst/extdata`), checked by SHA-256.

Licence: the SRI24 atlas is distributed under the Creative Commons Attribution-ShareAlike licence
(CC BY-SA). The map in this folder is derived from it, so it is shared under the same licence,
CC BY-SA, with credit to the authors above. Changes made: labels merged into 12 regions with a left
and a right side, structures defined as listed above, axes reordered to RAS+.
