"""Tests for EsoCrdAccessCheck."""

import pytest

from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_eso_validations import (
    EsoCrdAccessCheck,
)
from tests.pytest_tools.test_operator_base import CmdOutput
from tests.pytest_tools.test_rule_base import RuleScenarioParams, RuleTestBase
from tests.rules.olm_operators.crd_access.crd_access_test_helpers import (
    custom_resource,
    deployment_cmd,
    deployment_output,
    items_output,
    merge_installs,
    no_operator_cmds,
    operator_install_cmds,
)

PACKAGE = "openshift-external-secrets-operator"
OPERATOR_NS = "external-secrets-operator"
STORE_CRD = "secretstores.external-secrets.io"
VDS_CRD = "vaultdynamicsecrets.generators.external-secrets.io"
EXISTING_CRDS_CMD = (
    "get",
    ("crd", STORE_CRD, VDS_CRD, "--ignore-not-found", "-o", "name"),
)
STORES_CMD = ("get", (f"{STORE_CRD},{VDS_CRD}", "-A", "-o", "json"))
POLICIES_CMD = (
    "get",
    (
        "validatingadmissionpolicy,validatingadmissionpolicybinding",
        "-l",
        "app.kubernetes.io/managed-by=external-secrets-operator",
        "-o",
        "name",
    ),
)
BOTH_CRDS = CmdOutput(
    f"customresourcedefinition.apiextensions.k8s.io/{STORE_CRD}\n"
    f"customresourcedefinition.apiextensions.k8s.io/{VDS_CRD}\n"
)
POLICIES = CmdOutput(
    "validatingadmissionpolicy.admissionregistration.k8s.io/eso-vault-require-explicit-k8s-auth\n"
    "validatingadmissionpolicybinding.admissionregistration.k8s.io/eso-vault-require-explicit-k8s-auth\n"
)
VAULT_AUTH = {"mountPath": "kubernetes", "role": "app"}
SAFE_VAULT = custom_resource(
    "SecretStore",
    "tenant-a",
    "vault-explicit",
    {
        "provider": {
            "vault": {
                "server": "https://vault",
                "auth": {"kubernetes": {**VAULT_AUTH, "serviceAccountRef": {"name": "sa"}}},
            }
        }
    },
)
SAFE_AWS = custom_resource(
    "SecretStore",
    "tenant-a",
    "aws",
    {"provider": {"aws": {"service": "SecretsManager"}}},
)
AMBIENT_VAULT = custom_resource(
    "SecretStore",
    "tenant-a",
    "vault-ambient",
    {"provider": {"vault": {"server": "https://vault", "auth": {"kubernetes": VAULT_AUTH}}}},
)
AMBIENT_VDS = custom_resource(
    "VaultDynamicSecret",
    "tenant-b",
    "dynamic",
    {"provider": {"server": "https://vault", "auth": {"kubernetes": VAULT_AUTH}}},
)
GCP_WIF = custom_resource(
    "SecretStore",
    "tenant-b",
    "gcp",
    {"provider": {"gcpsm": {"auth": {"workloadIdentityFederation": {"credConfig": {"name": "cfg", "key": "k"}}}}}},
)
KUBERNETES_AUTHREF = custom_resource(
    "SecretStore",
    "tenant-c",
    "k8s",
    {"provider": {"kubernetes": {"authRef": {"name": "kubeconfig"}}}},
)


CONTROLLER = "external-secrets-operator-controller-manager"
CONTROLLER_CMD = deployment_cmd(CONTROLLER, OPERATOR_NS)


def _install(version="1.3.1", env_value=None, deployment=None):
    env = None if env_value is None else {"OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS": env_value}
    return {
        **operator_install_cmds(PACKAGE, OPERATOR_NS, version),
        CONTROLLER_CMD: deployment or deployment_output(env),
    }


SECOND_NS = "external-secrets-operator-2"
SECOND_CONTROLLER_CMD = deployment_cmd(CONTROLLER, SECOND_NS)


def _two_installs_cmds(first_env, second_env, *stores):
    def env(value):
        return None if value is None else {"OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS": value}

    second = {
        **operator_install_cmds(PACKAGE, SECOND_NS, "1.3.1"),
        SECOND_CONTROLLER_CMD: deployment_output(env(second_env)),
    }
    return {
        **merge_installs(_install(env_value=first_env), second),
        EXISTING_CRDS_CMD: BOTH_CRDS,
        STORES_CMD: items_output(*stores),
        POLICIES_CMD: POLICIES,
    }


def _cmds(*stores, env_value=None, policies=POLICIES, deployment=None):
    return {
        **_install(env_value=env_value, deployment=deployment),
        EXISTING_CRDS_CMD: BOTH_CRDS,
        STORES_CMD: items_output(*stores),
        POLICIES_CMD: policies,
    }


DENIED_SECTION = (
    "Namespaced External Secrets objects the admission policies now deny:\n"
    "  SecretStore tenant-a/vault-ambient: vault Kubernetes auth without secretRef or serviceAccountRef\n"
    "  VaultDynamicSecret tenant-b/dynamic: vault Kubernetes auth without secretRef or serviceAccountRef\n"
    "  SecretStore tenant-b/gcp: gcp provider uses auth.workloadIdentityFederation.credConfig\n"
    "  SecretStore tenant-c/k8s: kubernetes provider uses authRef\n\n"
)
TRAILER = f"{EsoCrdAccessCheck.fix_summary}\n" "Resolution and details: https://access.redhat.com/kb/7151671"


def _audit_only(*lines):
    return (
        "Objects the admission policies would deny, but their provider is only audited "
        "(OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS); they are denied once enforcement is enabled:\n"
        + "".join(f"  {line}\n" for line in lines)
        + "\n"
    )


VAULT_LINE = "SecretStore tenant-a/vault-ambient: vault Kubernetes auth without secretRef or serviceAccountRef"
GCP_LINE = "SecretStore tenant-b/gcp: gcp provider uses auth.workloadIdentityFederation.credConfig"


def _relaxed(value):
    return (
        "Operator installs that only audit unsafe SecretStores for some or all providers:\n"
        f"  {OPERATOR_NS}: OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS={value}\n\n"
    )


class TestEsoCrdAccessCheck(RuleTestBase):
    """Test EsoCrdAccessCheck rule."""

    tested_type = EsoCrdAccessCheck

    scenario_prerequisite_not_fulfilled = [
        RuleScenarioParams("operator not installed", oc_cmd_output_dict=no_operator_cmds()),
        RuleScenarioParams(
            "operator still on an affected version",
            oc_cmd_output_dict=_install("1.3.0"),
        ),
    ]

    scenario_prerequisite_fulfilled = [
        RuleScenarioParams("fixed 1.3 stream", oc_cmd_output_dict=_install("1.3.1")),
        RuleScenarioParams("fixed 1.2 stream", oc_cmd_output_dict=_install("1.2.2")),
    ]

    scenario_passed = [
        RuleScenarioParams("only explicit credentials", oc_cmd_output_dict=_cmds(SAFE_VAULT, SAFE_AWS)),
        RuleScenarioParams(
            "enforcement set to all",
            oc_cmd_output_dict=_cmds(SAFE_VAULT, env_value="all"),
        ),
        RuleScenarioParams(
            "list without known providers enforces every provider",
            oc_cmd_output_dict=_cmds(env_value="foo"),
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "stores created before the upgrade rely on ambient or controller credentials",
            oc_cmd_output_dict=_cmds(
                SAFE_VAULT,
                AMBIENT_VAULT,
                AMBIENT_VDS,
                GCP_WIF,
                KUBERNETES_AUTHREF,
                SAFE_AWS,
            ),
            failed_msg=DENIED_SECTION + TRAILER,
        ),
        RuleScenarioParams(
            "enforced provider fails while an audited provider is only a warning",
            oc_cmd_output_dict=_cmds(AMBIENT_VAULT, GCP_WIF, env_value="vault"),
            failed_msg=(
                "Namespaced External Secrets objects the admission policies now deny:\n"
                f"  {VAULT_LINE}\n\n" + _audit_only(GCP_LINE) + _relaxed("vault") + TRAILER
            ),
        ),
    ]

    scenario_failed_two_installs = [
        RuleScenarioParams(
            "a provider audited by only one of two installs is still denied",
            oc_cmd_output_dict=_two_installs_cmds("none", None, AMBIENT_VAULT),
            failed_msg=(
                "Namespaced External Secrets objects the admission policies now deny:\n"
                f"  {VAULT_LINE}\n\n" + _relaxed("none") + TRAILER
            ),
        ),
    ]

    scenario_warning_two_installs = [
        RuleScenarioParams(
            "a provider audited by every install is only a warning",
            oc_cmd_output_dict=_two_installs_cmds("none", "akeyless", AMBIENT_VAULT),
            failed_msg=(
                _audit_only(VAULT_LINE)
                + "Operator installs that only audit unsafe SecretStores for some or all providers:\n"
                f"  {OPERATOR_NS}: OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS=none\n"
                f"  {SECOND_NS}: OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS=akeyless\n\n" + TRAILER
            ),
        ),
    ]

    scenario_failed_unreadable = [
        RuleScenarioParams(
            "denied object still fails when the enforcement setting cannot be read",
            oc_cmd_output_dict=_cmds(AMBIENT_VAULT, deployment=CmdOutput("", return_code=1)),
            failed_msg=(
                "Namespaced External Secrets objects the admission policies now deny:\n"
                f"  {VAULT_LINE}\n\n"
                "Operator deployments that could not be read:\n"
                f"  {OPERATOR_NS}/{CONTROLLER}\n\n" + TRAILER
            ),
        ),
    ]

    scenario_warning = [
        RuleScenarioParams(
            "denied objects are only audited while every provider is in audit mode",
            oc_cmd_output_dict=_cmds(AMBIENT_VAULT, GCP_WIF, env_value="none"),
            failed_msg=_audit_only(VAULT_LINE, GCP_LINE) + _relaxed("none") + TRAILER,
        ),
        RuleScenarioParams(
            "audit-only enforcement for every provider",
            oc_cmd_output_dict=_cmds(SAFE_VAULT, env_value="none"),
            failed_msg=_relaxed("none") + TRAILER,
        ),
        RuleScenarioParams(
            "enforcement limited to some providers",
            oc_cmd_output_dict=_cmds(env_value="vault,akeyless"),
            failed_msg=_relaxed("vault,akeyless") + TRAILER,
        ),
        RuleScenarioParams(
            "operator controller deployment not readable",
            oc_cmd_output_dict=_cmds(SAFE_VAULT, deployment=CmdOutput("", return_code=1)),
            failed_msg=("Operator deployments that could not be read:\n" f"  {OPERATOR_NS}/{CONTROLLER}\n\n" + TRAILER),
        ),
        RuleScenarioParams(
            "operator-managed admission policies missing",
            oc_cmd_output_dict=_cmds(SAFE_VAULT, policies=CmdOutput("")),
            failed_msg=(
                "Operator-managed admission objects not found "
                "(app.kubernetes.io/managed-by=external-secrets-operator):\n"
                "  validatingadmissionpolicy\n  validatingadmissionpolicybinding\n\n" + TRAILER
            ),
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

    @pytest.mark.parametrize("scenario_params", scenario_failed_two_installs)
    def test_scenario_failed_two_installs(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_warning_two_installs)
    def test_scenario_warning_two_installs(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_warning(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed_unreadable)
    def test_scenario_failed_unreadable(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_warning)
    def test_scenario_warning(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_warning(self, scenario_params, tested_object)
