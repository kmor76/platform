from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_DENYLIST = frozenset(
    {
        "argocd",
        "default",
        "kube-node-lease",
        "kube-public",
        "kube-system",
    }
)


class ConfigError(RuntimeError):
    """Конфигурация менеджера неполная или некорректная."""


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is required")
    return value


def _optional(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _as_float(name: str, default: float) -> float:
    raw = _optional(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def _as_bool(name: str, default: bool = False) -> bool:
    raw = _optional(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _denylist() -> frozenset[str]:
    raw = _optional("TENANT_DENYLIST")
    extra = {item.strip() for item in raw.split(",") if item.strip()}
    manager_namespace = _optional("MANAGER_NAMESPACE")
    if manager_namespace:
        extra.add(manager_namespace)
    return frozenset(DEFAULT_DENYLIST | extra)


@dataclass(frozen=True)
class Config:
    label_selector: str
    additional_label_selector: str
    ldap_uri: str
    ldap_base_dn: str
    ldap_bind_dn: str
    ldap_group_ou: str
    ldap_admin_password: str
    ldap_timeout: float
    s3_endpoint: str
    s3_region: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_account_id: str
    iceberg_rest_uri: str
    policy_template_dir: str
    dry_run: bool
    force_reconcile: bool
    http_timeout: float
    log_level: str
    manager_namespace: str
    # Keycloak Admin API для OIDC-клиентов тенантов. Пусто -> шаг OIDC
    # считается не настроенным и падает только если тенант его запросил.
    keycloak_url: str = ""
    keycloak_realm: str = "platform"
    keycloak_admin_user: str = "admin"
    keycloak_admin_password: str = ""
    keycloak_client_id: str = ""
    keycloak_client_secret: str = ""
    iceberg_oauth_audience: str = "iceberg"
    tenant_denylist: frozenset[str] = field(default_factory=_denylist)

    @classmethod
    def from_env(cls) -> "Config":
        base_dn = _required("LDAP_BASE_DN")
        return cls(
            label_selector=_optional("LABEL_SELECTOR", "tenant.platform/tenant=true"),
            additional_label_selector=_optional("ADDITIONAL_LABEL_SELECTOR"),
            ldap_uri=_required("LDAP_URI"),
            ldap_base_dn=base_dn,
            ldap_bind_dn=_optional("LDAP_BIND_DN", f"cn=admin,{base_dn}"),
            ldap_group_ou=_optional("LDAP_GROUP_OU", f"ou=groups,{base_dn}"),
            ldap_admin_password=_required("LDAP_ADMIN_PASSWORD"),
            ldap_timeout=_as_float("LDAP_TIMEOUT", 10.0),
            s3_endpoint=_required("S3_ENDPOINT"),
            s3_region=_optional("S3_REGION", "us-east-1"),
            s3_access_key_id=_required("S3_ACCESS_KEY_ID"),
            s3_secret_access_key=_required("S3_SECRET_ACCESS_KEY"),
            s3_account_id=_optional("S3_ACCOUNT_ID", "000000000000"),
            iceberg_rest_uri=_required("ICEBERG_REST_URI"),
            policy_template_dir=_optional(
                "POLICY_TEMPLATE_DIR", "/etc/tenant-onboarding/policies"
            ),
            dry_run=_as_bool("DRY_RUN"),
            force_reconcile=_as_bool("FORCE_RECONCILE"),
            http_timeout=_as_float("HTTP_TIMEOUT", 30.0),
            log_level=_optional("LOG_LEVEL", "INFO").upper(),
            manager_namespace=_optional("MANAGER_NAMESPACE"),
            keycloak_url=_optional("KEYCLOAK_URL"),
            keycloak_realm=_optional("KEYCLOAK_REALM", "platform"),
            keycloak_admin_user=_optional("KEYCLOAK_ADMIN_USER", "admin"),
            keycloak_admin_password=_optional("KEYCLOAK_ADMIN_PASSWORD"),
            keycloak_client_id=_optional("KEYCLOAK_CLIENT_ID"),
            keycloak_client_secret=_optional("KEYCLOAK_CLIENT_SECRET"),
            iceberg_oauth_audience=_optional("ICEBERG_OAUTH_AUDIENCE", "iceberg"),
        )

    @property
    def selector(self) -> str:
        if not self.additional_label_selector:
            return self.label_selector
        return f"{self.label_selector},{self.additional_label_selector}"
