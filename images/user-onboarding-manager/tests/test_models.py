import pytest

from app.models import PlatformUser, UserValidationError


def _body(**spec_overrides):
    spec = {
        "uid": "ivanov",
        "displayName": "Ivan Ivanov",
        "email": "ivanov@example.com",
        "memberships": [{"tenant": "tenant1", "role": "member"}],
    }
    spec.update(spec_overrides)
    return {
        "apiVersion": "platform.openlh.dev/v1alpha1",
        "kind": "PlatformUser",
        "metadata": {"name": "ivanov", "namespace": "core-users", "generation": 3},
        "spec": spec,
    }


def test_valid_user_is_parsed():
    user = PlatformUser.from_body(_body())

    assert user.uid == "ivanov"
    assert user.cn == "Ivan Ivanov"
    assert user.sn == "Ivanov"
    assert user.group_names == {"tenant1-member"}
    assert user.generation == 3
    assert user.credentials_mode == "generated"
    assert user.credentials_password == ""
    assert user.deletion_policy == "Disable"


def test_inline_password_is_parsed():
    user = PlatformUser.from_body(
        _body(credentials={"password": " user-chosen "})
    )

    assert user.credentials_mode == "generated"
    # Пароль не нормализуется: пробелы могут быть частью пароля.
    assert user.credentials_password == " user-chosen "


def test_sn_falls_back_to_uid_without_display_name():
    user = PlatformUser.from_body(_body(displayName=""))
    assert user.sn == "ivanov"
    assert user.cn == "ivanov"


@pytest.mark.parametrize(
    "spec",
    [
        {"uid": ""},
        {"uid": "Ivanov"},
        {"uid": "admin"},
        {"memberships": []},
        {"memberships": [{"tenant": "tenant1", "role": "owner"}]},
        {"memberships": [{"tenant": "Tenant1", "role": "member"}]},
        {
            "memberships": [
                {"tenant": "tenant1", "role": "member"},
                {"tenant": "tenant1", "role": "consumer"},
            ]
        },
        {"credentials": {"mode": "external"}},
        {"credentials": {"mode": "vault"}},
        {"credentials": {"password": ""}},
        {"credentials": {"password": "   "}},
        {"credentials": {"password": "two\nlines"}},
        {"credentials": {"password": "x" * 257}},
        {"credentials": {"mode": "external", "password": "secret"}},
        {"deletionPolicy": "Purge"},
    ],
)
def test_invalid_spec_is_rejected(spec):
    with pytest.raises(UserValidationError):
        PlatformUser.from_body(_body(**spec))
