# 2D images in the training form: before and after

`ROBUST_2D_PREPROCESS` off (as before) against on (D258), with the app's real 2D models, unchanged weights and thresholds. The form itself: `docs/2d_input_format.md`.

## In short

- **Default: on.** The rule was: on clean images every measure stays within 0.5 percentage points of off. The largest difference over all 1,099 images is 0.27 points.
- **Distorted images**: the MRI check passes 96% instead of 76%, and 88% instead of 68% of the tumors are accepted with the right type. The gain is in borders, text, small images on a page, and brightness. **Tilted images gain nothing**: the models already coped with them.
- **To switch it off**: `ROBUST_2D_PREPROCESS=off` in `.env`, then restart the worker. The models then get the image exactly as uploaded, and nothing extra is stored.

## Clean images

All 1,099 locked test images: Cheng 645, BRISC 454. No model was trained on them. Dice is measured on the image as uploaded.

In percent; changes in percentage points.

| | All: off | on | change | Cheng: off | on | change | BRISC: off | on | change |
|---|---|---|---|---|---|---|---|---|---|
| MRI check passed | 98.73 | 99.00 | +0.27 | 99.38 | 99.53 | +0.16 | 97.80 | 98.24 | +0.44 |
| Tumor or not and which (4 classes) | 98.00 | 97.91 | -0.09 | 99.22 | 99.22 | +0.00 | 96.26 | 96.04 | -0.22 |
| Tumor type | 94.69 | 94.58 | -0.10 | 95.19 | 95.04 | -0.16 | 93.65 | 93.65 | +0.00 |
| Dice of the outline | 82.85 | 82.85 | -0.01 | 80.92 | 80.93 | +0.02 | 86.82 | 86.76 | -0.06 |

- With the setting off, this evaluation gives the balanced accuracy recorded when the models were chosen (tumor or not: 0.9942 on Cheng, 0.9736 on BRISC), so it is the same test set and the same calculation.
- By plane, a single image weighs more: on BRISC's 76 side views, tumor-or-not fell by 1.3 points, which is one image. On its 85 front views the MRI check passed one more.
- 9% of the clean images were changed at all. The others already have the training form and are passed on pixel for pixel.

**The first version failed this rule.** It padded every image that was not square, and the MRI check then passed 97.0% instead of 98.7% of the clean images. The cause was found on training pictures, not on test images: the models had learned
long pictures stretched, so padding them made them foreign. Now a picture up to 1.75 times as long as wide stays as it is. The numbers above are from the second version. The test images were therefore looked at once before the final version.

## Distorted images

21 images for each distortion (3 of each source and class, drawn at random with seed 0), 336 in all; 18 of the 21 have a tumor. **One image is 4.8 points here** (5.6 for the type), so only the large differences say something. In percent.

| Distortion | MRI check: off | on | Type: off | on | Dice: off | on | Accepted and right type: off | on | Changed |
|---|---|---|---|---|---|---|---|---|---|
| **All distortions** | 75.9 | 96.1 | 82.6 | 89.6 | 77.6 | 82.1 | 68.1 | 88.2 | 59% |
| Rotated -30 | 100.0 | 100.0 | 88.9 | 88.9 | 83.5 | 83.0 | 88.9 | 88.9 | 57% |
| Rotated -20 | 100.0 | 95.2 | 88.9 | 88.9 | 83.2 | 82.9 | 88.9 | 88.9 | 62% |
| Rotated -10 | 100.0 | 100.0 | 88.9 | 88.9 | 82.9 | 82.3 | 88.9 | 88.9 | 29% |
| Rotated +10 | 100.0 | 100.0 | 88.9 | 88.9 | 83.1 | 83.2 | 88.9 | 88.9 | 10% |
| Rotated +20 | 100.0 | 100.0 | 88.9 | 88.9 | 82.2 | 81.6 | 88.9 | 88.9 | 52% |
| Rotated +30 | 95.2 | 100.0 | 88.9 | 88.9 | 82.2 | 82.0 | 88.9 | 88.9 | 62% |
| Cropped 12% on each side | 90.5 | 90.5 | 83.3 | 83.3 | 78.6 | 78.8 | 83.3 | 83.3 | 19% |
| Zoomed out to 55%, wide black page | 0.0 | 95.2 | 22.2 | 88.9 | 18.4 | 81.2 | 0.0 | 77.8 | 100% |
| White border | 0.0 | 90.5 | 83.3 | 88.9 | 81.3 | 82.0 | 0.0 | 88.9 | 95% |
| White border and text | 0.0 | 90.5 | 83.3 | 88.9 | 81.3 | 82.1 | 0.0 | 88.9 | 95% |
| Black border and text | 76.2 | 95.2 | 88.9 | 88.9 | 81.6 | 82.3 | 72.2 | 88.9 | 95% |
| Darker (x 0.45) | 95.2 | 95.2 | 88.9 | 88.9 | 81.6 | 81.9 | 83.3 | 83.3 | 48% |
| Brighter (+ 60) | 76.2 | 100.0 | 77.8 | 94.4 | 78.4 | 82.4 | 66.7 | 94.4 | 100% |
| Low contrast (x 0.5, + 50) | 85.7 | 95.2 | 72.2 | 88.9 | 78.3 | 82.4 | 66.7 | 88.9 | 100% |
| High contrast (x 1.6) | 95.2 | 95.2 | 100.0 | 100.0 | 82.0 | 82.1 | 94.4 | 94.4 | 14% |
| JPEG quality 30 | 100.0 | 95.2 | 88.9 | 88.9 | 82.5 | 82.7 | 88.9 | 88.9 | 10% |

- **Borders, pages and text**: this is what the setting is for. With a white border or on a wide page, the MRI check refused every single image; now it passes 90 to 95%.
- **Brightness and contrast**: a grey background made the MRI check and the type worse; both are back at the level of clean images.
- **Rotation: no gain.** The models learned with turned pictures and already cope with 30 degrees. Turning the image upright costs up to 0.6 points of Dice (the image is resampled once) and in single images goes either way: of 126 turned images
  the type answer changed for one (a healthy one, for the better), one meningioma was missed by the tumor-or-not check at -20 and -30, one more image was refused at -20 and one fewer at +30. About half of the images turned by 20 or 30 degrees are turned back; side views are left as they are, because their upright position cannot be told.
- **Tumor or not** falls on the wide page (95.2 to 81.0%): with the setting on, 4 of the 6 meningiomas are missed by this check. That is a real weakness of heads enlarged from a small picture. All 4 were still outlined, so the app shows
  "Checks disagree" and never "no tumor" for them. With the setting off this check called 19 of the 21 a tumor, healthy or not, and named most of them glioma; the MRI check refused all 21.
- Cropped images, stronger contrast and JPEG at quality 30: no real difference (with JPEG one more image of 21 was refused).
- Some images were refused as skull-stripped although they have a skull: 6 of 336 with the setting off, 8 with it on, 3 of them on the wide page both times.

## Images that are not axial, contrast-enhanced T1

None of these is forced through, but not all of them are recognised, so some still pass without the "uncertain" mark:

| | What happens with the setting on |
|---|---|
| Side views (sagittal) | marked uncertain: 99% of BRISC's 76 |
| Front views (coronal) | marked uncertain: 76% of BRISC's 85. **The other 24% are not noticed** and are treated as before |
| Axial images | 7.5% of BRISC's 293 are marked uncertain **by mistake** |
| T2, FLAIR, T1 without contrast | **not recognised**, exactly as with the setting off. The MRI check refuses some of them; none of the models was trained to tell the sequence |
| Skull-stripped | refused, as with the setting off. What the check refuses on the upload stays refused after the conversion |

The models did learn from side and front views and are right on most of them, but the request was that only axial images count as certain. **So about half of the locked test images (48%) now carry "Uncertain — specialist review recommended"**,
because Cheng and BRISC hold that many side and front views. With the setting off they do not.

| Slices of 6 public 3D scans, straight and turned by 25 degrees | Images | Accepted: off | Accepted: on | of these without the "uncertain" mark |
|---|---|---|---|---|
| Skull-stripped, T1C | 72 | 0 | 0 | 0 |
| Skull-stripped, T2 | 72 | 0 | 0 | 0 |
| With skull, T1C | 36 | 33 | 34 | 9 |
| With skull, T2 | 18 | 5 | 4 | 2 |

A first version let one skull-stripped T2 slice through that was refused before. Now the skull check looks at the upload as well as at the converted image, and either can refuse.
The T2 slices with a skull come from one scan only, so this says little about T2 in general.

## How to repeat it

`ml/evaluation/robust2d/`: `fetch_cheng.py` and `fetch_brisc.py` (public data, kept out of the repository), `split.py` (rebuilds the locked test set and stops if a count differs), then
`evaluate.py prepare | infer | report` with `clean` or `distorted`, and `probe.py`. Results: `ml/evaluation/robust2d/results/`.
