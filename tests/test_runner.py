"""Tests for runner.py - InClusterCheckRunner class."""

import os
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from in_cluster_checks import global_config
from in_cluster_checks.runner import InClusterCheckRunner


class TestInClusterCheckRunner:
    """Test InClusterCheckRunner class."""

    def test_init_default_config(self):
        """Test runner initialization with default parameters."""
        runner = InClusterCheckRunner()

        # Verify global config was set with defaults
        assert global_config.debug_rule_flag is False
        assert global_config.debug_rule_name == ""
        assert global_config.max_workers == 50
        assert global_config.namespace.startswith("incluster-checks-")

    def test_init_custom_config(self):
        """Test runner initialization with custom parameters."""
        runner = InClusterCheckRunner(
            debug_rule_flag=True,
            debug_rule_name="TestRule",
            max_workers=75,
        )

        # Verify global config was set with custom values
        assert global_config.debug_rule_flag is True
        assert global_config.debug_rule_name == "TestRule"
        assert global_config.max_workers == 75

    @pytest.mark.parametrize("max_workers", [0, -1])
    def test_init_rejects_max_workers_below_one(self, max_workers):
        """Test that max_workers below 1 is rejected instead of silently running with 1 worker."""
        with pytest.raises(ValueError, match=f"max_workers must be at least 1, got {max_workers}"):
            InClusterCheckRunner(max_workers=max_workers)

    def test_init_with_namespace(self):
        """Test runner initialization with custom namespace."""
        runner = InClusterCheckRunner(namespace="openshift-debug")

        # Verify global config was set with custom namespace
        assert global_config.namespace == "openshift-debug"

    def test_init_namespace_auto_generated(self):
        """Test runner initialization generates unique namespace."""
        runner1 = InClusterCheckRunner()
        ns1 = global_config.namespace
        runner2 = InClusterCheckRunner()
        ns2 = global_config.namespace

        assert ns1.startswith("incluster-checks-")
        assert ns2.startswith("incluster-checks-")
        assert ns1 != ns2

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_success(self, mock_executor_factory):
        """Test successful run."""
        # Mock executor factory
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.connect_all.return_value = None
        mock_factory_instance.disconnect_all.return_value = None
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner()
        output_path = Path("/tmp/test-results.json")

        # Mock the discover_domains to return an empty dict to avoid actual domain loading
        with patch.object(runner, 'discover_domains', return_value={}):
            # Mock StructedPrinter methods
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json') as mock_print:
                    result = runner.run(output_path=output_path)

                    assert result == str(output_path)
                    mock_print.assert_called_once_with([], str(output_path))

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_debug_mode_no_json(self, mock_executor_factory):
        """Test run in debug mode skips JSON output."""
        # Mock executor factory
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.connect_all.return_value = None
        mock_factory_instance.disconnect_all.return_value = None
        mock_executor_factory.return_value = mock_factory_instance

        # Create runner in debug mode
        runner = InClusterCheckRunner(
            debug_rule_flag=True,
            debug_rule_name="TestRule"
        )
        output_path = Path("/tmp/test-results.json")

        # Mock the discover_domains to return an empty dict
        with patch.object(runner, 'discover_domains', return_value={}):
            # Mock StructedPrinter methods
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json') as mock_print:
                    result = runner.run(output_path=output_path)

                    # In debug mode, JSON output should NOT be called
                    mock_print.assert_not_called()
                    assert result == str(output_path)

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_calls_print_to_json(self, mock_executor_factory):
        """Test that run() calls print_to_json."""
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.connect_all.return_value = None
        mock_factory_instance.disconnect_all.return_value = None
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner()
        output_path = Path("/tmp/test-results.json")

        with patch.object(runner, 'discover_domains', return_value={}):
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json') as mock_json:
                    runner.run(output_path=output_path)

                    mock_json.assert_called_once()

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_deletes_namespace_when_disconnect_fails(self, mock_executor_factory):
        """Test that the namespace is still deleted, and the disconnect error raised, when disconnect_all raises."""
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.disconnect_all.side_effect = RuntimeError("can't start new thread")
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner()
        output_path = Path("/tmp/test-results.json")

        with patch.object(runner, 'discover_domains', return_value={}):
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json') as mock_json:
                    with pytest.raises(RuntimeError, match="can't start new thread"):
                        runner.run(output_path=output_path)

        mock_json.assert_called_once()
        mock_factory_instance.delete_namespace.assert_called_once()

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_raises_all_cleanup_errors(self, mock_executor_factory):
        """Test that both cleanup errors are raised together when disconnect and namespace deletion fail."""
        disconnect_error = RuntimeError("disconnect failed")
        delete_error = ValueError("delete failed")
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.disconnect_all.side_effect = disconnect_error
        mock_factory_instance.delete_namespace.side_effect = delete_error
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner()

        with patch.object(runner, 'discover_domains', return_value={}):
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json'):
                    with pytest.raises(ExceptionGroup) as exc_info:
                        runner.run(output_path=Path("/tmp/test-results.json"))

        assert exc_info.value.exceptions == (disconnect_error, delete_error)
        assert str(exc_info.value) == (
            "Cleanup failed: RuntimeError: disconnect failed; ValueError: delete failed (2 sub-exceptions)"
        )

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_raises_cleanup_error_when_called_while_handling_an_error(self, mock_executor_factory):
        """Test that a cleanup error is raised after a successful run even inside the caller's except block."""
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.delete_namespace.side_effect = RuntimeError("delete failed")
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner()

        with patch.object(runner, 'discover_domains', return_value={}):
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json'):
                    try:
                        raise KeyError("caller error")
                    except KeyError:
                        with pytest.raises(RuntimeError, match="delete failed"):
                            runner.run(output_path=Path("/tmp/test-results.json"))

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_keyboard_interrupt_is_not_replaced_by_cleanup_error(self, mock_executor_factory):
        """Test that Ctrl+C during the run is raised, not a cleanup error, and cleanup still runs."""
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.disconnect_all.side_effect = RuntimeError("cleanup failed")
        mock_executor_factory.return_value = mock_factory_instance

        interrupted_domain = Mock()
        interrupted_domain.return_value.verify.side_effect = KeyboardInterrupt

        runner = InClusterCheckRunner()

        with patch.object(runner, 'discover_domains', return_value={"etcd": interrupted_domain}):
            with patch.object(runner, 'build_component_map', return_value={}):
                with pytest.raises(KeyboardInterrupt):
                    runner.run(output_path=Path("/tmp/test-results.json"))

        mock_factory_instance.delete_namespace.assert_called_once()

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_keeps_original_error_when_cleanup_fails(self, mock_executor_factory):
        """Test that a cleanup error does not replace the error from the domains."""
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.disconnect_all.side_effect = RuntimeError("cleanup failed")
        mock_executor_factory.return_value = mock_factory_instance

        failing_domain = Mock()
        failing_domain.return_value.verify.side_effect = RuntimeError("can't start new thread")

        runner = InClusterCheckRunner()

        with patch.object(runner, 'discover_domains', return_value={"etcd": failing_domain}):
            with patch.object(runner, 'build_component_map', return_value={}):
                with pytest.raises(RuntimeError, match="can't start new thread"):
                    runner.run(output_path=Path("/tmp/test-results.json"))

        mock_factory_instance.delete_namespace.assert_called_once()

    @patch('in_cluster_checks.runner.DataCollectorRunner')
    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_clears_collector_cache_when_it_fails(self, mock_executor_factory, mock_collector_runner):
        """Test that the data collector cache is cleared even when the run fails partway through."""
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_executor_factory.return_value = mock_factory_instance

        failing_domain = Mock()
        failing_domain.return_value.verify.side_effect = RuntimeError("domain failed")

        runner = InClusterCheckRunner()

        with patch.object(runner, 'discover_domains', return_value={"etcd": failing_domain}):
            with patch.object(runner, 'build_component_map', return_value={}):
                with pytest.raises(RuntimeError, match="domain failed"):
                    runner.run(output_path=Path("/tmp/test-results.json"))

        mock_collector_runner.clear_data_collector_cache.assert_called_once()
        mock_factory_instance.disconnect_all.assert_called_once()
        mock_factory_instance.delete_namespace.assert_called_once()

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_logs_and_raises_namespace_deletion_failure(self, mock_executor_factory, caplog):
        """Test that a delete_namespace error after a successful run is logged and raised unchanged."""
        delete_error = RuntimeError("delete failed")
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.delete_namespace.side_effect = delete_error
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner()

        with patch.object(runner, 'discover_domains', return_value={}):
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json'):
                    with pytest.raises(RuntimeError) as exc_info:
                        runner.run(output_path=Path("/tmp/test-results.json"))

        assert exc_info.value is delete_error
        assert "Failed to delete namespace: delete failed" in caplog.text

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_limits_oc_threads_while_running(self, mock_executor_factory, monkeypatch):
        """Test that GOMAXPROCS is set during the run and removed after."""
        monkeypatch.delenv("GOMAXPROCS", raising=False)
        seen = {}

        def connect_all():
            seen["gomaxprocs"] = os.environ.get("GOMAXPROCS")

        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = {f"node{i}": Mock() for i in range(80)}
        mock_factory_instance.connect_all.side_effect = connect_all
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner(max_workers=50)

        with patch.object(runner, 'discover_domains', return_value={}):
            with patch('in_cluster_checks.runner.StructedPrinter.format_results', return_value=[]):
                with patch('in_cluster_checks.runner.StructedPrinter.print_to_json'):
                    runner.run(output_path=Path("/tmp/test-results.json"))

        assert seen["gomaxprocs"] is not None and int(seen["gomaxprocs"]) >= 1
        assert global_config.max_workers == 50
        assert "GOMAXPROCS" not in os.environ

    @patch('in_cluster_checks.runner.NodeExecutorFactory')
    def test_run_removes_gomaxprocs_when_it_fails(self, mock_executor_factory, monkeypatch):
        """Test that GOMAXPROCS is removed when the run raises."""
        monkeypatch.delenv("GOMAXPROCS", raising=False)
        mock_factory_instance = Mock()
        mock_factory_instance.build_host_executors.return_value = []
        mock_factory_instance.connect_all.side_effect = KeyboardInterrupt
        mock_executor_factory.return_value = mock_factory_instance

        runner = InClusterCheckRunner(max_workers=50)
        with pytest.raises(KeyboardInterrupt):
            runner.run(output_path=Path("/tmp/test-results.json"))

        assert "GOMAXPROCS" not in os.environ
        mock_factory_instance.delete_namespace.assert_called_once()
