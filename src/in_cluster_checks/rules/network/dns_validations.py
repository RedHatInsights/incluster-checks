from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.core.operations import OrchestratorDataCollector
from in_cluster_checks.core.rule import Rule, RuleResult
from in_cluster_checks.core.rule_result import PrerequisiteResult
from in_cluster_checks.utils.enums import Objectives
from in_cluster_checks.utils.parsing_utils import parse_json
from in_cluster_checks.utils.safe_cmd_string import SafeCmdString


class DnsOperatorConfigCollector(OrchestratorDataCollector):
    """
    Fetch upstream DNS servers from DNS operator configuration.

    Queries the dns.operator.openshift.io/cluster resource and extracts
    upstream resolver addresses.
    """

    objective_hosts = [Objectives.ORCHESTRATOR]

    def collect_data(self, **kwargs) -> list[str]:
        """
        Get upstream DNS resolvers from DNS operator configuration.

        Returns:
            List of DNS server IP addresses or empty list if not configured
        """
        try:
            return_code, dns_config_output, stderr = self.oc_api.run_oc_command(
                "get", ["dns.operator.openshift.io/cluster", "-o", "json"], timeout=45
            )
        except UnExpectedSystemOutput as e:
            # DNS operator might not exist - check if it's a NotFound error
            error_msg = str(e).lower()
            if "notfound" in error_msg or "not found" in error_msg:
                return []
            # Other errors should propagate
            raise

        # If DNS operator resource doesn't exist, return empty list
        if return_code != 0:
            # Check both stdout and stderr for NotFound (can appear in either)
            combined_output = f"{dns_config_output} {stderr}"
            if "NotFound" in combined_output or "not found" in combined_output.lower():
                return []
            # Other errors should propagate
            raise UnExpectedSystemOutput(
                ip=self.get_host_ip(),
                cmd="oc get dns.operator.openshift.io/cluster -o json",
                output=f"{dns_config_output}\n{stderr}".strip(),
                message="Failed to query DNS operator config",
            )

        # Parse DNS config
        dns_config = parse_json(
            dns_config_output,
            "oc get dns.operator.openshift.io/cluster -o json",
            self.get_host_ip(),
        )

        spec = dns_config.get("spec", {})
        upstream_resolvers = spec.get("upstreamResolvers", {})
        upstreams = upstream_resolvers.get("upstreams", [])

        dns_servers = []
        for upstream in upstreams:
            # Only process Network type upstreams (not SystemResolvConf)
            if upstream.get("type") == "Network":
                address = upstream.get("address")
                if address:
                    dns_servers.append(address)

        return dns_servers


class VerifyDnsReachability(Rule):
    """
    Verify DNS server reachability.

    This validation checks if DNS servers respond on this node:
    1. Gets DNS servers from cluster DNS operator config
    2. If not found, reads DNS servers from /etc/resolv.conf on this node
    3. Probes each DNS server, preferring dig over ping
    4. Reports which DNS servers are reachable/unreachable from this node

    dig is preferred because DNS runs over UDP/TCP port 53: hardened DNS
    servers commonly drop ICMP echo requests while serving queries normally,
    so a ping-based check reports healthy servers as unreachable. ping is
    only used when dig is missing, and because its result is inconclusive a
    silent server is then reported as a warning rather than a failure.
    """

    objective_hosts = [Objectives.ALL_NODES]
    supported_profiles = {"general"}
    unique_name = "verify_dns_reachability"
    title = "Verify DNS server reachability"
    links = [
        "https://redhat.atlassian.net/wiki/spaces/PDRIVE/pages/418450933/Verify+DNS+reachability",
    ]
    RESOLV_CONF_PATH = "/etc/resolv.conf"
    DIG_TOOL = "dig"
    PING_TOOL = "ping"
    # Ordered by preference: dig probes DNS itself, ping only proves the host answers ICMP
    PROBE_TOOLS = (DIG_TOOL, PING_TOOL)
    # None until probed; "" once probed and neither tool was found
    _probe_tool: str | None = None

    def is_prerequisite_fulfilled(self) -> PrerequisiteResult:
        """
        Check if a DNS probe binary is available on this node.

        Returns:
            PrerequisiteResult indicating if dig or ping is available
        """
        if not self._find_probe_tool():
            return PrerequisiteResult.not_met("neither dig nor ping binary available on this node")

        return PrerequisiteResult.met()

    def _find_probe_tool(self) -> str:
        """
        Find the probe tool to use on this node, preferring dig over ping.

        Cached per node so the prerequisite check and run_rule do not repeat the lookup.

        Returns:
            Name of the first available tool, or empty string if none are available
        """
        if self._probe_tool is None:
            self._probe_tool = self._detect_probe_tool()

        return self._probe_tool

    def _detect_probe_tool(self) -> str:
        """
        Probe the node for an available tool, in PROBE_TOOLS preference order.

        Returns:
            Name of the first available tool, or empty string if none are available
        """
        for tool in self.PROBE_TOOLS:
            return_code, _, _ = self.run_cmd(SafeCmdString("which {tool}").format(tool=tool))
            if return_code == 0:
                return tool

        return ""

    def _build_probe_cmd(self, probe_tool: str, dns_server: str) -> SafeCmdString:
        """
        Build the reachability probe command for a single DNS server.

        Args:
            probe_tool: Tool to probe with (dig or ping)
            dns_server: DNS server IP address to probe

        Returns:
            SafeCmdString for the probe command
        """
        if probe_tool == self.DIG_TOOL:
            # Non-recursive root NS query: answerable by any DNS server from local data, so the
            # check never depends on upstream/internet recursion (relevant for disconnected clusters).
            return SafeCmdString("dig @{dns_ip} +time=2 +tries=1 +norecurse +short . NS").format(dns_ip=dns_server)

        return SafeCmdString("ping -c 1 -W 2 {dns_ip}").format(dns_ip=dns_server)

    def _is_dns_server_responding(self, probe_tool: str, dns_server: str) -> bool:
        """
        Check whether a single DNS server responds to the probe.

        dig returns 0 when the server replied (including NXDOMAIN/REFUSED) and 9 when no reply
        was received, so only the return code is meaningful - output may legitimately be empty.

        Args:
            probe_tool: Tool to probe with (dig or ping)
            dns_server: DNS server IP address to probe

        Returns:
            True if the server responded to the probe
        """
        return_code, _, _ = self.run_cmd(self._build_probe_cmd(probe_tool, dns_server))

        return return_code == 0

    def run_rule(self) -> RuleResult:
        """
        Check DNS server reachability from this node.

        Returns:
            RuleResult indicating DNS reachability status for this node
        """
        # Cluster-scoped config: collected once via the single orchestrator and cached across
        # node instances, so this yields {orchestrator_host_name: [dns_servers]} with one entry.
        dns_operator_config = self.run_data_collector(DnsOperatorConfigCollector)
        dns_servers = next(iter(dns_operator_config.values()), [])

        if dns_servers:
            source = "DNS operator upstream resolvers"
        else:
            # Read DNS servers from local /etc/resolv.conf on this node
            dns_servers = self._get_local_nameservers()
            source = self.RESOLV_CONF_PATH

        if not dns_servers:
            return RuleResult.failed(f"No DNS servers found at {source}")

        probe_tool = self._find_probe_tool()
        reachable = []
        unreachable = []

        for dns_server in dns_servers:
            if self._is_dns_server_responding(probe_tool, dns_server):
                reachable.append(dns_server)
            else:
                unreachable.append(dns_server)

        if unreachable:
            return self._build_unreachable_result(probe_tool, source, unreachable)

        reachable_list = ", ".join(reachable)
        return RuleResult.passed(f"All DNS servers from {source} are reachable: {reachable_list}")

    def _build_unreachable_result(self, probe_tool: str, source: str, unreachable: list[str]) -> RuleResult:
        """
        Build the result for DNS servers that did not answer the probe.

        A silent ICMP probe is inconclusive - DNS servers commonly block echo requests while
        serving queries normally - so ping-based findings are reported as a warning.

        Args:
            probe_tool: Tool used to probe (dig or ping)
            source: Where the DNS server list came from
            unreachable: DNS servers that did not respond

        Returns:
            RuleResult with FAILED status for dig probes, WARNING status for ping probes
        """
        unreachable_list = ", ".join(unreachable)

        if probe_tool == self.DIG_TOOL:
            return RuleResult.failed(
                f"Following DNS servers from {source} did not respond to a DNS query: {unreachable_list}"
            )

        return RuleResult.warning(
            f"dig is not available on this node, so DNS servers from {source} were probed with ICMP ping, "
            f"which they may block while still serving DNS. Did not respond to ping: {unreachable_list}"
        )

    def _get_local_nameservers(self) -> list[str]:
        """
        Read nameservers from /etc/resolv.conf on this node.

        Excludes the node's own IP addresses from the list, as they would
        be self-referential and not useful for DNS reachability testing.

        Returns:
            List of nameserver IP addresses excluding node's own IPs
        """
        if not self.file_utils.is_file_exist(self.RESOLV_CONF_PATH):
            return []

        resolv_conf_content = self.get_output_from_run_cmd(
            SafeCmdString("cat {path}").format(path=self.RESOLV_CONF_PATH)
        )

        # Get node's own IP addresses to exclude them
        node_ips = self._get_node_ips()

        nameservers = []
        for line in resolv_conf_content.splitlines():
            line = line.strip()
            if line.startswith("#") or not line:
                continue
            if line.startswith("nameserver"):
                parts = line.split()
                if len(parts) >= 2:
                    nameserver_ip = parts[1]
                    # Exclude node's own IP addresses
                    if nameserver_ip not in node_ips:
                        nameservers.append(nameserver_ip)

        return nameservers

    def _get_node_ips(self) -> list[str]:
        """
        Get all IP addresses of this node.

        Returns:
            List of IP addresses for this node
        """
        return_code, output, _ = self.run_cmd(SafeCmdString("hostname -I"))
        if return_code != 0 or not output:
            return []

        # hostname -I returns space-separated IPs
        return output.strip().split()
