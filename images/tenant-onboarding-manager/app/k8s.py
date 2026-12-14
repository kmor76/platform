from __future__ import annotations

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
