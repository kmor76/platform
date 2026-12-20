from __future__ import annotations

import logging
from dataclasses import dataclass
from urllib.parse import urlparse

from ldap3 import Connection, Server
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

log = logging.getLogger(__name__)

ROLES = ("admin", "member", "consumer")

RESULT_SUCCESS = 0
RESULT_NO_SUCH_OBJECT = 32
RESULT_ALREADY_EXISTS = 68


@dataclass
class LdapClient:
    uri: str
    base_dn: str
    bind_dn: str
    group_ou: str
    password: str
    timeout: float = 10.0
    dry_run: bool = False

    def ensure_groups(self, tenant: str) -> None:
        if self.dry_run:
            log.info(
                "tenant=%s dry-run: would ensure LDAP groups %s",
                tenant,
                ", ".join(f"{tenant}-{role}" for role in ROLES),
            )
            return
        connection = self._connect()
        try:
            for role in ROLES:
                self._ensure_group(connection, tenant, role)
        finally:
            connection.unbind()

    def list_tenant_roles(self, tenant: str) -> dict[str, set[str]]:
        """Возвращает членство пользователей в группах <tenant>-<role>."""
        connection = self._connect()
        try:
            result: dict[str, set[str]] = {}
            for role in ROLES:
                cn = f"{tenant}-{role}"
                connection.search(
                    self.group_ou,
                    f"(cn={escape_filter_chars(cn)})",
                    attributes=["member"],
                    size_limit=1,
                )
                result_code = connection.result.get("result")
                if result_code == RESULT_NO_SUCH_OBJECT:
                    raise RuntimeError(
                        f"LDAP search base does not exist: {self.group_ou}"
                    )
                if result_code not in {RESULT_SUCCESS}:
                    raise RuntimeError(
                        f"LDAP search for {cn} failed: "
                        f"{connection.result.get('description')}"
                    )
                if not connection.entries:
                    log.warning("LDAP group not found: cn=%s,%s", cn, self.group_ou)
                    continue
                for member_dn in self._member_dns(connection.entries[0]):
                    uid = self._uid_from_dn(member_dn)
                    if uid is not None:
                        result.setdefault(uid, set()).add(role)
            return result
        finally:
            connection.unbind()

    @staticmethod
    def _member_dns(entry: object) -> list[str]:
        data = getattr(entry, "entry_attributes_as_dict", None)
        if isinstance(data, dict):
            values = data.get("member") or data.get("Member") or []
            if isinstance(values, (list, tuple)):
                return [str(item) for item in values]
            return [str(values)] if values else []
        try:
            attr = entry["member"]  # type: ignore[index]
        except Exception:  # noqa: BLE001 - разные реализации/mock'и ldap3
            return []
        values = getattr(attr, "values", attr)
        if isinstance(values, (list, tuple)):
            return [str(item) for item in values]
        return [str(values)] if values else []

    @staticmethod
    def _uid_from_dn(dn: str) -> str | None:
        first = dn.split(",", 1)[0].strip()
        attr, sep, value = first.partition("=")
        if not sep or attr.strip().lower() != "uid":
            return None
        uid = value.strip()
        if not uid:
            return None
        # uid в платформе — DNS-label, поэтому простого разбора достаточно.
        return uid

    def _connect(self) -> Connection:
        parsed = urlparse(self.uri)
        if parsed.scheme not in {"ldap", "ldaps"} or not parsed.hostname:
            raise RuntimeError(f"LDAP_URI must be ldap://host[:port], got {self.uri!r}")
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
            # ldap3 передаёт receive_timeout в socket.settimeout(), который
            # требует int (float падает со struct.error).
            receive_timeout=int(self.timeout),
            raise_exceptions=False,
        )
        if not connection.bound:
            raise RuntimeError(
                f"LDAP bind failed for {self.bind_dn}: {connection.result}"
            )
        return connection

    def _ensure_group(self, connection: Connection, tenant: str, role: str) -> None:
        cn = f"{tenant}-{role}"
        dn = f"cn={escape_rdn(cn)},{self.group_ou}"
        search_filter = f"(cn={escape_filter_chars(cn)})"
        connection.search(
            self.group_ou,
            search_filter,
            attributes=["objectClass"],
            size_limit=1,
        )
        result_code = connection.result.get("result")
        if result_code not in {RESULT_SUCCESS}:
            if result_code == RESULT_NO_SUCH_OBJECT:
                raise RuntimeError(
                    f"LDAP search base does not exist: {self.group_ou}"
                )
            raise RuntimeError(
                f"LDAP search for {cn} failed: {connection.result.get('description')}"
            )
        if connection.entries:
            log.info("LDAP group already exists: %s", dn)
            return
        if not connection.add(
            dn,
            ["groupOfNames"],
            {"cn": cn, "member": [self._placeholder_dn()]},
        ):
            if connection.result.get("result") == RESULT_ALREADY_EXISTS:
                log.info("LDAP group already exists (race): %s", dn)
                return
            raise RuntimeError(
                f"LDAP add {dn} failed: {connection.result.get('description')}"
            )
        log.info("LDAP group created: %s", dn)

    def _placeholder_dn(self) -> str:
        # groupOfNames не допускает группу без member. Используем явную
        # техническую заглушку, а не привилегированный cn=admin.
        return f"cn=dummy,{self.base_dn}"
