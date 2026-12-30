"""Tests for OcApiUtils - select_resources error handling."""

import subprocess
from unittest.mock import Mock, patch

import pytest
from openshift_client import OpenShiftPythonException

from in_cluster_checks import global_config
from in_cluster_checks.core.exceptions import UnExpectedSystemOutput
from in_cluster_checks.utils.oc_api_utils import OcApiUtils
from in_cluster_checks.utils.safe_cmd_string import SafeCmdString


@pytest.fixture
def mock_operator():
    operator = Mock()
    operator._add_cmd_to_log = Mock()
    operator.get_host_ip.return_value = "10.0.0.1"
    return operator


@pytest.fixture
def oc_api(mock_operator):
    return OcApiUtils(mock_operator)


@pytest.fixture(autouse=True)
def disable_debug():
    original = global_config.debug_rule_flag
    global_config.debug_rule_flag = False
    yield
    global_config.debug_rule_flag = original


class TestSelectResources:
    """Test select_resources behavior."""

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_openshift_exception_propagates(self, mock_oc, oc_api):
        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.selector.side_effect = OpenShiftPythonException("Unable to read object")

        with pytest.raises(OpenShiftPythonException, match="Unable to read object"):
            oc_api.select_resources("faketype")

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_success_returns_objects(self, mock_oc, oc_api):
        mock_obj1 = Mock()
        mock_obj2 = Mock()
        mock_selector = Mock()
        mock_selector.objects.return_value = [mock_obj1, mock_obj2]

        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.selector.return_value = mock_selector

        result = oc_api.select_resources("pod")

        assert result == [mock_obj1, mock_obj2]

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_single_returns_object(self, mock_oc, oc_api):
        mock_obj = Mock()
        mock_selector = Mock()
        mock_selector.object.return_value = mock_obj

        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.selector.return_value = mock_selector

        result = oc_api.select_single_resource("network.operator/cluster")

        assert result == mock_obj
        mock_selector.object.assert_called_once_with(ignore_not_found=True)

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_single_not_found_returns_none(self, mock_oc, oc_api):
        mock_selector = Mock()
        mock_selector.object.return_value = None

        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.selector.return_value = mock_selector

        result = oc_api.select_single_resource("namespace/nonexistent")

        assert result is None
        mock_selector.object.assert_called_once_with(ignore_not_found=True)

    def test_validates_mutually_exclusive_params(self, oc_api):
        with pytest.raises(ValueError, match="Cannot specify both"):
            oc_api.select_resources("pod", namespace="default", all_namespaces=True)

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_field_selector_passed_as_dict(self, mock_oc, oc_api):
        mock_selector = Mock()
        mock_selector.objects.return_value = []

        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.selector.return_value = mock_selector

        field_selector = {"!status.phase": "Succeeded"}
        oc_api.select_resources("pod", namespace="openshift-etcd", field_selector=field_selector)

        call_kwargs = mock_oc.selector.call_args
        assert call_kwargs.kwargs["field_selectors"] == {"!status.phase": "Succeeded"}
        assert isinstance(call_kwargs.kwargs["field_selectors"], dict)

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_get_pods_passes_field_selector_to_select_resources(self, mock_oc, oc_api):
        mock_selector = Mock()
        mock_selector.objects.return_value = []

        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.project.return_value.__enter__ = Mock()
        mock_oc.project.return_value.__exit__ = Mock(return_value=False)
        mock_oc.selector.return_value = mock_selector

        field_selector = {"!status.phase": "Succeeded"}
        oc_api.get_pods(namespace="openshift-etcd", field_selector=field_selector)

        call_kwargs = mock_oc.selector.call_args
        assert call_kwargs.kwargs["field_selectors"] == {"!status.phase": "Succeeded"}


class TestResourceLimit:
    """A local oc that cannot create a process or thread marks the operator, and returns as before."""

    OC_THREAD_ERROR = "runtime/cgo: pthread_create failed: Resource temporarily unavailable"

    @staticmethod
    def _invoke_result(mock_oc, rc, out, err):
        mock_oc.timeout.return_value.__enter__ = Mock()
        mock_oc.timeout.return_value.__exit__ = Mock(return_value=False)
        mock_oc.project.return_value.__enter__ = Mock()
        mock_oc.project.return_value.__exit__ = Mock(return_value=False)
        mock_oc.invoke.return_value = Mock(
            status=Mock(return_value=rc), out=Mock(return_value=out), err=Mock(return_value=err)
        )

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_run_oc_command_without_raise_marks_operator(self, mock_oc, oc_api, mock_operator):
        self._invoke_result(mock_oc, 2, "", self.OC_THREAD_ERROR)

        assert oc_api.run_oc_command("get", ["nodes"], raise_on_error=False) == (2, "", self.OC_THREAD_ERROR)
        mock_operator._note_resource_limit.assert_called_once_with("oc get nodes", 2, self.OC_THREAD_ERROR)

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_run_rsh_cmd_checks_the_result(self, mock_oc, oc_api, mock_operator):
        self._invoke_result(mock_oc, 2, "", self.OC_THREAD_ERROR)

        assert oc_api.run_rsh_cmd("ns", "pod", SafeCmdString("etcdctl version")) == (2, "", self.OC_THREAD_ERROR)
        mock_operator._note_resource_limit.assert_called_once_with("etcdctl version", 2, self.OC_THREAD_ERROR)

    @pytest.mark.parametrize(
        ("error", "marked"),
        [(RuntimeError("can't start new thread"), True), (RuntimeError("connection refused"), False)],
    )
    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_run_rsh_cmd_exception_marks_operator_only_for_the_limit(
        self, mock_oc, error, marked, oc_api, mock_operator
    ):
        self._invoke_result(mock_oc, 0, "", "")
        mock_oc.invoke.side_effect = error

        rc, _, err = oc_api.run_rsh_cmd("ns", "pod", SafeCmdString("etcdctl version"))

        assert rc == 1
        assert mock_operator._mark_resource_limit.called is marked
        if marked:
            mock_operator._mark_resource_limit.assert_called_once_with("etcdctl version", err)


DEFAULTED_CONTAINER = 'Defaulted container "app" out of: app, sidecar, init (init)\n'


class TestOcStderrNotices:
    """oc's informational stderr notices are removed; real stderr is kept."""

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_defaulted_container_notice_dropped(self, mock_oc, oc_api):
        TestResourceLimit._invoke_result(mock_oc, 0, "log line\n", DEFAULTED_CONTAINER)

        assert oc_api.run_oc_command("logs", ["pod"]) == (0, "log line\n", "")

    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_real_error_kept_next_to_notice(self, mock_oc, oc_api, mock_operator):
        TestResourceLimit._invoke_result(mock_oc, 1, "", DEFAULTED_CONTAINER + "error: container not ready\n")

        rc, _, err = oc_api.run_oc_command("logs", ["pod"], raise_on_error=False)

        assert (rc, err) == (1, "error: container not ready\n")
        mock_operator._note_resource_limit.assert_called_once_with("oc logs pod", 1, err)


class TestRunOcCommandGrep:
    """run_oc_command with grep pipes oc into grep, so only matching lines reach Python."""

    POPEN = "in_cluster_checks.utils.oc_api_utils.subprocess.Popen"

    @staticmethod
    def _procs(oc_rc=0, oc_err=b"", grep_rc=0, grep_out="", grep_err=""):
        oc_proc = Mock(stdout=Mock())
        oc_proc.wait.return_value = oc_rc

        def popen(cmd, **kwargs):
            if cmd[0] == "oc":
                kwargs["stderr"].write(oc_err)
                return oc_proc
            return grep_proc

        grep_proc = Mock(returncode=grep_rc)
        grep_proc.communicate.return_value = (grep_out, grep_err)
        return popen, oc_proc, grep_proc

    def test_match_returns_grep_output(self, oc_api, mock_operator):
        popen, oc_proc, _ = self._procs(grep_out="E0101 failed to list\n")
        with patch(self.POPEN, side_effect=popen) as mock_popen:
            result = oc_api.run_oc_command("logs", ["-n", "ns", "pod"], grep="failed to list")

        assert result == (0, "E0101 failed to list\n", "")
        assert mock_popen.call_args_list[0].args[0] == ["oc", "logs", "-n", "ns", "pod"]
        assert mock_popen.call_args_list[1].args[0] == ["grep", "-Ea", "-e", "failed to list"]
        assert mock_popen.call_args_list[1].kwargs["stdin"] is oc_proc.stdout
        oc_proc.stdout.close.assert_called_once()
        mock_operator._add_cmd_to_log.assert_called_once_with("oc logs -n ns pod | grep -Ea 'failed to list'")

    def test_ignore_case_prefix(self, oc_api, mock_operator):
        popen, _, _ = self._procs()
        with patch(self.POPEN, side_effect=popen) as mock_popen:
            oc_api.run_oc_command("logs", ["pod"], grep="-i Failed To List")

        assert mock_popen.call_args_list[1].args[0] == ["grep", "-Eai", "-e", "Failed To List"]
        mock_operator._add_cmd_to_log.assert_called_once_with("oc logs pod | grep -Eai 'Failed To List'")

    @pytest.mark.parametrize(
        ("grep", "flags", "pattern"),
        [
            ("-v Running", "-Eav", "Running"),
            ("-i -w error", "-Eaiw", "error"),
            ("-iv Running|Completed", "-Eaiv", "Running|Completed"),
            ("-x -x ready", "-Eax", "ready"),
            ("a -v b", "-Ea", "a -v b"),
            ("-v", "-Ea", "-v"),
        ],
    )
    def test_leading_flags_are_parsed(self, grep, flags, pattern, oc_api):
        popen, _, _ = self._procs()
        with patch(self.POPEN, side_effect=popen) as mock_popen:
            oc_api.run_oc_command("get", ["pods"], grep=grep)

        assert mock_popen.call_args_list[1].args[0] == ["grep", flags, "-e", pattern]

    @pytest.mark.parametrize("grep", ["-c error", "-v -r error", "-io error"])
    def test_disallowed_flag_rejected(self, grep, oc_api):
        with pytest.raises(ValueError, match="not allowed"):
            oc_api.run_oc_command("get", ["pods"], grep=grep)

    def test_defaulted_container_notice_dropped(self, oc_api):
        popen, _, _ = self._procs(oc_err=DEFAULTED_CONTAINER.encode(), grep_out="match\n")
        with patch(self.POPEN, side_effect=popen):
            assert oc_api.run_oc_command("logs", ["pod"], grep="match") == (0, "match\n", "")

    def test_no_match_is_not_an_error(self, oc_api):
        popen, _, _ = self._procs(grep_rc=1)
        with patch(self.POPEN, side_effect=popen):
            assert oc_api.run_oc_command("logs", ["pod"], grep="nothing") == (0, "", "")

    def test_oc_failure_raises_with_oc_stderr(self, oc_api, mock_operator):
        popen, _, _ = self._procs(oc_rc=1, oc_err=b"pods not found", grep_rc=1)
        with patch(self.POPEN, side_effect=popen), pytest.raises(UnExpectedSystemOutput):
            oc_api.run_oc_command("logs", ["pod"], grep="x")
        mock_operator._note_resource_limit.assert_called_once_with("oc logs pod | grep -Ea 'x'", 1, "pods not found")

    def test_oc_failure_without_raise_returns_oc_rc(self, oc_api):
        popen, _, _ = self._procs(oc_rc=1, oc_err=b"pods not found", grep_rc=1)
        with patch(self.POPEN, side_effect=popen):
            assert oc_api.run_oc_command("logs", ["pod"], grep="x", raise_on_error=False) == (1, "", "pods not found")

    @pytest.mark.parametrize("grep_rc", [2, -9])
    def test_grep_failure_kills_oc_and_raises(self, grep_rc, oc_api):
        """A grep error or signal must not wait for a quiet oc (e.g. `oc logs -f`) until the timeout."""
        popen, oc_proc, _ = self._procs(grep_rc=grep_rc, grep_err="grep: Unmatched ( or \\(")
        with patch(self.POPEN, side_effect=popen), pytest.raises(
            UnExpectedSystemOutput, match=f"grep exited with code {grep_rc}"
        ):
            oc_api.run_oc_command("logs", ["pod"], grep="(", raise_on_error=False)
        oc_proc.kill.assert_called_once()
        oc_proc.wait.assert_called_once_with()

    def test_grep_start_failure_cleans_up_oc(self, oc_api):
        popen, oc_proc, _ = self._procs()

        def popen_grep_fails(cmd, **kwargs):
            if cmd[0] == "grep":
                raise ValueError("embedded null byte")
            return popen(cmd, **kwargs)

        with patch(self.POPEN, side_effect=popen_grep_fails), pytest.raises(ValueError):
            oc_api.run_oc_command("logs", ["pod"], grep="x")
        oc_proc.kill.assert_called_once()
        oc_proc.wait.assert_called_once()
        oc_proc.stdout.close.assert_called_once()

    def test_nul_in_pattern_rejected_before_oc_starts(self, oc_api):
        with patch(self.POPEN) as mock_popen, pytest.raises(ValueError, match="NUL"):
            oc_api.run_oc_command("logs", ["pod"], grep="a\0b")
        mock_popen.assert_not_called()

    def test_nul_in_output_still_returns_matching_lines(self, oc_api):
        """Real pipe: a NUL byte in the input must not make grep hide matches as binary."""
        rc, out, err = oc_api._run_oc_piped_to_grep(
            ["printf", r"a error\n\000bin\nb error\n"], ["grep", "-Ea", "-e", "error"], 10, "test"
        )
        assert (rc, out, err) == (0, "a error\nb error\n", "")

    def test_timeout_kills_both_and_raises(self, oc_api):
        popen, oc_proc, grep_proc = self._procs()
        grep_proc.communicate.side_effect = subprocess.TimeoutExpired("grep", 5)
        with patch(self.POPEN, side_effect=popen), pytest.raises(UnExpectedSystemOutput, match="timed out"):
            oc_api.run_oc_command("logs", ["pod"], timeout=5, grep="x")
        oc_proc.kill.assert_called_once()
        grep_proc.kill.assert_called_once()

    def test_interrupt_kills_both_and_reraises(self, oc_api):
        popen, oc_proc, grep_proc = self._procs()
        grep_proc.communicate.side_effect = KeyboardInterrupt
        with patch(self.POPEN, side_effect=popen), pytest.raises(KeyboardInterrupt):
            oc_api.run_oc_command("logs", ["pod"], grep="x")
        for proc in (oc_proc, grep_proc):
            proc.kill.assert_called_once()
            proc.wait.assert_called_once()
        grep_proc.stdout.close.assert_called_once()
        grep_proc.stderr.close.assert_called_once()

    def test_interrupt_with_real_quiet_producer_leaves_no_process(self, oc_api):
        """Real pipe: a quiet producer (like `oc logs -f`) and grep must both be gone after an interrupt."""
        started = []
        real_popen = subprocess.Popen

        def popen(cmd, **kwargs):
            proc = real_popen(cmd, **kwargs)
            started.append(proc)
            return proc

        with patch.object(real_popen, "communicate", side_effect=KeyboardInterrupt), patch(
            self.POPEN, side_effect=popen
        ), pytest.raises(KeyboardInterrupt):
            oc_api._run_oc_piped_to_grep(["sleep", "60"], ["grep", "-Ea", "-e", "x"], 60, "test")

        assert len(started) == 2
        assert all(proc.poll() is not None for proc in started)

    @pytest.mark.parametrize(
        ("error", "marked"),
        [(BlockingIOError(11, "Resource temporarily unavailable"), True), (FileNotFoundError(2, "oc"), False)],
    )
    def test_popen_os_error_marks_operator_only_for_the_limit(self, error, marked, oc_api, mock_operator):
        def _execute_child(*args, **kwargs):
            """Named like the Popen frame that fails when fork() hits the process limit."""
            raise error

        with patch(self.POPEN, side_effect=_execute_child), pytest.raises(OSError):
            oc_api.run_oc_command("logs", ["pod"], grep="x")
        assert mock_operator._mark_resource_limit.called is marked

    def test_empty_pattern_rejected(self, oc_api):
        with pytest.raises(ValueError):
            oc_api.run_oc_command("logs", ["pod"], grep="-i ")
