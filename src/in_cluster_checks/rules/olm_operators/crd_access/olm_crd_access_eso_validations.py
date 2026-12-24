"""
External Secrets Operator SecretStores denied after the CVE-2026-130877 / CVE-2026-133354 fix.

Reference: https://access.redhat.com/kb/7151671
"""

from typing import Any

from in_cluster_checks.core.rule_result import RuleResult
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_base import OlmCrdAccessRule


class EsoCrdAccessCheck(OlmCrdAccessRule):
    """Check for namespaced SecretStores that the fixed operator's admission policies now deny.

    The fixed operator installs ValidatingAdmissionPolicies that reject namespaced SecretStores (and Vault
    VaultDynamicSecrets) relying on the operand's own token or controller-level credentials, with HTTP 403.
    A rejected create leaves no object behind, so the rule checks the policies' deny rules (KCS 7151671
    Resolution table) on the objects that already exist: they were stored before the upgrade, any update to
    them is now denied (GitOps sync fails), and until they are changed they keep using those credentials.

    The rule fails when such objects exist. It warns when ``OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS``
    leaves providers in audit-only mode, or when the operator-managed policies or bindings are missing.
    """

    unique_name = "eso_olm_cve_crd_access_check"
    title = "Check External Secrets operator for SecretStores denied after the CVE-2026-133354 fix"

    operator_package_name = "openshift-external-secrets-operator"

    SECRET_STORE_CRD = "secretstores.external-secrets.io"
    VAULT_DYNAMIC_SECRET_CRD = "vaultdynamicsecrets.generators.external-secrets.io"
    VAULT_DYNAMIC_SECRET_KIND = "VaultDynamicSecret"
    OPERATOR_DEPLOYMENT = "external-secrets-operator-controller-manager"
    RESTRICT_PROVIDERS_ENV = "OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS"
    ENFORCE_ALL = "all"
    AUDIT_ALL = "none"
    KNOWN_PROVIDERS = {
        "vault",
        "akeyless",
        "infisical",
        "ibm",
        "gcp",
        "kubernetes",
        "crd",
    }
    POLICY_LABEL = "app.kubernetes.io/managed-by=external-secrets-operator"
    POLICY_KINDS = ("validatingadmissionpolicy", "validatingadmissionpolicybinding")
    EXPLICIT_CREDENTIAL_FIELDS = ("secretRef", "serviceAccountRef")
    # (provider, path under spec.provider, denied only when both explicit credential references are absent)
    SECRET_STORE_DENY_RULES = [
        ("vault", ("vault", "auth", "kubernetes"), True),
        ("akeyless", ("akeyless", "authSecretRef", "kubernetesAuth"), True),
        ("infisical", ("infisical", "auth", "kubernetesAuthCredentials"), False),
        ("ibm", ("ibm", "auth", "containerAuth"), False),
        ("gcp", ("gcpsm", "auth", "workloadIdentityFederation", "credConfig"), False),
        ("kubernetes", ("kubernetes", "authRef"), False),
        ("crd", ("crd", "authRef"), False),
    ]
    VAULT_DYNAMIC_SECRET_DENY_RULES = [("vault", ("auth", "kubernetes"), True)]

    symptom_header = "Namespaced External Secrets objects the admission policies now deny"
    fix_summary = (
        "External Secrets Operator versions that fix CVE-2026-130877 deny namespaced SecretStores that rely "
        "on the operand's own or controller-level credentials."
    )

    def run_rule(self) -> RuleResult:
        """Report denied objects, relaxed enforcement and missing admission policies."""
        crds = self.get_existing_crds([self.SECRET_STORE_CRD, self.VAULT_DYNAMIC_SECRET_CRD])
        denied = [
            f"{self.describe_resource(resource)}: {reason}"
            for resource in self.list_custom_resources(crds)
            if (reason := self._get_denied_auth(resource))
        ]
        relaxed = []
        unreadable = []
        for install in self.get_fixed_installs():
            deployment = self.read_operator_deployment(install, self.OPERATOR_DEPLOYMENT)
            if deployment is None:
                unreadable.append(f"{install.namespace}/{self.OPERATOR_DEPLOYMENT}")
                continue
            value = self.get_container_env(deployment, self.RESTRICT_PROVIDERS_ENV)
            if self._is_enforcement_relaxed(value):
                relaxed.append(f"{install.namespace}: {self.RESTRICT_PROVIDERS_ENV}={value}")
        return self.build_result(
            [(self.symptom_header, denied)],
            review_sections=[
                (
                    "Operator installs that only audit unsafe SecretStores for some or all providers",
                    relaxed,
                ),
                (
                    "Operator deployments that could not be read",
                    unreadable,
                ),
                (
                    f"Operator-managed admission objects not found ({self.POLICY_LABEL})",
                    self._get_missing_policies(),
                ),
            ],
        )

    def _get_denied_auth(self, resource: dict[str, Any]) -> str | None:
        """Return why the admission policies deny ``resource``, or None."""
        provider = (resource.get("spec") or {}).get("provider") or {}
        rules = (
            self.VAULT_DYNAMIC_SECRET_DENY_RULES
            if resource.get("kind") == self.VAULT_DYNAMIC_SECRET_KIND
            else self.SECRET_STORE_DENY_RULES
        )
        for provider_name, path, requires_missing_refs in rules:
            block: Any = provider
            for key in path:
                block = block.get(key) if isinstance(block, dict) else None
            if block is None:
                continue
            if not requires_missing_refs:
                return f"{provider_name} provider uses {'.'.join(path[1:])}"
            if not any(field in block for field in self.EXPLICIT_CREDENTIAL_FIELDS):
                return f"{provider_name} Kubernetes auth without secretRef or serviceAccountRef"
        return None

    def _is_enforcement_relaxed(self, value: str | None) -> bool:
        """True when the variable leaves known providers in audit mode (per the KCS value table)."""
        providers = {provider.strip() for provider in (value or "").lower().split(",") if provider.strip()}
        if providers == {self.AUDIT_ALL}:
            return True
        if not providers or self.ENFORCE_ALL in providers or self.AUDIT_ALL in providers:
            return False
        named = providers & self.KNOWN_PROVIDERS
        return bool(named) and named != self.KNOWN_PROVIDERS

    def _get_missing_policies(self) -> list[str]:
        args = [",".join(self.POLICY_KINDS), "-l", self.POLICY_LABEL, "-o", "name"]
        _, out, _ = self.oc_api.run_oc_command("get", args, timeout=45)
        found = {line.split("/", 1)[0].split(".", 1)[0] for line in out.splitlines() if line.strip()}
        return [kind for kind in self.POLICY_KINDS if kind not in found]
