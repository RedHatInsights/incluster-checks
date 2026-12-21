"""Keep the number of threads of a run low, and recognize errors caused by the process/thread limit.

Each node action runs an ``oc`` process, and Go starts about one thread per visible CPU (80+ on
large hosts). ``limit_go_threads()`` sets GOMAXPROCS for ``oc`` during the run, so a run with the
default 50 workers peaks at roughly 450-550 processes/threads and fits in the required limit of 2048.

When the limit is reached anyway, the run continues with partial results; ``is_resource_limit_error()``
recognizes the errors (by their text and traceback) when a rule fails, before its trace may be hidden,
so the runner can log that the results are partial.
"""

import os
import traceback
from contextlib import contextmanager
from typing import Iterator

# oc mostly waits on the API server, so more threads do not make it faster
OC_GOMAXPROCS = 4
REQUIRED_PID_LIMIT = 2048

# Key of the internal result (not written to the JSON) that marks a result skipped by the process/thread limit
RESOURCE_LIMIT_RESULT_KEY = "resource_limit_error"

# Text of the errors seen when a thread cannot be created: Python's Thread.start(), and the Go runtime of oc.
# Each names thread creation, so it is not found in other errors.
THREAD_LIMIT_MARKERS = (
    "can't start new thread",
    "pthread_create failed",
    "failed to create new OS thread",
)
# A failed fork has the same text as other EAGAIN errors (e.g. non-blocking I/O), so it is recognized by the
# frame that raised it in the traceback: subprocess starts the child process in _execute_child
FORK_ERROR_MARKER = "BlockingIOError: [Errno 11]"
FORK_FRAME_MARKER = "in _execute_child"


def _visible_cpus() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # macOS, Windows
        return os.cpu_count() or 1


@contextmanager
def limit_go_threads() -> Iterator[None]:
    """Set GOMAXPROCS in os.environ (process-wide) inside the block, and restore the previous value after.

    A GOMAXPROCS set by the caller is replaced inside the block: a high value (or "off") would make
    each oc start one thread per CPU, so a run would no longer fit in a limit of 2048.
    """
    previous = os.environ.get("GOMAXPROCS")
    value = str(min(OC_GOMAXPROCS, _visible_cpus()))
    os.environ["GOMAXPROCS"] = value
    try:
        yield
    finally:
        if os.environ.get("GOMAXPROCS") == value:
            if previous is None:
                del os.environ["GOMAXPROCS"]
            else:
                os.environ["GOMAXPROCS"] = previous


def is_resource_limit_error(error_text: str) -> bool:
    """Return True if the error text (with its traceback) means a process or thread could not be created."""
    if any(marker in error_text for marker in THREAD_LIMIT_MARKERS):
        return True
    return FORK_ERROR_MARKER in error_text and FORK_FRAME_MARKER in error_text


def is_resource_limit_exception(error: BaseException) -> bool:
    """Return True if the exception (or one it was raised from) means a process or thread could not be created.

    For exceptions that are not re-raised, so their traceback is only on the exception object
    (e.g. a DataCollector error, which is kept only as text in the rule's result).
    """
    return is_resource_limit_error("".join(traceback.format_exception(error)))
