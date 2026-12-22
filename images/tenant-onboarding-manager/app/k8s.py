from __future__ import annotations

import base64
import logging
from typing import Any

from kubernetes import client, config as kube_config
from kubernetes.client.rest import ApiException

log = logging.getLogger(__name__)


class K8sClient:
    """Минимальный клиент Kubernetes API для CronJob-контроллера."""

    def __init__(self) -> None:
        try:
            kube_config.load_incluster_config()
        except kube_config.ConfigException:
            # Удобно для локального запуска/тестов.
            kube_config.load_kube_config()
        self._api = client.CoreV1Api()

    def list_tenants(self, label_selector: str) -> list[Any]:
        result = self._api.list_namespace(label_selector=label_selector)
        return list(result.items)

    def patch_annotations(
        self, namespace: str, annotations: dict[str, str | None]
    ) -> None:
        body = {"metadata": {"annotations": annotations}}
        try:
            self._api.patch_namespace(namespace, body)
        except ApiException as exc:
            if exc.status == 404:
                log.warning(
                    "namespace %s disappeared while patching annotations", namespace
                )
                return
            raise

    def get_secret(self, namespace: str, name: str, key: str) -> str:
        """Читает значение из Secret тенанта (для OIDC client secret)."""
        try:
            secret = self._api.read_namespaced_secret(name, namespace)
        except ApiException as exc:
            if exc.status == 404:
                raise RuntimeError(
                    f"secret {namespace}/{name} not found"
                ) from exc
            raise

        data = secret.data or {}
        if key not in data:
            raise RuntimeError(f"secret {namespace}/{name} has no key {key!r}")
        try:
            return base64.b64decode(data[key]).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise RuntimeError(
                f"secret {namespace}/{name} key {key!r} is not valid base64/utf-8"
            ) from exc

    def get_secret_data(
        self, namespace: str, name: str
    ) -> dict[str, str] | None:
        """Возвращает все ключи Secret или None, если Secret не существует."""
        try:
            secret = self._api.read_namespaced_secret(name, namespace)
        except ApiException as exc:
            if exc.status == 404:
                return None
            raise
        result: dict[str, str] = {}
        for key, value in (secret.data or {}).items():
            try:
                result[str(key)] = base64.b64decode(value).decode("utf-8")
            except (ValueError, UnicodeDecodeError) as exc:
                raise RuntimeError(
                    f"secret {namespace}/{name} key {key!r} is not valid base64/utf-8"
                ) from exc
        return result

    def upsert_secret(
        self,
        namespace: str,
        name: str,
        data: dict[str, str],
        labels: dict[str, str] | None = None,
    ) -> None:
        metadata = client.V1ObjectMeta(
            name=name, namespace=namespace, labels=labels or {}
        )
        secret = client.V1Secret(
            metadata=metadata,
            type="Opaque",
            string_data=data,
        )
        try:
            existing = self._api.read_namespaced_secret(name, namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise
            self._api.create_namespaced_secret(namespace, secret)
            log.info("secret created: %s/%s", namespace, name)
            return
        secret.metadata.resource_version = existing.metadata.resource_version
        self._api.replace_namespaced_secret(name, namespace, secret)
        log.info("secret updated: %s/%s", namespace, name)

    def get_configmap_data(self, namespace: str, name: str) -> dict[str, str] | None:
        try:
            configmap = self._api.read_namespaced_config_map(name, namespace)
        except ApiException as exc:
            if exc.status == 404:
                return None
            raise
        return {str(k): str(v) for k, v in (configmap.data or {}).items()}

    def upsert_configmap(
        self,
        namespace: str,
        name: str,
        data: dict[str, str],
        labels: dict[str, str] | None = None,
    ) -> None:
        metadata = client.V1ObjectMeta(
            name=name, namespace=namespace, labels=labels or {}
        )
        configmap = client.V1ConfigMap(metadata=metadata, data=data)
        try:
            existing = self._api.read_namespaced_config_map(name, namespace)
        except ApiException as exc:
            if exc.status != 404:
                raise
            self._api.create_namespaced_config_map(namespace, configmap)
            log.info("configmap created: %s/%s", namespace, name)
            return
        configmap.metadata.resource_version = existing.metadata.resource_version
        self._api.replace_namespaced_config_map(name, namespace, configmap)
        log.info("configmap updated: %s/%s", namespace, name)
