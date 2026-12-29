"""How much memory is free on this computer, asked from the system (D238).

`physical_mb`: free now without moving anything to disk. `allocatable_mb`: how much programs can
still ask for (Windows: the commit limit, free memory plus the page file; Linux: free memory plus
swap). An allocation fails when the second one is used up, also with physical memory left; that is
what stopped the 3D scans on 27 and 28 December 2026.
"""

import ctypes
import sys
from dataclasses import dataclass
from pathlib import Path

_MB = 1024 * 1024

# A GPU with at least this much memory holds the 3D models and the report model for good (D257).
# Cards sold as 16 GB report 15,000 to 16,400 MB.
BOTH_STAY_GPU_MB = 15_000


@dataclass(frozen=True)
class FreeMemory:
    """None when the system does not say."""

    physical_mb: int | None = None
    allocatable_mb: int | None = None

    def allows(self, needed_mb: int) -> bool:
        """An unknown amount is not a reason to refuse."""
        return self.allocatable_mb is None or self.allocatable_mb >= needed_mb

    def holds(self, needed_mb: int) -> bool:
        """Fits in physical memory, known for sure: for loading things before they are needed."""
        known = self.physical_mb is not None and self.physical_mb >= needed_mb
        return known and self.allows(needed_mb)


class _MemoryStatus(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _windows() -> FreeMemory:
    if sys.platform != "win32":
        return FreeMemory()
    windll = getattr(ctypes, "windll", None)
    if windll is None:  # not really Windows (a test that fakes the platform): unknown
        return FreeMemory()
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(status)
    if not windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return FreeMemory()
    return FreeMemory(int(status.ullAvailPhys) // _MB, int(status.ullAvailPageFile) // _MB)


def from_meminfo(text: str) -> FreeMemory:
    """Linux: /proc/meminfo, in kB."""
    values: dict[str, int] = {}
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        number = rest.split()[:1]
        if number and number[0].isdigit():
            values[name] = int(number[0]) // 1024
    available = values.get("MemAvailable")
    if available is None:
        return FreeMemory()
    return FreeMemory(available, available + values.get("SwapFree", 0))


def free_memory() -> FreeMemory:
    if sys.platform == "win32":
        return _windows()
    try:
        return from_meminfo(Path("/proc/meminfo").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return FreeMemory()
