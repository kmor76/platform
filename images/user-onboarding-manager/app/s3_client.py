from __future__ import annotations

import logging
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config as BotoConfig
from botocore.credentials import Credentials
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


def _xml_text(root: ET.Element, name: str) -> str:
    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] == name:
            return (elem.text or "").strip()
    return ""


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

    def ensure_fixed_access_key(
        self,
        uid: str,
        access_key_id: str,
        secret_access_key: str,
        existing_access_key_id: str = "",
        existing_secret_access_key: str = "",
    ) -> tuple[str, str, bool]:
        """Гарантирует заданную пару access key/secret для пользователя.

        SeaweedFS IAM умеет принимать AccessKeyId/SecretAccessKey в
        CreateAccessKey (расширение сверх AWS API). Секрет существующего
        ключа изменить нельзя, поэтому при смене секрета или потере
        выходного Secret ключ пересоздаётся.
        """
        if self.dry_run:
            log.info(
                "dry-run: would ensure fixed IAM access key %s for %s",
                access_key_id,
                uid,
            )
            return access_key_id, secret_access_key, False

        keys = self._list_access_keys(uid)
        all_ids = {key["AccessKeyId"] for key in keys}
        active = {
            key["AccessKeyId"]
            for key in keys
            if key.get("Status", "Active") == "Active"
        }
        if (
            existing_access_key_id == access_key_id
            and existing_secret_access_key == secret_access_key
            and access_key_id in active
        ):
            for key_id in active - {access_key_id}:
                self._deactivate_key(uid, key_id)
            log.info("IAM fixed access key already exists: %s", access_key_id)
            return access_key_id, secret_access_key, False

        if access_key_id in all_ids:
            # Секрет не обновляется на месте: удаляем старый ключ и создаём
            # новый с тем же AccessKeyId и актуальным секретом.
            self._delete_key(uid, access_key_id)

        try:
            created_id, created_secret = self._create_access_key_with_values(
                uid, access_key_id, secret_access_key
            )
        except S3IamError as exc:
            raise S3IamError(
                f"cannot create IAM access key {access_key_id!r} "
                f"for user {uid!r}: {exc}"
            ) from exc
        log.info("IAM fixed access key created: %s", created_id)

        for key_id in active - {access_key_id}:
            self._deactivate_key(uid, key_id)
        return created_id, created_secret, True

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

    def _create_access_key_with_values(
        self, uid: str, access_key_id: str, secret_access_key: str
    ) -> tuple[str, str]:
        # boto3 не пропускает нестандартные поля AccessKeyId/SecretAccessKey
        # через модель CreateAccessKey, поэтому отправляем SigV4-запрос сами.
        root = self._iam_query(
            "CreateAccessKey",
            {
                "UserName": uid,
                "AccessKeyId": access_key_id,
                "SecretAccessKey": secret_access_key,
            },
        )
        created_id = _xml_text(root, "AccessKeyId")
        created_secret = _xml_text(root, "SecretAccessKey")
        if not created_id or not created_secret:
            raise S3IamError(
                "IAM CreateAccessKey returned no access key credentials"
            )
        return created_id, created_secret

    def _iam_query(self, action: str, params: dict[str, str]) -> ET.Element:
        form = {"Action": action, "Version": "2010-05-08", **params}
        body = urllib.parse.urlencode(form).encode("utf-8")
        url = self.endpoint.rstrip("/") + "/"
        aws_request = AWSRequest(
            method="POST",
            url=url,
            data=body,
            headers={
                "Content-Type": (
                    "application/x-www-form-urlencoded; charset=utf-8"
                )
            },
        )
        SigV4Auth(
            Credentials(self.access_key_id, self.secret_access_key),
            "iam",
            self.region,
        ).add_auth(aws_request)
        prepared = aws_request.prepare()
        request = urllib.request.Request(
            prepared.url,
            data=prepared.body,
            headers=dict(prepared.headers.items()),
            method=prepared.method,
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            code, message = self._parse_iam_error(payload)
            raise S3IamError(
                f"IAM {action} failed: {code}: {message}"
            ) from exc
        except urllib.error.URLError as exc:
            raise S3IamError(
                f"IAM {action} request failed: {exc.reason}"
            ) from exc
        try:
            root = ET.fromstring(payload)
        except ET.ParseError as exc:
            raise S3IamError(
                f"IAM {action} returned invalid XML"
            ) from exc
        return root

    @staticmethod
    def _parse_iam_error(payload: bytes) -> tuple[str, str]:
        try:
            root = ET.fromstring(payload)
        except ET.ParseError:
            text = payload.decode("utf-8", "replace").strip()
            return "HTTPError", text[:300] or "empty response"
        code = _xml_text(root, "Code") or "HTTPError"
        message = _xml_text(root, "Message") or "unknown error"
        return code, message
