"""Authenticated order preview, renewal, placement, tracking, cancellation, and SSE routes."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    CartLineResponse,
    OrderItemResponse,
    OrderListResponse,
    OrderResponse,
    PlaceOrderRequest,
    PreviewOrderResponse,
    RenewConfirmationRequest,
    RenewConfirmationResponse,
)
from app.auth.dependencies import get_current_user, get_runtime_settings
from app.config import Settings
from app.db.models import User
from app.db.session import get_db_session
from app.services.confirmation_service import ConfirmationService
from app.services.order_service import OrderService, OrderView
from app.services.simulator_service import OrderEventBus

router = APIRouter(prefix="/api/orders", tags=["orders"])


def get_order_event_bus(request: Request) -> OrderEventBus:
    """Return process-wide single-worker ``OrderEventBus`` from FastAPI app state."""
    bus = getattr(request.app.state, "order_event_bus", None)
    if not isinstance(bus, OrderEventBus):
        bus = OrderEventBus()
        request.app.state.order_event_bus = bus
    return bus


def _to_order_response(view: OrderView) -> OrderResponse:
    return OrderResponse(
        order_id=view.order_id,
        restaurant_id=view.restaurant_id,
        status=view.status,  # type: ignore[arg-type]
        total_amount=view.total_amount,
        prep_minutes=view.prep_minutes,
        eta_minutes=view.eta_minutes,
        delivery_address=view.delivery_address,
        items=[
            OrderItemResponse(
                dish_id=item.dish_id,
                dish_name=item.dish_name,
                unit_price=item.unit_price,
                prep_minutes=item.prep_minutes,
                quantity=item.quantity,
            )
            for item in view.items
        ],
        status_updated_at=view.status_updated_at,
        created_at=view.created_at,
        is_simulated_tracking=view.is_simulated_tracking,
    )


@router.post("/preview", response_model=PreviewOrderResponse)
async def preview_my_order(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> PreviewOrderResponse:
    """Generate a 10-min TTL, single-use, user- and cart-bound PREVIEW confirmation."""
    result = await ConfirmationService.preview_order(session, current_user, settings=settings)
    return PreviewOrderResponse(
        confirmation_token=result.confirmation_token,
        expires_at=result.expires_at,
        restaurant_id=result.restaurant_id,
        restaurant_name=result.restaurant_name,
        delivery_address=result.delivery_address,
        items=[
            CartLineResponse(
                dish_id=line.dish_id,
                name=line.name,
                unit_price=line.unit_price,
                prep_minutes=line.prep_minutes,
                quantity=line.quantity,
                line_total=line.line_total,
            )
            for line in result.items
        ],
        total_amount=result.total_amount,
        max_prep_minutes=result.max_prep_minutes,
        eta_minutes=result.eta_minutes,
        requires_additional_confirmation=result.requires_additional_confirmation,
    )


@router.post("/renew-confirmation", response_model=RenewConfirmationResponse)
async def renew_my_order_confirmation(
    payload: RenewConfirmationRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> RenewConfirmationResponse:
    """Generate a separate RENEWED_HIGH_VALUE confirmation for orders above ₹2,000."""
    result = await ConfirmationService.renew_order_confirmation(
        session,
        current_user,
        confirmation_token=payload.confirmation_token,
        settings=settings,
    )
    return RenewConfirmationResponse(
        renewed_confirmation_token=result.renewed_confirmation_token,
        expires_at=result.expires_at,
        total_amount=result.total_amount,
        parent_confirmation_valid=result.parent_confirmation_valid,
    )


@router.post("", response_model=OrderResponse, status_code=status.HTTP_201_CREATED)
async def place_my_order(
    payload: PlaceOrderRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
    event_bus: Annotated[OrderEventBus, Depends(get_order_event_bus)],
) -> OrderResponse:
    """Revalidate all constraints and place an order consuming valid confirmations."""
    view = await OrderService.place_order(
        session,
        current_user,
        confirmation_token=payload.confirmation_token,
        renewed_confirmation_token=payload.renewed_confirmation_token,
        settings=settings,
        event_bus=event_bus,
    )
    return _to_order_response(view)


@router.get("", response_model=OrderListResponse)
async def list_my_orders(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderListResponse:
    """List orders belonging strictly to the authenticated user."""
    orders = await OrderService.list_orders(session, current_user.id)
    return OrderListResponse(orders=[_to_order_response(o) for o in orders])


@router.get("/events")
async def stream_my_order_events(
    request: Request,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    event_bus: Annotated[OrderEventBus, Depends(get_order_event_bus)],
    keepalive_seconds: float = 15.0,
    max_events: int | None = None,
) -> StreamingResponse:
    """Authenticated user-scoped SSE stream for simulated live order updates."""
    initial_orders = await OrderService.list_orders(session, current_user.id)
    snapshot_payload = {
        "orders": [_to_order_response(o).model_dump(mode="json") for o in initial_orders],
        "simulated": True,
    }
    queue = event_bus.subscribe(current_user.id)

    async def _event_stream() -> AsyncIterator[str]:
        sent_events = 0
        try:
            yield f"event: snapshot\ndata: {json.dumps(snapshot_payload)}\n\n"
            sent_events += 1
            while max_events is None or sent_events < max_events:
                if await request.is_disconnected():
                    break
                try:
                    event_data = await asyncio.wait_for(queue.get(), timeout=keepalive_seconds)
                    yield f"event: order_status\ndata: {json.dumps(event_data)}\n\n"
                    sent_events += 1
                except TimeoutError:
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            event_bus.unsubscribe(current_user.id, queue)

    return StreamingResponse(
        _event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{order_id}", response_model=OrderResponse)
async def track_my_order(
    order_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> OrderResponse:
    """Track a single order belonging to the authenticated user."""
    view = await OrderService.track_order(session, current_user.id, order_id)
    return _to_order_response(view)


@router.post("/{order_id}/cancel", response_model=OrderResponse)
async def cancel_my_order(
    order_id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    event_bus: Annotated[OrderEventBus, Depends(get_order_event_bus)],
) -> OrderResponse:
    """Atomically cancel an owned order in ``PLACED`` or ``ACCEPTED`` status."""
    view = await OrderService.cancel_order(
        session,
        current_user.id,
        order_id,
        event_bus=event_bus,
    )
    return _to_order_response(view)
