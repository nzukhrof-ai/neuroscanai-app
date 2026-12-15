"""Which analyzers exist, by the name stored with each analysis. Phase 3 adds the real models here
and changes DEFAULT_ANALYZER; nothing else in the app needs to change."""

from app.inference.analyzer import Analyzer
from app.inference.mock import MockAnalyzer

ANALYZERS: dict[str, type[Analyzer]] = {MockAnalyzer.name: MockAnalyzer}
DEFAULT_ANALYZER = MockAnalyzer.name


def get_analyzer(name: str) -> Analyzer:
    """Raises KeyError for an unknown name."""
    return ANALYZERS[name]()


def is_mock(name: str) -> bool:
    """Whether results stored under this name came from a mock. A name that is no longer listed
    counts as one: better a needless warning than a mock result shown without it."""
    analyzer = ANALYZERS.get(name)
    return analyzer is None or analyzer.is_mock


def active_analyzer() -> type[Analyzer]:
    """The analyzer new uploads are analysed with (the worker's default)."""
    return ANALYZERS[DEFAULT_ANALYZER]
