# ml/

Training notes and model export for the real models (Phase 3).

- `atlas/`: builds the SRI24 12-region map the real checker uses (see `atlas/README.md`).
- `evaluation/claims/`: the claim extractor's labelled sentences and evaluation script.
- `training/`: the training scripts of the real 2D models, as run (D154): `prep2d_kaggle.py` (2D data
  preparation), `gate_kaggle.py` (the brain-MRI gatekeeper, Kaggle) and `cls4_colab.py` (the 4-class classifier,
  Google Colab). The app's preprocessing copies them exactly.

The code the app runs lives in the backend, because the worker imports it (D73):
- `backend/app/inference/contract.py`: the facts card (`CLAUDE.md`) and its rules.
- `backend/app/inference/analyzer.py`: the `Analyzer` interface every model implements.
- `backend/app/inference/mock.py`: the deterministic mock (`mock-1`) used until the real models are ready.
- `backend/app/inference/registry.py`: which analyzer each kind of upload goes to: 2D images to the real
  models (`gate2-cls4-v1`), 3D volumes to the mock until the 3D model is added.
- `backend/app/inference/real2d/`: the real 2D models: the manifest of files and SHA-256 (`manifest.py`),
  checked loading (`loading.py`), preprocessing (`preprocess.py`, `slices.py`) and prediction (`predict.py`).
  They run in the worker's own inference process (`backend/app/worker/inference_server.py`), never in the web app.
  The weights live outside the repository (`GATE2_MODEL_DIR`, `CLS4_MODEL_DIR` in `.env`).

An analyzer gets the cleaned pixels (3D float32, RAS+ for volumes) and returns a finding plus,
when it finds a tumor, a 0/1 mask of the same shape. It runs inside the worker's sandboxed child
process (time and memory limits, no secrets).

Rules:
- Model weights are never committed (`.gitignore` blocks `*.pt`, `*.pth`, `*.onnx`, `*.h5`, `*.zip`, `ml/weights/`
  and `/models/`).
- No real patient data here. Test inputs are synthetic.
