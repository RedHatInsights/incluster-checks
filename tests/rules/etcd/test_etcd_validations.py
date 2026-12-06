"""Tests for etcd validations."""

from unittest.mock import Mock, patch

import pytest

from in_cluster_checks.rules.etcd.etcd_validations import (
    EtcdAlarmCheck,
    EtcdBackendCommitPerformanceCheck,
    EtcdBasicCheck,
    EtcdEndpointHealthCheck,
    EtcdLeaderCheck,
    EtcdMemberCountCheck,
    EtcdWalFsyncPerformanceCheck,
    EtcdWriteReadCycleCheck,
)
from tests.pytest_tools.test_operator_base import CmdOutput
from tests.pytest_tools.test_rule_base import (
    RuleScenarioParams,
    RuleTestBase,
)


# EtcdBasicCheck Tests


class TestEtcdBasicCheck(RuleTestBase):
    tested_type = EtcdBasicCheck

    @staticmethod
    def _create_worker_executor():
        """Create mock executor with worker label (no control plane)."""
        executor = Mock()
        executor.node_name = "worker-0"
        executor.node_labels = "worker"
        return executor

    @staticmethod
    def _create_control_plane_executor():
        """Create mock executor with control plane label."""
        executor = Mock()
        executor.node_name = "master-0"
        executor.node_labels = "control-plane"
        return executor

    scenario_passed = [
        RuleScenarioParams(
            "etcd version command succeeds",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl version"): CmdOutput(
                    "etcdctl version: 3.5.6\nAPI version: 3.5"
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "etcd not reachable",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl version"): CmdOutput(
                    "", return_code=1, err="Error: connection refused"
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            failed_msg="Could not connect to etcd. Command failed with rc=1\nError: Error: connection refused",
        ),
    ]

    scenario_prerequisite_not_fulfilled = [
        RuleScenarioParams(
            "HyperShift cluster - no control plane nodes",
            tested_object_mock_dict={},
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_prerequisite_not_fulfilled)
    def test_prerequisite_not_fulfilled(self, scenario_params, tested_object):
        tested_object._node_executors = {"worker-0": self._create_worker_executor()}
        RuleTestBase.test_prerequisite_not_fulfilled(self, scenario_params, tested_object)


# EtcdAlarmCheck Tests


class TestEtcdAlarmCheck(RuleTestBase):
    tested_type = EtcdAlarmCheck

    scenario_passed = [
        RuleScenarioParams(
            "no alarms present",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl alarm list"): CmdOutput(""),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "alarms present",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl alarm list"): CmdOutput(
                    "memberID:1234567890 alarm:NOSPACE\nmemberID:9876543210 alarm:NOSPACE"
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            failed_msg="Etcd has active alarms:\nmemberID:1234567890 alarm:NOSPACE\nmemberID:9876543210 alarm:NOSPACE",
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)


# EtcdMemberCountCheck Tests


class TestEtcdMemberCountCheck(RuleTestBase):
    tested_type = EtcdMemberCountCheck

    @staticmethod
    def _mock_nodes(count):
        """Create mock node objects for testing."""
        nodes = []
        for i in range(count):
            node = Mock()
            node.name.return_value = f"node-{i}"
            nodes.append(node)
        return nodes

    @staticmethod
    def _create_worker_executor():
        """Create mock executor with worker label (no control plane)."""
        executor = Mock()
        executor.node_name = "worker-0"
        executor.node_labels = "worker"
        return executor

    @staticmethod
    def _create_control_plane_executor():
        """Create mock executor with control plane label."""
        executor = Mock()
        executor.node_name = "master-0"
        executor.node_labels = "control-plane"
        return executor

    scenario_passed = [
        RuleScenarioParams(
            "3 members exist",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "id": "123"}, {"name": "master-1", "id": "456"}, {"name": "master-2", "id": "789"}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
                "oc_api.get_all_nodes": lambda: TestEtcdMemberCountCheck._mock_nodes(3),
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "less than 3 members",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "id": "123"}, {"name": "master-1", "id": "456"}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
                "oc_api.get_all_nodes": lambda: TestEtcdMemberCountCheck._mock_nodes(3),
            },
            failed_msg="Etcd does not have at least three members (found 2): master-0, master-1",
        ),
    ]

    scenario_prerequisite_not_fulfilled = [
        RuleScenarioParams(
            "SNO cluster - prerequisite not fulfilled",
            tested_object_mock_dict={
                "oc_api.get_all_nodes": lambda: TestEtcdMemberCountCheck._mock_nodes(1),
            },
        ),
        RuleScenarioParams(
            "worker-only cluster - no control plane",
            tested_object_mock_dict={},
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_prerequisite_not_fulfilled)
    def test_prerequisite_not_fulfilled(self, scenario_params, tested_object):
        if "SNO" in scenario_params.scenario_title:
            tested_object._node_executors = {"master-0": self._create_control_plane_executor()}
        else:
            tested_object._node_executors = {"worker-0": self._create_worker_executor()}
        RuleTestBase.test_prerequisite_not_fulfilled(self, scenario_params, tested_object)


# EtcdLeaderCheck Tests


class TestEtcdLeaderCheck(RuleTestBase):
    tested_type = EtcdLeaderCheck

    leader_present_output = """[
        {"Endpoint": "https://10.0.0.1:2379", "Status": {"leader": 2}},
        {"Endpoint": "https://10.0.0.2:2379", "Status": {"leader": 2}},
        {"Endpoint": "https://10.0.0.3:2379", "Status": {"leader": 0}}
    ]"""

    no_leader_output = """[
        {"Endpoint": "https://10.0.0.1:2379", "Status": {"leader": 0}},
        {"Endpoint": "https://10.0.0.2:2379", "Status": {"leader": 0}},
        {"Endpoint": "https://10.0.0.3:2379", "Status": {"leader": 0}}
    ]"""

    scenario_passed = [
        RuleScenarioParams(
            "leader exists",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl endpoint status -w=json"): CmdOutput(
                    leader_present_output
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "no leader",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl endpoint status -w=json"): CmdOutput(
                    no_leader_output
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            failed_msg="Etcd does not have a leader",
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)


# EtcdEndpointHealthCheck Tests


class TestEtcdEndpointHealthCheck(RuleTestBase):
    tested_type = EtcdEndpointHealthCheck

    all_healthy_output = '[{"endpoint":"https://10.0.0.1:2379","health":true,"took":"3.965114ms"},{"endpoint":"https://10.0.0.2:2379","health":true,"took":"5.197474ms"}]'

    one_unhealthy_output = '[{"endpoint":"https://10.0.0.1:2379","health":true,"took":"3.965114ms"},{"endpoint":"https://10.0.0.2:2379","health":false,"took":"10.5s"}]'

    scenario_passed = [
        RuleScenarioParams(
            "all endpoints healthy",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl endpoint health --cluster -w=json"): CmdOutput(
                    all_healthy_output
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "unhealthy endpoint",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl endpoint health --cluster -w=json"): CmdOutput(
                    one_unhealthy_output
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            failed_msg="The following etcd endpoints are not healthy: ['https://10.0.0.2:2379']\nhttps://10.0.0.1:2379: healthy=True, took=3.965114ms\nhttps://10.0.0.2:2379: healthy=False, took=10.5s",
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)


# EtcdWriteReadCycleCheck Tests


class TestEtcdWriteReadCycleCheck(RuleTestBase):
    tested_type = EtcdWriteReadCycleCheck

    test_key = "52093047-521a-4039-baee-429e1779c268"
    test_value = "40c774ad-35e4-46c5-bcd3-e1ff2b95fb67"

    scenario_passed = [
        RuleScenarioParams(
            "write/read cycle succeeds",
            rsh_cmd_output_dict={
                (
                    "openshift-etcd",
                    "etcd-master-0",
                    f"etcdctl put {test_key} {test_value}",
                ): CmdOutput("OK"),
                ("openshift-etcd", "etcd-master-0", f"etcdctl get {test_key}"): CmdOutput(
                    f"{test_key}\n{test_value}"
                ),
                ("openshift-etcd", "etcd-master-0", f"etcdctl del {test_key}"): CmdOutput("1"),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "write fails",
            rsh_cmd_output_dict={
                (
                    "openshift-etcd",
                    "etcd-master-0",
                    f"etcdctl put {test_key} {test_value}",
                ): CmdOutput("", return_code=1, err="Error: write failed"),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            failed_msg="Failed to write test data to etcd (rc=1)\nError: Error: write failed",
        ),
        RuleScenarioParams(
            "value mismatch",
            rsh_cmd_output_dict={
                (
                    "openshift-etcd",
                    "etcd-master-0",
                    f"etcdctl put {test_key} {test_value}",
                ): CmdOutput("OK"),
                ("openshift-etcd", "etcd-master-0", f"etcdctl get {test_key}"): CmdOutput(
                    f"{test_key}\nwrong-value"
                ),
                ("openshift-etcd", "etcd-master-0", f"etcdctl del {test_key}"): CmdOutput("1"),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            failed_msg=f"Read value 'wrong-value' does not match written value '{test_value}'",
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)


# EtcdWalFsyncPerformanceCheck Tests


class TestEtcdWalFsyncPerformanceCheck(RuleTestBase):
    tested_type = EtcdWalFsyncPerformanceCheck

    # Sample 1: Initial baseline metrics
    sample1_metrics = """etcd_disk_wal_fsync_duration_seconds_bucket{le="0.01"} 10000.0
etcd_disk_wal_fsync_duration_seconds_bucket{le="+Inf"} 10000.0
etcd_disk_wal_fsync_duration_seconds_count 10000.0"""

    # Sample 2: Good performance - 500 total fsyncs, 0 slow (0% > 10ms)
    sample2_good_metrics = """etcd_disk_wal_fsync_duration_seconds_bucket{le="0.01"} 10500.0
etcd_disk_wal_fsync_duration_seconds_bucket{le="+Inf"} 10500.0
etcd_disk_wal_fsync_duration_seconds_count 10500.0"""

    # Sample 2: Slow performance WARNING - 500 total fsyncs, 15 slow (3% > 10ms, between 1-5%)
    sample2_slow_metrics = """etcd_disk_wal_fsync_duration_seconds_bucket{le="0.01"} 10485.0
etcd_disk_wal_fsync_duration_seconds_bucket{le="+Inf"} 10500.0
etcd_disk_wal_fsync_duration_seconds_count 10500.0"""

    # Sample 2: Critical performance FAILED - 500 total fsyncs, 50 slow (10% > 10ms, exceeds 5%)
    sample2_critical_metrics = """etcd_disk_wal_fsync_duration_seconds_bucket{le="0.01"} 10450.0
etcd_disk_wal_fsync_duration_seconds_bucket{le="+Inf"} 10500.0
etcd_disk_wal_fsync_duration_seconds_count 10500.0"""

    # Sample 2: Insufficient data - only 20 fsyncs (below MIN_FSYNC_THRESHOLD=50)
    sample2_low_traffic = """etcd_disk_wal_fsync_duration_seconds_bucket{le="0.01"} 10020.0
etcd_disk_wal_fsync_duration_seconds_bucket{le="+Inf"} 10020.0
etcd_disk_wal_fsync_duration_seconds_count 10020.0"""

    scenario_passed = [
        RuleScenarioParams(
            "good performance",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
        ),
    ]

    scenario_warning = [
        RuleScenarioParams(
            "slow performance (1-5% threshold)",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
            failed_msg="Etcd WAL fsync performance is slow on 1 endpoint(s):\n  - https://10.0.0.1:2379: 3.00% of fsync operations exceed 10ms threshold (500 fsyncs sampled)",
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "critical performance (>5% threshold)",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
            failed_msg="Etcd WAL fsync performance is critically slow on 1 endpoint(s):\n  - https://10.0.0.1:2379: 10.00% of fsync operations exceed 10ms threshold (500 fsyncs sampled)",
        ),
    ]

    scenario_info = [
        RuleScenarioParams(
            "insufficient fsync activity",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
            info_msg="Insufficient fsync activity on 1 endpoint(s) during 30-second sampling window:\n  - https://10.0.0.1:2379: only 20 fsyncs (minimum 50 required)",
        ),
    ]

    def _create_curl_mock(self, sample1, sample2):
        """Create a mock function that returns different values on consecutive curl calls."""
        curl_call_count = [0]  # Use list to allow mutation in nested function

        def mock_rsh(namespace, pod, command, timeout=120):
            # Handle etcdctl member list command
            if "etcdctl member list" in str(command):
                return (0, '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}', "")

            # Handle curl metrics commands - return different values on consecutive calls
            if "curl" in str(command) and "metrics" in str(command):
                curl_call_count[0] += 1
                if curl_call_count[0] == 1:
                    return (0, sample1, "")
                else:
                    return (0, sample2, "")

            # Default fallback
            return (0, "", "")

        return mock_rsh

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_good_metrics)
            result = tested_object.run_rule()
            assert result, f"Expected rule to pass, got: {result}"
            assert result.status == "pass", f"Expected status 'pass', got '{result.status}': {result.message}"

    @pytest.mark.parametrize("scenario_params", scenario_warning)
    def test_scenario_warning(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_slow_metrics)
            result = tested_object.run_rule()
            assert result.status == "warning", f"Expected status 'warning', got '{result.status}': {result.message}"
            self._assert_message_match(result.message, scenario_params.failed_msg)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_critical_metrics)
            result = tested_object.run_rule()
            assert result.status == "fail", f"Expected status 'fail', got '{result.status}': {result.message}"
            self._assert_message_match(result.message, scenario_params.failed_msg)

    @pytest.mark.parametrize("scenario_params", scenario_info)
    def test_scenario_info(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_low_traffic)
            result = tested_object.run_rule()
            assert result.status == "info", f"Expected status 'info', got '{result.status}': {result.message}"
            self._assert_message_match(result.message, scenario_params.info_msg)


# EtcdBackendCommitPerformanceCheck Tests


class TestEtcdBackendCommitPerformanceCheck(RuleTestBase):
    tested_type = EtcdBackendCommitPerformanceCheck

    # Sample 1: Initial baseline metrics
    sample1_metrics = """etcd_disk_backend_commit_duration_seconds_bucket{le="0.032"} 10000.0
etcd_disk_backend_commit_duration_seconds_bucket{le="+Inf"} 10000.0
etcd_disk_backend_commit_duration_seconds_count 10000.0"""

    # Sample 2: Good performance - 550 total commits, 0 slow (0% > 32ms)
    sample2_good_metrics = """etcd_disk_backend_commit_duration_seconds_bucket{le="0.032"} 10550.0
etcd_disk_backend_commit_duration_seconds_bucket{le="+Inf"} 10550.0
etcd_disk_backend_commit_duration_seconds_count 10550.0"""

    # Sample 2: Slow performance WARNING - 570 total commits, 20 slow (3.51% > 32ms, between 1-5%)
    sample2_slow_metrics = """etcd_disk_backend_commit_duration_seconds_bucket{le="0.032"} 10550.0
etcd_disk_backend_commit_duration_seconds_bucket{le="+Inf"} 10570.0
etcd_disk_backend_commit_duration_seconds_count 10570.0"""

    # Sample 2: Critical performance FAILED - 500 total commits, 50 slow (10% > 32ms, exceeds 5%)
    sample2_critical_metrics = """etcd_disk_backend_commit_duration_seconds_bucket{le="0.032"} 10450.0
etcd_disk_backend_commit_duration_seconds_bucket{le="+Inf"} 10500.0
etcd_disk_backend_commit_duration_seconds_count 10500.0"""

    # Sample 2: Insufficient data - only 30 commits (below MIN_COMMITS_THRESHOLD=50)
    sample2_low_traffic = """etcd_disk_backend_commit_duration_seconds_bucket{le="0.032"} 10030.0
etcd_disk_backend_commit_duration_seconds_bucket{le="+Inf"} 10030.0
etcd_disk_backend_commit_duration_seconds_count 10030.0"""

    scenario_passed = [
        RuleScenarioParams(
            "good performance",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
        ),
    ]

    scenario_warning = [
        RuleScenarioParams(
            "slow performance (1-5% threshold)",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
            failed_msg="Etcd backend commit performance is slow on 1 endpoint(s):\n  - https://10.0.0.1:2379: 3.51% of commits exceed 32ms threshold (570 commits sampled)",
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "critical performance (>5% threshold)",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
            failed_msg="Etcd backend commit performance is critically slow on 1 endpoint(s):\n  - https://10.0.0.1:2379: 10.00% of commits exceed 32ms threshold (500 commits sampled)",
        ),
    ]

    scenario_info = [
        RuleScenarioParams(
            "insufficient commit activity",
            rsh_cmd_output_dict={
                ("openshift-etcd", "etcd-master-0", "etcdctl member list -w=json"): CmdOutput(
                    '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}'
                ),
            },
            tested_object_mock_dict={
                "oc_api.get_pod_name": lambda ns, labels: "etcd-master-0",
            },
            library_mocks_dict={
                "time.sleep": Mock(),
            },
            info_msg="Insufficient commit activity on 1 endpoint(s) during 30-second sampling window:\n  - https://10.0.0.1:2379: only 30 commits (minimum 50 required)",
        ),
    ]

    def _create_curl_mock(self, sample1, sample2):
        """Create a mock function that returns different values on consecutive curl calls."""
        curl_call_count = [0]  # Use list to allow mutation in nested function

        def mock_rsh(namespace, pod, command, timeout=120):
            # Handle etcdctl member list command
            if "etcdctl member list" in str(command):
                return (0, '{"members": [{"name": "master-0", "clientURLs": ["https://10.0.0.1:2379"]}]}', "")

            # Handle curl metrics commands - return different values on consecutive calls
            if "curl" in str(command) and "metrics" in str(command):
                curl_call_count[0] += 1
                if curl_call_count[0] == 1:
                    return (0, sample1, "")
                else:
                    return (0, sample2, "")

            # Default fallback
            return (0, "", "")

        return mock_rsh

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_good_metrics)
            result = tested_object.run_rule()
            assert result, f"Expected rule to pass, got: {result}"
            assert result.status == "pass", f"Expected status 'pass', got '{result.status}': {result.message}"

    @pytest.mark.parametrize("scenario_params", scenario_warning)
    def test_scenario_warning(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_slow_metrics)
            result = tested_object.run_rule()
            assert result.status == "warning", f"Expected status 'warning', got '{result.status}': {result.message}"
            self._assert_message_match(result.message, scenario_params.failed_msg)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_critical_metrics)
            result = tested_object.run_rule()
            assert result.status == "fail", f"Expected status 'fail', got '{result.status}': {result.message}"
            self._assert_message_match(result.message, scenario_params.failed_msg)

    @pytest.mark.parametrize("scenario_params", scenario_info)
    def test_scenario_info(self, scenario_params, tested_object):
        with self._apply_patches(scenario_params, tested_object):
            # Mock get_pod_name and run_rsh_cmd
            tested_object.oc_api.get_pod_name = Mock(return_value="etcd-master-0")
            tested_object.oc_api.run_rsh_cmd = self._create_curl_mock(self.sample1_metrics, self.sample2_low_traffic)
            result = tested_object.run_rule()
            assert result.status == "info", f"Expected status 'info', got '{result.status}': {result.message}"
            self._assert_message_match(result.message, scenario_params.info_msg)
