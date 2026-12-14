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
    def __init__(self):
        self.patches = []

    def patch_annotations(self, namespace, annotations):
        self.patches.append((namespace, annotations))


class FakeLdap:
    def __init__(self):
        self.tenants = []

    def ensure_groups(self, tenant):
        self.tenants.append(tenant)


class FakeS3:
    def __init__(self, fail_iam=False):
        self.buckets = []
        self.iam = []
        self.fail_iam = fail_iam

    def ensure_buckets(self, tenant):
        self.buckets.append(tenant)

    def ensure_iam(self, tenant):
        if self.fail_iam:
            raise RuntimeError("boom")
        self.iam.append(tenant)


class FakeIceberg:
    def __init__(self):
        self.tenants = []

    def ensure_tenant_namespaces(self, tenant):
        self.tenants.append(tenant)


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
