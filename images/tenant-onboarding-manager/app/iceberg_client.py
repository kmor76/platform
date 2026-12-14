from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import quote

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)


@dataclass
class IcebergClient:
    rest_uri: str
    timeout: float = 30.0
    dry_run: bool = False

    def __post_init__(self) -> None:
        self._rest_uri = self.rest_uri.rstrip("/")
        self._session = requests.Session()
        retry = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "POST"}),
        )
        adapter = HTTPAdapter(max_retries=retry)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)
        self._session.headers.update(
            {"Content-Type": "application/json", "Accept": "application/json"}
        )

    def ensure_tenant_namespaces(self, tenant: str) -> None:
        self._ensure_namespace(f"{tenant}-private", f"s3://{tenant}-private")
        self._ensure_namespace(f"{tenant}-public", f"s3://{tenant}-public")

    def _ensure_namespace(self, name: str, location: str) -> None:
        namespace_url = f"{self._rest_uri}/v1/namespaces/{quote(name, safe='')}"
        response = self._session.get(namespace_url, timeout=self.timeout)

        if response.status_code == 200:
            properties = (response.json() or {}).get("properties") or {}
            if properties.get("location") == location:
                log.info("Iceberg namespace already exists: %s", name)
                return
            if self.dry_run:
                log.info(
                    "dry-run: would set Iceberg namespace %s location to %s",
                    name,
                    location,
                )
                return
            updated = self._session.post(
                f"{namespace_url}/properties",
                json={"updates": {"location": location}},
                timeout=self.timeout,
            )
            if updated.status_code not in {200, 204}:
                raise RuntimeError(
                    f"failed to update Iceberg namespace {name}: "
                    f"{updated.status_code} {updated.text}"
                )
            log.info("Iceberg namespace location updated: %s -> %s", name, location)
            return

        if response.status_code == 404:
            if self.dry_run:
                log.info(
                    "dry-run: would create Iceberg namespace %s at %s", name, location
                )
                return
            created = self._session.post(
                f"{self._rest_uri}/v1/namespaces",
                json={"namespace": [name], "properties": {"location": location}},
                timeout=self.timeout,
            )
            if created.status_code in {200, 201}:
                log.info("Iceberg namespace created: %s at %s", name, location)
                return
            if created.status_code == 409:
                log.info("Iceberg namespace already exists (race): %s", name)
                return
            raise RuntimeError(
                f"failed to create Iceberg namespace {name}: "
                f"{created.status_code} {created.text}"
            )

        raise RuntimeError(
            f"failed to read Iceberg namespace {name}: "
            f"{response.status_code} {response.text}"
        )
