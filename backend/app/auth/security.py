"""Password hashing and JWT issuing.

Cryptographic notes (see docs/cryptography.md):
  * Passwords are stored as bcrypt hashes with a per-password random salt.
    bcrypt is a deliberately slow, salted adaptive hash - it is a one-way
    function, so the plaintext password is never recoverable from the database.
  * Session tokens are JSON Web Tokens signed with HMAC-SHA256. The signature
    proves the token was issued by this server and has not been altered.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import jwt

from app.config import settings


def hash_password(plain: str) -> str:
    """Return a salted bcrypt hash of `plain`."""
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(plain.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Constant-time verification of a password against its bcrypt hash."""
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def create_access_token(subject: str | int, role: str, extra: dict | None = None) -> str:
    """Issue a signed JWT carrying the user id and role claim."""
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": str(subject),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)).timestamp()),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict | None:
    """Verify the signature and expiry; return the claims or None."""
    try:
        return jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None
