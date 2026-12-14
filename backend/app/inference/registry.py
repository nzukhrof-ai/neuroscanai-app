"""Which analyzers exist, by the name stored with each analysis. Phase 3 adds the real models here
and changes DEFAULT_ANALYZER; nothing else in the app needs to change."""

from app.inference.analyzer import Analyzer
from app.inference.mock import MockAnalyzer

ANALYZERS: dict[str, type[Analyzer]] = {MockAnalyzer.name: MockAnalyzer}
DEFAULT_ANALYZER = MockAnalyzer.name


def get_analyzer(name: str) -> Analyzer:
    """Raises KeyError for an unknown name."""
    return ANALYZERS[name]()


def active_analyzer() -> type[Analyzer]:
    """The analyzer new uploads are analysed with (the worker's default)."""
    return ANALYZERS[DEFAULT_ANALYZER]
