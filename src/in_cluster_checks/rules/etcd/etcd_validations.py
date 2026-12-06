"""
Etcd validation rules for OpenShift clusters.

Ported from support/HealthChecks/flows/Etcd/etcd_validations.py
These rules check etcd health, performance, and configuration on OpenShift.
"""

import json
import time

from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.rule import OrchestratorRule, RuleResult
from in_cluster_checks.core.rule_result import PrerequisiteResult
from in_cluster_checks.utils.enums import Objectives
from in_cluster_checks.utils.safe_cmd_string import SafeCmdString


class EtcdRule(OrchestratorRule):
    """
    Base class for etcd validation rules.

    Provides common functionality for running etcd commands via oc rsh.
    All etcd rules run as orchestrator rules and use oc/openshift_client library.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]

    def is_prerequisite_fulfilled(self) -> PrerequisiteResult:
        """
        Check if cluster has control plane nodes with etcd.

        HyperShift and worker-only clusters have no control plane nodes in data plane,
        so etcd runs outside the data plane cluster and is not accessible.

        Returns:
            PrerequisiteResult.not_met if no control plane nodes found,
            PrerequisiteResult.met otherwise
        """
        has_control_plane = any(
            "control-plane" in executor.node_labels or "master" in executor.node_labels
            for executor in self._node_executors.values()
        )

        if not has_control_plane:
            return PrerequisiteResult.not_met("Cluster has no control plane nodes - etcd checks not applicable")

        return PrerequisiteResult.met()

    def _get_etcd_pod_name(self):
        """
        Get name of a running etcd pod using inherited _get_pod_name method.

        Returns:
            str: Pod name

        Raises:
            UnExpectedSystemOutput: If no running etcd pod found
        """
        pod_name = self.oc_api.get_pod_name("openshift-etcd", {"app": "etcd"})

        if not pod_name:
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd="oc get pods -n openshift-etcd -l app=etcd",
                output="",
                message="No etcd pods found in openshift-etcd namespace",
            )

        return pod_name

    def _run_etcdctl_cmd(self, etcd_cmd: SafeCmdString, pod_name=None):
        """
        Run etcdctl command inside etcd pod.

        Args:
            etcd_cmd: The etcdctl command to run (e.g., "version", "alarm list")
            pod_name: Etcd pod name (if None, will get it automatically)

        Returns:
            Tuple of (rc, stdout, stderr)
        """
        if pod_name is None:
            pod_name = self._get_etcd_pod_name()

        rc, out, err = self.oc_api.run_rsh_cmd("openshift-etcd", pod_name, etcd_cmd)
        return rc, out, err

    def _run_curl_in_pod(self, url, pod_name=None, grep_pattern=None):
        """
        Run curl command inside etcd pod with proper certificate authentication.

        Args:
            url: URL to curl
            pod_name: Etcd pod name (if None, will get it automatically)
            grep_pattern: Optional grep pattern to filter curl output

        Returns:
            Tuple of (rc, stdout, stderr)
        """
        if pod_name is None:
            pod_name = self._get_etcd_pod_name()

        # Environment variables are trusted (set by Kubernetes), only escape the URL
        if grep_pattern:
            curl_cmd = SafeCmdString(
                "curl --max-time 10 -s --key $ETCDCTL_KEY --cert $ETCDCTL_CERT "
                "--cacert $ETCDCTL_CACERT -XGET {url} | grep {pattern}"
            ).format(url=url, pattern=grep_pattern)
        else:
            curl_cmd = SafeCmdString(
                "curl --max-time 10 -s --key $ETCDCTL_KEY --cert $ETCDCTL_CERT --cacert $ETCDCTL_CACERT -XGET {url}"
            ).format(url=url)

        rc, out, err = self.oc_api.run_rsh_cmd("openshift-etcd", pod_name, curl_cmd)
        return rc, out, err


class EtcdBasicCheck(EtcdRule):
    """
    Check if etcd exists and is reachable.

    Ported from HealthChecks EtcdBasicValidator.
    Tests basic connectivity using etcdctl version command.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_reachable"
    title = "Check etcd exists and is reachable"

    def run_rule(self):
        """
        Test etcd connectivity using version command.

        Returns:
            RuleResult: Passed if etcd is reachable, failed otherwise
        """
        # Test etcd connectivity with version command
        rc, out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl version"))

        if rc != 0:
            return RuleResult.failed(
                f"Could not connect to etcd. Command failed with rc={rc}\nError: {err}",
            )

        return RuleResult.passed(system_info={"etcd_version": out.strip()})


class EtcdAlarmCheck(EtcdRule):
    """
    Check if there are any alarms on etcd.

    Ported from HealthChecks EtcdAlarmValidator.
    Checks for etcd alarm conditions that indicate problems.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_alarm_validator"
    title = "Check if there are any alarms on etcd"

    def run_rule(self):
        """
        Check for etcd alarms.

        Returns:
            RuleResult: Passed if no alarms, failed if alarms present
        """
        # Check for alarms
        rc, out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl alarm list"))

        # Empty output means no alarms
        if out.strip():
            return RuleResult.failed(
                f"Etcd has active alarms:\n{out.strip()}",
            )

        return RuleResult.passed()


class EtcdMemberCountCheck(EtcdRule):
    """
    Check if there are at least 3 etcd members.

    Ported from HealthChecks EtcdMemberNumberValidator.
    Verifies etcd has sufficient members for quorum.

    Not applicable to SNO (Single Node OpenShift) clusters which run with a single etcd member by design.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_has_three_members"
    title = "Check if there are at least 3 etcd members"

    def is_prerequisite_fulfilled(self) -> PrerequisiteResult:
        """
        Check if this rule is applicable.

        Returns:
            PrerequisiteResult.not_met if cluster is SNO (single node) or has no control plane,
            PrerequisiteResult.met otherwise
        """
        parent_result = super().is_prerequisite_fulfilled()
        if not parent_result.fulfilled:
            return parent_result

        nodes = self.oc_api.get_all_nodes()
        node_count = len(nodes)

        if node_count == 1:
            return PrerequisiteResult.not_met(
                "SNO cluster detected (1 node) - etcd member count check not applicable for single-node deployments"
            )

        return PrerequisiteResult.met()

    def run_rule(self):
        """
        Check etcd member count.

        Returns:
            RuleResult: Passed if >= 3 members, failed otherwise
        """
        # Get member list
        rc, out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl member list -w=json"))

        try:
            members_data = json.loads(out)
            members = members_data.get("members", [])
            member_count = len(members)
        except (json.JSONDecodeError, KeyError) as e:
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd="etcdctl member list -w=json",
                output=out,
                message=f"Failed to parse etcd member list: {e}",
            )

        if member_count < 3:
            member_names = [m.get("name", "unknown") for m in members]
            return RuleResult.failed(
                f"Etcd does not have at least three members (found {member_count}): {', '.join(member_names)}",
            )

        return RuleResult.passed(system_info={"member_count": member_count})


class EtcdLeaderCheck(EtcdRule):
    """
    Check if etcd has an elected leader.

    Ported from HealthChecks EtcdLeaderValidator.
    Verifies etcd cluster has a leader for write operations.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_has_leader"
    title = "Check if etcd has a leader"

    def run_rule(self):
        """
        Check if etcd has a leader.

        Returns:
            RuleResult: Passed if leader exists, failed otherwise
        """
        # Get endpoint status as JSON
        rc, out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl endpoint status -w=json"))

        if rc != 0:
            return RuleResult.failed(
                f"Failed to get endpoint status (rc={rc})\nError: {err}",
            )

        try:
            status_data = json.loads(out)
        except json.JSONDecodeError as e:
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd="etcdctl endpoint status -w=json",
                output=out,
                message=f"Failed to parse endpoint status JSON: {e}",
            )

        # Check if any endpoint has isLeader=true
        has_leader = any(endpoint.get("Status", {}).get("leader") for endpoint in status_data)

        if not has_leader:
            return RuleResult.failed(
                "Etcd does not have a leader",
            )

        return RuleResult.passed()


class EtcdEndpointHealthCheck(EtcdRule):
    """
    Check etcd endpoint health using etcdctl.

    Ported from HealthChecks EtcdEndpointHealthValidator.
    Verifies all etcd endpoints are healthy.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_health_check"
    title = "Check etcd endpoint health"

    def run_rule(self):
        """
        Check etcd endpoint health using etcdctl.

        Returns:
            RuleResult: Passed if all endpoints healthy, failed otherwise
        """
        # Use etcdctl endpoint health to check all cluster endpoints
        rc, out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl endpoint health --cluster -w=json"))

        if rc != 0:
            return RuleResult.failed(
                f"Failed to check etcd endpoint health (rc={rc})\nError: {err}",
            )

        try:
            health_data = json.loads(out)
        except json.JSONDecodeError as e:
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd="etcdctl endpoint health --cluster -w=json",
                output=out,
                message=f"Failed to parse etcd health check JSON: {e}",
            )

        # Check for unhealthy endpoints
        unhealthy_endpoints = []
        health_details = []

        for endpoint_health in health_data:
            endpoint = endpoint_health.get("endpoint", "unknown")
            is_healthy = endpoint_health.get("health", False)
            took = endpoint_health.get("took", "N/A")

            health_details.append(f"{endpoint}: healthy={is_healthy}, took={took}")

            if not is_healthy:
                unhealthy_endpoints.append(endpoint)

        if unhealthy_endpoints:
            details = "\n".join(health_details)
            return RuleResult.failed(
                f"The following etcd endpoints are not healthy: {unhealthy_endpoints}\n{details}",
            )

        return RuleResult.passed(system_info={"health_details": "\n".join(health_details)})


class EtcdWriteReadCycleCheck(EtcdRule):
    """
    Test etcd read/write functionality.

    Ported from HealthChecks EtcdWriteReadValidator.
    Performs a put/get/delete cycle with random key-value pair.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_read_write_cycle"
    title = "Write data to etcd and read it back"

    def run_rule(self):
        """
        Test etcd write and read operations.

        Returns:
            RuleResult: Passed if write/read cycle succeeds, failed otherwise
        """
        # Use UUIDs as test key/value (same as HealthChecks)
        test_key = SafeCmdString("52093047-521a-4039-baee-429e1779c268")
        test_value = SafeCmdString("40c774ad-35e4-46c5-bcd3-e1ff2b95fb67")

        # Write test data
        rc, out, err = self._run_etcdctl_cmd(
            SafeCmdString("etcdctl put {test_key} {test_value}").format(test_key=test_key, test_value=test_value)
        )
        if rc != 0:
            return RuleResult.failed(
                f"Failed to write test data to etcd (rc={rc})\nError: {err}",
            )

        # Read test data
        rc, get_out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl get {test_key}").format(test_key=test_key))
        if rc != 0:
            return RuleResult.failed(
                f"Failed to read test data from etcd (rc={rc})\nError: {err}",
            )

        # Delete test data
        self._run_etcdctl_cmd(SafeCmdString("etcdctl del {test_key}").format(test_key=test_key))

        # Verify read value matches written value
        response_lines = get_out.strip().splitlines()
        if len(response_lines) < 2:
            return RuleResult.failed(
                f"Could not read value from etcd\nResponse: {get_out}",
            )

        read_value = response_lines[1].strip()
        if read_value != str(test_value):
            return RuleResult.failed(
                f"Read value '{read_value}' does not match written value '{test_value}'",
            )

        return RuleResult.passed()


class EtcdWalFsyncPerformanceCheck(EtcdRule):
    """
    Check etcd WAL fsync duration performance.

    Ported from HealthChecks EtcdWalFsyncdurationCheck.
    Monitors Write-Ahead Log fsync performance by sampling metrics twice with a 30-second interval
    to measure current performance (not cumulative history).

    Status thresholds:
    - FAILED: >5% of fsync operations exceed 10ms (critical performance issue)
    - WARNING: 1-5% of fsync operations exceed 10ms (performance degradation)
    - PASS: <1% of fsync operations exceed 10ms (healthy)

    Requires minimum 50 fsync operations during sampling window for reliable measurement.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_wal_fsync_duration_check"
    title = "Check etcd wal_fsync_duration_seconds with curl :2379/metrics"

    def run_rule(self):
        """
        Check WAL fsync duration metrics using 2-sample measurement.

        Samples metrics twice with 30-second interval to measure current performance
        instead of cumulative history since etcd restart.

        Returns:
            RuleResult: Warning if performance is slow, passed otherwise
        """
        # Get member list to find all endpoints
        rc, out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl member list -w=json"))

        try:
            members_data = json.loads(out)
            members = members_data.get("members", [])
        except (json.JSONDecodeError, KeyError) as e:
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd="etcdctl member list -w=json",
                output=out,
                message=f"Failed to parse etcd member list: {e}",
            )

        # Collect all endpoints
        endpoints = []
        for member in members:
            endpoints.extend(member.get("clientURLs", []))

        if not endpoints:
            return RuleResult.failed("No etcd endpoints found")

        # Minimum fsync operations required during sampling window for reliable measurement
        MIN_FSYNC_THRESHOLD = 50

        # Thresholds for status determination
        WARNING_THRESHOLD = 1  # >1% = warning
        CRITICAL_THRESHOLD = 5  # >5% = failed

        # Check performance metrics for each endpoint using 2-sample approach
        failed_endpoints = []
        warning_endpoints = []
        insufficient_data_endpoints = []
        healthy_endpoints = []
        pod_name = self._get_etcd_pod_name()  # Get once and reuse for all curl calls

        for endpoint in endpoints:
            # SAMPLE 1: Get initial metrics
            rc, metrics_out_1, err = self._run_curl_in_pod(
                f"{endpoint}/metrics", pod_name, grep_pattern=SafeCmdString("etcd_disk_wal_fsync_duration_seconds")
            )

            if rc != 0:
                continue  # Skip endpoints that fail to return metrics

            # Verify required histogram values are present
            if not all(k in metrics_out_1 for k in ("Inf", "0.01", "etcd_disk_wal_fsync_duration_seconds_count")):
                raise UnExpectedSystemOutput(
                    ip=endpoint,
                    cmd=f"curl {endpoint}/metrics",
                    output=metrics_out_1,
                    message="Histogram values are not present in output",
                )

            # Parse Sample 1 metrics
            inf_1, check_1, total_1 = self._parse_wal_fsync_metrics(metrics_out_1)

            # Wait 30 seconds before second sample
            time.sleep(30)

            # SAMPLE 2: Get metrics after 30 seconds
            rc, metrics_out_2, err = self._run_curl_in_pod(
                f"{endpoint}/metrics", pod_name, grep_pattern=SafeCmdString("etcd_disk_wal_fsync_duration_seconds")
            )

            if rc != 0:
                continue  # Skip endpoints that fail to return metrics

            # Parse Sample 2 metrics
            inf_2, check_2, total_2 = self._parse_wal_fsync_metrics(metrics_out_2)

            # Calculate delta (fsync operations in last 30 seconds)
            fsync_total = total_2 - total_1
            fsync_fast = check_2 - check_1  # Fsyncs <= 10ms
            fsync_slow = fsync_total - fsync_fast  # Fsyncs > 10ms

            # Require minimum sample size for reliable percentage
            if fsync_total < MIN_FSYNC_THRESHOLD:
                insufficient_data_endpoints.append((endpoint, fsync_total))
                continue

            # Calculate percentage of slow operations (> 10ms)
            slow_percent = (fsync_slow / fsync_total) * 100

            # Categorize by severity
            if slow_percent > CRITICAL_THRESHOLD:
                failed_endpoints.append((endpoint, slow_percent, fsync_total))
            elif slow_percent > WARNING_THRESHOLD:
                warning_endpoints.append((endpoint, slow_percent, fsync_total))
            else:
                healthy_endpoints.append((endpoint, slow_percent, fsync_total))

        # Return FAILED if any endpoint exceeds critical threshold (>5%)
        if failed_endpoints:
            details = "\n".join(
                [
                    f"  - {ep}: {pct:.2f}% of fsync operations exceed 10ms threshold ({int(count)} fsyncs sampled)"
                    for ep, pct, count in failed_endpoints
                ]
            )
            return RuleResult.failed(
                f"Etcd WAL fsync performance is critically slow on {len(failed_endpoints)} endpoint(s):\n{details}",
            )

        # Return WARNING if any endpoint exceeds warning threshold (1-5%)
        if warning_endpoints:
            details = "\n".join(
                [
                    f"  - {ep}: {pct:.2f}% of fsync operations exceed 10ms threshold ({int(count)} fsyncs sampled)"
                    for ep, pct, count in warning_endpoints
                ]
            )
            return RuleResult.warning(
                f"Etcd WAL fsync performance is slow on {len(warning_endpoints)} endpoint(s):\n{details}",
            )

        if insufficient_data_endpoints:
            details = "\n".join(
                [f"  - {ep}: only {int(count)} fsyncs (minimum {MIN_FSYNC_THRESHOLD} required)" for ep, count in insufficient_data_endpoints]
            )
            return RuleResult.info(
                f"Insufficient fsync activity on {len(insufficient_data_endpoints)} endpoint(s) during 30-second sampling window:\n{details}",
            )

        # All endpoints healthy - show sample sizes for transparency
        if healthy_endpoints:
            details = "\n".join(
                [
                    f"  - {ep}: {pct:.2f}% slow ({int(count)} fsyncs sampled)"
                    for ep, pct, count in healthy_endpoints
                ]
            )
            return RuleResult.passed(system_info={"details": details})

        return RuleResult.passed()

    def _parse_wal_fsync_metrics(self, metrics_output):
        """
        Parse etcd WAL fsync duration histogram metrics.

        Args:
            metrics_output: Raw metrics output containing histogram buckets

        Returns:
            Tuple of (infinity_value, check_value, total_value)
        """
        infinity_value = 0
        check_value = 0
        total_value = 0

        for line in metrics_output.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                if 'le="+Inf"' in line:
                    infinity_value = float(parts[-1])
                elif 'le="0.01"' in line:
                    check_value = float(parts[-1])
                elif "etcd_disk_wal_fsync_duration_seconds_count" in line:
                    total_value = float(parts[-1])

        return infinity_value, check_value, total_value


class EtcdBackendCommitPerformanceCheck(EtcdRule):
    """
    Check etcd backend commit duration performance.

    Ported from HealthChecks EtcdBackendCommitDurationCheck.
    Monitors backend commit performance by sampling metrics twice with a 30-second interval
    to measure current performance (not cumulative history).

    Status thresholds:
    - FAILED: >5% of commits exceed 32ms (critical performance issue)
    - WARNING: 1-5% of commits exceed 32ms (performance degradation)
    - PASS: <1% of commits exceed 32ms (healthy)

    Requires minimum 50 commits during sampling window for reliable measurement.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "etcd_backend_commit_duration_check"
    title = "Check etcd backend_commit_duration with curl :2379/metrics"

    def run_rule(self):
        """
        Check backend commit duration metrics using 2-sample measurement.

        Samples metrics twice with 30-second interval to measure current performance
        instead of cumulative history since etcd restart.

        Returns:
            RuleResult: Warning if performance is slow, passed otherwise
        """
        # Get member list to find all endpoints
        rc, out, err = self._run_etcdctl_cmd(SafeCmdString("etcdctl member list -w=json"))

        try:
            members_data = json.loads(out)
            members = members_data.get("members", [])
        except (json.JSONDecodeError, KeyError) as e:
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd="etcdctl member list -w=json",
                output=out,
                message=f"Failed to parse etcd member list: {e}",
            )

        # Collect all endpoints
        endpoints = []
        for member in members:
            endpoints.extend(member.get("clientURLs", []))

        if not endpoints:
            return RuleResult.failed("No etcd endpoints found")

        # Minimum commits required during sampling window for reliable measurement
        MIN_COMMITS_THRESHOLD = 50

        # Thresholds for status determination
        WARNING_THRESHOLD = 1  # >1% = warning
        CRITICAL_THRESHOLD = 5  # >5% = failed

        # Check performance metrics for each endpoint using 2-sample approach
        failed_endpoints = []
        warning_endpoints = []
        insufficient_data_endpoints = []
        healthy_endpoints = []
        pod_name = self._get_etcd_pod_name()  # Get once and reuse for all curl calls

        for endpoint in endpoints:
            # SAMPLE 1: Get initial metrics
            rc, metrics_out_1, err = self._run_curl_in_pod(
                f"{endpoint}/metrics", pod_name, grep_pattern=SafeCmdString("etcd_disk_backend_commit_duration_seconds")
            )

            if rc != 0:
                continue  # Skip endpoints that fail to return metrics

            # Verify required histogram values are present
            if not all(k in metrics_out_1 for k in ("Inf", "0.032", "etcd_disk_backend_commit_duration_seconds_count")):
                raise UnExpectedSystemOutput(
                    ip=endpoint,
                    cmd=f"curl {endpoint}/metrics",
                    output=metrics_out_1,
                    message="Histogram values are not present in output",
                )

            # Parse Sample 1 metrics
            inf_1, check_1, total_1 = self._parse_backend_commit_metrics(metrics_out_1)

            # Wait 30 seconds before second sample
            time.sleep(30)

            # SAMPLE 2: Get metrics after 30 seconds
            rc, metrics_out_2, err = self._run_curl_in_pod(
                f"{endpoint}/metrics", pod_name, grep_pattern=SafeCmdString("etcd_disk_backend_commit_duration_seconds")
            )

            if rc != 0:
                continue  # Skip endpoints that fail to return metrics

            # Parse Sample 2 metrics
            inf_2, check_2, total_2 = self._parse_backend_commit_metrics(metrics_out_2)

            # Calculate delta (commits in last 30 seconds)
            commits_total = total_2 - total_1
            commits_fast = check_2 - check_1  # Commits <= 32ms
            commits_slow = commits_total - commits_fast  # Commits > 32ms

            # Require minimum sample size for reliable percentage
            if commits_total < MIN_COMMITS_THRESHOLD:
                insufficient_data_endpoints.append((endpoint, commits_total))
                continue

            # Calculate percentage of slow operations (> 32ms)
            slow_percent = (commits_slow / commits_total) * 100

            # Categorize by severity
            if slow_percent > CRITICAL_THRESHOLD:
                failed_endpoints.append((endpoint, slow_percent, commits_total))
            elif slow_percent > WARNING_THRESHOLD:
                warning_endpoints.append((endpoint, slow_percent, commits_total))
            else:
                healthy_endpoints.append((endpoint, slow_percent, commits_total))

        # Return FAILED if any endpoint exceeds critical threshold (>5%)
        if failed_endpoints:
            details = "\n".join(
                [
                    f"  - {ep}: {pct:.2f}% of commits exceed 32ms threshold ({int(count)} commits sampled)"
                    for ep, pct, count in failed_endpoints
                ]
            )
            return RuleResult.failed(
                f"Etcd backend commit performance is critically slow on {len(failed_endpoints)} endpoint(s):\n{details}",
            )

        # Return WARNING if any endpoint exceeds warning threshold (1-5%)
        if warning_endpoints:
            details = "\n".join(
                [
                    f"  - {ep}: {pct:.2f}% of commits exceed 32ms threshold ({int(count)} commits sampled)"
                    for ep, pct, count in warning_endpoints
                ]
            )
            return RuleResult.warning(
                f"Etcd backend commit performance is slow on {len(warning_endpoints)} endpoint(s):\n{details}",
            )

        if insufficient_data_endpoints:
            details = "\n".join(
                [f"  - {ep}: only {int(count)} commits (minimum {MIN_COMMITS_THRESHOLD} required)" for ep, count in insufficient_data_endpoints]
            )
            return RuleResult.info(
                f"Insufficient commit activity on {len(insufficient_data_endpoints)} endpoint(s) during 30-second sampling window:\n{details}",
            )

        # All endpoints healthy - show sample sizes for transparency
        if healthy_endpoints:
            details = "\n".join(
                [
                    f"  - {ep}: {pct:.2f}% slow ({int(count)} commits sampled)"
                    for ep, pct, count in healthy_endpoints
                ]
            )
            return RuleResult.passed(system_info={"details": details})

        return RuleResult.passed()

    def _parse_backend_commit_metrics(self, metrics_output):
        """
        Parse etcd backend commit duration histogram metrics.

        Args:
            metrics_output: Raw metrics output containing histogram buckets

        Returns:
            Tuple of (infinity_value, check_value, total_value)
        """
        infinity_value = 0
        check_value = 0
        total_value = 0

        for line in metrics_output.splitlines():
            parts = line.split()
            if len(parts) >= 2:
                if 'le="+Inf"' in line:
                    infinity_value = float(parts[-1])
                elif 'le="0.032"' in line:
                    check_value = float(parts[-1])
                elif "etcd_disk_backend_commit_duration_seconds_count" in line:
                    total_value = float(parts[-1])

        return infinity_value, check_value, total_value
