# What the 2D models were trained on

The exact form of the pictures each 2D model learned from, read out of the training and inference code, and the
"canonical" picture that follows from it. The conversion (`ROBUST_2D_PREPROCESS`, D258,
`backend/app/inference/real2d/canonical.py`) must match this document. It invents no format of its own.

## In short

- All five steps start from the **same kind of picture**: 8-bit, greyscale, usually 512 x 512, the whole head **with its skull** upright in the middle on black.
- Each model then makes its own small input from it. That part is unchanged: `preprocess.py`, `segment.py`, `crop.py`.
- **No training code cut, turned, padded or centred a picture.** Every resize is a plain stretch to a square, so a picture that is not square is distorted.

## Per model

| | gate2 (brain MRI?) | cls4 (tumor or not) | seg2d (outline) | cls2d_crop (type) |
|---|---|---|---|---|
| Training code | `ml/training/gate_kaggle.py` | `ml/training/cls4_colab.py` | `ml/training/seg2d_colab.py` | `ml/training/cls2d_crop.py` |
| App code | `preprocess.gate_input` | `preprocess.classifier_input` | `segment.segmenter_input` | `crop.crop_input` |
| Network | ResNet18 | 5 x ConvNeXt-Tiny | U-Net, ResNet34 encoder | 5 x ConvNeXt-Tiny |
| Input | 1 x 3 x **128 x 128** | 1 x 3 x **256 x 256** | 1 x 3 x **256 x 256** | 1 x 3 x **224 x 224** |
| Colour | PIL "L" (grey), copied to 3 channels | PIL "RGB"; a grey picture gives 3 equal channels | PIL "L", copied to 3 channels | PIL "L", copied to 3 channels |
| Values | 0-255 to 0-1 | 0-255 to 0-1 | 0-255 to 0-1 | 0-255 to 0-1 |
| Normalisation | mean 0.5, sd 0.25 per channel | ImageNet mean (0.485, 0.456, 0.406), sd (0.229, 0.224, 0.225) | ImageNet, the same | ImageNet, the same |
| Resizing | PIL bilinear, **whole picture stretched** to the square | torchvision `Resize((256, 256))`, bilinear with antialiasing, **stretched** | PIL bilinear, **stretched** | a square cut round the outline, then `F.interpolate` bilinear, no antialiasing |
| Padding | none | none | none | black, only where the square goes past the picture |
| At inference | one pass | picture and mirror image, mean of the logits, 5 models, T = 0.611 | picture and mirror image, mean of the sigmoids, above 0.5 | picture and mirror image, 5 models, T = 0.8287 |
| Turned in training by | up to 15 degrees | up to 10 degrees | up to 15 degrees | quarter turns, no small angles |
| Size changed in training | random 60-100% of the area | random 75-100% of the area | no | crop side x 0.9-1.2, moved by up to 8% |
| Brightness, contrast changed by | 30% | 20% | 10% (and +/- 0.05) | 15% (and +/- 0.05) |
| Mirrored left-right | yes | yes | yes, also up-down | yes, also up-down |

**The type classifier depends on the picture's size.** Its rim is 1.5% of the longer side (at least 2 pixels), and its square is the outline's longer side x 1.25
**+ 16 pixels**. The 16 pixels are the same on a small and a large picture, so only at the training size (512 x 512) does the crop look as in training.

## The pictures before that

| | Cheng (figshare 1512427) | BRISC 2025 | IXI (healthy volunteers) |
|---|---|---|---|
| Used by | gate2, cls4, cls2d_crop | gate2, cls4, seg2d, cls2d_crop | gate2, cls4 ("no tumor") |
| Sequence | T1 with contrast | T1 (the data set's name for it) | T1 without contrast |
| Skull | present | present | present |
| Planes | axial, coronal **and sagittal** | axial, coronal **and sagittal** | one slice of each plane |
| To 8 bits | clipped to the 0.5 and 99.5 percentiles of the whole picture, scaled to 0-255 (`to_u8`) | the JPEG as published, not scaled again | the same `to_u8` |
| Size | 512 x 512 (a few 256 x 256) | mostly 512 x 512 | stretched to 512 x 512 for cls4 |

Two points differ from the short description "axial, contrast-enhanced T1":

- **The models also learned from side and front views.** BRISC's locked test images include them, and the type classifier's recorded balanced accuracy on them is 0.90
  (coronal) and 0.96 (sagittal), against 0.93 for axial (`ml/evaluation/cls2d_crop/results`). Nothing in the app refuses a picture for its plane.
- **None of the models was trained to tell the MRI sequence.** T2 and FLAIR were never given as "not a brain MRI", so the MRI check says nothing about them.

What the app does about both is in `docs/robust_2d_results.md`.

## Measured on training pictures

300 BRISC training pictures, 100 of each plane, never a test picture (`ml/evaluation/robust2d/reference.py`, `results/reference.json`). Each cell: 2% of the pictures lie below the
first number, the second is the middle, 2% lie above the third.

| | Axial | Coronal | Sagittal | All |
|---|---|---|---|---|
| Head's longer side, share of the picture | 0.63 / 0.83 / 1.00 | 0.65 / 0.92 / 1.00 | 0.72 / 0.93 / 1.00 | 0.64 / 0.90 / 1.00 |
| Head off the middle, share of the side | 0 / 0.02 / 0.08 | 0 / 0.04 / 0.10 | 0 / 0.04 / 0.09 | 0 / 0.03 / 0.09 |
| 0.5 percentile (background) | 0 / 0 / 10 | 0 / 0 / 4 | 0 / 0 / 0 | 0 / 0 / 4 |
| 99.5 percentile (brightest) | 110 / 185 / 255 | 134 / 185 / 225 | 119 / 195 / 242 | 124 / 188 / 255 |
| Longer side in pixels | 305 / 512 / 512 | 368 / 512 / 512 | 236 / 512 / 512 | 251 / 512 / 512 |
| Longer by shorter side | 1 / 1 / 1.36 | 1 / 1 / 1.71 | 1 / 1 / 1 | 1 / 1 / 1.71 |

BRISC's "no tumor" training pictures are a mix: beside T1 some look like T2, FLAIR or CT. So a picture of another sequence is not foreign to the models, and they cannot be used to refuse one.

## The canonical picture

| Property | Canonical value | Where it comes from |
|---|---|---|
| Size | 512 x 512, 8-bit, one grey channel | the training pictures' size; the type classifier's crop depends on it |
| Background | black, padded to a square. A picture up to 1.75 times as long as wide stays as it is when nothing else is wrong with it | the training pictures: some are 1.7 times as long as wide, and the models learned them stretched |
| Head | upright, centred, longer side 0.85 of the square | between the middle axial picture (0.83) and the middle of all (0.90) |
| Upright | turned only from 12 degrees on, up to 45, and only when sure | the models were trained with turns of 10 to 15 degrees, so less is within what they saw |
| Brightness | `to_u8`: clip to the 0.5 and 99.5 percentiles, scale to 0-255 | exactly the Cheng and IXI preparation. A clip at 1% and 99% would be another format, so it is not used |
| Text, frames | removed where they stand apart from the head | the training pictures have none |

A step is taken only when the picture lies **outside the range of the training pictures** (table above; the exact limits are the constants in `canonical.py`). A picture that already has the training form is passed on unchanged, pixel for pixel: changing it
would move it away from what the models learned, not towards it.

After this, each model's own resize and normalisation runs as in the first table.
