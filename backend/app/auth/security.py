"""Password hashing and JWT Bearer token utilities."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
from pwdlib import PasswordHash

from app.config import Settings
from app.errors import AuthenticationError

_password_hash = PasswordHash.recommended()


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hash.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against its stored Argon2id hash."""
    try:
        return _password_hash.verify(plain_password, password_hash)
    except Exception:
        return False


def _require_jwt_secret(settings: Settings) -> str:
    secret = (settings.jwt_secret_key or "").strip()
    if not secret:
        raise RuntimeError("JWT_SECRET_KEY must be configured in environment variables.")
    return secret


def create_access_token(
    user_id: uuid.UUID,
    settings: Settings,
    *,
    expires_delta: timedelta | None = None,
) -> str:
    """Issue a signed JWT Bearer token bound to ``user_id``."""
    secret = _require_jwt_secret(settings)
    now = datetime.now(UTC)
    ttl = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.jwt_expire_minutes)
    )
    payload = {
        "sub": str(user_id),
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int((now + ttl).timestamp()),
    }
    return jwt.encode(payload, secret, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str, settings: Settings) -> uuid.UUID:
    """Validate JWT signature/expiry and return the authenticated ``user_id``."""
    secret = _require_jwt_secret(settings)
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthenticationError("Bearer token has expired.", code="TOKEN_EXPIRED") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("Invalid bearer token.", code="INVALID_TOKEN") from exc

    if payload.get("type") != "access":
        raise AuthenticationError("Invalid bearer token type.", code="INVALID_TOKEN")

    raw_sub = payload.get("sub")
    if not isinstance(raw_sub, str):
        raise AuthenticationError("Invalid token subject.", code="INVALID_TOKEN")
    try:
        return uuid.UUID(raw_sub)
    except ValueError as exc:
        raise AuthenticationError("Malformed token subject.", code="INVALID_TOKEN") from exc
