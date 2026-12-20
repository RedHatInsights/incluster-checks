"""
Parallel execution runner for rules and data collectors.

Adapted from support/HealthChecks/HealthCheckCommon/parallel_runner.py
Provides threading support for running rules across multiple hosts concurrently.
"""

import logging
import queue
import sys
import threading
import time
import traceback
from typing import Any, Callable, Dict, List

from in_cluster_checks import global_config
from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.process_limits import is_resource_limit_error, is_resource_limit_exception
from in_cluster_checks.core.rule_result import RuleResult
from in_cluster_checks.utils.enums import Objectives, Status


class ParallelRunner:
    """
    Parallel execution runner for rules and data collectors.

    Provides threading support to run operations concurrently across multiple hosts.
    """

    @staticmethod
    def run_bounded(
        instances: List[Any],
        target_func: Callable,
        *args,
        interrupt_wait_timeout: float | None = None,
        fallback_in_current_thread: bool = False,
        **kwargs,
    ):
        """
        Run target_func for each instance using at most global_config.max_workers daemon threads.

        All instances go into a queue first, then up to max_workers worker threads take
        instances from it until it is empty. Every call has its own queue and workers, so
        nested calls (a rule thread that runs data collectors) never wait on each other.

        If a worker thread cannot be started (for example the host or container limits
        processes/threads), the call continues with the workers already started. If not even
        one worker can be started, it re-raises the error from Thread.start(), or with
        fallback_in_current_thread=True (used for cleanup) runs all instances one by one in the
        calling thread.

        Args:
            instances: List of instances to process
            target_func: Function to call for each instance
            *args: Additional positional arguments to pass to target_func
            interrupt_wait_timeout: If set, when interrupted (e.g. Ctrl+C), take no new instances and
                wait up to this many seconds in total for the ones already running before re-raising.
                If None, re-raise right away.
            fallback_in_current_thread: If True, run the instances in the calling thread when no
                worker thread can be started, instead of raising
            **kwargs: Additional keyword arguments to pass to target_func

        Raises:
            ValueError: If global_config.max_workers is less than 1.
        """
        logger = logging.getLogger(__name__)
        global_config.validate_max_workers(global_config.max_workers)
        if not instances:
            return

        work: queue.SimpleQueue = queue.SimpleQueue()
        for instance in instances:
            work.put(instance)
        # Set on interrupt: workers take no new instances
        stop = threading.Event()
        # One event per worker, set when the worker exits. Waiting on these instead of
        # Thread.join(): on Python 3.12, a join() interrupted by Ctrl+C marks the thread as
        # finished, so a second join() returns while the thread is still running.
        finished: List[threading.Event] = []
        # One event per worker, set when its thread begins running. On interrupt, a worker whose
        # event is not set yet has taken no item and never will (it checks stop after setting it),
        # or its thread was never created (Ctrl+C inside start()), so it is not awaited.
        started: List[threading.Event] = []

        def worker(began: threading.Event, done: threading.Event):
            try:
                began.set()
                while not stop.is_set():
                    try:
                        instance = work.get_nowait()
                    except queue.Empty:
                        return
                    try:
                        target_func(instance, *args, **kwargs)
                    except KeyboardInterrupt:
                        raise  # only in the calling thread (fallback): let Ctrl+C stop it
                    except BaseException:
                        # Report it like an uncaught exception in a plain thread (as before; SystemExit
                        # is ignored there too), but keep the worker going so the remaining items run
                        threading.excepthook(threading.ExceptHookArgs((*sys.exc_info(), threading.current_thread())))
            finally:
                done.set()

        try:
            for _ in range(min(global_config.max_workers, len(instances))):
                began, done = threading.Event(), threading.Event()
                # Track the worker before start(): Ctrl+C can interrupt start() after the thread is running
                started.append(began)
                finished.append(done)
                try:
                    threading.Thread(
                        target=worker,
                        args=(began, done),
                        name=f"{getattr(target_func, '__name__', 'item')}-worker",
                        daemon=True,
                    ).start()
                except Exception as e:
                    started.pop()
                    finished.pop()
                    logger.warning(f"Could not start a new thread ({e}); continuing with {len(finished)} thread(s).")
                    if not finished and not fallback_in_current_thread:
                        raise
                    break

            if not finished:
                # Cleanup only: run every instance in this thread
                worker(threading.Event(), threading.Event())
            for done in finished:
                done.wait()
        except BaseException:
            stop.set()
            unfinished = [done for began, done in zip(started, finished) if began.is_set() and not done.is_set()]
            if interrupt_wait_timeout is not None and unfinished:
                # One shared deadline for all running items, in case an item hangs longer than its own timeouts
                logger.warning(f"Interrupted; waiting for {len(unfinished)} running item(s) to finish")
                deadline = time.monotonic() + interrupt_wait_timeout
                for done in unfinished:
                    if not done.wait(max(0.0, deadline - time.monotonic())):
                        logger.warning("Stopped waiting for running items: wait time limit reached")
                        break
            raise

    @staticmethod
    def run_in_parallel(instances: List[Any], target_func: Callable, *args, **kwargs):
        """
        Run target function in parallel for each instance using threading.

        Args:
            instances: List of instances to process
            target_func: Function to call for each instance
            *args: Additional positional arguments to pass to target_func
            **kwargs: Additional keyword arguments to pass to target_func
        """
        logger = logging.getLogger(__name__)

        if not instances:
            logger.debug("No instances to run")
            return

        ParallelRunner.run_bounded(instances, target_func, *args, **kwargs)

        logger.debug(f"Completed parallel execution of {len(instances)} instances")

    @staticmethod
    def run_data_collectors_in_parallel(collector_instances: List[Any], results_dict: Dict[str, Any], **kwargs):
        """
        Run data collectors in parallel and store results in results_dict (one-to-one mode).

        Args:
            collector_instances: List of data collector instances
            results_dict: Dictionary to store results {host_name: data}
            **kwargs: Arguments to pass to collect_data()
        """
        logger = logging.getLogger(__name__)

        if not collector_instances:
            logger.debug("No data collectors to run")
            return

        # Thread-safe lock for updating results_dict
        lock = threading.Lock()

        def collect_and_store(collector):
            """Collect data and store in results_dict (thread-safe)."""
            try:
                host_name = collector.get_host_name()
                data = collector.collect_data(**kwargs)

                with lock:
                    results_dict[host_name] = {
                        "data": data,
                        "resource_limit_error": ParallelRunner.has_resource_limit_error(collector),
                        "bash_cmd_lines": collector.get_bash_cmd_lines(),
                        "rule_log": collector.get_rule_log(),
                        "exception": None,
                    }
            except Exception as e:
                # Store exception in results (no logging per user request)
                with lock:
                    results_dict[host_name] = {
                        "data": None,
                        "bash_cmd_lines": collector.get_bash_cmd_lines(),
                        "rule_log": collector.get_rule_log(),
                        "exception": collector.format_exception_for_logging(e),
                        "resource_limit_error": ParallelRunner.has_resource_limit_error(collector)
                        or is_resource_limit_exception(e),
                    }

        # Run collectors in parallel
        ParallelRunner.run_in_parallel(collector_instances, collect_and_store)

        logger.debug(f"Completed parallel execution of {len(collector_instances)} data collectors")

    @staticmethod
    def run_domain_rules_on_all_hosts(rule_groups: List[List[Any]], printer):
        """
        Run all rules in a domain on all hosts (HC-style interface).

        This follows HC's ParallelRunner.run_validation_flows_on_all_host() pattern.

        Args:
            rule_groups: List of lists of rule instances grouped by rule class
                        [[OvsRule_node1, OvsRule_node2], [BondRule_node1, BondRule_node2]]
            printer: StructedPrinter instance for collecting results
        """
        logger = logging.getLogger(__name__)
        target = ParallelRunner.run_rule_on_one_host

        # Run each group of rules (all instances of one rule class) in parallel
        for rules_list in rule_groups:
            if rules_list:
                # Get rule name from first instance
                rule_name = rules_list[0].get_unique_name()
                is_enabled = rules_list[0].is_enabled_for_active_profile()
                if is_enabled:
                    # Run all instances of this rule in parallel
                    ParallelRunner.run_operator_on_all_hosts(rules_list, target, printer)

                    # Log completion after all nodes finish for this rule
                    logger.info(f"Completed rule '{rule_name}' on all applicable nodes")
                else:
                    logger.info(f"Rule '{rule_name}' is disabled for profile '{global_config.active_profile}'")

    @staticmethod
    def run_operator_on_all_hosts(operator_list: List[Any], target: Callable, printer, **kwargs):
        """
        Run operator function on all hosts in parallel.

        Follows HC's ParallelRunner.run_operator_on_all_hosts() pattern.

        Args:
            operator_list: List of operator instances (rules or data collectors)
            target: Target function to execute for each operator
            printer: Printer for collecting results
            **kwargs: Additional arguments to pass to target
        """
        ParallelRunner.run_target_in_parallel(operator_list, target, printer, **kwargs)
        return 0

    @staticmethod
    def run_target_in_parallel(operator_list: List[Any], target: Callable, *args, **kwargs):
        """
        Execute target function in parallel for all operators.

        Follows HC's ParallelRunner.run_target_in_parallel() pattern.

        Args:
            operator_list: List of operators to execute
            target: Function to call for each operator
            *args: Additional positional arguments
            **kwargs: Additional keyword arguments
        """
        ParallelRunner.run_bounded(operator_list, target, *args, **kwargs)

    @staticmethod
    def format_exception_for_json(e: Exception, full_trace: str) -> str:
        """
        Format exception for JSON output with clean, readable structure.

        Extracts key information from OpenShift exceptions and formats them clearly.

        Args:
            e: The exception object
            full_trace: Full traceback string

        Returns:
            Formatted exception string with key details
        """
        # Check if it's an OpenShift Python exception with extra details
        if hasattr(e, "result") and hasattr(e.result, "err"):
            # Extract the actual error message from OpenShift result
            error_lines = []
            error_lines.append(f"Error Type: {type(e).__name__}")
            error_lines.append(f"Error Message: {str(e).split(']')[0].strip('[')}")
            error_lines.append("")

            # Add the actual command error
            err_msg = e.result.err().strip()
            if err_msg:
                error_lines.append("Command Error Output:")
                error_lines.append(err_msg)
                error_lines.append("")

            # Add simplified traceback (without OpenShift client internals)
            error_lines.append("Traceback:")
            trace_lines = full_trace.split("\n")
            for line in trace_lines:
                # Skip OpenShift client internal lines and references
                if (
                    "/openshift_client/" not in line
                    and ".stack" not in line
                    and '"cmd":' not in line
                    and '"references":' not in line
                ):
                    error_lines.append(line)

            return "\n".join(error_lines)
        else:
            # Regular exception - return full trace
            return f"Error Type: {type(e).__name__}\nError Message: {str(e)}\n\n{full_trace}"

    @staticmethod
    def get_exception_str(exception: str, is_clean_cmd_info: bool) -> str:
        """
        Get exception string with secret filtering (HC-style).

        Args:
            exception: Exception details/traceback
            is_clean_cmd_info: Whether to filter sensitive information

        Returns:
            Exception string (filtered if needed)
        """
        if is_clean_cmd_info and not global_config.debug_rule_flag:
            return "** full trace is not available here for this rule **"
        return exception

    @staticmethod
    def has_resource_limit_error(operation) -> bool:
        """Return True if the rule or data collector (or a data collector of the rule) hit the process/thread limit."""
        return getattr(operation, "resource_limit_error", False) is True

    @staticmethod
    def print_exception(e: Exception, printer, hosted_rule_instance, in_maintenance: bool, is_clean_cmd_info: bool):
        """
        Classify and print exception following HC's pattern.

        Handles different exception types with specific categorization:
        - UnExpectedSystemOutput → SYS_PROBLEM
        - Others → NOT_PERFORMED

        Args:
            e: Exception that was raised
            printer: StructedPrinter instance
            hosted_rule_instance: Rule that raised exception
            in_maintenance: Whether host is in maintenance mode
            is_clean_cmd_info: Whether to filter sensitive command info
        """
        # Get raw traceback
        raw_trace = traceback.format_exc()

        # Format exception for better readability in JSON
        formatted_exception = ParallelRunner.format_exception_for_json(e, raw_trace)

        # Decided before get_exception_str(), which may replace the trace with a placeholder
        resource_limit_error = is_resource_limit_error(formatted_exception) or ParallelRunner.has_resource_limit_error(
            hosted_rule_instance
        )

        # Apply secret filtering if needed
        full_trace = ParallelRunner.get_exception_str(formatted_exception, is_clean_cmd_info)

        if isinstance(e, UnExpectedSystemOutput):
            printer.print_result(
                unique_operation_name=hosted_rule_instance.get_unique_name(),
                title_description=hosted_rule_instance.title,
                host_ip=hosted_rule_instance.get_host_ip(),
                host_name=hosted_rule_instance.get_host_name(),
                bash_cmd_lines=hosted_rule_instance.get_bash_cmd_lines(),
                rule_log=hosted_rule_instance.get_rule_log(),
                in_maintenance=in_maintenance,
                status=Status.SKIP.value,
                problem_type=Status.SYS_PROBLEM.value,
                describe_msg="Unexpected system output",
                exception=full_trace,
                documentation_link=hosted_rule_instance.get_documentation_link(),
                node_labels=hosted_rule_instance.get_node_labels(),
                resource_limit_error=resource_limit_error,
            )
        else:
            # Generic exception - skip status
            printer.print_result(
                unique_operation_name=hosted_rule_instance.get_unique_name(),
                title_description=hosted_rule_instance.title,
                host_ip=hosted_rule_instance.get_host_ip(),
                host_name=hosted_rule_instance.get_host_name(),
                bash_cmd_lines=hosted_rule_instance.get_bash_cmd_lines(),
                rule_log=hosted_rule_instance.get_rule_log(),
                in_maintenance=in_maintenance,
                status=Status.SKIP.value,
                problem_type="NOT_PERFORMED",
                exception=full_trace,
                describe_msg="Unexpected error (details in the .json file)",
                documentation_link=hosted_rule_instance.get_documentation_link(),
                node_labels=hosted_rule_instance.get_node_labels(),
                resource_limit_error=resource_limit_error,
            )

    @staticmethod
    def run_rule_on_one_host(hosted_rule_instance, printer):
        """
        Run a single rule instance and store result in printer.

        Follows HC's ParallelRunner.run_validation_on_one_host() pattern with
        full exception classification support.

        Args:
            hosted_rule_instance: Rule instance to run
            printer: StructedPrinter for storing results
        """
        logger = logging.getLogger(__name__)

        # Determine if host is in maintenance mode (HC pattern)
        host_roles = getattr(hosted_rule_instance, "get_host_roles", lambda: [])()
        in_maintenance = Objectives.MAINTENANCE in host_roles if host_roles else False

        try:
            start_time = time.time()

            # Check prerequisites first

            prerequisite_result = hosted_rule_instance.is_prerequisite_fulfilled()

            if not prerequisite_result.fulfilled:
                # Prerequisite not met - print NOT_APPLICABLE result
                end_time = time.time()
                run_time = end_time - start_time

                printer.print_result(
                    unique_operation_name=hosted_rule_instance.get_unique_name(),
                    title_description=hosted_rule_instance.title,
                    host_ip=hosted_rule_instance.get_host_ip(),
                    host_name=hosted_rule_instance.get_host_name(),
                    bash_cmd_lines=hosted_rule_instance.get_bash_cmd_lines(),
                    rule_log=hosted_rule_instance.get_rule_log(),
                    in_maintenance=in_maintenance,
                    run_time=run_time,
                    status=Status.NOT_APPLICABLE.value,
                    describe_msg=prerequisite_result.message or "Prerequisites not fulfilled",
                    documentation_link=hosted_rule_instance.get_documentation_link(),
                    node_labels=hosted_rule_instance.get_node_labels(),
                    links=hosted_rule_instance.__class__.get_links(),
                    resource_limit_error=ParallelRunner.has_resource_limit_error(hosted_rule_instance),
                )
                return

            # Run rule
            if hasattr(hosted_rule_instance, "run_rule"):
                result = hosted_rule_instance.run_rule()
            else:
                logger.error(f"Rule {hosted_rule_instance.__class__.__name__} missing run_rule()")
                return

            end_time = time.time()
            run_time = end_time - start_time

        except Exception as e:
            # Re-raise in debug mode (HC behavior)
            if global_config.debug_rule_flag:
                raise

            # Classify and print exception using HC's pattern
            ParallelRunner.print_exception(
                e, printer, hosted_rule_instance, in_maintenance, hosted_rule_instance.is_clean_cmd_info()
            )

        else:
            # Rule completed successfully (no exception)
            # Check return value
            assert result is not None, f"Rule {hosted_rule_instance.get_unique_name()} forgot to return value"
            assert isinstance(result, RuleResult), f"Rule must return RuleResult, got {type(result)}"

            # Print result with status
            printer.print_result(
                unique_operation_name=hosted_rule_instance.get_unique_name(),
                title_description=hosted_rule_instance.title,
                host_ip=hosted_rule_instance.get_host_ip(),
                host_name=hosted_rule_instance.get_host_name(),
                bash_cmd_lines=hosted_rule_instance.get_bash_cmd_lines(),
                rule_log=hosted_rule_instance.get_rule_log(),
                in_maintenance=in_maintenance,
                run_time=run_time,
                status=result.status.value,
                describe_msg=result.message,
                documentation_link=hosted_rule_instance.get_documentation_link(),
                node_labels=hosted_rule_instance.get_node_labels(),
                system_info=result.system_info,  # Add structured data
                table_headers=result.table_headers,  # Add table headers
                table_data=result.table_data,  # Add table data
                extra=result.extra,  # Add custom fields
                links=hosted_rule_instance.__class__.get_links(),
                resource_limit_error=ParallelRunner.has_resource_limit_error(hosted_rule_instance),
            )
