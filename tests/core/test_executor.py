"""Tests for NodeExecutor."""

import json
import logging
import threading
import time
from unittest.mock import Mock, patch, MagicMock

import pytest

from in_cluster_checks.core.exceptions import HostNotReachable, UnExpectedSystemOutput
from in_cluster_checks.core.executor import NodeExecutor, OrchestratorExecutor
from in_cluster_checks.utils.enums import Objectives
from in_cluster_checks.utils.safe_cmd_string import SafeCmdString


class TestNodeExecutor:
    """Test NodeExecutor functionality."""

    @patch('in_cluster_checks.core.executor.oc')
    def test_init(self, mock_oc):
        """Test NodeExecutor initialization."""
        executor = NodeExecutor("test-node", "192.168.1.10")

        assert executor.node_name == "test-node"
        assert executor.ip == "192.168.1.10"
        assert executor.host_name == "test-node"
        assert executor.namespace == "default"
        assert executor.is_local is False
        assert executor.is_connected is False
        assert executor._pod_id is None

    @patch('in_cluster_checks.core.executor.oc')
    def test_init_custom_namespace(self, mock_oc):
        """Test NodeExecutor initialization with custom namespace."""
        executor = NodeExecutor("test-node", "192.168.1.10", namespace="openshift-test")

        assert executor.node_name == "test-node"
        assert executor.ip == "192.168.1.10"
        assert executor.namespace == "openshift-test"

    def test_init_without_openshift_client(self):
        """Test NodeExecutor initialization without openshift_client library."""
        with patch('in_cluster_checks.core.executor.oc', None):
            with pytest.raises(ImportError, match="openshift_client library is required"):
                NodeExecutor("test-node", "192.168.1.10")

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.atexit')
    @patch('in_cluster_checks.core.executor.time')
    def test_connect_success(self, mock_time, mock_atexit, mock_oc):
        """Test successful connection."""
        # Mock oc debug pod creation
        mock_result = Mock()
        mock_result.out.return_value = json.dumps({
            "metadata": {"name": "temp", "namespace": "default"},
            "spec": {}
        })
        mock_oc.invoke.return_value = mock_result
        mock_oc.create.return_value = None

        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.connect()

        assert executor.is_connected is True
        assert executor._pod_id is not None
        assert "test-node-debug-" in executor._pod_id
        mock_atexit.register.assert_called_once_with(executor.close_connection)

    @patch('in_cluster_checks.core.executor.oc')
    def test_connect_already_connected(self, mock_oc):
        """Test connect when already connected."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "existing-pod"

        executor.connect()

        # Should not try to create new pod
        mock_oc.invoke.assert_not_called()

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.time')
    def test_connect_failure(self, mock_time, mock_oc):
        """Test connection failure."""
        # Mock oc debug to raise exception
        mock_oc.invoke.side_effect = Exception("Connection failed")

        executor = NodeExecutor("test-node", "192.168.1.10")

        with pytest.raises(HostNotReachable, match="Cannot create oc debug pod"):
            executor.connect()

        assert executor.is_connected is False

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.atexit')
    @patch('in_cluster_checks.core.executor.time')
    def test_connect_after_earlier_failure_is_logged_as_retry(self, mock_time, mock_atexit, mock_oc, caplog):
        """Test that a node counted as failed by the connect summary says so when a later connect succeeds."""
        mock_result = Mock()
        mock_result.out.return_value = json.dumps({"metadata": {"name": "temp", "namespace": "default"}, "spec": {}})
        mock_oc.invoke.side_effect = [Exception("Connection failed"), mock_result]
        executor = NodeExecutor("test-node", "192.168.1.10")

        with pytest.raises(HostNotReachable):
            executor.connect()
        with caplog.at_level(logging.INFO):
            executor.connect()

        assert executor.is_connected is True
        assert f"Connected to test-node on retry: debug pod {executor._pod_id}" in caplog.text
        assert "Debug pod created for node" not in caplog.text

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.atexit')
    @patch('in_cluster_checks.core.executor.time')
    def test_reconnect_after_success_is_not_logged_as_retry(self, mock_time, mock_atexit, mock_oc, caplog):
        """Test that only a connect after a failed connect is called a retry."""
        mock_result = Mock()
        mock_result.out.return_value = json.dumps({"metadata": {"name": "temp", "namespace": "default"}, "spec": {}})
        mock_oc.invoke.return_value = mock_result
        executor = NodeExecutor("test-node", "192.168.1.10")

        with caplog.at_level(logging.INFO):
            executor.connect()
            executor.is_connected = False
            executor.connect()

        assert "on retry" not in caplog.text
        assert caplog.text.count("Debug pod created for node test-node") == 2

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.time')
    def test_generate_debug_pod_creates_unique_id(self, mock_time, mock_oc):
        """Test that debug pod gets unique ID."""
        mock_result = Mock()
        mock_result.out.return_value = json.dumps({
            "metadata": {"name": "temp", "namespace": "default"},
            "spec": {}
        })
        mock_oc.invoke.return_value = mock_result

        executor1 = NodeExecutor("test-node", "192.168.1.10")
        executor2 = NodeExecutor("test-node", "192.168.1.10")

        executor1._generate_debug_pod()
        executor2._generate_debug_pod()

        # Pod IDs should be different
        assert executor1._pod_id != executor2._pod_id
        assert "test-node-debug-" in executor1._pod_id
        assert "test-node-debug-" in executor2._pod_id

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.time')
    def test_pod_name_kept_when_wait_after_create_is_interrupted(self, mock_time, mock_oc):
        """Ctrl+C during the wait after the pod is created must leave its name set, so cleanup can delete it."""
        mock_result = Mock()
        mock_result.out.return_value = json.dumps({"metadata": {"name": "temp", "namespace": "default"}, "spec": {}})
        mock_oc.invoke.return_value = mock_result
        mock_time.sleep.side_effect = KeyboardInterrupt

        executor = NodeExecutor("test-node", "192.168.1.10")

        with pytest.raises(KeyboardInterrupt):
            executor.connect()

        mock_oc.create.assert_called_once()
        assert executor._pod_id is not None
        assert "test-node-debug-" in executor._pod_id
        assert executor.is_connected is False

    @patch('in_cluster_checks.core.executor.oc')
    def test_execute_cmd_success(self, mock_oc):
        """Test successful command execution."""
        # Setup connected executor
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"

        # Mock command result
        mock_result = Mock()
        mock_result.status.return_value = 0
        mock_result.out.return_value = "command output"
        mock_result.err.return_value = ""
        mock_oc.invoke.return_value = mock_result

        rc, out, err = executor.execute_cmd(SafeCmdString("echo test"))

        assert rc == 0
        assert out == "command output"
        assert err == ""

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.time')
    @patch('in_cluster_checks.core.executor.atexit')
    def test_execute_cmd_auto_connect(self, mock_atexit, mock_time, mock_oc):
        """Test execute_cmd auto-connects if not connected."""
        # Mock oc debug pod creation
        mock_result = Mock()
        mock_result.out.return_value = json.dumps({
            "metadata": {"name": "temp", "namespace": "default"},
            "spec": {}
        })
        mock_result.status.return_value = 0
        mock_oc.invoke.return_value = mock_result

        executor = NodeExecutor("test-node", "192.168.1.10")

        rc, out, err = executor.execute_cmd(SafeCmdString("echo test"))

        assert executor.is_connected is True

    @patch('in_cluster_checks.core.executor.oc')
    def test_execute_cmd_pod_disappeared_reconnect(self, mock_oc):
        """Test reconnect on pod-not-found error."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "old-pod"

        # Mock reconnect debug pod creation
        mock_reconnect_result = Mock()
        mock_reconnect_result.out.return_value = json.dumps({
            "metadata": {"name": "new", "namespace": "default"},
            "spec": {}
        })

        # Mock successful command after reconnect
        mock_cmd_result = Mock()
        mock_cmd_result.status.return_value = 0
        mock_cmd_result.out.return_value = "output"
        mock_cmd_result.err.return_value = ""

        # First invoke() call raises exception, second is for reconnect debug, third is retry
        call_count = [0]
        def invoke_side_effect(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                # First rsh command fails with NotFound
                raise Exception("Error from server (NotFound): pod not found")
            elif call_count[0] == 2:
                # Reconnect debug pod creation
                return mock_reconnect_result
            else:
                # Retry rsh command succeeds
                return mock_cmd_result

        mock_oc.invoke.side_effect = invoke_side_effect

        with patch('in_cluster_checks.core.executor.time'), \
             patch('in_cluster_checks.core.executor.atexit'):
            rc, out, err = executor.execute_cmd(SafeCmdString("echo test"))

        assert rc == 0
        assert out == "output"

    @patch('in_cluster_checks.core.executor.oc')
    def test_execute_cmd_other_exception_reraises(self, mock_oc):
        """Test that non-NotFound exceptions are re-raised."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"

        mock_oc.invoke.side_effect = Exception("Some other error")

        with pytest.raises(Exception, match="Some other error"):
            executor.execute_cmd(SafeCmdString("echo test"))

    @patch('in_cluster_checks.core.executor.oc')
    def test_execute_cmd_success_with_output_stripping(self, mock_oc):
        """Test execute_cmd returns output that can be stripped."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"

        mock_result = Mock()
        mock_result.status.return_value = 0
        mock_result.out.return_value = "  output with spaces  \n"
        mock_result.err.return_value = ""
        mock_oc.invoke.return_value = mock_result

        rc, out, err = executor.execute_cmd(SafeCmdString("echo test"))

        assert rc == 0
        assert out.strip() == "output with spaces"

    @patch('in_cluster_checks.core.executor.oc')
    def test_execute_cmd_failure_returns_nonzero(self, mock_oc):
        """Test execute_cmd returns non-zero exit code on failure."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"

        mock_result = Mock()
        mock_result.status.return_value = 1
        mock_result.out.return_value = ""
        mock_result.err.return_value = "error message"
        mock_oc.invoke.return_value = mock_result

        rc, out, err = executor.execute_cmd(SafeCmdString("failing command"))

        assert rc == 1
        assert err == "error message"

    @patch('in_cluster_checks.core.executor.oc')
    def test_execute_cmd_timeout_exit_code(self, mock_oc):
        """Test execute_cmd returns timeout exit code 124."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"

        mock_result = Mock()
        mock_result.status.return_value = 124  # Timeout exit code
        mock_result.out.return_value = ""
        mock_result.err.return_value = ""
        mock_oc.invoke.return_value = mock_result

        rc, out, err = executor.execute_cmd(SafeCmdString("slow command"))

        assert rc == 124
        assert out == ""
        assert err == ""

    @patch('in_cluster_checks.core.executor.oc')
    def test_reconnect(self, mock_oc):
        """Test reconnect method."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "old-pod"

        # Mock pod deletion and connect
        with patch.object(executor, '_delete_pod') as mock_delete, \
             patch.object(executor, 'connect') as mock_connect:
            executor.reconnect()

            mock_delete.assert_called_once()
            mock_connect.assert_called_once()
            assert executor.is_connected is False
            assert executor._pod_id is None

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.atexit')
    def test_reconnect_does_not_block_later_connects(self, mock_atexit, mock_oc):
        """Reconnect deletes the old pod without close_connection(), so the executor can still connect."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "old-pod"
        old_pod = Mock()
        old_pod.name.return_value = "old-pod"
        mock_oc.get_pods_by_node.return_value = [old_pod]

        with patch.object(executor, '_generate_debug_pod', side_effect=lambda: setattr(executor, '_pod_id', 'new-pod')):
            executor.reconnect()

        mock_oc.delete.assert_called_once_with(old_pod, cmd_args=['--grace-period=0', '--force'])
        assert executor._closed is False
        assert executor.is_connected is True
        assert executor._pod_id == "new-pod"

    @patch('in_cluster_checks.core.executor.oc')
    @patch('in_cluster_checks.core.executor.atexit')
    def test_reconnect_keeps_old_pod_that_could_not_be_deleted(self, mock_atexit, mock_oc):
        """A failed delete of the old pod during reconnect(): close_connection() deletes both pods."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "old-pod"
        mock_oc.get_pods_by_node.side_effect = Exception("API server unavailable")

        with patch.object(executor, '_generate_debug_pod', side_effect=lambda: setattr(executor, '_pod_id', 'new-pod')):
            executor.reconnect()

        assert executor.is_connected is True
        assert executor._pod_id == "new-pod"
        assert executor._undeleted_pod_ids == ["old-pod"]

        pods = {name: Mock(**{"name.return_value": name}) for name in ("old-pod", "new-pod")}
        mock_oc.get_pods_by_node.side_effect = None
        mock_oc.get_pods_by_node.return_value = list(pods.values())

        assert executor.close_connection() is True

        deleted = [c.args[0] for c in mock_oc.delete.call_args_list]
        assert deleted == [pods["new-pod"], pods["old-pod"]]
        assert executor._undeleted_pod_ids == []
        assert executor._pod_id is None

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_keeps_old_pod_that_still_cannot_be_deleted(self, mock_oc):
        """An old pod that close_connection() cannot delete either: kept, and False is returned."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor._undeleted_pod_ids = ["old-pod"]
        mock_oc.get_pods_by_node.side_effect = Exception("API server unavailable")

        assert executor.close_connection() is False
        assert executor._undeleted_pod_ids == ["old-pod"]

        mock_oc.get_pods_by_node.side_effect = None
        mock_oc.get_pods_by_node.return_value = []

        assert executor.close_connection() is True
        assert executor._undeleted_pod_ids == []

    def test_close_connection_keeps_pod_name_appended_during_cleanup(self):
        """A pod name reconnect() appends while close_connection() deletes old pods is not overwritten."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor._undeleted_pod_ids = ["old-pod"]

        def delete(pod_id):
            if pod_id == "old-pod":
                executor._undeleted_pod_ids.append("late-pod")  # reconnect() failed to delete its old pod
                return True
            return False  # late-pod cannot be deleted either

        with patch.object(executor, '_delete_pod_by_name', side_effect=delete):
            assert executor.close_connection() is False

        assert executor._undeleted_pod_ids == ["late-pod"]

    def test_overlapping_close_connections_delete_each_old_pod_once(self):
        """Two close_connection() calls at once (atexit handler and cleanup worker): no pod deleted twice."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        pod_ids = [f"old-pod-{i}" for i in range(20)]
        executor._undeleted_pod_ids = list(pod_ids)
        deleted = []
        deleted_lock = threading.Lock()

        def delete(pod_id):
            time.sleep(0.01)  # let the other call run in between
            with deleted_lock:
                deleted.append(pod_id)
            return True

        with patch.object(executor, '_delete_pod_by_name', side_effect=delete):
            results = []
            threads = [threading.Thread(target=lambda: results.append(executor.close_connection())) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(5)

        assert results == [True, True]
        assert sorted(deleted) == sorted(pod_ids)
        assert executor._undeleted_pod_ids == []

    @patch('in_cluster_checks.core.executor.oc')
    def test_no_new_pod_after_close_connection(self, mock_oc):
        """After the cleanup, a command from a worker still running raises instead of creating a new pod."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"
        mock_pod = Mock()
        mock_pod.name.return_value = "test-pod"
        mock_oc.get_pods_by_node.return_value = [mock_pod]

        assert executor.close_connection() is True

        with pytest.raises(HostNotReachable, match="Disconnected"):
            executor.execute_cmd(SafeCmdString("echo test"))
        with pytest.raises(HostNotReachable, match="Disconnected"):
            executor.reconnect()
        mock_oc.create.assert_not_called()

    @patch('in_cluster_checks.core.executor.oc')
    def test_pod_not_found_after_close_connection_does_not_reconnect(self, mock_oc):
        """A command that finds its pod deleted by the cleanup does not recreate it."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"

        def close_while_running(*args, **kwargs):
            executor._closed = True  # close_connection() ran while the command was running
            raise Exception("Error from server (NotFound): pods not found")

        mock_oc.invoke.side_effect = close_while_running

        with pytest.raises(HostNotReachable, match="Disconnected"):
            executor.execute_cmd(SafeCmdString("echo test"))
        mock_oc.create.assert_not_called()

    def test_close_connection_during_connect_deletes_the_new_pod(self):
        """close_connection() that runs while connect() creates the pod: the new pod is deleted."""
        executor = NodeExecutor("test-node", "192.168.1.10")

        def create_pod_while_closing():
            executor._pod_id = "new-pod"
            executor._closed = True  # close_connection() ran before the pod name was set

        with patch.object(executor, '_generate_debug_pod', side_effect=create_pod_while_closing), \
             patch.object(executor, '_delete_pod') as mock_delete:
            with pytest.raises(HostNotReachable, match="Disconnected"):
                executor.connect()

        mock_delete.assert_called_once()
        assert executor.is_connected is False

    @patch('in_cluster_checks.core.executor.atexit')
    def test_close_connection_during_connect_retries_failed_delete_at_exit(self, mock_atexit):
        """A new pod that cannot be deleted after close_connection(): kept for another attempt at exit."""
        executor = NodeExecutor("test-node", "192.168.1.10")

        def create_pod_while_closing():
            executor._pod_id = "new-pod"
            executor._closed = True

        with patch.object(executor, '_generate_debug_pod', side_effect=create_pod_while_closing), \
             patch.object(executor, '_delete_pod', return_value=False):
            with pytest.raises(HostNotReachable, match="Disconnected"):
                executor.connect()

        mock_atexit.register.assert_called_once_with(executor.close_connection)
        assert executor._pod_id == "new-pod"
        assert executor._closed is True
        assert executor.is_connected is False

    def test_close_connection_deletes_pod_during_connect_is_not_logged_as_failure(self, caplog):
        """close_connection() that deletes the new pod before connect() checks it: no 'Failed to create' error."""
        executor = NodeExecutor("test-node", "192.168.1.10")

        def pod_deleted_by_cleanup():
            executor._closed = True  # close_connection() ran and deleted the pod just created
            executor._pod_id = None

        with patch.object(executor, '_generate_debug_pod', side_effect=pod_deleted_by_cleanup), \
             caplog.at_level(logging.INFO):
            with pytest.raises(HostNotReachable, match="Disconnected"):
                executor.connect()

        assert "Failed to create debug pod" not in caplog.text
        assert "not kept: the cleanup ran while it was being created" in caplog.text
        assert executor._connect_failed is False
        assert executor.is_connected is False

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_after_pod_read_leaves_executor_disconnected(self, mock_oc):
        """close_connection() that clears the pod after connect() read it: connect() does not stay connected."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        mock_oc.get_pods_by_node.return_value = []

        class PodIdClearedAfterRead:
            """Returns the new pod name once, then runs close_connection() as the cleanup thread would."""

            def __get__(self, obj, objtype=None):
                value = obj.__dict__.get("_pod_id")
                if value == "new-pod" and not obj._closed:
                    obj.close_connection()
                return value

            def __set__(self, obj, value):
                obj.__dict__["_pod_id"] = value

        def create_pod():
            executor._pod_id = "new-pod"

        with patch.object(NodeExecutor, '_pod_id', PodIdClearedAfterRead(), create=True), \
             patch.object(executor, '_generate_debug_pod', side_effect=create_pod):
            with pytest.raises(HostNotReachable, match="Disconnected"):
                executor.connect()

        assert executor.is_connected is False

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_success(self, mock_oc):
        """Test successful connection close."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"
        executor.is_local = False

        # Mock pod deletion
        mock_pod = Mock()
        mock_pod.name.return_value = "test-pod"
        mock_oc.get_pods_by_node.return_value = [mock_pod]

        assert executor.close_connection() is True

        assert executor.is_connected is False
        assert executor._pod_id is None
        mock_oc.delete.assert_called_once_with(mock_pod, cmd_args=['--grace-period=0', '--force'])

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_pod_already_deleted(self, mock_oc, caplog):
        """Test that a debug pod that no longer exists is treated as deleted, not as a failure."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"
        executor.is_local = False

        other_pod = Mock()
        other_pod.name.return_value = "other-pod"
        mock_oc.get_pods_by_node.return_value = [other_pod]

        with caplog.at_level(logging.INFO):
            assert executor.close_connection() is True

        mock_oc.delete.assert_not_called()
        assert "Debug pod test-pod for node test-node was already deleted" in caplog.text
        assert "Failed to delete debug pod" not in caplog.text
        assert executor.is_connected is False
        assert executor._pod_id is None

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_pod_deleted_after_listing(self, mock_oc, caplog):
        """A pod deleted by another cleanup between the listing and the delete: treated as already deleted."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor._pod_id = "test-pod"
        mock_pod = Mock()
        mock_pod.name.return_value = "test-pod"
        mock_oc.get_pods_by_node.return_value = [mock_pod]
        mock_oc.delete.side_effect = Exception('Error from server (NotFound): pods "test-pod" not found')

        with caplog.at_level(logging.INFO):
            assert executor.close_connection() is True

        assert "Debug pod test-pod for node test-node was already deleted" in caplog.text
        assert "Failed to delete debug pod" not in caplog.text
        assert executor._pod_id is None

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_not_found_from_listing_is_a_failure(self, mock_oc):
        """NotFound while listing pods (e.g. the namespace is gone) is not proof the pod was deleted."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor._pod_id = "test-pod"
        mock_oc.get_pods_by_node.side_effect = Exception('Error from server (NotFound): namespaces "x" not found')

        assert executor.close_connection() is False
        assert executor._pod_id == "test-pod"

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_failure(self, mock_oc):
        """Test connection close handles deletion failure gracefully."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"
        executor.is_local = False

        mock_oc.get_pods_by_node.side_effect = Exception("Delete failed")

        # Should not raise exception
        assert executor.close_connection() is False

        assert executor.is_connected is False
        assert executor._pod_id == "test-pod"

        # The pod name is kept, so a later close_connection() deletes the pod
        mock_pod = Mock()
        mock_pod.name.return_value = "test-pod"
        mock_oc.get_pods_by_node.side_effect = None
        mock_oc.get_pods_by_node.return_value = [mock_pod]
        assert executor.close_connection() is True
        mock_oc.delete.assert_called_once_with(mock_pod, cmd_args=['--grace-period=0', '--force'])
        assert executor._pod_id is None

    @patch('in_cluster_checks.core.executor.oc')
    def test_close_connection_local(self, mock_oc):
        """Test close_connection skips for local executor."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_local = True
        executor._pod_id = "test-pod"

        assert executor.close_connection() is True

        # Should not try to delete pod
        mock_oc.get_pods_by_node.assert_not_called()

    @patch('in_cluster_checks.core.executor.oc')
    def test_get_host_name(self, mock_oc):
        """Test get_host_name returns node name."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        assert executor.get_host_name() == "test-node"

    @patch('in_cluster_checks.core.executor.oc')
    def test_get_host_ip(self, mock_oc):
        """Test get_host_ip returns node IP."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        assert executor.get_host_ip() == "192.168.1.10"

    @patch('in_cluster_checks.core.executor.oc')
    def test_add_role(self, mock_oc):
        """Test adding a role to an executor."""
        executor = NodeExecutor("test-node", "192.168.1.10", roles=[Objectives.MASTERS, Objectives.ALL_NODES])

        # Add ONE_MASTER role
        executor.add_role(Objectives.ONE_MASTER)

        assert Objectives.ONE_MASTER in executor.roles
        assert len(executor.roles) == 3
        assert executor.roles == [Objectives.MASTERS, Objectives.ALL_NODES, Objectives.ONE_MASTER]

    @patch('in_cluster_checks.core.executor.oc')
    def test_add_role_no_duplicates(self, mock_oc):
        """Test that adding same role twice doesn't create duplicates."""
        executor = NodeExecutor("test-node", "192.168.1.10", roles=[Objectives.MASTERS, Objectives.ALL_NODES])

        # Add ONE_MASTER role twice
        executor.add_role(Objectives.ONE_MASTER)
        executor.add_role(Objectives.ONE_MASTER)

        assert executor.roles.count(Objectives.ONE_MASTER) == 1
        assert len(executor.roles) == 3

    @patch('in_cluster_checks.core.executor.oc')
    def test_thread_lock_prevents_parallel_execution(self, mock_oc):
        """Test that thread lock prevents parallel command execution on same host."""
        executor = NodeExecutor("test-node", "192.168.1.10")
        executor.is_connected = True
        executor._pod_id = "test-pod"

        execution_order = []

        def slow_command(*args, **kwargs):
            mock_result = Mock()
            execution_order.append("start")
            time.sleep(0.1)
            execution_order.append("end")
            mock_result.status.return_value = 0
            mock_result.out.return_value = "output"
            mock_result.err.return_value = ""
            return mock_result

        mock_oc.invoke.side_effect = slow_command

        def run_command():
            executor.execute_cmd(SafeCmdString("echo test"))

        thread1 = threading.Thread(target=run_command)
        thread2 = threading.Thread(target=run_command)

        thread1.start()
        thread2.start()
        thread1.join()
        thread2.join()

        assert execution_order == ["start", "end", "start", "end"]


class TestOrchestratorExecutor:
    """Test OrchestratorExecutor functionality."""

    def test_orchestrator_executor_attributes(self):
        """Test OrchestratorExecutor has correct attributes."""
        executor = OrchestratorExecutor()

        assert executor.host_name == "in-cluster-orchestrator"
        assert executor.node_name == "in-cluster-orchestrator"
        assert executor.ip == "127.0.0.1"
        assert Objectives.ORCHESTRATOR in executor.roles
        assert executor.node_labels == ""
        assert executor.is_local is True
        assert executor.is_connected is True

    def test_orchestrator_executor_connect_noop(self):
        """Test that connect() is a no-op for orchestrator."""
        executor = OrchestratorExecutor()
        # Should not raise exception
        executor.connect()
        assert executor.is_connected is True

    def test_orchestrator_executor_execute_cmd_raises(self):
        """Test that execute_cmd raises NotImplementedError."""
        executor = OrchestratorExecutor()

        with pytest.raises(NotImplementedError) as exc_info:
            executor.execute_cmd(SafeCmdString("pwd"))

        assert "run_oc_command" in str(exc_info.value)
        assert "run_rsh_cmd" in str(exc_info.value)

    def test_orchestrator_executor_close_connection_noop(self):
        """Test that close_connection() is a no-op for orchestrator."""
        executor = OrchestratorExecutor()
        # Should not raise exception
        assert executor.close_connection() is True
        assert executor.is_connected is True
