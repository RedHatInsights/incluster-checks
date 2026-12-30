"""
AMQ Broker reconciliation and drain problems after the CVE-2026-154639 fix.

Reference: https://access.redhat.com/kb/7151660
"""

import re
from typing import Any

from in_cluster_checks.core.rule_result import RuleResult
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_base import OlmCrdAccessRule
from in_cluster_checks.utils.parsing_utils import parse_json

AMQ_DRAIN_PATH_FIELDS = (("clustered", True), ("persistenceEnabled", False), ("messageMigration", True))


class AmqBrokerCrdAccessCheck(OlmCrdAccessRule):
    """Check for ActiveMQArtemis CRs blocked by drain errors and drains that never finish.

    From 7.14.2-opr-2 the ActiveMQArtemisScaledown controller only deletes scaledown CRs, and the drain runs
    inside the broker reconcile, in the broker's own namespace. A drain error now sets the broker CR's
    ``Deployed`` condition to False/ResourceError and blocks every other change to the broker; a Failed drain
    pod is never retried, so the orphaned PVC is never reclaimed.

    The rule fails when a broker CR reports a drain error (stale drain pod, missing ordinal-zero pod) or a drain
    pod is Failed. It warns about Pending drain pods and existing ActiveMQArtemisScaledown CRs (recreated by
    automation that fights the operator). Single-namespace installs are checked too: the KCS lists them as
    affected by the drain service account change.

    It also reads the PVCs of every clustered, persistent broker with message migration enabled (the only brokers
    that run the drain path; ``<volume>-<broker>-ss-<ordinal>``) and warns about orphaned ones (ordinal at or
    above ``spec.deploymentPlan.size``), and for each Failed drain pod it compares the
    ``openshift.io/scc`` annotation with the one of the broker's ``-ss-0`` pod and fails on a mismatch.

    Not automated:
    - The drain pod owner (a pod not owned by the broker CR is the stale, upgrade-transient case): the broker CR's
      ``stale drain pod ... pending deletion`` condition already reports it and clears by itself.
    - The drain RBAC objects (``drain-pod-service-account``, ``drain-pod-role``, ``<ns>-drain-rb``) and the operator
      log ``Failed to create drain``: they only matter when a drain pod is Pending, which is already reported.
    - ``oc get csv`` / ``oc get activemqartemis``: context only, the rule already lists the broker CRs.
    """

    unique_name = "amq_broker_olm_cve_crd_access_check"
    title = "Check AMQ Broker operator for blocked reconciliation and stalled drains after the fix"

    supported_profiles = {"verify-olm-upgrade-status"}
    operator_package_name = "amq-broker-rhel9"

    BROKER_CRD = "activemqartemises.broker.amq.io"
    SCALEDOWN_CRD = "activemqartemisscaledowns.broker.amq.io"
    BROKER_KIND = "ActiveMQArtemis"
    SCALEDOWN_KIND = "ActiveMQArtemisScaledown"
    DRAIN_POD_LABEL = "drain-pod"
    SCC_ANNOTATION = "openshift.io/scc"
    error_patterns = [re.compile(r"drain pod"), re.compile(r'-ss-0"? not found')]
    symptom_header = "ActiveMQArtemis CRs blocked on a drain error"
    fix_summary = (
        "AMQ Broker operator 7.14.2-opr-2 and later run the scale-down drain in the broker's own namespace "
        "and delete every ActiveMQArtemisScaledown CR."
    )

    def matches_condition(self, condition: dict[str, Any]) -> bool:
        """Only a ``Deployed=False`` condition with reason ``ResourceError`` and a drain message."""
        return (
            condition.get("type") == "Deployed"
            and condition.get("status") == "False"
            and condition.get("reason") == "ResourceError"
            and super().matches_condition(condition)
        )

    def run_rule(self) -> RuleResult:
        """Report blocked broker CRs, Failed/Pending drain pods and leftover scaledown CRs."""
        resources = self.list_custom_resources(self.get_existing_crds([self.BROKER_CRD, self.SCALEDOWN_CRD]))
        brokers = [resource for resource in resources if resource.get("kind") == self.BROKER_KIND]
        scaledowns = [
            self.describe_resource(resource) for resource in resources if resource.get("kind") == self.SCALEDOWN_KIND
        ]
        drain_pods = self._get_drain_pods()
        unreadable: list[str] = []
        return self.build_result(
            [
                (self.symptom_header, self.find_status_symptoms(brokers)),
                (
                    "Failed drain pods",
                    self._in_phase(drain_pods, "Failed"),
                ),
                (
                    "Failed drain pods admitted under a different SCC than the broker pod (the drain pod cannot "
                    "read the broker data on the PVC)",
                    self._find_scc_mismatches(self._in_phase_pods(drain_pods, "Failed"), unreadable),
                ),
            ],
            review_sections=[
                (
                    "Orphaned PVCs (ordinal at or above spec.deploymentPlan.size; they are reclaimed by a drain)",
                    self._find_orphaned_pvcs(brokers, unreadable),
                ),
                ("Operator data that could not be read", unreadable),
                (
                    "Pending drain pods",
                    self._in_phase(drain_pods, "Pending"),
                ),
                (
                    "ActiveMQArtemisScaledown CRs",
                    scaledowns,
                ),
            ],
        )

    def _get_drain_pods(self) -> list[dict[str, Any]]:
        args = ["pods", "-A", "-l", self.DRAIN_POD_LABEL, "-o", "json"]
        _, out, _ = self.oc_api.run_oc_command("get", args, timeout=60)
        return parse_json(out, f"oc get {' '.join(args)}", self.get_host_ip()).get("items", [])

    @staticmethod
    def _in_phase_pods(pods: list[dict[str, Any]], phase: str) -> list[dict[str, Any]]:
        return [pod for pod in pods if pod.get("status", {}).get("phase") == phase]

    def _in_phase(self, pods: list[dict[str, Any]], phase: str) -> list[str]:
        return [self.describe_resource(pod) for pod in self._in_phase_pods(pods, phase)]

    @staticmethod
    def _runs_drain_path(plan: dict[str, Any]) -> bool:
        """Only clustered, persistent brokers with message migration (on by default) drain on scale-down."""
        return all(bool(plan.get(field, default)) for field, default in AMQ_DRAIN_PATH_FIELDS)

    def _find_orphaned_pvcs(self, brokers: list[dict[str, Any]], unreadable: list[str]) -> list[str]:
        sizes: dict[str, dict[str, int]] = {}
        for broker in brokers:
            plan = broker.get("spec", {}).get("deploymentPlan", {})
            size = plan.get("size")
            if isinstance(size, int) and self._runs_drain_path(plan):
                metadata = broker["metadata"]
                sizes.setdefault(metadata["namespace"], {})[metadata["name"]] = size

        findings = []
        for namespace, namespace_sizes in sizes.items():
            rc, out, _ = self.oc_api.run_oc_command("get", ["pvc", "-n", namespace, "-o", "json"], raise_on_error=False)
            if rc != 0:
                unreadable.append(f"PVCs in {namespace}")
                continue
            for pvc in parse_json(out, f"oc get pvc -n {namespace} -o json", self.get_host_ip()).get("items", []):
                pvc_name = pvc["metadata"]["name"]
                matches = {
                    broker_name: (int(match.group(1)), size)
                    for broker_name, size in namespace_sizes.items()
                    if (match := re.search(rf"-{re.escape(broker_name)}-ss-(\d+)$", pvc_name))
                }
                # Overlapping broker names (``a`` and ``b-a``) can both match one PVC name; report it only when
                # every candidate broker considers it orphaned.
                if matches and all(ordinal >= size for ordinal, size in matches.values()):
                    owners = ", ".join(f"{name} has size {size}" for name, (_, size) in sorted(matches.items()))
                    findings.append(f"PVC {namespace}/{pvc_name}: broker {owners}")
        return findings

    def _find_scc_mismatches(self, failed_pods: list[dict[str, Any]], unreadable: list[str]) -> list[str]:
        findings = []
        for pod in failed_pods:
            namespace = pod["metadata"]["namespace"]
            statefulset = pod["metadata"]["name"].rsplit("-", 1)[0]
            broker_pod_name = f"{statefulset}-0"
            rc, out, _ = self.oc_api.run_oc_command(
                "get", ["pod", broker_pod_name, "-n", namespace, "-o", "json"], raise_on_error=False
            )
            if rc != 0:
                unreadable.append(f"pod {namespace}/{broker_pod_name}")
                continue
            broker_pod = parse_json(out, f"oc get pod {broker_pod_name} -n {namespace}", self.get_host_ip())
            drain_scc = pod["metadata"].get("annotations", {}).get(self.SCC_ANNOTATION)
            broker_scc = broker_pod.get("metadata", {}).get("annotations", {}).get(self.SCC_ANNOTATION)
            if drain_scc and broker_scc and drain_scc != broker_scc:
                findings.append(
                    f"{self.describe_resource(pod)}: SCC {drain_scc}, but {broker_pod_name} uses {broker_scc}"
                )
        return findings
