import json
from pathlib import Path
from types import SimpleNamespace

from app import status
from app.config import Config
from app.onboarding import Onboarder
from app.policy import PolicyRenderer

POLICY_DIR = (
    Path(__file__).resolve().parents[3] / "deploy" / "core" / "files" / "s3-policies"
)


class FakeK8s:
    def __init__(self, secrets=None, configmaps=None):
        self.patches = []
        self.secrets = secrets or {}
        self.configmaps = configmaps or {}
        self.configmap_writes = []
        self.secret_writes = []

    def patch_annotations(self, namespace, annotations):
        self.patches.append((namespace, annotations))

    def get_secret(self, namespace, name, key):
        try:
            return self.secrets[(namespace, name)][key]
        except KeyError as exc:
            raise RuntimeError(f"secret {namespace}/{name} has no key {key}") from exc

    def get_secret_data(self, namespace, name):
        data = self.secrets.get((namespace, name))
        return dict(data) if data is not None else None

    def upsert_secret(self, namespace, name, data, labels=None):
        self.secrets[(namespace, name)] = dict(data)
        self.secret_writes.append((namespace, name, dict(data), labels or {}))

    def get_configmap_data(self, namespace, name):
        data = self.configmaps.get((namespace, name))
        return dict(data) if data is not None else None

    def upsert_configmap(self, namespace, name, data, labels=None):
        self.configmaps[(namespace, name)] = dict(data)
        self.configmap_writes.append((namespace, name, dict(data), labels or {}))


class FakeLdap:
    def __init__(self, roles_by_uid=None):
        self.tenants = []
        self.roles_by_uid = roles_by_uid or {}

    def ensure_groups(self, tenant):
        self.tenants.append(tenant)

    def list_tenant_roles(self, tenant):
        return {uid: set(roles) for uid, roles in self.roles_by_uid.items()}


class FakeS3:
    def __init__(self, fail_iam=False, fail_technical=False):
        self.buckets = []
        self.iam = []
        self.technical_calls = []
        self.fail_iam = fail_iam
        self.fail_technical = fail_technical

    def ensure_buckets(self, tenant):
        self.buckets.append(tenant)

    def ensure_iam(self, tenant):
        if self.fail_iam:
            raise RuntimeError("boom")
        self.iam.append(tenant)

    def ensure_technical_user(
        self,
        tenant,
        existing_access_key_id="",
        existing_secret_access_key="",
    ):
        if self.fail_technical:
            raise RuntimeError("iam technical boom")
        self.technical_calls.append(
            {
                "tenant": tenant,
                "existing_access_key_id": existing_access_key_id,
                "existing_secret_access_key": existing_secret_access_key,
            }
        )
        if existing_access_key_id and existing_secret_access_key:
            return existing_access_key_id, existing_secret_access_key
        return "AK_TECH", "SK_TECH"


class FakeIceberg:
    def __init__(self):
        self.tenants = []

    def ensure_tenant_namespaces(self, tenant):
        self.tenants.append(tenant)


class FakeKeycloak:
    def __init__(self, fail=False):
        self.calls = []
        self.service_calls = []
        self.fail = fail

    def ensure_client(
        self, client_id, redirect_uris, secret, web_origins=None
    ):
        if self.fail:
            raise RuntimeError("keycloak is down")
        self.calls.append(
            {
                "client_id": client_id,
                "redirect_uris": list(redirect_uris),
                "secret": secret,
                "web_origins": web_origins,
            }
        )

    def ensure_service_client(self, client_id, secret, audience, groups):
        if self.fail:
            raise RuntimeError("keycloak is down")
        self.service_calls.append(
            {
                "client_id": client_id,
                "secret": secret,
                "audience": audience,
                "groups": list(groups),
            }
        )


def _config():
    return Config(
        label_selector="tenant.platform/tenant=true",
        additional_label_selector="",
        ldap_uri="ldap://openldap:389",
        ldap_base_dn="dc=platform,dc=local",
        ldap_bind_dn="cn=admin,dc=platform,dc=local",
        ldap_group_ou="ou=groups,dc=platform,dc=local",
        ldap_admin_password="secret",
        ldap_timeout=10,
        s3_endpoint="http://s3:8333",
        s3_region="us-east-1",
        s3_access_key_id="admin",
        s3_secret_access_key="secret",
        s3_account_id="000000000000",
        iceberg_rest_uri="http://iceberg:8181",
        policy_template_dir=str(POLICY_DIR),
        dry_run=False,
        force_reconcile=False,
        http_timeout=30,
        log_level="INFO",
        manager_namespace="core",
    )


def _namespace(name="acme", annotations=None):
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            annotations=annotations or {},
            deletion_timestamp=None,
        )
    )


def test_successful_onboarding_sets_ready_annotations():
    k8s = FakeK8s()
    ldap = FakeLdap()
    s3 = FakeS3()
    iceberg = FakeIceberg()
    onboarder = Onboarder(
        _config(), k8s=k8s, ldap=ldap, s3=s3, iceberg=iceberg
    )

    result = onboarder.process(_namespace())

    assert result.outcome == "ready"
    assert ldap.tenants == ["acme"]
    assert s3.buckets == ["acme"]
    assert s3.iam == ["acme"]
    assert iceberg.tenants == ["acme"]
    final_annotations = k8s.patches[-1][1]
    assert final_annotations[status.STATUS] == "ready"
    assert final_annotations[status.SPEC_HASH] == PolicyRenderer(
        str(POLICY_DIR)
    ).spec_hash()


def test_ready_namespace_is_skipped():
    k8s = FakeK8s()
    ldap = FakeLdap()
    s3 = FakeS3()
    iceberg = FakeIceberg()
    onboarder = Onboarder(
        _config(), k8s=k8s, ldap=ldap, s3=s3, iceberg=iceberg
    )
    annotations = {
        status.STATUS: "ready",
        status.SPEC_HASH: PolicyRenderer(str(POLICY_DIR)).spec_hash(),
    }

    result = onboarder.process(_namespace(annotations=annotations))

    assert result.outcome == "skipped"
    assert not ldap.tenants
    assert not k8s.patches


def test_failure_marks_step_and_overall_status():
    k8s = FakeK8s()
    ldap = FakeLdap()
    s3 = FakeS3(fail_iam=True)
    iceberg = FakeIceberg()
    onboarder = Onboarder(
        _config(), k8s=k8s, ldap=ldap, s3=s3, iceberg=iceberg
    )

    result = onboarder.process(_namespace())

    assert result.outcome == "failed"
    assert ldap.tenants == ["acme"]
    assert s3.buckets == ["acme"]
    assert not iceberg.tenants
    failed = k8s.patches[-1][1]
    assert failed[status.STATUS] == "failed"
    assert failed[status.STEP_ANNOTATIONS["iam"]] == "failed"
    assert "iam: boom" in failed[status.MESSAGE]


def _oidc_annotations(client_id="acme"):
    return {
        "tenant.platform/oidc-enabled": "true",
        "tenant.platform/oidc-client-id": client_id,
        "tenant.platform/oidc-redirect-uris": (
            "http://acme-jupyter.example:30080/hub/oauth_callback,"
            "http://acme-demo.example:30080/oauth2/callback"
        ),
        "tenant.platform/oidc-secret-name": f"{client_id}-oidc-client",
    }


def test_oidc_client_is_created_from_namespace_annotations():
    k8s = FakeK8s(
        secrets={("acme", "acme-oidc-client"): {"client-secret": "s3cr3t"}}
    )
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(_namespace(annotations=_oidc_annotations()))

    assert result.outcome == "ready"
    assert keycloak.calls == [
        {
            "client_id": "acme",
            "redirect_uris": [
                "http://acme-jupyter.example:30080/hub/oauth_callback",
                "http://acme-demo.example:30080/oauth2/callback",
            ],
            "secret": "s3cr3t",
            "web_origins": None,
        }
    ]
    assert any(
        patch.get("tenant.platform/onboarding-oidc") == "ready"
        for _, patch in k8s.patches
    )


def test_oidc_is_reconciled_even_when_tenant_is_skipped():
    k8s = FakeK8s(
        secrets={("acme", "acme-oidc-client"): {"client-secret": "s3cr3t"}}
    )
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )
    annotations = {
        status.STATUS: "ready",
        status.SPEC_HASH: PolicyRenderer(str(POLICY_DIR)).spec_hash(),
        **_oidc_annotations(),
    }

    result = onboarder.process(_namespace(annotations=annotations))

    assert result.outcome == "skipped"
    assert len(keycloak.calls) == 1
    assert k8s.patches == [("acme", {"tenant.platform/onboarding-oidc": "ready"})]


def test_oidc_failure_marks_step_and_overall_status():
    k8s = FakeK8s(secrets={})
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(_namespace(annotations=_oidc_annotations()))

    assert result.outcome == "failed"
    assert "oidc:" in result.message
    assert keycloak.calls == []
    failed = k8s.patches[-1][1]
    assert failed[status.STATUS] == "failed"
    assert failed[status.STEP_ANNOTATIONS["oidc"]] == "failed"
    assert "oidc:" in failed[status.MESSAGE]


def test_oidc_disabled_does_not_call_keycloak():
    keycloak = FakeKeycloak()
    k8s = FakeK8s()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(_namespace())

    assert result.outcome == "ready"
    assert keycloak.calls == []


def _starrocks_ldap_annotations():
    return {
        "tenant.platform/starrocks-ldap-enabled": "true",
        "tenant.platform/starrocks-ldap-policy-name": "acme-starrocks-ldap-policy",
        "tenant.platform/starrocks-ldap-sync-name": "acme-starrocks-ldap-sync",
    }


def test_starrocks_ldap_sync_configmap_is_generated():
    policy = {
        "roleGrants": {
            "admin": ["ALL ON ALL DATABASES"],
            "member": ["SELECT ON ALL TABLES IN ALL DATABASES"],
            "consumer": [],
        },
        "userDnPattern": "uid=${USER},ou=users,dc=platform,dc=local",
    }
    k8s = FakeK8s(
        configmaps={
            ("acme", "acme-starrocks-ldap-policy"): {
                "policy.json": json.dumps(policy)
            }
        }
    )
    ldap = FakeLdap(roles_by_uid={"alice": {"member"}, "bob": {"admin"}})
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=ldap,
        s3=FakeS3(),
        iceberg=FakeIceberg(),
    )

    result = onboarder.process(
        _namespace(annotations=_starrocks_ldap_annotations())
    )

    assert result.outcome == "ready"
    assert len(k8s.configmap_writes) == 1
    namespace, name, data, labels = k8s.configmap_writes[0]
    assert (namespace, name) == ("acme", "acme-starrocks-ldap-sync")
    assert "CREATE USER IF NOT EXISTS 'alice'@'%'" in data["sync.sql"]
    assert "GRANT ALL ON ALL DATABASES TO 'bob'@'%';" in data["sync.sql"]
    assert labels["tenant.platform/component"] == "starrocks-ldap-sync"

    # Повторный reconcile без изменений не перезаписывает ConfigMap.
    for _ in range(2):
        result = onboarder.process(
            _namespace(annotations=_starrocks_ldap_annotations())
        )
        assert result.outcome == "ready"
    assert len(k8s.configmap_writes) == 1


def test_starrocks_ldap_sync_updates_ready_tenant_and_drops_removed_user():
    policy = {
        "roleGrants": {"member": ["SELECT ON ALL TABLES IN ALL DATABASES"]},
        "userDnPattern": "uid=${USER},ou=users,dc=platform,dc=local",
    }
    sync_cm = {
        "policy.json": json.dumps(policy),
    }
    k8s = FakeK8s(
        configmaps={
            ("acme", "acme-starrocks-ldap-policy"): sync_cm,
            ("acme", "acme-starrocks-ldap-sync"): {
                "sync.sql": "old",
                "state.json": json.dumps(
                    {"version": 1, "users": {"bob": ["SELECT ON ALL TABLES IN ALL DATABASES"]}}
                ),
            },
        }
    )
    ldap = FakeLdap(roles_by_uid={"alice": {"member"}})
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=ldap,
        s3=FakeS3(),
        iceberg=FakeIceberg(),
    )
    annotations = {
        status.STATUS: "ready",
        status.SPEC_HASH: PolicyRenderer(str(POLICY_DIR)).spec_hash(),
        **_starrocks_ldap_annotations(),
    }

    result = onboarder.process(_namespace(annotations=annotations))

    assert result.outcome == "skipped"
    assert len(k8s.configmap_writes) == 1
    sql = k8s.configmap_writes[0][2]["sync.sql"]
    assert "CREATE USER IF NOT EXISTS 'alice'@'%'" in sql
    assert "DROP USER 'bob'@'%';" in sql

def _starrocks_iceberg_annotations(client_id="acme-starrocks"):
    return {
        "tenant.platform/starrocks-iceberg-enabled": "true",
        "tenant.platform/starrocks-iceberg-client-id": client_id,
        "tenant.platform/starrocks-iceberg-secret-name": (
            f"{client_id}-iceberg"
        ),
        "tenant.platform/starrocks-iceberg-groups": "acme-member",
    }


def test_starrocks_iceberg_service_client_is_created():
    k8s = FakeK8s(
        secrets={
            ("acme", "acme-starrocks-iceberg"): {
                "client-secret": "rocket-secret"
            }
        }
    )
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(
        _namespace(annotations=_starrocks_iceberg_annotations())
    )

    assert result.outcome == "ready"
    assert keycloak.service_calls == [
        {
            "client_id": "acme-starrocks",
            "secret": "rocket-secret",
            "audience": "iceberg",
            "groups": ["acme-member"],
        }
    ]
    assert any(
        patch.get("tenant.platform/onboarding-starrocks-iceberg") == "ready"
        for _, patch in k8s.patches
    )


def test_starrocks_iceberg_is_reconciled_even_when_tenant_is_skipped():
    order = []

    class RecordingK8s(FakeK8s):
        def patch_annotations(self, namespace, annotations):
            order.append((namespace, annotations))
            super().patch_annotations(namespace, annotations)

    k8s = RecordingK8s(
        secrets={
            ("acme", "acme-starrocks-iceberg"): {
                "client-secret": "rocket-secret"
            }
        }
    )
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )
    annotations = {
        status.STATUS: "ready",
        status.SPEC_HASH: PolicyRenderer(str(POLICY_DIR)).spec_hash(),
        **_starrocks_iceberg_annotations(),
    }

    result = onboarder.process(_namespace(annotations=annotations))

    assert result.outcome == "skipped"
    assert len(keycloak.service_calls) == 1
    assert order == [
        (
            "acme",
            {"tenant.platform/onboarding-starrocks-iceberg": "ready"},
        )
    ]


def test_starrocks_iceberg_failure_marks_step():
    k8s = FakeK8s(secrets={})
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(
        _namespace(annotations=_starrocks_iceberg_annotations())
    )

    assert result.outcome == "failed"
    assert "starrocks-iceberg:" in result.message
    assert keycloak.service_calls == []
    failed = k8s.patches[-1][1]
    assert failed[status.STATUS] == "failed"
    assert failed[status.STEP_ANNOTATIONS["starrocks-iceberg"]] == "failed"


def test_starrocks_iceberg_disabled_does_not_call_keycloak():
    k8s = FakeK8s()
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(_namespace())

    assert result.outcome == "ready"
    assert keycloak.service_calls == []

def test_starrocks_iceberg_readonly_service_client_is_created():
    annotations = {
        **_starrocks_iceberg_annotations(),
        "tenant.platform/starrocks-iceberg-readonly-enabled": "true",
        "tenant.platform/starrocks-iceberg-readonly-client-id": (
            "acme-starrocks-consumer"
        ),
        "tenant.platform/starrocks-iceberg-readonly-secret-name": (
            "acme-starrocks-iceberg-ro"
        ),
        "tenant.platform/starrocks-iceberg-readonly-groups": "acme-consumer",
    }
    k8s = FakeK8s(
        secrets={
            ("acme", "acme-starrocks-iceberg"): {
                "client-secret": "rocket-secret"
            },
            ("acme", "acme-starrocks-iceberg-ro"): {
                "client-secret": "readonly-secret"
            },
        }
    )
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(_namespace(annotations=annotations))

    assert result.outcome == "ready"
    assert keycloak.service_calls == [
        {
            "client_id": "acme-starrocks",
            "secret": "rocket-secret",
            "audience": "iceberg",
            "groups": ["acme-member"],
        },
        {
            "client_id": "acme-starrocks-consumer",
            "secret": "readonly-secret",
            "audience": "iceberg",
            "groups": ["acme-consumer"],
        },
    ]


def test_starrocks_iceberg_readonly_missing_secret_fails_step():
    annotations = {
        **_starrocks_iceberg_annotations(),
        "tenant.platform/starrocks-iceberg-readonly-enabled": "true",
        "tenant.platform/starrocks-iceberg-readonly-client-id": (
            "acme-starrocks-consumer"
        ),
        "tenant.platform/starrocks-iceberg-readonly-secret-name": (
            "acme-starrocks-iceberg-ro"
        ),
        "tenant.platform/starrocks-iceberg-readonly-groups": "acme-consumer",
    }
    k8s = FakeK8s(
        secrets={
            ("acme", "acme-starrocks-iceberg"): {
                "client-secret": "rocket-secret"
            }
        }
    )
    keycloak = FakeKeycloak()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=FakeS3(),
        iceberg=FakeIceberg(),
        keycloak=keycloak,
    )

    result = onboarder.process(_namespace(annotations=annotations))

    assert result.outcome == "failed"
    assert "starrocks-iceberg:" in result.message
    assert len(keycloak.service_calls) == 1
    failed = k8s.patches[-1][1]
    assert failed[status.STEP_ANNOTATIONS["starrocks-iceberg"]] == "failed"

def _starrocks_s3_annotations():
    return {
        "tenant.platform/starrocks-s3-enabled": "true",
        "tenant.platform/starrocks-s3-secret-name": "acme-starrocks-s3",
        "tenant.platform/starrocks-s3-endpoint": "http://s3:8333",
        "tenant.platform/starrocks-s3-region": "us-east-1",
        "tenant.platform/starrocks-s3-bucket": "acme-private",
        "tenant.platform/starrocks-s3-path": "starrocks",
    }


def test_starrocks_s3_secret_is_created_from_namespace_annotations():
    k8s = FakeK8s()
    s3 = FakeS3()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=s3,
        iceberg=FakeIceberg(),
    )

    result = onboarder.process(
        _namespace(annotations=_starrocks_s3_annotations())
    )

    assert result.outcome == "ready"
    assert s3.technical_calls == [
        {
            "tenant": "acme",
            "existing_access_key_id": "",
            "existing_secret_access_key": "",
        }
    ]
    assert k8s.secret_writes == [
        (
            "acme",
            "acme-starrocks-s3",
            {
                "endpoint": "http://s3:8333",
                "region": "us-east-1",
                "bucket": "acme-private",
                "path": "starrocks",
                "access-key": "AK_TECH",
                "secret-key": "SK_TECH",
            },
            {
                "app.kubernetes.io/managed-by": "tenant-onboarding-manager",
                "app.kubernetes.io/part-of": "tenant-umbrella",
                "tenant.platform/instance": "acme",
                "tenant.platform/component": "starrocks-s3",
            },
        )
    ]
    assert any(
        patch.get("tenant.platform/onboarding-starrocks-s3") == "ready"
        for _, patch in k8s.patches
    )


def test_starrocks_s3_reuses_existing_secret_without_rewrite():
    existing = {
        "endpoint": "http://s3:8333",
        "region": "us-east-1",
        "bucket": "acme-private",
        "path": "starrocks",
        "access-key": "AK_OLD",
        "secret-key": "SK_OLD",
    }
    k8s = FakeK8s(secrets={("acme", "acme-starrocks-s3"): existing})
    s3 = FakeS3()
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=s3,
        iceberg=FakeIceberg(),
    )

    result = onboarder.process(
        _namespace(annotations=_starrocks_s3_annotations())
    )

    assert result.outcome == "ready"
    assert s3.technical_calls[0]["existing_access_key_id"] == "AK_OLD"
    assert s3.technical_calls[0]["existing_secret_access_key"] == "SK_OLD"
    assert k8s.secret_writes == []


def test_starrocks_s3_failure_marks_step():
    k8s = FakeK8s()
    s3 = FakeS3(fail_technical=True)
    onboarder = Onboarder(
        _config(),
        k8s=k8s,
        ldap=FakeLdap(),
        s3=s3,
        iceberg=FakeIceberg(),
    )

    result = onboarder.process(
        _namespace(annotations=_starrocks_s3_annotations())
    )

    assert result.outcome == "failed"
    assert "starrocks-s3:" in result.message
    failed = k8s.patches[-1][1]
    assert failed[status.STATUS] == "failed"
    assert failed[status.STEP_ANNOTATIONS["starrocks-s3"]] == "failed"
