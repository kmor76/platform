from app.keycloak_client import DEFAULT_CLIENT_SCOPES, KeycloakClient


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
