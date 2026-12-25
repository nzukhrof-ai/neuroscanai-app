"""From the 8-bit picture to the models' input tensors, step by step as in training (D153).

Gatekeeper (gate_kaggle.py norm_img + tf_ev):
    PIL "L" -> resize((128, 128), BILINEAR) -> uint8 array -> ToPILImage -> Grayscale(3)
    -> ToTensor -> Normalize([0.5] * 3, [0.25] * 3)
Classifier (cls4_colab.py t_eval):
    PIL .convert("RGB") -> Resize((256, 256)) (torchvision default: bilinear, antialias)
    -> ToTensor -> Normalize(ImageNet mean, std)
The outline model's input is in segment.py, the type classifier's crop in crop.py (D185).
"""

import numpy as np
import torch
import torchvision.transforms as T  # noqa: N812  # the training scripts' name
from PIL import Image

from app.inference.real2d.manifest import (
    CLASSIFIER_SIZE,
    GATE_MEAN,
    GATE_SIZE,
    GATE_STD,
    IMAGENET_MEAN,
    IMAGENET_STD,
)
from app.inference.real2d.slices import U8Image

_GATE_TAIL = T.Compose(
    [T.ToPILImage(), T.Grayscale(3), T.ToTensor(), T.Normalize(list(GATE_MEAN), list(GATE_STD))]
)
_CLASSIFIER = T.Compose(
    [
        T.Resize((CLASSIFIER_SIZE, CLASSIFIER_SIZE)),
        T.ToTensor(),
        T.Normalize(list(IMAGENET_MEAN), list(IMAGENET_STD)),
    ]
)


def check_picture(picture: U8Image) -> None:
    if picture.ndim != 2 or picture.dtype != np.uint8 or min(picture.shape) < 1:
        raise ValueError("expected a 2D uint8 picture")


def gate_input(picture: U8Image) -> torch.Tensor:
    """(1, 3, 128, 128) float32."""
    check_picture(picture)
    small = Image.fromarray(picture).resize((GATE_SIZE, GATE_SIZE), Image.Resampling.BILINEAR)
    tensor: torch.Tensor = _GATE_TAIL(np.asarray(small, dtype=np.uint8))
    return tensor.unsqueeze(0)


def classifier_input(picture: U8Image) -> torch.Tensor:
    """(1, 3, 256, 256) float32."""
    check_picture(picture)
    tensor: torch.Tensor = _CLASSIFIER(Image.fromarray(picture).convert("RGB"))
    return tensor.unsqueeze(0)
