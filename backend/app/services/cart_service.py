"""User-isolated single-restaurant cart service (Phase 5)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Cart, CartItem, Dish, Restaurant, User
from app.domain.dietary import evaluate_dish_safety
from app.domain.eta import (
    DEFAULT_BUFFER_MINUTES,
    DEFAULT_SPEED_KMH,
    compute_delivery_eta_minutes,
    resolve_eta_coordinates,
)
from app.errors import ConflictError, DomainValidationError, NotFoundError
from app.services.profile_service import ProfileService


@dataclass(frozen=True)
class CartLineView:
    """Single line item in an authenticated user's cart."""

    dish_id: str
    name: str
    unit_price: int
    prep_minutes: int
    quantity: int
    line_total: int


@dataclass(frozen=True)
class CartView:
    """Complete view of an authenticated user's single-restaurant cart."""

    cart_id: uuid.UUID
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLineView]
    total_amount: int
    max_prep_minutes: int | None
    estimated_eta_minutes: int | None
    version: int


def _raise_safety_error(dish: Dish, restaurant: Restaurant, blocked_reasons: list[str]) -> None:
    if not restaurant.is_open or "RESTAURANT_CLOSED" in blocked_reasons:
        raise DomainValidationError(
            f"Restaurant '{restaurant.id}' ({restaurant.name}) is currently closed.",
            code="RESTAURANT_CLOSED",
            details={"restaurant_id": restaurant.id, "dish_id": dish.id},
        )
    allergen_reasons = [r for r in blocked_reasons if r.startswith("ALLERGEN_")]
    if allergen_reasons:
        raise DomainValidationError(
            f"Dish '{dish.id}' ({dish.name}) violates declared allergen restrictions.",
            code="ALLERGEN_VIOLATION",
            details={"dish_id": dish.id, "blocked_reasons": blocked_reasons},
        )
    raise DomainValidationError(
        f"Dish '{dish.id}' ({dish.name}) violates dietary restrictions.",
        code="DIETARY_VIOLATION",
        details={"dish_id": dish.id, "blocked_reasons": blocked_reasons},
    )


class CartService:
    """Single-restaurant cart operations strictly scoped by authenticated ``user_id``."""

    @staticmethod
    async def _get_or_create_cart(session: AsyncSession, user_id: uuid.UUID) -> Cart:
        result = await session.execute(select(Cart).where(Cart.user_id == user_id))
        cart = result.scalar_one_or_none()
        if cart is None:
            cart = Cart(user_id=user_id, restaurant_id=None, version=1)
            session.add(cart)
            await session.flush()
        return cart

    @staticmethod
    async def _load_cart_rows(
        session: AsyncSession,
        user_id: uuid.UUID,
    ) -> tuple[Cart | None, Restaurant | None, list[tuple[CartItem, Dish]]]:
        cart_res = await session.execute(select(Cart).where(Cart.user_id == user_id))
        cart = cart_res.scalar_one_or_none()
        if cart is None:
            return None, None, []

        # Mandatory parent-join ownership verification on cart_items -> carts.user_id.
        items_stmt = (
            select(CartItem, Dish)
            .join(Cart, CartItem.cart_id == Cart.id)
            .join(Dish, CartItem.dish_id == Dish.id)
            .where(Cart.id == cart.id, Cart.user_id == user_id)
            .order_by(Dish.id.asc())
        )
        rows = [(ci, d) for ci, d in (await session.execute(items_stmt)).all()]
        restaurant: Restaurant | None = None
        if cart.restaurant_id is not None:
            r_res = await session.execute(
                select(Restaurant).where(Restaurant.id == cart.restaurant_id)
            )
            restaurant = r_res.scalar_one_or_none()
        return cart, restaurant, rows

    @classmethod
    def _build_cart_view(
        cls,
        cart: Cart | None,
        restaurant: Restaurant | None,
        rows: list[tuple[CartItem, Dish]],
        user: User,
        settings: Settings | None = None,
    ) -> CartView:
        if cart is None or not rows or restaurant is None:
            return CartView(
                cart_id=cart.id if cart is not None else uuid.UUID(int=0),
                restaurant_id=None,
                restaurant_name=None,
                items=[],
                total_amount=0,
                max_prep_minutes=None,
                estimated_eta_minutes=None,
                version=cart.version if cart is not None else 0,
            )

        lines = [
            CartLineView(
                dish_id=dish.id,
                name=dish.name,
                unit_price=dish.price,
                prep_minutes=dish.prep_minutes,
                quantity=item.quantity,
                line_total=dish.price * item.quantity,
            )
            for item, dish in rows
        ]
        total_amount = sum(line.line_total for line in lines)
        max_prep = max(line.prep_minutes for line in lines)

        speed_kmh = settings.eta_speed_kmh if settings else DEFAULT_SPEED_KMH
        buffer_minutes = float(settings.eta_buffer_minutes) if settings else DEFAULT_BUFFER_MINUTES
        user_lat, user_lng, _ = resolve_eta_coordinates(
            city=user.city if user.delivery_lat is None else user.city,
            delivery_lat=user.delivery_lat,
            delivery_lng=user.delivery_lng,
        )
        eta = compute_delivery_eta_minutes(
            prep_minutes=[line.prep_minutes for line in lines],
            restaurant_lat=restaurant.lat,
            restaurant_lng=restaurant.lng,
            delivery_lat=user_lat,
            delivery_lng=user_lng,
            speed_kmh=speed_kmh,
            buffer_minutes=buffer_minutes,
        )
        return CartView(
            cart_id=cart.id,
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
            items=lines,
            total_amount=total_amount,
            max_prep_minutes=max_prep,
            estimated_eta_minutes=eta,
            version=cart.version,
        )

    @classmethod
    async def view_cart(
        cls,
        session: AsyncSession,
        user: User,
        settings: Settings | None = None,
    ) -> CartView:
        """Return the authenticated user's active cart."""
        cart, restaurant, rows = await cls._load_cart_rows(session, user.id)
        return cls._build_cart_view(cart, restaurant, rows, user, settings)

    @classmethod
    async def add_to_cart(
        cls,
        session: AsyncSession,
        user: User,
        *,
        dish_id: str,
        quantity: int = 1,
        replace_existing: bool = False,
        settings: Settings | None = None,
    ) -> tuple[CartView, bool]:
        """Add ``dish_id`` to user's cart, enforcing safety and single-restaurant rules."""
        if quantity <= 0:
            raise DomainValidationError(
                "Quantity must be greater than 0.",
                code="INVALID_QUANTITY",
                details={"quantity": quantity},
            )

        dish_row = (
            await session.execute(
                select(Dish, Restaurant)
                .join(Restaurant, Dish.restaurant_id == Restaurant.id)
                .where(Dish.id == dish_id)
            )
        ).first()
        if dish_row is None:
            raise NotFoundError(
                f"Dish '{dish_id}' not found.",
                code="DISH_NOT_FOUND",
                details={"dish_id": dish_id},
            )
        dish, restaurant = dish_row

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

        cart = await cls._get_or_create_cart(session, user.id)
        _, current_rest, current_rows = await cls._load_cart_rows(session, user.id)

        if (
            cart.restaurant_id is not None
            and cart.restaurant_id != dish.restaurant_id
            and current_rows
        ):
            if not replace_existing:
                raise ConflictError(
                    "Your cart already contains items from another restaurant. "
                    "Confirm replacement before discarding existing cart items.",
                    code="CART_RESTAURANT_CONFLICT",
                    details={
                        "current_restaurant_id": cart.restaurant_id,
                        "current_restaurant_name": current_rest.name if current_rest else None,
                        "new_restaurant_id": restaurant.id,
                        "new_restaurant_name": restaurant.name,
                    },
                )
            # Explicit replacement authorized: delete items via owned cart_id.
            owned_cart_ids = select(Cart.id).where(Cart.id == cart.id, Cart.user_id == user.id)
            await session.execute(
                delete(CartItem).where(CartItem.cart_id.in_(owned_cart_ids))
            )
            cart.restaurant_id = dish.restaurant_id
            existing_item = None
        else:
            cart.restaurant_id = dish.restaurant_id
            existing_item = next((ci for ci, _ in current_rows if ci.dish_id == dish.id), None)

        if existing_item is not None:
            existing_item.quantity += quantity
        else:
            session.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=quantity))

        cart.version += 1
        invalidated = await ProfileService.invalidate_outstanding_confirmations(
            session,
            user.id,
            reason="CART_MODIFIED",
        )
        await session.commit()
        view = await cls.view_cart(session, user, settings)
        return view, invalidated > 0

    @classmethod
    async def update_cart_item(
        cls,
        session: AsyncSession,
        user: User,
        *,
        dish_id: str,
        quantity: int,
        settings: Settings | None = None,
    ) -> tuple[CartView, bool]:
        """Update item quantity (or remove if ``quantity == 0``) and invalidate confirmations."""
        if quantity < 0:
            raise DomainValidationError(
                "Quantity cannot be negative.",
                code="INVALID_QUANTITY",
                details={"quantity": quantity},
            )

        stmt = (
            select(CartItem, Cart, Dish, Restaurant)
            .join(Cart, CartItem.cart_id == Cart.id)
            .join(Dish, CartItem.dish_id == Dish.id)
            .join(Restaurant, Dish.restaurant_id == Restaurant.id)
            .where(Cart.user_id == user.id, CartItem.dish_id == dish_id)
        )
        row = (await session.execute(stmt)).first()
        if row is None:
            raise NotFoundError(
                f"Dish '{dish_id}' is not in your cart.",
                code="CART_ITEM_NOT_FOUND",
                details={"dish_id": dish_id},
            )
        cart_item, cart, dish, restaurant = row

        if quantity == 0:
            await session.delete(cart_item)
            await session.flush()
            remaining = (
                await session.execute(
                    select(CartItem.id)
                    .join(Cart, CartItem.cart_id == Cart.id)
                    .where(Cart.id == cart.id, Cart.user_id == user.id)
                )
            ).first()
            if remaining is None:
                cart.restaurant_id = None
        else:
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
            cart_item.quantity = quantity

        cart.version += 1
        invalidated = await ProfileService.invalidate_outstanding_confirmations(
            session,
            user.id,
            reason="CART_MODIFIED",
        )
        await session.commit()
        view = await cls.view_cart(session, user, settings)
        return view, invalidated > 0

    @classmethod
    async def remove_from_cart(
        cls,
        session: AsyncSession,
        user: User,
        *,
        dish_id: str,
        settings: Settings | None = None,
    ) -> tuple[CartView, bool]:
        """Remove a dish from the authenticated user's cart."""
        return await cls.update_cart_item(
            session,
            user,
            dish_id=dish_id,
            quantity=0,
            settings=settings,
        )

    @classmethod
    async def clear_cart(
        cls,
        session: AsyncSession,
        user: User,
        settings: Settings | None = None,
    ) -> tuple[CartView, bool]:
        """Clear all items in the authenticated user's cart and invalidate confirmations."""
        cart = await cls._get_or_create_cart(session, user.id)
        owned_cart_ids = select(Cart.id).where(Cart.id == cart.id, Cart.user_id == user.id)
        await session.execute(delete(CartItem).where(CartItem.cart_id.in_(owned_cart_ids)))
        cart.restaurant_id = None
        cart.version += 1
        invalidated = await ProfileService.invalidate_outstanding_confirmations(
            session,
            user.id,
            reason="CART_MODIFIED",
        )
        await session.commit()
        view = await cls.view_cart(session, user, settings)
        return view, invalidated > 0
