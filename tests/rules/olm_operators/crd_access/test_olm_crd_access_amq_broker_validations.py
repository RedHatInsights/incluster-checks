"""Tests for AmqBrokerCrdAccessCheck."""

import json

import pytest

from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_amq_broker_validations import (
    AmqBrokerCrdAccessCheck,
)
from tests.pytest_tools.test_operator_base import CmdOutput
from tests.pytest_tools.test_rule_base import RuleScenarioParams, RuleTestBase
from tests.rules.olm_operators.crd_access.crd_access_test_helpers import (
    custom_resource,
    items_output,
    no_operator_cmds,
    operator_install_cmds,
    with_conditions,
)

PACKAGE = "amq-broker-rhel9"
AMQ_NS = "openshift-operators"
BROKER_CRD = "activemqartemises.broker.amq.io"
SCALEDOWN_CRD = "activemqartemisscaledowns.broker.amq.io"
EXISTING_CRDS_CMD = (
    "get",
    ("crd", BROKER_CRD, SCALEDOWN_CRD, "--ignore-not-found", "-o", "name"),
)
BROKER_RESOURCES_CMD = ("get", (f"{BROKER_CRD},{SCALEDOWN_CRD}", "-A", "-o", "json"))
DRAIN_PODS_CMD = ("get", ("pods", "-A", "-l", "drain-pod", "-o", "json"))
BOTH_CRDS = CmdOutput(
    f"customresourcedefinition.apiextensions.k8s.io/{BROKER_CRD}\n"
    f"customresourcedefinition.apiextensions.k8s.io/{SCALEDOWN_CRD}\n"
)


def _install(version, target_namespaces=""):
    return operator_install_cmds(PACKAGE, AMQ_NS, version, target_namespaces=target_namespaces)


def _broker(name, status, reason, message):
    return with_conditions(
        custom_resource("ActiveMQArtemis", "brokers", name),
        {"type": "Deployed", "status": status, "reason": reason, "message": message},
    )


def _drain_pod(name, phase, scc=None):
    pod = custom_resource("Pod", "brokers", name)
    pod["status"] = {"phase": phase}
    if scc:
        pod["metadata"]["annotations"] = {"openshift.io/scc": scc}
    return pod


def _sized_broker(name, size, **plan):
    plan = {"clustered": True, "persistenceEnabled": True, **plan}
    return with_conditions(
        custom_resource(
            "ActiveMQArtemis",
            "brokers",
            name,
            spec={"deploymentPlan": {"size": size, **plan}},
        ),
        {"type": "Deployed", "status": "True", "reason": "AllPodsReady", "message": ""},
    )


def _pvcs_cmd(*names):
    items = [{"metadata": {"name": name, "namespace": "brokers"}} for name in names]
    return {("get", ("pvc", "-n", "brokers", "-o", "json")): items_output(*items)}


def _pod_cmd(name, scc):
    pod = _drain_pod(name, "Running", scc)
    return {("get", ("pod", name, "-n", "brokers", "-o", "json")): CmdOutput(json.dumps(pod))}


FIXED_INSTALL = _install("7.14.2-opr-2")
HEALTHY_BROKER = _broker("healthy", "True", "AllPodsReady", "")
STALE_DRAIN = _broker("broker", "False", "ResourceError", "stale drain pod broker-ss-1 pending deletion")
MISSING_ORDINAL_ZERO = _broker("b2", "False", "ResourceError", 'pods "b2-ss-0" not found')
OTHER_ERROR = _broker("b3", "False", "ValidationError", "drain pod settings are invalid")
SCALEDOWN = custom_resource("ActiveMQArtemisScaledown", "brokers", "gitops-scaledown")


def _cmds(*resources, drain_pods=()):
    return {
        **FIXED_INSTALL,
        EXISTING_CRDS_CMD: BOTH_CRDS,
        BROKER_RESOURCES_CMD: items_output(*resources),
        DRAIN_PODS_CMD: items_output(*drain_pods),
    }


REVIEW_SECTIONS = (
    "Pending drain pods:\n  Pod brokers/broker-ss-3\n\n"
    "ActiveMQArtemisScaledown CRs:\n"
    "  ActiveMQArtemisScaledown brokers/gitops-scaledown\n\n"
)
TRAILER = f"{AmqBrokerCrdAccessCheck.fix_summary}\n" "Resolution and details: https://access.redhat.com/kb/7151660"


class TestAmqBrokerCrdAccessCheck(RuleTestBase):
    """Test AmqBrokerCrdAccessCheck rule."""

    tested_type = AmqBrokerCrdAccessCheck

    scenario_prerequisite_not_fulfilled = [
        RuleScenarioParams("AMQ Broker operator not installed", oc_cmd_output_dict=no_operator_cmds()),
        RuleScenarioParams(
            "operator still on an affected version",
            oc_cmd_output_dict=_install("7.14.2-opr-1"),
        ),
    ]

    scenario_prerequisite_fulfilled = [
        RuleScenarioParams("fixed version in AllNamespaces mode", oc_cmd_output_dict=FIXED_INSTALL),
        RuleScenarioParams(
            "fixed version in single-namespace mode (covered by the troubleshooting KCS)",
            oc_cmd_output_dict=_install("7.14.2-opr-2", target_namespaces=AMQ_NS),
        ),
    ]

    scenario_passed = [
        RuleScenarioParams(
            "standalone and non-persistent brokers never drain, so their PVCs are not read",
            oc_cmd_output_dict=_cmds(
                _sized_broker("standalone", 1, clustered=False),
                _sized_broker("ephemeral", 1, persistenceEnabled=False),
                drain_pods=[],
            ),
        ),
        RuleScenarioParams(
            "brokers deployed, unrelated errors and running drain pods ignored",
            oc_cmd_output_dict=_cmds(
                HEALTHY_BROKER,
                OTHER_ERROR,
                drain_pods=[_drain_pod("broker-ss-2", "Running")],
            ),
        ),
        RuleScenarioParams(
            "only the broker CRD exists and no brokers",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                EXISTING_CRDS_CMD: CmdOutput(f"customresourcedefinition.apiextensions.k8s.io/{BROKER_CRD}\n"),
                ("get", (BROKER_CRD, "-A", "-o", "json")): items_output(),
                DRAIN_PODS_CMD: items_output(),
            },
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "brokers blocked on drain errors and a Failed drain pod",
            oc_cmd_output_dict={
                **_cmds(
                    HEALTHY_BROKER,
                    STALE_DRAIN,
                    MISSING_ORDINAL_ZERO,
                    SCALEDOWN,
                    drain_pods=[
                        _drain_pod("b2-ss-1", "Failed"),
                        _drain_pod("broker-ss-3", "Pending"),
                    ],
                ),
                **_pod_cmd("b2-ss-0", None),
            },
            failed_msg=(
                "ActiveMQArtemis CRs blocked on a drain error:\n"
                "  ActiveMQArtemis brokers/broker: stale drain pod broker-ss-1 pending deletion\n"
                '  ActiveMQArtemis brokers/b2: pods "b2-ss-0" not found\n\n'
                "Failed drain pods:\n  Pod brokers/b2-ss-1\n\n" + REVIEW_SECTIONS + TRAILER
            ),
        ),
    ]

    scenario_failed_scc = [
        RuleScenarioParams(
            "Failed drain pod admitted under a different SCC than the broker pod",
            oc_cmd_output_dict={
                **_cmds(
                    HEALTHY_BROKER,
                    drain_pods=[_drain_pod("b2-ss-1", "Failed", "restricted-v2")],
                ),
                **_pod_cmd("b2-ss-0", "nonroot-v2"),
            },
            failed_msg=(
                "Failed drain pods:\n  Pod brokers/b2-ss-1\n\n"
                "Failed drain pods admitted under a different SCC than the broker pod (the drain pod cannot read "
                "the broker data on the PVC):\n"
                "  Pod brokers/b2-ss-1: SCC restricted-v2, but b2-ss-0 uses nonroot-v2\n\n" + TRAILER
            ),
        ),
        RuleScenarioParams(
            "PVCs and the broker pod could not be read",
            oc_cmd_output_dict=_cmds(
                _sized_broker("b", 1),
                drain_pods=[_drain_pod("b2-ss-1", "Failed", "restricted-v2")],
            )
            | {
                ("get", ("pvc", "-n", "brokers", "-o", "json")): CmdOutput("", return_code=1),
                ("get", ("pod", "b2-ss-0", "-n", "brokers", "-o", "json")): CmdOutput("", return_code=1),
            },
            failed_msg=(
                "Failed drain pods:\n  Pod brokers/b2-ss-1\n\n"
                "Operator data that could not be read:\n  pod brokers/b2-ss-0\n  PVCs in brokers\n\n" + TRAILER
            ),
        ),
    ]

    scenario_warning = [
        RuleScenarioParams(
            "PVC matching overlapping broker names is reported only when every candidate considers it orphaned",
            oc_cmd_output_dict=_cmds(_sized_broker("a", 1), _sized_broker("b-a", 3), drain_pods=[])
            | _pvcs_cmd("data-b-a-ss-0", "data-b-a-ss-2", "data-b-a-ss-4"),
            failed_msg=(
                "Orphaned PVCs (ordinal at or above spec.deploymentPlan.size; they are reclaimed by a drain):\n"
                "  PVC brokers/data-b-a-ss-4: broker a has size 1, b-a has size 3\n\n" + TRAILER
            ),
        ),
        RuleScenarioParams(
            "orphaned PVCs above the broker size",
            oc_cmd_output_dict=_cmds(
                _sized_broker("b", 1),
                _sized_broker("c", 2, messageMigration=True),
                _sized_broker("migration-off", 1, messageMigration=False),
                drain_pods=[],
            )
            | _pvcs_cmd(
                "data-b-ss-0",
                "data-b-ss-1",
                "data-b-ss-2",
                "data-c-ss-1",
                "data-c-ss-2",
                "data-migration-off-ss-3",
                "other",
            ),
            failed_msg=(
                "Orphaned PVCs (ordinal at or above spec.deploymentPlan.size; they are reclaimed by a drain):\n"
                "  PVC brokers/data-b-ss-1: broker b has size 1\n"
                "  PVC brokers/data-b-ss-2: broker b has size 1\n"
                "  PVC brokers/data-c-ss-2: broker c has size 2\n\n" + TRAILER
            ),
        ),
        RuleScenarioParams(
            "Pending drain pod and a recreated scaledown CR",
            oc_cmd_output_dict=_cmds(
                HEALTHY_BROKER,
                SCALEDOWN,
                drain_pods=[_drain_pod("broker-ss-3", "Pending")],
            ),
            failed_msg=REVIEW_SECTIONS + TRAILER,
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

    @pytest.mark.parametrize("scenario_params", scenario_failed_scc)
    def test_scenario_failed_scc(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_warning)
    def test_scenario_warning(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_warning(self, scenario_params, tested_object)
