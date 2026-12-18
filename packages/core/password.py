"""口令哈希：PBKDF2-HMAC-SHA256（仅用标准库，不引入额外依赖）。

存储格式：``pbkdf2_sha256$<iterations>$<base64 salt>$<base64 hash>``
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

ALGORITHM = "pbkdf2_sha256"
DEFAULT_ITERATIONS = 240_000


def hash_password(password: str, *, iterations: int = DEFAULT_ITERATIONS) -> str:
    if not password:
        raise ValueError("口令不能为空")
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return (
        f"{ALGORITHM}${iterations}$"
        f"{base64.b64encode(salt).decode('ascii')}$"
        f"{base64.b64encode(digest).decode('ascii')}"
    )


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored:
        return False
    try:
        algorithm, raw_iterations, salt_b64, digest_b64 = stored.split("$", 3)
        if algorithm != ALGORITHM:
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, int(raw_iterations)
        )
    except Exception:  # noqa: BLE001 - 任何格式异常都视为校验失败
        return False
    return hmac.compare_digest(actual, expected)
