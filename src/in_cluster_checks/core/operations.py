"""
Base classes for healthcheck operations.

Adapted from support/HealthChecks/HealthCheckCommon/operations.py
Simplified for OpenShift use case.
"""

import abc
import logging
import threading
from typing import Any

from in_cluster_checks import global_config
from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.process_limits import is_resource_limit_error
from in_cluster_checks.utils.enums import Objectives
from in_cluster_checks.utils.file_utils import FileUtils
from in_cluster_checks.utils.oc_api_utils import OcApiUtils
from in_cluster_checks.utils.safe_cmd_string import SafeCmdString


class Operator:
    """
    Base class for all operations that run commands on nodes or containers.

    Provides common functionality for command execution, output handling,
    documentation enforcement, and command logging for flows (validations,
    data collectors, etc.).
    """

    TIMEOUT_EXIT_CODE = 124
    TIMEOUT_KILL_EXIT_CODE = 137
    TIMEOUT_BEFORE_KILL = 60

    # Class variable: Define where this operation should run
    # e.g., [Objectives.ALL_NODES], [Objectives.ICE_CONTAINER], etc.
    objective_hosts = []

    unique_name: str | None = None

    # Thread-safe debug output lock (prevents interleaved output in parallel execution)
    _debug_lock = threading.RLock()

    def __init__(self, host_executor):
        """
        Initialize operator with a host executor.

        Args:
            host_executor: NodeExecutor or ContainerExecutor instance
        """
        self._host_executor = host_executor
        self.logger = logging.getLogger(__name__)
        self.set_initial_values()
        self._enforce_have_document()

        # Verify objective_hosts is defined
        if not self.__class__.objective_hosts:
            raise ValueError(
                f"objective_hosts not defined for {self.__class__.__name__}. " "Please define as class variable."
            )

        self.file_utils = FileUtils(self)

    def get_host_ip(self) -> str:
        """Get IP address of the host this operator is running on."""
        return self._host_executor.ip

    def get_host_name(self) -> str:
        """Get name of the host this operator is running on."""
        return self._host_executor.host_name

    def get_node_labels(self) -> str:
        """Get node role labels (e.g., 'control-plane,worker')."""
        return self._host_executor.node_labels

    def _debug_log(self, message: str):
        """Print debug message when --debug-rule is active."""
        if global_config.debug_rule_flag:
            print(f"\n[DEBUG] [{self.get_host_name()}] {message}", flush=True)

    def run_cmd(
        self,
        cmd: SafeCmdString,
        timeout: int = 120,
        add_bash_timeout: bool = False,
        hosts_cached_pool: dict | None = None,
    ) -> tuple:
        """
        Run command on host/container and log it.

        Args:
            cmd: SafeCmdString object with command to execute
            timeout: Timeout in seconds (default: 120)
            add_bash_timeout: If True, wraps command with bash timeout command for guaranteed termination
            hosts_cached_pool: Optional dict for caching command outputs per host.
                When provided, results are cached by (hostname, cmd) and reused on subsequent calls.
                The caller owns the dict and is responsible for clearing it.

        Returns:
            Tuple of (return_code, stdout, stderr)
        """
        if hosts_cached_pool is not None and not isinstance(hosts_cached_pool, dict):
            raise TypeError(f"hosts_cached_pool must be a dict or None, got {type(hosts_cached_pool).__name__}")
        if not isinstance(add_bash_timeout, bool):
            raise TypeError(f"add_bash_timeout must be a bool, got {type(add_bash_timeout).__name__}")

        if hosts_cached_pool is not None:
            return self._run_cmd_use_cached(cmd, hosts_cached_pool, timeout, add_bash_timeout)

        self._add_cmd_to_log(cmd)

        # Execute command (parallelized, no lock)
        return_code, out, err = self._host_executor.execute_cmd(cmd, timeout, add_bash_timeout=add_bash_timeout)
        self._note_resource_limit(cmd, return_code, err)

        # In debug mode, print results with lock to prevent output interleaving
        if global_config.debug_rule_flag:
            with self._debug_lock:
                self._debug_log(f"Executing: {cmd}")
                self._debug_log(f"Return code: {return_code}")
                if out:
                    self._debug_log(f"STDOUT:\n{out}")
                if err:
                    self._debug_log(f"STDERR:\n{err}")
                print("=" * 60, flush=True)

        return return_code, out, err

    def _run_cmd_use_cached(
        self, cmd: SafeCmdString, cached_pool: dict, timeout: int = 120, add_bash_timeout: bool = False
    ) -> tuple:
        """
        Run command with caching to avoid duplicate executions across collectors.

        Args:
            cmd: Command to execute
            cached_pool: Dictionary for storing cached results, keyed by hostname -> cmd_string
            timeout: Command timeout in seconds
            add_bash_timeout: If True, wraps command with bash timeout

        Returns:
            Tuple of (return_code, stdout, stderr)
        """
        hostname = self.get_host_name()
        cmd_str = str(cmd)

        if cached_pool.get(hostname, {}).get(cmd_str):
            return_code, out, err = cached_pool[hostname][cmd_str]
            self._note_resource_limit(cmd, return_code, err)
            return return_code, out, err

        cached_pool[hostname] = cached_pool.get(hostname, {})
        res = self.run_cmd(cmd, timeout, hosts_cached_pool=None, add_bash_timeout=add_bash_timeout)
        cached_pool[hostname][cmd_str] = res

        return res

    def get_output_from_run_cmd(
        self, cmd: SafeCmdString, timeout: int = 30, message: str | None = None, hosts_cached_pool: dict | None = None
    ) -> str:
        """
        Run command, log it, and return stdout if successful.

        Args:
            cmd: SafeCmdString object with command to execute
            timeout: Timeout in seconds (default: 30)
            message: Optional custom error message
            hosts_cached_pool: Optional dict for caching command outputs per host.

        Returns:
            stdout from command (stripped)

        Raises:
            UnExpectedSystemOutput: If command fails (non-zero exit code)
        """
        rc, out, err = self.run_cmd(cmd, timeout, hosts_cached_pool=hosts_cached_pool)

        if rc != 0:
            error_message = message if message else "Unexpected output (exit code: {})".format(rc)
            raise UnExpectedSystemOutput(ip=self.get_host_ip(), cmd=cmd, output=out + err, message=error_message)

        return out.strip()

    def build_cmd_error_message(self, base_msg: str, stdout: str = "", stderr: str = "") -> str:
        """
        Build a formatted error message for failed commands.

        Appends stderr and stdout to the base error message in a consistent format.
        Use this when a command fails and you want to include the command output in the error.

        Args:
            base_msg: Base error message describing what failed
            stdout: Command stdout (if any)
            stderr: Command stderr (if any)

        Returns:
            Formatted error message with stderr/stdout appended
        """
        error_msg = base_msg
        if stderr:
            error_msg += f"\nError: {stderr}"
        if stdout:
            error_msg += f"\nOutput: {stdout}"
        return error_msg

    def run_cmd_return_is_successful(self, cmd: SafeCmdString, timeout: int = 30) -> bool:
        """
        Run command and return True if successful (exit code 0).

        Args:
            cmd: Command to execute
            timeout: Timeout in seconds

        Returns:
            True if command succeeded, False otherwise
        """
        return_code, _, _ = self.run_cmd(cmd, timeout)
        return return_code == 0

    def run_and_get_the_nth_field(self, cmd: SafeCmdString, n: int, separator: str = None, timeout: int = 30) -> str:
        """
        Run command and extract the n-th field from output.

        Args:
            cmd: Command to execute
            n: Field number to extract (1-indexed)
            separator: Field separator (default: whitespace)
            timeout: Timeout in seconds

        Returns:
            The n-th field from command output

        Raises:
            Exception: If command fails or field extraction fails
        """
        out = self.get_output_from_run_cmd(cmd, timeout)
        return self._get_the_nth_field(out, n, separator)

    @staticmethod
    def _get_the_nth_field(text: str, n: int, separator: str = None) -> str:
        """
        Extract the n-th field from text.

        Args:
            text: Input text
            n: Field number to extract (1-indexed)
            separator: Field separator (default: whitespace)

        Returns:
            The n-th field from text
        """
        if separator:
            fields = text.split(separator)
        else:
            fields = text.split()

        if n < 1 or n > len(fields):
            raise IndexError(f"Field {n} not found in text (has {len(fields)} fields)")

        return fields[n - 1]

    def set_initial_values(self):
        """Initialize operation metadata fields."""
        self._bash_cmd_lines = []
        self._rule_log = []
        self._details = ""
        # A process or thread could not be created, so the result may be based on incomplete data
        self.resource_limit_error = False

    def _add_cmd_to_log(self, cmd: str | SafeCmdString):
        """Add command to bash_cmd_lines for tracking."""
        self._bash_cmd_lines.append(str(cmd))

    def _mark_resource_limit(self, cmd: str | SafeCmdString, error: str):
        """Mark the result as affected by the process/thread limit, keeping its status, and log the error."""
        self.resource_limit_error = True
        # Only the line with the error: a Go program that cannot create a thread also prints all its stacks
        lines = error.strip().splitlines()
        error_line = next((line for line in lines if is_resource_limit_error(line)), lines[0] if lines else "")
        self._rule_log.append(f"A process or thread could not be created for: {cmd}\n{error_line.strip()[:300]}")

    def _note_resource_limit(self, cmd: str | SafeCmdString, return_code: int, err: str):
        """Mark the result if a command failed because a process or thread could not be created.

        The command's result is returned to the caller unchanged, so the rule keeps deciding its status;
        e.g. our local oc exits with code 2 and "pthread_create failed" when it cannot start its threads.
        """
        if return_code != 0 and is_resource_limit_error(err or ""):
            self._mark_resource_limit(cmd, err)

    def _collect_cmd_info(self, cmd: str, out: str, err: str, max_line: int = 50, max_chars_in_line: int = 1000):
        """
        Log command execution details to rule_log.

        Args:
            cmd: Command that was executed
            out: Command stdout
            err: Command stderr
            max_line: Maximum lines to log from output
            max_chars_in_line: Maximum characters per line
        """
        self._rule_log.append(f"Running command: '{cmd}'")

        out_lines = out.splitlines()
        if len(out_lines) > max_line:
            num_of_loops = max_line
            self._rule_log.append(
                f"Command output is too long. Printing first {max_line} rows - "
                "run the command manually to get full output"
            )
        else:
            num_of_loops = len(out_lines)

        if num_of_loops == 1:
            self._rule_log.append(f"Command output: {out}")
        elif num_of_loops > 0:
            self._rule_log.append("Command output:")
            for i in range(0, num_of_loops):
                if len(out_lines[i]) < max_chars_in_line:
                    self._rule_log.append(f"{out_lines[i]}.")
                else:
                    self._rule_log.append("Command output is too long - will print part of the output:")
                    self._rule_log.append(f"{out_lines[i][0:max_chars_in_line]}.")

        if err:
            self._rule_log.append(f"Command error: {err}")

        self._rule_log.append("=" * 48)

    def add_to_rule_log(self, log_entry: str):
        """
        Add an entry to the rule log.

        Args:
            log_entry: Log message to add
        """
        self._rule_log.append(log_entry)

    def _enforce_have_document(self):
        """Verify that documentation fields were set as class variables."""
        if not hasattr(self.__class__, "title") or not self.__class__.title:
            raise ValueError(
                f"title not defined as class variable for {self.__class__.__name__}. "
                f"Add: title = 'Your validator description'"
            )
        if not self.unique_name:
            raise ValueError(
                f"unique_name not set for {self.__class__.__name__}. "
                f"Add as class variable: unique_name = 'your_unique_name'"
            )

    def get_unique_name(self) -> str | None:
        """Get unique operation name (accessible as class or instance attribute)."""
        return self.unique_name

    def get_implication_tags(self) -> list:
        """Get implication tags (HC-style interface)."""
        return getattr(self, "_implication_tags", [])

    def get_blocking_tags(self) -> list:
        """Get blocking tags (HC-style interface)."""
        return getattr(self, "_blocking_tags", [])

    def get_bash_cmd_lines(self) -> list:
        """Get list of commands executed (HC-style interface)."""
        return self._bash_cmd_lines

    def get_rule_log(self) -> list:
        """Get validation execution log (HC-style interface)."""
        return self._rule_log

    def get_host_roles(self) -> list:
        """Get roles of the host this operator is running on (HC-style interface)."""
        roles = getattr(self._host_executor, "roles", [])
        return list(roles) if roles else []

    def get_documentation_link(self) -> str:
        """Get documentation link for this operation (HC-style interface)."""
        return getattr(self, "_documentation_link", "")

    def is_clean_cmd_info(self) -> bool:
        """
        Whether to filter sensitive command info from output (HC-style interface).

        Returns False by default (show full output).
        Subclasses can override to return True for operations handling sensitive data.
        """
        return getattr(self, "_is_clean_cmd_info", False)


class DataCollector(Operator):
    """
    Base class for data collectors.

    Data collectors gather information from nodes/containers without
    validating anything. They can be used by validators for comparison
    or analysis.

    A collector must not run other collectors: only rules call run_data_collector().

    Important: Data collectors do NOT support many-to-many relationships.
    Supported patterns:
    - one-to-one: ONE_MASTER -> ONE_WORKER (both single types)
    - many-to-one: ALL_NODES -> ONE_MASTER (source is multi, target is single) [CACHED]
    - one-to-many: ONE_MASTER -> ALL_NODES (source is single, target is multi)

    NOT supported:
    - many-to-many: ALL_NODES -> ALL_WORKERS (both are multi)

    The validation is enforced in Rule.run_data_collector() before execution.

    Cache Implementation:
    - Cache is ONLY used for many-to-one relationships
    - When multiple source nodes collect from same target, data is cached
      to avoid redundant collection operations
    - Uses class-level threadLock for thread-safe access to cache
    - Cache is managed by ParallelRunner.run_DataCollector_many_to_one()
    - For one-to-one and one-to-many, collectors run independently without cache
    """

    objective_hosts = []
    threadLock = threading.RLock()  # HC-style: Thread-safe access for many-to-one cache
    raise_collection_errors = True  # Raise exception if collection fails on all hosts

    def __init__(self, host_executor=None):
        """
        Initialize data collector.

        Args:
            host_executor: NodeExecutor or ContainerExecutor instance (optional for abstract usage)

        Raises:
            ValueError: If trying to use objective_hosts=[Objectives.ORCHESTRATOR]
                       (use OrchestratorDataCollector instead)
        """
        if host_executor:
            super().__init__(host_executor)
        else:
            # Allow initialization without executor for class-level operations
            self._host_executor = None
            self.logger = logging.getLogger(__name__)
        self._host_exceptions_dict = {}

        # Validate objective_hosts (can be overridden by subclasses)
        self._validate_objective_hosts()

    def _validate_objective_hosts(self):
        """
        Validate objective_hosts configuration.

        Regular DataCollector cannot use ORCHESTRATOR objective.
        OrchestratorDataCollector overrides this to skip validation.
        """
        if Objectives.ORCHESTRATOR in self.objective_hosts:
            raise ValueError(
                f"{self.__class__.__name__} cannot use objective_hosts=[Objectives.ORCHESTRATOR]. "
                f"Use OrchestratorDataCollector instead for cluster API access."
            )

    def _add_cmd_to_log(self, cmd: str | SafeCmdString):
        """Add command to bash_cmd_lines with node prefix for data collectors."""
        node_name = self.get_host_name()
        prefixed_cmd = f"[{node_name}] {str(cmd)}"
        self._bash_cmd_lines.append(prefixed_cmd)

    def add_to_rule_log(self, log_entry: str):
        """Add log entry with node prefix for data collectors."""
        node_name = self.get_host_name()
        prefixed_log = f"[{node_name}] {log_entry}"
        self._rule_log.append(prefixed_log)

    def _enforce_have_document(self):
        """Data collectors don't require full documentation."""
        pass

    def set_document(self):
        """Data collectors don't require documentation (optional)."""
        pass

    @abc.abstractmethod
    def collect_data(self, **kwargs) -> Any:
        """
        Collect data from host/container.

        Must be implemented by subclasses.

        Args:
            **kwargs: Collector-specific arguments

        Returns:
            Collected data (type depends on collector)

        Example:
            def collect_data(self, **kwargs):
                output = self.get_output_from_run_cmd("nmcli conn show bond0")
                dns_servers = self._parse_dns(output)
                return dns_servers
        """
        raise NotImplementedError(f"collect_data() must be implemented in {self.__class__.__name__}")

    @classmethod
    def format_exception_for_logging(cls, e: Exception) -> str:
        """
        Format exception with type and full message with proper indentation.

        Args:
            e: The exception to format

        Returns:
            Formatted exception string with type on first line, details indented
        """
        exc_type = type(e).__name__
        exc_msg = str(e).strip()  # Full exception message, stripped of leading/trailing whitespace

        if exc_msg:
            # Put type on first line, then indent the details
            lines = [f"{exc_type}:"]
            for line in exc_msg.split("\n"):
                lines.append(f"     {line}")  # 5 spaces to align with indent hierarchy
            return "\n".join(lines)
        else:
            return exc_type


class OrchestratorDataCollector(DataCollector):
    """
    DataCollector with OpenShift cluster API access.

    Parallel to OrchestratorRule - provides oc API methods for DataCollectors
    that need to query cluster resources (pods, nodes, CRs, etc.).

    MUST be used for DataCollectors with objective_hosts = [Objectives.ORCHESTRATOR].
    Regular DataCollector will raise ValueError if ORCHESTRATOR objective is used.

    Usage:
        class MyCollector(OrchestratorDataCollector):
            objective_hosts = [Objectives.ORCHESTRATOR]

            def collect_data(self):
                network_obj = self.oc_api.select_single_resource("network.operator/cluster")
                if not network_obj:
                    return None
                return network_obj.model.spec.defaultNetwork.type
    """

    objective_hosts = [Objectives.ORCHESTRATOR]

    def __init__(self, host_executor=None):
        """
        Initialize with oc_api helper.

        Args:
            host_executor: OrchestratorExecutor instance (optional for abstract usage)

        Note: Validation of ORCHESTRATOR objective is skipped via _validate_objective_hosts() override.
        """
        # Call parent init (validation is skipped by our override)
        DataCollector.__init__(self, host_executor)

        # Add cluster API access helper
        self.oc_api = OcApiUtils(self)

    def _validate_objective_hosts(self):
        """Override to skip ORCHESTRATOR validation - this class is designed for it."""
        pass

    def run_cmd(
        self,
        cmd: SafeCmdString,
        timeout: int = 120,
        add_bash_timeout: bool = False,
        hosts_cached_pool: dict | None = None,
    ) -> tuple:
        """
        Not available for OrchestratorDataCollector - use oc_api methods instead.

        OrchestratorDataCollector runs in orchestrator context and doesn't execute on nodes.
        To run commands in pods, use self.oc_api.run_rsh_cmd(namespace, pod, command).

        Args:
            cmd: Command (not used)
            timeout: Timeout (not used)
            add_bash_timeout: Not used
            hosts_cached_pool: Not used

        Raises:
            NotImplementedError: Always raised with guidance
        """
        raise NotImplementedError(
            f"run_cmd('{cmd}', timeout={timeout}) is not available for "
            f"OrchestratorDataCollector ({self.__class__.__name__}). "
            f"Use self.oc_api.run_oc_command(command, args) for oc commands, "
            f"or self.oc_api.run_rsh_cmd(namespace, pod, command) for commands in pods."
        )
