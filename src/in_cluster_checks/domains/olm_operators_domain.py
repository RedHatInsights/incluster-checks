"""
OLM operator rule domain for OpenShift clusters.

Orchestrates checks for operators installed through Operator Lifecycle Manager (OLM), such as
problems caused by operator-specific CVE fixes.
"""

from typing import List

from in_cluster_checks.core.domain import RuleDomain
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_aap_validations import AapCrdAccessCheck
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_amq_broker_validations import (
    AmqBrokerCrdAccessCheck,
)
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_eso_validations import EsoCrdAccessCheck
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_kiali_validations import KialiCrdAccessCheck
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_opentelemetry_validations import (
    OpenTelemetryCrdAccessCheck,
)


class OlmOperatorsValidationDomain(RuleDomain):
    """
    OLM operator rule domain for OpenShift.

    Validates OLM-installed operators, including CR failures caused by the CVE-2026-133354
    (OLMv0 role aggregation) fixes changing access to the operators' CRDs.
    """

    def domain_name(self) -> str:
        """Get domain name."""
        return "olm_operators"

    def get_rule_classes(self) -> List[type]:
        """
        Get list of OLM operator validators to run.

        Returns:
            List of Rule classes
        """
        return [
            KialiCrdAccessCheck,
            OpenTelemetryCrdAccessCheck,
            AapCrdAccessCheck,
            EsoCrdAccessCheck,
            AmqBrokerCrdAccessCheck,
        ]
