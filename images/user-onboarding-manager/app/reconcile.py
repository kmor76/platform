from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from .config import Config
from .credentials import generate_password
from .k8s_client import (
    API_VERSION,
    CREDENTIALS_LABEL,
    FINALIZER,
    MANAGED_BY,
    MANAGED_BY_VALUE,
    USER_LABEL,
)
from .ldap_client import LdapClient
from .models import PlatformUser, UserValidationError
from .s3_client import S3Client

log = logging.getLogger(__name__)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _condition(
    status: str, reason: str, message: str = ""
) -> list[dict[str, str]]:
    return [
        {
            "type": "Ready",
            "status": status,
            "reason": reason,
            "message": message[:1024],
            "lastTransitionTime": now(),
        }
    ]


class Reconciler:
    def __init__(
        self,
        config: Config,
        k8s: Any,
        ldap: LdapClient | None = None,
        s3: S3Client | None = None,
    ) -> None:
        self._config = config
        self._k8s = k8s
        self._ldap = ldap or LdapClient(
            uri=config.ldap_uri,
            base_dn=config.ldap_base_dn,
            bind_dn=config.ldap_bind_dn,
            user_ou=config.ldap_user_ou,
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
            dry_run=config.dry_run,
        )

    def process(self, body: dict[str, Any], force: bool = False) -> None:
        try:
            user = PlatformUser.from_body(body)
        except UserValidationError as exc:
            metadata = body.get("metadata") or {}
            name = metadata.get("name", "<unknown>")
            generation = metadata.get("generation", 0)
            existing = body.get("status") or {}
            if existing.get("observedGeneration") == generation and any(
                condition.get("reason") == "InvalidSpec"
                for condition in existing.get("conditions") or []
            ):
                return
            log.error("platformuser=%s validation failed: %s", name, exc)
            self._patch_status(
                name,
                {
                    "observedGeneration": generation,
                    "conditions": _condition("False", "InvalidSpec", str(exc)),
                },
            )
            return

        if self._config.platform_core:
            if not user.platform_core:
                log.warning(
                    "platformuser=%s skipped: spec.platformCore is required "
                    "when PLATFORM_CORE=%s",
                    user.name,
                    self._config.platform_core,
                )
                return
            if user.platform_core != self._config.platform_core:
                log.info(
                    "platformuser=%s skipped: platformCore=%s, this core=%s",
                    user.name,
                    user.platform_core,
                    self._config.platform_core,
                )
                return

        if not force and not user.is_deleting and self._already_observed(body, user):
            log.debug(
                "platformuser=%s skipped: generation %s already reconciled",
                user.name,
                user.generation,
            )
            return

        log.info(
            "platformuser=%s uid=%s generation=%s deleting=%s",
            user.name,
            user.uid,
            user.generation,
            user.is_deleting,
        )

        if user.is_deleting:
            self._finalize(user, body)
            return

        if FINALIZER not in user.finalizers:
            self._k8s.add_finalizer(user.name, FINALIZER)

        try:
            self._reconcile(user, body)
        except Exception as exc:  # noqa: BLE001 - status must reflect any failure
            log.exception("platformuser=%s reconcile failed", user.name)
            self._patch_status(
                user.name,
                {
                    "observedGeneration": user.generation,
                    "conditions": _condition("False", "ReconcileFailed", str(exc)),
                },
            )

    # --- main reconcile -----------------------------------------------------
    def _reconcile(self, user: PlatformUser, body: dict[str, Any]) -> None:
        self._validate_tenants(user)

        secret_name = self._secret_name(user)
        existing_secret = self._k8s.get_secret(secret_name)

        if user.credentials_mode == "external":
            # Внешний Secret — вход, а не выход: он может быть SealedSecret и
            # управляться ArgoCD. Контроллер не должен его перезаписывать.
            if user.credential_secret_name == secret_name:
                raise RuntimeError(
                    "spec.credentials.secretRef.name must differ from the "
                    f"managed secret {secret_name!r}"
                )
            source = self._k8s.get_secret(user.credential_secret_name)
            if source is None:
                raise RuntimeError(
                    f"credentials secret {user.credential_secret_name!r} not found "
                    "(spec.credentials.mode=external)"
                )
            password = source.get("LDAP_PASSWORD", "")
            if not password:
                raise RuntimeError(
                    f"credentials secret {user.credential_secret_name!r} "
                    "has no LDAP_PASSWORD"
                )
        else:
            # Явный пароль из CR (только для тестовых сценариев) фиксирован и
            # имеет приоритет над Secret: изменение spec.credentials.password
            # обновляет пароль в LDAP. Если поле убрать, останется текущий
            # пароль из Secret (ротация — удалением LDAP_PASSWORD из Secret).
            password = (
                user.credentials_password
                or (existing_secret or {}).get("LDAP_PASSWORD")
                or generate_password()
            )

        if user.credentials_s3_reuse_ldap and not (8 <= len(password) <= 128):
            raise RuntimeError(
                "LDAP password must be 8-128 characters when "
                "spec.credentials.s3ReuseLdapCredentials is true "
                f"(got {len(password)})"
            )

        user_exists = self._ldap.user_exists(user.uid)
        password_changed = (
            not user_exists
            or existing_secret is None
            or existing_secret.get("LDAP_PASSWORD") != password
        )

        ldap_dn = self._ldap.ensure_user(
            uid=user.uid,
            cn=user.cn,
            sn=user.sn,
            email=user.email,
            password=password,
            update_password=password_changed,
        )

        desired = user.group_names
        added_ldap, removed_ldap = self._ldap.ensure_managed_memberships(
            user.uid, desired
        )

        self._s3.ensure_user(user.uid)
        added_s3, removed_s3 = self._s3.ensure_managed_groups(user.uid, desired)

        existing_key_id = (existing_secret or {}).get("S3_ACCESS_KEY_ID", "")
        existing_key_secret = (existing_secret or {}).get(
            "S3_SECRET_ACCESS_KEY", ""
        )
        if user.credentials_s3_reuse_ldap:
            access_key_id, secret_access_key, key_created = (
                self._s3.ensure_fixed_access_key(
                    user.uid,
                    access_key_id=user.uid,
                    secret_access_key=password,
                    existing_access_key_id=existing_key_id,
                    existing_secret_access_key=existing_key_secret,
                )
            )
        else:
            if existing_key_id == user.uid:
                # Переключились с s3ReuseLdapCredentials на generated:
                # не переиспользуем ключ, чей AccessKeyId совпадает с uid.
                existing_key_id = ""
                existing_key_secret = ""
            access_key_id, secret_access_key, key_created = (
                self._s3.ensure_access_key(
                    user.uid,
                    existing_access_key_id=existing_key_id,
                    existing_secret_access_key=existing_key_secret,
                )
            )

        secret_data = {
            "LDAP_URL": self._config.ldap_uri,
            "LDAP_BIND_DN": ldap_dn,
            "LDAP_USERNAME": user.uid,
            "LDAP_PASSWORD": password,
            "S3_ENDPOINT": self._config.s3_endpoint,
            "S3_REGION": self._config.s3_region,
            "S3_ACCESS_KEY_ID": access_key_id,
            "S3_SECRET_ACCESS_KEY": secret_access_key,
            "S3_TENANTS": ",".join(sorted(m.tenant for m in user.memberships)),
            "S3_ROLES": ",".join(
                sorted(f"{m.tenant}:{m.role}" for m in user.memberships)
            ),
        }

        if not self._config.dry_run:
            self._k8s.upsert_secret(
                secret_name,
                secret_data,
                labels={
                    MANAGED_BY: MANAGED_BY_VALUE,
                    USER_LABEL: user.uid,
                    CREDENTIALS_LABEL: "true",
                },
                owner={
                    "apiVersion": body.get("apiVersion", API_VERSION),
                    "kind": body.get("kind", "PlatformUser"),
                    "name": user.name,
                    "uid": user.metadata_uid,
                }
                if user.metadata_uid
                else None,
            )

        self._patch_status(
            user.name,
            {
                "observedGeneration": user.generation,
                "ldapDN": ldap_dn,
                "secretName": secret_name,
                "conditions": _condition(
                    "True",
                    "Reconciled",
                    "LDAP user, S3 IAM user and credentials secret are ready",
                ),
                "lastReconciledAt": now(),
                "ldapMemberships": sorted(desired),
                "s3Groups": sorted(desired),
                "lastKeyCreated": key_created,
            },
        )
        log.info(
            "platformuser=%s ready ldap_added=%s ldap_removed=%s "
            "s3_added=%s s3_removed=%s key_created=%s",
            user.name,
            sorted(added_ldap),
            sorted(removed_ldap),
            sorted(added_s3),
            sorted(removed_s3),
            key_created,
        )

    def _finalize(self, user: PlatformUser, body: dict[str, Any]) -> None:
        log.info(
            "platformuser=%s finalizing deletionPolicy=%s",
            user.name,
            user.deletion_policy,
        )
        try:
            self._ldap.ensure_managed_memberships(user.uid, set())
            self._s3.ensure_managed_groups(user.uid, set())
            if user.deletion_policy == "Delete":
                self._ldap.delete_user(user.uid)
                self._s3.delete_user(user.uid)
            else:
                self._ldap.disable_user(user.uid)
                self._s3.deactivate_all_keys(user.uid)
            if not self._config.dry_run:
                self._k8s.delete_secret(self._secret_name(user))
            self._k8s.remove_finalizer(user.name, FINALIZER)
            log.info("platformuser=%s finalized", user.name)
        except Exception:  # noqa: BLE001 - keep finalizer for periodic retry
            # Не патчим status: иначе watch принесёт MODIFIED и мы зациклимся
            # на повторных попытках. Повтор — на периодическом resync.
            log.exception("platformuser=%s finalize failed", user.name)

    # --- helpers ------------------------------------------------------------
    @staticmethod
    def _already_observed(body: dict[str, Any], user: PlatformUser) -> bool:
        """True, если это событие вызвано нашим же patch status.

        Иначе controller пишет status, watch приносит MODIFIED, controller
        снова пишет status — бесконечный цикл. Полный resync раз в
        RESYNC_SECONDS всё равно вызывает reconcile с force=True.
        """
        status = body.get("status") or {}
        return (
            status.get("observedGeneration") == user.generation
            and bool(status.get("conditions"))
        )

    def _validate_tenants(self, user: PlatformUser) -> None:
        for membership in user.memberships:
            namespace = self._k8s.get_namespace(membership.tenant)
            if namespace is None:
                raise RuntimeError(
                    f"tenant namespace {membership.tenant!r} does not exist"
                )
            labels = (namespace.get("metadata") or {}).get("labels") or {}
            if labels.get("tenant.platform/tenant") != "true":
                raise RuntimeError(
                    f"namespace {membership.tenant!r} is not labelled "
                    "tenant.platform/tenant=true"
                )
            annotations = (
                (namespace.get("metadata") or {}).get("annotations") or {}
            )
            status = annotations.get("tenant.platform/onboarding-status")
            if status and status != "ready":
                raise RuntimeError(
                    f"tenant {membership.tenant!r} onboarding status is "
                    f"{status!r}, expected 'ready'"
                )

    def _secret_name(self, user: PlatformUser) -> str:
        # Выходной Secret всегда один и тот же. Для mode=external входной
        # Secret (secretRef) остаётся нетронутым.
        return f"{self._config.secret_prefix}{user.uid}"

    def _patch_status(self, name: str, status: dict[str, Any]) -> None:
        if self._config.dry_run:
            log.info("dry-run: would patch status for %s: %s", name, status)
            return
        try:
            self._k8s.patch_status(name, status)
        except Exception:  # noqa: BLE001 - object may already be gone
            log.exception("failed to patch status for %s", name)
