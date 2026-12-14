from __future__ import annotations

import base64
import logging
from typing import Any

from kubernetes import client, config, watch
from kubernetes.client.exceptions import ApiException

log = logging.getLogger(__name__)

GROUP = "platform.gitflic.ru"
VERSION = "v1alpha1"
PLURAL = "platformusers"
FINALIZER = "platform.gitflic.ru/user-onboarding"
MANAGED_BY = "app.kubernetes.io/managed-by"
MANAGED_BY_VALUE = "user-onboarding-manager"
USER_LABEL = "platform.gitflic.ru/user"


class K8sClient:
    def __init__(self, namespace: str) -> None:
        try:
            config.load_incluster_config()
        except config.ConfigException:
            # Локальный запуск/тесты: используем текущий kubeconfig.
            config.load_kube_config()
        self._namespace = namespace
        self._core = client.CoreV1Api()
        self._custom = client.CustomObjectsApi()

    # --- namespaces ---------------------------------------------------------
    def get_namespace(self, name: str) -> dict[str, Any] | None:
        try:
            return self._core.read_namespace(name).to_dict()
        except ApiException as exc:
            if exc.status == 404:
                return None
            raise

    # --- PlatformUser CR ----------------------------------------------------
    def get_platform_user(self, name: str) -> dict[str, Any] | None:
        try:
            return self._custom.get_namespaced_custom_object(
                GROUP, VERSION, self._namespace, PLURAL, name
            )
        except ApiException as exc:
            if exc.status == 404:
                return None
            raise

    def list_platform_users(self) -> list[dict[str, Any]]:
        result = self._custom.list_namespaced_custom_object(
            GROUP, VERSION, self._namespace, PLURAL
        )
        return list(result.get("items") or [])

    def watch_platform_users(self, timeout_seconds: int = 300):
        watcher = watch.Watch()
        return watcher.stream(
            self._custom.list_namespaced_custom_object,
            GROUP,
            VERSION,
            self._namespace,
            PLURAL,
            timeout_seconds=timeout_seconds,
        )

    def patch_status(self, name: str, status: dict[str, Any]) -> None:
        self._custom.patch_namespaced_custom_object_status(
            GROUP,
            VERSION,
            self._namespace,
            PLURAL,
            name,
            {"status": status},
            _content_type="application/merge-patch+json",
        )

    def add_finalizer(self, name: str, finalizer: str) -> None:
        body = self.get_platform_user(name)
        if body is None:
            return
        current = list((body.get("metadata") or {}).get("finalizers") or [])
        if finalizer in current:
            return
        self._custom.patch_namespaced_custom_object(
            GROUP,
            VERSION,
            self._namespace,
            PLURAL,
            name,
            {"metadata": {"finalizers": current + [finalizer]}},
            _content_type="application/merge-patch+json",
        )

    def remove_finalizer(self, name: str, finalizer: str) -> None:
        body = self.get_platform_user(name)
        if body is None:
            return
        current = list((body.get("metadata") or {}).get("finalizers") or [])
        if finalizer not in current:
            return
        self._custom.patch_namespaced_custom_object(
            GROUP,
            VERSION,
            self._namespace,
            PLURAL,
            name,
            {"metadata": {"finalizers": [f for f in current if f != finalizer]}},
            _content_type="application/merge-patch+json",
        )

    # --- Secrets ------------------------------------------------------------
    def get_secret(self, name: str) -> dict[str, str] | None:
        try:
            secret = self._core.read_namespaced_secret(name, self._namespace)
        except ApiException as exc:
            if exc.status == 404:
                return None
            raise
        data = secret.data or {}
        return {
            key: base64.b64decode(value).decode("utf-8")
            for key, value in data.items()
        }

    def upsert_secret(
        self,
        name: str,
        data: dict[str, str],
        labels: dict[str, str],
        owner: dict[str, Any] | None = None,
    ) -> None:
        encoded = {
            key: base64.b64encode(value.encode("utf-8")).decode("ascii")
            for key, value in data.items()
        }
        metadata = client.V1ObjectMeta(name=name, namespace=self._namespace, labels=labels)
        if owner:
            metadata.owner_references = [
                client.V1OwnerReference(
                    api_version=owner["apiVersion"],
                    kind=owner["kind"],
                    name=owner["name"],
                    uid=owner["uid"],
                    controller=True,
                    # Финализатор контроллера сам удаляет Secret; foreground
                    # deletion не нужен и требует прав на finalizers owner'а.
                    block_owner_deletion=False,
                )
            ]
        secret = client.V1Secret(metadata=metadata, data=encoded, type="Opaque")
        try:
            existing = self._core.read_namespaced_secret(name, self._namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise
            self._core.create_namespaced_secret(self._namespace, secret)
            log.info("secret created: %s", name)
            return
        secret.metadata.resource_version = existing.metadata.resource_version
        self._core.replace_namespaced_secret(name, self._namespace, secret)
        log.info("secret updated: %s", name)

    def delete_secret(self, name: str) -> None:
        try:
            self._core.delete_namespaced_secret(name, self._namespace)
            log.info("secret deleted: %s", name)
        except ApiException as exc:
            if exc.status != 404:
                raise
