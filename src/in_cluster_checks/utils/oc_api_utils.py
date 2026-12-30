"""
OpenShift Client API utilities for orchestrator-level operations.

Provides K8s/OpenShift cluster API access using openshift_client library.
Follows FileUtils pattern - composition over inheritance.

This utility is used by:
- OrchestratorRule: Rules that coordinate across cluster
- OrchestratorDataCollector: Data collectors that query cluster resources

Usage:
    class MyRule(OrchestratorRule):
        def run_rule(self):
            pods = self.oc_api.select_resources("pod", namespace="default")
            ...

    class MyCollector(OrchestratorDataCollector):
        def collect_data(self):
            network_obj = self.oc_api.select_single_resource("network.operator/cluster")
            ...
"""

import json
import logging
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import openshift_client as oc

from in_cluster_checks import global_config
from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.process_limits import is_resource_limit_exception
from in_cluster_checks.utils.parsing_utils import parse_json
from in_cluster_checks.utils.safe_cmd_string import SafeCmdString

# grep flags run_oc_command accepts: they change which lines match, not the output format,
# so stdout is always the selected lines and grep's exit codes keep their meaning
GREP_ALLOWED_FLAGS = {
    "i",  # ignore case
    "v",  # select non-matching lines
    "w",  # match whole words
    "x",  # match whole lines
}

# oc prints this to stderr when a pod has several containers and none was chosen with -c; it is not an error
OC_STDERR_NOTICE = re.compile(r'Defaulted container ".*" out of: ')


class OcApiUtils:
    """
    Utility class for OpenShift cluster API access.

    Provides methods to query Kubernetes/OpenShift resources and execute
    commands in pods using the openshift_client library.

    This class is instantiated by OrchestratorRule and OrchestratorDataCollector
    to provide consistent cluster API access via `self.oc_api`.
    """

    # Fields to show in debug output for common resource types (equivalent to -o wide)
    DEBUG_FIELDS_MAP = {
        "pod": ["namespace", "name", "ready", "status", "restarts", "age", "ip", "node"],
        "deployment": ["namespace", "name", "ready", "up-to-date", "available", "age"],
        "statefulset": ["namespace", "name", "ready", "age"],
        "node": [
            "name",
            "status",
            "roles",
            "age",
            "version",
            "internal-ip",
            "external-ip",
            "os-image",
            "kernel-version",
            "container-runtime",
        ],
        "namespace": ["name", "status", "age"],
        "daemonset": ["namespace", "name", "desired", "current", "ready", "up-to-date", "available", "age"],
    }

    def __init__(self, operator):
        """
        Initialize with operator instance.

        Args:
            operator: OrchestratorRule or OrchestratorDataCollector instance
                     (provides _add_cmd_to_log, logger, get_host_ip methods)
        """
        self.operator = operator
        self.logger = logging.getLogger(__name__)

    def _debug_log(self, message: str, obj=None, resource_type: str = None, text: str = None):
        """
        Print debug output in standardized format when --debug-rule is active.

        Args:
            message: Debug message to print
            obj: Optional resource object or list of objects to format as JSON
            resource_type: Optional resource type (e.g., 'pod', 'deployment') for field filtering
            text: Optional pre-formatted text to print (e.g., command output)
        """
        if not global_config.debug_rule_flag:
            return

        print(f"\n[DEBUG] {message}", flush=True)

        if obj is not None:
            # Convert single object to list for uniform handling
            objects = obj if isinstance(obj, list) else [obj]

            if not objects:
                print("[DEBUG] No resources found", flush=True)
            else:
                # Extract relevant fields for each object
                formatted_objects = []
                for resource_obj in objects:
                    resource_dict = self._extract_debug_fields(resource_obj, resource_type)
                    if resource_dict:
                        formatted_objects.append(resource_dict)

                # Print as pretty JSON
                print(json.dumps(formatted_objects, indent=2), flush=True)

        if text is not None:
            print(self._truncate_output(text), flush=True)

        print("=" * 60, flush=True)

    def _truncate_output(self, text: str, max_lines: int = 100) -> str:
        """
        Truncate long text output for debug display.

        Args:
            text: Text to truncate
            max_lines: Maximum number of lines to show (default: 100)

        Returns:
            Truncated text with indicator if lines were cut
        """
        if not text:
            return ""

        lines = text.splitlines()
        if len(lines) <= max_lines:
            return text

        truncated = "\n".join(lines[:max_lines])
        truncated += f"\n... ({len(lines) - max_lines} more lines truncated)"
        return truncated

    def _extract_debug_fields(self, resource_obj, resource_type: str = None) -> dict:
        """
        Extract relevant fields from resource object for debug output.

        Shows only fields equivalent to 'oc get <resource> -o wide' output.
        Uses DEBUG_FIELDS_MAP to determine which fields to extract for each resource type.

        Args:
            resource_obj: Resource object from openshift_client
            resource_type: Resource type (e.g., 'pod', 'deployment')

        Returns:
            Dictionary with relevant fields for debug output, in the order defined by DEBUG_FIELDS_MAP
        """
        if not resource_obj:
            return {}

        # Get full resource dict
        try:
            full_dict = resource_obj.as_dict()
        except Exception:
            # Fallback if as_dict() fails
            return {"name": str(resource_obj)}

        metadata = full_dict.get("metadata", {})
        spec = full_dict.get("spec", {})
        status = full_dict.get("status", {})

        # Detect resource type from object if not provided
        if not resource_type:
            kind = full_dict.get("kind", "").lower()
            resource_type = kind if kind else "unknown"

        # Get field mapping for this resource type
        field_list = self.DEBUG_FIELDS_MAP.get(resource_type)
        if not field_list:
            # Generic resource - return name, namespace (if applicable), and age
            result = {"name": metadata.get("name", "unknown")}
            if resource_type not in ("node", "namespace"):
                result["namespace"] = metadata.get("namespace", "")
            result["age"] = self._calculate_age(metadata.get("creationTimestamp", ""))
            return result

        # Build result dict in the order defined by DEBUG_FIELDS_MAP
        result = {}
        for field in field_list:
            result[field] = self._get_field_value(field, metadata, spec, status, resource_type)

        return result

    def _get_field_value(self, field: str, metadata: dict, spec: dict, status: dict, resource_type: str) -> Any:
        """
        Get the value for a specific field from the resource object.

        Args:
            field: Field name from DEBUG_FIELDS_MAP
            metadata: Resource metadata dict
            spec: Resource spec dict
            status: Resource status dict
            resource_type: Resource type (e.g., 'pod', 'deployment')

        Returns:
            Field value (str, int, or other types depending on the field)
        """
        # Common fields across all resources
        if field == "name":
            return metadata.get("name", "unknown")
        if field == "namespace":
            return metadata.get("namespace", "")
        if field == "age":
            return self._calculate_age(metadata.get("creationTimestamp", ""))

        # Pod-specific fields
        if resource_type == "pod":
            if field == "ready":
                return self._get_pod_ready_status(status)
            if field == "status":
                return status.get("phase", "Unknown")
            if field == "restarts":
                return self._get_pod_restarts(status)
            if field == "ip":
                return status.get("podIP", "")
            if field == "node":
                return spec.get("nodeName", "")

        # Deployment-specific fields
        elif resource_type == "deployment":
            if field == "ready":
                replicas = spec.get("replicas", 0)
                ready_replicas = status.get("readyReplicas", 0)
                return f"{ready_replicas}/{replicas}"
            if field == "up-to-date":
                return status.get("updatedReplicas", 0)
            if field == "available":
                return status.get("availableReplicas", 0)

        # StatefulSet-specific fields
        elif resource_type == "statefulset":
            if field == "ready":
                replicas = spec.get("replicas", 0)
                ready_replicas = status.get("readyReplicas", 0)
                return f"{ready_replicas}/{replicas}"

        # Node-specific fields
        elif resource_type == "node":
            if field == "status":
                return self._get_node_status(status)
            if field == "roles":
                return ",".join(
                    [
                        role.replace("node-role.kubernetes.io/", "")
                        for role in metadata.get("labels", {}).keys()
                        if role.startswith("node-role.kubernetes.io/")
                    ]
                )
            if field == "version":
                return status.get("nodeInfo", {}).get("kubeletVersion", "")
            if field in ("internal-ip", "external-ip"):
                addresses = status.get("addresses", [])
                addr_type = "InternalIP" if field == "internal-ip" else "ExternalIP"
                for addr in addresses:
                    if addr.get("type") == addr_type:
                        return addr.get("address", "")
                return "<none>" if field == "external-ip" else ""
            if field == "os-image":
                return status.get("nodeInfo", {}).get("osImage", "")
            if field == "kernel-version":
                return status.get("nodeInfo", {}).get("kernelVersion", "")
            if field == "container-runtime":
                return status.get("nodeInfo", {}).get("containerRuntimeVersion", "")

        # Namespace-specific fields
        elif resource_type == "namespace":
            if field == "status":
                return status.get("phase", "Unknown")

        # DaemonSet-specific fields
        elif resource_type == "daemonset":
            if field == "desired":
                return status.get("desiredNumberScheduled", 0)
            if field == "current":
                return status.get("currentNumberScheduled", 0)
            if field == "ready":
                return status.get("numberReady", 0)
            if field == "up-to-date":
                return status.get("updatedNumberScheduled", 0)
            if field == "available":
                return status.get("numberAvailable", 0)

        # Unknown field
        return ""

    def _get_pod_ready_status(self, status: dict) -> str:
        """Get pod ready status in 'X/Y' format."""
        container_statuses = status.get("containerStatuses", [])
        if not container_statuses:
            return "0/0"
        ready_count = sum(1 for c in container_statuses if c.get("ready", False))
        total_count = len(container_statuses)
        return f"{ready_count}/{total_count}"

    def _get_pod_restarts(self, status: dict) -> int:
        """Get total pod restart count across all containers."""
        container_statuses = status.get("containerStatuses", [])
        return sum(c.get("restartCount", 0) for c in container_statuses)

    def _get_node_status(self, status: dict) -> str:
        """Get node status from conditions."""
        conditions = status.get("conditions", [])
        for condition in conditions:
            if condition.get("type") == "Ready":
                return "Ready" if condition.get("status") == "True" else "NotReady"
        return "Unknown"

    def _calculate_age(self, creation_timestamp: str) -> str:
        """
        Calculate age in human-readable format (e.g., '5d', '3h', '45m', '30s').

        Args:
            creation_timestamp: ISO 8601 timestamp string (e.g., '2024-01-15T10:30:00Z')

        Returns:
            Age string in format used by 'oc get -o wide' (e.g., '5d', '3h', '45m', '30s')
        """
        if not creation_timestamp:
            return "unknown"

        try:
            # Parse the creation timestamp
            created_dt = datetime.fromisoformat(creation_timestamp.replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            age_seconds = int((now - created_dt).total_seconds())

            # Calculate days, hours, minutes, seconds
            days = age_seconds // 86400
            if days > 0:
                return f"{days}d"

            hours = age_seconds // 3600
            if hours > 0:
                return f"{hours}h"

            minutes = age_seconds // 60
            if minutes > 0:
                return f"{minutes}m"

            return f"{age_seconds}s"

        except (ValueError, AttributeError):
            # If parsing fails, return the original timestamp
            return creation_timestamp

    def _log_and_build_selector_kwargs(
        self,
        resource_type: str,
        namespace: str | None = None,
        labels: Dict[str, str] | None = None,
        field_selector: Dict[str, str] | None = None,
        all_namespaces: bool = False,
    ) -> Dict[str, Any]:
        """Validate params, log the command, and build selector kwargs.

        Raises:
            ValueError: If both namespace and all_namespaces are specified
        """
        if namespace and all_namespaces:
            raise ValueError("Cannot specify both 'namespace' and 'all_namespaces' parameters")

        cmd_parts = ["oc", "get", resource_type]
        if namespace:
            cmd_parts.extend(["-n", namespace])
        elif all_namespaces:
            cmd_parts.append("-A")
        if labels:
            label_str = ",".join([f"{k}={v}" for k, v in labels.items()])
            cmd_parts.extend(["-l", label_str])
        if field_selector:
            fs_str = ",".join(
                f"{k.lstrip('!')}!={v}" if k.startswith("!") else f"{k}={v}" for k, v in field_selector.items()
            )
            cmd_parts.extend(["--field-selector", fs_str])
        cmd_str = " ".join(cmd_parts)
        self.operator._add_cmd_to_log(cmd_str)

        self._debug_log(f"Executing command via oc.selector: {cmd_str}")

        selector_kwargs: Dict[str, Any] = {}
        if labels:
            selector_kwargs["labels"] = labels
        if field_selector:
            selector_kwargs["field_selectors"] = field_selector
        if all_namespaces:
            selector_kwargs["all_namespaces"] = True

        return selector_kwargs

    def select_resources(
        self,
        resource_type: str,
        namespace: str | None = None,
        labels: Dict[str, str] | None = None,
        field_selector: Dict[str, str] | None = None,
        all_namespaces: bool = False,
        timeout: int = 30,
    ) -> list[oc.APIObject]:
        """Select multiple resources of a given type.

        Args:
            resource_type: Resource type to select (e.g., "node", "pod")
            namespace: Specific namespace to search in (mutually exclusive with all_namespaces)
            labels: Dictionary of label selectors (e.g., {"app": "myapp"})
            field_selector: Dictionary of field selectors for server-side filtering.
                           Prefix key with '!' for != logic.
                           (e.g., {"!status.phase": "Succeeded"} for status.phase!=Succeeded)
            all_namespaces: Search across all namespaces (mutually exclusive with namespace)
            timeout: Timeout in seconds (default: 30)

        Returns:
            List of resource objects (empty list if none found)

        Raises:
            ValueError: If both namespace and all_namespaces are specified
            OpenShiftPythonException: If command fails (e.g., invalid resource type, timeout)
        """
        selector_kwargs = self._log_and_build_selector_kwargs(
            resource_type, namespace, labels, field_selector, all_namespaces
        )

        with oc.timeout(timeout):
            if namespace:
                with oc.project(namespace):
                    result = oc.selector(resource_type, **selector_kwargs).objects()
            else:
                result = oc.selector(resource_type, **selector_kwargs).objects()

            base_type = resource_type.split("/")[-1].split(".")[0]
            msg = f"Found {len(result)} {base_type}(s) (showing limited fields equivalent to -o wide)"
            self._debug_log(msg, obj=result, resource_type=base_type)

            return result

    def select_single_resource(
        self,
        resource_type: str,
        namespace: str | None = None,
        labels: Dict[str, str] | None = None,
        field_selector: Dict[str, str] | None = None,
        all_namespaces: bool = False,
        timeout: int = 30,
    ) -> Any | None:
        """Select a single resource of a given type.

        Args:
            resource_type: Resource type to select (e.g., "network.operator/cluster")
            namespace: Specific namespace to search in (mutually exclusive with all_namespaces)
            labels: Dictionary of label selectors (e.g., {"app": "myapp"})
            field_selector: Dictionary of field selectors for server-side filtering.
                           Prefix key with '!' for != logic.
                           (e.g., {"!status.phase": "Succeeded"} for status.phase!=Succeeded)
            all_namespaces: Search across all namespaces (mutually exclusive with namespace)
            timeout: Timeout in seconds (default: 30)

        Returns:
            Single resource object or None if not found

        Raises:
            ValueError: If both namespace and all_namespaces are specified
            OpenShiftPythonException: If command fails (e.g., invalid resource type, timeout)
        """
        selector_kwargs = self._log_and_build_selector_kwargs(
            resource_type, namespace, labels, field_selector, all_namespaces
        )

        with oc.timeout(timeout):
            if namespace:
                with oc.project(namespace):
                    result = oc.selector(resource_type, **selector_kwargs).object(ignore_not_found=True)
            else:
                result = oc.selector(resource_type, **selector_kwargs).object(ignore_not_found=True)

            base_type = resource_type.split("/")[-1].split(".")[0]
            result_name = result.name() if result else "None"
            self._debug_log(
                f"Command result: {result_name} (showing limited fields equivalent to -o wide)",
                obj=result,
                resource_type=base_type,
            )

            return result

    def get_pods(
        self,
        namespace: str = None,
        labels: dict = None,
        field_selector: Dict[str, str] | None = None,
        timeout: int = 30,
    ) -> list:
        """Get pods from namespace with optional label and field selector filtering.

        Args:
            namespace: Namespace to search in. If None, searches all namespaces.
            labels: Optional dict of label selectors (e.g., {"app": "rook-ceph-tools"})
            field_selector: Optional dict of field selectors for server-side filtering.
                           Prefix key with '!' for != logic.
                           (e.g., {"!status.phase": "Succeeded"} for status.phase!=Succeeded)
            timeout: Timeout in seconds (default: 30)

        Returns:
            List of pod objects, or empty list if none found
        """
        if namespace:
            return self.select_resources(
                "pod",
                namespace=namespace,
                labels=labels,
                field_selector=field_selector,
                timeout=timeout,
            )
        else:
            return self.select_resources(
                "pod",
                labels=labels,
                field_selector=field_selector,
                all_namespaces=True,
                timeout=timeout,
            )

    def get_pod_name(self, namespace: str, labels: dict, log_errors: bool = True, timeout: int = 30) -> str | None:
        """Get pod name from a namespace using label selectors.

        Args:
            namespace: Namespace to search in
            labels: Dictionary of label selectors (e.g., {"app": "rook-ceph-tools"})
            log_errors: Whether to log messages as errors (True) or info (False). Default: True
            timeout: Timeout in seconds (default: 30)

        Returns:
            Pod name if found, None otherwise
        """
        pods = self.get_pods(namespace=namespace, labels=labels, timeout=timeout)
        if pods:
            return pods[0].name()

        # No pods found
        error_msg = f"No pod found in {namespace} namespace with labels {labels}"
        if log_errors:
            self.logger.error(error_msg)
        else:
            self.logger.info(error_msg)
        return None

    def run_rsh_cmd(self, namespace: str | None, pod: str | None, command: SafeCmdString, timeout: int = 120) -> tuple:
        """
        Run command in a pod using oc rsh.

        Args:
            namespace: Namespace where the pod is located
            pod: Pod name
            command: SafeCmdString object with command to execute in the pod
            timeout: Timeout in seconds (default: 120)

        Returns:
            Tuple of (return_code, stdout, stderr)

        Raises:
            UnExpectedSystemOutput: If namespace or pod is None
            TypeError: If command is not a SafeCmdString instance
        """
        if not namespace:
            raise UnExpectedSystemOutput(
                ip=self.operator.get_host_ip(), cmd=str(command), output="", message="Namespace not provided"
            )
        if not pod:
            raise UnExpectedSystemOutput(
                ip=self.operator.get_host_ip(),
                cmd=str(command),
                output="",
                message=f"Pod not found in namespace {namespace}",
            )

        # Enforce SafeCmdString usage to prevent shell injection
        if not isinstance(command, SafeCmdString):
            raise TypeError(
                f"run_rsh_cmd() requires SafeCmdString, got {type(command).__name__}. "
                f"Use: SafeCmdString('cmd {{var}}').format(var=value)"
            )

        # Convert SafeCmdString to string
        cmd_str = str(command)

        self.operator._add_cmd_to_log(f'oc -n {namespace} rsh {pod} bash -c "{cmd_str}"')
        try:
            with oc.timeout(timeout):
                with oc.project(namespace):
                    result = oc.invoke(
                        "rsh",
                        cmd_args=[pod, "bash", "-c", cmd_str],
                        auto_raise=False,
                    )
            rc, out, err = result.status(), result.out(), result.err()
            self.operator._note_resource_limit(cmd_str, rc, err)
            return rc, out, err

        except Exception as e:
            # Return error without raising exception
            error_msg = f"Failed to rsh into pod {namespace}/{pod}: {str(e)}"
            self.logger.error(error_msg)
            if is_resource_limit_exception(e):
                self.operator._mark_resource_limit(cmd_str, error_msg)
            return 1, "", error_msg

    def run_oc_command(
        self,
        command: str,
        args: list,
        timeout: int = 120,
        raise_on_error: bool = True,
        grep: str | None = None,
    ) -> tuple:
        """
        Run oc command using openshift_client library, or piped into grep when grep is given.

        Args:
            command: oc command (e.g., "get", "adm")
            args: List of command arguments (e.g., ["pods", "--all-namespaces"])
            timeout: Timeout in seconds (default: 120)
            raise_on_error: If True, raise UnExpectedSystemOutput on non-zero exit code (default: True)
            grep: Extended regex (grep -E) to filter oc's stdout while it streams, so only matching lines
                are returned. May start with grep flags from GREP_ALLOWED_FLAGS, e.g. "-i failed to list",
                "-v Running" or "-iw error". No match returns an empty stdout, not an error.

        Returns:
            Tuple of (return_code, stdout, stderr). return_code and stderr are oc's; informational
            notices such as "Defaulted container ..." are removed from stderr.

        Raises:
            UnExpectedSystemOutput: If command fails and raise_on_error is True; with grep also if
                the command times out or grep itself fails
        """
        cmd_str = f"oc {command} {' '.join(args)}"
        if grep is None:
            self.operator._add_cmd_to_log(cmd_str)
            self._debug_log(f"Executing command via oc.invoke: {cmd_str}")
            with oc.timeout(timeout):
                result = oc.invoke(command, args, auto_raise=False)
                rc = result.status()
                out = result.out()
                err = result.err()
        else:
            grep_flags, pattern = self._parse_grep(grep)
            cmd_str = f"{cmd_str} | grep {grep_flags} '{pattern}'"
            self.operator._add_cmd_to_log(cmd_str)
            self._debug_log(f"Executing command: {cmd_str}")
            # -e keeps a pattern that starts with "-" from being read as a grep option
            rc, out, err = self._run_oc_piped_to_grep(
                ["oc", command, *args], ["grep", grep_flags, "-e", pattern], timeout, cmd_str
            )

        err = self._drop_oc_notices(err)
        self.operator._note_resource_limit(cmd_str, rc, err)

        self._debug_log(f"Command returned code: rc={rc}")
        if out:
            self._debug_log("Command output:", text=out)
        if err:
            self._debug_log("Command stderr:", text=err)

        if rc != 0 and raise_on_error:
            raise UnExpectedSystemOutput(
                ip=self.operator.get_host_ip(),
                cmd=cmd_str,
                output=out + err,
                message=f"Command exited with code {rc}",
            )

        return rc, out, err

    @staticmethod
    def _drop_oc_notices(err: str) -> str:
        """Remove oc's informational stderr lines (see OC_STDERR_NOTICE), keeping everything else."""
        return "".join(line for line in err.splitlines(keepends=True) if not OC_STDERR_NOTICE.match(line))

    @staticmethod
    def _parse_grep(grep: str) -> tuple[str, str]:
        """Split a run_oc_command grep value into (grep flags, pattern).

        Leading space-separated tokens like "-v" or "-iv" are flags; the rest is the pattern.

        Raises:
            ValueError: If a flag is not in GREP_ALLOWED_FLAGS, or the pattern is empty or contains a NUL byte
        """
        if "\0" in grep:
            # Popen would reject it only after oc has started
            raise ValueError("grep pattern must not contain a NUL byte")
        # -a: a NUL byte in oc's output must not make grep treat it as binary and hide the matching lines
        flags = "Ea"
        pattern = grep
        while match := re.match(r"-([a-zA-Z]+) ", pattern):
            unknown = sorted(set(match.group(1)) - GREP_ALLOWED_FLAGS)
            if unknown:
                raise ValueError(
                    f"grep flag(s) {', '.join('-' + f for f in unknown)} not allowed; "
                    f"allowed: {', '.join('-' + f for f in sorted(GREP_ALLOWED_FLAGS))}"
                )
            flags += "".join(f for f in match.group(1) if f not in flags)
            pattern = pattern[match.end() :]
        if not pattern:
            raise ValueError("grep pattern must not be empty")
        return f"-{flags}", pattern

    def _popen(self, cmd: list[str], cmd_str: str, **kwargs: Any) -> subprocess.Popen:
        """Start a process, marking the operator if it failed because a process could not be created."""
        try:
            return subprocess.Popen(cmd, **kwargs)
        except OSError as e:
            if is_resource_limit_exception(e):
                self.operator._mark_resource_limit(cmd_str, str(e))
            raise

    def _run_oc_piped_to_grep(self, oc_cmd: list[str], grep_cmd: list[str], timeout: int, cmd_str: str) -> tuple:
        """Run `oc ... | grep ...` without a shell, so only matching lines are ever read into memory.

        Returns:
            Tuple of (oc return_code, grep stdout, oc stderr)
        """
        deadline = time.monotonic() + timeout
        # oc's stderr goes to a file, so a full stderr pipe can't block oc while only grep's stdout is read
        with tempfile.TemporaryFile() as oc_stderr:
            oc_proc = self._popen(oc_cmd, cmd_str, stdout=subprocess.PIPE, stderr=oc_stderr)
            oc_stdout = oc_proc.stdout
            assert oc_stdout is not None
            try:
                grep_proc = self._popen(
                    grep_cmd,
                    cmd_str,
                    stdin=oc_stdout,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    errors="replace",
                )
            except BaseException:
                oc_proc.kill()
                oc_proc.wait()
                raise
            finally:
                # Only grep may hold oc's stdout, so oc gets SIGPIPE if grep exits early
                oc_stdout.close()

            try:
                out, grep_err = grep_proc.communicate(timeout=timeout)
                # grep exits 0 on a match and 1 on none; anything else, including a signal, is a failure
                grep_failed = grep_proc.returncode not in (0, 1)
                if grep_failed:
                    # oc may be a quiet `oc logs -f` that would otherwise run until the timeout
                    oc_proc.kill()
                    rc = oc_proc.wait()
                else:
                    rc = oc_proc.wait(timeout=max(deadline - time.monotonic(), 0))
            except BaseException as e:
                # Also on KeyboardInterrupt, so a quiet oc and grep are not left running
                for proc in (oc_proc, grep_proc):
                    proc.kill()
                    proc.wait()
                for pipe in (grep_proc.stdout, grep_proc.stderr):
                    if pipe:
                        pipe.close()
                if isinstance(e, subprocess.TimeoutExpired):
                    raise UnExpectedSystemOutput(
                        ip=self.operator.get_host_ip(),
                        cmd=cmd_str,
                        output="",
                        message=f"Command timed out after {timeout} seconds",
                    ) from e
                raise

            oc_stderr.seek(0)
            err = oc_stderr.read().decode(errors="replace")

        if grep_failed:
            raise UnExpectedSystemOutput(
                ip=self.operator.get_host_ip(),
                cmd=cmd_str,
                output=grep_err + err,
                message=f"grep exited with code {grep_proc.returncode}",
            )
        return rc, out, err

    def get_all_pods(self, all_namespaces: bool = True, namespace: str = None, timeout: int = 45) -> list:
        """
        Get all pods using oc get pods.

        Args:
            all_namespaces: Get pods from all namespaces (default: True)
            namespace: Specific namespace to query (overrides all_namespaces if provided)
            timeout: Timeout in seconds (default: 45)

        Returns:
            List of pod objects (from openshift_client)
        """
        if namespace:
            return self.select_resources("pod", namespace=namespace, timeout=timeout)
        else:
            return self.select_resources("pod", all_namespaces=all_namespaces, timeout=timeout)

    def get_all_nodes(self, timeout: int = 45) -> list:
        """
        Get all nodes using oc get nodes.

        Args:
            timeout: Timeout in seconds (default: 45)

        Returns:
            List of node objects (from openshift_client)
        """
        return self.select_resources("node", timeout=timeout)

    def get_all_namespaces(self, timeout: int = 45) -> list:
        """
        Get all namespaces using oc get namespaces.

        Args:
            timeout: Timeout in seconds (default: 45)

        Returns:
            List of namespace objects (from openshift_client)
        """
        return self.select_resources("namespace", timeout=timeout)

    def get_all_deployments(self, namespace: str = None, timeout: int = 45) -> list:
        """
        Get all deployments using oc get deployments.

        Args:
            namespace: Specific namespace to query. If None, gets deployments from all namespaces.
            timeout: Timeout in seconds (default: 45)

        Returns:
            List of deployment objects (from openshift_client)
        """
        if namespace:
            return self.select_resources("deployment", namespace=namespace, timeout=timeout)
        else:
            return self.select_resources("deployment", all_namespaces=True, timeout=timeout)

    def get_all_statefulsets(self, namespace: str = None, timeout: int = 45) -> list:
        """
        Get all statefulsets using oc get statefulsets.

        Args:
            namespace: Specific namespace to query. If None, gets statefulsets from all namespaces.
            timeout: Timeout in seconds (default: 45)

        Returns:
            List of statefulset objects (from openshift_client)
        """
        if namespace:
            return self.select_resources("statefulset", namespace=namespace, timeout=timeout)
        else:
            return self.select_resources("statefulset", all_namespaces=True, timeout=timeout)

    def get_pod_status(self, pod):
        """
        Get pod status information for validation.

        Args:
            pod: Pod object from openshift_client

        Returns:
            Dictionary with pod status information, or None if pod should be skipped (e.g., completed jobs).
            Dictionary contains:
                - name: Pod name
                - phase: Pod phase (Running, Pending, Failed, etc.)
                - all_containers_ready: True if all containers are ready
                - status_message: Human-readable status message
        """
        pod_data = pod.as_dict()
        pod_name = pod_data["metadata"]["name"]
        status_dict = pod_data.get("status", {})
        phase = status_dict.get("phase", "Unknown")

        # Skip completed jobs as their phase is "Succeeded" and they are not expected to be running
        if phase == "Succeeded":
            return None

        # Check if all containers are ready
        container_statuses = status_dict.get("containerStatuses", [])
        all_ready = all(c.get("ready", False) for c in container_statuses)

        # Build status message
        if phase != "Running":
            status_message = f"{pod_name} - Phase: {phase}"
        elif not all_ready:
            status_message = f"{pod_name} - {phase}, Not all containers ready"
        else:
            status_message = f"{pod_name} - Ready"

        return {
            "name": pod_name,
            "phase": phase,
            "all_containers_ready": phase == "Running" and all_ready,
            "status_message": status_message,
        }

    def is_any_pod_ready(self, namespace: str, labels: dict) -> bool:
        """Return True if at least one pod matching labels is Running with all containers ready."""
        pods = self.get_pods(namespace=namespace, labels=labels)
        return any((s := self.get_pod_status(pod)) is not None and s["all_containers_ready"] for pod in pods)

    def get_operator_subscriptions(self, namespace: Optional[str] = None) -> dict:
        """Fetch operator Subscription resources from the cluster.

        Args:
            namespace: Optional namespace to query. Defaults to --all-namespaces.

        Returns:
            Parsed JSON dict of the subscriptions response.

        Raises:
            UnExpectedSystemOutput: If the command fails or JSON output cannot be parsed.
        """
        if namespace:
            args = ["subscriptions.operators.coreos.com", "-n", namespace, "-o", "json"]
            cmd_desc = f"oc get subscriptions.operators.coreos.com -n {namespace} -o json"
        else:
            args = ["subscriptions.operators.coreos.com", "--all-namespaces", "-o", "json"]
            cmd_desc = "oc get subscriptions.operators.coreos.com --all-namespaces -o json"

        _, subscriptions_output, _ = self.run_oc_command("get", args, timeout=45)

        return parse_json(subscriptions_output, cmd_desc, self.operator.get_host_ip())
