"""Running a parser in a separate, limited process (SECURITY.md section 8; D54).

- A new Python process, started with a fixed argument list (no shell), from this project's own
  interpreter, with -E -s (ignore PYTHON* variables and the user's site-packages).
- A minimal environment: only what Python needs to start. MASTER_KEY, DATABASE_URL, REDIS_URL,
  SESSION_SECRET and every other secret stay with the parent.
- Time limit: the process is killed when it runs over.
- Linux only: address-space limit (RLIMIT_AS) and no core dumps (a core dump would write the
  plaintext scan to disk). Windows has no equivalent here; see D54.
- Its stderr is thrown away (it could echo parts of the file); only the exit status is used.
"""

import os
import subprocess  # nosec B404  # fixed argument list, no shell; see run_sandboxed
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]

# Variables a Python process needs to start on Windows and Linux. Nothing else is passed on.
_KEEP_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL")
# One thread for numerical libraries: predictable memory use under RLIMIT_AS.
_FIXED_ENV = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}


class Outcome(StrEnum):
    FINISHED = "finished"
    TIMEOUT = "timeout"
    CRASHED = "crashed"  # non-zero exit, killed for memory, or could not start


@dataclass(frozen=True)
class SandboxResult:
    outcome: Outcome
    stdout: bytes = b""
    exit_code: int | None = None  # of a child that ended by itself


def minimal_env() -> dict[str, str]:
    env = {name: os.environ[name] for name in _KEEP_ENV if name in os.environ}
    env.update(_FIXED_ENV)
    return env


def _linux_limits(memory_bytes: int) -> Callable[[], None]:
    def apply() -> None:  # runs in the child between fork and exec
        if sys.platform == "linux":  # also tells mypy on Windows that this branch is Linux-only
            import resource

            resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    return apply


def run_sandboxed(
    module: str,
    args: list[str],
    stdin: bytes,
    *,
    timeout_seconds: float,
    memory_bytes: int | None,
) -> SandboxResult:
    """`memory_bytes` None: the child sets its own limit first thing. Needed in the web process: it
    has several threads, and then nothing may run between fork and exec (D248)."""
    command = [sys.executable, "-E", "-s", "-m", module, *args]
    limited = sys.platform == "linux" and memory_bytes is not None
    preexec = _linux_limits(memory_bytes or 0) if limited else None
    try:
        completed = subprocess.run(  # noqa: S603  # nosec B603  # fixed list, no shell
            command,
            input=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout_seconds,
            cwd=BACKEND_DIR,
            env=minimal_env(),
            preexec_fn=preexec,  # safe here: the worker is single-threaded
            check=False,
        )
    except subprocess.TimeoutExpired:  # run() has already killed the child
        return SandboxResult(Outcome.TIMEOUT)
    except OSError:
        return SandboxResult(Outcome.CRASHED)
    if completed.returncode != 0:
        return SandboxResult(Outcome.CRASHED, exit_code=completed.returncode)
    return SandboxResult(Outcome.FINISHED, completed.stdout, 0)
