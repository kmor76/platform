from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable

from . import status
from .config import Config
from .iceberg_client import IcebergClient
from .k8s import K8sClient
from .keycloak_client import KeycloakClient
from .ldap_client import LdapClient
from .policy import PolicyRenderer
from .s3_client import S3Client
from .starrocks_ldap import (
    desired_grants,
    parse_policy,
    parse_state,
    render_sync_sql,
)

log = logging.getLogger(__name__)

TENANT_RE = re.compile(r"^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$")
# <tenant>-private — это S3 bucket, максимум 63 символа.
MAX_TENANT_LENGTH = 55

# Контракт между tenant-чартом и онбордингом:
#   Namespace annotations:
#     tenant.platform/oidc-enabled       — "true"/"false";
#     tenant.platform/oidc-client-id     — clientId в Keycloak;
#     tenant.platform/oidc-redirect-uris — redirect URI через запятую/пробел;
#     tenant.platform/oidc-secret-name   — Secret с client-secret;
#     tenant.platform/oidc-web-origins   — опционально.
OIDC_ENABLED = "tenant.platform/oidc-enabled"
OIDC_CLIENT_ID = "tenant.platform/oidc-client-id"
OIDC_REDIRECT_URIS = "tenant.platform/oidc-redirect-uris"
OIDC_SECRET_NAME = "tenant.platform/oidc-secret-name"
OIDC_WEB_ORIGINS = "tenant.platform/oidc-web-origins"
DEFAULT_OIDC_SECRET_SUFFIX = "oidc-client"

# Контракт с tenant-чартом для StarRocks LDAP-синхронизации:
#   tenant.platform/starrocks-ldap-enabled    — "true"/"false";
#   tenant.platform/starrocks-ldap-policy-name — ConfigMap с policy.json;
#   tenant.platform/starrocks-ldap-sync-name   — ConfigMap с sync.sql/state.json.
STARROCKS_LDAP_ENABLED = "tenant.platform/starrocks-ldap-enabled"
STARROCKS_LDAP_POLICY_NAME = "tenant.platform/starrocks-ldap-policy-name"
STARROCKS_LDAP_SYNC_NAME = "tenant.platform/starrocks-ldap-sync-name"
DEFAULT_STARROCKS_LDAP_POLICY_SUFFIX = "starrocks-ldap-policy"
DEFAULT_STARROCKS_LDAP_SYNC_SUFFIX = "starrocks-ldap-sync"

# Контракт с tenant-чартом для сервисного клиента StarRocks -> Iceberg REST:
#   tenant.platform/starrocks-iceberg-enabled    — "true"/"false";
#   tenant.platform/starrocks-iceberg-client-id  — clientId в Keycloak;
#   tenant.platform/starrocks-iceberg-secret-name — Secret с client-secret;
#   tenant.platform/starrocks-iceberg-groups     — группы через запятую.
STARROCKS_ICEBERG_ENABLED = "tenant.platform/starrocks-iceberg-enabled"
STARROCKS_ICEBERG_CLIENT_ID = "tenant.platform/starrocks-iceberg-client-id"
STARROCKS_ICEBERG_SECRET_NAME = "tenant.platform/starrocks-iceberg-secret-name"
STARROCKS_ICEBERG_GROUPS = "tenant.platform/starrocks-iceberg-groups"
STARROCKS_ICEBERG_READONLY_ENABLED = (
    "tenant.platform/starrocks-iceberg-readonly-enabled"
)
STARROCKS_ICEBERG_READONLY_CLIENT_ID = (
    "tenant.platform/starrocks-iceberg-readonly-client-id"
)
STARROCKS_ICEBERG_READONLY_SECRET_NAME = (
    "tenant.platform/starrocks-iceberg-readonly-secret-name"
)
STARROCKS_ICEBERG_READONLY_GROUPS = (
    "tenant.platform/starrocks-iceberg-readonly-groups"
)

# Контракт с tenant-чартом для технического S3-пользователя StarRocks
# shared-data (создаётся менеджером, не зависит от PlatformUser):
#   tenant.platform/starrocks-s3-enabled      — "true"/"false";
#   tenant.platform/starrocks-s3-secret-name  — имя Secret в namespace тенанта;
#   tenant.platform/starrocks-s3-endpoint/region/bucket/path — параметры S3.
STARROCKS_S3_ENABLED = "tenant.platform/starrocks-s3-enabled"
STARROCKS_S3_SECRET_NAME = "tenant.platform/starrocks-s3-secret-name"
STARROCKS_S3_ENDPOINT = "tenant.platform/starrocks-s3-endpoint"
STARROCKS_S3_REGION = "tenant.platform/starrocks-s3-region"
STARROCKS_S3_BUCKET = "tenant.platform/starrocks-s3-bucket"
STARROCKS_S3_PATH = "tenant.platform/starrocks-s3-path"

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


def validate_tenant(name: str, denylist: frozenset[str]) -> None:
    if not name:
        raise ValueError("tenant name is empty")
    if len(name) > MAX_TENANT_LENGTH:
        raise ValueError(
            f"tenant name is too long: {len(name)} > {MAX_TENANT_LENGTH}"
        )
    if not TENANT_RE.fullmatch(name):
        raise ValueError(
            "tenant name must be a lowercase DNS label "
            "([a-z0-9-], start/end alphanumeric)"
        )
    if name in denylist or name.startswith("kube-"):
        raise ValueError(f"tenant name {name!r} is reserved")


@dataclass
class OnboardingResult:
    tenant: str
    outcome: str
    message: str = ""


class Onboarder:
    def __init__(
        self,
        config: Config,
        k8s: K8sClient | None = None,
        ldap: LdapClient | None = None,
        s3: S3Client | None = None,
        iceberg: IcebergClient | None = None,
        keycloak: KeycloakClient | None = None,
    ) -> None:
        self._config = config
        self._k8s = k8s or K8sClient()
        renderer = PolicyRenderer(config.policy_template_dir)
        self._spec_hash = renderer.spec_hash()
        self._ldap = ldap or LdapClient(
            uri=config.ldap_uri,
            base_dn=config.ldap_base_dn,
            bind_dn=config.ldap_bind_dn,
            group_ou=config.ldap_group_ou,
            password=config.ldap_admin_password,
            timeout=config.ldap_timeout,
            dry_run=config.dry_run,
        )
        self._s3 = s3 or S3Client(
            endpoint=config.s3_endpoint,
            region=config.s3_region,
            access_key_id=config.s3_access_key_id,
            secret_access_key=config.s3_secret_access_key,
            account_id=config.s3_account_id,
            policy_renderer=renderer,
            dry_run=config.dry_run,
        )
        self._iceberg = iceberg or IcebergClient(
            rest_uri=config.iceberg_rest_uri,
            timeout=config.http_timeout,
            dry_run=config.dry_run,
        )
        if keycloak is not None:
            self._keycloak = keycloak
        elif config.keycloak_url:
            self._keycloak = KeycloakClient(
                url=config.keycloak_url,
                realm=config.keycloak_realm,
                admin_user=config.keycloak_admin_user,
                admin_password=config.keycloak_admin_password,
                client_id=config.keycloak_client_id,
                client_secret=config.keycloak_client_secret,
                timeout=config.http_timeout,
                dry_run=config.dry_run,
            )
        else:
            self._keycloak = None

    def process(self, namespace: Any) -> OnboardingResult:
        name = namespace.metadata.name
        annotations = dict(namespace.metadata.annotations or {})

        if namespace.metadata.deletion_timestamp is not None:
            log.info("tenant=%s skipped: namespace is terminating", name)
            return OnboardingResult(name, "skipped")

        if (
            not self._config.force_reconcile
            and annotations.get(status.STATUS) == "ready"
            and annotations.get(status.SPEC_HASH) == self._spec_hash
        ):
            # OIDC-клиент и SQL для StarRocks LDAP сверяем даже для готового
            # tenant'а: они могли измениться без смены spec-hash. Остальные
            # шаги дорогие и остаются под skip-логикой.
            for step, action in (
                ("oidc", lambda: self._ensure_oidc(name, annotations)),
                (
                    "starrocks-s3",
                    lambda: self._ensure_starrocks_s3(name, annotations),
                ),
                (
                    "starrocks-ldap",
                    lambda: self._ensure_starrocks_ldap(name, annotations),
                ),
                (
                    "starrocks-iceberg",
                    lambda: self._ensure_starrocks_iceberg(name, annotations),
                ),
            ):
                try:
                    step_status = action()
                except Exception as exc:  # noqa: BLE001 - per-tenant isolation
                    log.exception("tenant=%s step=%s failed", name, step)
                    self._patch(
                        name,
                        {
                            status.STEP_ANNOTATIONS[step]: "failed",
                            **status.failed_annotations(step, str(exc)),
                        },
                    )
                    return OnboardingResult(name, "failed", f"{step}: {exc}")
                current = annotations.get(status.STEP_ANNOTATIONS[step])
                if current != step_status and (
                    current is not None or step_status != "disabled"
                ):
                    self._patch(
                        name, {status.STEP_ANNOTATIONS[step]: step_status}
                    )
            log.info("tenant=%s skipped: already ready", name)
            return OnboardingResult(name, "skipped")

        try:
            validate_tenant(name, self._config.tenant_denylist)
        except ValueError as exc:
            log.error("tenant=%s validation failed: %s", name, exc)
            self._patch(
                name,
                {
                    status.STEP_ANNOTATIONS["validate"]: "failed",
                    **status.failed_annotations("validate", str(exc)),
                },
            )
            return OnboardingResult(name, "failed", f"validate: {exc}")

        if self._config.dry_run:
            log.info(
                "tenant=%s dry-run: would ensure LDAP/S3/IAM/Iceberg/OIDC/StarRocks LDAP",
                name,
            )
            return OnboardingResult(name, "dry-run")

        self._patch(
            name,
            {
                status.STATUS: "in-progress",
                status.UPDATED_AT: status.now(),
            },
        )

        steps: list[tuple[str, Callable[[], str | None]]] = [
            ("ldap", lambda: self._ldap.ensure_groups(name)),
            ("s3", lambda: self._s3.ensure_buckets(name)),
            ("iam", lambda: self._s3.ensure_iam(name)),
            (
                "starrocks-s3",
                lambda: self._ensure_starrocks_s3(name, annotations),
            ),
            ("iceberg", lambda: self._iceberg.ensure_tenant_namespaces(name)),
            ("oidc", lambda: self._ensure_oidc(name, annotations)),
            (
                "starrocks-ldap",
                lambda: self._ensure_starrocks_ldap(name, annotations),
            ),
            (
                "starrocks-iceberg",
                lambda: self._ensure_starrocks_iceberg(name, annotations),
            ),
        ]

        for step, action in steps:
            try:
                step_status = action() or "ready"
            except Exception as exc:  # noqa: BLE001 - per-tenant isolation
                log.exception("tenant=%s step=%s failed", name, step)
                self._patch(
                    name,
                    {
                        status.STEP_ANNOTATIONS[step]: "failed",
                        **status.failed_annotations(step, str(exc)),
                    },
                )
                return OnboardingResult(name, "failed", f"{step}: {exc}")
            self._patch(name, {status.STEP_ANNOTATIONS[step]: step_status})
            log.info("tenant=%s step=%s %s", name, step, step_status)

        self._patch(name, status.ready_annotations(self._spec_hash))
        log.info("tenant=%s onboarding ready", name)
        return OnboardingResult(name, "ready")

    def _ensure_oidc(self, name: str, annotations: dict[str, str]) -> str:
        enabled = (
            str(annotations.get(OIDC_ENABLED, "")).strip().lower() in TRUE_VALUES
        )
        if not enabled:
            log.info("tenant=%s step=oidc disabled", name)
            return "disabled"

        if self._keycloak is None:
            raise RuntimeError("KEYCLOAK_URL is not configured")

        client_id = (annotations.get(OIDC_CLIENT_ID) or name).strip()
        raw_redirects = annotations.get(OIDC_REDIRECT_URIS) or ""
        redirect_uris = [
            item for item in re.split(r"[\s,]+", raw_redirects.strip()) if item
        ]
        if not redirect_uris:
            raise RuntimeError(f"{OIDC_REDIRECT_URIS} is empty")

        secret_name = (
            annotations.get(OIDC_SECRET_NAME)
            or f"{name}-{DEFAULT_OIDC_SECRET_SUFFIX}"
        ).strip()
        secret = self._k8s.get_secret(name, secret_name, "client-secret").strip()
        if not secret:
            raise RuntimeError(f"secret {name}/{secret_name} has empty client-secret")

        raw_origins = annotations.get(OIDC_WEB_ORIGINS) or ""
        web_origins = [
            item for item in re.split(r"[\s,]+", raw_origins.strip()) if item
        ] or None

        self._keycloak.ensure_client(
            client_id=client_id,
            redirect_uris=redirect_uris,
            secret=secret,
            web_origins=web_origins,
        )
        log.info("tenant=%s step=oidc ready (client=%s)", name, client_id)
        return "ready"

    def _ensure_starrocks_s3(
        self, name: str, annotations: dict[str, str]
    ) -> str:
        enabled = (
            str(annotations.get(STARROCKS_S3_ENABLED, "")).strip().lower()
            in TRUE_VALUES
        )
        if not enabled:
            log.info("tenant=%s step=starrocks-s3 disabled", name)
            return "disabled"

        secret_name = (
            annotations.get(STARROCKS_S3_SECRET_NAME)
            or f"{name}-starrocks-s3"
        ).strip()
        endpoint = (
            annotations.get(STARROCKS_S3_ENDPOINT)
            or self._config.s3_endpoint
        ).strip()
        region = (
            annotations.get(STARROCKS_S3_REGION)
            or self._config.s3_region
            or "us-east-1"
        ).strip()
        bucket = (
            annotations.get(STARROCKS_S3_BUCKET) or f"{name}-private"
        ).strip()
        path = (
            annotations.get(STARROCKS_S3_PATH) or "starrocks"
        ).strip().strip("/")
        if not endpoint or not bucket:
            raise RuntimeError(
                "starrocks-s3: endpoint and bucket must be non-empty"
            )

        existing = self._k8s.get_secret_data(name, secret_name) or {}
        access_key, secret_key = self._s3.ensure_technical_user(
            name,
            existing_access_key_id=(existing.get("access-key") or "").strip(),
            existing_secret_access_key=(existing.get("secret-key") or "").strip(),
        )
        desired = {
            "endpoint": endpoint,
            "region": region,
            "bucket": bucket,
            "path": path,
            "access-key": access_key,
            "secret-key": secret_key,
        }
        if existing == desired:
            log.info(
                "tenant=%s step=starrocks-s3 up to date (secret=%s)",
                name,
                secret_name,
            )
            return "ready"
        if self._config.dry_run:
            log.info(
                "tenant=%s dry-run: would write secret %s/%s",
                name,
                name,
                secret_name,
            )
            return "ready"
        self._k8s.upsert_secret(
            name,
            secret_name,
            desired,
            labels={
                "app.kubernetes.io/managed-by": "tenant-onboarding-manager",
                "app.kubernetes.io/part-of": "tenant-umbrella",
                "tenant.platform/instance": name,
                "tenant.platform/component": "starrocks-s3",
            },
        )
        log.info(
            "tenant=%s step=starrocks-s3 ready (secret=%s)",
            name,
            secret_name,
        )
        return "ready"

    def _ensure_starrocks_ldap(
        self, name: str, annotations: dict[str, str]
    ) -> str:
        enabled = (
            str(annotations.get(STARROCKS_LDAP_ENABLED, "")).strip().lower()
            in TRUE_VALUES
        )
        if not enabled:
            log.info("tenant=%s step=starrocks-ldap disabled", name)
            return "disabled"

        policy_name = (
            annotations.get(STARROCKS_LDAP_POLICY_NAME)
            or f"{name}-{DEFAULT_STARROCKS_LDAP_POLICY_SUFFIX}"
        ).strip()
        sync_name = (
            annotations.get(STARROCKS_LDAP_SYNC_NAME)
            or f"{name}-{DEFAULT_STARROCKS_LDAP_SYNC_SUFFIX}"
        ).strip()

        policy_data = self._k8s.get_configmap_data(name, policy_name)
        if policy_data is None:
            raise RuntimeError(f"configmap {name}/{policy_name} not found")
        if "policy.json" not in policy_data:
            raise RuntimeError(
                f"configmap {name}/{policy_name} has no key 'policy.json'"
            )
        policy = parse_policy(policy_data["policy.json"])

        roles_by_uid = self._ldap.list_tenant_roles(name)
        desired = desired_grants(roles_by_uid, policy.role_grants)

        existing = self._k8s.get_configmap_data(name, sync_name) or {}
        previous = parse_state(existing.get("state.json"))
        sql, state_json = render_sync_sql(
            desired, previous, policy.user_dn_pattern
        )

        if self._config.dry_run:
            log.info(
                "tenant=%s dry-run: would update configmap %s/%s "
                "(users=%d sql_bytes=%d)",
                name,
                name,
                sync_name,
                len(desired),
                len(sql.encode("utf-8")),
            )
            return "ready"

        if (
            existing.get("sync.sql") == sql
            and existing.get("state.json") == state_json
        ):
            log.info(
                "tenant=%s step=starrocks-ldap up to date (users=%d)",
                name,
                len(desired),
            )
            return "ready"

        self._k8s.upsert_configmap(
            name,
            sync_name,
            {"sync.sql": sql, "state.json": state_json},
            labels={
                "app.kubernetes.io/managed-by": "tenant-onboarding-manager",
                "app.kubernetes.io/part-of": "tenant-umbrella",
                "tenant.platform/instance": name,
                "tenant.platform/component": "starrocks-ldap-sync",
            },
        )
        log.info(
            "tenant=%s step=starrocks-ldap ready (users=%d sql_bytes=%d)",
            name,
            len(desired),
            len(sql.encode("utf-8")),
        )
        return "ready"

    def _ensure_starrocks_iceberg(
        self, name: str, annotations: dict[str, str]
    ) -> str:
        main_enabled = (
            str(annotations.get(STARROCKS_ICEBERG_ENABLED, "")).strip().lower()
            in TRUE_VALUES
        )
        readonly_enabled = (
            str(annotations.get(STARROCKS_ICEBERG_READONLY_ENABLED, ""))
            .strip()
            .lower()
            in TRUE_VALUES
        )
        if not main_enabled and not readonly_enabled:
            log.info("tenant=%s step=starrocks-iceberg disabled", name)
            return "disabled"

        if self._keycloak is None:
            raise RuntimeError("KEYCLOAK_URL is not configured")

        specs = []
        if main_enabled:
            specs.append(
                (
                    "main",
                    STARROCKS_ICEBERG_CLIENT_ID,
                    STARROCKS_ICEBERG_SECRET_NAME,
                    STARROCKS_ICEBERG_GROUPS,
                    f"{name}-starrocks",
                    f"{name}-starrocks-iceberg",
                )
            )
        if readonly_enabled:
            specs.append(
                (
                    "readonly",
                    STARROCKS_ICEBERG_READONLY_CLIENT_ID,
                    STARROCKS_ICEBERG_READONLY_SECRET_NAME,
                    STARROCKS_ICEBERG_READONLY_GROUPS,
                    f"{name}-starrocks-consumer",
                    f"{name}-starrocks-iceberg-ro",
                )
            )

        for (
            label,
            client_key,
            secret_key,
            groups_key,
            default_client_id,
            default_secret_name,
        ) in specs:
            client_id = (annotations.get(client_key) or default_client_id).strip()
            secret_name = (
                annotations.get(secret_key) or default_secret_name
            ).strip()
            raw_groups = annotations.get(groups_key) or ""
            groups = [
                item for item in re.split(r"[\s,]+", raw_groups.strip()) if item
            ]
            if not groups:
                raise RuntimeError(f"{groups_key} is empty")

            secret = self._k8s.get_secret(
                name, secret_name, "client-secret"
            ).strip()
            if not secret:
                raise RuntimeError(
                    f"secret {name}/{secret_name} has empty client-secret"
                )

            self._keycloak.ensure_service_client(
                client_id=client_id,
                secret=secret,
                audience=self._config.iceberg_oauth_audience,
                groups=groups,
            )
            log.info(
                "tenant=%s step=starrocks-iceberg %s ready (client=%s)",
                name,
                label,
                client_id,
            )
        return "ready"

    def _patch(self, name: str, annotations: dict[str, str | None]) -> None:
        if self._config.dry_run:
            return
        self._k8s.patch_annotations(name, annotations)
