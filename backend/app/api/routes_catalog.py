"""Authenticated catalog discovery and menu safety routes (Phase 4)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    DishItemResponse,
    DishSearchResponse,
    RestaurantListResponse,
    RestaurantMenuResponse,
    RestaurantSummaryResponse,
)
from app.auth.dependencies import get_current_user, get_runtime_settings
from app.config import Settings
from app.db.models import User
from app.db.session import get_db_session
from app.domain.constants import DietType
from app.domain.dietary import tag_untrusted_catalog_text
from app.services.catalog_service import (
    CatalogService,
    DishSearchFilters,
    RestaurantSearchFilters,
)

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/restaurants", response_model=RestaurantListResponse)
async def list_restaurants(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
    city: str | None = None,
    cuisine: str | None = None,
    is_open: bool | None = None,
    min_rating: Annotated[float | None, Query(ge=0.0, le=5.0)] = None,
    price_band: Annotated[int | None, Query(ge=1, le=3)] = None,
    diet: DietType | None = None,
    exclude_allergens: Annotated[list[str] | None, Query()] = None,
    max_price: Annotated[int | None, Query(gt=0)] = None,
    max_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
    max_eta_minutes: Annotated[int | None, Query(gt=0)] = None,
    q: str | None = None,
    respect_profile: bool = True,
    limit: Annotated[int, Query(ge=1, le=120)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RestaurantListResponse:
    """Search restaurants with server-side filters and dish-level EXISTS safety checks."""
    filters = RestaurantSearchFilters(
        city=city,
        cuisine=cuisine,
        is_open=is_open,
        min_rating=min_rating,
        price_band=price_band,
        diet=diet,
        exclude_allergens=tuple(exclude_allergens or ()),
        max_price=max_price,
        max_spice=max_spice,
        max_eta_minutes=max_eta_minutes,
        q=q,
        respect_profile=respect_profile,
        limit=limit,
        offset=offset,
    )
    items, total_matched = await CatalogService.search_restaurants(
        session,
        current_user,
        filters,
        settings=settings,
    )
    return RestaurantListResponse(
        restaurants=[
            RestaurantSummaryResponse(
                id=item.restaurant.id,
                name=item.restaurant.name,
                city=item.restaurant.city,
                cuisine=item.restaurant.cuisine,
                description=item.restaurant.description,
                description_untrusted=True,
                tagged_description=item.tagged_description,
                lat=item.restaurant.lat,
                lng=item.restaurant.lng,
                rating=item.restaurant.rating,
                open_hours=item.restaurant.open_hours,
                is_open=item.restaurant.is_open,
                price_band=item.restaurant.price_band,
                eta_min_minutes=item.eta_min_minutes,
                matching_dish_count=item.matching_dish_count,
            )
            for item in items
        ],
        total_matched=total_matched,
    )


@router.get("/restaurants/{restaurant_id}/menu", response_model=RestaurantMenuResponse)
async def get_restaurant_menu(
    restaurant_id: str,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
    safe_only: bool = False,
    max_price: Annotated[int | None, Query(gt=0)] = None,
    max_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
) -> RestaurantMenuResponse:
    """Retrieve menu dishes for ``restaurant_id`` with user safety annotations."""
    restaurant, tagged_desc, menu_items = await CatalogService.get_menu(
        session,
        current_user,
        restaurant_id,
        safe_only=safe_only,
        max_price=max_price,
        max_spice=max_spice,
        settings=settings,
    )
    return RestaurantMenuResponse(
        restaurant=RestaurantSummaryResponse(
            id=restaurant.id,
            name=restaurant.name,
            city=restaurant.city,
            cuisine=restaurant.cuisine,
            description=restaurant.description,
            description_untrusted=True,
            tagged_description=tagged_desc
            if tagged_desc
            else tag_untrusted_catalog_text("description", restaurant.description),
            lat=restaurant.lat,
            lng=restaurant.lng,
            rating=restaurant.rating,
            open_hours=restaurant.open_hours,
            is_open=restaurant.is_open,
            price_band=restaurant.price_band,
        ),
        dishes=[
            DishItemResponse(
                id=item.dish.id,
                restaurant_id=item.dish.restaurant_id,
                name=item.dish.name,
                veg_type=item.dish.veg_type,
                jain_friendly=item.dish.jain_friendly,
                spice_level=item.dish.spice_level,
                allergens=list(item.dish.allergens),
                price=item.dish.price,
                prep_minutes=item.dish.prep_minutes,
                rating=item.dish.rating,
                estimated_eta_minutes=item.estimated_eta_minutes,
                is_safe_for_user=item.is_safe_for_user,
                blocked_reasons=item.blocked_reasons,
            )
            for item in menu_items
        ],
    )


@router.get("/dishes", response_model=DishSearchResponse)
async def list_dishes(
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
    restaurant_id: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    diet: DietType | None = None,
    veg_type: Annotated[str | None, Query(pattern=r"^(veg|egg|nonveg)$")] = None,
    jain_friendly: bool | None = None,
    max_price: Annotated[int | None, Query(gt=0)] = None,
    min_price: Annotated[int | None, Query(gt=0)] = None,
    spice_level: Annotated[int | None, Query(ge=0, le=5)] = None,
    max_spice: Annotated[int | None, Query(ge=0, le=5)] = None,
    min_rating: Annotated[float | None, Query(ge=0.0, le=5.0)] = None,
    max_eta_minutes: Annotated[int | None, Query(gt=0)] = None,
    safe_only: bool = True,
    q: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DishSearchResponse:
    """Search dishes with server-side filters and independent backend user safety enforcement."""
    filters = DishSearchFilters(
        restaurant_id=restaurant_id,
        city=city,
        cuisine=cuisine,
        diet=diet,
        veg_type=veg_type,
        jain_friendly=jain_friendly,
        max_price=max_price,
        min_price=min_price,
        spice_level=spice_level,
        max_spice=max_spice,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        safe_only=safe_only,
        q=q,
        limit=limit,
        offset=offset,
    )
    items, total_matched = await CatalogService.search_dishes(
        session,
        current_user,
        filters,
        settings=settings,
    )
    return DishSearchResponse(
        dishes=[
            DishItemResponse(
                id=item.dish.id,
                restaurant_id=item.dish.restaurant_id,
                name=item.dish.name,
                veg_type=item.dish.veg_type,
                jain_friendly=item.dish.jain_friendly,
                spice_level=item.dish.spice_level,
                allergens=list(item.dish.allergens),
                price=item.dish.price,
                prep_minutes=item.dish.prep_minutes,
                rating=item.dish.rating,
                estimated_eta_minutes=item.estimated_eta_minutes,
                is_safe_for_user=item.is_safe_for_user,
                blocked_reasons=item.blocked_reasons,
            )
            for item in items
        ],
        total_matched=total_matched,
    )
