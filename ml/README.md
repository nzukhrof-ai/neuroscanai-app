# ml/

Training scripts, evaluation scripts and result files of the models the app runs.

- `atlas/`: builds the SRI24 12-region map the real checker uses (see `atlas/README.md`).
- `evaluation/claims/`: the claim extractor's labelled sentences and evaluation script.
- `training/`: the training scripts of the real 2D models, as run (D154): `prep2d_kaggle.py` (2D data
  preparation), `gate_kaggle.py` (the brain-MRI gatekeeper, Kaggle) and `cls4_colab.py` (the 4-class classifier,
  Google Colab). The app's preprocessing copies them exactly. The 3D models (D171): `nnunet3d_kaggle.py`
  (nnU-Net dataset, preprocessing and training on Kaggle) and `nnunet3d_colab.py` (the same training on Colab), and
  `cls3d_train.py` (the first 3D tumor-type classifier, `cls3d`). Added by the owner (D176): `prep3d_kaggle.py`
  (3D labels, pituitary skull-stripping, patient-level split, `cases.csv`) and `cls3d_train_tumoronly.py` (the
  classifier the app runs, `cls3d_tumoronly`, run with `NSA_TUMOR_ONLY=5`).
- `evaluation/seg2d/run_cases.py`: eight 2D images and three skull-stripped slices through the app's 2D analysis, a check that
  the app runs the models as intended, not an evaluation (D189).
- `evaluation/location/pituitary_location.py`: how well the app finds the sella and the middle of the head, and which pituitary cases get
  a side and region (D242). Its README says how to run the 28 test cases.
- `evaluation/seg3d/time_inference.py`: how long the 3D segmentation takes on a computer, per setting (D174).

- `evaluation/*/results/`: the result files the figures on the Research page come from (D220): `seg2d`, `cls2d_crop`, `seg3d`
  (nnU-Net's validation summaries of folds 0 and 1), `cls3d`, `claims` and `cgvm` (planted mistakes and real drafts). The page
  itself reads `docs/benchmarks/current_models.json`; a test compares the two.

The code the app runs lives in the backend, because the worker imports it (D73):
- `backend/app/inference/contract.py`: the facts card (`CLAUDE.md`) and its rules.
- `backend/app/inference/analyzer.py`: the `Analyzer` interface every model implements.
- `backend/app/inference/mock.py`: a small stand-in (`mock-1`) for tests. No upload goes to it.
- `backend/app/inference/registry.py`: which analyzer each kind of upload goes to: 2D images to the real
  models (`gate2-cls4-seg2d-crop-v1`), 3D studies to the real 3D models.
- `backend/app/inference/real2d/`: the real 2D models: the manifest of files and SHA-256 (`manifest.py`),
  checked loading (`loading.py`), preprocessing (`preprocess.py`, `slices.py`), the skull check (`skull_check.py`), the
  outline (`segment.py`), the cross-check (`presence.py`), the tumor type from the outlined tumor (`crop.py`) and the
  whole analysis (`predict.py`), D185 to D188.
  They run in the worker's own inference process (`backend/app/worker/inference_server.py`), never in the web app.
  The weights live outside the repository (`GATE2_MODEL_DIR`, `CLS4_MODEL_DIR`, `SEG2D_MODEL_PATH`, `CLS2D_CROP_MODEL_DIR` in `.env`).
- `backend/app/inference/real3d/`: the real 3D models (D171): the manifest (`manifest.py`) and checked loading
  (`loading.py`); the weights live outside the repository (`SEG3D_MODEL_DIR`, `CLS3D_MODEL_DIR` in `.env`).

An analyzer gets the cleaned pixels (3D float32, RAS+ for volumes) and returns a finding plus,
when it finds a tumor, a 0/1 mask of the same shape. It runs inside the worker's sandboxed child
process (time and memory limits, no secrets).

Rules:
- Model weights are never committed (`.gitignore` blocks `*.pt`, `*.pth`, `*.onnx`, `*.h5`, `*.zip`, `ml/weights/`
  and `/models/`).
- No real patient data here. Test inputs are synthetic.
