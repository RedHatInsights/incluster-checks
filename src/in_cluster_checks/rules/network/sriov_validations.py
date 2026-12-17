"""
SR-IOV Network Operator validations for OpenShift clusters.

Validates that the SR-IOV Network Operator is correctly configured for
NVIDIA Spectrum-X deployments.
"""

import openshift_client as oc

from in_cluster_checks.core.rule_result import PrerequisiteResult, RuleResult
from in_cluster_checks.rules.k8s.subscription_operator_validations import SubscriptionOperatorRule
from in_cluster_checks.utils.enums import Objectives


class VerifySriovOperatorConfigured(SubscriptionOperatorRule):
    """Verify the SR-IOV Network Operator is installed and correctly configured.

    Checks that the `SriovOperatorConfig` resource has the `manageSoftwareBridges`
    feature gate enabled, that the operator's pods in the
    openshift-sriov-network-operator namespace are Running and Ready, and that
    the operator subscription has the NVIDIA OVS-CNI image override applied
    (required to avoid validation pods getting stuck due to missing ovs-cni
    binaries).

    Reference: https://github.com/sdambo-git/spc-x-host-configuration#configuring-sriov-operator
    """

    objective_hosts = [Objectives.ORCHESTRATOR]
    unique_name = "is_sriov_operator_configured"
    title = "Verify SR-IOV Network Operator is configured correctly"
    supported_profiles = {"spectrum-x"}
    links = [
        "https://redhat.atlassian.net/wiki/spaces/PDRIVE/pages/505184364",
        "https://github.com/sdambo-git/spc-x-host-configuration#configuring-sriov-operator",
    ]

    operator_subscription_name = "sriov-network-operator"
    operator_display_name = "SR-IOV Network"

    # Spectrum-X requires the SR-IOV operator in this namespace; the subscription, config and pods are all read from it.
    SRIOV_NAMESPACE = "openshift-sriov-network-operator"
    SRIOV_OPERATOR_CONFIG_NAME = "default"
    OVS_CNI_ENV_VAR = "OVS_CNI_IMAGE"

    def is_prerequisite_fulfilled(self) -> PrerequisiteResult:
        return PrerequisiteResult.met()

    def run_rule(self):
        """Verify the operator subscription, SriovOperatorConfig, operator pods, and the OVS-CNI override."""
        subscription = self._find_sriov_subscription()
        if subscription is None:
            return RuleResult.failed(
                f"Subscription/{self.operator_subscription_name} not found in {self.SRIOV_NAMESPACE} namespace. "
                "Spectrum-X requires the SR-IOV Network Operator to be installed in this namespace."
            )

        errors = []
        errors.extend(self._verify_operator_config())
        errors.extend(self.validate_namespace_pods_health(self.SRIOV_NAMESPACE))
        errors.extend(self._verify_ovs_cni_override(subscription))

        if errors:
            return RuleResult.failed("\n\n".join(errors))

        return RuleResult.passed()

    def _find_sriov_subscription(self) -> dict | None:
        """Return the SR-IOV operator Subscription in its namespace, or None if it is not installed."""
        subscriptions_data = self.oc_api.get_operator_subscriptions(namespace=self.SRIOV_NAMESPACE)
        for sub in subscriptions_data.get("items", []):
            if sub.get("spec", {}).get("name") == self.operator_subscription_name:
                return sub
        return None

    def _verify_operator_config(self) -> list[str]:
        """Verify the SriovOperatorConfig exists with manageSoftwareBridges enabled.

        Returns:
            List of error messages. Empty list if the config is valid.
        """
        try:
            config = self.oc_api.select_single_resource(
                f"sriovoperatorconfig/{self.SRIOV_OPERATOR_CONFIG_NAME}",
                namespace=self.SRIOV_NAMESPACE,
            )
        except oc.OpenShiftPythonException as e:
            if not self._is_missing_crd_error(e):
                raise
            config = None

        if config is None:
            return [
                f"SriovOperatorConfig/{self.SRIOV_OPERATOR_CONFIG_NAME} not found "
                f"in {self.SRIOV_NAMESPACE} namespace"
            ]

        feature_gates = config.as_dict().get("spec", {}).get("featureGates", {})
        if not feature_gates.get("manageSoftwareBridges"):
            return [
                f"SriovOperatorConfig/{self.SRIOV_OPERATOR_CONFIG_NAME} has the "
                "manageSoftwareBridges feature gate disabled"
            ]

        return []

    @staticmethod
    def _is_missing_crd_error(error: Exception) -> bool:
        """Return True if the oc error means the SriovOperatorConfig resource type is not installed."""
        error_msg = str(error).lower()
        return "doesn't have a resource type" in error_msg or "no matches for kind" in error_msg

    def _verify_ovs_cni_override(self, subscription: dict) -> list[str]:
        """Verify the operator subscription has the OVS_CNI_IMAGE env var override.

        Args:
            subscription: The SR-IOV operator Subscription resource.

        Returns:
            List of error messages. Empty list if the override is present.
        """
        env_vars = subscription.get("spec", {}).get("config", {}).get("env", [])
        if any(env.get("name") == self.OVS_CNI_ENV_VAR and env.get("value") for env in env_vars):
            return []

        return [
            f"Subscription/{self.operator_subscription_name} is missing the "
            f"{self.OVS_CNI_ENV_VAR} environment variable override"
        ]
