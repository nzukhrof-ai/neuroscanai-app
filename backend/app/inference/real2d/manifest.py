"""What the real 2D models are, in one place: names, versions, architectures, settings taken over
from the training runs, and the SHA-256 of every file (D152, D153).

The SHA-256 values were recorded on 2026-12-22 from the files the owner downloaded from those runs.
No checksum was recorded at evaluation time, so they are the reference from now on, not a proof
that these are the evaluated files. A file with another checksum is refused: the app never runs a
model it does not know.

Training code: ml/training/gate_kaggle.py, ml/training/cls4_colab.py, ml/training/prep2d_kaggle.py.
"""

from dataclasses import dataclass

from app.inference.contract import TumorLabel

ANALYZER_NAME = "gate2-cls4-v1"  # stored with every result (analyses.model_name)


@dataclass(frozen=True)
class ModelFile:
    """One file the analyzer reads. `relative` is relative to the folder its setting names."""

    relative: str
    sha256: str


@dataclass(frozen=True)
class ModelSpec:
    name: str
    version: str
    architecture: str  # timm model name
    num_classes: int
    weights: tuple[ModelFile, ...]  # one per ensemble member
    results: ModelFile  # the run's results JSON: threshold or temperature are read from it
    evaluated_on: str  # ISO date of the offline evaluation
    evaluated_in: str  # notebook


GATE = ModelSpec(
    name="gate2-resnet18",
    version="1",
    architecture="resnet18.a1_in1k",
    num_classes=1,
    weights=(
        ModelFile(
            "gate2_resnet18.zip",  # PyTorch's own zip format; the download kept the .zip name
            "ec6c33945f0be01b21783d80980af7a7f7b08d5a3f6fd2803de66b41e58a8998",
        ),
    ),
    results=ModelFile(
        "gate_results.json", "0e980ebf3f911b565bb87c6756e500a3a289ed3243331863f7f11f27dbdf7116"
    ),
    evaluated_on="2026-12-15",
    evaluated_in="Kaggle notebook notebook738aba0cc8",
)

CLASSIFIER = ModelSpec(
    name="cls4-convnext-tiny",
    version="1",
    architecture="convnext_tiny.fb_in22k_ft_in1k",
    num_classes=4,
    weights=(
        ModelFile(
            "fold0/model.pt", "efbd6e54b0a655c830b4c02c27b703ac01f87755a70b177872d7a40ac7d12fba"
        ),
        ModelFile(
            "fold1/model.pt", "119f27553c48f9caac56ac293181bfd20dab7ab01b54d6a72315955bb42ea655"
        ),
        ModelFile(
            "fold2/model.pt", "cbcb850dfc1ea218ff2018f20e2ee62e317f00c00abe9897818f35eeee8de177"
        ),
        ModelFile(
            "fold3/model.pt", "05a40d1acedfd5d01659497b1a3293c5bbb97146e213c161b838852a8a8bac61"
        ),
        ModelFile(
            "fold4/model.pt", "f47f233764153f9b1822d2acb73ebc8d764d1a914131e11ee19611c20e584195"
        ),
    ),
    results=ModelFile(
        "results.json", "60944259afc9bd4105fb426a9596093f2e5e54520f1fe9ceeb438410a7754f16"
    ),
    evaluated_on="2026-12-18",
    evaluated_in="Google Colab notebook NeuroScanAI_2D_4class_Colab",
)

# The classifier's output order, as in training (cls4_colab.py CLASSES).
CLASS_ORDER = (
    TumorLabel.GLIOMA,
    TumorLabel.MENINGIOMA,
    TumorLabel.PITUITARY,
    TumorLabel.NO_TUMOR,
)

# Preprocessing, as in training.
GATE_SIZE = 128
GATE_MEAN, GATE_STD = (0.5, 0.5, 0.5), (0.25, 0.25, 0.25)
CLASSIFIER_SIZE = 256
IMAGENET_MEAN, IMAGENET_STD = (0.485, 0.456, 0.406), (0.229, 0.224, 0.225)
# A single DICOM slice is made 8-bit like the Cheng and IXI training images (to_u8 in the training
# scripts): clipped to these percentiles and scaled to 0-255. Not tested on DICOM files (D154).
PERCENTILE_LOW, PERCENTILE_HIGH = 0.5, 99.5

# The values read from the results files must be these, within rounding: a results file that says
# something else is refused like a changed weights file.
EXPECTED_GATE_THRESHOLD = 0.998  # the owner's figure; read value 0.99755...
EXPECTED_TEMPERATURE = 0.611  # the owner's figure; read value 0.61082...
READ_VALUE_TOLERANCE = 0.0005
