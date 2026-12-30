"""
Kiali Operator CR reconciliation failures after the CVE-2026-151693 fix.

Reference: https://access.redhat.com/kb/7151601
"""

import re
from typing import Any

from in_cluster_checks.core.rule_result import RuleResult
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_base import OlmCrdAccessRule
from in_cluster_checks.utils.parsing_utils import parse_json


class KialiCrdAccessCheck(OlmCrdAccessRule):
    """Check for Kiali/OSSMConsole CRs that the fixed Kiali operator refuses to reconcile.

    From 2.33.3 the operator only processes CRs in approved namespaces (its own namespace, or the
    ``KIALI_CR_ALLOWED_NAMESPACES`` list). A CR elsewhere gets a "forbidden from processing" error in its
    status: new instances are never deployed, existing ones are frozen, and deleting the CR leaves the
    instance running unmanaged.

    The rule fails when a Kiali or OSSMConsole CR status condition reports that error, and shows the operator's
    current ``KIALI_CR_ALLOWED_NAMESPACES`` value (read from the operator deployment) next to the findings. It
    warns when OSSMConsole CRs exist but the ``ossmconsole`` ConsolePlugin or deployment is missing (the console
    plugin symptom of the KCS).

    Diagnostic Steps of the KCS that are not automated:
        - ``oc logs deployment/kiali-operator | grep "forbidden from processing"``: the operator log carries the
          same message as the CR status, which the rule reads directly; logs rotate and cost more to read.
        - ``oc describe kiali``: prints the same ``.status.conditions`` that the rule reads from ``-o json``.
        - Checking that the console plugin deployment's namespace matches the controlling OSSMConsole CR (the oldest
          one in an approved namespace): the status of each OSSMConsole CR already says whether its namespace is
          approved, and the rule reports a plugin that is missing altogether.
    """

    unique_name = "kiali_olm_cve_crd_access_check"
    title = "Check Kiali operator for CR reconciliation failures after the fix"

    supported_profiles = {"verify-olm-upgrade-status"}
    operator_package_name = "kiali-ossm"

    symptom_crds = ("kialis.kiali.io", "ossmconsoles.kiali.io")
    error_patterns = [re.compile(r"forbidden from processing an? (Kiali|OSSMConsole) CR")]
    symptom_header = "Kiali/OSSMConsole CRs the operator refuses to reconcile"
    fix_summary = "Kiali operator 2.33.3 and later only reconcile Kiali and OSSMConsole CRs in approved namespaces."

    OPERATOR_DEPLOYMENT = "kiali-operator"
    ALLOWED_NAMESPACES_ENV = "KIALI_CR_ALLOWED_NAMESPACES"
    CONSOLE_KIND = "OSSMConsole"
    CONSOLE_PLUGIN_CRD = "consoleplugins.console.openshift.io"
    CONSOLE_NAME = "ossmconsole"

    def run_rule(self) -> RuleResult:
        """Report rejected CRs (with the approved namespaces) and a missing console plugin."""
        resources = self.list_custom_resources(self.get_symptom_crds())
        findings = self.find_status_symptoms(resources)
        header = self.symptom_header
        if findings:
            header = f"{header} (approved namespaces: {self._get_approved_namespaces()})"

        review_sections = []
        if any(resource.get("kind") == self.CONSOLE_KIND for resource in resources):
            review_sections.append(
                (
                    "OSSMConsole CRs exist but the console plugin is not deployed",
                    self._get_missing_console_plugin_parts(),
                )
            )
        return self.build_result([(header, findings)], review_sections=review_sections)

    def summarize_message(self, message: str) -> str:
        """The approved namespaces are shown in the header, so the operator's long message is replaced."""
        return "namespace not approved"

    def _get_approved_namespaces(self) -> str:
        """Return the ``KIALI_CR_ALLOWED_NAMESPACES`` value of each fixed install's operator deployment."""
        values = []
        for install in self.get_fixed_installs():
            deployment = self.read_operator_deployment(install, self.OPERATOR_DEPLOYMENT)
            if deployment is None:
                values.append(f"unknown, deployment {self.OPERATOR_DEPLOYMENT} not readable in {install.namespace}")
                continue
            value = self.get_container_env(deployment, self.ALLOWED_NAMESPACES_ENV)
            values.append(value or f"not set, only the operator namespace {install.namespace}")
        return "; ".join(values)

    def _get_missing_console_plugin_parts(self) -> list[str]:
        missing = []
        plugins = self._get_items([self.CONSOLE_PLUGIN_CRD])
        if not any(plugin.get("metadata", {}).get("name") == self.CONSOLE_NAME for plugin in plugins):
            missing.append(f"ConsolePlugin {self.CONSOLE_NAME} not found")
        deployments = self._get_items(
            [
                "deployments",
                "-A",
                "--field-selector",
                f"metadata.name={self.CONSOLE_NAME}",
            ]
        )
        if not deployments:
            missing.append(f"Deployment {self.CONSOLE_NAME} not found")
        return missing

    def _get_items(self, args: list[str]) -> list[dict[str, Any]]:
        args = [*args, "-o", "json"]
        _, out, _ = self.oc_api.run_oc_command("get", args, timeout=60)
        return parse_json(out, f"oc get {' '.join(args)}", self.get_host_ip()).get("items", [])
