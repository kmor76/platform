from __future__ import annotations

from datetime import datetime, timezone

STATUS = "tenant.platform/onboarding-status"
MESSAGE = "tenant.platform/onboarding-message"
UPDATED_AT = "tenant.platform/onboarding-updated-at"
SPEC_HASH = "tenant.platform/onboarding-spec-hash"

STEP_ANNOTATIONS = {
    "validate": "tenant.platform/onboarding-validate",
    "ldap": "tenant.platform/onboarding-ldap",
    "s3": "tenant.platform/onboarding-s3",
    "iam": "tenant.platform/onboarding-iam",
    "iceberg": "tenant.platform/onboarding-iceberg",
    "oidc": "tenant.platform/onboarding-oidc",
    "starrocks-s3": "tenant.platform/onboarding-starrocks-s3",
    "starrocks-ldap": "tenant.platform/onboarding-starrocks-ldap",
    "starrocks-iceberg": "tenant.platform/onboarding-starrocks-iceberg",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def ready_annotations(spec_hash: str) -> dict[str, str]:
    return {
        STATUS: "ready",
        MESSAGE: "",
        SPEC_HASH: spec_hash,
        UPDATED_AT: now(),
    }


def failed_annotations(step: str, error: str) -> dict[str, str]:
    # Аннотация не должна разрастаться на весь traceback.
    message = f"{step}: {error}"[:1024]
    return {
        STATUS: "failed",
        MESSAGE: message,
        UPDATED_AT: now(),
    }
