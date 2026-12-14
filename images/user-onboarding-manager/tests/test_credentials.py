import base64
import hashlib

from app.credentials import generate_password, ssha


def test_generated_password_is_long_and_unique():
    first = generate_password()
    second = generate_password()
    assert first != second
    assert len(first) >= 24


def test_ssha_is_verifiable():
    password = "s3cret"
    encoded = ssha(password, salt=b"12345678")

    assert encoded.startswith("{SSHA}")
    raw = base64.b64decode(encoded[len("{SSHA}") :])
    digest, salt = raw[:20], raw[20:]
    assert salt == b"12345678"
    assert digest == hashlib.sha1(password.encode() + salt).digest()
