"""A stand-in child for the sandbox tests: `python -m tests.sandbox_probe <mode> [arg]`.

Not used by the app. Lets the tests check the time limit, the memory limit and the environment
without changing the real child.
"""

import json
import os
import sys
import time


def main() -> int:
    mode = sys.argv[1]
    if mode == "echo":
        sys.stdout.buffer.write(sys.stdin.buffer.read())
    elif mode == "sleep":
        time.sleep(60)
    elif mode == "env":
        sys.stdout.write(json.dumps(sorted(os.environ)))
    elif mode == "crash":
        return 3
    elif mode == "allocate":
        block = bytearray(int(sys.argv[2]))
        sys.stdout.write(f"allocated {len(block)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
