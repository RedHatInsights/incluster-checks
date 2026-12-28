"""Tests for OpenTelemetryCrdAccessCheck."""

from typing import Any

import pytest

from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_opentelemetry_validations import (
    OpenTelemetryCrdAccessCheck,
)
from tests.pytest_tools.test_operator_base import CmdOutput
from tests.pytest_tools.test_rule_base import RuleScenarioParams, RuleTestBase
from tests.rules.olm_operators.crd_access.crd_access_test_helpers import (
    deployment_cmd,
    deployment_output,
    items_output,
    no_operator_cmds,
    operator_install_cmds,
)

PACKAGE = "opentelemetry-product"
OPERATOR_NS = "openshift-opentelemetry-operator"
FIXED_VERSION = "0.158.0-202612181007"
INVENTORY_CMD = (
    "get",
    (
        "namespaces,deployments,statefulsets,daemonsets,cronjobs,replicasets,replicationcontrollers,jobs,pods",
        "-A",
        "-o",
        "json",
    ),
)
WEBHOOK_CMD = deployment_cmd("opentelemetry-operator-webhook", OPERATOR_NS)
LOGS_CMD = (
    "logs",
    (
        "-n",
        OPERATOR_NS,
        "-l",
        "app.kubernetes.io/component=webhook",
        "--since=86400s",
        "--limit-bytes=10485760",
    ),
)
SKIPPED_LOGS = CmdOutput(
    "\n".join(
        [
            '{"level":"INFO","message":"starting webhook"}',
            '{"level":"INFO","message":"skipping auto-instrumentation injection, the referenced Instrumentation is in '
            'another namespace","podNamespace":"my-app","name":"","generateName":"java-app-c76465d97-",'
            '"annotation":"instrumentation.opentelemetry.io/inject-java",'
            '"instrumentation":"observability/java-instrumentation"}',
            '{"level":"INFO","message":"skipping sidecar injection, the referenced OpenTelemetry Collector is in '
            'another namespace","podNamespace":"my-app","name":"sidecar-pod","collector":"observability/sidecar"}',
            '{"level":"INFO","message":"skipping auto-instrumentation injection, the referenced Instrumentation is in '
            'another namespace","podNamespace":"my-app","name":"","generateName":"java-app-c76465d97-",'
            '"annotation":"instrumentation.opentelemetry.io/inject-java",'
            '"instrumentation":"observability/java-instrumentation"}',
            "not json, but is in another namespace",
        ]
    )
)
FIXED_INSTALL = {
    **operator_install_cmds(PACKAGE, OPERATOR_NS, FIXED_VERSION),
    WEBHOOK_CMD: deployment_output({"CROSS_NAMESPACE_ACCESS": "Disabled"}),
    LOGS_CMD: CmdOutput(""),
}
SIDECAR = "sidecar.opentelemetry.io/inject"
JAVA = "instrumentation.opentelemetry.io/inject-java"
PYTHON = "instrumentation.opentelemetry.io/inject-python"


def _obj(kind, name, namespace="my-app", annotations=None, owner=None, template=None):
    metadata: dict[str, Any] = {"name": name}
    if kind != "Namespace":
        metadata["namespace"] = namespace
    if annotations is not None:
        metadata["annotations"] = annotations
    if owner:
        metadata["ownerReferences"] = [{"kind": owner[0], "name": owner[1], "controller": True}]
    obj: dict[str, Any] = {"kind": kind, "metadata": metadata}
    if template is not None:
        pod_template = {"template": {"metadata": {"annotations": template}}}
        obj["spec"] = {"jobTemplate": {"spec": pod_template}} if kind == "CronJob" else pod_template
    return obj


LOCAL_OBJECTS = [
    _obj("Namespace", "my-app", annotations={SIDECAR: "true"}),
    _obj("Deployment", "local", template={SIDECAR: "my-app/sidecar", JAVA: "true"}),
    _obj(
        "Deployment",
        "odd",
        template={SIDECAR: "a/b/c", JAVA: "Obs/Name", PYTHON: "other/"},
    ),
]
CROSS_NAMESPACE_OBJECTS = [
    _obj("Namespace", "my-app", annotations={SIDECAR: "observability/sidecar-collector"}),
    _obj("Deployment", "checkout", template={JAVA: "observability/java-instrumentation"}),
    _obj("ReplicaSet", "checkout-7d9", owner=("Deployment", "checkout")),
    _obj(
        "Pod",
        "checkout-7d9-a",
        annotations={JAVA: "observability/java-instrumentation"},
        owner=("ReplicaSet", "checkout-7d9"),
    ),
    _obj("CronJob", "report", template={PYTHON: "observability/python-instrumentation"}),
    _obj("Job", "report-123", owner=("CronJob", "report")),
    _obj(
        "Pod",
        "report-123-a",
        annotations={PYTHON: "observability/python-instrumentation"},
        owner=("Job", "report-123"),
    ),
    _obj("Job", "nightly"),
    _obj(
        "Pod",
        "nightly-a",
        annotations={PYTHON: "observability/python-instrumentation"},
        owner=("Job", "nightly"),
    ),
    _obj(
        "Pod",
        "nightly-b",
        annotations={PYTHON: "observability/python-instrumentation"},
        owner=("Job", "nightly"),
    ),
    _obj("ReplicationController", "legacy-1", owner=("DeploymentConfig", "legacy")),
    _obj(
        "Pod",
        "legacy-1-a",
        annotations={JAVA: "observability/java-instrumentation"},
        owner=("ReplicationController", "legacy-1"),
    ),
    _obj("Pod", "debug", annotations={JAVA: "observability/java-instrumentation"}),
]
CROSS_NAMESPACE_REFS = (
    f"  Namespace my-app: {SIDECAR}=observability/sidecar-collector\n"
    f"  Deployment my-app/checkout: {JAVA}=observability/java-instrumentation\n"
    f"  CronJob my-app/report: {PYTHON}=observability/python-instrumentation\n"
    f"  Job my-app/nightly: {PYTHON}=observability/python-instrumentation\n"
    f"  DeploymentConfig my-app/legacy: {JAVA}=observability/java-instrumentation\n"
    f"  Pod my-app/debug: {JAVA}=observability/java-instrumentation\n\n"
)
OPEN_SECTION = (
    "Operator installs that re-enable cross-namespace injection:\n"
    f"  Deployment {OPERATOR_NS}/opentelemetry-operator-webhook: CROSS_NAMESPACE_ACCESS=Open\n\n"
)
TRAILER = f"{OpenTelemetryCrdAccessCheck.fix_summary}\n" "Resolution and details: https://access.redhat.com/kb/7151609"
OPEN_INSTALL = {
    **FIXED_INSTALL,
    WEBHOOK_CMD: deployment_output({"CROSS_NAMESPACE_ACCESS": "Open"}),
}
UNREADABLE_INSTALL = {**FIXED_INSTALL, WEBHOOK_CMD: CmdOutput("", return_code=1)}
UNREADABLE_SECTION = (
    "Operator data that could not be read:\n" f"  deployment {OPERATOR_NS}/opentelemetry-operator-webhook\n\n"
)
SKIPPED_SECTION = (
    "Injections the operator webhook skipped:\n"
    f"  my-app/java-app-c76465d97-*: {JAVA}=observability/java-instrumentation\n"
    f"  my-app/sidecar-pod: {SIDECAR}=observability/sidecar\n"
    "  not json, but is in another namespace\n\n"
)
UNREADABLE_LOGS_SECTION = "Operator data that could not be read:\n" f"  webhook logs in {OPERATOR_NS}\n\n"


class TestOpenTelemetryCrdAccessCheck(RuleTestBase):
    """Test OpenTelemetryCrdAccessCheck rule."""

    tested_type = OpenTelemetryCrdAccessCheck

    scenario_prerequisite_not_fulfilled = [
        RuleScenarioParams("operator not installed", oc_cmd_output_dict=no_operator_cmds()),
        RuleScenarioParams(
            "operator still on an affected version",
            oc_cmd_output_dict=operator_install_cmds(PACKAGE, OPERATOR_NS, "0.157.9-2"),
        ),
    ]

    scenario_prerequisite_fulfilled = [
        RuleScenarioParams("fixed version (3.11.8)", oc_cmd_output_dict=FIXED_INSTALL),
    ]

    scenario_passed = [
        RuleScenarioParams(
            "injection references only the pod's own namespace or true",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                INVENTORY_CMD: items_output(*LOCAL_OBJECTS),
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "workloads, namespaces and other pods reference another namespace",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                INVENTORY_CMD: items_output(*LOCAL_OBJECTS, *CROSS_NAMESPACE_OBJECTS),
            },
            failed_msg=("Injection annotations referencing another namespace:\n" + CROSS_NAMESPACE_REFS + TRAILER),
        ),
        RuleScenarioParams(
            "CROSS_NAMESPACE_ACCESS=Open re-enables cross-namespace injection",
            oc_cmd_output_dict={
                **OPEN_INSTALL,
                INVENTORY_CMD: items_output(*CROSS_NAMESPACE_OBJECTS),
            },
            failed_msg=(
                "Injection annotations referencing another namespace (still honored while "
                "CROSS_NAMESPACE_ACCESS=Open):\n" + CROSS_NAMESPACE_REFS + OPEN_SECTION + TRAILER
            ),
        ),
    ]

    scenario_warning = [
        RuleScenarioParams(
            "operator webhook deployment not readable",
            oc_cmd_output_dict={
                **UNREADABLE_INSTALL,
                INVENTORY_CMD: items_output(*LOCAL_OBJECTS),
            },
            failed_msg=UNREADABLE_SECTION + TRAILER,
        ),
        RuleScenarioParams(
            "webhook logged skipped injections",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                LOGS_CMD: SKIPPED_LOGS,
                INVENTORY_CMD: items_output(*LOCAL_OBJECTS),
            },
            failed_msg=SKIPPED_SECTION + TRAILER,
        ),
        RuleScenarioParams(
            "webhook logs not readable",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                LOGS_CMD: CmdOutput("", return_code=1),
                INVENTORY_CMD: items_output(*LOCAL_OBJECTS),
            },
            failed_msg=UNREADABLE_LOGS_SECTION + TRAILER,
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_prerequisite_not_fulfilled)
    def test_prerequisite_not_fulfilled(self, scenario_params, tested_object):
        RuleTestBase.test_prerequisite_not_fulfilled(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_prerequisite_fulfilled)
    def test_prerequisite_fulfilled(self, scenario_params, tested_object):
        RuleTestBase.test_prerequisite_fulfilled(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_warning)
    def test_scenario_warning(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_warning(self, scenario_params, tested_object)
