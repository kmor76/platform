from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

ROLES = ("admin", "member", "consumer")
TENANT_RE = re.compile(r"^[a-z0-9](?:[-a-z0-9]*[a-z0-9])?$")
# uid одновременно попадает в LDAP DN, IAM user name и имя Secret, поэтому
# ограничиваем его DNS-label-подобным набором символов.
UID_RE = re.compile(r"^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$")
# AccessKeyId в SeaweedFS IAM: 4-128 ASCII alphanumeric.
S3_ACCESS_KEY_RE = re.compile(r"^[A-Za-z0-9]{4,128}$")
MAX_TENANT_LENGTH = 55
RESERVED_UIDS = frozenset({"admin", "root", "platform-admin"})


class UserValidationError(ValueError):
    """PlatformUser не проходит валидацию."""


@dataclass(frozen=True)
class Membership:
    tenant: str
    role: str

    @property
    def group_name(self) -> str:
        return f"{self.tenant}-{self.role}"


@dataclass(frozen=True)
class PlatformUser:
    name: str
    namespace: str
    uid: str
    display_name: str
    email: str
    memberships: tuple[Membership, ...]
    platform_core: str = ""
    credentials_mode: str = "generated"
    credentials_password: str = ""
    credentials_s3_reuse_ldap: bool = False
    credential_secret_name: str = ""
    deletion_policy: str = "Disable"
    generation: int = 0
    resource_version: str = ""
    metadata_uid: str = ""
    deletion_timestamp: str | None = None
    finalizers: tuple[str, ...] = field(default_factory=tuple)

    @property
    def group_names(self) -> set[str]:
        return {m.group_name for m in self.memberships}

    @property
    def sn(self) -> str:
        parts = self.display_name.split()
        return parts[-1] if parts else self.uid

    @property
    def cn(self) -> str:
        return self.display_name or self.uid

    @property
    def is_deleting(self) -> bool:
        return bool(self.deletion_timestamp)

    @classmethod
    def from_body(cls, body: dict[str, Any]) -> "PlatformUser":
        metadata = body.get("metadata") or {}
        spec = body.get("spec") or {}

        uid = str(spec.get("uid", "")).strip()
        if not uid:
            raise UserValidationError("spec.uid is required")
        if not UID_RE.fullmatch(uid):
            raise UserValidationError(
                "spec.uid must be a lowercase DNS label "
                "([a-z0-9-], start/end alphanumeric, max 63)"
            )
        if uid in RESERVED_UIDS:
            raise UserValidationError(f"spec.uid {uid!r} is reserved")

        display_name = str(spec.get("displayName") or uid).strip()
        platform_core = str(spec.get("platformCore") or "").strip()
        if platform_core and not TENANT_RE.fullmatch(platform_core):
            raise UserValidationError(
                "spec.platformCore must be a lowercase DNS label"
            )
        email = str(spec.get("email") or "").strip()
        if email and ("@" not in email or email.startswith("@") or email.endswith("@")):
            raise UserValidationError(f"spec.email {email!r} is not a valid address")

        raw_memberships = spec.get("memberships")
        if not isinstance(raw_memberships, list) or not raw_memberships:
            raise UserValidationError("spec.memberships must be a non-empty list")

        by_tenant: dict[str, str] = {}
        memberships: list[Membership] = []
        for item in raw_memberships:
            if not isinstance(item, dict):
                raise UserValidationError("spec.memberships items must be objects")
            tenant = str(item.get("tenant", "")).strip()
            role = str(item.get("role", "")).strip()
            if not tenant:
                raise UserValidationError("membership.tenant is required")
            if len(tenant) > MAX_TENANT_LENGTH:
                raise UserValidationError(
                    f"membership.tenant {tenant!r} is too long "
                    f"({len(tenant)} > {MAX_TENANT_LENGTH})"
                )
            if not TENANT_RE.fullmatch(tenant):
                raise UserValidationError(
                    f"membership.tenant {tenant!r} is not a DNS label"
                )
            if role not in ROLES:
                raise UserValidationError(
                    f"membership.role {role!r} must be one of {ROLES}"
                )
            if tenant in by_tenant:
                raise UserValidationError(
                    f"tenant {tenant!r} is listed more than once"
                )
            by_tenant[tenant] = role
            memberships.append(Membership(tenant=tenant, role=role))

        credentials = spec.get("credentials") or {}
        credentials_mode = str(credentials.get("mode") or "generated").strip()
        if credentials_mode not in {"generated", "external"}:
            raise UserValidationError(
                "spec.credentials.mode must be 'generated' or 'external'"
            )

        raw_password = credentials.get("password")
        credentials_password = "" if raw_password is None else str(raw_password)
        raw_s3_reuse = credentials.get("s3ReuseLdapCredentials", False)
        if not isinstance(raw_s3_reuse, bool):
            raise UserValidationError(
                "spec.credentials.s3ReuseLdapCredentials must be a boolean"
            )
        credentials_s3_reuse_ldap = raw_s3_reuse
        if credentials_s3_reuse_ldap and not S3_ACCESS_KEY_RE.fullmatch(uid):
            raise UserValidationError(
                "spec.uid must be 4-128 alphanumeric characters when "
                "credentials.s3ReuseLdapCredentials is true"
            )
        if raw_password is not None:
            if not credentials_password.strip():
                raise UserValidationError(
                    "spec.credentials.password must not be empty"
                )
            if "\n" in credentials_password or "\r" in credentials_password:
                raise UserValidationError(
                    "spec.credentials.password must be a single line"
                )
            if len(credentials_password) > 256:
                raise UserValidationError(
                    "spec.credentials.password is too long (max 256)"
                )
            if credentials_s3_reuse_ldap and not (
                8 <= len(credentials_password) <= 128
            ):
                raise UserValidationError(
                    "spec.credentials.password must be 8-128 characters when "
                    "credentials.s3ReuseLdapCredentials is true"
                )
            if credentials_mode == "external":
                raise UserValidationError(
                    "spec.credentials.password cannot be combined with "
                    "mode=external"
                )

        secret_ref = credentials.get("secretRef") or {}
        credential_secret_name = str(secret_ref.get("name") or "").strip()
        if credentials_mode == "external" and not credential_secret_name:
            raise UserValidationError(
                "spec.credentials.secretRef.name is required for mode=external"
            )

        deletion_policy = str(spec.get("deletionPolicy") or "Disable").strip()
        if deletion_policy not in {"Disable", "Delete"}:
            raise UserValidationError(
                "spec.deletionPolicy must be 'Disable' or 'Delete'"
            )

        finalizers = metadata.get("finalizers") or []
        return cls(
            name=str(metadata.get("name") or uid),
            namespace=str(metadata.get("namespace") or ""),
            uid=uid,
            display_name=display_name,
            email=email,
            memberships=tuple(memberships),
            platform_core=platform_core,
            credentials_mode=credentials_mode,
            credentials_password=credentials_password,
            credentials_s3_reuse_ldap=credentials_s3_reuse_ldap,
            credential_secret_name=credential_secret_name,
            deletion_policy=deletion_policy,
            generation=int(metadata.get("generation") or 0),
            resource_version=str(metadata.get("resourceVersion") or ""),
            metadata_uid=str(metadata.get("uid") or ""),
            deletion_timestamp=metadata.get("deletionTimestamp"),
            finalizers=tuple(str(f) for f in finalizers),
        )

    def with_finalizer(self, finalizer: str) -> "PlatformUser":
        if finalizer in self.finalizers:
            return self
        return PlatformUser(
            name=self.name,
            namespace=self.namespace,
            uid=self.uid,
            display_name=self.display_name,
            email=self.email,
            memberships=self.memberships,
            platform_core=self.platform_core,
            credentials_mode=self.credentials_mode,
            credentials_password=self.credentials_password,
            credentials_s3_reuse_ldap=self.credentials_s3_reuse_ldap,
            credential_secret_name=self.credential_secret_name,
            deletion_policy=self.deletion_policy,
            generation=self.generation,
            resource_version=self.resource_version,
            metadata_uid=self.metadata_uid,
            deletion_timestamp=self.deletion_timestamp,
            finalizers=self.finalizers + (finalizer,),
        )
