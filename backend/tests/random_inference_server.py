"""The real inference process (app/worker/inference_server.serve) with random-weight models
written by the test:
`python -m tests.random_inference_server <gate dir> <cls4 dir> <seg2d file> <crop dir>`.
The specs (checksums of the test files) are read from <gate dir>/test_specs.json."""

import json
import sys
from pathlib import Path

from app.inference.real2d.loading import Expected, ModelPaths, ModelSpecs, load_models
from app.inference.real2d.manifest import ModelFile, ModelSpec
from app.worker.inference_server import serve


def _spec(raw: dict[str, object]) -> ModelSpec:
    weights = raw.pop("weights")
    results = raw.pop("results")
    assert isinstance(weights, list)
    return ModelSpec(
        **raw,  # type: ignore[arg-type]
        weights=tuple(ModelFile(*w) for w in weights),
        results=ModelFile(*results) if isinstance(results, list) else None,
    )


def main() -> int:
    paths = ModelPaths(*(Path(argument) for argument in sys.argv[1:5]))
    assert paths.gate_dir is not None
    raw = json.loads((paths.gate_dir / "test_specs.json").read_text())
    expected = Expected(**raw.pop("expected"))
    specs = ModelSpecs(**{name: _spec(spec) for name, spec in raw.items()})
    return serve(
        lambda: load_models(paths, specs=specs, expected=expected),
        sys.stdin.buffer,
        sys.stdout.buffer,
        robust=sys.argv[5:] == ["robust"],
    )


if __name__ == "__main__":
    raise SystemExit(main())
