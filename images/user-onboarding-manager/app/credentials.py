from __future__ import annotations

import base64
import hashlib
import os
import secrets

PASSWORD_BYTES = 24


def generate_password() -> str:
    # token_urlsafe(24) даёт ~32 символа без пробелов и кавычек; подходит
    # и для LDAP, и для передачи пользователю.
    return secrets.token_urlsafe(PASSWORD_BYTES)


def ssha(password: str, salt: bytes | None = None) -> str:
    """RFC 2307 SSHA: base64(sha1(password + salt) + salt)."""
    salt = salt or os.urandom(8)
    digest = hashlib.sha1(password.encode("utf-8") + salt).digest()
    return "{SSHA}" + base64.b64encode(digest + salt).decode("ascii")
