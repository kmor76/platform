import json
from unittest.mock import MagicMock, patch

import pytest

from app.ldap_client import LdapClient
from app.starrocks_ldap import (
    StarRocksLdapError,
    SyncState,
    desired_grants,
    parse_policy,
    parse_state,
    render_sync_sql,
)


DN_PATTERN = "uid=${USER},ou=users,dc=platform,dc=local"


def _policy_json(role_grants, dn_pattern=DN_PATTERN):
    return json.dumps(
        {"roleGrants": role_grants, "userDnPattern": dn_pattern}
    )


def test_parse_policy_and_unknown_role():
    policy = parse_policy(_policy_json({"admin": ["ALL ON ALL DATABASES"]}))
    assert policy.role_grants["admin"] == ["ALL ON ALL DATABASES"]
    assert policy.role_grants["member"] == []
    assert policy.user_dn_pattern == DN_PATTERN
    with pytest.raises(StarRocksLdapError, match="unknown role"):
        parse_policy(_policy_json({"owner": []}))
    with pytest.raises(StarRocksLdapError, match="forbidden"):
        parse_policy(_policy_json({"admin": ["ALL ON ALL DATABASES; DROP"]}))
    with pytest.raises(StarRocksLdapError, match="userDnPattern"):
        parse_policy(_policy_json({}, dn_pattern="uid=admin,dc=x"))


def test_desired_grants_merges_roles_and_skips_reserved():
    policy = {
        "admin": ["ALL ON ALL DATABASES"],
        "member": ["ALL ON ALL DATABASES", "SELECT ON ALL TABLES IN ALL DATABASES"],
        "consumer": ["SELECT ON ALL TABLES IN ALL DATABASES"],
    }
    desired = desired_grants(
        {
            "alice": {"member", "consumer"},
            "root": {"admin"},
            "platform-admin": {"admin"},
            "dummy": {"admin"},
        },
        policy,
    )
    assert desired == {
        "alice": [
            "ALL ON ALL DATABASES",
            "SELECT ON ALL TABLES IN ALL DATABASES",
        ],
        "dummy": ["ALL ON ALL DATABASES"],
    }


def test_render_sync_sql_adds_changes_and_drops():
    sql, state_json = render_sync_sql(
        {"alice": ["SELECT ON ALL TABLES IN ALL DATABASES"]},
        SyncState(
            desired={"bob": ["ALL ON ALL DATABASES"]},
            managed={"bob"},
            grant_history={"bob": ["ALL ON ALL DATABASES"]},
        ),
        DN_PATTERN,
    )
    assert "CREATE USER IF NOT EXISTS 'alice'@'%' IDENTIFIED WITH authentication_ldap_simple AS 'uid=alice,ou=users,dc=platform,dc=local';" in sql
    assert "ALTER USER 'alice'@'%' IDENTIFIED WITH authentication_ldap_simple AS 'uid=alice,ou=users,dc=platform,dc=local';" in sql
    assert "GRANT SELECT ON ALL TABLES IN ALL DATABASES TO 'alice'@'%';" in sql
    assert "DROP USER 'bob'@'%';" in sql
    state = parse_state(state_json)
    assert state.desired == {"alice": ["SELECT ON ALL TABLES IN ALL DATABASES"]}
    assert state.managed == {"alice", "bob"}
    assert state.grant_history["bob"] == ["ALL ON ALL DATABASES"]


def test_render_sync_sql_is_stable_and_revokes_and_grants_on_role_change():
    first_sql, first_state_json = render_sync_sql(
        {"alice": ["SELECT ON ALL TABLES IN ALL DATABASES"]},
        SyncState(
            desired={"alice": ["ALL ON ALL DATABASES"]},
            managed={"alice"},
            grant_history={"alice": ["ALL ON ALL DATABASES"]},
        ),
        DN_PATTERN,
    )
    assert "REVOKE ALL ON ALL DATABASES FROM 'alice'@'%';" in first_sql
    assert "GRANT SELECT ON ALL TABLES IN ALL DATABASES TO 'alice'@'%';" in first_sql

    second_sql, second_state_json = render_sync_sql(
        {"alice": ["SELECT ON ALL TABLES IN ALL DATABASES"]},
        parse_state(first_state_json),
        DN_PATTERN,
    )
    assert second_sql == first_sql
    assert second_state_json == first_state_json


def test_render_sync_sql_no_changes():
    sql, _ = render_sync_sql({}, SyncState(), DN_PATTERN)
    assert sql == "-- No changes\nSELECT 1;\n"


def test_parse_state_migrates_v1():
    state = parse_state(
        json.dumps({"users": {"alice": ["ALL ON ALL DATABASES"]}})
    )
    assert state.desired == {"alice": ["ALL ON ALL DATABASES"]}
    assert state.managed == {"alice"}
    assert state.grant_history == {"alice": ["ALL ON ALL DATABASES"]}


@patch("app.ldap_client.Connection")
@patch("app.ldap_client.Server")
def test_ldap_lists_tenant_roles(mock_server, mock_connection):
    connection = MagicMock()
    connection.bound = True
    connection.result = {"result": 0}
    entries = [
        MagicMock(entry_attributes_as_dict={"member": ["uid=alice,ou=users,dc=platform,dc=local"]}),
        MagicMock(entry_attributes_as_dict={"member": ["uid=bob,ou=users,dc=platform,dc=local"]}),
        MagicMock(entry_attributes_as_dict={"member": ["cn=dummy,dc=platform,dc=local"]}),
    ]
    connection.entries = [entries[0]]
    connection.search.side_effect = [None, None, None]
    mock_connection.return_value = connection

    # Три роли: admin — alice, member — alice+bob, consumer — заглушка.
    entries_by_call = iter(
        [
            [entries[0]],
            [MagicMock(entry_attributes_as_dict={
                "member": [
                    "uid=alice,ou=users,dc=platform,dc=local",
                    "uid=bob,ou=users,dc=platform,dc=local",
                ]
            })],
            [entries[2]],
        ]
    )

    def search(*args, **kwargs):
        connection.entries = next(entries_by_call)

    connection.search.side_effect = search

    roles = LdapClient(
        uri="ldap://openldap:389",
        base_dn="dc=platform,dc=local",
        bind_dn="cn=admin,dc=platform,dc=local",
        group_ou="ou=groups,dc=platform,dc=local",
        password="secret",
    ).list_tenant_roles("acme")

    assert roles == {"alice": {"admin", "member"}, "bob": {"member"}}

def test_render_sync_sql_supports_catalog_scoped_grants():
    grant = (
        "IN CATALOG lakehouse_public "
        "SELECT ON ALL TABLES IN DATABASE `tenant-public`"
    )
    sql, state_json = render_sync_sql(
        {"alice": [grant]},
        SyncState(
            desired={"alice": ["USAGE ON ALL CATALOGS"]},
            managed={"alice"},
            grant_history={"alice": ["USAGE ON ALL CATALOGS"]},
        ),
        DN_PATTERN,
    )
    assert (
        "REVOKE USAGE ON ALL CATALOGS FROM 'alice'@'%';" in sql
    )
    assert (
        "SET CATALOG lakehouse_public; "
        "GRANT SELECT ON ALL TABLES IN DATABASE `tenant-public` "
        "TO 'alice'@'%';" in sql
    )
    state = parse_state(state_json)
    assert state.desired == {"alice": [grant]}
    assert grant in state.grant_history["alice"]
