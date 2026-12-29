"""When the worker loads the 3D models at its start (D241), and where the checker finds a scan's
position (D240)."""

import uuid
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.core.memory import FreeMemory
from app.models import Analysis
from app.reports.llm_writer import LlmReportWriter
from app.reports.mask_source import _position
from app.reports.mock import MockReportWriter
from app.worker.__main__ import REPORT_NEEDS_MB, room_to_preload
from app.worker.inference_client import STUDY_NEEDS_MB

BOTH = STUDY_NEEDS_MB + REPORT_NEEDS_MB
LLM = LlmReportWriter(cast(Any, None), "llama3.1:8b", cast(Any, None), embed_model="e")


@pytest.mark.parametrize(
    ("free_mb", "with_llm", "without"),
    [(BOTH, True, True), (BOTH - 1, False, True), (STUDY_NEEDS_MB - 1, False, False),
     (None, False, False)],
)  # fmt: skip
def test_the_3d_models_are_loaded_early_only_beside_the_report_model(
    free_mb: int | None, with_llm: bool, without: bool
) -> None:
    memory = FreeMemory(free_mb, free_mb)
    assert room_to_preload(LLM, memory) is with_llm
    assert room_to_preload(MockReportWriter(), memory) is without


PLACEMENT = {"matrix": [[1, 0, 0, 2], [0, 1, 0, 0], [0, 0, 1, 0]], "error_mm": [6, 12, 12]}


@pytest.mark.parametrize(
    ("location", "placed", "misplaced"),
    [
        ({"verified": True, "reason": None}, False, False),  # before D240
        ({"verified": True, "misplaced": False}, False, False),
        ({"verified": True, "misplaced": True, "placement": PLACEMENT}, True, True),
        ({"verified": False, "misplaced": True}, False, True),
        ({"verified": True, "placement": {"matrix": "damaged"}}, False, True),
        (None, False, False),
    ],
)
def test_the_checker_gets_the_stored_position(
    location: dict[str, Any] | None, placed: bool, misplaced: bool
) -> None:
    analysis = SimpleNamespace(id=uuid.uuid4(), model_details={"location": location})
    placement, wrong = _position(cast(Analysis, analysis))
    assert (placement is not None, wrong) == (placed, misplaced)
