import pytest

from app.onboarding import MAX_TENANT_LENGTH, validate_tenant

DENYLIST = frozenset({"argocd", "core"})


@pytest.mark.parametrize("name", ["tenant1", "t1", "tenant-2"])
def test_valid_tenant_names(name):
    validate_tenant(name, DENYLIST)


@pytest.mark.parametrize(
    "name",
    [
        "",
        "Tenant",
        "tenant_1",
        "-tenant",
        "tenant-",
        "tenant..one",
    ],
)
def test_invalid_tenant_names(name):
    with pytest.raises(ValueError):
        validate_tenant(name, DENYLIST)


def test_too_long_tenant_name():
    with pytest.raises(ValueError):
        validate_tenant("t" * (MAX_TENANT_LENGTH + 1), DENYLIST)


def test_reserved_tenant_name():
    with pytest.raises(ValueError):
        validate_tenant("core", DENYLIST)
    with pytest.raises(ValueError):
        validate_tenant("kube-system", DENYLIST)
