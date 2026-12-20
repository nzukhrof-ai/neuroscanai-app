# ml/

Training notes and model export for the real models (Phase 3).

- `atlas/`: builds the SRI24 12-region map the real checker uses (see `atlas/README.md`).
- `evaluation/claims/`: the claim extractor's labelled sentences and evaluation script.

The code the app runs lives in the backend, because the worker imports it (D73):
- `backend/app/inference/contract.py`: the facts card (`CLAUDE.md`) and its rules.
- `backend/app/inference/analyzer.py`: the `Analyzer` interface every model implements.
- `backend/app/inference/mock.py`: the deterministic mock (`mock-1`) used until the real models are ready.
- `backend/app/inference/registry.py`: Phase 3 adds the real models here and changes the default,
  so nothing else in the app changes.

An analyzer gets the cleaned pixels (3D float32, RAS+ for volumes) and returns a finding plus,
when it finds a tumor, a 0/1 mask of the same shape. It runs inside the worker's sandboxed child
process (time and memory limits, no secrets).

Rules:
- Model weights are never committed (`.gitignore` blocks `*.pt`, `*.pth`, `*.onnx`, `*.h5` and `ml/weights/`).
- No real patient data here. Test inputs are synthetic.
