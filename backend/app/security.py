"""Authentication primitives: password hashing and JWT bearer tokens.

Password hashing reuses :mod:`jobradar.users` (stdlib ``pbkdf2_hmac``) so there
is one implementation for both the CLI dashboard and the platform backend.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt

from app.config import get_settings
from jobradar.users import hash_password, verify_password

__all__ = [
    "create_access_token",
    "decode_token",
    "hash_password",
    "verify_password",
]


def create_access_token(subject: str, *, minutes: int | None = None) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "iat": int(now.timestamp()),
        "exp": int(
            (now + timedelta(minutes=minutes or settings.jwt_expire_minutes)).timestamp()
        ),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token(token: str) -> str | None:
    """Return the user id encoded in ``token``, or ``None`` if invalid/expired."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token, settings.jwt_secret, algorithms=[settings.jwt_algorithm]
        )
    except jwt.PyJWTError:
        return None
    subject = payload.get("sub")
    return str(subject) if subject else None
