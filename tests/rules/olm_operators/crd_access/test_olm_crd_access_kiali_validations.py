"""Tests for KialiCrdAccessCheck."""

import json

import pytest

from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_kiali_validations import (
    KialiCrdAccessCheck,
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

OPERATOR_NS = "openshift-operators"
OWNED_CRDS = ("kialis.kiali.io", "ossmconsoles.kiali.io")
KIALI_CRS_CMD = ("get", ("kialis.kiali.io,ossmconsoles.kiali.io", "-A", "-o", "json"))
FIXED_INSTALL = operator_install_cmds("kiali-ossm", OPERATOR_NS, "2.33.3", owned_crds=OWNED_CRDS)
OPERATOR_DEPLOYMENT_CMD = (
    "get",
    ("deployment", "kiali-operator", "-n", OPERATOR_NS, "-o", "json"),
)
CONSOLE_PLUGINS_CMD = ("get", ("consoleplugins.console.openshift.io", "-o", "json"))
CONSOLE_DEPLOYMENT_CMD = (
    "get",
    (
        "deployments",
        "-A",
        "--field-selector",
        "metadata.name=ossmconsole",
        "-o",
        "json",
    ),
)


def operator_deployment(env: list[dict[str, str]]) -> CmdOutput:
    container = {"name": "operator", "env": env}
    return CmdOutput(json.dumps({"spec": {"template": {"spec": {"containers": [container]}}}}))


ALLOWED_NAMESPACES = operator_deployment(
    [
        {
            "name": "KIALI_CR_ALLOWED_NAMESPACES",
            "value": "openshift-operators,istio-system",
        }
    ]
)
CONSOLE_PLUGIN = {"kind": "ConsolePlugin", "metadata": {"name": "ossmconsole"}}
CONSOLE_DEPLOYMENT = {
    "kind": "Deployment",
    "metadata": {"name": "ossmconsole", "namespace": "kiali-ns"},
}
PLUGIN_DEPLOYED = {
    CONSOLE_PLUGINS_CMD: items_output(CONSOLE_PLUGIN),
    CONSOLE_DEPLOYMENT_CMD: items_output(CONSOLE_DEPLOYMENT),
}
HEALTHY_CONSOLE = with_conditions(
    custom_resource("OSSMConsole", OPERATOR_NS, "ossmconsole"),
    {
        "type": "Successful",
        "status": "True",
        "message": "Last reconciliation succeeded",
    },
)

KIALI_REJECTED_MSG = (
    "The operator is forbidden from processing a Kiali CR in namespace [istio-system]. "
    "Approved namespaces: [openshift-operators]."
)
CONSOLE_REJECTED_MSG = "The operator is forbidden from processing an OSSMConsole CR in namespace [istio-system]."
HEALTHY = with_conditions(
    custom_resource("Kiali", OPERATOR_NS, "kiali"),
    {
        "type": "Successful",
        "status": "True",
        "message": "Last reconciliation succeeded",
    },
)
REJECTED_KIALI = with_conditions(
    custom_resource("Kiali", "istio-system", "kiali"),
    {"type": "Failure", "status": "True", "message": KIALI_REJECTED_MSG},
)
REJECTED_CONSOLE = with_conditions(
    custom_resource("OSSMConsole", "istio-system", "ossmconsole"),
    {"type": "Failure", "status": "True", "message": CONSOLE_REJECTED_MSG},
)
REJECTED_HEADER = "Kiali/OSSMConsole CRs the operator refuses to reconcile (approved namespaces: {})"
PLUGIN_HEADER = "OSSMConsole CRs exist but the console plugin is not deployed"
TRAILER = f"{KialiCrdAccessCheck.fix_summary}\n" "Resolution and details: https://access.redhat.com/kb/7151601"


class TestKialiCrdAccessCheck(RuleTestBase):
    """Test KialiCrdAccessCheck rule."""

    tested_type = KialiCrdAccessCheck

    scenario_prerequisite_not_fulfilled = [
        RuleScenarioParams("Kiali operator not installed", oc_cmd_output_dict=no_operator_cmds()),
        RuleScenarioParams(
            "operator still on an affected version",
            oc_cmd_output_dict=operator_install_cmds("kiali-ossm", OPERATOR_NS, "2.33.2", owned_crds=OWNED_CRDS),
        ),
    ]

    scenario_prerequisite_fulfilled = [
        RuleScenarioParams("first fixed version", oc_cmd_output_dict=FIXED_INSTALL),
        RuleScenarioParams(
            "later version",
            oc_cmd_output_dict=operator_install_cmds("kiali-ossm", OPERATOR_NS, "2.34.0", owned_crds=OWNED_CRDS),
        ),
    ]

    scenario_passed = [
        RuleScenarioParams(
            "CRs reconcile successfully",
            oc_cmd_output_dict={**FIXED_INSTALL, KIALI_CRS_CMD: items_output(HEALTHY)},
        ),
        RuleScenarioParams(
            "no Kiali CRs",
            oc_cmd_output_dict={**FIXED_INSTALL, KIALI_CRS_CMD: items_output()},
        ),
        RuleScenarioParams(
            "OSSMConsole CR with the console plugin deployed",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                KIALI_CRS_CMD: items_output(HEALTHY_CONSOLE),
                **PLUGIN_DEPLOYED,
            },
        ),
    ]

    REJECTED_CRS = {
        **FIXED_INSTALL,
        KIALI_CRS_CMD: items_output(HEALTHY, REJECTED_KIALI, REJECTED_CONSOLE),
    }
    REJECTED_FINDINGS = (
        "  Kiali istio-system/kiali: namespace not approved\n"
        "  OSSMConsole istio-system/ossmconsole: namespace not approved\n\n"
    )

    scenario_failed = [
        RuleScenarioParams(
            "rejected CRs, approved namespaces read from the operator deployment",
            oc_cmd_output_dict={
                **REJECTED_CRS,
                OPERATOR_DEPLOYMENT_CMD: ALLOWED_NAMESPACES,
                **PLUGIN_DEPLOYED,
            },
            failed_msg=REJECTED_HEADER.format("openshift-operators,istio-system") + ":\n" + REJECTED_FINDINGS + TRAILER,
        ),
        RuleScenarioParams(
            "rejected CRs, KIALI_CR_ALLOWED_NAMESPACES not set",
            oc_cmd_output_dict={
                **REJECTED_CRS,
                OPERATOR_DEPLOYMENT_CMD: operator_deployment([]),
                **PLUGIN_DEPLOYED,
            },
            failed_msg=REJECTED_HEADER.format("not set, only the operator namespace openshift-operators")
            + ":\n"
            + REJECTED_FINDINGS
            + TRAILER,
        ),
        RuleScenarioParams(
            "rejected CRs, operator deployment not readable",
            oc_cmd_output_dict={
                **REJECTED_CRS,
                OPERATOR_DEPLOYMENT_CMD: CmdOutput("", return_code=1, err="not found"),
                **PLUGIN_DEPLOYED,
            },
            failed_msg=REJECTED_HEADER.format("unknown, deployment kiali-operator not readable in openshift-operators")
            + ":\n"
            + REJECTED_FINDINGS
            + TRAILER,
        ),
    ]

    scenario_warning = [
        RuleScenarioParams(
            "OSSMConsole CR but no ConsolePlugin and no ossmconsole deployment",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                KIALI_CRS_CMD: items_output(HEALTHY_CONSOLE),
                CONSOLE_PLUGINS_CMD: items_output(),
                CONSOLE_DEPLOYMENT_CMD: items_output(),
            },
            failed_msg=(
                PLUGIN_HEADER + ":\n  ConsolePlugin ossmconsole not found\n  Deployment ossmconsole not found\n\n"
            )
            + TRAILER,
        ),
        RuleScenarioParams(
            "OSSMConsole CR, ConsolePlugin present but deployment missing",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                KIALI_CRS_CMD: items_output(HEALTHY_CONSOLE),
                CONSOLE_PLUGINS_CMD: items_output(CONSOLE_PLUGIN),
                CONSOLE_DEPLOYMENT_CMD: items_output(),
            },
            failed_msg=PLUGIN_HEADER + ":\n  Deployment ossmconsole not found\n\n" + TRAILER,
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
