"""
Node executor for running healthcheck commands.

Provides execution environment for healthcheck validations:
- NodeExecutor: Runs commands on cluster nodes via persistent debug pods

Adapted from support OpenshiftHostExecutor.
Uses openshift_client library for pod management and command execution.
"""

import atexit
import json
import logging
import threading
import time
import uuid
from contextlib import contextmanager

try:
    import openshift_client as oc
except ImportError:
    # Will be handled at runtime if NodeExecutor is used
    oc = None

from in_cluster_checks.core.exceptions import HostNotReachable
from in_cluster_checks.utils.enums import ORCHESTRATOR_HOST_IP, ORCHESTRATOR_HOST_NAME, Objectives
from in_cluster_checks.utils.safe_cmd_string import SafeCmdString

POD_NOT_FOUND_ERROR = "Error from server (NotFound)"


def _add_bash_timeout(cmd: str, timeout: int, timeout_kill_after_seconds: int = 60) -> str:
    """Wrap command with bash timeout command for guaranteed termination."""
    timeout_prefix = f"timeout --kill-after={timeout_kill_after_seconds}s {timeout}s"
    # Handle sudo commands specially
    if cmd.startswith("sudo "):
        return f"sudo {timeout_prefix} {cmd[5:]}"
    return f"{timeout_prefix} {cmd}"


def _configure_oc_logging():
    """
    Configure openshift_client logging based on OpenShift's debug mode.

    The openshift_client library can produce verbose output when commands fail.
    This function sets the appropriate logging level based on whether we're in debug mode.
    In non-debug mode: Set to ERROR to suppress verbose error dumps
    In debug mode: Set to DEBUG to show all details for troubleshooting
    """
    # Check if we're in debug mode by examining the root logger's effective level
    root_logger = logging.getLogger()
    is_debug = root_logger.getEffectiveLevel() <= logging.DEBUG

    # Configure openshift_client logger
    oc_logger = logging.getLogger("openshift_client")
    if is_debug:
        oc_logger.setLevel(logging.DEBUG)
    else:
        # Suppress verbose error output in non-debug mode
        oc_logger.setLevel(logging.ERROR)


@contextmanager
def suppress_oc_logging():
    """
    Context manager to temporarily silence openshift_client logging.

    Used during prerequisite checks to prevent verbose error logs when
    commands are expected to fail (e.g., checking if tools are installed).

    Example:
        with suppress_oc_logging():
            # Commands here won't trigger verbose oc logging
            rc, out, err = executor.execute_cmd("which ipmitool")
    """
    oc_logger = logging.getLogger("openshift_client")
    original_level = oc_logger.level

    try:
        # Temporarily raise log level to CRITICAL to suppress all output
        oc_logger.setLevel(logging.CRITICAL)
        yield
    finally:
        # Restore original log level
        oc_logger.setLevel(original_level)


class NodeExecutor:
    """
    Execute commands on OpenShift cluster nodes using persistent debug pods.

    Creates a debug pod on the node (using `oc debug node/<name>`) and
    reuses it for multiple command executions via `oc rsh`.

    Based on support's OpenshiftHostExecutor.
    """

    # Default pod timeout: 4 hours (prevents orphaned pods from Ctrl+C interruptions)
    DEFAULT_POD_TIMEOUT_HOURS = 4
    CONNECT_TIMEOUT_SECONDS = 60 * 3
    POD_START_WAIT_SECONDS = 5

    def __init__(
        self,
        node_name: str,
        node_ip: str,
        roles: list = None,
        node_labels: str = "",
        namespace: str = "default",
    ):
        """
        Initialize node executor.

        Args:
            node_name: Name of the OpenShift node
            node_ip: IP address of the node
            roles: List of Objectives (roles) for this node (e.g., [Objectives.MASTERS, Objectives.ALL_NODES])
            node_labels: String with node role labels (e.g., "master,worker" or "control-plane")
            namespace: Namespace to create debug pod in
        """
        if oc is None:
            raise ImportError("openshift_client library is required for NodeExecutor")

        # Configure openshift_client logging based on debug mode
        _configure_oc_logging()

        self.node_name = node_name
        self.ip = node_ip
        self.host_name = node_name
        self.roles = roles if roles is not None else []
        self.node_labels = node_labels
        self.namespace = namespace
        self.logger = logging.getLogger(__name__)
        self.is_local = False
        self.is_connected = False
        self._pod_id: str | None = None
        # Old pods that reconnect() could not delete; close_connection() tries again
        self._undeleted_pod_ids: list[str] = []
        self._connection_error_details = ""
        self._connect_failed = False
        # Set by close_connection(): from then on no debug pod is created, so a worker that is still
        # running after the run's cleanup cannot leave a new pod behind
        self._closed = False
        self._threadLock = threading.Lock()

    def connect(self):
        """
        Create persistent debug pod on the node.

        This creates a debug pod that will be reused for all commands.
        The pod is automatically deleted when the executor is destroyed.
        """
        if self.is_connected or self.is_local:
            return
        self._raise_if_closed()

        self._generate_debug_pod()

        pod_id = self._pod_id
        if pod_id:
            self.is_connected = True
        # close_connection() does not take _threadLock, so it may have run while the pod was created:
        # it either missed the new pod or already deleted it. Set is_connected before this check, so a
        # close_connection() that runs after it always leaves the executor disconnected.
        if self._closed:
            self.is_connected = False
            if not self._delete_pod():
                # _delete_pod() kept the pod name: try again at exit
                atexit.register(self.close_connection)
            self.logger.info(
                f"Debug pod for node {self.node_name} not kept: the cleanup ran while it was being created"
            )
            self._raise_if_closed()

        if pod_id:
            if self._connect_failed:
                # The connect summary counted this node as failed; say that it is checked after all
                self.logger.info(f"Connected to {self.node_name} on retry: debug pod {pod_id}")
                self._connect_failed = False
            else:
                self.logger.info(f"Debug pod created for node {self.node_name}: {pod_id}")
            # Register cleanup handler
            atexit.register(self.close_connection)
        else:
            self._connect_failed = True
            self.logger.error(f"Failed to create debug pod for {self.node_name}: {self._connection_error_details}")
            raise HostNotReachable(
                self.node_name, "Cannot create oc debug pod to the node", details=self._connection_error_details
            )

    def _generate_debug_pod(self):
        """
        Generate and create the debug pod using openshift_client.

        Adapted from support's generate_debug_pod method.
        """
        # Generate unique pod ID
        pod_id = f"{self.node_name}-debug-{uuid.uuid4().hex[:8]}"

        try:
            with oc.timeout(self.CONNECT_TIMEOUT_SECONDS):
                # Get debug pod spec using `oc debug` - explicitly specify namespace
                result = oc.invoke("debug", [f"node/{self.node_name}", "-o", "json", f"--namespace={self.namespace}"])
                json_pod = json.loads(result.out())

                # Modify pod metadata
                json_pod["metadata"]["name"] = pod_id
                json_pod["metadata"]["namespace"] = self.namespace

                # Add label to identify pods created by in-cluster-checks
                if "labels" not in json_pod["metadata"]:
                    json_pod["metadata"]["labels"] = {}
                json_pod["metadata"]["labels"]["created-by"] = "in-cluster-checks"

                # Set activeDeadlineSeconds to auto-terminate pod after 4 hours
                # This prevents orphaned pods from running indefinitely if cleanup fails (e.g., Ctrl+C)
                json_pod["spec"]["activeDeadlineSeconds"] = self.DEFAULT_POD_TIMEOUT_HOURS * 3600

                # Create the pod
                oc.create(json.dumps(json_pod))

            # Keep the pod name as soon as the pod exists, so close_connection() can delete it
            # even if the wait below is interrupted (e.g. Ctrl+C)
            self._pod_id = pod_id

            # Wait for pod to be ready
            time.sleep(self.POD_START_WAIT_SECONDS)

            self.logger.debug(f"Created debug pod {pod_id} for node {self.node_name}")

        except Exception as e:
            self._connection_error_details = f"Exception creating debug pod: {str(e)}"
            self.logger.error(f"Failed to create debug pod for {self.node_name}: {e}")

    def _run_rsh_cmd(self, cmd: str, timeout: int = 120):
        """
        Run command in debug pod using `oc rsh`.

        Args:
            cmd: Command to execute (will be wrapped in chroot /host)
            timeout: Timeout in seconds

        Returns:
            Result object from openshift_client with .status(), .out(), .err() methods
        """
        with oc.timeout(timeout):
            with oc.project(self.namespace):
                result = oc.invoke(
                    "rsh",
                    cmd_args=[self._pod_id, "chroot", "/host", "bash", "-c", cmd],
                    auto_raise=False,  # Don't raise exception on non-zero exit codes
                )
        return result

    def execute_cmd(
        self,
        cmd: SafeCmdString,
        timeout: int = 120,
        get_not_ascii: bool = False,
        suppress_errors: bool = False,
        add_bash_timeout: bool = False,
    ) -> tuple:
        """
        Execute command on node using persistent debug pod.

        Args:
            cmd: SafeCmdString object with command to execute on the node
            timeout: Timeout in seconds (default: 120)
            get_not_ascii: Not used, kept for interface compatibility
            suppress_errors: If True, suppress verbose openshift_client error logging (used for prerequisite checks)
            add_bash_timeout: If True, wraps command with bash timeout for guaranteed termination

        Returns:
            Tuple of (return_code, stdout, stderr)

        Raises:
            TypeError: If cmd is not a SafeCmdString instance
        """
        # Enforce SafeCmdString usage to prevent shell injection
        if not isinstance(cmd, SafeCmdString):
            raise TypeError(
                f"execute_cmd() requires SafeCmdString, got {type(cmd).__name__}. "
                f"Use: SafeCmdString('cmd {{var}}').format(var=value)"
            )

        # Convert SafeCmdString to string
        cmd_str = str(cmd)

        if add_bash_timeout:
            cmd_str = _add_bash_timeout(cmd_str, timeout)

        with self._threadLock:
            if not self.is_connected:
                self.connect()

            if suppress_errors:
                with suppress_oc_logging():
                    return self._execute_cmd_internal(cmd_str, timeout)
            else:
                return self._execute_cmd_internal(cmd_str, timeout)

    def _execute_cmd_internal(self, cmd: str, timeout: int) -> tuple:
        """
        Internal method to execute command (extracted for suppress_errors context manager).

        Args:
            cmd: Command to execute on the node
            timeout: Timeout in seconds

        Returns:
            Tuple of (return_code, stdout, stderr)
        """
        # Execute command
        try:
            result = self._run_rsh_cmd(cmd, timeout)
            return result.status(), result.out(), result.err()

        except Exception as e:
            # Check if it's a pod-not-found error - try to reconnect
            error_str = str(e)
            if POD_NOT_FOUND_ERROR in error_str or "unable to upgrade connection" in error_str:
                self.logger.warning(f"Pod disappeared, attempting reconnect: {e}")
                self.reconnect()

                if not self.is_connected:
                    raise HostNotReachable(
                        self.node_name,
                        "Cannot execute command - debug pod not available after reconnect",
                        details=self._connection_error_details,
                    )

                # Retry command after reconnect
                result = self._run_rsh_cmd(cmd, timeout)
                return result.status(), result.out(), result.err()
            else:
                # Other exception (timeout, connection error, etc.) - re-raise
                raise

    def reconnect(self):
        """Reconnect to node by recreating debug pod (not after close_connection())."""
        self._raise_if_closed()
        old_pod_id = self._pod_id
        if not self._delete_pod() and old_pod_id:
            self._undeleted_pod_ids.append(old_pod_id)
        self.is_connected = False
        self._pod_id = None
        self.connect()

    def close_connection(self) -> bool:
        """Delete the debug pod and the old pods reconnect() could not delete, and create no new pod after
        it (connect() and reconnect() raise).

        The old pod names are taken with pop() and the failed ones put back with extend() (each atomic), not
        replaced by a filtered copy: overlapping calls (e.g. the atexit handler and a worker still in the
        cleanup after Ctrl+C) never delete the same old pod twice, and a name reconnect() appends meanwhile
        is not lost.

        Returns:
            False if a pod could not be deleted (the error is logged), True otherwise.
        """
        self._closed = True
        deleted = self._delete_pod()
        still_undeleted = []
        while True:
            try:
                # Not "while self._undeleted_pod_ids": another call may empty the list between check and pop
                pod_id = self._undeleted_pod_ids.pop()
            except IndexError:
                break
            if not self._delete_pod_by_name(pod_id):
                still_undeleted.append(pod_id)
        self._undeleted_pod_ids.extend(still_undeleted)
        return deleted and not still_undeleted

    def _raise_if_closed(self):
        if self._closed:
            raise HostNotReachable(self.node_name, "Disconnected: the debug pod was already deleted by the cleanup")

    def _delete_pod(self) -> bool:
        """Delete the current debug pod, if there is one.

        Returns:
            False if the pod could not be deleted (the error is logged), True otherwise.
        """
        try:
            if self.is_local or not self._pod_id:
                return True
            if not self._delete_pod_by_name(self._pod_id):
                # Keep the pod name, so a later close_connection() can try again
                return False
            self._pod_id = None
            return True
        finally:
            self.is_connected = False

    def _delete_pod_by_name(self, pod_id: str) -> bool:
        """Delete a debug pod of this node.

        Returns:
            False if the pod could not be deleted (the error is logged), True otherwise.
        """
        pods = []
        try:
            with oc.timeout(60):
                with oc.project(self.namespace):
                    pods = [pod for pod in oc.get_pods_by_node(self.node_name) if pod.name() == pod_id]
                    if pods:
                        # Force delete debug pods (they may be stuck/orphaned)
                        # Using grace_period=0 immediately removes from API server
                        oc.delete(pods[0], cmd_args=["--grace-period=0", "--force"])
        except Exception as e:
            if not (pods and POD_NOT_FOUND_ERROR in str(e)):
                self.logger.warning(f"Failed to delete debug pod {pod_id}: {e}")
                return False
            # Listed, then deleted by another cleanup (e.g. the atexit handler) before this delete ran
            pods = []
        if pods:
            self.logger.info(f"Deleted debug pod {pod_id} for node {self.node_name}")
        else:
            self.logger.info(f"Debug pod {pod_id} for node {self.node_name} was already deleted")
        return True

    def get_host_name(self) -> str:
        """Get node name."""
        return self.node_name

    def get_host_ip(self) -> str:
        """Get node IP address."""
        return self.ip

    def add_role(self, role: str):
        """
        Add a role to this executor.

        Used by factory to assign ONE_* roles to selected executors.

        Args:
            role: Role to add (e.g., Objectives.ONE_MASTER)
        """
        if role not in self.roles:
            self.roles.append(role)


class OrchestratorExecutor:
    """
    Executor for orchestrator-level operations running in Pendrive container.

    Not a real cluster node - represents the Pendrive container itself.
    Cannot run node commands - use run_oc_command() or run_rsh_cmd() for pod access.
    """

    def __init__(self):
        """Initialize orchestrator executor."""
        self.node_name = ORCHESTRATOR_HOST_NAME
        self.host_name = ORCHESTRATOR_HOST_NAME
        self.ip = ORCHESTRATOR_HOST_IP
        self.roles = [Objectives.ORCHESTRATOR]
        self.node_labels = ""  # No node labels (orchestrator is not a real node)
        self.is_local = True
        self.is_connected = True  # No connection needed
        self.logger = logging.getLogger(__name__)

    def connect(self):
        """No-op - orchestrator doesn't connect to anything."""
        pass

    def execute_cmd(self, cmd: SafeCmdString, timeout: int = 120, **kwargs) -> tuple:
        """
        Orchestrator cannot execute node commands.

        Raises:
            NotImplementedError: Always - use run_oc_command() or run_rsh_cmd() instead
        """
        raise NotImplementedError(
            f"execute_cmd('{cmd}') is not available for orchestrator-level operations. "
            "Orchestrator operations cannot run node commands. "
            "Use run_oc_command() to run oc commands, or run_rsh_cmd() to execute in pods."
        )

    def close_connection(self) -> bool:
        """No-op - no connection to close."""
        return True
