"""Signing and sealing of the phone API's messages (docs/phone-api.md, "Signed and sealed messages")."""

import base64
import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ENVELOPE_START = b'{"sealed":"'
ENVELOPE_END = b'"}'
BASE64URL = re.compile(r"[A-Za-z0-9_-]*")


@dataclass(frozen=True)
class Keys:
    signing: bytes
    sealing: bytes

    @classmethod
    def from_app_key(cls, app_key: bytes):
        return cls(
            derive(app_key, b"phone-api v1 sign"), derive(app_key, b"phone-api v1 seal")
        )


def derive(app_key, info, length=32):
    return HKDF(hashes.SHA256(), length, b"", info).derive(app_key)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text) -> bytes | None:
    """base64url without padding, or None; only the one canonical spelling of each value."""
    if not isinstance(text, str) or not BASE64URL.fullmatch(text) or len(text) % 4 == 1:
        return None
    data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    return data if b64(data) == text else None


def dumps(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def request_string(method, target, time, nonce, body):
    return f"{method}\n{target}\n{time}\n{nonce}\n{hashlib.sha256(body).hexdigest()}"


def sign(keys: Keys, text: str) -> bytes:
    return hmac.digest(keys.signing, text.encode(), "sha256")


def sign_response(keys: Keys, status, nonce, body) -> str:
    return b64(
        sign(keys, f"response\n{status}\n{nonce}\n{hashlib.sha256(body).hexdigest()}")
    )


def request_aad(method, target, time, nonce) -> bytes:
    return f"request\n{method}\n{target}\n{time}\n{nonce}".encode()


def response_aad(status, nonce) -> bytes:
    return f"response\n{status}\n{nonce}".encode()


def padded(plaintext: bytes) -> bytes:
    """Trailing spaces up to a multiple of 256 bytes, so a sealed size says only roughly how long."""
    return plaintext + b" " * (-len(plaintext) % 256)


def seal(keys: Keys, plaintext: bytes, aad: bytes, nonce: bytes | None = None) -> bytes:
    """The envelope's bytes as sent. nonce is fixed only by the test vector."""
    nonce = os.urandom(12) if nonce is None else nonce
    sealed = nonce + ChaCha20Poly1305(keys.sealing).encrypt(
        nonce, padded(plaintext), aad
    )
    return ENVELOPE_START + b64(sealed).encode() + ENVELOPE_END


def envelope_size(plaintext_length):
    sealed = 12 + plaintext_length + (-plaintext_length % 256) + 16
    return len(ENVELOPE_START) + (4 * sealed + 2) // 3 + len(ENVELOPE_END)


def open_envelope(keys: Keys, body: bytes, aad: bytes) -> bytes | None:
    """The plaintext (still padded) of a body that is exactly {"sealed": "..."} and opens, else None."""
    try:
        envelope = json.loads(body)
    except ValueError, RecursionError:
        return None
    if not isinstance(envelope, dict) or list(envelope) != ["sealed"]:
        return None
    sealed = unb64(envelope["sealed"])
    if sealed is None or len(sealed) < 12 + 16:
        return None
    try:
        return ChaCha20Poly1305(keys.sealing).decrypt(sealed[:12], sealed[12:], aad)
    except InvalidTag:
        return None
