from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_TENANT_DENYLIST = frozenset(
    {
        "argocd",
        "default",
        "kube-node-lease",
        "kube-public",
        "kube-system",
    }
)


class ConfigError(RuntimeError):
    """Конфигурация контроллера неполная или некорректная."""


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


def _as_int(name: str, default: int) -> int:
    raw = _optional(name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer, got {raw!r}") from exc


def _as_bool(name: str, default: bool = False) -> bool:
    raw = _optional(name)
    if not raw:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


def _denylist() -> frozenset[str]:
    raw = _optional("TENANT_DENYLIST")
    extra = {item.strip() for item in raw.split(",") if item.strip()}
    return frozenset(DEFAULT_TENANT_DENYLIST | extra)


@dataclass(frozen=True)
class Config:
    namespace: str
    platform_core: str
    ldap_uri: str
    ldap_base_dn: str
    ldap_bind_dn: str
    ldap_user_ou: str
    ldap_group_ou: str
    ldap_admin_password: str
    ldap_timeout: float
    s3_endpoint: str
    s3_region: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_account_id: str
    secret_prefix: str
    dry_run: bool
    log_level: str
    resync_seconds: float
    run_once: bool
    tenant_denylist: frozenset[str] = field(default_factory=_denylist)

    @classmethod
    def from_env(cls) -> "Config":
        base_dn = _required("LDAP_BASE_DN")
        return cls(
            namespace=_required("USERS_NAMESPACE"),
            platform_core=_optional("PLATFORM_CORE"),
            ldap_uri=_required("LDAP_URI"),
            ldap_base_dn=base_dn,
            ldap_bind_dn=_optional("LDAP_BIND_DN", f"cn=admin,{base_dn}"),
            ldap_user_ou=_optional("LDAP_USER_OU", f"ou=users,{base_dn}"),
            ldap_group_ou=_optional("LDAP_GROUP_OU", f"ou=groups,{base_dn}"),
            ldap_admin_password=_required("LDAP_ADMIN_PASSWORD"),
            ldap_timeout=_as_float("LDAP_TIMEOUT", 10.0),
            s3_endpoint=_required("S3_ENDPOINT"),
            s3_region=_optional("S3_REGION", "us-east-1"),
            s3_access_key_id=_required("S3_ACCESS_KEY_ID"),
            s3_secret_access_key=_required("S3_SECRET_ACCESS_KEY"),
            s3_account_id=_optional("S3_ACCOUNT_ID", "000000000000"),
            secret_prefix=_optional("SECRET_PREFIX", "platform-user-"),
            dry_run=_as_bool("DRY_RUN"),
            log_level=_optional("LOG_LEVEL", "INFO").upper(),
            resync_seconds=_as_float("RESYNC_SECONDS", 300.0),
            run_once=_as_bool("RUN_ONCE"),
        )
