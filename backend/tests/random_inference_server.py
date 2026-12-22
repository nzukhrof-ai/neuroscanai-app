"""The real inference process (app/worker/inference_server.serve) with random-weight models
written by the test: `python -m tests.random_inference_server <gate dir> <classifier dir>`.
The specs (checksums of the test files) are read from <gate dir>/test_specs.json."""

import json
import sys
from pathlib import Path

from app.inference.real2d.loading import Expected, load_models
from app.inference.real2d.manifest import ModelFile, ModelSpec
from app.worker.inference_server import serve


def _spec(raw: dict[str, object]) -> ModelSpec:
    weights = raw.pop("weights")
    results = raw.pop("results")
    assert isinstance(weights, list) and isinstance(results, list)
    return ModelSpec(
        **raw,  # type: ignore[arg-type]
        weights=tuple(ModelFile(*w) for w in weights),
        results=ModelFile(*results),
    )


def main() -> int:
    gate_dir, cls_dir = Path(sys.argv[1]), Path(sys.argv[2])
    specs = json.loads((gate_dir / "test_specs.json").read_text())
    gate, classifier = _spec(specs["gate"]), _spec(specs["classifier"])
    expected = Expected(**specs["expected"])
    return serve(
        lambda: load_models(
            gate_dir, cls_dir, gate_spec=gate, classifier_spec=classifier, expected=expected
        ),
        sys.stdin.buffer,
        sys.stdout.buffer,
    )


if __name__ == "__main__":
    raise SystemExit(main())
