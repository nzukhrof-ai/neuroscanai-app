"""PyTorch for the GPU reserves far more address space than the one for the CPU. The 2D process works on the CPU
under RLIMIT_AS (app.worker.inference_client), also on the server: does it still fit? (Linux only.)

The numbers are measured without the limit first, so that a failure says how much was needed."""

import resource
from pathlib import Path

from app.worker.inference_client import MEMORY_LIMIT_BYTES

LIMIT_MB = MEMORY_LIMIT_BYTES // 2**20


def peak_mb() -> int:
    lines = Path("/proc/self/status").read_text().splitlines()
    return (
        next(int(line.split()[1]) for line in lines if line.startswith("VmPeak"))
        // 1024
    )


import app.inference.real2d.predict  # noqa: F401
import timm
import torch

imported = peak_mb()
assert torch.version.cuda, "this is not the build for the GPU"
torch.set_num_threads(4)
models = [timm.create_model("convnext_tiny", pretrained=False).eval() for _ in range(6)]
with torch.inference_mode():
    for model in models:
        model(torch.zeros(4, 3, 384, 384))
used = peak_mb()
text = f"torch {torch.__version__}: {imported} MB after the imports, {used} MB after six networks, limit {LIMIT_MB} MB"
fits = used < 0.85 * LIMIT_MB
print(
    f"::{'notice' if fits else 'error'} title=Address space of the 2D process::{text}"
)
assert resource.getrlimit(resource.RLIMIT_AS)[0] == resource.RLIM_INFINITY
raise SystemExit(0 if fits else 1)
