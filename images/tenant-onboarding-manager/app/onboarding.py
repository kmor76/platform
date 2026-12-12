from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Callable

from . import status
from .config import Config
from .iceberg_client import IcebergClient
from .k8s import K8sClient
from .ldap_client import LdapClient
from .policy import PolicyRenderer
from .s3_client import S3Client

log = logging.getLogger(__name__)

TENANT_RE = re.compile(r"^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$")
# <tenant>-private — это S3 bucket, максимум 63 символа.
MAX_TENANT_LENGTH = 55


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
            log.info("tenant=%s dry-run: would ensure LDAP/S3/IAM/Iceberg", name)
            return OnboardingResult(name, "dry-run")

        self._patch(
            name,
            {
                status.STATUS: "in-progress",
                status.UPDATED_AT: status.now(),
            },
        )

        steps: list[tuple[str, Callable[[], None]]] = [
            ("ldap", lambda: self._ldap.ensure_groups(name)),
            ("s3", lambda: self._s3.ensure_buckets(name)),
            ("iam", lambda: self._s3.ensure_iam(name)),
            ("iceberg", lambda: self._iceberg.ensure_tenant_namespaces(name)),
        ]

        for step, action in steps:
            try:
                action()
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
            self._patch(name, {status.STEP_ANNOTATIONS[step]: "ready"})
            log.info("tenant=%s step=%s ready", name, step)

        self._patch(name, status.ready_annotations(self._spec_hash))
        log.info("tenant=%s onboarding ready", name)
        return OnboardingResult(name, "ready")

    def _patch(self, name: str, annotations: dict[str, str | None]) -> None:
        if self._config.dry_run:
            return
        self._k8s.patch_annotations(name, annotations)
