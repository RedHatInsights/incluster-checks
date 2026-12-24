"""
OLM operator rule domain for OpenShift clusters.

Orchestrates checks for operators installed through Operator Lifecycle Manager (OLM), such as
problems caused by operator-specific CVE fixes.
"""

from typing import List

from in_cluster_checks.core.domain import RuleDomain


class OlmOperatorsValidationDomain(RuleDomain):
    """
    OLM operator rule domain for OpenShift.

    Validates OLM-installed operators, including CR failures caused by the OLMv0 role aggregation
    fixes changing access to the operators' CRDs.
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
        return []
