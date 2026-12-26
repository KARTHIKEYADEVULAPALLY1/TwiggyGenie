"""ASGI Bearer authentication middleware and per-request context isolation for /mcp."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from starlette.types import ASGIApp, Receive, Scope, Send

from app.auth.security import decode_access_token
from app.config import Settings, get_settings
from app.db.models import User
from app.db.session import get_session_factory
from app.errors import AuthenticationError, DomainError
from app.services.simulator_service import OrderEventBus

SessionFactory = Callable[[], Any]


@dataclass(frozen=True)
class MCPRequestContext:
    """Per-request authenticated execution context bound via ContextVar."""

    user_id: uuid.UUID
    settings: Settings
    session_factory: SessionFactory
    event_bus: OrderEventBus | None = None


_mcp_context_var: ContextVar[MCPRequestContext | None] = ContextVar(
    "twiggy_mcp_request_context",
    default=None,
)


def get_mcp_context() -> MCPRequestContext:
    """Return the authenticated per-request MCP context, failing closed if missing."""
    ctx = _mcp_context_var.get()
    if ctx is None:
        raise AuthenticationError(
            "MCP request context is missing authenticated user identity.",
            code="UNAUTHORIZED",
        )
    return ctx


def set_mcp_context(ctx: MCPRequestContext) -> Token[MCPRequestContext | None]:
    """Bind ``ctx`` into the current async task context."""
    return _mcp_context_var.set(ctx)


def reset_mcp_context(token: Token[MCPRequestContext | None]) -> None:
    """Restore previous MCP request context after tool/request execution."""
    _mcp_context_var.reset(token)


@asynccontextmanager
async def mcp_open_session(ctx: MCPRequestContext):
    """Open an AsyncSession from either an async_sessionmaker or a test session factory."""
    maybe_cm = ctx.session_factory()
    if hasattr(maybe_cm, "__aenter__"):
        async with maybe_cm as session:
            yield session
        return
    yield maybe_cm


def _extract_bearer_token(headers: list[tuple[bytes, bytes]]) -> str | None:
    for raw_name, raw_value in headers:
        if raw_name.lower() == b"authorization":
            value = raw_value.decode("latin-1").strip()
            parts = value.split(None, 1)
            if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
                return parts[1].strip()
            return None
    return None


def _extract_header(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    target = name.lower()
    for raw_name, raw_value in headers:
        if raw_name.lower() == target:
            return raw_value.decode("latin-1").strip()
    return None


async def _send_json_error(
    send: Send,
    *,
    status_code: int,
    code: str,
    message: str,
) -> None:
    body = json.dumps({"error": {"code": code, "message": message, "details": {}}}).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"www-authenticate", b"Bearer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class MCPBearerAuthMiddleware:
    """ASGI Bearer authentication wrapper isolating every ``/mcp`` request by ``user_id``."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        app_state_getter: Callable[[], Any],
    ) -> None:
        self.app = app
        self._app_state_getter = app_state_getter
        self._session_owners: dict[str, uuid.UUID] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers: list[tuple[bytes, bytes]] = list(scope.get("headers") or ())
        token = _extract_bearer_token(headers)
        if not token:
            await _send_json_error(
                send,
                status_code=401,
                code="MISSING_BEARER_TOKEN",
                message="Authentication required. Provide a valid Bearer token.",
            )
            return

        app_state = self._app_state_getter()
        settings: Settings = getattr(app_state, "settings", None) or get_settings()

        try:
            user_id = decode_access_token(token, settings)
        except DomainError as exc:
            await _send_json_error(
                send,
                status_code=exc.status_code,
                code=exc.code,
                message=exc.message,
            )
            return

        session_factory: SessionFactory | None = (
            getattr(app_state, "mcp_session_factory", None) or get_session_factory()
        )
        if session_factory is None:
            await _send_json_error(
                send,
                status_code=503,
                code="DATABASE_NOT_CONFIGURED",
                message="Database session factory is not configured.",
            )
            return

        # Verify the token's user exists in persistence on every HTTP request.
        ctx = MCPRequestContext(
            user_id=user_id,
            settings=settings,
            session_factory=session_factory,
            event_bus=getattr(app_state, "order_event_bus", None),
        )
        async with mcp_open_session(ctx) as db_session:
            user_row = (
                await db_session.execute(select(User).where(User.id == user_id))
            ).scalar_one_or_none()
        if user_row is None:
            await _send_json_error(
                send,
                status_code=401,
                code="INVALID_TOKEN",
                message="Authenticated user not found.",
            )
            return

        # Enforce strict cross-user isolation on stateful MCP session IDs when used.
        mcp_session_id = _extract_header(headers, b"mcp-session-id")
        if mcp_session_id:
            owner = self._session_owners.get(mcp_session_id)
            if owner is not None and owner != user_id:
                await _send_json_error(
                    send,
                    status_code=403,
                    code="MCP_SESSION_FORBIDDEN",
                    message="MCP session belongs to another authenticated user.",
                )
                return

        async def _send_with_session_binding(message: dict[str, Any]) -> None:
            if message.get("type") == "http.response.start":
                resp_headers = list(message.get("headers") or ())
                new_sid = _extract_header(resp_headers, b"mcp-session-id")
                if new_sid:
                    self._session_owners[new_sid] = user_id
                if scope.get("method") == "DELETE" and mcp_session_id:
                    self._session_owners.pop(mcp_session_id, None)
            await send(message)

        ctx_token = set_mcp_context(ctx)
        try:
            await self.app(scope, receive, _send_with_session_binding)
        finally:
            reset_mcp_context(ctx_token)
