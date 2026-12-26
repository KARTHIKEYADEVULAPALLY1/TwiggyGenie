"""Order placement, tracking, and atomic cancellation service (Phase 5)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Cart, CartItem, Order, OrderConfirmation, OrderItem, User
from app.errors import ConflictError, DomainValidationError, NotFoundError
from app.services.confirmation_service import (
    hash_confirmation_token,
    revalidate_live_cart_and_profile,
)
from app.services.simulator_service import (
    CANCELLABLE_STATUSES,
    OrderEventBus,
    OrderTransitionEvent,
)


@dataclass(frozen=True)
class OrderItemView:
    """Persisted order line-item snapshot."""

    dish_id: str
    dish_name: str
    unit_price: int
    prep_minutes: int
    quantity: int


@dataclass(frozen=True)
class OrderView:
    """User-scoped order representation."""

    order_id: uuid.UUID
    user_id: uuid.UUID
    restaurant_id: str
    status: str
    total_amount: int
    prep_minutes: int
    eta_minutes: int
    delivery_address: str | None
    items: list[OrderItemView]
    status_updated_at: datetime
    created_at: datetime
    is_simulated_tracking: bool = True


class OrderService:
    """Order placement, tracking, and cancellation with strict per-user isolation."""

    @staticmethod
    def _validate_confirmation_row(
        conf: OrderConfirmation | None,
        *,
        expected_type: str,
        expected_cart_hash: str,
        expected_profile_hash: str,
        expected_total: int,
        current_now: datetime,
        parent_id: uuid.UUID | None = None,
    ) -> OrderConfirmation:
        if conf is None or conf.confirmation_type != expected_type:
            code = (
                "RENEWED_CONFIRMATION_REQUIRED"
                if expected_type == "RENEWED_HIGH_VALUE"
                else "CONFIRMATION_INVALID"
            )
            raise DomainValidationError(
                f"Valid {expected_type} confirmation token is required.",
                code=code,
            )
        if conf.invalidated_at is not None:
            raise ConflictError(
                "Confirmation token was invalidated due to a cart or profile change.",
                code="CONFIRMATION_INVALIDATED",
                details={"reason": conf.invalidation_reason},
            )
        if conf.consumed_at is not None:
            raise ConflictError(
                "Confirmation token has already been used.",
                code="CONFIRMATION_ALREADY_USED",
            )
        if conf.expires_at <= current_now:
            raise DomainValidationError(
                "Confirmation token has expired. Please preview your order again.",
                code="CONFIRMATION_EXPIRED",
            )
        if (
            conf.cart_hash != expected_cart_hash
            or conf.profile_hash != expected_profile_hash
            or conf.total_amount != expected_total
        ):
            raise ConflictError(
                "Cart, delivery address, or profile changed since preview.",
                code="CONFIRMATION_MISMATCH",
            )
        if parent_id is not None and conf.parent_confirmation_id != parent_id:
            raise ConflictError(
                "Renewed confirmation does not match the supplied preview confirmation.",
                code="CONFIRMATION_MISMATCH",
            )
        return conf

    @classmethod
    async def place_order(
        cls,
        session: AsyncSession,
        user: User,
        *,
        confirmation_token: str,
        renewed_confirmation_token: str | None = None,
        settings: Settings | None = None,
        event_bus: OrderEventBus | None = None,
        now: datetime | None = None,
    ) -> OrderView:
        """Revalidate all safety, cart, address, price, and confirmation checks and place order."""
        if not confirmation_token or not confirmation_token.strip():
            raise DomainValidationError(
                "A valid confirmation_token from preview_order is required.",
                code="CONFIRMATION_REQUIRED",
            )

        current_now = now or datetime.now(UTC)
        threshold = settings.high_value_threshold_inr if settings else 2000
        step_seconds = settings.order_simulator_step_seconds if settings else 15.0

        # 1. Immediate backend revalidation of cart, restaurant is_open, diet, allergens, prices.
        state = await revalidate_live_cart_and_profile(session, user, settings)

        # 2. Lock and validate PREVIEW confirmation.
        preview_stmt = (
            select(OrderConfirmation)
            .where(
                OrderConfirmation.token_hash == hash_confirmation_token(confirmation_token),
                OrderConfirmation.user_id == user.id,
            )
            .with_for_update()
        )
        preview = cls._validate_confirmation_row(
            (await session.execute(preview_stmt)).scalar_one_or_none(),
            expected_type="PREVIEW",
            expected_cart_hash=state.cart_hash,
            expected_profile_hash=state.profile_hash,
            expected_total=state.total_amount,
            current_now=current_now,
        )

        # 3. For total > ₹2,000, lock and validate RENEWED_HIGH_VALUE confirmation too.
        renewed: OrderConfirmation | None = None
        if state.total_amount > threshold:
            if not renewed_confirmation_token or not renewed_confirmation_token.strip():
                raise DomainValidationError(
                    f"Orders above ₹{threshold} require renewed confirmation via "
                    "renew_order_confirmation.",
                    code="RENEWED_CONFIRMATION_REQUIRED",
                    details={"total_amount": state.total_amount, "threshold_inr": threshold},
                )
            renewed_stmt = (
                select(OrderConfirmation)
                .where(
                    OrderConfirmation.token_hash
                    == hash_confirmation_token(renewed_confirmation_token),
                    OrderConfirmation.user_id == user.id,
                )
                .with_for_update()
            )
            renewed = cls._validate_confirmation_row(
                (await session.execute(renewed_stmt)).scalar_one_or_none(),
                expected_type="RENEWED_HIGH_VALUE",
                expected_cart_hash=state.cart_hash,
                expected_profile_hash=state.profile_hash,
                expected_total=state.total_amount,
                current_now=current_now,
                parent_id=preview.id,
            )

        # 4. Atomically consume both tokens, create PLACED order, snapshot address, and clear cart.
        preview.consumed_at = current_now
        if renewed is not None:
            renewed.consumed_at = current_now

        order = Order(
            id=uuid.uuid4(),
            user_id=user.id,
            restaurant_id=state.restaurant.id,
            status="PLACED",
            version=1,
            total_amount=state.total_amount,
            prep_minutes=state.max_prep_minutes,
            eta_minutes=state.eta_minutes,
            delivery_address=preview.delivery_address,
            delivery_lat=preview.delivery_lat,
            delivery_lng=preview.delivery_lng,
            preview_confirmation_id=preview.id,
            renewed_confirmation_id=renewed.id if renewed is not None else None,
            status_updated_at=current_now,
            next_transition_at=current_now + timedelta(seconds=step_seconds),
            created_at=current_now,
        )
        session.add(order)
        await session.flush()

        order_items = [
            OrderItem(
                id=uuid.uuid4(),
                order_id=order.id,
                dish_id=line.dish_id,
                dish_name=line.name,
                unit_price=line.unit_price,
                prep_minutes=line.prep_minutes,
                quantity=line.quantity,
            )
            for line in state.lines
        ]
        session.add_all(order_items)

        owned_cart_ids = select(Cart.id).where(Cart.id == state.cart.id, Cart.user_id == user.id)
        await session.execute(delete(CartItem).where(CartItem.cart_id.in_(owned_cart_ids)))
        state.cart.restaurant_id = None
        state.cart.version += 1

        await session.commit()

        if event_bus is not None:
            event_bus.publish(
                user.id,
                OrderTransitionEvent(
                    order_id=order.id,
                    user_id=user.id,
                    status=order.status,
                    eta_minutes=order.eta_minutes,
                    updated_at=order.status_updated_at,
                    simulated=True,
                ).to_sse_dict(),
            )

        return OrderView(
            order_id=order.id,
            user_id=order.user_id,
            restaurant_id=order.restaurant_id,
            status=order.status,
            total_amount=order.total_amount,
            prep_minutes=order.prep_minutes,
            eta_minutes=order.eta_minutes,
            delivery_address=order.delivery_address,
            items=[
                OrderItemView(
                    dish_id=item.dish_id,
                    dish_name=item.dish_name,
                    unit_price=item.unit_price,
                    prep_minutes=item.prep_minutes,
                    quantity=item.quantity,
                )
                for item in order_items
            ],
            status_updated_at=order.status_updated_at,
            created_at=order.created_at,
        )

    @staticmethod
    async def _load_order_items_owned(
        session: AsyncSession,
        user_id: uuid.UUID,
        order_id: uuid.UUID,
    ) -> list[OrderItem]:
        """Enforce parent-join ownership verification ``order_items -> orders.user_id``."""
        stmt = (
            select(OrderItem)
            .join(Order, OrderItem.order_id == Order.id)
            .where(Order.id == order_id, Order.user_id == user_id)
            .order_by(OrderItem.dish_id.asc())
        )
        return list((await session.execute(stmt)).scalars().all())

    @classmethod
    async def track_order(
        cls,
        session: AsyncSession,
        user_id: uuid.UUID,
        order_id: uuid.UUID,
    ) -> OrderView:
        """Fetch an order and its line items scoped strictly to ``user_id``."""
        order = (
            await session.execute(
                select(Order).where(Order.id == order_id, Order.user_id == user_id)
            )
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError(
                f"Order '{order_id}' not found.",
                code="ORDER_NOT_FOUND",
                details={"order_id": str(order_id)},
            )
        items = await cls._load_order_items_owned(session, user_id, order.id)
        return OrderView(
            order_id=order.id,
            user_id=order.user_id,
            restaurant_id=order.restaurant_id,
            status=order.status,
            total_amount=order.total_amount,
            prep_minutes=order.prep_minutes,
            eta_minutes=order.eta_minutes,
            delivery_address=order.delivery_address,
            items=[
                OrderItemView(
                    dish_id=item.dish_id,
                    dish_name=item.dish_name,
                    unit_price=item.unit_price,
                    prep_minutes=item.prep_minutes,
                    quantity=item.quantity,
                )
                for item in items
            ],
            status_updated_at=order.status_updated_at,
            created_at=order.created_at,
        )

    @classmethod
    async def list_orders(cls, session: AsyncSession, user_id: uuid.UUID) -> list[OrderView]:
        """List all orders belonging strictly to ``user_id`` (newest first)."""
        orders = list(
            (
                await session.execute(
                    select(Order)
                    .where(Order.user_id == user_id)
                    .order_by(Order.created_at.desc())
                )
            )
            .scalars()
            .all()
        )
        if not orders:
            return []

        order_ids = [o.id for o in orders]
        all_items = list(
            (
                await session.execute(
                    select(OrderItem)
                    .join(Order, OrderItem.order_id == Order.id)
                    .where(Order.user_id == user_id, OrderItem.order_id.in_(order_ids))
                    .order_by(OrderItem.dish_id.asc())
                )
            )
            .scalars()
            .all()
        )
        items_by_order: dict[uuid.UUID, list[OrderItem]] = {oid: [] for oid in order_ids}
        for item in all_items:
            items_by_order.setdefault(item.order_id, []).append(item)

        return [
            OrderView(
                order_id=order.id,
                user_id=order.user_id,
                restaurant_id=order.restaurant_id,
                status=order.status,
                total_amount=order.total_amount,
                prep_minutes=order.prep_minutes,
                eta_minutes=order.eta_minutes,
                delivery_address=order.delivery_address,
                items=[
                    OrderItemView(
                        dish_id=item.dish_id,
                        dish_name=item.dish_name,
                        unit_price=item.unit_price,
                        prep_minutes=item.prep_minutes,
                        quantity=item.quantity,
                    )
                    for item in items_by_order.get(order.id, [])
                ],
                status_updated_at=order.status_updated_at,
                created_at=order.created_at,
            )
            for order in orders
        ]

    @staticmethod
    async def cancel_order(
        session: AsyncSession,
        user_id: uuid.UUID,
        order_id: uuid.UUID,
        *,
        event_bus: OrderEventBus | None = None,
        now: datetime | None = None,
    ) -> OrderView:
        """Atomically cancel an owned order iff status is ``PLACED`` or ``ACCEPTED``."""
        existing = (
            await session.execute(
                select(Order).where(Order.id == order_id, Order.user_id == user_id)
            )
        ).scalar_one_or_none()
        if existing is None:
            raise NotFoundError(
                f"Order '{order_id}' not found.",
                code="ORDER_NOT_FOUND",
                details={"order_id": str(order_id)},
            )

        current_now = now or datetime.now(UTC)
        cancel_stmt = (
            update(Order)
            .where(
                Order.id == order_id,
                Order.user_id == user_id,
                Order.status.in_(CANCELLABLE_STATUSES),
            )
            .values(
                status="CANCELLED",
                version=Order.version + 1,
                status_updated_at=current_now,
                next_transition_at=None,
            )
            .returning(
                Order.id,
                Order.user_id,
                Order.status,
                Order.eta_minutes,
                Order.status_updated_at,
            )
        )
        cancelled_row = (await session.execute(cancel_stmt)).first()
        if cancelled_row is None:
            await session.rollback()
            raise ConflictError(
                f"Order '{order_id}' cannot be cancelled in status '{existing.status}'.",
                code="ORDER_NOT_CANCELLABLE",
                details={"order_id": str(order_id), "status": existing.status},
            )

        await session.commit()

        # Publish CANCELLED SSE event strictly AFTER successful transaction commit.
        if event_bus is not None:
            event_bus.publish(
                cancelled_row[1],
                OrderTransitionEvent(
                    order_id=cancelled_row[0],
                    user_id=cancelled_row[1],
                    status=cancelled_row[2],
                    eta_minutes=cancelled_row[3],
                    updated_at=cancelled_row[4],
                    simulated=True,
                ).to_sse_dict(),
            )

        return await OrderService.track_order(session, user_id, order_id)
