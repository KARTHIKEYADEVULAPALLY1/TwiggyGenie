"""Genie AI orchestrator calling remote Streamable HTTP /mcp with security guardrails."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import httpx2
from fastapi import FastAPI
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import GenieMessage, GenieSession, User
from app.errors import NotFoundError
from app.genie.llm_adapter import (
    LLMAdapter,
    TurnExecutionState,
    create_llm_adapter,
    detect_explicit_profile_change_intent,
    is_explicit_affirmative,
    is_explicit_negative,
)
from app.genie.prompts import build_genie_system_prompt, sanitize_tool_result_for_llm
from app.genie.redaction import redact_secrets, redact_value
from app.genie.token_store import GenieTokenStore

logger = logging.getLogger(__name__)

_CART_MUTATING_TOOLS: frozenset[str] = frozenset(
    {
        "add_to_cart",
        "update_cart_item",
        "remove_from_cart",
        "clear_cart",
        "place_order",
    }
)


@dataclass(frozen=True)
class GenieSSEEvent:
    """Typed SSE event emitted by ``GenieOrchestrator.stream_chat_turn``."""

    event: str
    data: dict[str, Any]

    def encode(self) -> str:
        return f"event: {self.event}\ndata: {json.dumps(self.data, ensure_ascii=False)}\n\n"


def _parse_mcp_call_result(result: Any) -> tuple[bool, dict[str, Any]]:
    if getattr(result, "is_error", False):
        raw_text = ""
        if getattr(result, "content", None):
            raw_text = str(getattr(result.content[0], "text", ""))
        idx = raw_text.find("{")
        if idx >= 0:
            try:
                parsed = json.loads(raw_text[idx:])
                if isinstance(parsed, dict):
                    return False, parsed
            except json.JSONDecodeError:
                pass
        return False, {"error": {"code": "MCP_TOOL_ERROR", "message": raw_text, "details": {}}}

    sc = getattr(result, "structured_content", None)
    if isinstance(sc, dict):
        return True, sc
    if getattr(result, "content", None):
        raw_text = str(getattr(result.content[0], "text", ""))
        try:
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict):
                return True, parsed
        except json.JSONDecodeError:
            return True, {"text": raw_text}
    return True, {}


def _summarize_tool_success(tool_name: str, payload: dict[str, Any]) -> str:
    if tool_name == "search_restaurants":
        return f"Found {payload.get('total_matched', 0)} matching restaurant(s)."
    if tool_name == "search_dishes":
        return f"Found {payload.get('total_matched', 0)} safe matching dish(es)."
    if tool_name == "get_menu":
        dishes = payload.get("dishes") or []
        safe_count = sum(1 for d in dishes if isinstance(d, dict) and d.get("is_safe_for_user"))
        return f"Loaded {len(dishes)} menu dishes ({safe_count} safe for your profile)."
    if tool_name == "add_to_cart":
        if payload.get("status") == "CONFIRM_REPLACE_REQUIRED":
            return (
                f"Cart restaurant conflict: currently at "
                f"{payload.get('current_restaurant_name')}; ask before replacing."
            )
        cart = payload.get("cart") or {}
        return f"Added to cart (subtotal ₹{cart.get('total_amount', 0)})."
    if tool_name in ("update_cart_item", "remove_from_cart", "clear_cart"):
        cart = payload.get("cart") or {}
        return f"Updated cart (subtotal ₹{cart.get('total_amount', 0)})."
    if tool_name == "view_cart":
        items = payload.get("items") or []
        return f"Cart has {len(items)} line(s) (subtotal ₹{payload.get('total_amount', 0)})."
    if tool_name == "preview_order":
        return (
            f"Prepared preview at {payload.get('restaurant_name')}: "
            f"total ₹{payload.get('total_amount')}, ETA {payload.get('eta_minutes')} mins."
        )
    if tool_name == "renew_order_confirmation":
        return f"Issued high-value renewed confirmation for ₹{payload.get('total_amount')}."
    if tool_name == "place_order":
        return (
            f"Order {payload.get('order_id')} placed (status={payload.get('status')}, "
            f"total ₹{payload.get('total_amount')})."
        )
    if tool_name == "track_order":
        return f"Order {payload.get('order_id')} status is {payload.get('status')}."
    if tool_name == "cancel_order":
        return f"Order {payload.get('order_id')} cancelled."
    if tool_name in ("get_profile", "update_profile"):
        return f"Loaded/updated profile ({payload.get('diet')}, {payload.get('city')})."
    return f"Completed {tool_name}."


class GenieOrchestrator:
    """Authenticates against /mcp and coordinates streaming LLM + guardrails."""

    def __init__(
        self,
        *,
        fastapi_app: FastAPI,
        token_store: GenieTokenStore,
        settings: Settings,
        adapter: LLMAdapter | None = None,
        mcp_url: str = "http://genie-internal/mcp",
    ) -> None:
        self.fastapi_app = fastapi_app
        self.token_store = token_store
        self.settings = settings
        self.adapter = adapter or create_llm_adapter(settings)
        self.mcp_url = mcp_url

    @staticmethod
    async def resolve_or_create_session(
        db_session: AsyncSession,
        user_id: uuid.UUID,
        session_id: uuid.UUID | None,
    ) -> GenieSession:
        """Verify session ownership or create a fresh user-owned ``GenieSession``."""
        if session_id is not None:
            existing = (
                await db_session.execute(
                    select(GenieSession).where(
                        GenieSession.id == session_id,
                        GenieSession.user_id == user_id,
                    )
                )
            ).scalar_one_or_none()
            if existing is None:
                raise NotFoundError(
                    "Genie session not found.",
                    code="GENIE_SESSION_NOT_FOUND",
                    details={"session_id": str(session_id)},
                )
            return existing

        genie_session = GenieSession(
            id=uuid.uuid4(),
            user_id=user_id,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
        )
        db_session.add(genie_session)
        await db_session.commit()
        return genie_session

    @staticmethod
    async def list_history(
        db_session: AsyncSession,
        user_id: uuid.UUID,
        *,
        limit: int = 20,
    ) -> list[tuple[GenieSession, list[GenieMessage]]]:
        """Load ordered redacted sessions + messages belonging strictly to ``user_id``."""
        sessions = list(
            (
                await db_session.execute(
                    select(GenieSession)
                    .where(GenieSession.user_id == user_id)
                    .order_by(GenieSession.updated_at.desc())
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if not sessions:
            return []

        sids = [s.id for s in sessions]
        msgs = list(
            (
                await db_session.execute(
                    select(GenieMessage)
                    .join(
                        GenieSession,
                        GenieMessage.session_id == GenieSession.id,
                    )
                    .where(
                        GenieSession.user_id == user_id,
                        GenieMessage.user_id == user_id,
                        GenieMessage.session_id.in_(sids),
                    )
                    .order_by(GenieMessage.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        by_sid: dict[uuid.UUID, list[GenieMessage]] = {sid: [] for sid in sids}
        for msg in msgs:
            by_sid.setdefault(msg.session_id, []).append(msg)
        return [(s, by_sid.get(s.id, [])) for s in sessions]

    async def stream_chat_turn(
        self,
        *,
        db_session: AsyncSession,
        user: User,
        bearer_token: str,
        genie_session: GenieSession,
        user_message: str,
        now_provider: Callable[[], datetime] | None = None,
    ) -> AsyncIterator[GenieSSEEvent]:
        """Execute one serialized, guarded Genie chat turn over Streamable HTTP ``/mcp``."""
        current_now = now_provider() if now_provider else datetime.now(UTC)
        sid = genie_session.id
        extra_secrets: set[str] = {bearer_token}
        if self.settings.llm_api_key:
            extra_secrets.add(self.settings.llm_api_key)
        if self.settings.jwt_secret_key:
            extra_secrets.add(self.settings.jwt_secret_key)

        async with self.token_store.acquire_session_lock(user.id, sid):
            extra_secrets.update(self.token_store.known_secrets(user.id, sid))

            # Load recent persisted messages (already redacted) for multi-turn memory.
            prior_msgs = list(
                (
                    await db_session.execute(
                        select(GenieMessage)
                        .where(
                            GenieMessage.session_id == sid,
                            GenieMessage.user_id == user.id,
                        )
                        .order_by(GenieMessage.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )

            def _scrub(val: Any) -> Any:
                return redact_value(val, extra_secrets=tuple(extra_secrets))

            def _scrub_text(txt: str) -> str:
                return redact_secrets(txt, extra_secrets=tuple(extra_secrets))

            yield GenieSSEEvent(event="session", data={"session_id": str(sid)})

            # Open authenticated Streamable HTTP client against /mcp (no direct service shortcuts).
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=self.fastapi_app),
                base_url="http://genie-internal",
                headers={"Authorization": f"Bearer {bearer_token}"},
            ) as mcp_http:
                async with streamable_http_client(
                    self.mcp_url,
                    http_client=mcp_http,
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as mcp:
                        await mcp.initialize()
                        tool_list_res = await mcp.list_tools()
                        mcp_tools_schema = [
                            {
                                "name": t.name,
                                "description": t.description or "",
                                "inputSchema": t.input_schema,
                            }
                            for t in tool_list_res.tools
                        ]

                        # Always retrieve persisted preferences & current cart via MCP tools.
                        ok_p, user_profile = _parse_mcp_call_result(
                            await mcp.call_tool("get_profile", {})
                        )
                        if not ok_p:
                            user_profile = {
                                "diet": user.diet,
                                "allergens": list(user.allergens),
                                "city": user.city,
                                "budget": user.budget,
                                "delivery_address": user.delivery_address,
                            }
                        ok_c, current_cart = _parse_mcp_call_result(
                            await mcp.call_tool("view_cart", {})
                        )
                        if not ok_c:
                            current_cart = {"items": [], "total_amount": 0}

                        # Advance confirmation UX flags ONLY on separate affirmative turns.
                        prior_had_unplaced_preview = any(
                            any(
                                t.get("tool_name") == "preview_order"
                                and t.get("status") == "succeeded"
                                for t in (m.tool_traces or [])
                            )
                            for m in prior_msgs
                        ) and not any(
                            any(
                                t.get("tool_name") == "place_order"
                                and t.get("status") == "succeeded"
                                for t in (m.tool_traces or [])
                            )
                            for m in prior_msgs
                        )
                        tok_state = self.token_store.get_state(user.id, sid, now=current_now)
                        missing_or_expired = (
                            prior_had_unplaced_preview
                            and (tok_state is None or not tok_state.has_active_preview(current_now))
                        )

                        if tok_state is not None and tok_state.has_active_preview(current_now):
                            if is_explicit_affirmative(user_message):
                                if not tok_state.preview_approved:
                                    self.token_store.mark_preview_approved(
                                        user.id, sid, now=current_now
                                    )
                                elif (
                                    tok_state.requires_additional_confirmation
                                    and tok_state.high_value_prompted
                                    and not tok_state.high_value_approved
                                ):
                                    self.token_store.mark_high_value_approved(
                                        user.id, sid, now=current_now
                                    )
                            elif is_explicit_negative(user_message):
                                self.token_store.clear_tokens(user.id, sid)
                                tok_state = None

                        pending_replace = self.token_store.get_pending_cart_replace(user.id, sid)
                        if pending_replace and is_explicit_negative(user_message):
                            self.token_store.clear_pending_cart_replace(user.id, sid)
                            pending_replace = None

                        tok_state = self.token_store.get_state(user.id, sid, now=current_now)
                        pending_prof = self.token_store.get_pending_profile_update(user.id, sid)
                        if pending_prof and not is_explicit_affirmative(user_message):
                            # Clear stale pending profile change on any non-confirming turn.
                            self.token_store.clear_pending_profile_update(user.id, sid)
                            pending_prof = None
                        turn_state = TurnExecutionState(
                            user_profile=user_profile,
                            current_cart=current_cart,
                            has_active_preview=bool(
                                tok_state and tok_state.has_active_preview(current_now)
                            ),
                            preview_summary=(
                                tok_state.preview_summary if tok_state else None
                            ),
                            requires_additional_confirmation=bool(
                                tok_state and tok_state.requires_additional_confirmation
                            ),
                            preview_approved=bool(tok_state and tok_state.preview_approved),
                            high_value_prompted=bool(tok_state and tok_state.high_value_prompted),
                            high_value_approved=bool(tok_state and tok_state.high_value_approved),
                            pending_profile_update=pending_prof,
                            missing_or_expired_confirmation=missing_or_expired,
                            replace_cart_candidate_dish_id=(
                                pending_replace.get("dish_id") if pending_replace else None
                            ),
                            replace_cart_candidate_qty=(
                                int(pending_replace.get("quantity", 1))
                                if pending_replace
                                else 1
                            ),
                        )

                        llm_messages: list[dict[str, Any]] = [
                            {"role": m.role, "content": m.content}
                            for m in prior_msgs[-10:]
                        ]
                        llm_messages.append({"role": "user", "content": user_message})

                        system_prompt = build_genie_system_prompt(user_profile)
                        collected_text_parts: list[str] = []
                        collected_traces: list[dict[str, Any]] = []
                        preview_issued_this_turn = False
                        explicit_user_prof_intent = detect_explicit_profile_change_intent(
                            user_message
                        )

                        # Emit high_value confirmation event cleanly when first asking separately.
                        if (
                            tok_state is not None
                            and tok_state.has_active_preview(current_now)
                            and tok_state.requires_additional_confirmation
                            and tok_state.preview_approved
                            and not tok_state.high_value_prompted
                            and is_explicit_affirmative(user_message)
                        ):
                            self.token_store.mark_high_value_prompted(
                                user.id, sid, now=current_now
                            )
                            yield GenieSSEEvent(
                                event="confirmation_required",
                                data={
                                    "kind": "high_value_above_2000",
                                    "total_amount": tok_state.total_amount,
                                    "message": (
                                        f"Total ₹{tok_state.total_amount} exceeds ₹2,000. "
                                        "Separate explicit approval required."
                                    ),
                                },
                            )

                        for _step in range(8):
                            step_calls = []
                            async for ev in self.adapter.stream_turn(
                                messages=llm_messages,
                                tools=mcp_tools_schema,
                                system_prompt=system_prompt,
                                turn_state=turn_state,
                            ):
                                if ev.type == "text_delta" and ev.delta:
                                    safe_delta = _scrub_text(ev.delta)
                                    collected_text_parts.append(safe_delta)
                                    yield GenieSSEEvent(
                                        event="delta",
                                        data={"content": safe_delta},
                                    )
                                elif ev.type == "tool_calls":
                                    step_calls.extend(ev.tool_calls)

                            if not step_calls:
                                break

                            for call in step_calls:
                                tool_name = call.name
                                call_args = dict(call.arguments or {})
                                yield GenieSSEEvent(
                                    event="tool_start",
                                    data={
                                        "tool_name": tool_name,
                                        "status": "running",
                                        "arguments": _scrub(call_args),
                                    },
                                )

                                # Guardrail 1: Strict profile-update guard against prompt injections
                                if tool_name == "update_profile":
                                    confirmed_pending = (
                                        self.token_store.get_pending_profile_update(user.id, sid)
                                    )
                                    if confirmed_pending and is_explicit_affirmative(user_message):
                                        call_args = dict(confirmed_pending)
                                        self.token_store.clear_pending_profile_update(user.id, sid)
                                    elif explicit_user_prof_intent is not None:
                                        self.token_store.set_pending_profile_update(
                                            user.id, sid, explicit_user_prof_intent
                                        )
                                        trace_entry = {
                                            "tool_name": tool_name,
                                            "status": "failed",
                                            "summary": (
                                                "Profile update staged for explicit user "
                                                "confirmation."
                                            ),
                                        }
                                        collected_traces.append(trace_entry)
                                        yield GenieSSEEvent(
                                            event="confirmation_required",
                                            data={
                                                "kind": "profile_change",
                                                "proposed_changes": explicit_user_prof_intent,
                                                "message": (
                                                    "Please confirm these exact profile updates."
                                                ),
                                            },
                                        )
                                        msg_stage = (
                                            "I can update your profile with: "
                                            f"`{json.dumps(explicit_user_prof_intent)}`. "
                                            "Please reply **yes** or **confirm** to apply "
                                            "these exact changes."
                                        )
                                        collected_text_parts.append(msg_stage)
                                        yield GenieSSEEvent(
                                            event="delta",
                                            data={"content": msg_stage},
                                        )
                                        llm_messages.append(
                                            {
                                                "role": "tool",
                                                "tool_call_id": call.id,
                                                "name": tool_name,
                                                "content_json": {
                                                    "status": "CONFIRMATION_REQUIRED",
                                                    "proposed_changes": explicit_user_prof_intent,
                                                },
                                            }
                                        )
                                        # Stop loop so user explicitly confirms in next turn.
                                        step_calls = []
                                        break
                                    else:
                                        err_payload = {
                                            "error": {
                                                "code": "PROFILE_UPDATE_BLOCKED",
                                                "message": (
                                                    "Blocked update_profile: requires explicit "
                                                    "user-originated request and user confirmation."
                                                ),
                                            }
                                        }
                                        collected_traces.append(
                                            {
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": "PROFILE_UPDATE_BLOCKED",
                                                "summary": err_payload["error"]["message"],
                                            }
                                        )
                                        yield GenieSSEEvent(
                                            event="tool_error",
                                            data={
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": "PROFILE_UPDATE_BLOCKED",
                                                "summary": err_payload["error"]["message"],
                                            },
                                        )
                                        llm_messages.append(
                                            {
                                                "role": "tool",
                                                "tool_call_id": call.id,
                                                "name": tool_name,
                                                "content_json": err_payload,
                                            }
                                        )
                                        continue

                                # Guardrail 2: Enforce 4-step preview & >₹2,000 approval gates
                                # and inject raw tokens solely from protected GenieTokenStore.
                                if tool_name == "renew_order_confirmation":
                                    st = self.token_store.get_state(user.id, sid, now=current_now)
                                    if (
                                        preview_issued_this_turn
                                        or st is None
                                        or not st.has_active_preview(current_now)
                                        or not st.high_value_approved
                                    ):
                                        err_payload = {
                                            "error": {
                                                "code": "HIGH_VALUE_CONFIRMATION_REQUIRED",
                                                "message": (
                                                    "Separate explicit user approval is required "
                                                    "after preview before renewing confirmation."
                                                ),
                                            }
                                        }
                                        collected_traces.append(
                                            {
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": "HIGH_VALUE_CONFIRMATION_REQUIRED",
                                                "summary": err_payload["error"]["message"],
                                            }
                                        )
                                        yield GenieSSEEvent(
                                            event="tool_error",
                                            data={
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": "HIGH_VALUE_CONFIRMATION_REQUIRED",
                                                "summary": err_payload["error"]["message"],
                                            },
                                        )
                                        llm_messages.append(
                                            {
                                                "role": "tool",
                                                "tool_call_id": call.id,
                                                "name": tool_name,
                                                "content_json": err_payload,
                                            }
                                        )
                                        continue
                                    call_args = {"confirmation_token": st.preview_token}

                                if tool_name == "place_order":
                                    st = self.token_store.get_state(user.id, sid, now=current_now)
                                    if (
                                        preview_issued_this_turn
                                        or st is None
                                        or not st.has_active_preview(current_now)
                                        or not st.preview_approved
                                    ):
                                        code = (
                                            "PREVIEW_APPROVAL_REQUIRED"
                                            if preview_issued_this_turn
                                            else "CONFIRMATION_MISSING_OR_EXPIRED"
                                        )
                                        err_msg = (
                                            "You must display the preview and wait for explicit "
                                            "user approval before placing an order."
                                            if preview_issued_this_turn
                                            else "No active unexpired confirmation token exists. "
                                            "Please preview your order again."
                                        )
                                        err_payload = {"error": {"code": code, "message": err_msg}}
                                        collected_traces.append(
                                            {
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": code,
                                                "summary": err_msg,
                                            }
                                        )
                                        yield GenieSSEEvent(
                                            event="tool_error",
                                            data={
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": code,
                                                "summary": err_msg,
                                            },
                                        )
                                        llm_messages.append(
                                            {
                                                "role": "tool",
                                                "tool_call_id": call.id,
                                                "name": tool_name,
                                                "content_json": err_payload,
                                            }
                                        )
                                        continue
                                    if st.requires_additional_confirmation and (
                                        not st.high_value_approved
                                        or not st.has_active_renewed(current_now)
                                    ):
                                        err_msg = (
                                            f"Orders above ₹2,000 (₹{st.total_amount}) require "
                                            "separate approval and renew_order_confirmation first."
                                        )
                                        err_payload = {
                                            "error": {
                                                "code": "RENEWED_CONFIRMATION_REQUIRED",
                                                "message": err_msg,
                                            }
                                        }
                                        collected_traces.append(
                                            {
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": "RENEWED_CONFIRMATION_REQUIRED",
                                                "summary": err_msg,
                                            }
                                        )
                                        yield GenieSSEEvent(
                                            event="tool_error",
                                            data={
                                                "tool_name": tool_name,
                                                "status": "failed",
                                                "code": "RENEWED_CONFIRMATION_REQUIRED",
                                                "summary": err_msg,
                                            },
                                        )
                                        llm_messages.append(
                                            {
                                                "role": "tool",
                                                "tool_call_id": call.id,
                                                "name": tool_name,
                                                "content_json": err_payload,
                                            }
                                        )
                                        continue
                                    call_args = {"confirmation_token": st.preview_token}
                                    if st.requires_additional_confirmation:
                                        call_args["renewed_confirmation_token"] = st.renewed_token

                                # Invoke actual /mcp tool over Streamable HTTP
                                raw_mcp_res = await mcp.call_tool(tool_name, call_args)
                                ok, res_payload = _parse_mcp_call_result(raw_mcp_res)

                                if not ok:
                                    err_obj = res_payload.get("error") or {}
                                    err_code = str(err_obj.get("code") or "TOOL_ERROR")
                                    if err_code in (
                                        "CONFIRMATION_INVALIDATED",
                                        "CONFIRMATION_EXPIRED",
                                        "CONFIRMATION_ALREADY_USED",
                                    ):
                                        self.token_store.clear_tokens(user.id, sid)
                                        turn_state.has_active_preview = False
                                    redacted_err = _scrub(res_payload)
                                    summary = _scrub_text(
                                        str(err_obj.get("message") or f"{tool_name} failed")
                                    )
                                    collected_traces.append(
                                        {
                                            "tool_name": tool_name,
                                            "status": "failed",
                                            "code": err_code,
                                            "summary": summary,
                                        }
                                    )
                                    yield GenieSSEEvent(
                                        event="tool_error",
                                        data={
                                            "tool_name": tool_name,
                                            "status": "failed",
                                            "code": err_code,
                                            "summary": summary,
                                        },
                                    )
                                    llm_messages.append(
                                        {
                                            "role": "tool",
                                            "tool_call_id": call.id,
                                            "name": tool_name,
                                            "content_json": redacted_err,
                                        }
                                    )
                                    continue

                                # Intercept and isolate raw confirmation tokens in GenieTokenStore.
                                if tool_name == "preview_order":
                                    raw_tok = str(res_payload.get("confirmation_token") or "")
                                    if raw_tok:
                                        extra_secrets.add(raw_tok)
                                        exp_dt = datetime.fromisoformat(
                                            str(res_payload["expires_at"])
                                        )
                                        preview_summary = _scrub(
                                            {
                                                "restaurant_id": res_payload.get("restaurant_id"),
                                                "restaurant_name": res_payload.get(
                                                    "restaurant_name"
                                                ),
                                                "delivery_address": res_payload.get(
                                                    "delivery_address"
                                                ),
                                                "items": res_payload.get("items", []),
                                                "total_amount": res_payload.get("total_amount"),
                                                "eta_minutes": res_payload.get("eta_minutes"),
                                                "requires_additional_confirmation": res_payload.get(
                                                    "requires_additional_confirmation", False
                                                ),
                                            }
                                        )
                                        self.token_store.save_preview(
                                            user.id,
                                            sid,
                                            preview_token=raw_tok,
                                            expires_at=exp_dt,
                                            total_amount=int(res_payload["total_amount"]),
                                            requires_additional_confirmation=bool(
                                                res_payload.get(
                                                    "requires_additional_confirmation", False
                                                )
                                            ),
                                            summary=preview_summary,
                                        )
                                        preview_issued_this_turn = True
                                        turn_state.has_active_preview = True
                                        turn_state.preview_summary = preview_summary
                                        turn_state.requires_additional_confirmation = bool(
                                            res_payload.get(
                                                "requires_additional_confirmation", False
                                            )
                                        )
                                        yield GenieSSEEvent(
                                            event="confirmation_required",
                                            data={
                                                "kind": "preview",
                                                **preview_summary,
                                            },
                                        )

                                if tool_name == "renew_order_confirmation":
                                    raw_r_tok = str(
                                        res_payload.get("renewed_confirmation_token") or ""
                                    )
                                    if raw_r_tok:
                                        extra_secrets.add(raw_r_tok)
                                        exp_r = datetime.fromisoformat(
                                            str(res_payload["expires_at"])
                                        )
                                        self.token_store.save_renewed(
                                            user.id,
                                            sid,
                                            renewed_token=raw_r_tok,
                                            expires_at=exp_r,
                                            now=current_now,
                                        )

                                if tool_name == "add_to_cart":
                                    if res_payload.get("status") == "CONFIRM_REPLACE_REQUIRED":
                                        self.token_store.set_pending_cart_replace(
                                            user.id,
                                            sid,
                                            {
                                                "dish_id": call_args.get("dish_id"),
                                                "quantity": call_args.get("quantity", 1),
                                            },
                                        )
                                    elif res_payload.get("status") == "ADDED":
                                        self.token_store.clear_pending_cart_replace(user.id, sid)

                                if tool_name in _CART_MUTATING_TOOLS:
                                    if (
                                        tool_name == "place_order"
                                        or res_payload.get("previous_confirmations_invalidated")
                                        or res_payload.get("status") == "ADDED"
                                    ):
                                        self.token_store.clear_tokens(user.id, sid)
                                        turn_state.has_active_preview = False
                                    _, synced_cart = _parse_mcp_call_result(
                                        await mcp.call_tool("view_cart", {})
                                    )
                                    turn_state.current_cart = synced_cart
                                    yield GenieSSEEvent(
                                        event="cart_sync",
                                        data=_scrub(synced_cart),
                                    )

                                if tool_name == "update_profile" and res_payload.get(
                                    "confirmations_invalidated"
                                ):
                                    self.token_store.clear_tokens(user.id, sid)
                                    turn_state.has_active_preview = False

                                summary_txt = _scrub_text(
                                    _summarize_tool_success(tool_name, res_payload)
                                )
                                llm_safe_payload = sanitize_tool_result_for_llm(
                                    tool_name,
                                    res_payload,
                                    extra_secrets=tuple(extra_secrets),
                                )
                                trace_data = {
                                    "tool_name": tool_name,
                                    "status": "succeeded",
                                    "summary": summary_txt,
                                    "data": _scrub(res_payload),
                                }
                                collected_traces.append(
                                    {
                                        "tool_name": tool_name,
                                        "status": "succeeded",
                                        "summary": summary_txt,
                                    }
                                )
                                yield GenieSSEEvent(event="tool_result", data=trace_data)
                                llm_messages.append(
                                    {
                                        "role": "tool",
                                        "tool_call_id": call.id,
                                        "name": tool_name,
                                        "content_json": llm_safe_payload,
                                    }
                                )
                            if not step_calls:
                                break

            final_assistant_text = _scrub_text("".join(collected_text_parts).strip())
            if not final_assistant_text:
                final_assistant_text = "How can I help with your order?"

            # Persist redacted user & assistant messages with zero raw tokens/secrets.
            now_persist = now_provider() if now_provider else datetime.now(UTC)
            db_session.add(
                GenieMessage(
                    id=uuid.uuid4(),
                    session_id=sid,
                    user_id=user.id,
                    role="user",
                    content=_scrub_text(user_message),
                    tool_traces=[],
                    created_at=now_persist,
                )
            )
            db_session.add(
                GenieMessage(
                    id=uuid.uuid4(),
                    session_id=sid,
                    user_id=user.id,
                    role="assistant",
                    content=final_assistant_text,
                    tool_traces=_scrub(collected_traces),
                    created_at=now_persist,
                )
            )
            genie_session.updated_at = now_persist
            await db_session.commit()

            yield GenieSSEEvent(
                event="done",
                data={"session_id": str(sid), "finish_reason": "completed"},
            )
