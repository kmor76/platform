import io
from unittest.mock import MagicMock, call, patch
from urllib.error import HTTPError
from urllib.parse import parse_qs

import pytest
from botocore.exceptions import ClientError

from app.s3_client import S3Client, S3IamError


def _client(dry_run=False):
    iam = MagicMock()
    with patch("app.s3_client.boto3.client", return_value=iam):
        client = S3Client(
            endpoint="http://s3.example:8333",
            region="us-east-1",
            access_key_id="admin",
            secret_access_key="secret",
            account_id="000000000000",
            dry_run=dry_run,
        )
    return client, iam


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _create_key_response(access_key_id, secret_access_key):
    return _Response(
        (
            "<CreateAccessKeyResponse>"
            "<CreateAccessKeyResult><AccessKey>"
            f"<AccessKeyId>{access_key_id}</AccessKeyId>"
            f"<SecretAccessKey>{secret_access_key}</SecretAccessKey>"
            "</AccessKey></CreateAccessKeyResult>"
            "</CreateAccessKeyResponse>"
        ).encode()
    )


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


def test_ensure_fixed_access_key_creates_with_supplied_values():
    client, iam = _client()
    iam.list_access_keys.return_value = {"AccessKeyMetadata": []}

    with patch(
        "app.s3_client.urllib.request.urlopen",
        return_value=_create_key_response("ivanov", "fixed-secret"),
    ) as urlopen:
        result = client.ensure_fixed_access_key(
            "ivanov", "ivanov", "fixed-secret"
        )

    assert result == ("ivanov", "fixed-secret", True)
    request = urlopen.call_args[0][0]
    form = parse_qs(request.data.decode())
    assert form["Action"] == ["CreateAccessKey"]
    assert form["UserName"] == ["ivanov"]
    assert form["AccessKeyId"] == ["ivanov"]
    assert form["SecretAccessKey"] == ["fixed-secret"]
    headers = {key.lower(): value for key, value in request.headers.items()}
    assert headers["authorization"].startswith("AWS4-HMAC-SHA256")


def test_ensure_fixed_access_key_reuses_matching_active_key():
    client, iam = _client()
    iam.list_access_keys.return_value = {
        "AccessKeyMetadata": [
            {"AccessKeyId": "ivanov", "Status": "Active"}
        ]
    }

    with patch("app.s3_client.urllib.request.urlopen") as urlopen:
        result = client.ensure_fixed_access_key(
            "ivanov",
            "ivanov",
            "fixed-secret",
            existing_access_key_id="ivanov",
            existing_secret_access_key="fixed-secret",
        )

    assert result == ("ivanov", "fixed-secret", False)
    urlopen.assert_not_called()
    iam.delete_access_key.assert_not_called()


def test_ensure_fixed_access_key_recreates_when_secret_changes():
    client, iam = _client()
    iam.list_access_keys.return_value = {
        "AccessKeyMetadata": [
            {"AccessKeyId": "ivanov", "Status": "Active"},
            {"AccessKeyId": "AKIA-OLD", "Status": "Active"},
        ]
    }

    with patch(
        "app.s3_client.urllib.request.urlopen",
        return_value=_create_key_response("ivanov", "new-password"),
    ):
        result = client.ensure_fixed_access_key(
            "ivanov",
            "ivanov",
            "new-password",
            existing_access_key_id="ivanov",
            existing_secret_access_key="old-password",
        )

    assert result == ("ivanov", "new-password", True)
    iam.delete_access_key.assert_called_once_with(
        UserName="ivanov", AccessKeyId="ivanov"
    )
    iam.update_access_key.assert_called_once_with(
        UserName="ivanov", AccessKeyId="AKIA-OLD", Status="Inactive"
    )


def test_ensure_fixed_access_key_reports_occupied_access_key():
    client, iam = _client()
    iam.list_access_keys.return_value = {"AccessKeyMetadata": []}
    payload = (
        b"<ErrorResponse><Error><Code>EntityAlreadyExists</Code>"
        b"<Message>AccessKeyId is already in use</Message></Error>"
        b"</ErrorResponse>"
    )
    error = HTTPError(
        "http://s3.example:8333/",
        409,
        "Conflict",
        {},
        io.BytesIO(payload),
    )

    with patch("app.s3_client.urllib.request.urlopen", side_effect=error):
        with pytest.raises(S3IamError, match="already in use"):
            client.ensure_fixed_access_key(
                "ivanov", "ivanov", "fixed-secret"
            )


def test_ensure_fixed_access_key_dry_run_does_not_call_iam():
    client, iam = _client(dry_run=True)

    result = client.ensure_fixed_access_key(
        "ivanov", "ivanov", "fixed-secret"
    )

    assert result == ("ivanov", "fixed-secret", False)
    iam.list_access_keys.assert_not_called()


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
