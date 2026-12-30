"""Tests for OLM operator validation domain."""

import re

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

ALL_RULES = [
    KialiCrdAccessCheck,
    OpenTelemetryCrdAccessCheck,
    AapCrdAccessCheck,
    EsoCrdAccessCheck,
    AmqBrokerCrdAccessCheck,
]


def test_olm_operators_domain_name():
    """Test domain name."""
    assert OlmOperatorsValidationDomain().domain_name() == "olm_operators"


def test_olm_operators_domain_registers_all_rules():
    """The domain registers every CRD access rule."""
    assert sorted(OlmOperatorsValidationDomain().get_rule_classes(), key=lambda r: r.__name__) == sorted(
        ALL_RULES, key=lambda r: r.__name__
    )


@pytest.mark.parametrize("rule_class", ALL_RULES)
def test_olm_operators_rules_use_olm_upgrade_profile(rule_class):
    """CRD access rules run only under the verify-olm-upgrade-status profile."""
    assert rule_class.supported_profiles == {"verify-olm-upgrade-status"}


def test_operators_data_matches_rules():
    """Every crd_access_operators.json entry belongs to exactly one rule class, and vice versa."""
    assert len({rule.unique_name for rule in ALL_RULES}) == len(ALL_RULES)
    assert sorted(rule.operator_package_name for rule in ALL_RULES) == sorted(load_operators_data())


TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


@pytest.mark.parametrize("rule_class", ALL_RULES)
def test_olm_operators_rules_have_kcs_traceability(rule_class):
    """Every rule records the KCS revisions (UTC YYYY-MM-DDTHH:MM:SSZ); links are built from kcs_sources."""
    assert rule_class.kcs_sources
    for kcs_id, kcs_date in rule_class.kcs_sources.items():
        assert kcs_id.isdigit()
        assert TIMESTAMP.fullmatch(kcs_date)
        assert f"https://access.redhat.com/kb/{kcs_id}" in rule_class.get_links()
