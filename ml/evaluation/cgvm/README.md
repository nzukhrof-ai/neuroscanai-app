# CGVM evaluation with injected mistakes

Decisions D146 (method) and D147 (tuning rule, fixed before the test run). No doctor labels needed.

For each BraTS 2023 glioma case, `eval_cgvm.py` writes correct report sentences from the case's own
ground-truth mask, makes wrong copies, and runs the real checker `cgvm-1` on all of them.

## What it measures, and what it does not
It tests the checker's rules, the claim extractor and the thresholds on real tumor shapes: how many
injected mistakes are caught (contradicted), how many correct sentences are wrongly flagged, and how
many are left as "cannot verify". The truth sentences and the checker use the same atlas, so it does
**not** test whether the atlas puts a tumor in the right lobe anatomically; that needs expert
labels. The sentences come from fixed templates, which are easier than LLM wording.

## Correct sentences (radiologist conventions, not the checker's zones)
Measured on the tumor core (BraTS 2023 labels 1 + 3; the whole tumor if the core is under 1 mL).
| Kind | Rule |
|---|---|
| side | midline if half the core is in midline structures; bilateral if the smaller side holds 20% or more; otherwise the larger side |
| region | regions holding 20% of the core or more (at most 3; otherwise the largest one), with the side for lateral tumors |
| absent_region | a lobe with no voxel of the whole tumor (edema included), negated |
| absent_side | "no extension into the other hemisphere" when under 1% of the whole tumor is there |
| volume | core volume, rounded to 1 mL (0.1 mL under 10 mL) |
| size | 3D diameter in mm or cm |
| crossing | "does not cross" under 1% across; "crosses" at 10% or more; otherwise none |

## Wrong copies
| Kind | Rule |
|---|---|
| wrong_side | the opposite side, alone and with the main region; only where under 5% of the core is on it |
| wrong_lobe | the absent lobe, affirmed |
| wrong_volume_up / down | volume x 1.3 to 2.0 / x 0.3 to 0.7 |
| wrong_size_up / down | 3D diameter x 1.5 (at least +10 mm) / axial diameter x 0.5 |
| wrong_crossing | the crossing sentence flipped |
| negation_flipped | the main region negated; "no extension into" the tumor's own side |

Wording: 2 or 3 templates per kind, picked with a seed per case. Two runs per case: tumor core
(the decided target, D140) and whole tumor (what the app does today with 0/1 masks, D145).

## Split and tuning (D147)
Cases are sorted, shuffled with seed 20261220, numbered in that order: 1 to 20 tune, 21 to 120 test.
`tune` tries 288 threshold settings on the core (`GRID` in the script) and chooses by the rule fixed
before any run: the most mistakes caught while correct sentences wrongly flagged stay at or under 5%;
ties go to the setting closest to the defaults (sum of relative differences), then to the first in
grid order. If no setting meets 5%, none is chosen and the owner decides before the test run. The
chosen setting is recorded in `docs/decisions.md` before `test` runs, once.

## Running on Kaggle
1. `uv run --project backend python ml/evaluation/cgvm/build_kaggle_script.py` writes
   `dist/kaggle_cgvm_eval.py` (git-ignored; holds the modules and the atlas, records the commit).
2. Paste it into a Kaggle CPU notebook with the BraTS output (folder `brats_gli`) attached and
   internet on. Run with `MODE = "tune"`; send back `summary_tune.txt`.
3. After the chosen setting is recorded, run with `MODE = "test"` in the same session.
4. Commit into `results/`: `summary_{tune,test}.txt`, `cgvm_eval_{tune,test}.csv`, `grid_tune.csv`,
   `chosen_setting.json`. They hold case numbers, sentences and measurements, no case identifiers.

Local check on the one case in `BRATS_DIR`:
`uv run --project backend python ml/evaluation/cgvm/eval_cgvm.py --mode smoke --data <BRATS_DIR> --out <folder>`

## Raw drafts of the language model (D204)
`eval_raw_drafts.py` asks another question: which wrong claims does the language model really write, and
who catches them, the writer's rules or the checker? How to run it: `docs/eval_raw_drafts.md`.
