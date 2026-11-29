"""Password hashing, session tokens and roles.

Deliberately free of web and database imports so it can be tested on its own.
Hashing uses scrypt from the Python standard library (no extra dependency).
"""
import base64
import hashlib
import hmac
import os
import time
import uuid

import jwt

ROLES = ("uploader", "reviewer", "admin")  # lowest to highest
_RANK = {r: i for i, r in enumerate(ROLES)}

MIN_PASSWORD = 8
MAX_PASSWORD = 128  # stops absurdly long inputs being used to burn CPU

# scrypt cost. N=2^15, r=8, p=3 is an OWASP-listed combination. Tunable by env;
# the parameters are stored inside each hash, so changing them never breaks old hashes.
_N = int(os.environ.get("PAYWATCH_SCRYPT_N", 2**15))
_R = int(os.environ.get("PAYWATCH_SCRYPT_R", 8))
_P = int(os.environ.get("PAYWATCH_SCRYPT_P", 3))
_MAXMEM = 256 * 1024 * 1024


def role_at_least(role: str, minimum: str) -> bool:
    """True if `role` is the same as or higher than `minimum`. Unknown roles get nothing."""
    if role not in _RANK or minimum not in _RANK:
        return False
    return _RANK[role] >= _RANK[minimum]


def validate_password(pw: str) -> str | None:
    """Return an error message, or None if the password is acceptable."""
    if len(pw) < MIN_PASSWORD:
        return f"Password must be at least {MIN_PASSWORD} characters"
    if len(pw) > MAX_PASSWORD:
        return f"Password must be at most {MAX_PASSWORD} characters"
    return None


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    dk = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=_N, r=_R, p=_P, dklen=32, maxmem=_MAXMEM)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(dk)}"


def verify_password(pw: str, stored: str) -> bool:
    """Constant-time check. Any malformed stored hash simply fails."""
    try:
        scheme, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        if len(pw) > MAX_PASSWORD:
            return False
        dk = hashlib.scrypt(
            pw.encode("utf-8"), salt=salt, n=int(n), r=int(r), p=int(p), dklen=len(expected), maxmem=_MAXMEM
        )
        return hmac.compare_digest(dk, expected)
    except (ValueError, TypeError):
        return False


_dummy: str | None = None


def dummy_hash() -> str:
    """A real hash of a throwaway value. Used so that logging in with an unknown
    email takes as long as a wrong password, which hides which emails exist."""
    global _dummy
    if _dummy is None:
        _dummy = hash_password(uuid.uuid4().hex)
    return _dummy


# ---- session tokens ------------------------------------------------------

def create_token(user_id: int, secret: str, ttl_minutes: int) -> str:
    now = time.time()  # fractional `iat`, so "issued before the logout" is exact and a fresh cookie is never older than it
    payload = {"sub": str(user_id), "iat": now, "exp": int(now) + ttl_minutes * 60, "jti": uuid.uuid4().hex}
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_claims(token: str, secret: str) -> dict | None:
    """Return the token's claims, or None for anything invalid, expired or tampered with."""
    try:
        data = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
        int(data["sub"])
        return data
    except (jwt.PyJWTError, ValueError, KeyError):
        return None


def decode_token(token: str, secret: str) -> int | None:
    """Return the user id, or None for anything invalid, expired or tampered with."""
    data = decode_claims(token, secret)
    return int(data["sub"]) if data else None
