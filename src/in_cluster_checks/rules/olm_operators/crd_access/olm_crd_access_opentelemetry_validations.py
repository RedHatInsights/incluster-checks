"""
Red Hat build of OpenTelemetry injection skipped after the CVE-2026-154656 fix.

Reference: https://access.redhat.com/kb/7151609
"""

import json
import re
from typing import Any

from in_cluster_checks.core.rule_result import RuleResult
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_base import OlmCrdAccessRule, OperatorInstall


class OpenTelemetryCrdAccessCheck(OlmCrdAccessRule):
    """Check for workloads whose OpenTelemetry injection the fixed operator now skips.

    From 3.11.8 the operator's webhook skips injection annotations whose ``<namespace>/<name>`` value points to
    an Instrumentation or sidecar OpenTelemetryCollector in another namespace. Pods are still created, without
    the sidecar or auto-instrumentation, and nothing is reported on the pod or its workload.

    The rule automates the two inventory commands of the KCS: annotations on Namespaces and on the pod
    templates of Deployments, StatefulSets, DaemonSets and CronJobs, plus annotations on the current pods of
    any other owner (Jobs, bare ReplicaSets, DeploymentConfigs, pods without owner). It fails when one of them
    references another namespace, or when ``CROSS_NAMESPACE_ACCESS=Open`` re-enables the old behavior. It also
    reads the webhook logs (Diagnostic Step of the KCS) and warns about each skipped injection they record.

    The inventory commands cannot see pods that are created later, pods that no longer exist (a DeploymentConfig
    scaled to zero, a finished Job) and annotations that an admission policy adds to the pods of Deployments,
    StatefulSets, DaemonSets or CronJobs. The webhook log is the only source for these, but it only covers the
    lifetime of the current webhook pods, so an empty result does not prove that nothing was skipped.
    """

    unique_name = "opentelemetry_olm_cve_crd_access_check"
    title = "Check OpenTelemetry operator for skipped cross-namespace injection after the fix"

    supported_profiles = {"verify-olm-upgrade-status"}
    operator_package_name = "opentelemetry-product"

    SIDECAR_ANNOTATION = "sidecar.opentelemetry.io/inject"
    INSTRUMENTATION_ANNOTATION_PREFIX = "instrumentation.opentelemetry.io/inject-"
    CONTAINER_NAMES_SUFFIX = "-container-names"
    NAMESPACED_REFERENCE = re.compile(r"[a-z0-9][a-z0-9.-]*/[a-z0-9][a-z0-9.-]*")
    WEBHOOK_DEPLOYMENT = "opentelemetry-operator-webhook"
    WEBHOOK_LABEL = "app.kubernetes.io/component=webhook"
    SKIPPED_MARKER = "in another namespace"
    CROSS_NAMESPACE_ACCESS_ENV = "CROSS_NAMESPACE_ACCESS"
    OPEN_ACCESS = "open"
    INVENTORY_TYPES = [
        "namespaces",
        "deployments",
        "statefulsets",
        "daemonsets",
        "cronjobs",
        "replicasets",
        "replicationcontrollers",
        "jobs",
        "pods",
    ]
    TEMPLATE_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "CronJob"}
    INTERMEDIATE_OWNER_KINDS = {"ReplicaSet", "ReplicationController", "Job"}

    fix_summary = (
        "Red Hat build of OpenTelemetry 3.11.8 and later skip injection annotations that reference a resource "
        "in another namespace."
    )

    def run_rule(self) -> RuleResult:
        """Report cross-namespace injection annotations and installs that set CROSS_NAMESPACE_ACCESS=Open."""
        open_installs = []
        unreadable = []
        skipped: list[str] = []
        for install in self.get_fixed_installs():
            deployment = self.read_operator_deployment(install, self.WEBHOOK_DEPLOYMENT)
            if deployment is None:
                unreadable.append(f"deployment {install.namespace}/{self.WEBHOOK_DEPLOYMENT}")
            elif (
                self.get_container_env(deployment, self.CROSS_NAMESPACE_ACCESS_ENV) or ""
            ).lower() == self.OPEN_ACCESS:
                open_installs.append(
                    f"Deployment {install.namespace}/{self.WEBHOOK_DEPLOYMENT}: {self.CROSS_NAMESPACE_ACCESS_ENV}=Open"
                )
            logged = self._get_skipped_injections(install)
            if logged is None:
                unreadable.append(f"webhook logs in {install.namespace}")
            else:
                skipped.extend(logged)
        refs_header = (
            "Injection annotations referencing another namespace (still honored while CROSS_NAMESPACE_ACCESS=Open)"
            if open_installs
            else "Injection annotations referencing another namespace"
        )
        return self.build_result(
            [
                (
                    refs_header,
                    self._find_inventory_refs(self.list_custom_resources(self.INVENTORY_TYPES)),
                ),
                (
                    "Operator installs that re-enable cross-namespace injection",
                    open_installs,
                ),
            ],
            review_sections=[
                (
                    "Injections the operator webhook skipped",
                    list(dict.fromkeys(skipped)),
                ),
                (
                    "Operator data that could not be read",
                    unreadable,
                ),
            ],
        )

    def _get_skipped_injections(self, install: OperatorInstall) -> list[str] | None:
        """Return the injections the webhook logged as skipped, or None when its logs cannot be read."""
        rc, out, _ = self.oc_api.run_oc_command(
            "logs",
            ["-n", install.namespace, "-l", self.WEBHOOK_LABEL, "--since=86400s", "--limit-bytes=10485760"],
            raise_on_error=False,
        )
        if rc != 0:
            return None
        return [self._describe_skipped_injection(line) for line in out.splitlines() if self.SKIPPED_MARKER in line]

    @staticmethod
    def _describe_skipped_injection(line: str) -> str:
        try:
            entry = json.loads(line)
        except ValueError:
            return line.strip()
        pod = entry.get("name") or f"{entry.get('generateName', '')}*"
        key = entry.get("annotation", "sidecar.opentelemetry.io/inject")
        reference = entry.get("instrumentation") or entry.get("collector", "")
        return f"{entry.get('podNamespace', '')}/{pod}: {key}={reference}"

    def _find_inventory_refs(self, objects: list[dict[str, Any]]) -> list[str]:
        """Return cross-namespace injection annotations of namespaces, pod templates and other pods."""
        owners = {
            (
                obj.get("kind"),
                obj["metadata"].get("namespace"),
                obj["metadata"].get("name"),
            ): obj
            for obj in objects
            if obj.get("kind") in self.INTERMEDIATE_OWNER_KINDS
        }
        findings: list[str] = []
        for obj in objects:
            metadata = obj.get("metadata", {})
            kind = obj.get("kind", "")
            if metadata.get("deletionTimestamp") or kind in self.INTERMEDIATE_OWNER_KINDS:
                continue
            if kind == "Namespace":
                name = metadata.get("name", "")
                findings.extend(self._find_cross_namespace_refs(f"Namespace {name}", metadata.get("annotations"), name))
                continue

            namespace = metadata.get("namespace", "")
            if kind == "Pod":
                owner_kind, owner_name = self._get_pod_owner(obj, owners)
                if owner_kind in self.TEMPLATE_KINDS:
                    continue
                annotations = metadata.get("annotations")
            else:
                owner_kind, owner_name = kind, metadata.get("name", "")
                spec = obj.get("spec", {})
                template = spec.get("jobTemplate", {}).get("spec", {}) if kind == "CronJob" else spec
                annotations = template.get("template", {}).get("metadata", {}).get("annotations")
            findings.extend(
                self._find_cross_namespace_refs(f"{owner_kind} {namespace}/{owner_name}", annotations, namespace)
            )
        return list(dict.fromkeys(findings))

    def _find_cross_namespace_refs(
        self, description: str, annotations: dict[str, str] | None, own_namespace: str
    ) -> list[str]:
        """Return the injection annotations whose ``<namespace>/<name>`` value is not in ``own_namespace``."""
        findings = []
        for key, value in (annotations or {}).items():
            if not self._is_injection_annotation(key) or not self.NAMESPACED_REFERENCE.fullmatch(str(value)):
                continue
            if str(value).split("/", 1)[0] != own_namespace:
                findings.append(f"{description}: {key}={value}")
        return findings

    def _is_injection_annotation(self, key: str) -> bool:
        if key.endswith(self.CONTAINER_NAMES_SUFFIX):
            return False
        return key == self.SIDECAR_ANNOTATION or key.startswith(self.INSTRUMENTATION_ANNOTATION_PREFIX)

    @staticmethod
    def _get_controller(resource: dict[str, Any]) -> dict[str, Any] | None:
        for owner in resource.get("metadata", {}).get("ownerReferences") or []:
            if owner.get("controller"):
                return owner
        return None

    def _get_pod_owner(self, pod: dict[str, Any], owners: dict[tuple, dict[str, Any]]) -> tuple[str, str]:
        """Return the kind and name of the object that manages ``pod``.

        Resolves through the intermediate ReplicaSet, ReplicationController or Job.
        """
        metadata = pod.get("metadata", {})
        controller = self._get_controller(pod)
        if not controller:
            return "Pod", metadata.get("name", "")
        parent = owners.get((controller.get("kind"), metadata.get("namespace"), controller.get("name")))
        top_controller = self._get_controller(parent) if parent else None
        owner = top_controller or controller
        return owner.get("kind", ""), owner.get("name", "")
