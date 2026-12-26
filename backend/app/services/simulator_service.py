"""Single-worker in-process OrderEventBus and deterministic OrderSimulatorService."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order

logger = logging.getLogger(__name__)

ORDER_STATUS_TRANSITIONS: dict[str, str] = {
    "PLACED": "ACCEPTED",
    "ACCEPTED": "PREPARING",
    "PREPARING": "OUT_FOR_DELIVERY",
    "OUT_FOR_DELIVERY": "DELIVERED",
}
CANCELLABLE_STATUSES: frozenset[str] = frozenset({"PLACED", "ACCEPTED"})
ACTIVE_SIMULATOR_STATUSES: tuple[str, ...] = tuple(ORDER_STATUS_TRANSITIONS.keys())


@dataclass(frozen=True)
class OrderTransitionEvent:
    """Published to user-scoped SSE subscribers after DB transaction commits."""

    order_id: uuid.UUID
    user_id: uuid.UUID
    status: str
    eta_minutes: int
    updated_at: datetime
    simulated: bool = True

    def to_sse_dict(self) -> dict[str, Any]:
        return {
            "order_id": str(self.order_id),
            "status": self.status,
            "eta_minutes": self.eta_minutes,
            "updated_at": self.updated_at.isoformat(),
            "simulated": self.simulated,
        }


class OrderEventBus:
    """In-process single-worker pub/sub bus partitioned strictly by ``user_id``.

    Multiple backend workers are unsupported with this MVP event bus (ARCHITECTURE.md §2).
    """

    def __init__(self) -> None:
        self._subscribers: dict[uuid.UUID, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    def subscribe(self, user_id: uuid.UUID) -> asyncio.Queue[dict[str, Any]]:
        """Register an SSE subscriber queue for ``user_id`` only."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers[user_id].add(queue)
        return queue

    def unsubscribe(self, user_id: uuid.UUID, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove an SSE subscriber queue on disconnect."""
        queues = self._subscribers.get(user_id)
        if not queues:
            return
        queues.discard(queue)
        if not queues:
            self._subscribers.pop(user_id, None)

    def publish(self, user_id: uuid.UUID, payload: dict[str, Any]) -> None:
        """Deliver an event strictly to queues belonging to ``user_id``."""
        for queue in list(self._subscribers.get(user_id, ())):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                logger.warning("Dropping SSE event for busy subscriber of user %s", user_id)


class OrderSimulatorService:
    """Deterministic atomic order-status simulator with duplicate-transition prevention."""

    @staticmethod
    async def step_order(
        session: AsyncSession,
        order_id: uuid.UUID,
        *,
        event_bus: OrderEventBus | None = None,
        step_seconds: float = 15.0,
        now: datetime | None = None,
    ) -> OrderTransitionEvent | None:
        """Advance a single active order by one step using atomic optimistic locking.

        Returns ``None`` if the order is missing, terminal (``DELIVERED``/``CANCELLED``),
        or lost a concurrent race (e.g., simultaneous ``cancel_order``), emitting no SSE event.
        """
        current_now = now or datetime.now(UTC)
        row = (
            await session.execute(
                select(Order.id, Order.user_id, Order.status, Order.version, Order.eta_minutes)
                .where(Order.id == order_id)
            )
        ).first()
        if row is None:
            return None

        oid, user_id, current_status, current_version, eta_minutes = row
        next_status = ORDER_STATUS_TRANSITIONS.get(current_status)
        if next_status is None:
            return None

        next_at = (
            None
            if next_status == "DELIVERED"
            else current_now + timedelta(seconds=step_seconds)
        )
        stmt = (
            update(Order)
            .where(
                Order.id == oid,
                Order.status == current_status,
                Order.version == current_version,
            )
            .values(
                status=next_status,
                version=Order.version + 1,
                status_updated_at=current_now,
                next_transition_at=next_at,
            )
            .returning(
                Order.id,
                Order.user_id,
                Order.status,
                Order.eta_minutes,
                Order.status_updated_at,
            )
        )
        updated = (await session.execute(stmt)).first()
        if updated is None:
            await session.rollback()
            return None

        await session.commit()
        event = OrderTransitionEvent(
            order_id=updated[0],
            user_id=updated[1],
            status=updated[2],
            eta_minutes=updated[3],
            updated_at=updated[4],
            simulated=True,
        )
        if event_bus is not None:
            event_bus.publish(event.user_id, event.to_sse_dict())
        return event

    @classmethod
    async def advance_due_orders(
        cls,
        session: AsyncSession,
        *,
        event_bus: OrderEventBus | None = None,
        step_seconds: float = 15.0,
        now: datetime | None = None,
    ) -> list[OrderTransitionEvent]:
        """Advance all orders whose ``next_transition_at <= now`` atomically."""
        current_now = now or datetime.now(UTC)
        due_ids = (
            (
                await session.execute(
                    select(Order.id).where(
                        Order.status.in_(ACTIVE_SIMULATOR_STATUSES),
                        Order.next_transition_at.is_not(None),
                        Order.next_transition_at <= current_now,
                    )
                )
            )
            .scalars()
            .all()
        )
        transitions: list[OrderTransitionEvent] = []
        for oid in due_ids:
            event = await cls.step_order(
                session,
                oid,
                event_bus=event_bus,
                step_seconds=step_seconds,
                now=current_now,
            )
            if event is not None:
                transitions.append(event)
        return transitions
