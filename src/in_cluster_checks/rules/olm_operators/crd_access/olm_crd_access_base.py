"""
Shared base for rules that detect problems caused by the CVE-2026-133354 family fixes.

The fixed operator versions refuse or ignore access to their custom resources that earlier versions
honored (CRs outside approved namespaces, cross-namespace references, ...). After the upgrade, configuration
that relied on that access stops working, often without an obvious error. These rules run only when the fixed
version is installed and look for the symptoms described in the operator's troubleshooting KCS.

Reference: https://access.redhat.com/security/vulnerabilities/RHSB-2026-022
"""

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.rule import OrchestratorRule
from in_cluster_checks.core.rule_result import PrerequisiteResult, RuleResult
from in_cluster_checks.utils.enums import Objectives
from in_cluster_checks.utils.parsing_utils import parse_json
from in_cluster_checks.utils.version_utils import get_first_fixed_version, is_affected_version

KCS_URL_TEMPLATE = "https://access.redhat.com/kb/{kcs_id}"
OPERATORS_DATA_FILE = Path(__file__).with_name("crd_access_operators.json")
DEFAULT_RANGES_KEY = "default"


@cache
def load_operators_data() -> dict[str, dict[str, Any]]:
    """Return the per-operator metadata from ``crd_access_operators.json``, keyed by operator package name."""
    return json.loads(OPERATORS_DATA_FILE.read_text())


@dataclass
class OperatorInstall:
    """An OLM installation of an operator (one Subscription and its installed CSV)."""

    namespace: str
    subscription: dict[str, Any]
    csv: dict[str, Any]
    version: str
    fixed_version: str


class OlmCrdAccessRule(OrchestratorRule):
    """Base class for rules that run on the fixed operator version and look for the fix's side effects.

    Subclasses must define ``unique_name``, ``title``, ``operator_package_name`` (the package name used in the
    operator Subscription) and the rule-specific attributes below. The operator metadata is loaded from the
    ``crd_access_operators.json`` entry of ``operator_package_name`` when the subclass is defined:
        operator_display_name (str): ``display_name``, human-readable operator name for messages.
        operator_cve (str): ``cve``, operator-specific CVE identifier.
        fixed_version_ranges (dict): ``fixed_version_ranges``, channel key -> ``[stream_floor, first_fixed]``
            pairs. ``default`` applies unless another key is a substring of the Subscription channel.
        logic_date (str): Date (YYYY-MM-DD) the detection logic was written or last re-verified against the KCS.
        kcs_sources (dict): Troubleshooting KCS ID -> last-modified date of the revision the logic is based on.
            The rule's links are built from it, so don't repeat the KCS URLs in ``links``.

    Rule-specific attributes:
        fix_summary (str): One short sentence on what the fix now refuses or ignores, shown with every finding.
        symptom_header (str): Section header for the default status-condition search.
        symptom_crds (tuple): CRD names whose CR status conditions the default ``run_rule()`` searches.
        error_patterns (list): Compiled regexes matching the condition message of the symptom.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]

    ROLE_AGGREGATION_CVE = "CVE-2026-133354"

    operator_package_name: str = NotImplemented
    operator_display_name: str = NotImplemented
    operator_cve: str = NotImplemented
    fixed_version_ranges: dict[str, list[tuple[str, str]]] = {}
    logic_date: str = NotImplemented
    kcs_sources: dict[str, str] = {}

    fix_summary: str = NotImplemented
    symptom_header: str = NotImplemented
    symptom_crds: tuple[str, ...] = ()
    error_patterns: list[re.Pattern[str]] = []

    _installs: list[OperatorInstall] | None = None

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Load the operator metadata of a subclass that sets ``operator_package_name``."""
        super().__init_subclass__(**kwargs)
        if "operator_package_name" not in cls.__dict__:
            return
        operators = load_operators_data()
        if cls.operator_package_name not in operators:
            raise KeyError(f"{cls.__name__}: no '{cls.operator_package_name}' entry in {OPERATORS_DATA_FILE.name}")
        data = operators[cls.operator_package_name]
        cls.operator_display_name = data["display_name"]
        cls.operator_cve = data["cve"]
        cls.fixed_version_ranges = {
            channel_key: [(floor, fixed) for floor, fixed in ranges]
            for channel_key, ranges in data["fixed_version_ranges"].items()
        }
        cls.logic_date = data["logic_date"]
        cls.kcs_sources = data["kcs_sources"]

    @classmethod
    def get_links(cls) -> list:
        """Links to every KCS in ``kcs_sources``, then any extra ``links``."""
        kcs_links = [KCS_URL_TEMPLATE.format(kcs_id=kcs_id) for kcs_id in cls.kcs_sources]
        return kcs_links + (cls.links or [])

    def get_fixed_version_ranges(self, subscription: dict[str, Any]) -> list[tuple[str, str]]:
        """Return the ranges of the first non-default channel key found in the Subscription channel, else default."""
        channel = subscription.get("spec", {}).get("channel") or ""
        for channel_key, ranges in self.fixed_version_ranges.items():
            if channel_key != DEFAULT_RANGES_KEY and channel_key in channel:
                return ranges
        return self.fixed_version_ranges.get(DEFAULT_RANGES_KEY, [])

    def is_prerequisite_fulfilled(self) -> PrerequisiteResult:
        """Applicable only when the operator is installed via OLM and at least one install runs a fixed version."""
        installs = self.get_installs()
        if not installs:
            return PrerequisiteResult.not_met(
                f"{self.operator_display_name} operator ({self.operator_package_name}) is not installed via OLM"
            )

        if not self.get_fixed_installs():
            installed = ", ".join(f"{install.version} in {install.namespace}" for install in installs)
            return PrerequisiteResult.not_met(
                f"{self.operator_display_name} operator is still on a version affected by {self.operator_cve} "
                f"(installed: {installed}), so the fix's side effects cannot occur yet"
            )

        return PrerequisiteResult.met()

    def get_installs(self) -> list[OperatorInstall]:
        """Return all OLM installations of the operator that have an installed CSV (cached)."""
        if self._installs is None:
            self._installs = []
            for subscription in self.oc_api.get_operator_subscriptions().get("items", []):
                if subscription.get("spec", {}).get("name") != self.operator_package_name:
                    continue
                csv_name = subscription.get("status", {}).get("installedCSV")
                if not csv_name:
                    continue
                namespace = subscription.get("metadata", {}).get("namespace", "")
                csv = self._get_csv(namespace, csv_name)
                version = csv.get("spec", {}).get("version", "")
                fixed_version = self._get_fixed_version(subscription, namespace, csv_name, version)
                self._installs.append(OperatorInstall(namespace, subscription, csv, version, fixed_version))
        return self._installs

    def get_fixed_installs(self) -> list[OperatorInstall]:
        """Return the installations running a version that contains the fix."""
        return [
            install
            for install in self.get_installs()
            if not is_affected_version(install.version, [("0.0.0-0", install.fixed_version)])
        ]

    def read_operator_deployment(self, install: OperatorInstall, deployment_name: str) -> dict[str, Any] | None:
        """Return the live operator Deployment of ``install``, or None when it cannot be read."""
        rc, out, _ = self.oc_api.run_oc_command(
            "get",
            ["deployment", deployment_name, "-n", install.namespace, "-o", "json"],
            raise_on_error=False,
        )
        if rc != 0:
            return None
        return parse_json(out, "oc get deployment", self.get_host_ip())

    @staticmethod
    def get_container_env(deployment: dict[str, Any], env_name: str) -> str | None:
        """Return an environment variable of the Deployment's containers, or None if it is not set."""
        containers = deployment.get("spec", {}).get("template", {}).get("spec", {}).get("containers") or []
        for container in containers:
            for env in container.get("env") or []:
                if env.get("name") == env_name:
                    return env.get("value", "")
        return None

    def get_owned_crds(self) -> list[str]:
        """Return the names of the CRDs owned by the CSVs of the fixed installations."""
        crds: list[str] = []
        for install in self.get_fixed_installs():
            owned = install.csv.get("spec", {}).get("customresourcedefinitions", {}).get("owned") or []
            crds.extend(crd["name"] for crd in owned if crd.get("name") and crd["name"] not in crds)
        return crds

    def get_existing_crds(self, crd_names: list[str]) -> list[str]:
        """Return the subset of ``crd_names`` that exist on the cluster (for CRDs not owned by the CSV)."""
        args = ["crd", *crd_names, "--ignore-not-found", "-o", "name"]
        _, out, _ = self.oc_api.run_oc_command("get", args, timeout=45)
        return [line.split("/", 1)[-1] for line in out.splitlines() if line.strip()]

    def list_custom_resources(self, crd_names: list[str]) -> list[dict[str, Any]]:
        """List the resources of the given types in all namespaces, with one ``oc get a,b -A -o json``.

        Args:
            crd_names: CRD names (``<plural>.<group>``) that exist on the cluster, or built-in resource types.

        Returns:
            List of resource dicts.
        """
        if not crd_names:
            return []
        resource_types = ",".join(crd_names)
        _, out, _ = self.oc_api.run_oc_command("get", [resource_types, "-A", "-o", "json"], timeout=60)
        return parse_json(out, f"oc get {resource_types} -A -o json", self.get_host_ip()).get("items", [])

    @staticmethod
    def describe_resource(resource: dict[str, Any]) -> str:
        """Return ``<Kind> <namespace>/<name>`` (or ``<Kind> <name>`` for cluster-scoped resources)."""
        metadata = resource.get("metadata", {})
        namespace = metadata.get("namespace")
        name = metadata.get("name", "unknown")
        return (
            f"{resource.get('kind', 'Resource')} {namespace}/{name}" if namespace else f"{resource.get('kind')} {name}"
        )

    def get_symptom_crds(self) -> list[str]:
        """Return the CSV-owned CRDs listed in ``symptom_crds``."""
        return [crd for crd in self.get_owned_crds() if crd in self.symptom_crds]

    def matches_condition(self, condition: dict[str, Any]) -> bool:
        """Return True when a status condition's message matches one of ``error_patterns``."""
        message = condition.get("message") or ""
        return any(pattern.search(message) for pattern in self.error_patterns)

    def find_status_symptoms(self, resources: list[dict[str, Any]]) -> list[str]:
        """Return ``<Kind> <namespace>/<name>: <message>`` for the conditions accepted by ``matches_condition``."""
        findings = []
        for resource in resources:
            for condition in (resource.get("status") or {}).get("conditions") or []:
                if self.matches_condition(condition):
                    message = " ".join(str(condition.get("message", "")).split())
                    findings.append(f"{self.describe_resource(resource)}: {self.summarize_message(message)}")
        return findings

    def summarize_message(self, message: str) -> str:
        """Return the text shown for a matching condition message; override to shorten a long operator message."""
        return message

    def run_rule(self) -> RuleResult:
        """Report the CRs of ``symptom_crds`` whose status shows the error caused by the fix."""
        resources = self.list_custom_resources(self.get_symptom_crds())
        return self.build_result([(self.symptom_header, self.find_status_symptoms(resources))])

    def build_result(
        self,
        exposure_sections: list[tuple[str, list[str]]],
        review_sections: list[tuple[str, list[str]]] | None = None,
    ) -> RuleResult:
        """Turn the symptom findings into a result.

        Args:
            exposure_sections: ``(header, items)`` sections describing symptoms caused by the fix.
            review_sections: ``(header, items)`` sections that only need review (reported as warning).

        Returns:
            FAILED when symptoms are found, WARNING when only review items exist, PASSED otherwise.
        """
        review_sections = review_sections or []
        has_symptoms = any(items for _, items in exposure_sections)
        if not has_symptoms and not any(items for _, items in review_sections):
            return RuleResult.passed()

        parts = [
            f"{header}:\n  " + "\n  ".join(items) for header, items in exposure_sections + review_sections if items
        ]
        kcs_links = ", ".join(KCS_URL_TEMPLATE.format(kcs_id=kcs_id) for kcs_id in self.kcs_sources)
        parts.append(f"{self.fix_summary}\nResolution and details: {kcs_links}")
        message = "\n\n".join(parts)
        return RuleResult.failed(message) if has_symptoms else RuleResult.warning(message)

    def _get_csv(self, namespace: str, csv_name: str) -> dict[str, Any]:
        args = ["csv", csv_name, "-n", namespace, "-o", "json"]
        _, out, _ = self.oc_api.run_oc_command("get", args, timeout=45)
        return parse_json(out, f"oc get {' '.join(args)}", self.get_host_ip())

    def _get_fixed_version(self, subscription: dict[str, Any], namespace: str, csv_name: str, version: str) -> str:
        try:
            fixed_version = get_first_fixed_version(version, self.get_fixed_version_ranges(subscription))
        except ValueError as e:
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd=f"oc get csv {csv_name} -n {namespace} -o json",
                output=version,
                message=f"Cannot parse {self.operator_display_name} operator version: {e}",
            )
        if fixed_version is None:
            raise NotImplementedError(f"{self.__class__.__name__} does not define fixed_version_ranges")
        return fixed_version
