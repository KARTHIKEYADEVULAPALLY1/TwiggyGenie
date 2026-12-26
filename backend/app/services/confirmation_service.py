"""Confirmation state machine: preview_order and renew_order_confirmation (Phase 5)."""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Cart, CartItem, Dish, OrderConfirmation, Restaurant, User
from app.domain.dietary import evaluate_dish_safety
from app.domain.eta import (
    DEFAULT_BUFFER_MINUTES,
    DEFAULT_SPEED_KMH,
    compute_delivery_eta_minutes,
    resolve_eta_coordinates,
)
from app.errors import ConflictError, DomainValidationError
from app.services.cart_service import CartLineView, _raise_safety_error
from app.services.profile_service import compute_profile_hash, normalize_delivery_address


def hash_confirmation_token(raw_token: str) -> str:
    """Return SHA-256 hex digest of an opaque server-generated confirmation token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def compute_cart_hash(
    restaurant_id: str,
    lines: list[CartLineView],
    total_amount: int,
) -> str:
    """Compute canonical SHA-256 hash of exact cart contents and total."""
    payload = {
        "restaurant_id": restaurant_id,
        "total_amount": total_amount,
        "items": [
            {
                "dish_id": line.dish_id,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "prep_minutes": line.prep_minutes,
            }
            for line in sorted(lines, key=lambda item: item.dish_id)
        ],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class PreviewOrderResult:
    """Output of ``preview_order`` including server-generated confirmation token."""

    confirmation_token: str
    expires_at: datetime
    restaurant_id: str
    restaurant_name: str
    delivery_address: str | None
    items: list[CartLineView]
    total_amount: int
    max_prep_minutes: int
    eta_minutes: int
    requires_additional_confirmation: bool


@dataclass(frozen=True)
class RenewedConfirmationResult:
    """Output of ``renew_order_confirmation`` for orders strictly above ₹2,000."""

    renewed_confirmation_token: str
    expires_at: datetime
    total_amount: int
    parent_confirmation_valid: bool = True


@dataclass(frozen=True)
class ValidatedCartState:
    """Revalidated live cart + profile snapshot used across preview, renewal, and placement."""

    cart: Cart
    restaurant: Restaurant
    lines: list[CartLineView]
    total_amount: int
    max_prep_minutes: int
    eta_minutes: int
    cart_hash: str
    profile_hash: str
    delivery_address: str | None
    delivery_lat: float
    delivery_lng: float


async def revalidate_live_cart_and_profile(
    session: AsyncSession,
    user: User,
    settings: Settings | None = None,
) -> ValidatedCartState:
    """Revalidate cart non-emptiness, restaurant openness, dish safety, prices, and ETA."""
    cart_res = await session.execute(select(Cart).where(Cart.user_id == user.id))
    cart = cart_res.scalar_one_or_none()
    if cart is None or cart.restaurant_id is None:
        raise DomainValidationError("Your cart is empty.", code="CART_EMPTY")

    items_stmt = (
        select(CartItem, Dish)
        .join(Cart, CartItem.cart_id == Cart.id)
        .join(Dish, CartItem.dish_id == Dish.id)
        .where(Cart.id == cart.id, Cart.user_id == user.id)
        .order_by(Dish.id.asc())
    )
    rows = list((await session.execute(items_stmt)).all())
    if not rows:
        raise DomainValidationError("Your cart is empty.", code="CART_EMPTY")

    rest_res = await session.execute(
        select(Restaurant).where(Restaurant.id == cart.restaurant_id)
    )
    restaurant = rest_res.scalar_one_or_none()
    if restaurant is None:
        raise DomainValidationError(
            "Cart restaurant no longer exists.",
            code="RESTAURANT_NOT_FOUND",
        )

    for _ci, dish in rows:
        if dish.restaurant_id != restaurant.id:
            raise ConflictError(
                "Cart contains items from multiple restaurants.",
                code="CART_RESTAURANT_CONFLICT",
            )
        safety = evaluate_dish_safety(
            diet=user.diet,
            user_allergens=list(user.allergens),
            veg_type=dish.veg_type,
            jain_friendly=dish.jain_friendly,
            dish_allergens=dish.allergens,
            is_open=restaurant.is_open,
        )
        if not safety.is_safe:
            _raise_safety_error(dish, restaurant, safety.blocked_reasons)

    lines = [
        CartLineView(
            dish_id=dish.id,
            name=dish.name,
            unit_price=dish.price,
            prep_minutes=dish.prep_minutes,
            quantity=ci.quantity,
            line_total=dish.price * ci.quantity,
        )
        for ci, dish in rows
    ]
    total_amount = sum(line.line_total for line in lines)
    max_prep = max(line.prep_minutes for line in lines)

    speed_kmh = settings.eta_speed_kmh if settings else DEFAULT_SPEED_KMH
    buffer_minutes = float(settings.eta_buffer_minutes) if settings else DEFAULT_BUFFER_MINUTES
    lat, lng, _ = resolve_eta_coordinates(
        city=user.city,
        delivery_lat=user.delivery_lat,
        delivery_lng=user.delivery_lng,
    )
    eta = compute_delivery_eta_minutes(
        prep_minutes=[line.prep_minutes for line in lines],
        restaurant_lat=restaurant.lat,
        restaurant_lng=restaurant.lng,
        delivery_lat=lat,
        delivery_lng=lng,
        speed_kmh=speed_kmh,
        buffer_minutes=buffer_minutes,
    )

    return ValidatedCartState(
        cart=cart,
        restaurant=restaurant,
        lines=lines,
        total_amount=total_amount,
        max_prep_minutes=max_prep,
        eta_minutes=eta,
        cart_hash=compute_cart_hash(restaurant.id, lines, total_amount),
        profile_hash=compute_profile_hash(user),
        delivery_address=normalize_delivery_address(user.delivery_address),
        delivery_lat=lat,
        delivery_lng=lng,
    )


def _snapshot_payload(state: ValidatedCartState) -> dict[str, Any]:
    return {
        "restaurant_id": state.restaurant.id,
        "total_amount": state.total_amount,
        "items": [
            {
                "dish_id": line.dish_id,
                "name": line.name,
                "quantity": line.quantity,
                "unit_price": line.unit_price,
                "prep_minutes": line.prep_minutes,
            }
            for line in state.lines
        ],
    }


class ConfirmationService:
    """Server-side 10-min TTL, single-use, snapshot-bound confirmation state machine."""

    @staticmethod
    async def preview_order(
        session: AsyncSession,
        user: User,
        settings: Settings | None = None,
        *,
        now: datetime | None = None,
    ) -> PreviewOrderResult:
        """Create a 10-min TTL single-use PREVIEW confirmation bound to user, cart, and profile."""
        current_now = now or datetime.now(UTC)
        ttl_minutes = settings.confirmation_ttl_minutes if settings else 10
        threshold = settings.high_value_threshold_inr if settings else 2000

        state = await revalidate_live_cart_and_profile(session, user, settings)

        # Supersede any previous active confirmations for this user.
        await session.execute(
            update(OrderConfirmation)
            .where(
                OrderConfirmation.user_id == user.id,
                OrderConfirmation.consumed_at.is_(None),
                OrderConfirmation.invalidated_at.is_(None),
            )
            .values(invalidated_at=current_now, invalidation_reason="SUPERSEDED")
        )

        raw_token = secrets.token_urlsafe(32)
        expires_at = current_now + timedelta(minutes=ttl_minutes)

        confirmation = OrderConfirmation(
            id=uuid.uuid4(),
            token_hash=hash_confirmation_token(raw_token),
            user_id=user.id,
            cart_id=state.cart.id,
            confirmation_type="PREVIEW",
            parent_confirmation_id=None,
            parent_type=None,
            cart_snapshot=_snapshot_payload(state),
            cart_hash=state.cart_hash,
            profile_hash=state.profile_hash,
            delivery_address=state.delivery_address,
            delivery_lat=state.delivery_lat,
            delivery_lng=state.delivery_lng,
            total_amount=state.total_amount,
            prep_minutes=state.max_prep_minutes,
            eta_minutes=state.eta_minutes,
            expires_at=expires_at,
            created_at=current_now,
        )
        session.add(confirmation)
        await session.commit()

        return PreviewOrderResult(
            confirmation_token=raw_token,
            expires_at=expires_at,
            restaurant_id=state.restaurant.id,
            restaurant_name=state.restaurant.name,
            delivery_address=state.delivery_address,
            items=state.lines,
            total_amount=state.total_amount,
            max_prep_minutes=state.max_prep_minutes,
            eta_minutes=state.eta_minutes,
            requires_additional_confirmation=state.total_amount > threshold,
        )

    @staticmethod
    async def renew_order_confirmation(
        session: AsyncSession,
        user: User,
        *,
        confirmation_token: str,
        settings: Settings | None = None,
        now: datetime | None = None,
    ) -> RenewedConfirmationResult:
        """Issue a separate single-use RENEWED_HIGH_VALUE token for orders > ₹2,000."""
        if not confirmation_token.strip():
            raise DomainValidationError(
                "A valid preview confirmation_token is required.",
                code="CONFIRMATION_INVALID",
            )

        current_now = now or datetime.now(UTC)
        ttl_minutes = settings.confirmation_ttl_minutes if settings else 10
        threshold = settings.high_value_threshold_inr if settings else 2000

        state = await revalidate_live_cart_and_profile(session, user, settings)
        if state.total_amount <= threshold:
            raise DomainValidationError(
                f"Renewed confirmation is only required for orders strictly above ₹{threshold}.",
                code="HIGH_VALUE_NOT_REQUIRED",
                details={"total_amount": state.total_amount, "threshold_inr": threshold},
            )

        token_hash = hash_confirmation_token(confirmation_token)
        preview_stmt = (
            select(OrderConfirmation)
            .where(
                OrderConfirmation.token_hash == token_hash,
                OrderConfirmation.user_id == user.id,
            )
            .with_for_update()
        )
        preview = (await session.execute(preview_stmt)).scalar_one_or_none()
        if preview is None or preview.confirmation_type != "PREVIEW":
            raise DomainValidationError(
                "Preview confirmation token is invalid or does not belong to your account.",
                code="CONFIRMATION_INVALID",
            )
        if preview.invalidated_at is not None:
            raise ConflictError(
                "Preview confirmation was invalidated due to a cart or profile change. "
                "Please preview your order again.",
                code="CONFIRMATION_INVALIDATED",
                details={"reason": preview.invalidation_reason},
            )
        if preview.consumed_at is not None:
            raise ConflictError(
                "Preview confirmation token has already been used.",
                code="CONFIRMATION_ALREADY_USED",
            )
        if preview.expires_at <= current_now:
            raise DomainValidationError(
                "Preview confirmation token has expired. Please preview your order again.",
                code="CONFIRMATION_EXPIRED",
            )
        if (
            preview.cart_hash != state.cart_hash
            or preview.profile_hash != state.profile_hash
            or preview.total_amount != state.total_amount
        ):
            raise ConflictError(
                "Cart or profile changed since preview. Please preview your order again.",
                code="CONFIRMATION_MISMATCH",
            )

        existing_active_renewal = (
            await session.execute(
                select(OrderConfirmation.id).where(
                    OrderConfirmation.parent_confirmation_id == preview.id,
                    OrderConfirmation.invalidated_at.is_(None),
                )
            )
        ).scalar_one_or_none()
        if existing_active_renewal is not None:
            raise ConflictError(
                "A renewed high-value confirmation was already issued for this preview. "
                "Please re-preview if you need a fresh confirmation.",
                code="RENEWED_CONFIRMATION_ALREADY_ISSUED",
            )

        raw_renewed = secrets.token_urlsafe(32)
        expires_at = current_now + timedelta(minutes=ttl_minutes)

        renewed = OrderConfirmation(
            id=uuid.uuid4(),
            token_hash=hash_confirmation_token(raw_renewed),
            user_id=user.id,
            cart_id=state.cart.id,
            confirmation_type="RENEWED_HIGH_VALUE",
            parent_confirmation_id=preview.id,
            parent_type="PREVIEW",
            cart_snapshot=preview.cart_snapshot,
            cart_hash=preview.cart_hash,
            profile_hash=preview.profile_hash,
            delivery_address=preview.delivery_address,
            delivery_lat=preview.delivery_lat,
            delivery_lng=preview.delivery_lng,
            total_amount=preview.total_amount,
            prep_minutes=preview.prep_minutes,
            eta_minutes=preview.eta_minutes,
            expires_at=expires_at,
            created_at=current_now,
        )
        session.add(renewed)
        await session.commit()

        return RenewedConfirmationResult(
            renewed_confirmation_token=raw_renewed,
            expires_at=expires_at,
            total_amount=preview.total_amount,
        )
