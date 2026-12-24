"""B5: the local-model writer is the worker's default (app/reports/registry.py, D163, D165).

The model is a fake; the library is a small synthetic index written to a temporary folder, read
through the same files and checks the app uses. No test here needs Ollama or the real papers.
"""

import json
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.orm import Session

import app.worker.__main__ as worker_main
from app.core.config import Settings
from app.core.rate_limit import RedisContext
from app.models import User
from app.rag import search
from app.rag.llm import LlmUnavailableError, LocalOllama, NotLocalError
from app.reports.llm_writer import LlmReportWriter
from app.reports.mock import MockReportWriter
from app.reports.registry import WRITERS, OpenOnce, make_writer
from app.schemas import reports as schemas
from app.services import job_queue
from app.services.storage import FileStore
from tests.test_llm_writer import CHUNKS, reply
from tests.test_reports_api import (  # noqa: F401  (fixtures)
    client,
    finished_scan,
    only_report,
    queued,
    store,
    user,
)

EMBED_MODEL = "nomic-embed-text"


class FakeLocalModel:
    """Chat replies in order (an exception is raised); embeddings are one fixed vector."""

    def __init__(self, *replies: object, embed_fails: bool = False) -> None:
        self.replies = list(replies)
        self.embed_fails = embed_fails
        self.chats = 0
        self.embeds: list[str] = []

    def chat_json(
        self, model: str, messages: Sequence[Mapping[str, str]], options: Mapping[str, Any]
    ) -> str:
        self.chats += 1
        answer = self.replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return json.dumps(answer)

    def prompt_tokens(self, model: str, messages: Sequence[Mapping[str, str]]) -> int:
        return 1000

    def embed(self, model: str, text: str) -> list[float]:
        self.embeds.append(model)
        if self.embed_fails:
            raise LlmUnavailableError("The local language model could not be reached.")
        return [1.0, 0.5, 0.25]


def build_library(folder: Path) -> Path:
    chunks_file = folder / search.CHUNKS_FILE
    chunks_file.write_text("".join(json.dumps(c) + "\n" for c in CHUNKS), encoding="utf-8")
    vectors = [[1.0, 0.5, 0.25 + i] for i in range(len(CHUNKS))]
    search.write_vectors(
        folder / search.VECTORS_FILE, [c["id"] for c in CHUNKS], vectors, EMBED_MODEL, chunks_file
    )
    return folder


def settings_with(settings: Settings, **change: object) -> Settings:
    return Settings.model_validate(settings.model_dump() | change)


# ---------------------------------------------------------------- the setting and the factory
def test_the_default_writer_is_the_local_model_writer(settings: Settings) -> None:
    assert settings.report_writer == LlmReportWriter.name
    assert set(get_args(Settings.model_fields["report_writer"].annotation)) == set(WRITERS)
    assert WRITERS[LlmReportWriter.name].is_mock is False


def test_an_unknown_writer_name_is_refused_at_start_up(settings: Settings) -> None:
    with pytest.raises(ValidationError):
        settings_with(settings, report_writer="gpt-4o")


def test_the_mock_can_still_be_chosen(settings: Settings) -> None:
    assert isinstance(make_writer(settings_with(settings, report_writer="mock-report-1")),
                      MockReportWriter)  # fmt: skip


def test_the_writer_talks_only_to_the_local_ollama_in_the_settings(settings: Settings) -> None:
    writer = make_writer(settings_with(settings, ollama_host="http://localhost:11500"))
    assert isinstance(writer, LlmReportWriter)
    ollama = writer._client
    assert isinstance(ollama, LocalOllama) and ollama.host == "http://localhost:11500"
    assert writer._model == settings.report_llm_model
    with pytest.raises(ValidationError):  # not loopback: refused before any writer exists
        settings_with(settings, ollama_host="http://ollama.example.com:11434")


def test_cloud_model_names_are_refused_by_the_settings_and_per_request(settings: Settings) -> None:
    for name in ("llama3.1:8b:cloud", "gpt-oss:120b-cloud"):
        with pytest.raises(ValidationError):
            settings_with(settings, report_llm_model=name)
    ollama = LocalOllama(settings.ollama_host, timeout_s=1)
    with pytest.raises(NotLocalError):
        ollama.chat_json("llama3.1:8b:cloud", [], {})


def test_the_library_opens_once_and_a_failed_open_is_tried_again(tmp_path: Path) -> None:
    opened: list[int] = []

    def open_library() -> search.Library:
        opened.append(1)
        if len(opened) == 1:
            raise FileNotFoundError("not built yet")
        return search.Library.open(build_library(tmp_path), EMBED_MODEL, lambda text: [1.0] * 3)

    library = OpenOnce(open_library)
    with pytest.raises(FileNotFoundError):
        library()
    first = library()
    assert library() is first and len(opened) == 2


# ---------------------------------------------------------------- through the worker
def run_report(
    db: Session, files: FileStore, redis: RedisContext, settings: Settings, report_id: uuid.UUID,
    writer: Any,
) -> None:  # fmt: skip
    raw = job_queue.encode_report_job(report_id)
    worker_main.run_job(
        db, files, redis, settings, queue=job_queue.report_queue_key(redis), raw=raw, writer=writer
    )


def test_the_worker_writes_with_the_local_model(
    client: TestClient,  # noqa: F811
    db: Session,
    store: FileStore,  # noqa: F811
    redis: RedisContext,
    settings: Settings,
    user: User,  # noqa: F811
    tmp_path: Path,
) -> None:
    model = FakeLocalModel(reply(["A glioma is present."], ["The result suggests a glioma."]))
    settings = settings_with(settings, rag_index_dir=str(build_library(tmp_path)))
    writer = make_writer(settings, client=model)
    scan = finished_scan(db, store, user)
    run_report(db, store, redis, settings, queued(client, db, scan), writer)

    assert only_report(db).status.value == "done"
    assert model.chats == 1 and model.embeds == [EMBED_MODEL]
    body = client.get(f"/scans/{scan.id}/report").json()
    assert body["writer"] == {"name": LlmReportWriter.name, "mock": False}
    assert body["report"]["model"] == LlmReportWriter.name
    assert body["fallback"] is None and body["test_fault"] is None
    assert "report text" not in (body["test_model"] or "")
    assert "A glioma is present." in body["report"]["findings"]


@pytest.mark.parametrize(
    ("model", "library_built"),
    [
        (FakeLocalModel(LlmUnavailableError("not reachable"), embed_fails=False), True),
        (FakeLocalModel(embed_fails=True), True),
        (FakeLocalModel(), False),
    ],
    ids=["chat fails", "embedding fails", "no library"],
)
def test_without_the_model_or_the_library_the_report_is_written_and_labelled(
    client: TestClient,  # noqa: F811
    db: Session,
    store: FileStore,  # noqa: F811
    redis: RedisContext,
    settings: Settings,
    user: User,  # noqa: F811
    tmp_path: Path,
    model: FakeLocalModel,
    library_built: bool,
) -> None:
    folder = build_library(tmp_path) if library_built else tmp_path
    settings = settings_with(settings, rag_index_dir=str(folder))
    scan = finished_scan(db, store, user)
    run_report(db, store, redis, settings, queued(client, db, scan), make_writer(settings,
               client=model))  # fmt: skip

    record = only_report(db)
    assert record.status.value == "done" and record.test_fault is False
    body = client.get(f"/scans/{scan.id}/report").json()
    assert body["fallback"] == schemas.FALLBACK_NOTICE
    assert body["report"]["model"] == MockReportWriter.name
    assert body["report"]["background"] == []
