from __future__ import annotations

import json
import logging
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

from .policy import PolicyRenderer

log = logging.getLogger(__name__)

BUCKET_SUFFIXES = ("private", "public")


def _error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", ""))


def _http_status(exc: ClientError) -> int | None:
    return exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")


def _parse_policy_document(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return json.loads(urllib.parse.unquote(raw))
    raise TypeError(f"unsupported policy document type: {type(raw)!r}")


def _normalize_policy(document: dict) -> str:
    # Сравниваем именно Statement: SeaweedFS может добавить/убрать служебные
    # поля верхнего уровня, но набор разрешений должен совпадать.
    if isinstance(document, dict):
        payload = document.get("Statement", document)
    else:
        payload = document
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


@dataclass
class S3Client:
    endpoint: str
    region: str
    access_key_id: str
    secret_access_key: str
    account_id: str
    policy_renderer: PolicyRenderer
    dry_run: bool = False
    _s3: Any = field(init=False, repr=False)
    _iam: Any = field(init=False, repr=False)
    _policy_cache: dict[str, dict] | None = field(
        default=None, init=False, repr=False
    )

    def __post_init__(self) -> None:
        config = BotoConfig(
            s3={"addressing_style": "path"},
            retries={"max_attempts": 5, "mode": "standard"},
            connect_timeout=5,
            read_timeout=30,
        )
        common = {
            "endpoint_url": self.endpoint,
            "aws_access_key_id": self.access_key_id,
            "aws_secret_access_key": self.secret_access_key,
            "region_name": self.region,
            "config": config,
        }
        self._s3 = boto3.client("s3", **common)
        self._iam = boto3.client("iam", **common)

    # --- S3 buckets ---------------------------------------------------------
    def ensure_buckets(self, tenant: str) -> None:
        for suffix in BUCKET_SUFFIXES:
            self._ensure_bucket(f"{tenant}-{suffix}")

    def _ensure_bucket(self, bucket: str) -> None:
        try:
            self._s3.head_bucket(Bucket=bucket)
            log.info("S3 bucket already exists: %s", bucket)
            return
        except ClientError as exc:
            if _error_code(exc) not in {"404", "NoSuchBucket", "NotFound"} and _http_status(
                exc
            ) != 404:
                raise
        if self.dry_run:
            log.info("dry-run: would create S3 bucket %s", bucket)
            return
        try:
            self._s3.create_bucket(Bucket=bucket)
            log.info("S3 bucket created: %s", bucket)
        except ClientError as exc:
            if _error_code(exc) in {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}:
                log.info("S3 bucket already exists (race): %s", bucket)
                return
            raise

    # --- IAM groups and policies -------------------------------------------
    def ensure_iam(self, tenant: str) -> None:
        member_group = f"{tenant}-member"
        consumer_group = f"{tenant}-consumer"
        member_policy = self.policy_renderer.render("tenant-member.json", tenant)
        consumer_policy = self.policy_renderer.render("tenant-consumer.json", tenant)

        self._ensure_group(member_group)
        member_arn = self._ensure_policy(member_group, member_policy)
        self._attach_group_policy(member_group, member_arn)

        self._ensure_group(consumer_group)
        consumer_arn = self._ensure_policy(consumer_group, consumer_policy)
        self._attach_group_policy(consumer_group, consumer_arn)

    def _ensure_group(self, group_name: str) -> None:
        try:
            self._iam.get_group(GroupName=group_name)
            log.info("IAM group already exists: %s", group_name)
            return
        except ClientError as exc:
            if "NoSuchEntity" not in _error_code(exc) and _http_status(exc) != 404:
                raise
        if self.dry_run:
            log.info("dry-run: would create IAM group %s", group_name)
            return
        try:
            self._iam.create_group(GroupName=group_name)
            log.info("IAM group created: %s", group_name)
        except ClientError as exc:
            if _error_code(exc) in {"EntityAlreadyExists", "EntityAlreadyExistsException"}:
                log.info("IAM group already exists (race): %s", group_name)
                return
            raise

    def _find_policy(self, policy_name: str) -> dict | None:
        if self._policy_cache is None:
            self._policy_cache = {
                policy["PolicyName"]: policy
                for policy in self._iam.list_policies().get("Policies", [])
                if policy.get("PolicyName")
            }
        return self._policy_cache.get(policy_name)

    def _ensure_policy(self, policy_name: str, document: dict) -> str:
        existing = self._find_policy(policy_name)

        if existing is None:
            if self.dry_run:
                log.info("dry-run: would create IAM policy %s", policy_name)
                return f"arn:aws:iam::{self.account_id}:policy/{policy_name}"
            created = self._iam.create_policy(
                PolicyName=policy_name,
                PolicyDocument=json.dumps(document),
            )
            self._policy_cache[policy_name] = created["Policy"]
            arn = created["Policy"]["Arn"]
            log.info("IAM policy created: %s", arn)
            return arn

        arn = existing["Arn"]
        if self._policy_matches(arn, document):
            log.info("IAM policy already up to date: %s", arn)
            return arn

        if self.dry_run:
            log.info("dry-run: would update IAM policy %s", arn)
            return arn

        self._iam.create_policy_version(
            PolicyArn=arn,
            PolicyDocument=json.dumps(document),
            SetAsDefault=True,
        )
        log.info("IAM policy updated: %s", arn)
        return arn

    def _policy_matches(self, arn: str, document: dict) -> bool:
        meta = self._iam.get_policy(PolicyArn=arn)["Policy"]
        version_id = meta["DefaultVersionId"]
        version = self._iam.get_policy_version(
            PolicyArn=arn, VersionId=version_id
        )["PolicyVersion"]
        current = _parse_policy_document(version["Document"])
        return _normalize_policy(current) == _normalize_policy(document)

    def _attach_group_policy(self, group_name: str, policy_arn: str) -> None:
        attached = self._iam.list_attached_group_policies(GroupName=group_name).get(
            "AttachedPolicies", []
        )
        if any(policy.get("PolicyArn") == policy_arn for policy in attached):
            log.info("IAM policy already attached: %s -> %s", policy_arn, group_name)
            return
        if self.dry_run:
            log.info(
                "dry-run: would attach IAM policy %s to group %s",
                policy_arn,
                group_name,
            )
            return
        try:
            self._iam.attach_group_policy(
                GroupName=group_name, PolicyArn=policy_arn
            )
            log.info("IAM policy attached: %s -> %s", policy_arn, group_name)
        except ClientError as exc:
            if _error_code(exc) in {
                "EntityAlreadyExists",
                "EntityAlreadyExistsException",
            }:
                return
            raise
