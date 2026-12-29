"""What is logged about an error in a model process (app/core/failures.py), and how much memory is
free (app/core/memory.py), D238."""

import ctypes
import sys

import pytest

from app.core.failures import MAX_TEXT, FailureReport, clean_text, describe, is_out_of_memory
from app.core.memory import FreeMemory, free_memory, from_meminfo

TORCH_CPU = (
    "[enforce fail at alloc_cpu.cpp:121] data. DefaultCPUAllocator: not enough memory: "
    "you tried to allocate 1610612736 bytes."
)


@pytest.mark.parametrize(
    "error",
    [
        MemoryError(),
        RuntimeError(TORCH_CPU),
        RuntimeError("CUDA out of memory. Tried to allocate 2 GiB"),
        ValueError("Unable to allocate 1.2 GiB for an array with shape (2, 160)"),
        OSError("[WinError 1455] The paging file is too small for this operation to complete"),
    ],
)
def test_every_wording_of_too_little_memory_is_known(error: BaseException) -> None:
    assert is_out_of_memory(error)


def test_another_error_is_not_a_memory_error() -> None:
    assert not is_out_of_memory(ValueError("the segmentation does not match the image"))


@pytest.mark.parametrize(
    "secret",
    [
        "cannot read 'Jane Synthetic 1970-01-01'",
        'cannot read "Jane Synthetic"',
        r"cannot read C:\Users\Jane Synthetic\scan.nii.gz",
        "cannot read /home/Jane/Synthetic/scan.nii.gz",
    ],
)
def test_names_and_paths_are_not_kept(secret: str) -> None:
    cleaned = clean_text(secret)
    assert "Jane" not in cleaned and cleaned.startswith("cannot read <")


def test_only_plain_text_of_limited_length_is_kept() -> None:
    assert clean_text("a\nb\x00c\u202ed") == "a b c d"
    assert len(clean_text("x" * 5000)) == MAX_TEXT
    assert clean_text(TORCH_CPU) == TORCH_CPU  # the part that explains the failure stays


def test_a_report_names_the_error_the_place_and_the_free_memory() -> None:
    try:
        FreeMemory().allows("no number")  # type: ignore[arg-type]
        from_meminfo(None)  # type: ignore[arg-type]
    except AttributeError as exc:
        report = describe(exc)
    assert report.type == "AttributeError"
    assert "app/core/memory.py:" in report.where and "from_meminfo" in report.where
    assert "Users" not in report.where and ":\\" not in report.where
    assert "free memory" in str(report)
    assert FailureReport.model_validate_json(report.model_dump_json()) == report


def test_this_computer_says_how_much_memory_is_free() -> None:
    free = free_memory()
    assert free.physical_mb and free.allocatable_mb
    assert free.allows(1) and not free.allows(10**9)


def test_linux_counts_swap_as_allocatable() -> None:
    free = from_meminfo("MemTotal: 16000000 kB\nMemAvailable:  2048000 kB\nSwapFree: 1024000 kB\n")
    assert free == FreeMemory(2000, 3000)
    assert free.holds(2000) and not free.holds(2500) and free.allows(2500)
    assert from_meminfo("nothing useful") == FreeMemory()


def test_an_unknown_amount_never_refuses_a_scan_but_preloads_nothing() -> None:
    assert FreeMemory().allows(5000) and not FreeMemory().holds(5000)


def test_free_memory_is_unknown_when_windows_cannot_be_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delattr(ctypes, "windll", raising=False)  # as on Linux
    assert free_memory() == FreeMemory(None, None)
