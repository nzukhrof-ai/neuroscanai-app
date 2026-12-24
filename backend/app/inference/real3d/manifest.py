"""What the real 3D models are, in one place: names, versions, files with their SHA-256, and the
settings taken over from the training runs (D171).

The SHA-256 values were recorded on 2026-12-24 from the files the owner downloaded from the runs
(D:\\models). No checksum was recorded at training time, so they are the reference from now on,
not a proof that these are the evaluated files (as D153). A file with another checksum is refused.

Training code: ml/training/nnunet3d_kaggle.py and nnunet3d_colab.py (segmentation),
ml/training/cls3d_train_tumoronly.py run with NSA_TUMOR_ONLY=5 (classifier, D176);
ml/training/prep3d_kaggle.py (labels, split, pituitary skull-stripping).
"""

from dataclasses import dataclass

from app.inference.contract import TumorLabel

ANALYZER_NAME = "nnunet3d-cls3d-v1"  # stored with every 3D result (analyses.model_name)


@dataclass(frozen=True)
class ModelFile:
    """One file the analyzer reads. `relative` is relative to the folder its setting names."""

    relative: str
    sha256: str


@dataclass(frozen=True)
class Seg3dSpec:
    name: str
    version: str
    plans: ModelFile
    dataset: ModelFile
    fingerprint: ModelFile  # not read by inference; checked so the folder is the run's, whole
    folds: tuple[ModelFile, ...]  # one checkpoint per fold, all used (ensemble)
    configuration: str
    trainer_name: str  # as stored in each checkpoint; the class itself is never imported
    epochs: int  # each checkpoint must be the final one


@dataclass(frozen=True)
class Cls3dSpec:
    name: str
    version: str
    weights: ModelFile
    results: ModelFile
    calibration: ModelFile  # the temperature, fitted after training (D180)
    temperature: float  # what that file must say, within TEMPERATURE_TOLERANCE


SEGMENTATION = Seg3dSpec(
    name="nnunet3d-dataset501",
    version="1",
    plans=ModelFile(
        "plans.json", "2f54efd693bf45f98eedeaa49bc7cff98551cb5a31712b72d97e4daf06b3fd1b"
    ),
    dataset=ModelFile(
        "dataset.json", "af05ef3aa48b9109574ff7ff52cfee19ae14ab3340ca2efd86ece14d41197ff4"
    ),
    fingerprint=ModelFile(
        "dataset_fingerprint.json",
        "68ef45685291760283989615fb44cf0b3749f5725ed86ec6688935a908ea56f9",
    ),
    folds=(
        ModelFile(
            "fold_0/checkpoint_final.pth",
            "84262bf5e6cb3a50e11bda2adc5feb6f7a8d4efebb6aba28e18b0d710da32b43",
        ),
        ModelFile(
            "fold_1/checkpoint_final.pth",
            "a9412081ee70934d39fabafdf5c94ad198e14087441e50bab7584ef58bb49125",
        ),
    ),
    configuration="3d_fullres",
    trainer_name="nnUNetTrainer_NSA250",
    epochs=250,
)

CLASSIFIER = Cls3dSpec(
    name="cls3d-densenet121-tumoronly",
    version="1",
    weights=ModelFile(
        "model_cls3d.pt", "b3a866239662f5fc68a164a205f45a63c0e51b1b9e5cdf46b51abc8dd432c4b3"
    ),
    results=ModelFile(
        "results_cls3d.json", "e41ae884c63b0b0a1e08f17f8372f9428ce4204a76ba136d70d9f6c5bafdf9cc"
    ),
    calibration=ModelFile(
        "calibration_cls3d.json",
        "33ac2c8793fa43efb017c6c2c0a04016e72497230fb65cc8d3c505c1af118c7d",
    ),
    temperature=0.7584,
)
TEMPERATURE_TOLERANCE = 0.0005  # rounding only, as the 2D models (D153)

# What dataset.json must say: input channels in this order, and the region-based labels
# (1 tumor core, 2 edema; whole tumor = 1 + 2). Any other file is refused.
CHANNELS = ("T1C", "T2")
LABELS = {"background": 0, "whole_tumor": [1, 2], "tumor_core": 1}
REGIONS_CLASS_ORDER = [2, 1]
READER = "NibabelIOWithReorient"

# The classifier's output order, as in training (cls3d_train_tumoronly.py TUM). "No tumor" is
# decided by the segmentation (an empty mask), never by the classifier.
CLASS_ORDER = (TumorLabel.GLIOMA, TumorLabel.MENINGIOMA, TumorLabel.PITUITARY)
CLS3D_CUBE = 96  # voxels at 1 mm, centred on the tumor
