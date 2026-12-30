"""
Ansible Automation Platform backup/restore failures after the CVE-2026-151681 fix.

Reference: https://access.redhat.com/kb/7151611
"""

import re
from typing import Any

from in_cluster_checks.core.rule_result import RuleResult
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_base import OlmCrdAccessRule, OperatorInstall
from in_cluster_checks.utils.parsing_utils import parse_json


class AapCrdAccessCheck(OlmCrdAccessRule):
    """Check for AAP Backup/Restore CRs broken by the fixed operator ignoring spec.backup_pvc_namespace.

    The fixed operator (KCS 7151611 Step 0) resolves ``spec.backup_pvc`` in the CR's own
    namespace and ignores ``spec.backup_pvc_namespace``. A Backup/Restore that used a PVC in another namespace
    now fails with "<backup_pvc> does not exist, please create this pvc first" (Symptom 1), and restores cannot
    reach backup data on the other namespace's PVC (Symptom 3).

    The KCS lists different fixed builds for the cluster-scoped and namespace-scoped channels, but ccx carries one
    fixed build per stream, so the rule uses the ccx versions for every channel (the OLM team may handle AAP channels
    separately later).

    The rule fails when the status of an AutomationController, AutomationHub or EDA Backup/Restore CR (the kinds
    Symptom 1 lists) reports the missing PVC, or when the operator log (read from the Deployments of the installed
    CSV) contains that message. The KCS quotes the message from the log, so the status may not carry it. It warns
    when any Backup/Restore CR still sets ``backup_pvc_namespace`` to another namespace, since the field is
    silently ignored (Symptom 2).

    It also warns when the built-in ``admin`` ClusterRole has no ``ansible.com`` rules, the KCS Step 0 test for
    disabled OLMv0 role aggregation (Symptom 5). The warning only says the denial is possible, because the rule
    cannot tell which users are affected.

    Diagnostic Steps of the KCS that are not automated:
    - Step 0, installed CSV version and the ValidatingAdmissionPolicy: context only, no pass/fail. A leftover
      policy only matters for Symptom 4, which the operator update does not cause.
    - ``oc auth can-i ... --as=<user>`` and ``oc auth can-i --list``: need a user.
    - Symptoms 4 and 5 are admission or authorization denials. They leave no object behind to read, so only the
      aggregation state above is checked.
    """

    unique_name = "aap_olm_cve_crd_access_check"
    title = "Check AAP operator for backup and restore failures after the fix"

    supported_profiles = {"verify-olm-upgrade-status"}
    operator_package_name = "ansible-automation-platform-operator"

    BACKUP_RESTORE_SUFFIXES = ("backups", "restores")
    SYMPTOM_1_PLURALS = (
        "automationcontrollerbackups",
        "automationcontrollerrestores",
        "automationhubbackups",
        "automationhubrestores",
        "edabackups",
        "edarestores",
    )
    MAX_LOG_LINE = 300
    AAP_API_GROUP = "ansible.com"

    error_patterns = [re.compile(r"does not exist, please create this pvc first")]
    symptom_header = "AAP Backup/Restore CRs failing because the backup PVC is not in their own namespace"
    fix_summary = (
        "AAP operator builds that fix CVE-2026-151681 ignore spec.backup_pvc_namespace and run backups and "
        "restores in the CR's own namespace."
    )

    def get_symptom_crds(self) -> list[str]:
        """The owned Backup/Restore CRDs."""
        return [crd for crd in self.get_owned_crds() if crd.split(".", 1)[0].endswith(self.BACKUP_RESTORE_SUFFIXES)]

    def run_rule(self) -> RuleResult:
        """Report failing Backup/Restore CRs, the operator log message and CRs that still set backup_pvc_namespace."""
        resources = self.list_custom_resources(self.get_symptom_crds())
        status_resources = [resource for resource in resources if self._plural(resource) in self.SYMPTOM_1_PLURALS]
        log_findings: list[str] = []
        unreadable: list[str] = []
        for install in self.get_fixed_installs():
            log_findings.extend(self._get_pvc_errors_from_log(install, unreadable))
        ignored = [description for resource in resources if (description := self._describe_ignored_namespace(resource))]
        return self.build_result(
            [
                (self.symptom_header, self.find_status_symptoms(status_resources)),
                (
                    "Operator log lines reporting the missing backup PVC",
                    list(dict.fromkeys(log_findings)),
                ),
            ],
            review_sections=[
                (
                    "AAP Backup/Restore CRs that still set backup_pvc_namespace to another namespace",
                    ignored,
                ),
                (
                    "Operator data that could not be read",
                    unreadable,
                ),
                (
                    "AAP access for namespace admin/edit users (OLMv0 role aggregation change)",
                    self._get_role_aggregation_findings(),
                ),
            ],
        )

    def _get_role_aggregation_findings(self) -> list[str]:
        """Report when the built-in admin ClusterRole has no AAP rules (Step 0: role aggregation is disabled)."""
        rc, out, _ = self.oc_api.run_oc_command("get", ["clusterrole", "admin", "-o", "json"], raise_on_error=False)
        if rc != 0:
            return ["ClusterRole admin could not be read, so it is unknown whether role aggregation is disabled"]
        rules = parse_json(out, "oc get clusterrole admin -o json", self.get_host_ip()).get("rules") or []
        if any(self.AAP_API_GROUP in group for rule in rules for group in rule.get("apiGroups") or []):
            return []
        finding = (
            f"ClusterRole admin has no rules for {self.AAP_API_GROUP} API groups: namespace admin/edit users and "
            "service accounts may lose access (403 Forbidden) to AAP custom resources"
        )
        rc, out, _ = self.oc_api.run_oc_command("get", ["olmconfig", "cluster", "-o", "json"], raise_on_error=False)
        if rc == 0:
            aggregation = (
                parse_json(out, "oc get olmconfig cluster -o json", self.get_host_ip())
                .get("spec", {})
                .get("features", {})
                .get("roleAggregation", {})
            )
            if aggregation.get("disable"):
                finding += " (OLMConfig cluster has roleAggregation.disable: true)"
        return [finding]

    @staticmethod
    def _plural(resource: dict[str, Any]) -> str:
        return str(resource.get("kind", "")).lower() + "s"

    def _get_pvc_errors_from_log(self, install: OperatorInstall, unreadable: list[str]) -> list[str]:
        """Return the operator log lines with the missing-PVC message; Deployments with unreadable logs are
        added to ``unreadable`` without discarding the lines found in the others."""
        lines: list[str] = []
        deployments = install.csv.get("spec", {}).get("install", {}).get("spec", {}).get("deployments") or []
        for deployment in deployments:
            rc, out, _ = self.oc_api.run_oc_command(
                "logs",
                [
                    f"deployment/{deployment.get('name', '')}",
                    "-n",
                    install.namespace,
                    "--since=86400s",
                    "--limit-bytes=10485760",
                ],
                raise_on_error=False,
            )
            if rc != 0:
                unreadable.append(f"operator log of deployment/{deployment.get('name', '')} in {install.namespace}")
                continue
            lines.extend(
                " ".join(line.split())[: self.MAX_LOG_LINE]
                for line in out.splitlines()
                if any(pattern.search(line) for pattern in self.error_patterns)
            )
        return lines

    def _describe_ignored_namespace(self, resource: dict[str, Any]) -> str | None:
        target_namespace = resource.get("spec", {}).get("backup_pvc_namespace")
        if target_namespace and target_namespace != resource.get("metadata", {}).get("namespace"):
            return f"{self.describe_resource(resource)} -> backup_pvc_namespace: {target_namespace}"
        return None
