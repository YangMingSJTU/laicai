"""One fixed, bounded password verifier; no configuration, database or logging IO."""

import hashlib
import hmac
import re
import secrets

_FORMAT = re.compile(r"scrypt\$v1\$([0-9a-f]{32})\$([0-9a-f]{128})\Z", re.ASCII)


def password_bytes(password: str) -> bytes:
    try:
        raw = password.encode("utf-8", errors="strict")
    except (AttributeError, UnicodeError):
        raise ValueError("ACCESS_PASSWORD_INVALID") from None
    if not 14 <= len(raw) <= 256:
        raise ValueError("ACCESS_PASSWORD_INVALID")
    return raw


def valid_verifier(value: str) -> bool:
    return type(value) is str and _FORMAT.fullmatch(value) is not None


def _derive(password: bytes, salt: bytes) -> bytes:
    return hashlib.scrypt(
        password, salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024 * 1024, dklen=64
    )


def hash_password(password: str) -> str:
    raw = password_bytes(password)
    salt = secrets.token_bytes(16)
    return f"scrypt$v1${salt.hex()}${_derive(raw, salt).hex()}"


def verify_password(password: str, verifier: str) -> bool:
    if not valid_verifier(verifier):
        raise ValueError("ACCESS_CONFIGURATION_INVALID")
    try:
        raw = password_bytes(password)
    except ValueError:
        return False
    match = _FORMAT.fullmatch(verifier)
    return hmac.compare_digest(_derive(raw, bytes.fromhex(match[1])), bytes.fromhex(match[2]))
