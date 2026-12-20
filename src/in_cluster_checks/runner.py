"""
In-cluster check runner - coordinates rule execution across cluster nodes.

This module contains the main execution logic for running in-cluster rule checks.
It discovers domains, builds executors, runs rules, and generates reports.
"""

import importlib
import logging
import pkgutil
from pathlib import Path
from typing import Dict, Optional

from in_cluster_checks import global_config
from in_cluster_checks.core.data_collector_runner import DataCollectorRunner
from in_cluster_checks.core.domain import RuleDomain
from in_cluster_checks.core.executor import NodeExecutor
from in_cluster_checks.core.executor_factory import NodeExecutorFactory
from in_cluster_checks.core.printer import StructedPrinter
from in_cluster_checks.core.process_limits import REQUIRED_PID_LIMIT, RESOURCE_LIMIT_RESULT_KEY, limit_go_threads
from in_cluster_checks.utils.enums import Status


class InClusterCheckRunner:
    """
    Runs in-cluster rule checks across cluster nodes.

    This class handles:
    - Domain discovery and instantiation
    - Node executor creation and lifecycle
    - Rule execution coordination
    - Result aggregation and formatting
    - Summary statistics
    """

    def __init__(
        self,
        active_profile: str = "general",
        debug_rule_flag: bool = False,
        debug_rule_name: str = "",
        namespace: str = "",
        namespace_user_provided: Optional[bool] = None,
        max_workers: int = 50,
        domain_package: str = "in_cluster_checks.domains",
        light_run: bool = False,
    ):
        """
        Initialize runner.

        Args:
            active_profile: Active profile name (default: 'general'). Examples: 'general', 'nvidia', 'telco'
            debug_rule_flag: Enable debug mode for detailed output
            debug_rule_name: Name of specific rule to run in debug mode
            namespace: Namespace for debug pods (auto-generated if empty)
            namespace_user_provided: Whether the namespace was explicitly provided by the user.
                If None (default), derived from whether namespace is non-empty.
            max_workers: Maximum number of concurrent workers for parallel execution
            domain_package: Python package path for domain discovery
            light_run: Enable light-run mode (exclude resource-intensive rules, default: False)

        Raises:
            ValueError: If max_workers is less than 1.
        """
        if namespace_user_provided is None:
            namespace_user_provided = bool(namespace)

        self.logger = logging.getLogger(__name__)
        self.domain_package = domain_package
        self.factory: NodeExecutorFactory | None = None
        self.node_executors: Dict[str, NodeExecutor] | None = None
        self.partial_results_message = ""

        # Set global config so other components can access it
        global_config.set_config(
            active_profile_val=active_profile,
            debug_rule_flag_val=debug_rule_flag,
            debug_rule_name_val=debug_rule_name,
            namespace_val=namespace,
            namespace_user_provided_val=namespace_user_provided,
            max_workers_val=max_workers,
            light_run_val=light_run,
        )

    def discover_domains(self) -> Dict[str, type]:
        """
        Dynamically discover all RuleDomain classes from domains package.

        Returns:
            Dictionary of {domain_name: DomainClass}
        """
        domains = {}
        domains_package = importlib.import_module(self.domain_package)

        # Iterate through all modules in the domains package
        for importer, modname, ispkg in pkgutil.iter_modules(domains_package.__path__):
            if modname == "__init__":
                continue

            try:
                # Import the module
                module = importlib.import_module(f"{self.domain_package}.{modname}")

                # Find all RuleDomain subclasses
                for attr_name in dir(module):
                    attr = getattr(module, attr_name)
                    if isinstance(attr, type) and issubclass(attr, RuleDomain) and attr != RuleDomain:
                        try:
                            # Instantiate to get domain_name
                            domain_instance = attr()
                            domain_name = domain_instance.domain_name()
                            domains[domain_name] = attr
                            self.logger.debug(f"Discovered domain: {domain_name} from {modname}")
                        except Exception as e:
                            self.logger.warning(f"Failed to instantiate domain {attr_name} from {modname}: {e}")
            except Exception as e:
                self.logger.warning(f"Failed to import module {modname}: {e}")

        return domains

    def build_component_map(self, domains: Dict[str, RuleDomain]) -> Dict[str, str]:
        """
        Build component map for all rules across all domains.

        Args:
            domains: Dictionary of {domain_name: domain_instance}

        Returns:
            Dictionary of {rule_name: component_path}
        """
        rule_component_map = {}

        for domain_name, domain in domains.items():
            rule_classes = domain._filter_rules_for_light_run(domain.get_rule_classes())
            for rule_class in rule_classes:
                # Get unique name without instantiation (uses class variable if available)
                rule_name = rule_class.get_unique_name_classmethod()
                if rule_name:
                    module_path = rule_class.__module__
                    component_path = f"{module_path}.{rule_class.__name__}"
                    rule_component_map[rule_name] = component_path

        return rule_component_map

    def log_summary(self, reports: list) -> None:
        """
        Log summary statistics.

        Args:
            reports: List of formatted rule results
        """

        # Count pass/fail statistics using Status enum values
        total = len(reports)
        passed = sum(1 for r in reports if r.get("status") == Status.PASSED.value)
        failed = sum(1 for r in reports if r.get("status") == Status.FAILED.value)
        warnings = sum(1 for r in reports if r.get("status") == Status.WARNING.value)
        skip = sum(1 for r in reports if r.get("status") == Status.SKIP.value)
        not_applicable = sum(1 for r in reports if r.get("status") == Status.NOT_APPLICABLE.value)

        # Errors are failures, warnings are separate status
        errors = failed

        self.logger.info("=" * 60)
        self.logger.info("In-Cluster Check Summary:")
        self.logger.info(f"  Total rules: {total}")
        self.logger.info(f"  Passed: {passed}")
        self.logger.info(f"  Failed: {failed}")
        self.logger.info(f"    Errors: {errors}")
        self.logger.info(f"    Warnings: {warnings}")
        self.logger.info(f"  Skip: {skip}")
        self.logger.info(f"  Not Applicable: {not_applicable}")
        self.logger.info("=" * 60)

    @staticmethod
    def resource_limit_summary(results: list) -> str:
        """Describe whether node results were skipped or incomplete because a process or thread could not be created.

        Args:
            results: List of domain results ({"domain_name": str, "details": {host_key: {rule_name: result}}})

        Returns:
            The warning message, or "" when no result was affected.
        """
        affected = any(
            result.get(RESOURCE_LIMIT_RESULT_KEY)
            for domain_result in results
            for rules in domain_result["details"].values()
            for result in rules.values()
        )
        if not affected:
            return ""
        # The error text cannot always tell whether in-cluster-checks itself (e.g. its local oc) or a command
        # on a node failed: both can print the same error. Not every affected result can be detected either,
        # so the message gives no counts.
        return (
            "Partial results: a process or thread could not be created, either by in-cluster-checks itself or "
            "by a command on a node. Some results were skipped or are based on incomplete data. If it was "
            f"in-cluster-checks itself, raise its process/thread limit to at least {REQUIRED_PID_LIMIT} "
            "(see 'Process and thread limit' in the in-cluster-checks README)."
        )

    def run(self, output_path: Path) -> str:
        """
        Run complete in-cluster check workflow.

        While the run is in progress, GOMAXPROCS is set in os.environ (replacing a value set by the
        caller), so the oc processes start fewer threads. The previous value is restored when the run ends.

        Args:
            output_path: Full path where output will be saved

        Returns:
            Path to generated output file. When results were skipped or incomplete because of the
            process/thread limit, ``partial_results_message`` describes them (it is also logged as a warning).

        Raises:
            Exception: The error from disconnect_all() or delete_namespace() when one of them raises
                after a successful run (the output is already written and both steps still run).
            ExceptionGroup: When both of them raise after a successful run.
        """
        with limit_go_threads():
            return self._run_checks(output_path)

    def _run_checks(self, output_path: Path) -> str:
        """Build executors, run all domains, write the output and clean up."""
        self.logger.info("Starting direct in-cluster rule checks")
        self.partial_results_message = ""

        # 1. Build node executors
        self.factory = NodeExecutorFactory()
        self.node_executors = self.factory.build_host_executors()
        self.logger.info(f"Built {len(self.node_executors)} node executor(s)")

        # 2. Ensure namespace exists (creates if needed, only for default namespace)
        self.factory.ensure_namespace()

        run_failed = False
        try:
            # 3. Validate namespace permissions before attempting connections
            self.factory.validate_namespace_permissions()

            # 4. Connect to all nodes
            self.factory.connect_all()
            # 5. Discover and instantiate domains
            available_domain_classes = self.discover_domains()
            domains = {name: domain_class() for name, domain_class in available_domain_classes.items()}
            self.logger.info(f"Running {len(domains)} in-cluster domain(s): {', '.join(domains.keys())}")

            # 6. Build component map for all rules
            rule_component_map = self.build_component_map(domains)

            # 7. Run in-cluster RuleDomains
            results = []
            for domain_name, domain in domains.items():
                self.logger.info(f"Running in-cluster domain: {domain_name}")
                domain_result = domain.verify(self.node_executors)
                results.append(domain_result)

            # 8. Aggregate and format results
            reports = StructedPrinter.format_results(results, rule_component_map)

            # 9. Generate output (skip in debug mode)
            if not global_config.debug_rule_flag:
                StructedPrinter.print_to_json(reports, str(output_path))
                self.logger.info(f"In-cluster check results saved to: {output_path}")
            else:
                self.logger.info("Debug mode: output disabled")

            # 10. Log summary
            self.log_summary(reports)
            self.partial_results_message = self.resource_limit_summary(results)
            if self.partial_results_message:
                self.logger.warning(self.partial_results_message)

            return str(output_path)

        except BaseException:
            run_failed = True
            raise

        finally:
            # 11. Cleanup: disconnect from all nodes, then delete namespace if we created it.
            # Every step runs even if an earlier one fails, so the namespace is deleted even if
            # disconnect fails. Cleanup errors are raised only after a successful run, so they
            # never replace the run's own error. A flag is used instead of sys.exc_info(), which
            # would also see an exception the caller is handling around run().
            # Clear the data collector cache on every exit, so a later run never reuses it.
            DataCollectorRunner.clear_data_collector_cache()
            cleanup_errors: list[Exception] = []
            if self.factory:
                try:
                    self.factory.disconnect_all()
                except Exception as e:
                    self.logger.warning(f"Failed to disconnect from all nodes: {e}")
                    cleanup_errors.append(e)
                try:
                    self.factory.delete_namespace()
                except Exception as e:
                    self.logger.warning(f"Failed to delete namespace: {e}")
                    cleanup_errors.append(e)

            self.logger.info("Direct in-cluster rule checks completed")
            if cleanup_errors and not run_failed:
                if len(cleanup_errors) == 1:
                    raise cleanup_errors[0]
                details = "; ".join(f"{type(e).__name__}: {e}" for e in cleanup_errors)
                raise ExceptionGroup(f"Cleanup failed: {details}", cleanup_errors)
