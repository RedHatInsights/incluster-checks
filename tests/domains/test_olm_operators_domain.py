"""Tests for OLM operator validation domain."""

import pytest

from in_cluster_checks.domains.olm_operators_domain import OlmOperatorsValidationDomain
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_aap_validations import AapCrdAccessCheck
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_amq_broker_validations import (
    AmqBrokerCrdAccessCheck,
)
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_base import load_operators_data
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_eso_validations import EsoCrdAccessCheck
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_kiali_validations import KialiCrdAccessCheck
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_opentelemetry_validations import (
    OpenTelemetryCrdAccessCheck,
)


def test_olm_operators_domain_name():
    """Test domain name."""
    assert OlmOperatorsValidationDomain().domain_name() == "olm_operators"


def test_olm_operators_domain_rules():
    """Test domain returns correct rules."""
    rules = OlmOperatorsValidationDomain().get_rule_classes()

    assert len(rules) == 5
    assert len({rule.unique_name for rule in rules}) == len(rules)
    assert KialiCrdAccessCheck in rules
    assert OpenTelemetryCrdAccessCheck in rules
    assert AapCrdAccessCheck in rules
    assert EsoCrdAccessCheck in rules
    assert AmqBrokerCrdAccessCheck in rules


def test_operators_data_matches_rules():
    """Every crd_access_operators.json entry belongs to exactly one registered rule, and vice versa."""
    packages = [rule.operator_package_name for rule in OlmOperatorsValidationDomain().get_rule_classes()]
    assert sorted(packages) == sorted(load_operators_data())


@pytest.mark.parametrize("rule_class", OlmOperatorsValidationDomain().get_rule_classes())
def test_olm_operators_rules_have_kcs_traceability(rule_class):
    """Every rule records the logic date and KCS revisions (YYYY-MM-DD); links are built from kcs_sources."""
    assert len(rule_class.logic_date) == 10 and rule_class.logic_date.count("-") == 2
    assert rule_class.kcs_sources
    for kcs_id, kcs_date in rule_class.kcs_sources.items():
        assert kcs_id.isdigit()
        assert len(kcs_date) == 10 and kcs_date.count("-") == 2
        assert f"https://access.redhat.com/kb/{kcs_id}" in rule_class.get_links()
