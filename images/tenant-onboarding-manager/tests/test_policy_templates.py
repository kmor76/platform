import json
from pathlib import Path

from app.policy import PolicyRenderer

POLICY_DIR = (
    Path(__file__).resolve().parents[3] / "deploy" / "core" / "files" / "s3-policies"
)


def test_member_policy_renders():
    renderer = PolicyRenderer(str(POLICY_DIR))
    document = renderer.render("tenant-member.json", "acme")
    rendered = json.dumps(document)

    assert "${tenant}" not in rendered
    assert "arn:aws:s3:::acme-private" in rendered
    assert "arn:aws:s3:::acme-private/*" in rendered
    assert "arn:aws:s3:::acme-public" in rendered
    assert "arn:aws:s3:::acme-public/*" in rendered
    assert "s3:PutObject" in rendered
    assert "s3:DeleteObject" in rendered


def test_admin_policy_renders_read_write():
    renderer = PolicyRenderer(str(POLICY_DIR))
    document = renderer.render("tenant-admin.json", "acme")
    rendered = json.dumps(document)

    assert "${tenant}" not in rendered
    assert "arn:aws:s3:::acme-private/*" in rendered
    assert "arn:aws:s3:::acme-public/*" in rendered
    assert "s3:PutObject" in rendered
    assert "s3:DeleteObject" in rendered


def test_consumer_policy_renders_read_only():
    renderer = PolicyRenderer(str(POLICY_DIR))
    document = renderer.render("tenant-consumer.json", "acme")
    rendered = json.dumps(document)

    assert "arn:aws:s3:::acme-public" in rendered
    assert "arn:aws:s3:::acme-private" not in rendered
    assert "s3:GetObject" in rendered
    assert "s3:PutObject" not in rendered
    assert "s3:DeleteObject" not in rendered


def test_spec_hash_is_stable_and_tenant_independent():
    renderer = PolicyRenderer(str(POLICY_DIR))
    first = renderer.spec_hash()
    second = renderer.spec_hash()
    assert first == second
    assert len(first) == 64
