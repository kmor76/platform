from unittest.mock import MagicMock, call, patch

from botocore.exceptions import ClientError

from app.s3_client import S3Client


def _client():
    iam = MagicMock()
    with patch("app.s3_client.boto3.client", return_value=iam):
        client = S3Client(
            endpoint="http://s3.example:8333",
            region="us-east-1",
            access_key_id="admin",
            secret_access_key="secret",
            account_id="000000000000",
        )
    return client, iam


def _not_found(code="NoSuchEntity"):
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": 404}},
        "GetUser",
    )


def test_ensure_user_creates_missing():
    client, iam = _client()
    iam.get_user.side_effect = _not_found()

    client.ensure_user("ivanov")

    iam.create_user.assert_called_once_with(UserName="ivanov")


def test_ensure_user_is_idempotent():
    client, iam = _client()

    client.ensure_user("ivanov")

    iam.create_user.assert_not_called()


def test_ensure_managed_groups_adds_and_removes():
    client, iam = _client()
    iam.list_groups_for_user.return_value = {
        "Groups": [
            {"GroupName": "tenant1-member"},
            {"GroupName": "tenant2-consumer"},
            {"GroupName": "platform-admin"},
        ]
    }

    added, removed = client.ensure_managed_groups(
        "ivanov", {"tenant1-admin", "tenant3-member"}
    )

    assert added == {"tenant1-admin", "tenant3-member"}
    assert removed == {"tenant1-member", "tenant2-consumer"}
    iam.add_user_to_group.assert_has_calls(
        [
            call(GroupName="tenant1-admin", UserName="ivanov"),
            call(GroupName="tenant3-member", UserName="ivanov"),
        ]
    )
    iam.remove_user_from_group.assert_has_calls(
        [
            call(GroupName="tenant1-member", UserName="ivanov"),
            call(GroupName="tenant2-consumer", UserName="ivanov"),
        ]
    )


def test_ensure_access_key_reuses_active_key_with_secret():
    client, iam = _client()
    iam.list_access_keys.return_value = {
        "AccessKeyMetadata": [{"AccessKeyId": "AKIA-OLD", "Status": "Active"}]
    }

    result = client.ensure_access_key("ivanov", "AKIA-OLD", "SECRET-OLD")

    assert result == ("AKIA-OLD", "SECRET-OLD", False)
    iam.create_access_key.assert_not_called()


def test_ensure_access_key_rotates_when_secret_is_lost():
    client, iam = _client()
    iam.list_access_keys.return_value = {
        "AccessKeyMetadata": [{"AccessKeyId": "AKIA-OLD", "Status": "Active"}]
    }
    iam.create_access_key.return_value = {
        "AccessKey": {
            "AccessKeyId": "AKIA-NEW",
            "SecretAccessKey": "SECRET-NEW",
        }
    }

    result = client.ensure_access_key("ivanov", "AKIA-OLD", "")

    assert result == ("AKIA-NEW", "SECRET-NEW", True)
    iam.update_access_key.assert_any_call(
        UserName="ivanov", AccessKeyId="AKIA-OLD", Status="Inactive"
    )


def test_delete_user_removes_groups_keys_and_user():
    client, iam = _client()
    iam.list_groups_for_user.return_value = {
        "Groups": [{"GroupName": "tenant1-member"}]
    }
    iam.list_access_keys.return_value = {
        "AccessKeyMetadata": [{"AccessKeyId": "AKIA-OLD"}]
    }

    client.delete_user("ivanov")

    iam.remove_user_from_group.assert_called_once_with(
        GroupName="tenant1-member", UserName="ivanov"
    )
    iam.delete_access_key.assert_called_once_with(
        UserName="ivanov", AccessKeyId="AKIA-OLD"
    )
    iam.delete_user.assert_called_once_with(UserName="ivanov")
