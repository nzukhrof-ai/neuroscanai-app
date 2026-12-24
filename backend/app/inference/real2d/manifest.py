"""What the real 2D models are, in one place: names, versions, architectures, settings taken over
from the training runs, and the SHA-256 of every file (D152, D153).

The SHA-256 values were recorded on 2026-12-22 from the files the owner downloaded from those runs.
No checksum was recorded at evaluation time, so they are the reference from now on, not a proof
that these are the evaluated files. A file with another checksum is refused: the app never runs a
model it does not know.

Training code: ml/training/gate_kaggle.py, ml/training/cls4_colab.py, ml/training/prep2d_kaggle.py;
the outline (D185) ml/training/seg2d_colab.py; the type from the outlined tumor
ml/training/cls2d_crop.py, calibrated by ml/training/cls2d_calibrate.py. The checksums of those were
recorded on 2026-12-25, from the files the owner downloaded.
"""

from dataclasses import dataclass

from app.inference.contract import TumorLabel

ANALYZER_NAME = "gate2-cls4-seg2d-crop-v1"  # stored with every result (analyses.model_name)
# Results from before 2D outlines existed (D152-D184): real models, type from cls4, no outline.
OLD_ANALYZER_NAME = "gate2-cls4-v1"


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
    # the run's results JSON: threshold or temperature are read from it; None: nothing is read
    results: ModelFile | None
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

# The outline: segmentation_models_pytorch's U-Net with a ResNet34 encoder. SEG2D_MODEL_PATH names
# the file itself, so `relative` is only the name stored with a result.
SEGMENTER = ModelSpec(
    name="seg2d-unet-resnet34",
    version="1",
    architecture="resnet34",  # the encoder
    num_classes=1,
    weights=(
        ModelFile(
            "model_seg2d.pt", "8e9cafe73d97c8a994aa37b0776d6b874b395c395ea08ec8ef75d1057d6a5e0d"
        ),
    ),
    results=None,
    evaluated_on="2026-12-24",
    evaluated_in="ml/training/seg2d_colab.py",
)

# The tumor type, from a crop that shows only the outlined tumor and a thin rim.
CROP_CLASSIFIER = ModelSpec(
    name="cls2d-crop-convnext-tiny",
    version="1",
    architecture="convnext_tiny.fb_in22k_ft_in1k",
    num_classes=3,
    weights=(
        ModelFile(
            "fold0/model.pt", "193731139bd87408843c2a98b45e379354d3760ff107191d6f3d8fabe51b0553"
        ),
        ModelFile(
            "fold1/model.pt", "bd6791bf31013103cca1021826ed46ace5054677304dce8609a4011ebe40b262"
        ),
        ModelFile(
            "fold2/model.pt", "d9ad098bc2f570bb69074dadfc8227b61f479c00671b663cfebf1079b0d473f3"
        ),
        ModelFile(
            "fold3/model.pt", "29b0b8ad6a29b8674f06dbe2e6594dc38a49a0b26fdfb92d0ea298603ff0c645"
        ),
        ModelFile(
            "fold4/model.pt", "935bfe0f78e273a2ee5f6a019288c46b6d8dbea6d86753b9834c1efa89c9d9df"
        ),
    ),
    results=ModelFile(
        "calibration_cls2d_crop.json",
        "4e008f6d8ec695d8b9a6e5a4b13917e132db9f8d79333b01b1abbf8b0217eb8f",
    ),
    evaluated_on="2026-12-25",
    evaluated_in="ml/training/cls2d_crop.py and cls2d_calibrate.py",
)

# The crop classifier's output order (cls2d_crop.py TUM).
CROP_CLASS_ORDER = (TumorLabel.GLIOMA, TumorLabel.MENINGIOMA, TumorLabel.PITUITARY)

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
SEGMENTER_SIZE = 256
SEGMENTER_THRESHOLD = 0.5  # a pixel is tumor above this (seg2d_colab.py)
CROP_SIZE = 224
# A single DICOM slice is made 8-bit like the Cheng and IXI training images (to_u8 in the training
# scripts): clipped to these percentiles and scaled to 0-255. Not tested on DICOM files (D154).
PERCENTILE_LOW, PERCENTILE_HIGH = 0.5, 99.5

# The values read from the results files must be these, within rounding: a results file that says
# something else is refused like a changed weights file.
EXPECTED_GATE_THRESHOLD = 0.998  # the owner's figure; read value 0.99755...
EXPECTED_TEMPERATURE = 0.611  # the owner's figure; read value 0.61082...
EXPECTED_CROP_TEMPERATURE = 0.8287  # as written in calibration_cls2d_crop.json
READ_VALUE_TOLERANCE = 0.0005
