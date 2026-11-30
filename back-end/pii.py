"""Encryption of customer phone numbers and emails stored for chat orders (customers, orders tables).

Values are Fernet-encrypted with an "enc:" prefix; lookups use an HMAC blind index (phone_key, email_key).
Both keys derive from PII_KEY, which the sales agent also holds to sign customer tokens.
"""
import hashlib
import hmac
import os
import re
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

ENC_PREFIX = "enc:"


class PiiKeyError(RuntimeError):
    """PII_KEY missing or wrong: customer phone/email cannot be encrypted or decrypted."""


def normalize_phone(phone: str) -> str:
    # "+84 912.345.678" -> "0912345678"
    digits = re.sub(r"\D", "", phone)
    return "0" + digits[2:] if digits.startswith("84") and len(digits) in (11, 12) else digits


@lru_cache
def _fernet(key: str) -> Fernet:
    try:
        return Fernet(key)
    except (ValueError, TypeError) as e:
        raise PiiKeyError("PII_KEY is not a valid Fernet key (base64, 32 bytes)") from e


def _key() -> str:
    key = os.getenv("PII_KEY", "")
    if not key:
        raise PiiKeyError("PII_KEY is not set: customer phone/email cannot be encrypted")
    return key


def encrypt(value: str | None) -> str | None:
    if value is None:
        return None
    return ENC_PREFIX + _fernet(_key()).encrypt(value.encode()).decode()


def decrypt(value: str | None) -> str | None:
    # Rows from before encryption have no prefix and are returned as they are
    if not value or not value.startswith(ENC_PREFIX):
        return value
    try:
        return _fernet(_key()).decrypt(value[len(ENC_PREFIX):].encode()).decode()
    except InvalidToken as e:
        raise PiiKeyError("Cannot decrypt: PII_KEY differs from the key used to encrypt") from e


def _blind(value: str) -> str:
    # Fernet output differs every time, so lookups use a keyed HMAC of the value (key separate from the cipher key)
    mac_key = hashlib.sha256(b"phone-sales-blind-index:" + _key().encode()).digest()
    return hmac.new(mac_key, value.encode(), hashlib.sha256).hexdigest()


def phone_key(phone: str) -> str:
    return _blind("phone:" + normalize_phone(phone))


def email_key(email: str | None) -> str | None:
    return _blind("email:" + email.strip().lower()) if email else None
