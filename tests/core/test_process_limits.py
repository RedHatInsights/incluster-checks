"""Tests for process_limits.py - GOMAXPROCS for oc."""

import os
import subprocess

import pytest

from in_cluster_checks.core.process_limits import limit_go_threads


@pytest.fixture
def host_80_cpus(monkeypatch):
    """An 80-CPU host with GOMAXPROCS unset."""
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(80)))
    monkeypatch.delenv("GOMAXPROCS", raising=False)


class TestLimitGoThreads:
    def test_sets_4_and_removes_it(self, host_80_cpus):
        with limit_go_threads():
            assert os.environ["GOMAXPROCS"] == "4"
        assert "GOMAXPROCS" not in os.environ

    def test_never_more_than_the_cpus(self, host_80_cpus, monkeypatch):
        monkeypatch.setattr(os, "sched_getaffinity", lambda pid: {0, 1})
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

    def test_keeps_value_set_by_caller(self, host_80_cpus, monkeypatch):
        monkeypatch.setenv("GOMAXPROCS", "16")
        with limit_go_threads():
            assert os.environ["GOMAXPROCS"] == "16"
        assert os.environ["GOMAXPROCS"] == "16"

    def test_value_reaches_child_processes(self, host_80_cpus):
        with limit_go_threads():
            out = subprocess.run(["sh", "-c", "echo $GOMAXPROCS"], capture_output=True, text=True, check=True)
        assert out.stdout.strip() == "4"
