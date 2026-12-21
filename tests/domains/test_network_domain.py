"""
Tests for NetworkValidationDomain.
"""

from unittest.mock import Mock

import pytest

from in_cluster_checks.domains.network_domain import NetworkValidationDomain
from in_cluster_checks.rules.network.dns_validations import VerifyDnsReachability
from in_cluster_checks.rules.network.dpf_validations import (
    DpuBondLacpHealth,
    OvnGeneveTunnelLocalIp,
)
from in_cluster_checks.rules.network.nmstate_validations import VerifyAllNNCPsAvailable
from in_cluster_checks.rules.network.node_connectivity_validations import (
    AreAllNodesConnected,
    BondDnsServersComparison,
    VerifyBondedInterfacesUp,
)
from in_cluster_checks.rules.network.ovnk8s_validations import (
    LogicalSwitchNodeValidator,
    MTUOverlayInterfaces,
    NodesHaveOvnkubeNodePod,
    OvnRoutingHealthCheck,
)
from in_cluster_checks.rules.network.ovs_validations import (
    OvsBridgeInterfaceHealthCheck,
    OvsInterfaceAndPortFound,
    OvsPhysicalPortHealthCheck,
    OvsProfileActivationCheck,
    VlanOvsAttachmentCheck,
)
from in_cluster_checks.rules.network.spectrum_x_nic_validations import AreNicInterfacesRenamedPerTemplate
from in_cluster_checks.rules.network.sriov_validations import VerifySriovOperatorConfigured
from in_cluster_checks.rules.network.whereabouts_validations import (
    WhereaboutsDuplicateIPAddresses,
    WhereaboutsExistingAllocations,
    WhereaboutsMissingAllocations,
    WhereaboutsMissingPodrefs,
)
from in_cluster_checks import global_config
from profiles.profile import Profiles


@pytest.fixture(autouse=True)
def setup_profiles():
    """Set up profiles for all tests in this module."""
    # Create minimal profile configuration
    profile = Profiles()
    profile['general'] = {'general'}  # Minimal profile: general includes only itself

    # Set global config
    global_config.profiles_hierarchy = profile
    global_config.active_profile = "general"

    yield

    # Cleanup
    global_config.profiles_hierarchy = Profiles()
    global_config.active_profile = ""


class TestNetworkRuleDomain:
    """Test NetworkValidationDomain."""

    def test_domain_name(self):
        """Test that domain_name returns correct value."""
        domain = NetworkValidationDomain()
        assert domain.domain_name() == "network"

    def test_get_rule_classes(self):
        """Test that get_rule_classes returns rule list."""
        domain = NetworkValidationDomain()
        rules = domain.get_rule_classes()

        assert isinstance(rules, list)
        assert len(rules) == 22
        assert OvsInterfaceAndPortFound in rules
        assert OvsPhysicalPortHealthCheck in rules
        assert OvsBridgeInterfaceHealthCheck in rules
        assert VlanOvsAttachmentCheck in rules
        assert OvsProfileActivationCheck in rules
        assert OvnRoutingHealthCheck in rules
        assert BondDnsServersComparison in rules
        assert AreAllNodesConnected in rules
        assert VerifyBondedInterfacesUp in rules
        assert NodesHaveOvnkubeNodePod in rules
        assert LogicalSwitchNodeValidator in rules
        assert MTUOverlayInterfaces in rules
        assert VerifyAllNNCPsAvailable in rules
        assert WhereaboutsDuplicateIPAddresses in rules
        assert WhereaboutsMissingPodrefs in rules
        assert WhereaboutsMissingAllocations in rules
        assert WhereaboutsExistingAllocations in rules
        assert DpuBondLacpHealth in rules
        assert OvnGeneveTunnelLocalIp in rules
        assert VerifyDnsReachability in rules
        assert AreNicInterfacesRenamedPerTemplate in rules
        assert VerifySriovOperatorConfigured in rules

    def test_verify_runs_validators(self):
        """Test that verify() runs validators on nodes."""
        domain = NetworkValidationDomain()

        # Create mock executor that returns valid nmcli output
        mock_executor = Mock()
        mock_executor.host_name = "test-node"
        mock_executor.ip = "192.168.1.10"
        mock_executor.roles = ["ALL_NODES"]  # Add roles for new pattern
        mock_executor.get_output_from_run_cmd.return_value = """ovs-if-phys  uuid1  ovs-interface  br-ex
ovs-port-phys  uuid2  ovs-port  bond0"""

        node_executors = {'test-node': mock_executor}

        result = domain.verify(node_executors)

        assert result['domain_name'] == 'network'
        assert 'details' in result
        assert 'test-node - 192.168.1.10' in result['details']

    def test_domain_inherits_from_validation_domain(self):
        """Test that NetworkValidationDomain inherits from RuleDomain."""
        from in_cluster_checks.core.domain import RuleDomain

        domain = NetworkValidationDomain()
        assert isinstance(domain, RuleDomain)
