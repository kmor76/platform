from unittest.mock import MagicMock

from app.keycloak_client import (
    DEFAULT_CLIENT_SCOPES,
    SERVICE_CLIENT_SCOPES,
    KeycloakClient,
)


def test_origins_are_derived_from_redirect_uris():
    origins = KeycloakClient._origins(
        [
            "http://tenant-jupyter.example:30080/hub/oauth_callback",
            "http://tenant-demo.example:30080/oauth2/callback",
            "http://tenant-jupyter.example:30080/other",
        ]
    )

    assert origins == [
        "http://tenant-demo.example:30080",
        "http://tenant-jupyter.example:30080",
    ]


def test_desired_client_is_confidential_with_groups_scope():
    client = KeycloakClient(url="http://keycloak:80", realm="platform")

    desired = client._desired_client(
        client_id="acme",
        redirect_uris=["http://acme-jupyter.example:30080/hub/oauth_callback"],
        secret="s3cr3t",
        web_origins=None,
    )

    assert desired["clientId"] == "acme"
    assert desired["publicClient"] is False
    assert desired["standardFlowEnabled"] is True
    assert desired["directAccessGrantsEnabled"] is False
    assert desired["secret"] == "s3cr3t"
    assert desired["redirectUris"] == [
        "http://acme-jupyter.example:30080/hub/oauth_callback"
    ]
    assert desired["webOrigins"] == ["http://acme-jupyter.example:30080"]
    assert set(DEFAULT_CLIENT_SCOPES) <= set(desired["defaultClientScopes"])
    assert "groups" in desired["defaultClientScopes"]


def test_desired_service_client_enables_service_account_without_groups_scope():
    desired = KeycloakClient._desired_service_client(
        client_id="acme-starrocks", secret="s3cr3t"
    )

    assert desired["clientId"] == "acme-starrocks"
    assert desired["publicClient"] is False
    assert desired["standardFlowEnabled"] is False
    assert desired["directAccessGrantsEnabled"] is False
    assert desired["serviceAccountsEnabled"] is True
    assert desired["clientAuthenticatorType"] == "client-secret"
    assert desired["secret"] == "s3cr3t"
    assert set(desired["defaultClientScopes"]) == set(SERVICE_CLIENT_SCOPES)
    assert "groups" not in desired["defaultClientScopes"]


def test_desired_service_mappers_add_audience_and_hardcoded_groups():
    mappers = KeycloakClient._desired_service_mappers(
        audience="iceberg", groups=["acme-member", "other-consumer"]
    )

    by_name = {mapper["name"]: mapper for mapper in mappers}
    audience = by_name["iceberg-audience"]
    assert audience["protocolMapper"] == "oidc-audience-mapper"
    assert audience["config"]["included.custom.audience"] == "iceberg"

    groups = by_name["starrocks-groups"]
    assert groups["protocolMapper"] == "oidc-hardcoded-claim-mapper"
    assert groups["config"]["claim.name"] == "groups"
    assert groups["config"]["claim.value"] == '["acme-member","other-consumer"]'
    assert groups["config"]["jsonType.label"] == "JSON"


def test_mapper_matches_ignores_extra_keycloak_config():
    desired = {
        "name": "starrocks-groups",
        "protocolMapper": "oidc-hardcoded-claim-mapper",
        "config": {"claim.name": "groups", "claim.value": '["acme-member"]'},
    }
    existing = {
        "id": "m1",
        "name": "starrocks-groups",
        "protocolMapper": "oidc-hardcoded-claim-mapper",
        "config": {
            "claim.name": "groups",
            "claim.value": '["acme-member"]',
            "some.default": "x",
        },
    }

    assert KeycloakClient._mapper_matches(existing, desired)

    existing["config"]["claim.value"] = '["acme-consumer"]'
    assert not KeycloakClient._mapper_matches(existing, desired)


def test_normalize_groups_strips_dedupes_and_preserves_order():
    assert KeycloakClient._normalize_groups(
        [" acme-member ", "acme-member", "", "other-consumer"]
    ) == ["acme-member", "other-consumer"]


class _Response:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload


def test_ensure_service_client_creates_client_and_mappers():
    client = KeycloakClient(url="http://keycloak:80", realm="platform")
    client._token = "admin-token"
    session = MagicMock()
    client._session = session
    session.request.side_effect = [
        _Response(payload=[]),
        _Response(status_code=201, payload={}),
        _Response(payload=[{"id": "cid", "clientId": "acme-starrocks"}]),
        _Response(payload=[]),
        _Response(status_code=201, payload={}),
        _Response(status_code=201, payload={}),
    ]

    client.ensure_service_client(
        client_id="acme-starrocks",
        secret="s3cr3t",
        audience="iceberg",
        groups=["acme-member"],
    )

    calls = session.request.call_args_list
    assert calls[0].args == ("GET", "http://keycloak:80/admin/realms/platform/clients?clientId=acme-starrocks")
    assert calls[1].args == ("POST", "http://keycloak:80/admin/realms/platform/clients")
    assert calls[1].kwargs["json"]["serviceAccountsEnabled"] is True
    assert calls[1].kwargs["json"]["publicClient"] is False
    assert calls[4].args[1].endswith("/clients/cid/protocol-mappers/models")
    assert calls[4].kwargs["json"]["name"] == "iceberg-audience"
    assert calls[5].kwargs["json"]["name"] == "starrocks-groups"
