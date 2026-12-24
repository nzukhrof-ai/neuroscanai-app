"""Which analyzers exist, by the name stored with each analysis, and which one analyses what.

- 2D images (PNG, JPEG, a single DICOM slice): the real models, `gate2-cls4-seg2d-crop-v1` (D185;
  results from before it carry `gate2-cls4-v1`, D152, real models too). They run in
  the worker's inference process (app/worker/inference_client.py), not in the parsing child, so
  they are not in ANALYZERS (which lists what the child can run).
- 3D studies (T1C + T2): the real models, `nnunet3d-cls3d-v1` (D171, D178): the nnU-Net ensemble
  and the 3D classifier, in the worker's 3D inference process (app/worker/inference_client.py,
  Study3dService). Not in ANALYZERS either.
- The mock `mock-1` runs in the parsing child; tests use it as a stand-in for 3D studies
  (DEFAULT_ANALYZER, process_scan's default). The worker never gives it real scans.

This module never imports torch: the parsing child and the API import it.
"""

from app.inference.analyzer import Analyzer
from app.inference.mock import MockAnalyzer
from app.inference.real2d.manifest import ANALYZER_NAME as REAL_2D_ANALYZER
from app.inference.real2d.manifest import OLD_ANALYZER_NAME as OLD_REAL_2D_ANALYZER
from app.inference.real3d.manifest import ANALYZER_NAME as _REAL_3D_NAME
from app.models import InputType

# Analyzers the parsing child can run, by name.
ANALYZERS: dict[str, type[Analyzer]] = {MockAnalyzer.name: MockAnalyzer}
REAL_3D_ANALYZER = _REAL_3D_NAME  # the real 3D models (D178), outside the child
# The stand-in that runs in the parsing child (tests).
DEFAULT_ANALYZER = MockAnalyzer.name
# Real models that run outside the child.
REAL_ANALYZERS = frozenset({REAL_2D_ANALYZER, OLD_REAL_2D_ANALYZER, REAL_3D_ANALYZER})

# What the worker gives each kind of upload.
ANALYZER_FOR: dict[InputType, str] = {
    InputType.IMAGE_2D: REAL_2D_ANALYZER,
    InputType.VOLUME_3D: REAL_3D_ANALYZER,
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
