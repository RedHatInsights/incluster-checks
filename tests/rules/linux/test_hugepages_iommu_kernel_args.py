"""Tests for AreHugepagesIommuKernelArgsSet rule."""

import pytest

from in_cluster_checks.rules.linux.linux_validations import AreHugepagesIommuKernelArgsSet
from tests.pytest_tools.test_operator_base import CmdOutput
from tests.pytest_tools.test_rule_base import (
    RuleScenarioParams,
    RuleTestBase,
)


class TestAreHugepagesIommuKernelArgsSet(RuleTestBase):
    """Test AreHugepagesIommuKernelArgsSet rule."""

    tested_type = AreHugepagesIommuKernelArgsSet

    validation_cmd = "cat /proc/cmdline"

    cmdline_all_args_present = (
        "BOOT_IMAGE=(hd0,gpt3)/ostree/rhcos/vmlinuz-5.14.0-427.el9.x86_64"
        " root=UUID=abc123 rw rootflags=subvol=root"
        " module_blacklist=irdma default_hugepagesz=1G hugepagesz=1G hugepages=16"
        " intel_iommu=on iommu=pt pci=realloc=on"
    )

    cmdline_missing_all = (
        "BOOT_IMAGE=(hd0,gpt3)/ostree/rhcos/vmlinuz-5.14.0-427.el9.x86_64"
        " root=UUID=abc123 rw rootflags=subvol=root"
    )

    cmdline_missing_some = (
        "BOOT_IMAGE=(hd0,gpt3)/ostree/rhcos/vmlinuz-5.14.0-427.el9.x86_64"
        " root=UUID=abc123 rw rootflags=subvol=root"
        " module_blacklist=irdma default_hugepagesz=1G hugepagesz=1G hugepages=16"
    )

    cmdline_missing_iommu_only = (
        "BOOT_IMAGE=(hd0,gpt3)/ostree/rhcos/vmlinuz-5.14.0-427.el9.x86_64"
        " root=UUID=abc123 rw rootflags=subvol=root"
        " module_blacklist=irdma default_hugepagesz=1G hugepagesz=1G hugepages=16"
        " intel_iommu=on pci=realloc=on"
    )

    base_cmdline = "BOOT_IMAGE=/vmlinuz root=UUID=abc123 rw"

    cmdline_blacklist_list = (
        base_cmdline + " module_blacklist=foo,irdma,bar default_hugepagesz=1G hugepagesz=1G hugepages=16"
        " intel_iommu=on iommu=pt pci=realloc=on"
    )

    cmdline_iommu_off_then_on = (
        base_cmdline + " intel_iommu=off module_blacklist=irdma default_hugepagesz=1G hugepagesz=1G hugepages=16"
        " intel_iommu=on iommu=pt pci=realloc=on"
    )

    cmdline_iommu_on_then_off = (
        base_cmdline + " module_blacklist=irdma default_hugepagesz=1G hugepagesz=1G hugepages=16"
        " intel_iommu=on iommu=pt pci=realloc=on intel_iommu=off"
    )

    cmdline_hugepages_wrong_size = (
        base_cmdline + " module_blacklist=irdma default_hugepagesz=1G hugepagesz=1G hugepagesz=2M hugepages=16"
        " intel_iommu=on iommu=pt pci=realloc=on"
    )

    cmdline_hugepages_other_size_first = (
        base_cmdline + " module_blacklist=irdma default_hugepagesz=1G hugepagesz=2M hugepages=512"
        " hugepagesz=1G hugepages=16 intel_iommu=on iommu=pt pci=realloc=on"
    )

    cmdline_hugepages_default_size = (
        base_cmdline + " module_blacklist=irdma default_hugepagesz=1G hugepages=16 hugepagesz=1G"
        " intel_iommu=on iommu=pt pci=realloc=on"
    )

    scenario_passed = [
        RuleScenarioParams(
            "module_blacklist given as a comma-separated list",
            {validation_cmd: CmdOutput(cmdline_blacklist_list)},
        ),
        RuleScenarioParams(
            "intel_iommu=off overridden by a later intel_iommu=on",
            {validation_cmd: CmdOutput(cmdline_iommu_off_then_on)},
        ),
        RuleScenarioParams(
            "hugepages=16 paired with 1G after another size",
            {validation_cmd: CmdOutput(cmdline_hugepages_other_size_first)},
        ),
        RuleScenarioParams(
            "hugepages=16 applies to the default size 1G",
            {validation_cmd: CmdOutput(cmdline_hugepages_default_size)},
        ),
        RuleScenarioParams(
            "all required kernel arguments present",
            {validation_cmd: CmdOutput(cmdline_all_args_present)},
        ),
    ]

    scenario_failed = [
        RuleScenarioParams(
            "all kernel arguments missing",
            {validation_cmd: CmdOutput(cmdline_missing_all)},
            failed_msg=(
                "Missing required kernel arguments for Spectrum-X (99-kernel-args-hugepages):"
                " ['module_blacklist=irdma', 'default_hugepagesz=1G', 'hugepagesz=1G',"
                " 'hugepages=16', 'intel_iommu=on', 'iommu=pt', 'pci=realloc=on']"
            ),
        ),
        RuleScenarioParams(
            "some kernel arguments missing (iommu and pci)",
            {validation_cmd: CmdOutput(cmdline_missing_some)},
            failed_msg=(
                "Missing required kernel arguments for Spectrum-X (99-kernel-args-hugepages):"
                " ['intel_iommu=on', 'iommu=pt', 'pci=realloc=on']"
            ),
        ),
        RuleScenarioParams(
            "only iommu=pt missing",
            {validation_cmd: CmdOutput(cmdline_missing_iommu_only)},
            failed_msg=(
                "Missing required kernel arguments for Spectrum-X (99-kernel-args-hugepages):"
                " ['iommu=pt']"
            ),
        ),
        RuleScenarioParams(
            "intel_iommu=on overridden by a later intel_iommu=off",
            {validation_cmd: CmdOutput(cmdline_iommu_on_then_off)},
            failed_msg=(
                "Missing required kernel arguments for Spectrum-X (99-kernel-args-hugepages):"
                " ['intel_iommu=on']"
            ),
        ),
        RuleScenarioParams(
            "hugepages=16 applies to 2M, not 1G",
            {validation_cmd: CmdOutput(cmdline_hugepages_wrong_size)},
            failed_msg=(
                "Missing required kernel arguments for Spectrum-X (99-kernel-args-hugepages):"
                " ['hugepages=16']"
            ),
        ),
    ]

    @pytest.mark.parametrize("scenario_params", scenario_passed)
    def test_scenario_passed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_passed(self, scenario_params, tested_object)

    @pytest.mark.parametrize("scenario_params", scenario_failed)
    def test_scenario_failed(self, scenario_params, tested_object):
        RuleTestBase.test_scenario_failed(self, scenario_params, tested_object)
