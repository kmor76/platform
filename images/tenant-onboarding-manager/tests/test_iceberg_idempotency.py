from unittest.mock import MagicMock, patch

import pytest

from app.iceberg_client import IcebergClient


@patch("app.iceberg_client.requests.Session")
def test_creates_missing_namespaces(mock_session_cls):
    session = MagicMock()
    mock_session_cls.return_value = session
    session.get.return_value = MagicMock(status_code=404, text="not found")
    session.post.return_value = MagicMock(status_code=200, text="")

    IcebergClient(rest_uri="http://iceberg:8181").ensure_tenant_namespaces("acme")

    assert session.post.call_count == 2
    first_call = session.post.call_args_list[0]
    assert first_call.args[0] == "http://iceberg:8181/v1/namespaces"
    assert first_call.kwargs["json"] == {
        "namespace": ["acme-private"],
        "properties": {"location": "s3://acme-private"},
    }


@patch("app.iceberg_client.requests.Session")
def test_skips_existing_namespaces_with_expected_location(mock_session_cls):
    session = MagicMock()
    mock_session_cls.return_value = session
    private = MagicMock(status_code=200)
    private.json.return_value = {"properties": {"location": "s3://acme-private"}}
    public = MagicMock(status_code=200)
    public.json.return_value = {"properties": {"location": "s3://acme-public"}}
    session.get.side_effect = [private, public]

    IcebergClient(rest_uri="http://iceberg:8181").ensure_tenant_namespaces("acme")

    session.post.assert_not_called()


@patch("app.iceberg_client.requests.Session")
def test_updates_namespace_location(mock_session_cls):
    session = MagicMock()
    mock_session_cls.return_value = session
    private = MagicMock(status_code=200)
    private.json.return_value = {"properties": {}}
    public = MagicMock(status_code=200)
    public.json.return_value = {"properties": {}}
    session.get.side_effect = [private, public]
    session.post.return_value = MagicMock(status_code=200, text="")

    IcebergClient(rest_uri="http://iceberg:8181").ensure_tenant_namespaces("acme")

    assert session.post.call_count == 2
    assert session.post.call_args_list[0].args[0].endswith(
        "/v1/namespaces/acme-private/properties"
    )


@patch("app.iceberg_client.requests.Session")
def test_create_conflict_is_idempotent(mock_session_cls):
    session = MagicMock()
    mock_session_cls.return_value = session
    session.get.return_value = MagicMock(status_code=404, text="not found")
    session.post.return_value = MagicMock(status_code=409, text="conflict")

    IcebergClient(rest_uri="http://iceberg:8181").ensure_tenant_namespaces("acme")


@patch("app.iceberg_client.requests.Session")
def test_unexpected_status_fails(mock_session_cls):
    session = MagicMock()
    mock_session_cls.return_value = session
    session.get.return_value = MagicMock(status_code=500, text="boom")

    with pytest.raises(RuntimeError, match="failed to read Iceberg namespace"):
        IcebergClient(rest_uri="http://iceberg:8181").ensure_tenant_namespaces("acme")
