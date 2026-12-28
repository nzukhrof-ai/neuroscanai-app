# Timing the analysis on Ayesha's laptop (D241)

Why you: the owner's laptop has no NVIDIA card. The times for a graphics card are only estimates until this has run on yours
(RTX 3050 Ti, 4 GB). The numbers also decide whether mirroring stays on for a card.

What runs: the app's own analysis and report on one 2D image and one 3D scan from the demo bundle. Nothing is stored and nothing
leaves the laptop. Never copy the scans into the repository. Allow about half an hour, most of it the download.

Commands are for PowerShell, from the repository folder. If something fails, stop and send what you see.

## 1. Get the branch and PyTorch for the card

```
git fetch origin
git switch fixes-pipeline-speed
git pull
cd backend
uv sync --extra cuda --no-group cpu
$env:UV_NO_SYNC="1"
uv run python -c "import torch; print(torch.__version__, torch.cuda.is_available())"
```

The last line must end in `True`. If it says `False`, update the NVIDIA driver and try that line again. `$env:UV_NO_SYNC="1"` is
needed in every new terminal; without it the next `uv run` puts the CPU version back.

## 2. Settings

- Install the brain mask model as in the README, "Brain mask for raw 3D scans".
- In `.env` (the other model folders stay as they are):

```
HDBET_MODEL_DIR=D:\models\hdbet
INFERENCE_DEVICE=auto
INFERENCE_MIRRORING=auto
```

- Ollama must be running with the report model. Stop the app's worker (Ctrl+C) and close games and other programs that use the card.

## 3. Run it four times

Replace `<bundle>` by the folder of the demo bundle and `<picture>` by one of its 2D images.

| Run | Command, after `uv run python ..\ml\evaluation\speed\time_steps.py` | What it shows |
|---|---|---|
| 1 | `--image <picture>` | a 2D image with its report |
| 2 | `--study <bundle>\3d\glioma_case_1` | a BraTS scan (skull removed), mirroring on |
| 3 | `--study <bundle>\3d\glioma_case_1 --mirroring off --no-report` | the same without mirroring |
| 4 | `--study <bundle>\3d\pituitary_case_1 --no-report` | a raw scan with the brain mask step |

The two 3D cases are GLI_01096 and PIT_51 in the bundle's README.

## 4. Send back

The whole text each run prints: the first lines (PyTorch, GPU), the result lines and the table. It holds times and results only, no names
and no pictures. Please look for these two lines in particular:

- "outline on ...": it must say `cuda`. A note about the graphics card running out of memory means that the CPU did the outline.
- "most GPU memory used by the 3D models".

Then start the worker again. For the app itself on the card, start it in a terminal with `$env:UV_NO_SYNC="1"` as well.
