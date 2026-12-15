from types import SimpleNamespace
from unittest.mock import patch

from app.ldap_client import LdapClient


class FakeEntry:
    def __init__(self, dn):
        self.entry_dn = dn


class FakeConnection:
    def __init__(self, user_dn="", groups=None):
        self.user_dn = user_dn
        self.groups = groups or {}
        self.entries = []
        self.result = {"result": 0, "description": "success"}
        self.added = []
        self.modified = []
        self.deleted = []
        self.bound = True
        self.extend = SimpleNamespace(
            standard=SimpleNamespace(paged_search=self._paged_search)
        )

    def _paged_search(self, **kwargs):
        for name, members in self.groups.items():
            yield {
                "type": "searchResEntry",
                "attributes": {"cn": name, "member": list(members)},
            }

    def search(self, base, filter, attributes=None, size_limit=None):
        self.entries = [FakeEntry(self.user_dn)] if self.user_dn else []
        return True

    def add(self, dn, object_class, attributes):
        self.added.append((dn, object_class, attributes))
        return True

    def modify(self, dn, changes):
        self.modified.append((dn, changes))
        return True

    def delete(self, dn):
        self.deleted.append(dn)
        return True

    def unbind(self):
        pass


def _client(connection):
    client = LdapClient(
        uri="ldap://openldap:389",
        base_dn="dc=platform,dc=local",
        bind_dn="cn=admin,dc=platform,dc=local",
        user_ou="ou=users,dc=platform,dc=local",
        group_ou="ou=groups,dc=platform,dc=local",
        password="secret",
    )
    return client, lambda: connection


def test_ensure_user_creates_and_hashes_password():
    connection = FakeConnection()
    client, connect = _client(connection)
    with patch.object(client, "_connect", side_effect=connect):
        dn = client.ensure_user(
            uid="ivanov",
            cn="Ivan Ivanov",
            sn="Ivanov",
            email="ivanov@example.com",
            password="secret",
            update_password=True,
        )

    assert dn == "uid=ivanov,ou=users,dc=platform,dc=local"
    assert connection.added
    dn, object_class, attributes = connection.added[0]
    assert dn == "uid=ivanov,ou=users,dc=platform,dc=local"
    assert attributes["userPassword"][0].startswith("{SSHA}")
    assert attributes["mail"] == ["ivanov@example.com"]


def test_ensure_user_updates_existing_password_only_when_requested():
    connection = FakeConnection(user_dn="uid=ivanov,ou=users,dc=platform,dc=local")
    client, connect = _client(connection)
    with patch.object(client, "_connect", side_effect=connect):
        client.ensure_user(
            uid="ivanov",
            cn="Ivan Ivanov",
            sn="Ivanov",
            email="ivanov@example.com",
            password="new",
            update_password=False,
        )

    assert not connection.added
    assert not any(
        "userPassword" in changes for _, changes in connection.modified
    )


def test_memberships_add_remove_and_keep_placeholder():
    user_dn = "uid=ivanov,ou=users,dc=platform,dc=local"
    connection = FakeConnection(
        user_dn=user_dn,
        groups={
            "tenant1-member": [user_dn],
            "tenant1-admin": ["cn=admin,dc=platform,dc=local"],
            "tenant2-consumer": [user_dn],
            "platform-admin": [user_dn],
        },
    )
    client, connect = _client(connection)
    with patch.object(client, "_connect", side_effect=connect):
        added, removed = client.ensure_managed_memberships(
            "ivanov", {"tenant1-admin"}
        )

    assert added == {"tenant1-admin"}
    assert removed == {"tenant1-member", "tenant2-consumer"}
    # platform-admin не трогаем.
    assert not any(
        "platform-admin" in str(dn) or "platform-admin" in str(changes)
        for dn, changes in connection.modified
    )
    # В tenant1-member пользователь был единственным: сначала placeholder.
    assert any(
        "cn=admin,dc=platform,dc=local" in str(changes)
        for _, changes in connection.modified
    )


def test_delete_user_removes_entry():
    user_dn = "uid=ivanov,ou=users,dc=platform,dc=local"
    connection = FakeConnection(user_dn=user_dn)
    client, connect = _client(connection)
    with patch.object(client, "_connect", side_effect=connect):
        client.delete_user("ivanov")

    assert connection.deleted == [user_dn]
