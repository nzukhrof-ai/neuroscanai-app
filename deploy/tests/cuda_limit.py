"""PyTorch for the GPU reserves far more address space than the one for the CPU. The 2D process works on the CPU
under RLIMIT_AS (app.worker.inference_client), also on the server: does it still fit? (Linux only.)"""

import resource
from pathlib import Path

from app.worker.inference_client import MEMORY_LIMIT_BYTES

resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))


def reserved_mb() -> int:
    pages = int(Path("/proc/self/statm").read_text().split()[0])
    return pages * resource.getpagesize() // 2**20


import app.inference.real2d.predict  # noqa: F401
import timm
import torch

print(
    torch.__version__,
    "after the imports:",
    reserved_mb(),
    "MB of",
    MEMORY_LIMIT_BYTES // 2**20,
)
assert torch.version.cuda, "this is not the build for the GPU"
torch.set_num_threads(4)
models = [timm.create_model("convnext_tiny", pretrained=False).eval() for _ in range(6)]
with torch.inference_mode():
    for model in models:
        model(torch.zeros(4, 3, 384, 384))
used = reserved_mb()
print("after six networks:", used, "MB")
assert used < 0.85 * MEMORY_LIMIT_BYTES / 2**20, "too close to the limit"
