"""Tests for process_limits.py - GOMAXPROCS for oc and errors caused by the process/thread limit."""

import errno
import os
import subprocess
import traceback
from unittest.mock import patch

import pytest

from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.parallel_runner import ParallelRunner
from in_cluster_checks.core.process_limits import (
    is_resource_limit_error,
    is_resource_limit_exception,
    limit_go_threads,
)


@pytest.fixture
def host_80_cpus(monkeypatch):
    """An 80-CPU host with GOMAXPROCS unset."""
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(80)), raising=False)
    monkeypatch.delenv("GOMAXPROCS", raising=False)


class TestLimitGoThreads:
    def test_sets_4_and_removes_it(self, host_80_cpus):
        with limit_go_threads():
            assert os.environ["GOMAXPROCS"] == "4"
        assert "GOMAXPROCS" not in os.environ

    def test_never_more_than_the_cpus(self, host_80_cpus, monkeypatch):
        monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1}, raising=False)
        with limit_go_threads():
            assert os.environ["GOMAXPROCS"] == "2"

    def test_without_sched_getaffinity(self, host_80_cpus, monkeypatch):
        monkeypatch.delattr(os, "sched_getaffinity")
        monkeypatch.setattr(os, "cpu_count", lambda: 1)
        with limit_go_threads():
            assert os.environ["GOMAXPROCS"] == "1"

    def test_removes_it_on_error(self, host_80_cpus):
        with pytest.raises(KeyboardInterrupt):
            with limit_go_threads():
                raise KeyboardInterrupt
        assert "GOMAXPROCS" not in os.environ

    @pytest.mark.parametrize("caller_value", ["80", "off", "1"])
    def test_replaces_value_set_by_caller_and_restores_it(self, host_80_cpus, monkeypatch, caller_value):
        monkeypatch.setenv("GOMAXPROCS", caller_value)
        with limit_go_threads():
            assert os.environ["GOMAXPROCS"] == "4"
        assert os.environ["GOMAXPROCS"] == caller_value

    def test_restores_value_set_by_caller_on_error(self, host_80_cpus, monkeypatch):
        monkeypatch.setenv("GOMAXPROCS", "80")
        with pytest.raises(KeyboardInterrupt):
            with limit_go_threads():
                raise KeyboardInterrupt
        assert os.environ["GOMAXPROCS"] == "80"

    def test_keeps_value_changed_inside_the_block(self, host_80_cpus):
        with limit_go_threads():
            os.environ["GOMAXPROCS"] = "8"
        assert os.environ.pop("GOMAXPROCS") == "8"

    def test_value_reaches_child_processes(self, host_80_cpus):
        with limit_go_threads():
            out = subprocess.run(["sh", "-c", "echo $GOMAXPROCS"], capture_output=True, text=True, check=True)
        assert out.stdout.strip() == "4"


def _formatted_fork_failure() -> str:
    """Return the formatted error (as stored in the results) of a fork() that fails with EAGAIN."""
    eagain = BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
    with patch("subprocess._fork_exec", side_effect=eagain):
        try:
            subprocess.Popen(["true"])
        except BlockingIOError as e:
            return ParallelRunner.format_exception_for_json(e, traceback.format_exc())
    raise AssertionError("Popen did not raise")


def _formatted_error(error: Exception) -> str:
    try:
        raise error
    except Exception as e:
        return ParallelRunner.format_exception_for_json(e, traceback.format_exc())


class TestIsResourceLimitError:
    def test_detects_fork_failure(self):
        assert is_resource_limit_error(_formatted_fork_failure())

    @pytest.mark.parametrize(
        "error_text",
        [
            "RuntimeError: can't start new thread",
            "runtime/cgo: pthread_create failed: Resource temporarily unavailable\nSIGABRT: abort",
            "runtime: failed to create new OS thread (have 2 already; errno=11)\n"
            "runtime: may need to increase max user processes (ulimit -u)\nfatal error: newosproc",
        ],
    )
    def test_detects_thread_limit_errors(self, error_text):
        assert is_resource_limit_error(error_text)

    def test_ignores_eagain_not_raised_by_fork(self):
        """Other EAGAIN errors (e.g. non-blocking I/O) have the same type and text as a fork failure."""
        assert not is_resource_limit_error(
            _formatted_error(BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable"))
        )

    @pytest.mark.parametrize(
        "error_text", ["ValueError: bad output", "TimeoutError: timed out", "OSError: Resource temporarily unavailable", ""]
    )
    def test_ignores_other_errors(self, error_text):
        assert not is_resource_limit_error(error_text)


def _fork_failure() -> BlockingIOError:
    """Return the exception (with its traceback) of a fork() that fails with EAGAIN."""
    eagain = BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
    with patch("subprocess._fork_exec", side_effect=eagain):
        try:
            subprocess.Popen(["true"])
        except BlockingIOError as e:
            return e
    raise AssertionError("Popen did not raise")


class TestIsResourceLimitException:
    def test_detects_fork_failure(self):
        """str() of a failed fork is only "[Errno 11] ...", so the traceback on the exception is needed."""
        assert is_resource_limit_exception(_fork_failure())

    def test_detects_fork_failure_raised_from(self):
        fork_error = _fork_failure()
        try:
            raise UnExpectedSystemOutput("10.0.0.1", "lsblk", "") from fork_error
        except UnExpectedSystemOutput as e:
            assert is_resource_limit_exception(e)

    def test_detects_thread_error(self):
        assert is_resource_limit_exception(RuntimeError("can't start new thread"))

    def test_ignores_eagain_not_raised_by_fork(self):
        try:
            raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        except BlockingIOError as e:
            assert not is_resource_limit_exception(e)
