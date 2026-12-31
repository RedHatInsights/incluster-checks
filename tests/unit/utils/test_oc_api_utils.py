"""Tests for OcApiUtils - select_resources error handling."""

from unittest.mock import Mock, patch

import pytest
from openshift_client import OpenShiftPythonException

from in_cluster_checks import global_config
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

    @pytest.mark.parametrize("method", ["select_resources", "select_single_resource"])
    @pytest.mark.parametrize(
        ("error", "marked"),
        [
            (
                OpenShiftPythonException(
                    '[Unable to read object]\n"err": "runtime/cgo: pthread_create failed\\nSIGABRT: abort"',
                    result=Mock(err=Mock(return_value="runtime/cgo: pthread_create failed\nSIGABRT: abort")),
                ),
                True,
            ),
            (OpenShiftPythonException("[Unable to read object] forbidden"), False),
        ],
    )
    @patch("in_cluster_checks.utils.oc_api_utils.oc")
    def test_selector_error_marks_operator_before_a_rule_can_catch_it(
        self, mock_oc, method, error, marked, oc_api, mock_operator
    ):
        """A rule may catch the error and return e.g. NOT_APPLICABLE, so the mark is set before re-raising."""
        self._invoke_result(mock_oc, 0, "", "")
        mock_oc.selector.side_effect = error

        with pytest.raises(OpenShiftPythonException):
            getattr(oc_api, method)("network.operator/cluster")

        assert mock_operator._mark_resource_limit.called is marked
        if marked:
            # The oc stderr (with real line breaks), not the JSON dump of str(error)
            mock_operator._mark_resource_limit.assert_called_once_with(
                "oc get network.operator/cluster", "runtime/cgo: pthread_create failed\nSIGABRT: abort"
            )
