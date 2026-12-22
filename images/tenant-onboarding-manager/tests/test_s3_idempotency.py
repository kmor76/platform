import json
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from botocore.exceptions import ClientError

from app.policy import PolicyRenderer
from app.s3_client import S3Client

POLICY_DIR = (
    Path(__file__).resolve().parents[3] / "deploy" / "core" / "files" / "s3-policies"
)


def _client(mock_boto_client):
    s3 = MagicMock()
    iam = MagicMock()
    mock_boto_client.side_effect = [s3, iam]
    client = S3Client(
        endpoint="http://s3.example:8333",
        region="us-east-1",
        access_key_id="admin",
        secret_access_key="secret",
        account_id="000000000000",
        policy_renderer=PolicyRenderer(str(POLICY_DIR)),
    )
    return client, s3, iam


def _not_found(code="404"):
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": 404}},
        "HeadBucket",
    )


@patch("app.s3_client.boto3.client")
def test_ensure_buckets_creates_missing(mock_boto_client):
    client, s3, _ = _client(mock_boto_client)
    s3.head_bucket.side_effect = _not_found()

    client.ensure_buckets("acme")

    assert s3.create_bucket.call_args_list == [
        call(Bucket="acme-private"),
        call(Bucket="acme-public"),
    ]


@patch("app.s3_client.boto3.client")
def test_ensure_buckets_is_idempotent(mock_boto_client):
    client, s3, _ = _client(mock_boto_client)

    client.ensure_buckets("acme")

    s3.create_bucket.assert_not_called()


@patch("app.s3_client.boto3.client")
def test_ensure_iam_creates_groups_and_policies(mock_boto_client):
    client, _, iam = _client(mock_boto_client)
    iam.get_group.side_effect = ClientError(
        {"Error": {"Code": "NoSuchEntity"}}, "GetGroup"
    )
    iam.list_policies.return_value = {"Policies": []}
    iam.create_policy.side_effect = [
        {"Policy": {"Arn": "arn:aws:iam::000000000000:policy/acme-admin"}},
        {"Policy": {"Arn": "arn:aws:iam::000000000000:policy/acme-member"}},
        {"Policy": {"Arn": "arn:aws:iam::000000000000:policy/acme-consumer"}},
    ]
    iam.list_attached_group_policies.return_value = {"AttachedPolicies": []}

    client.ensure_iam("acme")

    assert iam.create_group.call_args_list == [
        call(GroupName="acme-admin"),
        call(GroupName="acme-member"),
        call(GroupName="acme-consumer"),
    ]
    assert iam.create_policy.call_count == 3
    assert iam.attach_group_policy.call_args_list == [
        call(
            GroupName="acme-admin",
            PolicyArn="arn:aws:iam::000000000000:policy/acme-admin",
        ),
        call(
            GroupName="acme-member",
            PolicyArn="arn:aws:iam::000000000000:policy/acme-member",
        ),
        call(
            GroupName="acme-consumer",
            PolicyArn="arn:aws:iam::000000000000:policy/acme-consumer",
        ),
    ]


@patch("app.s3_client.boto3.client")
def test_ensure_iam_updates_changed_policy(mock_boto_client):
    client, _, iam = _client(mock_boto_client)
    iam.get_group.return_value = {}
    iam.list_policies.return_value = {
        "Policies": [
            {
                "PolicyName": "acme-admin",
                "Arn": "arn:aws:iam::000000000000:policy/acme-admin",
            },
            {
                "PolicyName": "acme-member",
                "Arn": "arn:aws:iam::000000000000:policy/acme-member",
            },
            {
                "PolicyName": "acme-consumer",
                "Arn": "arn:aws:iam::000000000000:policy/acme-consumer",
            },
        ]
    }
    iam.get_policy.return_value = {"Policy": {"DefaultVersionId": "v1"}}
    iam.get_policy_version.return_value = {
        "PolicyVersion": {
            "Document": json.dumps(
                {"Version": "2012-10-17", "Statement": [{"Sid": "old"}]}
            )
        }
    }
    iam.list_attached_group_policies.return_value = {
        "AttachedPolicies": [
            {"PolicyArn": "arn:aws:iam::000000000000:policy/acme-admin"},
            {"PolicyArn": "arn:aws:iam::000000000000:policy/acme-member"},
            {"PolicyArn": "arn:aws:iam::000000000000:policy/acme-consumer"},
        ]
    }

    client.ensure_iam("acme")

    assert iam.create_policy_version.call_count == 3


@patch("app.s3_client.boto3.client")
def test_ensure_iam_skips_matching_policy(mock_boto_client):
    client, _, iam = _client(mock_boto_client)
    renderer = PolicyRenderer(str(POLICY_DIR))
    iam.get_group.return_value = {}
    iam.list_policies.return_value = {
        "Policies": [
            {
                "PolicyName": "acme-admin",
                "Arn": "arn:aws:iam::000000000000:policy/acme-admin",
            },
            {
                "PolicyName": "acme-member",
                "Arn": "arn:aws:iam::000000000000:policy/acme-member",
            },
            {
                "PolicyName": "acme-consumer",
                "Arn": "arn:aws:iam::000000000000:policy/acme-consumer",
            },
        ]
    }
    iam.get_policy.return_value = {"Policy": {"DefaultVersionId": "v1"}}
    iam.get_policy_version.side_effect = [
        {
            "PolicyVersion": {
                "Document": json.dumps(
                    renderer.render("tenant-admin.json", "acme")
                )
            }
        },
        {
            "PolicyVersion": {
                "Document": json.dumps(
                    renderer.render("tenant-member.json", "acme")
                )
            }
        },
        {
            "PolicyVersion": {
                "Document": json.dumps(
                    renderer.render("tenant-consumer.json", "acme")
                )
            }
        },
    ]
    iam.list_attached_group_policies.return_value = {
        "AttachedPolicies": [
            {"PolicyArn": "arn:aws:iam::000000000000:policy/acme-admin"},
            {"PolicyArn": "arn:aws:iam::000000000000:policy/acme-member"},
            {"PolicyArn": "arn:aws:iam::000000000000:policy/acme-consumer"},
        ]
    }

    client.ensure_iam("acme")

    iam.create_policy_version.assert_not_called()


@patch("app.s3_client.boto3.client")
def test_ensure_technical_user_creates_user_group_and_key(mock_boto_client):
    client, _, iam = _client(mock_boto_client)
    iam.get_user.side_effect = _not_found("NoSuchEntity")
    iam.get_group.return_value = {}
    iam.list_groups_for_user.return_value = {"Groups": []}
    iam.list_access_keys.return_value = {"AccessKeyMetadata": []}
    iam.create_access_key.return_value = {
        "AccessKey": {"AccessKeyId": "AK_NEW", "SecretAccessKey": "SK_NEW"}
    }

    key, secret = client.ensure_technical_user("acme")

    assert (key, secret) == ("AK_NEW", "SK_NEW")
    iam.create_user.assert_called_once_with(UserName="acme-starrocks")
    iam.add_user_to_group.assert_called_once_with(
        GroupName="acme-member", UserName="acme-starrocks"
    )
    iam.create_access_key.assert_called_once_with(UserName="acme-starrocks")


@patch("app.s3_client.boto3.client")
def test_ensure_technical_user_reuses_active_key(mock_boto_client):
    client, _, iam = _client(mock_boto_client)
    iam.get_user.return_value = {}
    iam.get_group.return_value = {}
    iam.list_groups_for_user.return_value = {
        "Groups": [{"GroupName": "acme-member"}]
    }
    iam.list_access_keys.return_value = {
        "AccessKeyMetadata": [{"AccessKeyId": "AK_OLD", "Status": "Active"}]
    }

    key, secret = client.ensure_technical_user(
        "acme",
        existing_access_key_id="AK_OLD",
        existing_secret_access_key="SK_OLD",
    )

    assert (key, secret) == ("AK_OLD", "SK_OLD")
    iam.create_access_key.assert_not_called()
    iam.add_user_to_group.assert_not_called()
