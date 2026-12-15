from unittest.mock import MagicMock, patch

import pytest

from app.ldap_client import LdapClient


def _client():
    return LdapClient(
        uri="ldap://openldap:389",
        base_dn="dc=platform,dc=local",
        bind_dn="cn=admin,dc=platform,dc=local",
        group_ou="ou=groups,dc=platform,dc=local",
        password="secret",
    )


@patch("app.ldap_client.Connection")
@patch("app.ldap_client.Server")
def test_ldap_creates_missing_groups(mock_server, mock_connection):
    connection = MagicMock()
    connection.bound = True
    connection.search.return_value = False
    connection.entries = []
    connection.result = {"result": 0}
    connection.add.return_value = True
    mock_connection.return_value = connection

    _client().ensure_groups("acme")

    assert connection.add.call_count == 3
    first_call = connection.add.call_args_list[0]
    assert first_call.args[0] == "cn=acme-admin,ou=groups,dc=platform,dc=local"
    assert first_call.args[1] == ["groupOfNames"]
    assert first_call.args[2]["cn"] == "acme-admin"
    assert first_call.args[2]["member"] == [
        "cn=dummy,dc=platform,dc=local"
    ]


@patch("app.ldap_client.Connection")
@patch("app.ldap_client.Server")
def test_ldap_is_idempotent(mock_server, mock_connection):
    connection = MagicMock()
    connection.bound = True
    connection.search.return_value = True
    connection.entries = [MagicMock()]
    connection.result = {"result": 0}
    mock_connection.return_value = connection

    _client().ensure_groups("acme")

    connection.add.assert_not_called()


@patch("app.ldap_client.Connection")
@patch("app.ldap_client.Server")
def test_ldap_reports_missing_group_base(mock_server, mock_connection):
    connection = MagicMock()
    connection.bound = True
    connection.search.return_value = False
    connection.entries = []
    connection.result = {"result": 32}
    mock_connection.return_value = connection

    with pytest.raises(RuntimeError, match="search base does not exist"):
        _client().ensure_groups("acme")


@patch("app.ldap_client.Connection")
@patch("app.ldap_client.Server")
def test_ldap_treats_already_exists_as_success(mock_server, mock_connection):
    connection = MagicMock()
    connection.bound = True
    connection.entries = []
    connection.result = {"result": 0}

    def search_returns_empty(*args, **kwargs):
        connection.result = {"result": 0}
        return False

    def add_returns_already_exists(*args, **kwargs):
        connection.result = {"result": 68}
        return False

    connection.search.side_effect = search_returns_empty
    connection.add.side_effect = add_returns_already_exists
    mock_connection.return_value = connection

    _client().ensure_groups("acme")

    assert connection.add.call_count == 3
