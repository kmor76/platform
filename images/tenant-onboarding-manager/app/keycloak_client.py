from __future__ import annotations

import logging
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)

# Scopes, которые нужны клиенту тенанта:
#   groups — claim groups из LDAP-федерации Keycloak (RBAC в OPA/JupyterHub);
#   остальные — базовые OIDC/OAuth2 scopes realm platform.
DEFAULT_CLIENT_SCOPES = (
    "basic",
    "profile",
    "email",
    "roles",
    "web-origins",
    "acr",
    "groups",
)


@dataclass
class KeycloakClient:
    """Идемпотентное управление OIDC-клиентами тенантов через Keycloak Admin API.

    Авторизация:
      * client_credentials в realm (service account, предпочтительно), если заданы
        client_id/client_secret;
      * иначе password grant bootstrap-администратора в realm master.
    """

    url: str
    realm: str = "platform"
    admin_user: str = "admin"
    admin_password: str = ""
    client_id: str = ""
    client_secret: str = ""
    timeout: float = 30.0
    dry_run: bool = False
    _token: str | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._url = self.url.rstrip("/")
        self._session = requests.Session()
        retry = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
            # Повторяем только безопасные GET: создание клиента делается после
            # проверки существования, повтор POST может создать дубликат.
            allowed_methods=frozenset({"GET"}),
        )
        adapter = HTTPAdapter(max_retries=retry)
        self._session.mount("http://", adapter)
        self._session.mount("https://", adapter)
        self._session.headers.update(
            {"Accept": "application/json", "Content-Type": "application/json"}
        )

    def ensure_client(
        self,
        client_id: str,
        redirect_uris: list[str],
        secret: str,
        web_origins: list[str] | None = None,
    ) -> None:
        client_id = client_id.strip()
        redirect_uris = [uri.strip() for uri in redirect_uris if uri.strip()]
        secret = secret.strip()

        if not client_id:
            raise ValueError("client_id is empty")
        if not redirect_uris:
            raise ValueError(f"redirect_uris is empty for client {client_id!r}")
        if not secret:
            raise ValueError(f"client secret is empty for client {client_id!r}")

        desired = self._desired_client(
            client_id=client_id,
            redirect_uris=redirect_uris,
            secret=secret,
            web_origins=web_origins,
        )

        response = self._request(
            "GET",
            f"/clients?clientId={quote(client_id, safe='')}",
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"failed to look up Keycloak client {client_id}: "
                f"{response.status_code} {response.text[:300]}"
            )
        clients = response.json() or []
        if not clients:
            if self.dry_run:
                log.info("dry-run: would create Keycloak client %s", client_id)
                return
            created = self._request("POST", "/clients", json=desired)
            if created.status_code not in {200, 201, 204}:
                raise RuntimeError(
                    f"failed to create Keycloak client {client_id}: "
                    f"{created.status_code} {created.text[:300]}"
                )
            log.info("Keycloak client created: %s", client_id)
            return

        existing = clients[0]
        internal_id = existing.get("id")
        if not internal_id:
            raise RuntimeError(f"Keycloak client {client_id} has no internal id")

        if self._client_matches(existing, desired):
            log.info("Keycloak client already up to date: %s", client_id)
            return

        if self.dry_run:
            log.info("dry-run: would update Keycloak client %s", client_id)
            return

        updated = self._request(
            "PUT",
            f"/clients/{quote(str(internal_id), safe='')}",
            json={**desired, "id": internal_id},
        )
        if updated.status_code not in {200, 204}:
            raise RuntimeError(
                f"failed to update Keycloak client {client_id}: "
                f"{updated.status_code} {updated.text[:300]}"
            )
        log.info("Keycloak client updated: %s", client_id)

    def _desired_client(
        self,
        client_id: str,
        redirect_uris: list[str],
        secret: str,
        web_origins: list[str] | None,
    ) -> dict:
        origins = web_origins or self._origins(redirect_uris)
        return {
            "clientId": client_id,
            "name": f"Tenant {client_id}",
            "description": "Tenant OIDC client: JupyterHub + oauth2-proxy",
            "enabled": True,
            "protocol": "openid-connect",
            "publicClient": False,
            "clientAuthenticatorType": "client-secret",
            "secret": secret,
            "standardFlowEnabled": True,
            "implicitFlowEnabled": False,
            "directAccessGrantsEnabled": False,
            "serviceAccountsEnabled": False,
            "frontchannelLogout": True,
            "redirectUris": redirect_uris,
            "webOrigins": origins,
            "defaultClientScopes": list(DEFAULT_CLIENT_SCOPES),
        }

    def _client_matches(self, existing: dict, desired: dict) -> bool:
        for key in (
            "publicClient",
            "standardFlowEnabled",
            "implicitFlowEnabled",
            "directAccessGrantsEnabled",
            "serviceAccountsEnabled",
            "frontchannelLogout",
            "protocol",
            "clientAuthenticatorType",
        ):
            if existing.get(key) != desired.get(key):
                return False

        if set(existing.get("redirectUris") or []) != set(desired["redirectUris"]):
            return False
        if set(existing.get("webOrigins") or []) != set(desired["webOrigins"]):
            return False
        if set(existing.get("defaultClientScopes") or []) != set(
            desired["defaultClientScopes"]
        ):
            return False

        internal_id = existing.get("id")
        if not internal_id:
            return False
        # Секрет не возвращается в общем представлении клиента — читаем отдельно.
        secret_response = self._request(
            "GET",
            f"/clients/{quote(str(internal_id), safe='')}/client-secret",
        )
        if secret_response.status_code != 200:
            return False
        return (secret_response.json() or {}).get("value") == desired["secret"]

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        headers = dict(kwargs.pop("headers", {}))
        headers["Authorization"] = f"Bearer {self._admin_token()}"
        return self._session.request(
            method,
            f"{self._url}/admin/realms/{quote(self.realm, safe='')}{path}",
            headers=headers,
            timeout=self.timeout,
            **kwargs,
        )

    def _admin_token(self) -> str:
        if self._token:
            return self._token

        if self.client_id and self.client_secret:
            token_url = (
                f"{self._url}/realms/{quote(self.realm, safe='')}"
                "/protocol/openid-connect/token"
            )
            data = {
                "grant_type": "client_credentials",
                "client_id": self.client_id,
                "client_secret": self.client_secret,
            }
            source = f"service account {self.client_id}"
        else:
            if not self.admin_password:
                raise RuntimeError(
                    "Keycloak auth is not configured: set "
                    "KEYCLOAK_CLIENT_ID/KEYCLOAK_CLIENT_SECRET or "
                    "KEYCLOAK_ADMIN_PASSWORD"
                )
            token_url = f"{self._url}/realms/master/protocol/openid-connect/token"
            data = {
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": self.admin_user,
                "password": self.admin_password,
            }
            source = f"admin {self.admin_user}"

        response = self._session.post(
            token_url,
            data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            timeout=self.timeout,
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"Keycloak token request failed ({source}): "
                f"{response.status_code} {response.text[:300]}"
            )
        token = (response.json() or {}).get("access_token")
        if not token:
            raise RuntimeError("Keycloak token response has no access_token")
        self._token = token
        return token

    @staticmethod
    def _origins(redirect_uris: list[str]) -> list[str]:
        origins = set()
        for uri in redirect_uris:
            parsed = urlsplit(uri)
            if parsed.scheme and parsed.netloc:
                origins.add(f"{parsed.scheme}://{parsed.netloc}")
        return sorted(origins)
