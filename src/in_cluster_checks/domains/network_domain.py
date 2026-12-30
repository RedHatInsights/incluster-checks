"""
Network rule domain for OpenShift cluster.

Orchestrates network-related healthcheck validators.
Based on support/HealthChecks/flows/Network/network_flows_openshift.py
"""

from typing import List

from in_cluster_checks.core.domain import RuleDomain
from in_cluster_checks.rules.network.dns_validations import VerifyDnsReachability
from in_cluster_checks.rules.network.dpf_validations import DpuBondLacpHealth, OvnGeneveTunnelLocalIp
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


class NetworkValidationDomain(RuleDomain):
    """
    Network rule domain for OpenShift.

    Validates network health including OVS, OVN-Kubernetes, DPF, Whereabouts, and node connectivity.
    """

    def domain_name(self) -> str:
        """Get domain name."""
        return "network"

    def get_rule_classes(self) -> List[type]:
        """
        Get list of network validators to run.

        Returns:
            List of Rule classes
        """
        return [
            OvsInterfaceAndPortFound,
            OvsPhysicalPortHealthCheck,
            OvsBridgeInterfaceHealthCheck,
            VlanOvsAttachmentCheck,
            OvsProfileActivationCheck,
            OvnRoutingHealthCheck,
            BondDnsServersComparison,
            AreAllNodesConnected,
            VerifyBondedInterfacesUp,
            VerifyDnsReachability,
            NodesHaveOvnkubeNodePod,
            LogicalSwitchNodeValidator,
            MTUOverlayInterfaces,
            DpuBondLacpHealth,
            OvnGeneveTunnelLocalIp,
            VerifyAllNNCPsAvailable,
            VerifySriovOperatorConfigured,
            WhereaboutsDuplicateIPAddresses,
            WhereaboutsMissingPodrefs,
            WhereaboutsMissingAllocations,
            WhereaboutsExistingAllocations,
            AreNicInterfacesRenamedPerTemplate,
        ]
