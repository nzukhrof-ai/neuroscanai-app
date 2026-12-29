# Location of pituitary tumors (D242)

`pituitary_location.py` measures how well the app finds the sella and the middle of the head, and how many cases get a
side and the sellar region before and after D242. It prints numbers only. It uses the app's own code; the 3D outline
models are not needed, only the outlines.

## For Ayesha: the 28 pituitary test cases

On the GPU laptop. Kaggle works too, with this repository as a dataset and the `pip` packages of `backend/pyproject.toml`.

Needed, all outside the repository:
- the output of `ml/training/prep3d_kaggle.py`: the folder `prep3d` with `images_pit/`, `labels/` and `cases.csv`;
- HD-BET's model folder (main README, "Brain mask for raw 3D scans").

In PowerShell, from `backend/`, after `git switch fix-pituitary-location` (or `main`, once it is merged) and `uv sync`:

```
uv run python ..\ml\evaluation\location\pituitary_location.py cases --only PIT_ `
  --scans D:\data\prep3d\images_pit --labels D:\data\prep3d\labels --cases D:\data\prep3d\cases.csv `
  --hdbet D:\models\hdbet --brains D:\data\pit_brains --device cuda `
  --out ..\ml\evaluation\location\results\pituitary_test28.csv
```

- `--cases` keeps only the test split: the line `28 cases` must appear near the end.
- Without an NVIDIA card use `--device cpu`: about 3 minutes more for each case, once. The masks are kept in `--brains`.
- The four lines at the end are the result: before and now, how many have a side and the sellar region.
- Then the same with `moved` in place of `cases` (and another `--out`): how far the answer is off when a scan is turned
  and shifted by known amounts. Allow a few minutes a case; `--moves 1` is a third of that.
- To measure what users get, not only the method, put the app's own outlines (`<case>.nii.gz`) in a folder and give it
  as `--labels`.

Commit only the CSV files: case names and numbers, no patient data.

## What the numbers do not say

- Nobody has marked the sella or the middle in these scans. `moved` shows that the answer is stable, not that it is
  right. `known` compares with the place BraTS scans are stored at, which is an alignment too, on heads without a skull.
- The expert outlines say where the tumor is, not where the sella is, so they are not used as a reference for it.
- A "midline" or "sellar region" in the table is an answer, not a proven correct one.
