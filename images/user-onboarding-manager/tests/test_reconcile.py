from dataclasses import replace

from app.config import Config
from app.k8s_client import FINALIZER
from app.reconcile import Reconciler


class FakeK8s:
    def __init__(self):
        self.namespaces = {
            "tenant1": {
                "metadata": {
                    "labels": {"tenant.platform/tenant": "true"},
                    "annotations": {"tenant.platform/onboarding-status": "ready"},
                }
            }
        }
        self.secrets = {}
        self.statuses = []
        self.added_finalizers = []
        self.removed_finalizers = []
        self.deleted_secrets = []

    def get_namespace(self, name):
        return self.namespaces.get(name)

    def get_secret(self, name):
        value = self.secrets.get(name)
        return dict(value) if value is not None else None

    def upsert_secret(self, name, data, labels, owner=None):
        self.secrets[name] = dict(data)

    def delete_secret(self, name):
        self.deleted_secrets.append(name)
        self.secrets.pop(name, None)

    def patch_status(self, name, status):
        self.statuses.append((name, status))

    def add_finalizer(self, name, finalizer):
        self.added_finalizers.append((name, finalizer))

    def remove_finalizer(self, name, finalizer):
        self.removed_finalizers.append((name, finalizer))


class FakeLdap:
    def __init__(self, user_exists=False):
        self.exists = user_exists
        self.users = []
        self.memberships = []
        self.disabled = []
        self.deleted = []

    def user_exists(self, uid):
        return self.exists

    def ensure_user(self, uid, cn, sn, email, password, update_password):
        self.users.append(
            {
                "uid": uid,
                "cn": cn,
                "password": password,
                "update_password": update_password,
            }
        )
        return f"uid={uid},ou=users,dc=platform,dc=local"

    def ensure_managed_memberships(self, uid, desired):
        self.memberships.append((uid, set(desired)))
        return set(desired), set()

    def disable_user(self, uid):
        self.disabled.append(uid)

    def delete_user(self, uid):
        self.deleted.append(uid)


class FakeS3:
    def __init__(self):
        self.users = []
        self.groups = []
        self.keys = []
        self.fixed_keys = []
        self.deactivated = []
        self.deleted = []

    def ensure_user(self, uid):
        self.users.append(uid)

    def ensure_managed_groups(self, uid, desired):
        self.groups.append((uid, set(desired)))
        return set(desired), set()

    def ensure_access_key(self, uid, existing_access_key_id="", existing_secret_access_key=""):
        self.keys.append((uid, existing_access_key_id, existing_secret_access_key))
        if existing_access_key_id and existing_secret_access_key:
            return existing_access_key_id, existing_secret_access_key, False
        return "AKIA-NEW", "SECRET-NEW", True

    def ensure_fixed_access_key(
        self,
        uid,
        access_key_id,
        secret_access_key,
        existing_access_key_id="",
        existing_secret_access_key="",
    ):
        self.fixed_keys.append(
            (
                uid,
                access_key_id,
                secret_access_key,
                existing_access_key_id,
                existing_secret_access_key,
            )
        )
        if (
            existing_access_key_id == access_key_id
            and existing_secret_access_key == secret_access_key
        ):
            return access_key_id, secret_access_key, False
        return access_key_id, secret_access_key, True

    def deactivate_all_keys(self, uid):
        self.deactivated.append(uid)

    def delete_user(self, uid):
        self.deleted.append(uid)


def _config():
    return Config(
        namespace="core-users",
        platform_core="",
        ldap_uri="ldap://openldap:389",
        ldap_base_dn="dc=platform,dc=local",
        ldap_bind_dn="cn=admin,dc=platform,dc=local",
        ldap_user_ou="ou=users,dc=platform,dc=local",
        ldap_group_ou="ou=groups,dc=platform,dc=local",
        ldap_admin_password="secret",
        ldap_timeout=10,
        s3_endpoint="http://s3:8333",
        s3_region="us-east-1",
        s3_access_key_id="admin",
        s3_secret_access_key="secret",
        s3_account_id="000000000000",
        secret_prefix="platform-user-",
        dry_run=False,
        log_level="INFO",
        resync_seconds=300,
        run_once=True,
    )


def _body(**overrides):
    body = {
        "apiVersion": "platform.openlh.dev/v1alpha1",
        "kind": "PlatformUser",
        "metadata": {
            "name": "ivanov",
            "namespace": "core-users",
            "uid": "k8s-uid",
            "generation": 2,
            "finalizers": [],
        },
        "spec": {
            "uid": "ivanov",
            "displayName": "Ivan Ivanov",
            "email": "ivanov@example.com",
            "memberships": [{"tenant": "tenant1", "role": "member"}],
        },
    }
    body["spec"].update(overrides.pop("spec", {}))
    body["metadata"].update(overrides.pop("metadata", {}))
    body.update(overrides)
    return body


def _reconciler(k8s, ldap, s3):
    return Reconciler(_config(), k8s=k8s, ldap=ldap, s3=s3)


def _reconciler_with_config(config, k8s, ldap, s3):
    return Reconciler(config, k8s=k8s, ldap=ldap, s3=s3)


def test_new_user_creates_ldap_s3_and_secret():
    k8s = FakeK8s()
    ldap = FakeLdap(user_exists=False)
    s3 = FakeS3()

    _reconciler(k8s, ldap, s3).process(_body())

    assert k8s.added_finalizers == [("ivanov", FINALIZER)]
    assert ldap.users[0]["uid"] == "ivanov"
    assert ldap.users[0]["update_password"] is True
    assert ldap.memberships == [("ivanov", {"tenant1-member"})]
    assert s3.users == ["ivanov"]
    assert s3.groups == [("ivanov", {"tenant1-member"})]
    assert s3.keys == [("ivanov", "", "")]

    secret = k8s.secrets["platform-user-ivanov"]
    assert secret["LDAP_USERNAME"] == "ivanov"
    assert secret["LDAP_PASSWORD"]
    assert secret["S3_ACCESS_KEY_ID"] == "AKIA-NEW"
    assert secret["S3_SECRET_ACCESS_KEY"] == "SECRET-NEW"
    assert secret["S3_TENANTS"] == "tenant1"

    name, status = k8s.statuses[-1]
    assert name == "ivanov"
    assert status["conditions"][0]["status"] == "True"
    assert status["secretName"] == "platform-user-ivanov"


def test_inline_password_is_used_for_new_user():
    k8s = FakeK8s()
    ldap = FakeLdap(user_exists=False)
    s3 = FakeS3()
    body = _body(spec={"credentials": {"password": "fixed-secret"}})

    _reconciler(k8s, ldap, s3).process(body)

    assert ldap.users[0]["password"] == "fixed-secret"
    assert ldap.users[0]["update_password"] is True
    assert k8s.secrets["platform-user-ivanov"]["LDAP_PASSWORD"] == "fixed-secret"


def test_s3_reuse_ldap_credentials_with_fixed_password():
    k8s = FakeK8s()
    ldap = FakeLdap(user_exists=False)
    s3 = FakeS3()
    body = _body(
        spec={
            "credentials": {
                "password": "fixed-secret",
                "s3ReuseLdapCredentials": True,
            }
        }
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert s3.keys == []
    assert s3.fixed_keys == [
        ("ivanov", "ivanov", "fixed-secret", "", "")
    ]
    secret = k8s.secrets["platform-user-ivanov"]
    assert secret["S3_ACCESS_KEY_ID"] == "ivanov"
    assert secret["S3_SECRET_ACCESS_KEY"] == "fixed-secret"


def test_s3_reuse_ldap_credentials_with_generated_password():
    k8s = FakeK8s()
    ldap = FakeLdap(user_exists=False)
    s3 = FakeS3()
    body = _body(spec={"credentials": {"s3ReuseLdapCredentials": True}})

    _reconciler(k8s, ldap, s3).process(body)

    secret = k8s.secrets["platform-user-ivanov"]
    assert s3.fixed_keys == [
        ("ivanov", "ivanov", secret["LDAP_PASSWORD"], "", "")
    ]
    assert secret["S3_ACCESS_KEY_ID"] == "ivanov"
    assert secret["S3_SECRET_ACCESS_KEY"] == secret["LDAP_PASSWORD"]


def test_s3_reuse_ldap_credentials_with_external_secret():
    k8s = FakeK8s()
    k8s.secrets["ivanov-creds"] = {"LDAP_PASSWORD": "user-chosen"}
    ldap = FakeLdap(user_exists=False)
    s3 = FakeS3()
    body = _body(
        spec={
            "credentials": {
                "mode": "external",
                "secretRef": {"name": "ivanov-creds"},
                "s3ReuseLdapCredentials": True,
            }
        }
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert s3.fixed_keys == [
        ("ivanov", "ivanov", "user-chosen", "", "")
    ]
    assert k8s.secrets["platform-user-ivanov"]["S3_ACCESS_KEY_ID"] == "ivanov"
    assert (
        k8s.secrets["platform-user-ivanov"]["S3_SECRET_ACCESS_KEY"]
        == "user-chosen"
    )


def test_s3_reuse_ldap_credentials_recreates_key_when_password_changes():
    k8s = FakeK8s()
    k8s.secrets["platform-user-ivanov"] = {
        "LDAP_PASSWORD": "old-password",
        "S3_ACCESS_KEY_ID": "ivanov",
        "S3_SECRET_ACCESS_KEY": "old-password",
    }
    ldap = FakeLdap(user_exists=True)
    s3 = FakeS3()
    body = _body(
        spec={
            "credentials": {
                "password": "new-password",
                "s3ReuseLdapCredentials": True,
            }
        }
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert s3.fixed_keys == [
        ("ivanov", "ivanov", "new-password", "ivanov", "old-password")
    ]
    secret = k8s.secrets["platform-user-ivanov"]
    assert secret["S3_ACCESS_KEY_ID"] == "ivanov"
    assert secret["S3_SECRET_ACCESS_KEY"] == "new-password"


def test_s3_reuse_ldap_credentials_rejects_short_external_password():
    k8s = FakeK8s()
    k8s.secrets["ivanov-creds"] = {"LDAP_PASSWORD": "short"}
    ldap = FakeLdap(user_exists=False)
    s3 = FakeS3()
    body = _body(
        spec={
            "credentials": {
                "mode": "external",
                "secretRef": {"name": "ivanov-creds"},
                "s3ReuseLdapCredentials": True,
            }
        }
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert not ldap.users
    assert not s3.fixed_keys
    _, status = k8s.statuses[-1]
    assert status["conditions"][0]["status"] == "False"
    assert "8-128" in status["conditions"][0]["message"]


def test_switching_from_reuse_to_generated_creates_new_key():
    k8s = FakeK8s()
    k8s.secrets["platform-user-ivanov"] = {
        "LDAP_PASSWORD": "old-password",
        "S3_ACCESS_KEY_ID": "ivanov",
        "S3_SECRET_ACCESS_KEY": "old-password",
    }
    ldap = FakeLdap(user_exists=True)
    s3 = FakeS3()

    _reconciler(k8s, ldap, s3).process(_body())

    assert s3.fixed_keys == []
    assert s3.keys == [("ivanov", "", "")]
    assert k8s.secrets["platform-user-ivanov"]["S3_ACCESS_KEY_ID"] == "AKIA-NEW"


def test_inline_password_change_rotates_ldap_password():
    k8s = FakeK8s()
    k8s.secrets["platform-user-ivanov"] = {
        "LDAP_PASSWORD": "old-password",
        "S3_ACCESS_KEY_ID": "AKIA-OLD",
        "S3_SECRET_ACCESS_KEY": "SECRET-OLD",
    }
    ldap = FakeLdap(user_exists=True)
    s3 = FakeS3()
    body = _body(spec={"credentials": {"password": "new-password"}})

    _reconciler(k8s, ldap, s3).process(body)

    assert ldap.users[0]["password"] == "new-password"
    assert ldap.users[0]["update_password"] is True
    assert s3.keys == [("ivanov", "AKIA-OLD", "SECRET-OLD")]
    assert k8s.secrets["platform-user-ivanov"]["LDAP_PASSWORD"] == "new-password"


def test_existing_secret_reuses_password_and_key():
    k8s = FakeK8s()
    k8s.secrets["platform-user-ivanov"] = {
        "LDAP_PASSWORD": "old-password",
        "S3_ACCESS_KEY_ID": "AKIA-OLD",
        "S3_SECRET_ACCESS_KEY": "SECRET-OLD",
    }
    ldap = FakeLdap(user_exists=True)
    s3 = FakeS3()

    _reconciler(k8s, ldap, s3).process(_body())

    assert ldap.users[0]["password"] == "old-password"
    assert ldap.users[0]["update_password"] is False
    assert s3.keys == [("ivanov", "AKIA-OLD", "SECRET-OLD")]
    assert k8s.secrets["platform-user-ivanov"]["LDAP_PASSWORD"] == "old-password"
    assert k8s.secrets["platform-user-ivanov"]["S3_ACCESS_KEY_ID"] == "AKIA-OLD"


def test_external_secret_missing_fails():
    k8s = FakeK8s()
    ldap = FakeLdap()
    s3 = FakeS3()
    body = _body(
        spec={
            "credentials": {
                "mode": "external",
                "secretRef": {"name": "ivanov-creds"},
            }
        }
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert not ldap.users
    name, status = k8s.statuses[-1]
    assert status["conditions"][0]["status"] == "False"
    assert "not found" in status["conditions"][0]["message"]


def test_external_secret_is_input_and_output_is_separate():
    k8s = FakeK8s()
    k8s.secrets["ivanov-creds"] = {"LDAP_PASSWORD": "user-chosen"}
    ldap = FakeLdap(user_exists=False)
    s3 = FakeS3()
    body = _body(
        spec={
            "credentials": {
                "mode": "external",
                "secretRef": {"name": "ivanov-creds"},
            }
        }
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert ldap.users[0]["password"] == "user-chosen"
    assert k8s.secrets["ivanov-creds"] == {"LDAP_PASSWORD": "user-chosen"}
    assert k8s.secrets["platform-user-ivanov"]["LDAP_PASSWORD"] == "user-chosen"
    assert k8s.secrets["platform-user-ivanov"]["S3_ACCESS_KEY_ID"] == "AKIA-NEW"


def test_status_only_change_is_skipped_unless_forced():
    k8s = FakeK8s()
    ldap = FakeLdap(user_exists=True)
    s3 = FakeS3()
    body = _body()
    body["status"] = {
        "observedGeneration": 2,
        "conditions": [{"type": "Ready", "status": "True"}],
    }

    reconciler = _reconciler(k8s, ldap, s3)
    reconciler.process(body)
    assert not ldap.users

    reconciler.process(body, force=True)
    assert ldap.users


def test_user_for_another_core_is_skipped():
    k8s = FakeK8s()
    ldap = FakeLdap()
    s3 = FakeS3()
    config = replace(_config(), platform_core="core")

    _reconciler_with_config(config, k8s, ldap, s3).process(
        _body(spec={"platformCore": "core2"})
    )

    assert not ldap.users
    assert not k8s.statuses


def test_tenant_not_ready_fails():
    k8s = FakeK8s()
    k8s.namespaces["tenant1"]["metadata"]["annotations"][
        "tenant.platform/onboarding-status"
    ] = "failed"
    ldap = FakeLdap()
    s3 = FakeS3()

    _reconciler(k8s, ldap, s3).process(_body())

    assert not ldap.users
    name, status = k8s.statuses[-1]
    assert status["conditions"][0]["status"] == "False"
    assert "expected 'ready'" in status["conditions"][0]["message"]


def test_finalize_delete_removes_everything():
    k8s = FakeK8s()
    k8s.secrets["platform-user-ivanov"] = {"LDAP_PASSWORD": "x"}
    ldap = FakeLdap(user_exists=True)
    s3 = FakeS3()
    body = _body(
        metadata={"deletionTimestamp": "2026-01-01T00:00:00Z", "finalizers": [FINALIZER]},
        spec={"deletionPolicy": "Delete"},
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert ldap.deleted == ["ivanov"]
    assert s3.deleted == ["ivanov"]
    assert k8s.deleted_secrets == ["platform-user-ivanov"]
    assert k8s.removed_finalizers == [("ivanov", FINALIZER)]


def test_finalize_disable_keeps_user_but_revokes_access():
    k8s = FakeK8s()
    ldap = FakeLdap(user_exists=True)
    s3 = FakeS3()
    body = _body(
        metadata={"deletionTimestamp": "2026-01-01T00:00:00Z", "finalizers": [FINALIZER]},
    )

    _reconciler(k8s, ldap, s3).process(body)

    assert ldap.disabled == ["ivanov"]
    assert s3.deactivated == ["ivanov"]
    assert not ldap.deleted
    assert not s3.deleted
    assert k8s.removed_finalizers == [("ivanov", FINALIZER)]
