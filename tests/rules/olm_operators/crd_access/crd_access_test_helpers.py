"""Shared builders for OLM operator CRD access rule tests."""

import json
from typing import Any

from tests.pytest_tools.test_operator_base import CmdOutput

SUBSCRIPTIONS_CMD = (
    "get",
    ("subscriptions.operators.coreos.com", "--all-namespaces", "-o", "json"),
)


def items_output(*items: dict[str, Any]) -> CmdOutput:
    """Build an ``oc get -o json`` list output."""
    return CmdOutput(json.dumps({"items": list(items)}))


def custom_resource(kind: str, namespace: str | None, name: str, spec: dict | None = None) -> dict[str, Any]:
    """Build a custom resource dict."""
    metadata: dict[str, Any] = {"name": name}
    if namespace:
        metadata["namespace"] = namespace
    return {"kind": kind, "metadata": metadata, "spec": spec or {}}


def with_conditions(resource: dict[str, Any], *conditions: dict[str, str]) -> dict[str, Any]:
    """Return ``resource`` with ``status.conditions`` set (for rules that read CR status)."""
    return {**resource, "status": {"conditions": list(conditions)}}


def operator_install_cmds(
    package: str,
    namespace: str,
    version: str,
    channel: str = "stable",
    owned_crds: tuple[str, ...] = (),
    subscription_env: list[dict[str, str]] | None = None,
    csv_env: list[dict[str, str]] | None = None,
    target_namespaces: str | None = None,
    extra_deployments: tuple[str, ...] = (),
) -> dict[tuple, CmdOutput]:
    """Build the Subscription and CSV command outputs for one OLM operator installation."""
    csv_name = f"{package}.v{version}"
    subscription_spec: dict[str, Any] = {"name": package, "channel": channel}
    if subscription_env is not None:
        subscription_spec["config"] = {"env": subscription_env}
    subscription = {
        "metadata": {"name": package, "namespace": namespace},
        "spec": subscription_spec,
        "status": {"installedCSV": csv_name},
    }
    other_subscription = {
        "metadata": {"name": "other", "namespace": "openshift-operators"},
        "spec": {"name": "other-operator"},
        "status": {"installedCSV": "other-operator.v1.0.0"},
    }
    csv_metadata: dict[str, Any] = {"name": csv_name, "namespace": namespace}
    if target_namespaces is not None:
        csv_metadata["annotations"] = {"olm.targetNamespaces": target_namespaces}
    deployment_names = [f"{package}-controller-manager", *extra_deployments]
    csv = {
        "metadata": csv_metadata,
        "spec": {
            "version": version,
            "customresourcedefinitions": {"owned": [{"name": crd} for crd in owned_crds]},
            "install": {
                "spec": {
                    "deployments": [
                        {
                            "name": name,
                            "spec": {"template": {"spec": {"containers": [{"name": "manager", "env": csv_env or []}]}}},
                        }
                        for name in deployment_names
                    ]
                }
            },
        },
    }
    return {
        SUBSCRIPTIONS_CMD: items_output(subscription, other_subscription),
        ("get", ("csv", csv_name, "-n", namespace, "-o", "json")): CmdOutput(json.dumps(csv)),
    }


def merge_installs(*installs: dict[tuple, CmdOutput]) -> dict[tuple, CmdOutput]:
    """Combine several ``operator_install_cmds`` results into one cluster with all the installations."""
    subscriptions: dict[tuple[str, str], dict[str, Any]] = {}
    merged: dict[tuple, CmdOutput] = {}
    for install in installs:
        for key, output in install.items():
            if key == SUBSCRIPTIONS_CMD:
                for item in json.loads(output.out)["items"]:
                    metadata = item["metadata"]
                    subscriptions[(metadata["namespace"], metadata["name"])] = item
            else:
                merged[key] = output
    merged[SUBSCRIPTIONS_CMD] = items_output(*subscriptions.values())
    return merged


def no_operator_cmds() -> dict[tuple, CmdOutput]:
    """Subscriptions output without the tested operator."""
    return {
        SUBSCRIPTIONS_CMD: items_output(
            {
                "metadata": {"name": "other", "namespace": "openshift-operators"},
                "spec": {"name": "other-operator"},
            }
        )
    }


def deployment_cmd(name: str, namespace: str) -> tuple[str, tuple[str, ...]]:
    """Return the oc command key that reads an operator Deployment."""
    return ("get", ("deployment", name, "-n", namespace, "-o", "json"))


def deployment_output(env: dict[str, str] | None = None) -> CmdOutput:
    """Build an ``oc get deployment -o json`` output whose container has the given env vars."""
    container = {
        "name": "operator",
        "env": [{"name": k, "value": v} for k, v in (env or {}).items()],
    }
    return CmdOutput(json.dumps({"spec": {"template": {"spec": {"containers": [container]}}}}))
