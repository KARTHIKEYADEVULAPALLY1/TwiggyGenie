"""Authenticated user-isolated cart routes (Phase 5)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    AddCartItemRequest,
    CartLineResponse,
    CartMutationResponse,
    CartResponse,
    UpdateCartItemRequest,
)
from app.auth.dependencies import get_current_user, get_runtime_settings
from app.config import Settings
from app.db.models import User
from app.db.session import get_db_session
from app.services.cart_service import CartService, CartView

router = APIRouter(prefix="/api/cart", tags=["cart"])


def _to_cart_response(view: CartView) -> CartResponse:
    return CartResponse(
        restaurant_id=view.restaurant_id,
        restaurant_name=view.restaurant_name,
        items=[
            CartLineResponse(
                dish_id=item.dish_id,
                name=item.name,
                unit_price=item.unit_price,
                prep_minutes=item.prep_minutes,
                quantity=item.quantity,
                line_total=item.line_total,
            )
            for item in view.items
        ],
        total_amount=view.total_amount,
        max_prep_minutes=view.max_prep_minutes,
        estimated_eta_minutes=view.estimated_eta_minutes,
        version=view.version,
    )


def _to_mutation_response(view: CartView, invalidated: bool) -> CartMutationResponse:
    base = _to_cart_response(view)
    return CartMutationResponse(
        **base.model_dump(),
        previous_confirmations_invalidated=invalidated,
    )


@router.get("", response_model=CartResponse)
async def view_my_cart(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> CartResponse:
    """Return the authenticated user's single-restaurant cart."""
    view = await CartService.view_cart(session, current_user, settings=settings)
    return _to_cart_response(view)


@router.post("/items", response_model=CartMutationResponse)
async def add_cart_item(
    payload: AddCartItemRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> CartMutationResponse:
    """Add a dish by ``dish_id`` enforcing safety, openness, and single-restaurant cart."""
    view, invalidated = await CartService.add_to_cart(
        session,
        current_user,
        dish_id=payload.dish_id,
        quantity=payload.quantity,
        replace_existing=payload.replace_existing,
        settings=settings,
    )
    return _to_mutation_response(view, invalidated)


@router.patch("/items/{dish_id}", response_model=CartMutationResponse)
async def update_my_cart_item(
    dish_id: str,
    payload: UpdateCartItemRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> CartMutationResponse:
    """Update cart item quantity (0 removes item) and invalidate outstanding confirmations."""
    view, invalidated = await CartService.update_cart_item(
        session,
        current_user,
        dish_id=dish_id,
        quantity=payload.quantity,
        settings=settings,
    )
    return _to_mutation_response(view, invalidated)


@router.delete("/items/{dish_id}", response_model=CartMutationResponse)
async def delete_my_cart_item(
    dish_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> CartMutationResponse:
    """Remove a dish from the authenticated user's cart."""
    view, invalidated = await CartService.remove_from_cart(
        session,
        current_user,
        dish_id=dish_id,
        settings=settings,
    )
    return _to_mutation_response(view, invalidated)


@router.delete("", response_model=CartMutationResponse)
async def clear_my_cart(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> CartMutationResponse:
    """Clear all items in the authenticated user's cart."""
    view, invalidated = await CartService.clear_cart(session, current_user, settings=settings)
    return _to_mutation_response(view, invalidated)
