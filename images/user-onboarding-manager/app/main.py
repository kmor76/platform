from __future__ import annotations

import logging
import sys
import time
from typing import Any

from .config import Config, ConfigError
from .k8s_client import K8sClient
from .reconcile import Reconciler

log = logging.getLogger("user-onboarding-manager")


def _process_all(reconciler: Reconciler, k8s: K8sClient) -> int:
    try:
        users = k8s.list_platform_users()
    except Exception:
        log.exception("failed to list PlatformUser resources")
        return 1
    for body in users:
        try:
            # Периодический проход — это resync: он должен чинить дрейф даже
            # при неизменном generation.
            reconciler.process(body, force=True)
        except Exception:  # noqa: BLE001 - one user must not stop the loop
            name = (body.get("metadata") or {}).get("name", "<unknown>")
            log.exception("platformuser=%s unexpected failure", name)
    return 0


def run(config: Config) -> int:
    k8s = K8sClient(config.namespace)
    reconciler = Reconciler(config, k8s)

    if config.run_once:
        log.info("RUN_ONCE=true: reconciling all PlatformUser resources")
        return _process_all(reconciler, k8s)

    # Начальный проход: подхватываем всё, что было создано до старта.
    _process_all(reconciler, k8s)

    while True:
        try:
            log.info(
                "watching PlatformUser resources in namespace %s",
                config.namespace,
            )
            for event in k8s.watch_platform_users(
                timeout_seconds=int(config.resync_seconds)
            ):
                body: dict[str, Any] = event.get("object") or {}
                event_type = event.get("type")
                if event_type == "ERROR":
                    log.error("watch error: %s", body)
                    continue
                if event_type == "BOOKMARK" or event_type == "DELETED":
                    continue
                try:
                    reconciler.process(body)
                except Exception:  # noqa: BLE001 - keep the controller alive
                    name = (body.get("metadata") or {}).get("name", "<unknown>")
                    log.exception("platformuser=%s unexpected failure", name)
        except Exception:  # noqa: BLE001 - reconnect after API/network errors
            log.exception("watch stream failed; reconnecting")
            time.sleep(min(config.resync_seconds, 30.0))
        # После таймаута watch или ошибки — полный проход (resync).
        _process_all(reconciler, k8s)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        config = Config.from_env()
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    logging.getLogger().setLevel(config.log_level)
    try:
        return run(config)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
