"""Tests for AapCrdAccessCheck."""

import json

import pytest

from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_aap_validations import (
    AapCrdAccessCheck,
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

PACKAGE = "ansible-automation-platform-operator"
AAP_NS = "aap"
BACKUP_CRD = "automationcontrollerbackups.automationcontroller.ansible.com"
RESTORE_CRD = "automationcontrollerrestores.automationcontroller.ansible.com"
OWNED_CRDS = (
    BACKUP_CRD,
    RESTORE_CRD,
    "automationcontrollers.automationcontroller.ansible.com",
)
BACKUP_RESTORE_CMD = ("get", (f"{BACKUP_CRD},{RESTORE_CRD}", "-A", "-o", "json"))


def _install(version, channel="stable-2.5"):
    return operator_install_cmds(PACKAGE, AAP_NS, version, channel=channel, owned_crds=OWNED_CRDS)


LOGS_CMD = (
    "logs",
    (
        f"deployment/{PACKAGE}-controller-manager",
        "-n",
        AAP_NS,
        "--since=86400s",
        "--limit-bytes=10485760",
    ),
)
GATEWAY = f"{PACKAGE}-gateway"
GATEWAY_LOGS_CMD = (
    "logs",
    (f"deployment/{GATEWAY}", "-n", AAP_NS, "--since=86400s", "--limit-bytes=10485760"),
)
ADMIN_CMD = ("get", ("clusterrole", "admin", "-o", "json"))
OLMCONFIG_CMD = ("get", ("olmconfig", "cluster", "-o", "json"))


def _admin_role(*api_groups):
    return CmdOutput(json.dumps({"rules": [{"apiGroups": list(api_groups), "resources": ["*"]}]}))


ADMIN_WITH_AAP = _admin_role("", "automationcontroller.ansible.com")
ADMIN_WITHOUT_AAP = _admin_role("", "apps")
AGGREGATION_SECTION = (
    "AAP access for namespace admin/edit users (OLMv0 role aggregation change):\n"
    "  ClusterRole admin has no rules for ansible.com API groups: namespace admin/edit users and service accounts "
    "may lose access (403 Forbidden) to AAP custom resources"
)
FIXED_INSTALL = {
    **_install("2.5.0-0.1797555191"),
    LOGS_CMD: CmdOutput("starting manager\n"),
    ADMIN_CMD: ADMIN_WITH_AAP,
}
PVC_MISSING_MSG = '"backup-claim" does not exist, please create this pvc first'
HEALTHY_BACKUP = with_conditions(
    custom_resource("AutomationControllerBackup", AAP_NS, "nightly", {"backup_pvc": "local-claim"}),
    {"type": "Successful", "status": "True", "message": ""},
)
FAILED_BACKUP = with_conditions(
    custom_resource("AutomationControllerBackup", AAP_NS, "weekly", {"backup_pvc": "backup-claim"}),
    {"type": "Failure", "status": "True", "message": PVC_MISSING_MSG},
)
METRICS_BACKUP = with_conditions(
    custom_resource("MetricsServiceBackup", AAP_NS, "metrics", {}),
    {"type": "Failure", "status": "True", "message": PVC_MISSING_MSG},
)
LOG_LINE = '{"level":"error", "msg":"\\"backup-claim\\" does not exist, please create this pvc first"}'
IGNORED_NAMESPACE = custom_resource(
    "AutomationControllerRestore",
    AAP_NS,
    "restore-1",
    {"backup_pvc_namespace": "backups"},
)
IGNORED_SECTION = (
    "AAP Backup/Restore CRs that still set backup_pvc_namespace to another namespace:\n"
    "  AutomationControllerRestore aap/restore-1 -> backup_pvc_namespace: backups\n\n"
)
TRAILER = f"{AapCrdAccessCheck.fix_summary}\n" "Resolution and details: https://access.redhat.com/kb/7151611"


class TestAapCrdAccessCheck(RuleTestBase):
    """Test AapCrdAccessCheck rule."""

    tested_type = AapCrdAccessCheck

    scenario_prerequisite_not_fulfilled = [
        RuleScenarioParams("AAP operator not installed", oc_cmd_output_dict=no_operator_cmds()),
        RuleScenarioParams("affected build", oc_cmd_output_dict=_install("2.5.0-0.1797000000")),
        RuleScenarioParams(
            "cluster-scoped fix build on the namespace-scoped channel is still affected",
            oc_cmd_output_dict=_install("2.5.0-0.1797553799"),
        ),
    ]

    scenario_prerequisite_fulfilled = [
        RuleScenarioParams("fixed namespace-scoped build", oc_cmd_output_dict=FIXED_INSTALL),
        RuleScenarioParams(
            "fixed cluster-scoped build",
            oc_cmd_output_dict=_install("2.5.0-0.1797553799", channel="stable-2.5-cluster-scoped"),
        ),
    ]

    scenario_passed = [
        RuleScenarioParams(
            "backups succeed in their own namespace",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(HEALTHY_BACKUP),
            },
        ),
        RuleScenarioParams(
            "no Backup/Restore CRs",
            oc_cmd_output_dict={**FIXED_INSTALL, BACKUP_RESTORE_CMD: items_output()},
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "backup fails because its PVC only exists in another namespace",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(HEALTHY_BACKUP, FAILED_BACKUP, IGNORED_NAMESPACE),
            },
            failed_msg=(
                "AAP Backup/Restore CRs failing because the backup PVC is not in their own namespace:\n"
                f"  AutomationControllerBackup aap/weekly: {PVC_MISSING_MSG}\n\n" + IGNORED_SECTION + TRAILER
            ),
        ),
    ]

    scenario_failed_from_log = [
        RuleScenarioParams(
            "status has no message but the operator log reports the missing PVC (reported once)",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(HEALTHY_BACKUP),
                LOGS_CMD: CmdOutput(f"starting\n{LOG_LINE}\n{LOG_LINE}\n"),
            },
            failed_msg=("Operator log lines reporting the missing backup PVC:\n" f"  {LOG_LINE}\n\n" + TRAILER),
        ),
    ]

    scenario_failed_partial_log = [
        RuleScenarioParams(
            "findings are kept when the log of another Deployment cannot be read",
            oc_cmd_output_dict={
                **operator_install_cmds(
                    PACKAGE,
                    AAP_NS,
                    "2.5.0-0.1797555191",
                    channel="stable-2.5",
                    owned_crds=OWNED_CRDS,
                    extra_deployments=(GATEWAY,),
                ),
                BACKUP_RESTORE_CMD: items_output(HEALTHY_BACKUP),
                LOGS_CMD: CmdOutput(f"{LOG_LINE}\n"),
                GATEWAY_LOGS_CMD: CmdOutput("", return_code=1),
                ADMIN_CMD: ADMIN_WITH_AAP,
            },
            failed_msg=(
                "Operator log lines reporting the missing backup PVC:\n"
                f"  {LOG_LINE}\n\n"
                "Operator data that could not be read:\n"
                f"  operator log of deployment/{GATEWAY} in {AAP_NS}\n\n" + TRAILER
            ),
        ),
    ]

    scenario_passed_other_kind = [
        RuleScenarioParams(
            "kinds outside the KCS Symptom 1 list are not read for the status message",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(METRICS_BACKUP),
            },
        ),
    ]

    scenario_warning = [
        RuleScenarioParams(
            "role aggregation is disabled in OLMConfig",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(),
                ADMIN_CMD: ADMIN_WITHOUT_AAP,
                OLMCONFIG_CMD: CmdOutput(json.dumps({"spec": {"features": {"roleAggregation": {"disable": True}}}})),
            },
            failed_msg=(AGGREGATION_SECTION + " (OLMConfig cluster has roleAggregation.disable: true)\n\n" + TRAILER),
        ),
        RuleScenarioParams(
            "admin ClusterRole has no AAP rules and OLMConfig is not readable",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(),
                ADMIN_CMD: ADMIN_WITHOUT_AAP,
                OLMCONFIG_CMD: CmdOutput("", return_code=1),
            },
            failed_msg=AGGREGATION_SECTION + "\n\n" + TRAILER,
        ),
        RuleScenarioParams(
            "admin ClusterRole cannot be read",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(),
                ADMIN_CMD: CmdOutput("", return_code=1),
            },
            failed_msg=(
                "AAP access for namespace admin/edit users (OLMv0 role aggregation change):\n"
                "  ClusterRole admin could not be read, so it is unknown whether role aggregation is disabled\n\n"
                + TRAILER
            ),
        ),
        RuleScenarioParams(
            "operator log cannot be read",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(HEALTHY_BACKUP),
                LOGS_CMD: CmdOutput("", return_code=1),
            },
            failed_msg=(
                "Operator data that could not be read:\n"
                f"  operator log of deployment/{PACKAGE}-controller-manager in {AAP_NS}\n\n" + TRAILER
            ),
        ),
        RuleScenarioParams(
            "CR still sets the ignored backup_pvc_namespace",
            oc_cmd_output_dict={
                **FIXED_INSTALL,
                BACKUP_RESTORE_CMD: items_output(HEALTHY_BACKUP, IGNORED_NAMESPACE),
            },
            failed_msg=IGNORED_SECTION + TRAILER,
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

    @pytest.mark.parametrize("scenario_params", scenario_failed_from_log)
    def test_scenario_failed_from_log(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed_partial_log)
    def test_scenario_failed_partial_log(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_passed_other_kind)
    def test_scenario_passed_other_kind(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_warning)
    def test_scenario_warning(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_warning(self, scenario_params, tested_object)
