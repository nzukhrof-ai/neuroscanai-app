# ml/

Model wrappers live here. Nothing yet.

Plan:
- M3 adds mock wrappers (classifier, segmenter, safety gates) that return the facts card defined in `CLAUDE.md`.
- Phase 3 swaps in the real models trained on Kaggle, behind the same interface, so nothing else in the app changes.

Rules:
- Model weights are never committed (`.gitignore` blocks `*.pt`, `*.pth`, `*.onnx`, `*.h5` and `ml/weights/`).
- No real patient data here. Test inputs are synthetic.
