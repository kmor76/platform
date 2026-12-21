from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

ROLES = ("admin", "member", "consumer")
UID_RE = re.compile(r"^[a-z0-9](?:[-a-z0-9]{0,61}[a-z0-9])?$")
# Грант с контекстом внешнего каталога:
#   "IN CATALOG lakehouse_public SELECT ON ALL TABLES IN DATABASE `tenant-public`"
# При применении превращается в "SET CATALOG <catalog>; GRANT <privilege> ..."
# в одной MySQL-сессии: без SET CATALOG StarRocks выдаёт грант на default_catalog.
CATALOG_GRANT_RE = re.compile(r"^IN CATALOG ([A-Za-z_][A-Za-z0-9_]*) (.+)$")
RESERVED_UIDS = frozenset({"root", "admin", "platform-admin"})
STATE_VERSION = 2


class StarRocksLdapError(ValueError):
    """Ошибка политики или состояния StarRocks LDAP-синхронизации."""


@dataclass
class SyncState:
    """История управляемых пользователей и выданных им грантов.

    managed и grant_history накопительные: удалённые пользователи/гранты
    остаются в них, чтобы DROP и REVOKE повторялись при каждом применении
    SQL и не терялись, если предыдущий запуск не доехал до FE.
    """

    desired: dict[str, list[str]] = field(default_factory=dict)
    managed: set[str] = field(default_factory=set)
    grant_history: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class LdapPolicy:
    role_grants: dict[str, list[str]]
    user_dn_pattern: str


def parse_policy(raw: str) -> LdapPolicy:
    """Разбирает policy.json тенанта: roleGrants и userDnPattern."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StarRocksLdapError(f"policy.json is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise StarRocksLdapError("policy.json must be a JSON object")
    raw_grants = data.get("roleGrants")
    if not isinstance(raw_grants, dict):
        raise StarRocksLdapError("policy.json: roleGrants must be an object")

    unknown = sorted(set(raw_grants) - set(ROLES))
    if unknown:
        raise StarRocksLdapError(
            f"policy.json: unknown role(s): {', '.join(unknown)}"
        )

    result: dict[str, list[str]] = {role: [] for role in ROLES}
    for role in ROLES:
        grants = raw_grants.get(role, [])
        if not isinstance(grants, list):
            raise StarRocksLdapError(
                f"policy.json: roleGrants.{role} must be a list"
            )
        parsed: list[str] = []
        for grant in grants:
            if not isinstance(grant, str):
                raise StarRocksLdapError(
                    f"policy.json: roleGrants.{role} entries must be strings"
                )
            value = grant.strip()
            if not value:
                raise StarRocksLdapError(
                    f"policy.json: roleGrants.{role} contains an empty grant"
                )
            if any(ch in value for ch in (";", "\n", "\r")):
                raise StarRocksLdapError(
                    f"policy.json: roleGrants.{role} grant contains forbidden characters"
                )
            if value not in parsed:
                parsed.append(value)
        result[role] = parsed

    raw_pattern = data.get("userDnPattern")
    if not isinstance(raw_pattern, str):
        raise StarRocksLdapError("policy.json: userDnPattern must be a string")
    pattern = raw_pattern.strip()
    if (
        not pattern
        or "${USER}" not in pattern
        or any(ch in pattern for ch in (";", "\n", "\r"))
    ):
        raise StarRocksLdapError(
            "policy.json: userDnPattern must contain ${USER} and no ';'/newlines"
        )
    return LdapPolicy(role_grants=result, user_dn_pattern=pattern)


def desired_grants(
    roles_by_uid: dict[str, set[str]], policy: dict[str, list[str]]
) -> dict[str, list[str]]:
    """Собирает желаемые гранты пользователей по их ролям в LDAP."""
    desired: dict[str, list[str]] = {}
    for uid in sorted(roles_by_uid):
        if not UID_RE.fullmatch(uid) or uid in RESERVED_UIDS:
            # Некорректные/служебные uid не управляются платформой.
            continue
        grants: list[str] = []
        roles = roles_by_uid[uid]
        for role in ROLES:
            if role not in roles:
                continue
            for grant in policy.get(role, []):
                if grant not in grants:
                    grants.append(grant)
        desired[uid] = grants
    return desired


def _parse_grants(raw: Any, context: str) -> list[str]:
    if not isinstance(raw, list) or not all(isinstance(g, str) for g in raw):
        raise StarRocksLdapError(f"{context} must be a list of strings")
    result: list[str] = []
    for grant in raw:
        value = grant.strip()
        if not value or any(ch in value for ch in (";", "\n", "\r")):
            raise StarRocksLdapError(f"{context} contains an invalid grant")
        if value not in result:
            result.append(value)
    return result


def parse_state(raw: str | None) -> SyncState:
    """Разбирает state.json из ConfigMap синхронизации (v1 и v2)."""
    if not raw:
        return SyncState()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StarRocksLdapError(f"state.json is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise StarRocksLdapError("state.json must be a JSON object")

    raw_users = data.get("users", {})
    if not isinstance(raw_users, dict):
        raise StarRocksLdapError("state.json: users must be an object")
    users: dict[str, list[str]] = {}
    for uid, grants in raw_users.items():
        if not isinstance(uid, str) or not UID_RE.fullmatch(uid):
            raise StarRocksLdapError(f"state.json: invalid uid {uid!r}")
        users[uid] = _parse_grants(grants, f"state.json: users.{uid}")

    # v1 хранил только users; для миграции считаем их всеми управляемыми.
    raw_managed = data.get("managed")
    if raw_managed is None:
        managed = set(users)
    else:
        if not isinstance(raw_managed, list) or not all(
            isinstance(uid, str) and UID_RE.fullmatch(uid)
            for uid in raw_managed
        ):
            raise StarRocksLdapError("state.json: managed must be a list of uids")
        managed = set(raw_managed)

    raw_history = data.get("grantHistory")
    if raw_history is None:
        history = {uid: list(grants) for uid, grants in users.items()}
    else:
        if not isinstance(raw_history, dict):
            raise StarRocksLdapError("state.json: grantHistory must be an object")
        history = {}
        for uid, grants in raw_history.items():
            if not isinstance(uid, str) or not UID_RE.fullmatch(uid):
                raise StarRocksLdapError(
                    f"state.json: invalid uid in grantHistory: {uid!r}"
                )
            history[uid] = _parse_grants(
                grants, f"state.json: grantHistory.{uid}"
            )

    managed |= set(users)
    for uid, grants in users.items():
        held = history.setdefault(uid, [])
        for grant in grants:
            if grant not in held:
                held.append(grant)
    return SyncState(desired=users, managed=managed, grant_history=history)


def _render_grant(grant: str, verb: str, preposition: str, identity: str) -> str:
    match = CATALOG_GRANT_RE.fullmatch(grant)
    if match:
        catalog, privilege = match.groups()
        return (
            f"SET CATALOG {catalog}; "
            f"{verb} {privilege} {preposition} {identity};"
        )
    return f"{verb} {grant} {preposition} {identity};"


def render_sync_sql(
    desired: dict[str, list[str]],
    previous: SyncState,
    user_dn_pattern: str,
) -> tuple[str, str]:
    """Генерирует декларативный идемпотентный SQL и новое состояние.

    SQL самодостаточен: его можно применять повторно и в любом порядке
    относительно обновления ConfigMap. Для активных пользователей он каждый
    раз гарантирует LDAP-аутентификацию и желаемые гранты, отзывает гранты,
    которые когда-либо выдавались, но больше не входят в роль, и удаляет
    ушедших из групп пользователей.
    """
    managed = set(previous.managed) | set(desired)
    history: dict[str, list[str]] = {
        uid: list(grants) for uid, grants in previous.grant_history.items()
    }
    for uid in desired:
        history.setdefault(uid, [])

    statements: list[str] = []
    for uid in sorted(desired):
        identity = f"'{uid}'@'%'"
        dn = user_dn_pattern.replace("${USER}", uid).replace("'", "''")
        current_grants = desired[uid]
        held = history.setdefault(uid, [])
        for grant in current_grants:
            if grant not in held:
                held.append(grant)

        statements.append(
            f"CREATE USER IF NOT EXISTS {identity} "
            f"IDENTIFIED WITH authentication_ldap_simple AS '{dn}';"
        )
        # ALTER гарантирует LDAP-аутентификацию и актуальный DN и для
        # пользователя, существовавшего в StarRocks до включения синхронизации.
        statements.append(
            f"ALTER USER {identity} "
            f"IDENTIFIED WITH authentication_ldap_simple AS '{dn}';"
        )
        for grant in sorted(held):
            if grant not in current_grants:
                statements.append(
                    _render_grant(grant, "REVOKE", "FROM", identity)
                )
        for grant in sorted(current_grants):
            statements.append(_render_grant(grant, "GRANT", "TO", identity))

    for uid in sorted(managed - set(desired)):
        identity = f"'{uid}'@'%'"
        statements.append(f"DROP USER {identity};")

    if statements:
        sql = "\n".join(statements) + "\n"
    else:
        sql = "-- No changes\nSELECT 1;\n"

    state = {
        "version": STATE_VERSION,
        "users": {uid: desired[uid] for uid in sorted(desired)},
        "managed": sorted(managed),
        "grantHistory": {
            uid: sorted(history[uid]) for uid in sorted(history)
        },
    }
    state_json = json.dumps(state, indent=2, sort_keys=True) + "\n"
    return sql, state_json
