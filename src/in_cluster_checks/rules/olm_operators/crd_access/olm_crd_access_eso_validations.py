"""
External Secrets Operator SecretStores denied after the CVE-2026-130877 fix.

Reference: https://access.redhat.com/kb/7151671
"""

from typing import Any, NamedTuple

from in_cluster_checks.core.rule_result import RuleResult
from in_cluster_checks.rules.olm_operators.crd_access.olm_crd_access_base import OlmCrdAccessRule


class DeniedAuth(NamedTuple):
    provider: str
    reason: str


class EsoCrdAccessCheck(OlmCrdAccessRule):
    """Check for namespaced SecretStores that the fixed operator's admission policies now deny.

    The fixed operator installs ValidatingAdmissionPolicies that reject namespaced SecretStores (and Vault
    VaultDynamicSecrets) relying on the operand's own token or controller-level credentials, with HTTP 403.
    A rejected create leaves no object behind, so the rule checks the policies' deny rules (KCS 7151671
    Resolution table) on the objects that already exist: they were stored before the upgrade, any update to
    them is now denied (GitOps sync fails), and until they are changed they keep using those credentials.

    The rule fails when such objects exist for a provider the policies enforce. Objects of a provider that
    ``OPERATOR_RESTRICT_SECRETSTORE_AUTH_PROVIDERS`` leaves in audit-only mode are not denied (requests proceed),
    so they are only warned about, like missing operator-managed policies or bindings.

    Not automated:
    - The server-side dry-run apply of sample objects: it creates API requests and needs a test namespace.
    - The ExternalSecret, pod and operator log checks after a denial: they only show the effect of a request that
      was already rejected, and a rejected request leaves no object behind.
    - The API server audit log review: not readable from the rule.
    """

    unique_name = "eso_olm_cve_crd_access_check"
    title = "Check External Secrets operator for SecretStores denied after the fix"

    supported_profiles = {"verify-olm-upgrade-status"}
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
        relaxed = []
        unreadable = []
        audited_by_install = []
        for install in self.get_fixed_installs():
            deployment = self.read_operator_deployment(install, self.OPERATOR_DEPLOYMENT)
            if deployment is None:
                unreadable.append(f"{install.namespace}/{self.OPERATOR_DEPLOYMENT}")
                audited_by_install.append(set())
                continue
            value = self.get_container_env(deployment, self.RESTRICT_PROVIDERS_ENV)
            audited = self._get_audited_providers(value)
            audited_by_install.append(audited)
            if audited:
                relaxed.append(f"{install.namespace}: {self.RESTRICT_PROVIDERS_ENV}={value}")
        audited_providers = set.intersection(*audited_by_install) if audited_by_install else set()

        denied = []
        audit_only = []
        for resource in self.list_custom_resources(crds):
            if not (auth := self._get_denied_auth(resource)):
                continue
            provider, reason = auth
            (audit_only if provider in audited_providers else denied).append(
                f"{self.describe_resource(resource)}: {reason}"
            )
        return self.build_result(
            [(self.symptom_header, denied)],
            review_sections=[
                (
                    "Objects the admission policies would deny, but their provider is only audited "
                    f"({self.RESTRICT_PROVIDERS_ENV}); they are denied once enforcement is enabled",
                    audit_only,
                ),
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

    def _get_denied_auth(self, resource: dict[str, Any]) -> DeniedAuth | None:
        """Return the deny rule ``resource`` matches, or None."""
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
                return DeniedAuth(provider_name, f"{provider_name} provider uses {'.'.join(path[1:])}")
            if not any(field in block for field in self.EXPLICIT_CREDENTIAL_FIELDS):
                return DeniedAuth(
                    provider_name, f"{provider_name} Kubernetes auth without secretRef or serviceAccountRef"
                )
        return None

    def _get_audited_providers(self, value: str | None) -> set[str]:
        """Return the providers the variable leaves in audit mode (per the KCS value table)."""
        providers = {provider.strip() for provider in (value or "").lower().split(",") if provider.strip()}
        if providers == {self.AUDIT_ALL}:
            return set(self.KNOWN_PROVIDERS)
        if not providers or self.ENFORCE_ALL in providers or self.AUDIT_ALL in providers:
            return set()
        named = providers & self.KNOWN_PROVIDERS
        return self.KNOWN_PROVIDERS - named if named else set()

    def _get_missing_policies(self) -> list[str]:
        args = [",".join(self.POLICY_KINDS), "-l", self.POLICY_LABEL, "-o", "name"]
        _, out, _ = self.oc_api.run_oc_command("get", args, timeout=45)
        found = {line.split("/", 1)[0].split(".", 1)[0] for line in out.splitlines() if line.strip()}
        return [kind for kind in self.POLICY_KINDS if kind not in found]
