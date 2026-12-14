from __future__ import annotations

import logging
import sys
from collections import Counter

from .config import Config, ConfigError
from .k8s import K8sClient
from .onboarding import Onboarder, OnboardingResult

log = logging.getLogger("tenant-onboarding-manager")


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

    k8s = K8sClient()
    try:
        namespaces = k8s.list_tenants(config.selector)
    except Exception:
        log.exception("failed to list tenant namespaces")
        return 2

    onboarder = Onboarder(config, k8s=k8s)
    results = []
    for namespace in namespaces:
        try:
            results.append(onboarder.process(namespace))
        except Exception as exc:  # noqa: BLE001 - one tenant must not stop the run
            name = getattr(namespace.metadata, "name", "<unknown>")
            log.exception("tenant=%s unexpected failure", name)
            results.append(OnboardingResult(name, "failed", str(exc)))

    counts = Counter(result.outcome for result in results)
    log.info(
        "summary: namespaces=%d ready=%d skipped=%d failed=%d dry_run=%d",
        len(results),
        counts.get("ready", 0),
        counts.get("skipped", 0),
        counts.get("failed", 0),
        counts.get("dry-run", 0),
    )
    return 1 if counts.get("failed", 0) else 0


if __name__ == "__main__":
    sys.exit(main())
