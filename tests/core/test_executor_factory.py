"""Tests for NodeExecutorFactory."""

import json
import threading

import pytest
from unittest.mock import Mock, patch, MagicMock

from in_cluster_checks import global_config
from in_cluster_checks.core.executor import NodeExecutor
from in_cluster_checks.core.executor_factory import NodeExecutorFactory
from in_cluster_checks.utils.enums import Objectives


class TestNodeExecutorFactory:
    """Test NodeExecutorFactory."""

    def test_init_without_openshift_client(self):
        """Test initialization when openshift_client is not available."""
        # Mock oc as None in the module
        with patch("in_cluster_checks.core.executor_factory.oc", None):
            with pytest.raises(ImportError, match="openshift_client library is required"):
                NodeExecutorFactory()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_get_roles_from_labels_master(self, mock_oc):
        """Test role extraction for master node."""
        factory = NodeExecutorFactory()

        node_dict = {
            "metadata": {
                "labels": {
                    "node-role.kubernetes.io/master": "",
                    "node-role.kubernetes.io/control-plane": "",
                }
            }
        }

        roles = factory._get_roles_from_labels(node_dict)
        assert Objectives.MASTERS in roles

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_get_roles_from_labels_worker(self, mock_oc):
        """Test role extraction for worker node."""
        factory = NodeExecutorFactory()

        node_dict = {
            "metadata": {
                "labels": {
                    "node-role.kubernetes.io/worker": "",
                }
            }
        }

        roles = factory._get_roles_from_labels(node_dict)
        assert Objectives.WORKERS in roles

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_get_roles_from_labels_multiple(self, mock_oc):
        """Test role extraction for node with multiple roles."""
        factory = NodeExecutorFactory()

        node_dict = {
            "metadata": {
                "labels": {
                    "node-role.kubernetes.io/worker": "",
                    "node-role.kubernetes.io/infra": "",
                }
            }
        }

        roles = factory._get_roles_from_labels(node_dict)
        assert Objectives.WORKERS in roles
        assert Objectives.INFRA in roles

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_get_roles_from_labels_fallback_to_all_nodes(self, mock_oc):
        """Test role extraction falls back to ALL_NODES when no known roles."""
        factory = NodeExecutorFactory()

        node_dict = {"metadata": {"labels": {}}}

        roles = factory._get_roles_from_labels(node_dict)
        assert Objectives.ALL_NODES in roles

    @patch("in_cluster_checks.core.executor_factory.NodeExecutor")
    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_build_host_executors(self, mock_oc, mock_executor_class):
        """Test building host executors from cluster nodes."""
        factory = NodeExecutorFactory()

        # Mock node objects
        mock_node1 = Mock()
        mock_node1.as_dict.return_value = {
            "metadata": {
                "name": "master-0",
                "labels": {"node-role.kubernetes.io/master": ""},
            },
            "status": {
                "addresses": [
                    {"type": "InternalIP", "address": "192.168.1.10"},
                ]
            },
        }

        mock_node2 = Mock()
        mock_node2.as_dict.return_value = {
            "metadata": {
                "name": "worker-0",
                "labels": {"node-role.kubernetes.io/worker": ""},
            },
            "status": {
                "addresses": [
                    {"type": "InternalIP", "address": "192.168.1.20"},
                ]
            },
        }

        mock_selector = Mock()
        mock_selector.objects.return_value = [mock_node1, mock_node2]
        mock_oc.selector.return_value = mock_selector

        # Mock NodeExecutor instances with roles attribute
        mock_executor1 = Mock()
        mock_executor1.roles = [Objectives.MASTERS, Objectives.ALL_NODES]
        mock_executor2 = Mock()
        mock_executor2.roles = [Objectives.WORKERS, Objectives.ALL_NODES]
        mock_executor_class.side_effect = [mock_executor1, mock_executor2]

        executors = factory.build_host_executors()

        # Verify NodeExecutor was created for each node
        assert len(executors) == 2
        assert "master-0" in executors
        assert "worker-0" in executors

        # Verify NodeExecutor was called with correct arguments
        assert mock_executor_class.call_count == 2
        # First call should be for master-0
        first_call_args = mock_executor_class.call_args_list[0]
        assert first_call_args[0][0] == "master-0"
        assert first_call_args[0][1] == "192.168.1.10"
        assert Objectives.MASTERS in first_call_args[1]["roles"]

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_connect_all(self, mock_oc):
        """Test connecting to all executors."""
        factory = NodeExecutorFactory()

        mock_executor1 = Mock()
        mock_executor2 = Mock()
        factory._host_executors_dict = {"node1": mock_executor1, "node2": mock_executor2}

        factory.connect_all()

        mock_executor1.connect.assert_called_once()
        mock_executor2.connect.assert_called_once()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_disconnect_all(self, mock_oc):
        """Test disconnecting from all executors."""
        factory = NodeExecutorFactory()

        mock_executor1 = Mock()
        mock_executor2 = Mock()
        factory._host_executors_dict = {"node1": mock_executor1, "node2": mock_executor2}

        factory.disconnect_all()

        mock_executor1.close_connection.assert_called_once()
        mock_executor2.close_connection.assert_called_once()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_disconnect_all_continues_on_error(self, mock_oc):
        """Test that disconnect_all continues even if one executor fails."""
        factory = NodeExecutorFactory()

        mock_executor1 = Mock()
        mock_executor1.close_connection.side_effect = Exception("Connection error")
        mock_executor2 = Mock()
        factory._host_executors_dict = {"node1": mock_executor1, "node2": mock_executor2}

        # Should not raise, should continue to disconnect executor2
        factory.disconnect_all()

        mock_executor1.close_connection.assert_called_once()
        mock_executor2.close_connection.assert_called_once()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_add_single_roles_adds_one_master(self, mock_oc):
        """Test that ONE_MASTER role is added to one master executor."""
        factory = NodeExecutorFactory()

        # Create mock executors
        master1 = Mock()
        master1.roles = [Objectives.MASTERS, Objectives.ALL_NODES]
        master2 = Mock()
        master2.roles = [Objectives.MASTERS, Objectives.ALL_NODES]
        worker1 = Mock()
        worker1.roles = [Objectives.WORKERS, Objectives.ALL_NODES]

        factory._host_executors_dict = {
            "master-1": master1,
            "master-2": master2,
            "worker-1": worker1,
        }

        # Call _add_single_roles
        factory._add_single_roles()

        # Verify exactly ONE executor has ONE_MASTER
        master1.add_role.assert_called_once_with(Objectives.ONE_MASTER)
        master2.add_role.assert_not_called()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_add_single_roles_adds_one_worker(self, mock_oc):
        """Test that ONE_WORKER role is added to one worker executor."""
        factory = NodeExecutorFactory()

        # Create mock executors
        master1 = Mock()
        master1.roles = [Objectives.MASTERS, Objectives.ALL_NODES]
        worker1 = Mock()
        worker1.roles = [Objectives.WORKERS, Objectives.ALL_NODES]
        worker2 = Mock()
        worker2.roles = [Objectives.WORKERS, Objectives.ALL_NODES]

        factory._host_executors_dict = {
            "master-1": master1,
            "worker-1": worker1,
            "worker-2": worker2,
        }

        # Call _add_single_roles
        factory._add_single_roles()

        # Verify exactly ONE worker has ONE_WORKER
        worker1.add_role.assert_called_once_with(Objectives.ONE_WORKER)
        worker2.add_role.assert_not_called()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_add_single_roles_selects_first_alphabetically(self, mock_oc):
        """Test that first executor (alphabetically) is selected for ONE_* role."""
        factory = NodeExecutorFactory()

        # Create mock executors with specific names
        master_a = Mock()
        master_a.roles = [Objectives.MASTERS, Objectives.ALL_NODES]
        master_z = Mock()
        master_z.roles = [Objectives.MASTERS, Objectives.ALL_NODES]

        factory._host_executors_dict = {
            "master-z": master_z,  # Added first but not alphabetically first
            "master-a": master_a,  # Added second but alphabetically first
        }

        # Call _add_single_roles
        factory._add_single_roles()

        # Verify master-a gets ONE_MASTER (alphabetically first)
        master_a.add_role.assert_called_once_with(Objectives.ONE_MASTER)
        master_z.add_role.assert_not_called()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_add_single_roles_no_matching_role(self, mock_oc):
        """Test that no ONE_* role is added when no matching nodes exist."""
        factory = NodeExecutorFactory()

        # Create mock executors - only workers, no masters
        worker1 = Mock()
        worker1.roles = [Objectives.WORKERS, Objectives.ALL_NODES]

        factory._host_executors_dict = {
            "worker-1": worker1,
        }

        # Call _add_single_roles (should not raise, should log warning)
        factory._add_single_roles()

        # ONE_WORKER should be added
        worker1.add_role.assert_called_once_with(Objectives.ONE_WORKER)

        # But since there are no masters, the loop for MASTERS->ONE_MASTER should just skip

    @patch("in_cluster_checks.core.executor_factory.NodeExecutor")
    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_factory_uses_global_namespace(self, mock_oc, mock_executor_class):
        """Test that factory passes global_config.namespace to executors."""
        # Set custom namespace in global config
        global_config.namespace = "custom-namespace"

        factory = NodeExecutorFactory()

        # Call _add_host_executor
        factory._add_host_executor(
            node_name="test-node",
            node_ip="192.168.1.10",
            roles=[Objectives.WORKERS, Objectives.ALL_NODES],
            node_labels="worker"
        )

        # Verify NodeExecutor was created with the namespace from global_config
        mock_executor_class.assert_called_once_with(
            "test-node",
            "192.168.1.10",
            roles=[Objectives.WORKERS, Objectives.ALL_NODES],
            node_labels="worker",
            namespace="custom-namespace"
        )

        # Reset global config
        global_config.namespace = "test-default"

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_ensure_namespace_skips_when_user_provided(self, mock_oc):
        """Test that ensure_namespace skips creation when namespace is user-provided."""
        global_config.namespace = "my-custom-ns"
        global_config.namespace_user_provided = True
        factory = NodeExecutorFactory()

        factory.ensure_namespace()

        mock_oc.invoke.assert_not_called()
        assert factory._namespace_created is False

        global_config.namespace_user_provided = False

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_ensure_namespace_raises_if_already_exists(self, mock_oc):
        """Test that ensure_namespace raises RuntimeError if namespace already exists."""
        global_config.namespace = "incluster-checks-abc123"
        global_config.namespace_user_provided = False
        factory = NodeExecutorFactory()

        mock_result = Mock()
        mock_result.status.return_value = 0
        mock_oc.invoke.return_value = mock_result
        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)

        with pytest.raises(RuntimeError, match="already exists"):
            factory.ensure_namespace()

        assert factory._namespace_created is False

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_ensure_namespace_creates_successfully(self, mock_oc):
        """Test that ensure_namespace creates namespace with correct labels."""
        global_config.namespace = "incluster-checks-abc123"
        global_config.namespace_user_provided = False
        factory = NodeExecutorFactory()

        mock_result = Mock()
        mock_result.status.return_value = 1
        mock_oc.invoke.return_value = mock_result
        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)

        factory.ensure_namespace()

        assert factory._namespace_created is True
        mock_oc.create.assert_called_once()
        labels = json.loads(mock_oc.create.call_args.args[0])["metadata"]["labels"]
        assert labels == {
            "pod-security.kubernetes.io/enforce": "privileged",
            "pod-security.kubernetes.io/audit": "privileged",
            "pod-security.kubernetes.io/warn": "privileged",
            "created-by": "in-cluster-checks",
        }

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_delete_namespace_skips_when_not_created(self, mock_oc):
        """Test that delete_namespace is a no-op when namespace was not created."""
        factory = NodeExecutorFactory()
        factory._namespace_created = False

        factory.delete_namespace()

        mock_oc.invoke.assert_not_called()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_delete_namespace_deletes_when_created(self, mock_oc):
        """Test that delete_namespace deletes the namespace when it was created."""
        global_config.namespace = "incluster-checks-abc123"
        factory = NodeExecutorFactory()
        factory._namespace_created = True

        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)

        factory.delete_namespace()

        mock_oc.invoke.assert_called_once_with(
            "delete", ["namespace", "incluster-checks-abc123", "--wait=false"]
        )
        assert factory._namespace_created is False

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_delete_namespace_handles_failure_gracefully(self, mock_oc):
        """Test that delete_namespace warns on failure and resets flag."""
        global_config.namespace = "incluster-checks-abc123"
        factory = NodeExecutorFactory()
        factory._namespace_created = True

        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.invoke.side_effect = Exception("delete failed")

        factory.delete_namespace()

        assert factory._namespace_created is False

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_validate_namespace_permissions_success(self, mock_oc):
        """Test namespace permission validation when user has permissions."""
        global_config.namespace = "test-namespace"
        factory = NodeExecutorFactory()

        # Mock successful permission check
        mock_result = Mock()
        mock_result.out.return_value = "yes"
        mock_oc.invoke.return_value = mock_result

        # Should not raise
        result = factory.validate_namespace_permissions()
        assert result is True

        # Verify oc auth can-i was called correctly
        mock_oc.invoke.assert_called_once_with("auth", ["can-i", "create", "pods", "--namespace=test-namespace"])

        # Reset global config
        global_config.namespace = "test-default"

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_validate_namespace_permissions_denied(self, mock_oc):
        """Test namespace permission validation when user lacks permissions."""
        global_config.namespace = "restricted-namespace"
        factory = NodeExecutorFactory()

        # Mock permission denied
        mock_result = Mock()
        mock_result.out.return_value = "no"
        mock_oc.invoke.return_value = mock_result

        # Should raise RuntimeError with clear message
        with pytest.raises(RuntimeError, match="Insufficient permissions to create pods"):
            factory.validate_namespace_permissions()

        # Reset global config
        global_config.namespace = "test-default"

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_validate_namespace_permissions_error(self, mock_oc):
        """Test namespace permission validation when check fails."""
        global_config.namespace = "nonexistent-namespace"
        factory = NodeExecutorFactory()

        # Mock command failure (e.g., namespace not found, connection issue)
        mock_oc.invoke.side_effect = Exception("namespace not found")

        # Should raise the original exception
        with pytest.raises(Exception, match="namespace not found"):
            factory.validate_namespace_permissions()

        # Reset global config
        global_config.namespace = "test-default"

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_disconnect_all_when_threads_cannot_start(self, mock_oc, monkeypatch):
        """Test that disconnect_all still disconnects every node when no new thread can be started."""

        def never_start(thread):
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(threading.Thread, "start", never_start)
        factory = NodeExecutorFactory()
        mock_executor1 = Mock()
        mock_executor2 = Mock()
        factory._host_executors_dict = {"node1": mock_executor1, "node2": mock_executor2}

        factory.disconnect_all()

        mock_executor1.close_connection.assert_called_once()
        mock_executor2.close_connection.assert_called_once()

    def test_connect_interrupt_wait_covers_one_node_connect(self):
        """The interrupt wait must outlast one node connect, so it follows the connect timeout."""
        connect_time = NodeExecutor.CONNECT_TIMEOUT_SECONDS + NodeExecutor.POD_START_WAIT_SECONDS
        assert NodeExecutorFactory.CONNECT_INTERRUPT_WAIT_SECONDS > connect_time

    @patch("in_cluster_checks.core.executor_factory.oc")
    @patch("in_cluster_checks.core.executor_factory.ParallelRunner.run_bounded")
    def test_connect_all_waits_for_started_connects_on_interrupt(self, mock_run_bounded, mock_oc):
        """Test connect_all waits for started connects on interrupt and has no fallback; disconnect the opposite."""
        factory = NodeExecutorFactory()
        factory._host_executors_dict = {"node1": Mock()}

        factory.connect_all()
        assert mock_run_bounded.call_args.kwargs["interrupt_wait_timeout"] == factory.CONNECT_INTERRUPT_WAIT_SECONDS
        assert mock_run_bounded.call_args.kwargs["fallback_in_current_thread"] is False

        factory.disconnect_all()
        assert mock_run_bounded.call_args.kwargs["interrupt_wait_timeout"] is None
        assert mock_run_bounded.call_args.kwargs["fallback_in_current_thread"] is True

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_connect_all_raises_when_no_thread_can_start(self, mock_oc, monkeypatch):
        """Test that connect_all raises instead of connecting nodes one by one when no thread can start."""

        def never_start(thread):
            raise RuntimeError("can't start new thread")

        monkeypatch.setattr(threading.Thread, "start", never_start)
        factory = NodeExecutorFactory()
        mock_executor = Mock()
        factory._host_executors_dict = {"node1": mock_executor}

        with pytest.raises(RuntimeError, match="^can't start new thread$"):
            factory.connect_all()

        mock_executor.connect.assert_not_called()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_connect_and_disconnect_with_no_nodes(self, mock_oc):
        """Test that connect_all and disconnect_all do nothing (and don't raise) when there are no nodes."""
        factory = NodeExecutorFactory()
        factory._host_executors_dict = {}

        factory.connect_all()
        factory.disconnect_all()

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_connect_all_logs_success_and_failure_counts(self, mock_oc, caplog):
        """Test that a node whose connect raises is counted as failed and the others as successful."""
        factory = NodeExecutorFactory()
        failing = Mock()
        failing.connect.side_effect = RuntimeError("cannot create pod")
        factory._host_executors_dict = {"node1": Mock(), "node2": failing, "node3": Mock()}

        with caplog.at_level("INFO", logger="in_cluster_checks.core.executor_factory"):
            factory.connect_all()

        assert "Connection: 3 nodes in parallel..." in caplog.text
        assert "Connection complete: 2 successful, 1 failed" in caplog.text
        assert "Failed to connect to node2: cannot create pod" in caplog.text
        assert "Not connected yet: node2. Each rule that runs on these nodes tries to connect again" in caplog.text

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_connect_all_without_failures_does_not_log_retry_note(self, mock_oc, caplog):
        factory = NodeExecutorFactory()
        factory._host_executors_dict = {"node1": Mock(), "node2": Mock()}

        with caplog.at_level("INFO", logger="in_cluster_checks.core.executor_factory"):
            factory.connect_all()

        assert "Connection complete: 2 successful, 0 failed" in caplog.text
        assert "Not connected yet" not in caplog.text

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_disconnect_all_logs_success_and_failure_counts(self, mock_oc, caplog):
        """Test that a node whose disconnect raises is counted as failed and the others as successful."""
        factory = NodeExecutorFactory()
        failing = Mock()
        failing.close_connection.side_effect = RuntimeError("delete failed")
        factory._host_executors_dict = {"node1": Mock(), "node2": failing}

        with caplog.at_level("INFO", logger="in_cluster_checks.core.executor_factory"):
            factory.disconnect_all()

        assert "Disconnect complete: 1 successful, 1 failed" in caplog.text
        assert "Failed to disconnect from node2: delete failed" in caplog.text

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_disconnect_all_counts_pod_that_could_not_be_deleted_as_failed(self, mock_oc, caplog):
        """Test that close_connection() returning False (the error is logged there) is counted as failed."""
        factory = NodeExecutorFactory()
        failing = Mock()
        failing.close_connection.return_value = False
        succeeding = Mock()
        succeeding.close_connection.return_value = True
        factory._host_executors_dict = {"node1": succeeding, "node2": failing}

        with caplog.at_level("DEBUG", logger="in_cluster_checks.core.executor_factory"):
            factory.disconnect_all()

        assert "Disconnect complete: 1 successful, 1 failed" in caplog.text
        assert "Disconnected from node1" in caplog.text
        assert "Disconnected from node2" not in caplog.text

    @patch("in_cluster_checks.core.executor_factory.oc")
    def test_action_that_raises_is_counted_as_failed(self, mock_oc, caplog, monkeypatch):
        """Test that an action that raises (instead of returning False) is reported and counted as failed."""
        reported = []
        monkeypatch.setattr(threading, "excepthook", reported.append)
        factory = NodeExecutorFactory()
        factory._host_executors_dict = {"node1": Mock(), "node2": Mock()}

        def action(node_name, executor):
            if node_name == "node2":
                raise ValueError("unexpected")
            return True

        with caplog.at_level("INFO", logger="in_cluster_checks.core.executor_factory"):
            factory._run_on_all_nodes(action, "Test")

        assert "Test complete: 1 successful, 1 failed" in caplog.text
        assert [r.exc_type for r in reported] == [ValueError]
