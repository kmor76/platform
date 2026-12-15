from __future__ import annotations

import logging
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlparse

from ldap3 import MODIFY_ADD, MODIFY_DELETE, MODIFY_REPLACE, Connection, Server
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

from .credentials import ssha

log = logging.getLogger(__name__)

RESULT_SUCCESS = 0
RESULT_NO_SUCH_OBJECT = 32
RESULT_ALREADY_EXISTS = 68
RESULT_NO_SUCH_ATTRIBUTE = 16
RESULT_OBJECT_CLASS_VIOLATION = 65

MANAGED_GROUP_RE = re.compile(r"^(.+)-(admin|member|consumer)$")
GLOBAL_GROUPS = frozenset({"platform-admin"})


class LdapError(RuntimeError):
    """Ошибка работы с каталогом."""


@dataclass
class LdapClient:
    uri: str
    base_dn: str
    bind_dn: str
    user_ou: str
    group_ou: str
    password: str
    timeout: float = 10.0
    dry_run: bool = False

    def user_dn(self, uid: str) -> str:
        return f"uid={escape_rdn(uid)},{self.user_ou}"

    def user_exists(self, uid: str) -> bool:
        connection = self._connect()
        try:
            return self._search_user(connection, uid) is not None
        finally:
            connection.unbind()

    def ensure_user(
        self,
        uid: str,
        cn: str,
        sn: str,
        email: str,
        password: str,
        update_password: bool,
    ) -> str:
        if self.dry_run:
            log.info("dry-run: would ensure LDAP user %s", uid)
            return self.user_dn(uid)

        connection = self._connect()
        try:
            dn = self.user_dn(uid)
            existing = self._search_user(connection, uid)
            if existing is not None:
                attributes: dict[str, list[str]] = {
                    "cn": [cn],
                    "sn": [sn],
                }
                if email:
                    attributes["mail"] = [email]
                self._modify(connection, dn, attributes)
                # Пользователь мог быть ранее disabled (pwdAccountLockedTime).
                # Снимаем блокировку, если ppolicy включён; иначе игнорируем.
                connection.modify(
                    dn,
                    {"pwdAccountLockedTime": [(MODIFY_DELETE, [])]},
                )
                if update_password:
                    self._set_password(connection, dn, password)
                log.info("LDAP user already exists: %s", dn)
                return dn

            attributes = {
                "uid": [uid],
                "cn": [cn],
                "sn": [sn],
                "userPassword": [ssha(password)],
            }
            if email:
                attributes["mail"] = [email]
            if not connection.add(dn, ["inetOrgPerson"], attributes):
                if connection.result.get("result") == RESULT_ALREADY_EXISTS:
                    log.info("LDAP user already exists (race): %s", dn)
                    return dn
                raise LdapError(
                    f"LDAP add {dn} failed: {connection.result.get('description')}"
                )
            log.info("LDAP user created: %s", dn)
            return dn
        finally:
            connection.unbind()

    def ensure_managed_memberships(
        self, uid: str, desired: set[str]
    ) -> tuple[set[str], set[str]]:
        """Приводит членство в группах тенантов к desired.

        Возвращает (added, removed). Глобальная platform-admin не трогается.
        """
        if self.dry_run:
            log.info(
                "dry-run: would set LDAP memberships uid=%s groups=%s",
                uid,
                sorted(desired),
            )
            return set(), set()

        connection = self._connect()
        try:
            user_dn = self.user_dn(uid)
            groups = self._list_groups(connection)
            by_name = {name: members for name, members in groups}
            missing = desired - by_name.keys()
            if missing:
                raise LdapError(
                    "LDAP groups do not exist: "
                    f"{', '.join(sorted(missing))}; "
                    "tenant onboarding is not ready"
                )
            added: set[str] = set()
            removed: set[str] = set()

            for name, members in by_name.items():
                if name in GLOBAL_GROUPS or not MANAGED_GROUP_RE.fullmatch(name):
                    continue
                self._sync_group_membership(
                    connection,
                    name,
                    members,
                    user_dn,
                    name in desired,
                    added,
                    removed,
                )

            return added, removed
        finally:
            connection.unbind()

    def _sync_group_membership(
        self,
        connection: Connection,
        name: str,
        members: list[str],
        user_dn: str,
        wanted: bool,
        added: set[str],
        removed: set[str],
    ) -> None:
        """Добавляет/убирает пользователя и обслуживает технические заглушки.

        groupOfNames не допускает пустую группу, поэтому у группы без
        реальных участников остаётся cn=dummy. Старый placeholder cn=admin
        (до 0.2.1) заменяется на dummy или удаляется.
        """
        placeholder = self._placeholder_dn()
        legacy = self._legacy_placeholder_dn()
        current = list(members)
        present = user_dn in current
        others = [
            member
            for member in current
            if member not in {user_dn, placeholder, legacy}
        ]

        if wanted:
            if not present:
                self._add_member(connection, name, user_dn)
                current.append(user_dn)
                added.add(name)
            # Реальный участник уже есть — заглушки не нужны.
            for stub in (legacy, placeholder):
                if stub in current:
                    self._remove_member(connection, name, stub)
                    current.remove(stub)
            return

        if present:
            if not others and placeholder not in current:
                self._add_member(connection, name, placeholder)
                current.append(placeholder)
            self._remove_member(connection, name, user_dn)
            current.remove(user_dn)
            removed.add(name)

        if legacy in current:
            if not others and placeholder not in current:
                self._add_member(connection, name, placeholder)
                current.append(placeholder)
            self._remove_member(connection, name, legacy)
            current.remove(legacy)

        # Если в группе остались реальные пользователи, dummy не оставляем.
        if placeholder in current and others:
            self._remove_member(connection, name, placeholder)
            current.remove(placeholder)

    def disable_user(self, uid: str) -> None:
        if self.dry_run:
            log.info("dry-run: would disable LDAP user %s", uid)
            return
        self.ensure_managed_memberships(uid, set())
        connection = self._connect()
        try:
            dn = self.user_dn(uid)
            if self._search_user(connection, uid) is None:
                return
            # ppolicy: блокировка входа без удаления записи.
            if connection.modify(
                dn, {"pwdAccountLockedTime": [(MODIFY_REPLACE, ["000001010000Z"])]}
            ):
                log.info("LDAP user locked: %s", dn)
                return
            # Если ppolicy не включён, делаем пароль неизвестным. Это
            # гарантирует невозможность входа; вернуть доступ можно только
            # новым паролем.
            log.warning(
                "LDAP ppolicy lock failed for %s (%s); rotating to unknown password",
                dn,
                connection.result.get("description"),
            )
            self._set_password(connection, dn, secrets.token_urlsafe(32))
        finally:
            connection.unbind()

    def delete_user(self, uid: str) -> None:
        if self.dry_run:
            log.info("dry-run: would delete LDAP user %s", uid)
            return
        self.ensure_managed_memberships(uid, set())
        connection = self._connect()
        try:
            dn = self.user_dn(uid)
            if self._search_user(connection, uid) is None:
                return
            if not connection.delete(dn):
                code = connection.result.get("result")
                if code != RESULT_NO_SUCH_OBJECT:
                    raise LdapError(
                        f"LDAP delete {dn} failed: "
                        f"{connection.result.get('description')}"
                    )
            log.info("LDAP user deleted: %s", dn)
        finally:
            connection.unbind()

    # --- internals ----------------------------------------------------------
    def _connect(self) -> Connection:
        parsed = urlparse(self.uri)
        if parsed.scheme not in {"ldap", "ldaps"} or not parsed.hostname:
            raise LdapError(f"LDAP_URI must be ldap://host[:port], got {self.uri!r}")
        use_ssl = parsed.scheme == "ldaps"
        server = Server(
            parsed.hostname,
            port=parsed.port or (636 if use_ssl else 389),
            use_ssl=use_ssl,
            get_info=None,
        )
        connection = Connection(
            server,
            user=self.bind_dn,
            password=self.password,
            auto_bind=True,
            receive_timeout=int(self.timeout),
            raise_exceptions=False,
        )
        if not connection.bound:
            raise LdapError(
                f"LDAP bind failed for {self.bind_dn}: {connection.result}"
            )
        return connection

    def _search_user(self, connection: Connection, uid: str) -> str | None:
        connection.search(
            self.user_ou,
            f"(uid={escape_filter_chars(uid)})",
            attributes=["uid"],
            size_limit=1,
        )
        code = connection.result.get("result")
        if code not in {RESULT_SUCCESS}:
            if code == RESULT_NO_SUCH_OBJECT:
                raise LdapError(f"LDAP user base does not exist: {self.user_ou}")
            raise LdapError(
                f"LDAP search uid={uid} failed: "
                f"{connection.result.get('description')}"
            )
        if not connection.entries:
            return None
        return connection.entries[0].entry_dn

    def _list_groups(self, connection: Connection) -> list[tuple[str, list[str]]]:
        groups: list[tuple[str, list[str]]] = []
        results = connection.extend.standard.paged_search(
            search_base=self.group_ou,
            search_filter="(objectClass=groupOfNames)",
            attributes=["cn", "member"],
            paged_size=500,
            generator=True,
        )
        for item in results:
            if item.get("type") != "searchResEntry":
                continue
            attrs = item.get("attributes") or {}
            name = attrs.get("cn")
            if isinstance(name, list):
                name = name[0] if name else ""
            if not name:
                continue
            members = attrs.get("member") or []
            if isinstance(members, str):
                members = [members]
            groups.append((str(name), [str(m) for m in members]))
        return groups

    def _add_member(self, connection: Connection, group: str, member_dn: str) -> None:
        dn = f"cn={escape_rdn(group)},{self.group_ou}"
        if not connection.modify(dn, {"member": [(MODIFY_ADD, [member_dn])]}):
            code = connection.result.get("result")
            if code == 20:  # attributeOrValueExists
                return
            raise LdapError(
                f"LDAP add member {member_dn} to {dn} failed: "
                f"{connection.result.get('description')}"
            )
        log.info("LDAP member added: %s -> %s", member_dn, dn)

    def _remove_member(
        self, connection: Connection, group: str, member_dn: str
    ) -> None:
        dn = f"cn={escape_rdn(group)},{self.group_ou}"
        if not connection.modify(dn, {"member": [(MODIFY_DELETE, [member_dn])]}):
            code = connection.result.get("result")
            if code == 16:  # noSuchAttribute
                return
            raise LdapError(
                f"LDAP remove member {member_dn} from {dn} failed: "
                f"{connection.result.get('description')}"
            )
        log.info("LDAP member removed: %s <- %s", member_dn, dn)

    def _modify(
        self, connection: Connection, dn: str, attributes: dict[str, list[str]]
    ) -> None:
        changes = {
            key: [(MODIFY_REPLACE, values)] for key, values in attributes.items()
        }
        if not connection.modify(dn, changes):
            raise LdapError(
                f"LDAP modify {dn} failed: "
                f"{connection.result.get('description')}"
            )

    def _set_password(self, connection: Connection, dn: str, password: str) -> None:
        if not connection.modify(
            dn, {"userPassword": [(MODIFY_REPLACE, [ssha(password)])]}
        ):
            raise LdapError(
                f"LDAP set password {dn} failed: "
                f"{connection.result.get('description')}"
            )
        log.info("LDAP password updated: %s", dn)

    def _placeholder_dn(self) -> str:
        return f"cn=dummy,{self.base_dn}"

    def _legacy_placeholder_dn(self) -> str:
        # До 0.2.1 tenant-группы создавались с cn=admin в member.
        return f"cn=admin,{self.base_dn}"
