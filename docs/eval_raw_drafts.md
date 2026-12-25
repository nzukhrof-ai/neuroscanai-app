# Raw drafts: what the model wrote, and who caught its mistakes (D204)

For Ayesha, who does the full run on the GPU laptop. Allow about 1 to 1.5 hours for the run itself (128 cases,
about 25 s each in the B6 run, D167).

## What it measures

The app shows a finished report, and by then most mistakes are gone. This script looks at the first draft:

> The model made **N** wrong claims in its drafts; the writer removed **A**, CGVM flagged **B** in the final reports.

- **N**: claims in the raw draft that `cgvm-1` marks as contradicted by the outline.
- **A**: those of them in sentences the writer's rules removed.
- **B**: contradicted claims still in the final report, which the checker flags for the reader.

Every number is also given by kind of claim: side, region, volume, size, midline. A claim that names a lobe counts as
"region", also when it names the side too ("left frontal lobe").

| Mode | Outline from | Default cases | Where |
|---|---|---|---|
| `--masks ground-truth` | the expert | 100 cases of the CGVM test split + 28 pituitary test cases | GPU laptop |
| `--masks predicted` | the app's 3D models | the six cases of `D:\testdata\3d\` | the owner's laptop |

## What the numbers do not say

- The facts card and the check use the **same outline**. "Wrong" means "does not match this outline". The script
  measures the writing, not how good the outline is.
- The language model is told the right side, region and volume on the card. N is how often it still writes something else.
  N may well be small: in the first four local tries it was 0. That is a finding too, not a fault of the run.
- **Pituitary cases: only volume and size can be judged.** These scans are not on the atlas grid, so side, region and
  midline are all "cannot verify". The pituitary drafts can therefore add nothing to N for those three kinds, also when the
  model invents a side. Such claims are in the column "cannot verify".
- An expert gives a type but no confidence. Every ground-truth card says 95%, so none is "uncertain".
- Background sentences (general knowledge) are not counted.
- A case where the model gave no answer has no draft. It is not in N, A or B, and the summary says how many there are.

## Full run on the GPU laptop

Commands are for PowerShell on Windows.

### 1. Code, Ollama, library

Steps 2 to 4 of [ayesha_b6_run.md](ayesha_b6_run.md), if they are not done yet (Ollama with `llama3.1:8b` and
`nomic-embed-text`, `uv sync`, `.env`, the library index with 614 chunks). Then:

```
git fetch origin
git switch phase3-cgvm-on
git pull
cd backend
uv sync
```

If the branch is already merged, use `main`. Docker, a database and the 3D models are not needed.

### 2. Data

Keep both folders outside the repository and never commit them.

- **BraTS 2023 glioma, training set: all 1251 cases.** Only the files ending in `-seg.nii.gz` are read, so the images may
  be left out. All 1251 are needed although 100 are used: the case numbers come from a shuffle of the whole list.
- **Pituitary outlines** of the 28 test cases, either `PIT_101.nii.gz` (the `labels` folder of prep3d) or the original
  `101_tumour.nii.gz`, together with **`cases.csv`** from the owner in the same folder. If it lies elsewhere, add
  `--cases-csv <file>`.

The script checks the data first. It stops if the count is not 1251 or 28, and it compares the tumor core volume of each of the
100 cases with the published CGVM test (D149). So a wrong set of cases cannot pass unnoticed.

### 3. Quick check: 2 cases

In `backend`, with your own two folders:

```
uv run python ..\ml\evaluation\cgvm\eval_raw_drafts.py --masks ground-truth --brats D:\data\brats_gli --pituitary D:\data\pituitary --limit 1
```

Two lines should say `model`. If one says `model_unavailable`, Ollama is not running or was too slow;
`library_unavailable` means that the library index is missing. Stop there and send the output.

### 4. All cases

Close other heavy programs, turn off sleep, and run the same command without `--limit 1`:

```
uv run python ..\ml\evaluation\cgvm\eval_raw_drafts.py --masks ground-truth --brats D:\data\brats_gli --pituitary D:\data\pituitary
```

Results are saved after every case. If it stops, run the same command again: finished cases are kept, failed ones and
those without an answer are tried again. Do not change the prompt, the rules or the model to improve the numbers.

### 5. What to send back

1. `raw_drafts_ground_truth.json`, `.csv` and `.md` from `ml\evaluation\cgvm\results\`. They hold numbers only.
2. The folder `ml\evaluation\cgvm\raw_drafts\` as a zip, **privately, to the owner only**. It has the texts of the drafts, which may echo
   the reference papers. Git ignores it; never commit or upload it.
3. The last printed line, and the output of `ollama ps` while it runs.

## The six cases on the owner's laptop

```
cd backend
uv run python ..\ml\evaluation\cgvm\eval_raw_drafts.py --masks predicted --cases D:\testdata\3d
```

- `SEG3D_MODEL_DIR` and `CLS3D_MODEL_DIR` must be set in `.env`. The 3D models run first, in their own process, because they do
  not fit in 16 GB together with the language model. Their outlines are kept, so a second run only writes reports.
- `--only PIT_90` runs one case. `--device cuda` uses a GPU, if the installed PyTorch supports it.
- The script waits up to 30 minutes for one answer (`--timeout`, in seconds), longer than the app's 10. On a computer without a GPU
  the app's limit was too short for most reports (D167). So the seconds here say nothing about the app.

## Trying it on a few cases

`--trial` with `--masks ground-truth` takes whatever cases are in the folders, without the checks of step 2. Its results go to
separate files (`..._trial`) and say that they are not a result.
