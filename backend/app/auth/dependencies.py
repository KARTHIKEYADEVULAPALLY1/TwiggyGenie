"""FastAPI authentication and settings dependencies."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.rate_limit import ProcessLocalRateLimiter, extract_client_ip
from app.auth.security import decode_access_token
from app.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_db_session
from app.errors import AuthenticationError

_bearer_scheme = HTTPBearer(auto_error=False)


def get_runtime_settings(request: Request) -> Settings:
    """Resolve app-scoped Settings if attached, falling back to cached env settings."""
    app_settings = getattr(request.app.state, "settings", None)
    if isinstance(app_settings, Settings):
        return app_settings
    return get_settings()


async def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> User:
    """Authenticate Bearer JWT and load the owning ``User`` row from PostgreSQL."""
    if credentials is None or credentials.scheme.lower() != "bearer" or not credentials.credentials:
        raise AuthenticationError(
            "Authentication required. Provide a valid Bearer token.",
            code="MISSING_BEARER_TOKEN",
        )

    user_id = decode_access_token(credentials.credentials, settings)
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise AuthenticationError("Authenticated user not found.", code="INVALID_TOKEN")
    return user


def enforce_rate_limit(bucket: str):
    """Return a FastAPI dependency enforcing process-local rate limits on ``bucket``."""

    def _dependency(request: Request) -> None:
        limiter: ProcessLocalRateLimiter | None = getattr(request.app.state, "rate_limiter", None)
        if limiter is not None:
            limiter.check(bucket, extract_client_ip(request))

    return _dependency
