"""Tests for ParallelRunner."""

import errno
import logging
import os
import signal
import subprocess
import threading
import time
from unittest.mock import Mock, patch

import pytest

from in_cluster_checks import global_config
from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.parallel_runner import ParallelRunner
from in_cluster_checks.core.rule_result import PrerequisiteResult, RuleResult


class TestParallelRunner:
    """Test ParallelRunner functionality."""

    def test_run_in_parallel(self):
        """Test running validators in parallel."""
        # Create mock validators with actual name attribute
        results = []

        def mock_target_func(validator, results_list):
            """Mock function that records execution."""
            time.sleep(0.01)  # Simulate work
            results_list.append(validator.validator_name)

        validators = []
        for i in range(3):
            v = Mock()
            v.validator_name = f"validator{i}"
            validators.append(v)

        ParallelRunner.run_in_parallel(
            validators,
            mock_target_func,
            results
        )

        # All validators should have run
        assert len(results) == 3
        assert "validator0" in results
        assert "validator1" in results
        assert "validator2" in results

    def test_run_in_parallel_with_kwargs(self):
        """Test running validators with keyword arguments."""
        results = {}

        def mock_target_func(validator, results_dict, extra_param=None):
            """Mock function with kwargs."""
            results_dict[validator.validator_name] = extra_param

        validators = []
        for i in range(2):
            v = Mock()
            v.validator_name = f"validator{i}"
            validators.append(v)

        ParallelRunner.run_in_parallel(
            validators,
            mock_target_func,
            results,
            extra_param="test_value"
        )

        assert len(results) == 2
        assert results["validator0"] == "test_value"
        assert results["validator1"] == "test_value"

    def test_run_in_parallel_empty_list(self):
        """Test running with empty validator list."""
        results = []

        def mock_target_func(validator, results_list):
            results_list.append(validator.name)

        # Should not raise exception
        ParallelRunner.run_in_parallel([], mock_target_func, results)

        assert len(results) == 0

    def test_run_data_collectors_in_parallel(self):
        """Test running data collectors in parallel."""
        # Create mock collectors
        collectors = []
        for i in range(3):
            collector = Mock()
            collector.get_host_name.return_value = f"host{i}"
            collector.collect_data.return_value = {"data": f"value{i}"}
            collector.get_bash_cmd_lines.return_value = [f"cmd{i}"]
            collector.get_rule_log.return_value = [f"log{i}"]
            collectors.append(collector)

        results_dict = {}

        ParallelRunner.run_data_collectors_in_parallel(
            collectors,
            results_dict
        )

        # All collectors should have run
        assert len(results_dict) == 3
        assert results_dict["host0"]["data"] == {"data": "value0"}
        assert results_dict["host0"]["bash_cmd_lines"] == ["cmd0"]
        assert results_dict["host0"]["rule_log"] == ["log0"]
        assert results_dict["host0"]["exception"] is None

    def test_run_data_collectors_with_exception(self):
        """Test data collector exception handling."""
        # Create collector that raises exception
        collector = Mock()
        collector.get_host_name.return_value = "host1"
        collector.collect_data.side_effect = Exception("Collection failed")
        collector.get_bash_cmd_lines.return_value = []
        collector.get_rule_log.return_value = []
        collector.format_exception_for_logging.return_value = "Exception: Collection failed"

        results_dict = {}

        ParallelRunner.run_data_collectors_in_parallel(
            [collector],
            results_dict
        )

        # Should record exception
        assert "host1" in results_dict
        assert results_dict["host1"]["data"] is None
        assert results_dict["host1"]["exception"] == "Exception: Collection failed"


class TestRunBounded:
    """Tests for the worker limit, thread start failures and Ctrl+C handling in ParallelRunner.run_bounded."""

    @staticmethod
    def _tracking_target():
        """Return (state, target) where target records how many calls run at the same time."""
        lock = threading.Lock()
        state = {"running": 0, "peak": 0, "done": []}

        def target(item, *args):
            with lock:
                state["running"] += 1
                state["peak"] = max(state["peak"], state["running"])
            time.sleep(0.02)
            with lock:
                state["running"] -= 1
                state["done"].append(item)

        return state, target

    @staticmethod
    def _start_succeeding(times):
        """Return a Thread.start replacement that starts `times` threads, then raises like a thread limit."""
        original_start = threading.Thread.start
        started = {"count": 0}

        def start(thread):
            if started["count"] >= times:
                raise RuntimeError("can't start new thread")
            started["count"] += 1
            original_start(thread)

        return start, started

    @pytest.mark.parametrize("max_workers", [0, -1])
    def test_run_bounded_rejects_max_workers_below_one(self, monkeypatch, max_workers):
        """A max_workers set directly on global_config is rejected, not silently run with 1 worker."""
        monkeypatch.setattr(global_config, "max_workers", max_workers)
        target = Mock()

        with pytest.raises(ValueError, match=f"max_workers must be at least 1, got {max_workers}"):
            ParallelRunner.run_bounded([0, 1], target)
        target.assert_not_called()

    def test_max_workers_one_runs_items_one_by_one(self, monkeypatch):
        """With max_workers=1, items run one at a time, in the given order, in one worker thread."""
        monkeypatch.setattr(global_config, "max_workers", 1)
        state, target = self._tracking_target()
        threads = set()

        def tracked(item):
            threads.add(threading.current_thread().name)
            target(item)

        ParallelRunner.run_bounded(list(range(5)), tracked)

        assert state["done"] == list(range(5))
        assert state["peak"] == 1
        assert len(threads) == 1

    def test_run_bounded_never_exceeds_max_workers(self, monkeypatch):
        monkeypatch.setattr(global_config, "max_workers", 3)
        state, target = self._tracking_target()

        ParallelRunner.run_bounded(list(range(20)), target)

        assert sorted(state["done"]) == list(range(20))
        assert state["peak"] <= 3

    def test_run_target_in_parallel_respects_max_workers(self, monkeypatch):
        monkeypatch.setattr(global_config, "max_workers", 4)
        state, target = self._tracking_target()

        ParallelRunner.run_target_in_parallel(list(range(25)), target, Mock())

        assert sorted(state["done"]) == list(range(25))
        assert state["peak"] <= 4

    def test_run_in_parallel_respects_max_workers(self, monkeypatch):
        monkeypatch.setattr(global_config, "max_workers", 2)
        state, target = self._tracking_target()

        ParallelRunner.run_in_parallel(list(range(10)), target)

        assert sorted(state["done"]) == list(range(10))
        assert state["peak"] <= 2

    def test_starts_at_most_one_thread_per_item(self, monkeypatch):
        monkeypatch.setattr(global_config, "max_workers", 50)
        start, started = self._start_succeeding(100)
        monkeypatch.setattr(threading.Thread, "start", start)

        ParallelRunner.run_bounded([0, 1, 2], Mock())

        assert started["count"] == 3

    @pytest.mark.parametrize("fallback", [False, True])
    def test_empty_input_returns(self, fallback):
        target = Mock()

        ParallelRunner.run_bounded([], target, fallback_in_current_thread=fallback)

        target.assert_not_called()

    def test_nested_calls_complete(self, monkeypatch):
        """A thread that starts its own bounded run (rule -> data collectors) must not wait forever."""
        monkeypatch.setattr(global_config, "max_workers", 2)
        done = []

        def inner(item):
            done.append(item)

        def outer(item):
            ParallelRunner.run_bounded([(item, i) for i in range(3)], inner)

        worker = threading.Thread(target=ParallelRunner.run_bounded, args=([0, 1, 2], outer), daemon=True)
        worker.start()
        worker.join(timeout=10)

        assert not worker.is_alive()
        assert len(done) == 9

    def test_continues_with_fewer_threads_when_thread_cannot_start(self, monkeypatch, caplog):
        """Only one worker can start: every item still runs, once, before the call returns."""
        monkeypatch.setattr(global_config, "max_workers", 4)
        start, started = self._start_succeeding(1)
        monkeypatch.setattr(threading.Thread, "start", start)
        state, target = self._tracking_target()

        with caplog.at_level(logging.WARNING):
            ParallelRunner.run_bounded(list(range(8)), target)

        assert sorted(state["done"]) == list(range(8))
        assert started["count"] == 1
        assert state["peak"] == 1
        assert caplog.text.count("Could not start a new thread (can't start new thread); continuing with 1 thread(s).") == 1

    def test_any_error_from_thread_start_means_fewer_threads(self, monkeypatch):
        original_start = threading.Thread.start
        calls = {"count": 0}

        def start_once_then_fail(thread):
            calls["count"] += 1
            if calls["count"] > 1:
                raise ValueError("unexpected")
            original_start(thread)

        monkeypatch.setattr(threading.Thread, "start", start_once_then_fail)
        done = []

        ParallelRunner.run_bounded([0, 1, 2], done.append)

        assert sorted(done) == [0, 1, 2]

    def test_raises_when_no_thread_can_start(self, monkeypatch):
        start, _ = self._start_succeeding(0)
        monkeypatch.setattr(threading.Thread, "start", start)
        target = Mock()

        with pytest.raises(RuntimeError, match="^can't start new thread$"):
            ParallelRunner.run_bounded([0, 1, 2], target)

        target.assert_not_called()

    def test_fallback_runs_items_in_current_thread_when_no_thread_can_start(self, monkeypatch):
        start, _ = self._start_succeeding(0)
        monkeypatch.setattr(threading.Thread, "start", start)
        done = []

        ParallelRunner.run_bounded([0, 1, 2], done.append, fallback_in_current_thread=True)

        assert done == [0, 1, 2]

    def test_error_in_one_item_is_reported_and_does_not_stop_the_others(self, monkeypatch):
        """An item's exception goes to threading.excepthook (like a plain thread) and the worker continues."""
        monkeypatch.setattr(global_config, "max_workers", 1)
        reported = []
        monkeypatch.setattr(threading, "excepthook", reported.append)
        done = []

        def target(item):
            if item == 0:
                raise ValueError("boom")
            done.append(item)

        ParallelRunner.run_bounded([0, 1, 2], target)

        assert done == [1, 2]
        assert len(reported) == 1
        assert reported[0].exc_type is ValueError
        assert str(reported[0].exc_value) == "boom"
        assert reported[0].thread.name == "target-worker"

    @pytest.mark.parametrize("error", [SystemExit(1), GeneratorExit()])
    def test_non_exception_error_in_one_item_does_not_skip_the_others(self, monkeypatch, error):
        """A BaseException that is not an Exception ends only that item, not the worker and its queue."""
        monkeypatch.setattr(global_config, "max_workers", 1)
        reported = []
        monkeypatch.setattr(threading, "excepthook", reported.append)
        done = []

        def target(item):
            if item == 0:
                raise error
            done.append(item)

        ParallelRunner.run_bounded([0, 1, 2], target)

        assert done == [1, 2]
        assert [r.exc_type for r in reported] == [type(error)]

    def test_ctrl_c_in_fallback_stops_the_items(self, monkeypatch):
        """In the calling thread (fallback), Ctrl+C is not swallowed: the remaining items do not run."""
        start, _ = self._start_succeeding(0)
        monkeypatch.setattr(threading.Thread, "start", start)
        done = []

        def target(item):
            if item == 0:
                raise KeyboardInterrupt
            done.append(item)

        with pytest.raises(KeyboardInterrupt):
            ParallelRunner.run_bounded([0, 1, 2], target, fallback_in_current_thread=True)

        assert done == []

    @staticmethod
    def _items_that_block(count_to_signal):
        """Return (state, target): each item marks itself started, waits on `release`, then records itself."""
        lock = threading.Lock()
        state = {"started": [], "finished": [], "all_started": threading.Event(), "release": threading.Event()}

        def target(item):
            with lock:
                state["started"].append(item)
                if len(state["started"]) == count_to_signal:
                    state["all_started"].set()
            state["release"].wait(timeout=10)
            time.sleep(0.2)
            with lock:
                state["finished"].append(item)

        return state, target

    @pytest.mark.skipif(
        threading.current_thread() is not threading.main_thread(), reason="needs SIGINT in the main thread"
    )
    def test_ctrl_c_waits_for_running_items_when_requested(self, monkeypatch, caplog):
        """Real Ctrl+C while waiting: running items finish before the error, queued items never start."""
        caplog.set_level(logging.WARNING)
        monkeypatch.setattr(global_config, "max_workers", 2)
        state, target = self._items_that_block(2)

        def send_then_release():
            if state["all_started"].wait(timeout=10):
                os.kill(os.getpid(), signal.SIGINT)
                time.sleep(0.1)
                state["release"].set()

        threading.Thread(target=send_then_release, daemon=True).start()
        with pytest.raises(KeyboardInterrupt):
            ParallelRunner.run_bounded(list(range(6)), target, interrupt_wait_timeout=30)

        assert sorted(state["finished"]) == [0, 1]
        time.sleep(0.5)
        assert sorted(state["started"]) == [0, 1]
        assert "Interrupted; waiting for 2 running item(s) to finish" in caplog.text

    @pytest.mark.skipif(
        threading.current_thread() is not threading.main_thread(), reason="needs SIGINT in the main thread"
    )
    def test_ctrl_c_does_not_wait_by_default(self, monkeypatch):
        monkeypatch.setattr(global_config, "max_workers", 2)
        state, target = self._items_that_block(2)

        def send():
            if state["all_started"].wait(timeout=10):
                os.kill(os.getpid(), signal.SIGINT)

        threading.Thread(target=send, daemon=True).start()
        with pytest.raises(KeyboardInterrupt):
            ParallelRunner.run_bounded(list(range(6)), target)

        assert state["finished"] == []
        state["release"].set()
        time.sleep(0.5)
        assert sorted(state["started"]) == [0, 1]

    def test_interrupt_inside_thread_start_waits_for_that_worker(self, monkeypatch):
        """Ctrl+C can interrupt Thread.start() after the thread is already running; its item is still awaited."""
        original_start = threading.Thread.start
        entered = threading.Event()

        def start_then_interrupt(thread):
            original_start(thread)
            # Interrupt only once the worker is inside its item, so the test checks that a running
            # item finishes (a worker that sees stop before taking an item correctly exits without it)
            entered.wait(timeout=5)
            raise KeyboardInterrupt

        monkeypatch.setattr(threading.Thread, "start", start_then_interrupt)
        finished = []

        def target(item):
            entered.set()
            time.sleep(0.3)
            finished.append(item)

        with pytest.raises(KeyboardInterrupt):
            ParallelRunner.run_bounded([0, 1, 2], target, interrupt_wait_timeout=30)

        assert finished == [0]

    @staticmethod
    def _interrupt_on_start(call_number, items_running, create_thread_first):
        """Return a Thread.start replacement that raises KeyboardInterrupt on its `call_number`-th call.

        Before raising it waits until `items_running` is set, so the earlier workers are inside an item
        (a worker that sees the stop before taking an item correctly exits without it, and is not awaited).
        With create_thread_first, the thread of that call is created before the interrupt.
        """
        original_start = threading.Thread.start
        calls = {"count": 0}

        def start(thread):
            calls["count"] += 1
            if calls["count"] == call_number:
                if create_thread_first:
                    original_start(thread)
                assert items_running.wait(timeout=5)
                raise KeyboardInterrupt
            original_start(thread)

        return start

    @staticmethod
    def _count_running(expected):
        """Return (event, enter): enter() marks one item as running; the event is set once `expected` are."""
        lock = threading.Lock()
        running = {"count": 0}
        all_running = threading.Event()

        def enter():
            with lock:
                running["count"] += 1
                if running["count"] == expected:
                    all_running.set()

        return all_running, enter

    def test_interrupt_before_thread_exists_does_not_wait_for_it(self, monkeypatch, caplog):
        """Ctrl+C inside start() before the thread is created: the wait ends when the running items end."""
        monkeypatch.setattr(global_config, "max_workers", 4)
        all_running, enter = self._count_running(3)
        monkeypatch.setattr(threading.Thread, "start", self._interrupt_on_start(4, all_running, False))
        finished_items = []

        def target(item):
            enter()
            time.sleep(0.2)
            finished_items.append(item)

        started_at = time.monotonic()
        with caplog.at_level(logging.WARNING), pytest.raises(KeyboardInterrupt):
            ParallelRunner.run_bounded(list(range(8)), target, interrupt_wait_timeout=30)
        elapsed = time.monotonic() - started_at

        assert elapsed < 5  # not the 30s limit
        assert sorted(finished_items) == [0, 1, 2]
        assert "Interrupted; waiting for 3 running item(s) to finish" in caplog.text
        assert "wait time limit reached" not in caplog.text

    def test_interrupt_wait_uses_one_deadline(self, monkeypatch, caplog):
        """Running items that hang: the wait stops at one shared deadline, not one timeout per worker."""
        monkeypatch.setattr(global_config, "max_workers", 4)
        all_running, enter = self._count_running(3)
        monkeypatch.setattr(threading.Thread, "start", self._interrupt_on_start(4, all_running, False))
        release = threading.Event()

        def target(item):
            enter()
            release.wait(timeout=5)

        started_at = time.monotonic()
        with caplog.at_level(logging.WARNING), pytest.raises(KeyboardInterrupt):
            ParallelRunner.run_bounded(list(range(8)), target, interrupt_wait_timeout=0.5)
        elapsed = time.monotonic() - started_at
        release.set()

        assert 0.5 <= elapsed < 1.4  # one shared deadline; separate timeouts per worker would take 3 x 0.5s
        assert "Interrupted; waiting for 3 running item(s) to finish" in caplog.text
        assert "Stopped waiting for running items: wait time limit reached" in caplog.text

    def test_interrupt_wait_deadline_is_shared_by_all_workers(self, monkeypatch):
        """Workers that each finish just within one timeout must not stretch the wait to workers x timeout."""
        monkeypatch.setattr(global_config, "max_workers", 4)
        all_running, enter = self._count_running(4)
        monkeypatch.setattr(threading.Thread, "start", self._interrupt_on_start(4, all_running, True))

        def target(item):
            enter()
            time.sleep(0.4 * (item + 1))  # item i finishes at 0.4 * (i + 1)s: each within 0.5s of the previous

        started_at = time.monotonic()
        with pytest.raises(KeyboardInterrupt):
            ParallelRunner.run_bounded(list(range(4)), target, interrupt_wait_timeout=0.5)
        elapsed = time.monotonic() - started_at

        assert 0.5 <= elapsed < 1.0  # separate timeouts per worker would wait until the last one, at about 1.6s

    def test_interrupt_wait_timeout_is_not_passed_to_target(self):
        received = []

        def target(item, **kwargs):
            received.append(kwargs)

        ParallelRunner.run_bounded([0], target, interrupt_wait_timeout=1, fallback_in_current_thread=True, extra="value")

        assert received == [{"extra": "value"}]


class TestPrintExceptionResourceLimit:
    """print_exception() marks results skipped because a process or thread could not be created."""

    @staticmethod
    def _print(failing_action, is_clean_cmd_info=False):
        printer = Mock()
        rule = Mock(title="rule")
        rule.get_bash_cmd_lines.return_value = []
        rule.get_rule_log.return_value = []
        try:
            failing_action()
        except Exception as e:
            ParallelRunner.print_exception(e, printer, rule, in_maintenance=False, is_clean_cmd_info=is_clean_cmd_info)
        return printer.print_result.call_args.kwargs

    @staticmethod
    def _fail_fork():
        eagain = BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")
        with patch("subprocess._fork_exec", side_effect=eagain):
            subprocess.Popen(["true"])

    def test_marks_fork_failure(self):
        result = self._print(self._fail_fork)
        assert result["status"] == "skip"
        assert result["resource_limit_error"] is True

    def test_marks_fork_failure_when_trace_is_hidden(self):
        """The mark is decided before the trace of a rule with is_clean_cmd_info is replaced."""
        result = self._print(self._fail_fork, is_clean_cmd_info=True)
        assert result["exception"] == "** full trace is not available here for this rule **"
        assert result["resource_limit_error"] is True

    def test_marks_go_thread_error_in_unexpected_system_output(self):
        def fail():
            raise UnExpectedSystemOutput("10.0.0.1", "lsblk", "runtime/cgo: pthread_create failed")

        result = self._print(fail)
        assert result["problem_type"] == "SYS_PROBLEM"
        assert result["resource_limit_error"] is True

    def test_does_not_mark_other_errors(self):
        def fail():
            raise BlockingIOError(errno.EAGAIN, "Resource temporarily unavailable")

        assert self._print(fail)["resource_limit_error"] is False

    def test_marks_error_when_a_data_collector_hit_the_limit(self):
        """A collector's fork failure reaches the rule only as text ("[Errno 11] ..."), so the rule carries the mark."""
        printer = Mock()
        rule = Mock(title="rule", resource_limit_error=True)
        rule.get_bash_cmd_lines.return_value = []
        rule.get_rule_log.return_value = []
        try:
            raise UnExpectedSystemOutput("node1", "DataCollector: X", "[Errno 11] Resource temporarily unavailable")
        except UnExpectedSystemOutput as e:
            ParallelRunner.print_exception(e, printer, rule, in_maintenance=False, is_clean_cmd_info=False)

        assert printer.print_result.call_args.kwargs["resource_limit_error"] is True


class TestRunRuleOnOneHostResourceLimit:
    """A rule that returns a result from incomplete collector data is marked."""

    class _RuleMock(Mock):
        @classmethod
        def get_links(cls):
            return []

    def _run(self, resource_limit_error):
        printer = Mock()
        rule = self._RuleMock(title="rule", resource_limit_error=resource_limit_error)
        rule.get_host_roles.return_value = []
        rule.is_prerequisite_fulfilled.return_value = PrerequisiteResult.met()
        rule.run_rule.return_value = RuleResult.passed()
        ParallelRunner.run_rule_on_one_host(rule, printer)
        return printer.print_result.call_args.kwargs

    def test_marks_result_when_a_data_collector_hit_the_limit(self):
        result = self._run(True)
        assert result["status"] == "pass"
        assert result["resource_limit_error"] is True

    def test_does_not_mark_result_otherwise(self):
        assert self._run(False)["resource_limit_error"] is False

    def test_marks_failed_result_and_keeps_its_status(self):
        """E.g. a rule that reports "not reachable" because its oc command could not start its threads."""
        printer = Mock()
        rule = self._RuleMock(title="rule", resource_limit_error=True)
        rule.get_host_roles.return_value = []
        rule.is_prerequisite_fulfilled.return_value = PrerequisiteResult.met()
        rule.run_rule.return_value = RuleResult.failed("host is not reachable")
        ParallelRunner.run_rule_on_one_host(rule, printer)

        result = printer.print_result.call_args.kwargs
        assert result["status"] == "fail"
        assert result["resource_limit_error"] is True

    @pytest.mark.parametrize("resource_limit_error", [True, False])
    def test_not_applicable_result_is_marked_when_the_prerequisite_hit_the_limit(self, resource_limit_error):
        printer = Mock()
        rule = self._RuleMock(title="rule", resource_limit_error=resource_limit_error)
        rule.get_host_roles.return_value = []
        rule.is_prerequisite_fulfilled.return_value = PrerequisiteResult.not_met("command not found")
        ParallelRunner.run_rule_on_one_host(rule, printer)

        result = printer.print_result.call_args.kwargs
        assert result["status"] == "na"
        assert result["resource_limit_error"] is resource_limit_error
