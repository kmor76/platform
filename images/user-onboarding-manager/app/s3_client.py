from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

log = logging.getLogger(__name__)

MANAGED_GROUP_RE = re.compile(r"^(.+)-(admin|member|consumer)$")
GLOBAL_GROUPS = frozenset({"platform-admin"})


class S3IamError(RuntimeError):
    """Ошибка IAM API SeaweedFS."""


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _http_status(exc: ClientError) -> int | None:
    return exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")


def _is_not_found(exc: ClientError) -> bool:
    return _error_code(exc) in {
        "404",
        "NoSuchEntity",
        "NoSuchEntityException",
        "NotFound",
    } or _http_status(exc) == 404


@dataclass
class S3Client:
    endpoint: str
    region: str
    access_key_id: str
    secret_access_key: str
    account_id: str
    dry_run: bool = False
    _iam: Any = field(init=False, repr=False)

    def __post_init__(self) -> None:
        config = BotoConfig(
            s3={"addressing_style": "path"},
            retries={"max_attempts": 5, "mode": "standard"},
            connect_timeout=5,
            read_timeout=30,
        )
        self._iam = boto3.client(
            "iam",
            endpoint_url=self.endpoint,
            aws_access_key_id=self.access_key_id,
            aws_secret_access_key=self.secret_access_key,
            region_name=self.region,
            config=config,
        )

    def ensure_user(self, uid: str) -> None:
        if self.dry_run:
            log.info("dry-run: would ensure IAM user %s", uid)
            return
        try:
            self._iam.get_user(UserName=uid)
            log.info("IAM user already exists: %s", uid)
            return
        except ClientError as exc:
            if not _is_not_found(exc):
                raise
        try:
            self._iam.create_user(UserName=uid)
            log.info("IAM user created: %s", uid)
        except ClientError as exc:
            if _error_code(exc) in {
                "EntityAlreadyExists",
                "EntityAlreadyExistsException",
            }:
                log.info("IAM user already exists (race): %s", uid)
                return
            raise

    def ensure_managed_groups(
        self, uid: str, desired: set[str]
    ) -> tuple[set[str], set[str]]:
        if self.dry_run:
            log.info(
                "dry-run: would set IAM groups user=%s groups=%s",
                uid,
                sorted(desired),
            )
            return set(), set()

        current = set(self._list_groups_for_user(uid))
        managed = {
            name
            for name in current
            if name not in GLOBAL_GROUPS and MANAGED_GROUP_RE.fullmatch(name)
        }
        # Сначала проверяем все целевые группы, чтобы не сделать частичных
        # изменений, если tenant onboarding ещё не создал IAM-группу.
        for name in sorted(desired - current):
            if not self._group_exists(name):
                raise S3IamError(
                    f"IAM group {name!r} does not exist; "
                    "tenant onboarding is not ready"
                )
        added: set[str] = set()
        removed: set[str] = set()

        for name in sorted(managed - desired):
            self._remove_user_from_group(uid, name)
            removed.add(name)
        for name in sorted(desired - current):
            self._add_user_to_group(uid, name)
            added.add(name)
        return added, removed

    def ensure_access_key(
        self,
        uid: str,
        existing_access_key_id: str = "",
        existing_secret_access_key: str = "",
    ) -> tuple[str, str, bool]:
        """Возвращает (access_key_id, secret_access_key, created).

        Секрет access key SeaweedFS отдаёт только при создании. Если Secret
        потерян, старый ключ деактивируется и создаётся новый.
        """
        if self.dry_run:
            log.info("dry-run: would ensure IAM access key for %s", uid)
            return existing_access_key_id, existing_secret_access_key, False

        keys = self._list_access_keys(uid)
        active = {
            key["AccessKeyId"]
            for key in keys
            if key.get("Status", "Active") == "Active"
        }
        if (
            existing_access_key_id
            and existing_access_key_id in active
            and existing_secret_access_key
        ):
            log.info("IAM access key already exists: %s", existing_access_key_id)
            return existing_access_key_id, existing_secret_access_key, False

        if existing_access_key_id and existing_access_key_id in active:
            # Секрет утерян (например, удалён Secret) — старый ключ бесполезен.
            self._deactivate_key(uid, existing_access_key_id)

        created = self._iam.create_access_key(UserName=uid)["AccessKey"]
        access_key_id = created["AccessKeyId"]
        secret_access_key = created["SecretAccessKey"]
        log.info("IAM access key created: %s", access_key_id)

        # Оставляем ровно один активный ключ.
        for key_id in active - {access_key_id}:
            self._deactivate_key(uid, key_id)
        return access_key_id, secret_access_key, True

    def delete_user(self, uid: str) -> None:
        if self.dry_run:
            log.info("dry-run: would delete IAM user %s", uid)
            return
        try:
            groups = self._list_groups_for_user(uid)
        except ClientError as exc:
            if _is_not_found(exc):
                return
            raise
        for group in groups:
            self._remove_user_from_group(uid, group)
        for key in self._list_access_keys(uid):
            self._delete_key(uid, key["AccessKeyId"])
        try:
            self._iam.delete_user(UserName=uid)
            log.info("IAM user deleted: %s", uid)
        except ClientError as exc:
            if not _is_not_found(exc):
                raise

    def deactivate_all_keys(self, uid: str) -> None:
        if self.dry_run:
            return
        for key in self._list_access_keys(uid):
            if key.get("Status", "Active") == "Active":
                self._deactivate_key(uid, key["AccessKeyId"])

    # --- internals ----------------------------------------------------------
    def _list_groups_for_user(self, uid: str) -> list[str]:
        try:
            response = self._iam.list_groups_for_user(UserName=uid)
        except ClientError as exc:
            if _is_not_found(exc):
                return []
            raise
        return [
            group["GroupName"]
            for group in response.get("Groups", [])
            if group.get("GroupName")
        ]

    def _list_access_keys(self, uid: str) -> list[dict[str, Any]]:
        try:
            response = self._iam.list_access_keys(UserName=uid)
        except ClientError as exc:
            if _is_not_found(exc):
                return []
            raise
        return list(response.get("AccessKeyMetadata", []))

    def _group_exists(self, group: str) -> bool:
        try:
            self._iam.get_group(GroupName=group)
            return True
        except ClientError as exc:
            if _is_not_found(exc):
                return False
            raise

    def _add_user_to_group(self, uid: str, group: str) -> None:
        try:
            self._iam.add_user_to_group(GroupName=group, UserName=uid)
            log.info("IAM user added to group: %s -> %s", uid, group)
        except ClientError as exc:
            if _error_code(exc) in {
                "NoSuchEntity",
                "NoSuchEntityException",
            }:
                raise S3IamError(
                    f"IAM group {group!r} does not exist; "
                    "tenant onboarding is not ready"
                ) from exc
            raise

    def _remove_user_from_group(self, uid: str, group: str) -> None:
        try:
            self._iam.remove_user_from_group(GroupName=group, UserName=uid)
            log.info("IAM user removed from group: %s <- %s", uid, group)
        except ClientError as exc:
            if _is_not_found(exc):
                return
            raise

    def _deactivate_key(self, uid: str, access_key_id: str) -> None:
        self._iam.update_access_key(
            UserName=uid, AccessKeyId=access_key_id, Status="Inactive"
        )
        log.info("IAM access key deactivated: %s", access_key_id)

    def _delete_key(self, uid: str, access_key_id: str) -> None:
        try:
            self._iam.delete_access_key(UserName=uid, AccessKeyId=access_key_id)
            log.info("IAM access key deleted: %s", access_key_id)
        except ClientError as exc:
            if not _is_not_found(exc):
                raise
