import base64
import hashlib
from typing import Optional


def _xor_bytes(key: bytes, data: bytes) -> bytes:
    key_repeated = (key * (len(data) // len(key) + 1))[:len(data)]
    return bytes(a ^ b for a, b in zip(data, key_repeated))


def _get_key(secret: str) -> bytes:
    return hashlib.sha256(secret.encode("utf-8")).digest()


def encrypt_api_key(plain: str, secret: str) -> str:
    if not plain:
        return plain
    key = _get_key(secret)
    cipher = _xor_bytes(key, plain.encode("utf-8"))
    return "enc_v1:" + base64.b64encode(cipher).decode("ascii")


def decrypt_api_key(stored: Optional[str], secret: str) -> Optional[str]:
    if not stored:
        return stored
    if not stored.startswith("enc_v1:"):
        return stored
    try:
        cipher = base64.b64decode(stored[7:].encode("ascii"))
        key = _get_key(secret)
        return _xor_bytes(key, cipher).decode("utf-8")
    except Exception:
        return stored
