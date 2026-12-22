"""Which analyzers exist, by the name stored with each analysis, and which one analyses what.

- 2D images (PNG, JPEG, a single DICOM slice): the real models, `gate2-cls4-v1` (D152). They run in
  the worker's inference process (app/worker/inference_client.py), not in the parsing child, so
  they are not in ANALYZERS (which lists what the child can run).
- 3D volumes: still the mock `mock-1`, labelled as a test model, until the real 3D segmentation
  model arrives.

This module never imports torch: the parsing child and the API import it.
"""

from app.inference.analyzer import Analyzer
from app.inference.mock import MockAnalyzer
from app.inference.real2d.manifest import ANALYZER_NAME as REAL_2D_ANALYZER
from app.models import InputType

# Analyzers the parsing child can run, by name.
ANALYZERS: dict[str, type[Analyzer]] = {MockAnalyzer.name: MockAnalyzer}
# The 3D analyzer the worker passes to the parsing child.
DEFAULT_ANALYZER = MockAnalyzer.name
# Real models that run outside the child.
REAL_ANALYZERS = frozenset({REAL_2D_ANALYZER})

ANALYZER_FOR: dict[InputType, str] = {
    InputType.IMAGE_2D: REAL_2D_ANALYZER,
    InputType.VOLUME_3D: DEFAULT_ANALYZER,
}


def get_analyzer(name: str) -> Analyzer:
    """An analyzer the parsing child runs. Raises KeyError for any other name."""
    return ANALYZERS[name]()


def is_mock(name: str) -> bool:
    """Whether results stored under this name came from a mock. A name that is no longer listed
    counts as one: better a needless warning than a mock result shown without it."""
    if name in REAL_ANALYZERS:
        return False
    analyzer = ANALYZERS.get(name)
    return analyzer is None or analyzer.is_mock
