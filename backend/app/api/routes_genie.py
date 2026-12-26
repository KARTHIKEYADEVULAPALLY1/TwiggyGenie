"""Authenticated Genie SSE streaming chat and redacted history routes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    GenieChatRequest,
    GenieHistoryResponse,
    GenieMessageResponse,
    GenieSessionHistoryResponse,
)
from app.auth.dependencies import enforce_rate_limit, get_current_user, get_runtime_settings
from app.config import Settings
from app.db.models import User
from app.db.session import get_db_session
from app.genie.orchestrator import GenieOrchestrator
from app.genie.redaction import redact_secrets, redact_value
from app.genie.token_store import GenieTokenStore

router = APIRouter(prefix="/api/genie", tags=["genie"])

_bearer_scheme = HTTPBearer(auto_error=False)


def get_genie_token_store(request: Request) -> GenieTokenStore:
    """Return process-wide single-worker ``GenieTokenStore`` from app state."""
    store = getattr(request.app.state, "genie_token_store", None)
    if not isinstance(store, GenieTokenStore):
        store = GenieTokenStore()
        request.app.state.genie_token_store = store
    return store


@router.post(
    "/chat/stream",
    dependencies=[Depends(enforce_rate_limit("genie_chat"))],
)
async def stream_genie_chat(
    payload: GenieChatRequest,
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
    token_store: Annotated[GenieTokenStore, Depends(get_genie_token_store)],
) -> StreamingResponse:
    """Stream Genie responses, redacted tool traces, and cart sync via SSE."""
    bearer_token = credentials.credentials if credentials else ""
    adapter = getattr(request.app.state, "genie_llm_adapter_override", None)
    orchestrator = GenieOrchestrator(
        fastapi_app=request.app,
        token_store=token_store,
        settings=settings,
        adapter=adapter,
    )
    genie_session = await orchestrator.resolve_or_create_session(
        session,
        current_user.id,
        payload.session_id,
    )

    async def _sse_generator() -> AsyncIterator[str]:
        async for ev in orchestrator.stream_chat_turn(
            db_session=session,
            user=current_user,
            bearer_token=bearer_token,
            genie_session=genie_session,
            user_message=payload.message,
        ):
            if await request.is_disconnected():
                break
            yield ev.encode()

    return StreamingResponse(
        _sse_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/history", response_model=GenieHistoryResponse)
async def get_my_genie_history(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> GenieHistoryResponse:
    """Return authenticated user's Genie sessions and redacted chat/tool-trace history."""
    history = await GenieOrchestrator.list_history(session, current_user.id)
    return GenieHistoryResponse(
        sessions=[
            GenieSessionHistoryResponse(
                session_id=gs.id,
                created_at=gs.created_at,
                updated_at=gs.updated_at,
                messages=[
                    GenieMessageResponse(
                        id=msg.id,
                        role=msg.role,  # type: ignore[arg-type]
                        content=redact_secrets(msg.content),
                        tool_traces=redact_value(list(msg.tool_traces or [])),
                        created_at=msg.created_at,
                    )
                    for msg in msgs
                ],
            )
            for gs, msgs in history
        ]
    )
