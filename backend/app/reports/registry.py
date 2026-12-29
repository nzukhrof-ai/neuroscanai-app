"""Which writers and checkers exist, and how the worker makes its writer."""

import threading
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol

from app.cgvm.checker import CgvmReportChecker
from app.core.config import Settings
from app.rag.llm import LocalOllama
from app.rag.search import Library
from app.reports.interfaces import ReportChecker, ReportWriter
from app.reports.llm_writer import LlmReportWriter
from app.reports.mock import MockReportChecker, MockReportWriter

WRITERS: dict[str, type[ReportWriter]] = {
    LlmReportWriter.name: LlmReportWriter,
    MockReportWriter.name: MockReportWriter,
}
CHECKERS: dict[str, type[ReportChecker]] = {
    MockReportChecker.name: MockReportChecker,
    CgvmReportChecker.name: CgvmReportChecker,
}
# The writer comes from the REPORT_WRITER setting (default: the local-model writer, D163 B5).
# The real checker (D143), since D197. Reports checked by the mock before that keep their result.
DEFAULT_CHECKER = CgvmReportChecker.name


class LocalModel(Protocol):
    """What the writer needs from the local model: app/rag/llm.py LocalOllama, or a test fake."""

    def chat_json(
        self, model: str, messages: Sequence[Mapping[str, str]], options: Mapping[str, Any]
    ) -> str: ...

    def embed(self, model: str, text: str) -> list[float]: ...

    def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int: ...


class OpenOnce:
    """Opens the reference library on first use and keeps it for the life of the worker.

    A failed open is not kept: the next report tries again, so a library built after the worker
    started is used without a restart. A rebuilt library needs a worker restart.
    """

    def __init__(self, open_library: Callable[[], Library]) -> None:
        self._open = open_library
        self._library: Library | None = None
        self._lock = threading.Lock()

    def __call__(self) -> Library:
        with self._lock:
            if self._library is None:
                self._library = self._open()
            return self._library


def make_writer(settings: Settings, *, client: LocalModel | None = None) -> ReportWriter:
    """The worker's writer, made once. `client` is for tests; the app uses the local Ollama."""
    if settings.report_writer == MockReportWriter.name:
        return MockReportWriter()
    model: LocalModel = client or LocalOllama(
        settings.ollama_host,
        timeout_s=settings.report_llm_timeout_s,
        keep_alive=settings.report_llm_keep_alive,
    )
    embed_model, index_dir = settings.embed_model, settings.rag_index_dir

    def embed(text: str) -> list[float]:
        return model.embed(embed_model, text)

    return LlmReportWriter(
        model,
        settings.report_llm_model,
        OpenOnce(lambda: Library.open(index_dir, embed_model, embed)),
        embed_model=embed_model,
    )


def writer_is_mock(name: str) -> bool:
    """A name no longer listed counts as a mock, as for analyzers (D95)."""
    writer = WRITERS.get(name)
    return writer is None or writer.is_mock


def checker_is_mock(name: str) -> bool:
    checker = CHECKERS.get(name)
    return checker is None or checker.is_mock
