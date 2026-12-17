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
            # OIDC-клиент сверяем даже для готового tenant'а: он мог быть
            # удалён/изменён в Keycloak вручную. Остальные шаги дорогие и
            # остаются под skip-логикой.
            try:
                oidc_status = self._ensure_oidc(name, annotations)
            except Exception as exc:  # noqa: BLE001 - per-tenant isolation
                log.exception("tenant=%s step=oidc failed", name)
                self._patch(
                    name,
                    {
                        status.STEP_ANNOTATIONS["oidc"]: "failed",
                        **status.failed_annotations("oidc", str(exc)),
                    },
                )
                return OnboardingResult(name, "failed", f"oidc: {exc}")
            current = annotations.get(status.STEP_ANNOTATIONS["oidc"])
            if current != oidc_status and (
                current is not None or oidc_status != "disabled"
            ):
                self._patch(name, {status.STEP_ANNOTATIONS["oidc"]: oidc_status})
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
                "tenant=%s dry-run: would ensure LDAP/S3/IAM/Iceberg/OIDC", name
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
            ("iceberg", lambda: self._iceberg.ensure_tenant_namespaces(name)),
            ("oidc", lambda: self._ensure_oidc(name, annotations)),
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

    def _patch(self, name: str, annotations: dict[str, str | None]) -> None:
        if self._config.dry_run:
            return
        self._k8s.patch_annotations(name, annotations)
