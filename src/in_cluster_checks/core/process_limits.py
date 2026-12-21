"""Keep the number of threads of a run low.

Each node action runs an ``oc`` process, and Go starts about one thread per visible CPU (80+ on
large hosts). ``limit_go_threads()`` sets GOMAXPROCS for ``oc`` during the run, so a run with the
default 50 workers needs about 500 processes/threads and fits in a limit of 2048 (the podman
default ``--pids-limit``).
"""

import os
from contextlib import contextmanager
from typing import Iterator

# oc mostly waits on the API server, so more threads do not make it faster
OC_GOMAXPROCS = 4


def _visible_cpus() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # macOS, Windows
        return os.cpu_count() or 1


@contextmanager
def limit_go_threads() -> Iterator[None]:
    """Set GOMAXPROCS in os.environ (process-wide) inside the block, unless already set; remove it after."""
    if "GOMAXPROCS" in os.environ:
        yield
        return
    value = str(min(OC_GOMAXPROCS, _visible_cpus()))
    os.environ["GOMAXPROCS"] = value
    try:
        yield
    finally:
        if os.environ.get("GOMAXPROCS") == value:
            del os.environ["GOMAXPROCS"]
