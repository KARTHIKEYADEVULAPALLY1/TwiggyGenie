"""Catalog discovery and menu safety service (Phase 4)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Dish, Restaurant, User
from app.domain.constants import CITY_CENTROIDS, normalize_allergens
from app.domain.dietary import (
    evaluate_dish_safety,
    is_diet_compatible,
    tag_untrusted_catalog_text,
    validate_diet,
)
from app.domain.eta import (
    DEFAULT_BUFFER_MINUTES,
    DEFAULT_SPEED_KMH,
    compute_delivery_eta_minutes,
    resolve_eta_coordinates,
)
from app.errors import NotFoundError


@dataclass(frozen=True)
class RestaurantSearchFilters:
    """Server-side filters for ``GET /api/restaurants`` and ``search_restaurants``."""

    city: str | None = None
    cuisine: str | None = None
    is_open: bool | None = None
    min_rating: float | None = None
    price_band: int | None = None
    diet: str | None = None
    exclude_allergens: tuple[str, ...] = ()
    max_price: int | None = None
    max_spice: int | None = None
    max_eta_minutes: int | None = None
    q: str | None = None
    respect_profile: bool = True
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True)
class DishSearchFilters:
    """Server-side filters for ``GET /api/dishes`` and ``search_dishes``."""

    restaurant_id: str | None = None
    city: str | None = None
    cuisine: str | None = None
    diet: str | None = None
    veg_type: str | None = None
    jain_friendly: bool | None = None
    max_price: int | None = None
    min_price: int | None = None
    spice_level: int | None = None
    max_spice: int | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    safe_only: bool = True
    q: str | None = None
    limit: int = 20
    offset: int = 0


@dataclass(frozen=True)
class RestaurantSearchItem:
    """Restaurant search result enriched with safe dish count and minimum ETA."""

    restaurant: Restaurant
    matching_dish_count: int
    eta_min_minutes: int | None
    tagged_description: str


@dataclass(frozen=True)
class MenuDishItem:
    """Dish item annotated with server-computed safety and ETA for the authenticated user."""

    dish: Dish
    restaurant: Restaurant
    estimated_eta_minutes: int
    is_safe_for_user: bool
    blocked_reasons: list[str]


def _resolve_user_coords_with_restaurant_fallback(
    user: User,
    restaurant: Restaurant,
) -> tuple[float, float]:
    if user.delivery_lat is not None and user.delivery_lng is not None:
        return user.delivery_lat, user.delivery_lng
    if user.city in CITY_CENTROIDS:
        lat, lng, _ = resolve_eta_coordinates(
            city=user.city,
            delivery_lat=user.delivery_lat,
            delivery_lng=user.delivery_lng,
        )
        return lat, lng
    lat, lng, _ = resolve_eta_coordinates(
        city=restaurant.city,
        delivery_lat=None,
        delivery_lng=None,
    )
    return lat, lng


class CatalogService:
    """Read-only catalog service enforcing server-side filters and safety annotations."""

    @staticmethod
    async def search_restaurants(
        session: AsyncSession,
        user: User,
        filters: RestaurantSearchFilters,
        settings: Settings | None = None,
    ) -> tuple[list[RestaurantSearchItem], int]:
        """Filter restaurants with dish-level EXISTS matching and ETA calculation."""
        speed_kmh = settings.eta_speed_kmh if settings else DEFAULT_SPEED_KMH
        buffer_minutes = float(settings.eta_buffer_minutes) if settings else DEFAULT_BUFFER_MINUTES

        if filters.diet is not None:
            validate_diet(filters.diet)

        stmt = select(Restaurant)
        if filters.city:
            stmt = stmt.where(Restaurant.city.ilike(filters.city.strip()))
        if filters.cuisine:
            stmt = stmt.where(Restaurant.cuisine.ilike(filters.cuisine.strip()))
        if filters.is_open is not None:
            stmt = stmt.where(Restaurant.is_open.is_(filters.is_open))
        if filters.min_rating is not None:
            stmt = stmt.where(Restaurant.rating >= filters.min_rating)
        if filters.price_band is not None:
            stmt = stmt.where(Restaurant.price_band == filters.price_band)
        if filters.q:
            needle = f"%{filters.q.strip()}%"
            stmt = stmt.where(
                Restaurant.name.ilike(needle) | Restaurant.cuisine.ilike(needle)
            )
        stmt = stmt.order_by(Restaurant.rating.desc(), Restaurant.id.asc())

        restaurants = list((await session.execute(stmt)).scalars().all())
        if not restaurants:
            return [], 0

        r_ids = [r.id for r in restaurants]
        dishes_stmt = (
            select(Dish)
            .where(Dish.restaurant_id.in_(r_ids))
            .order_by(Dish.restaurant_id.asc(), Dish.id.asc())
        )
        all_dishes = list((await session.execute(dishes_stmt)).scalars().all())

        dishes_by_rest: dict[str, list[Dish]] = {rid: [] for rid in r_ids}
        for dish in all_dishes:
            dishes_by_rest.setdefault(dish.restaurant_id, []).append(dish)

        effective_allergens = normalize_allergens(
            [*(user.allergens if filters.respect_profile else []), *filters.exclude_allergens]
        )

        matched_items: list[RestaurantSearchItem] = []
        for restaurant in restaurants:
            user_lat, user_lng = _resolve_user_coords_with_restaurant_fallback(user, restaurant)
            rest_dishes = dishes_by_rest.get(restaurant.id, [])
            matching_etas: list[int] = []

            for dish in rest_dishes:
                # Independent backend safety (diet + allergens).
                if filters.respect_profile:
                    safety = evaluate_dish_safety(
                        diet=user.diet,
                        user_allergens=effective_allergens,
                        veg_type=dish.veg_type,
                        jain_friendly=dish.jain_friendly,
                        dish_allergens=dish.allergens,
                        is_open=True,
                    )
                    if not safety.is_safe:
                        continue
                elif effective_allergens:
                    safety = evaluate_dish_safety(
                        diet="nonveg",
                        user_allergens=effective_allergens,
                        veg_type=dish.veg_type,
                        jain_friendly=dish.jain_friendly,
                        dish_allergens=dish.allergens,
                        is_open=True,
                    )
                    if not safety.is_safe:
                        continue

                if filters.diet is not None and not is_diet_compatible(
                    filters.diet, dish.veg_type, dish.jain_friendly
                ):
                    continue
                if filters.max_price is not None and dish.price > filters.max_price:
                    continue
                if filters.max_spice is not None and dish.spice_level > filters.max_spice:
                    continue

                eta = compute_delivery_eta_minutes(
                    prep_minutes=dish.prep_minutes,
                    restaurant_lat=restaurant.lat,
                    restaurant_lng=restaurant.lng,
                    delivery_lat=user_lat,
                    delivery_lng=user_lng,
                    speed_kmh=speed_kmh,
                    buffer_minutes=buffer_minutes,
                )
                if filters.max_eta_minutes is not None and eta > filters.max_eta_minutes:
                    continue

                matching_etas.append(eta)

            if not matching_etas:
                continue

            matched_items.append(
                RestaurantSearchItem(
                    restaurant=restaurant,
                    matching_dish_count=len(matching_etas),
                    eta_min_minutes=min(matching_etas),
                    tagged_description=tag_untrusted_catalog_text(
                        "description", restaurant.description
                    ),
                )
            )

        total_matched = len(matched_items)
        paged = matched_items[filters.offset : filters.offset + filters.limit]
        return paged, total_matched

    @staticmethod
    async def get_menu(
        session: AsyncSession,
        user: User,
        restaurant_id: str,
        *,
        safe_only: bool = False,
        max_price: int | None = None,
        max_spice: int | None = None,
        settings: Settings | None = None,
    ) -> tuple[Restaurant, str, list[MenuDishItem]]:
        """Retrieve a restaurant's menu annotated with safety and ``blocked_reasons``."""
        speed_kmh = settings.eta_speed_kmh if settings else DEFAULT_SPEED_KMH
        buffer_minutes = float(settings.eta_buffer_minutes) if settings else DEFAULT_BUFFER_MINUTES

        r_result = await session.execute(select(Restaurant).where(Restaurant.id == restaurant_id))
        restaurant = r_result.scalar_one_or_none()
        if restaurant is None:
            raise NotFoundError(
                f"Restaurant '{restaurant_id}' not found.",
                code="RESTAURANT_NOT_FOUND",
                details={"restaurant_id": restaurant_id},
            )

        d_result = await session.execute(
            select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id.asc())
        )
        dishes = list(d_result.scalars().all())

        user_lat, user_lng = _resolve_user_coords_with_restaurant_fallback(user, restaurant)
        menu_items: list[MenuDishItem] = []

        for dish in dishes:
            if max_price is not None and dish.price > max_price:
                continue
            if max_spice is not None and dish.spice_level > max_spice:
                continue

            safety = evaluate_dish_safety(
                diet=user.diet,
                user_allergens=list(user.allergens),
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                dish_allergens=dish.allergens,
                is_open=restaurant.is_open,
            )
            if safe_only and not safety.is_safe:
                continue

            eta = compute_delivery_eta_minutes(
                prep_minutes=dish.prep_minutes,
                restaurant_lat=restaurant.lat,
                restaurant_lng=restaurant.lng,
                delivery_lat=user_lat,
                delivery_lng=user_lng,
                speed_kmh=speed_kmh,
                buffer_minutes=buffer_minutes,
            )
            menu_items.append(
                MenuDishItem(
                    dish=dish,
                    restaurant=restaurant,
                    estimated_eta_minutes=eta,
                    is_safe_for_user=safety.is_safe,
                    blocked_reasons=safety.blocked_reasons,
                )
            )

        tagged_desc = tag_untrusted_catalog_text("description", restaurant.description)
        return restaurant, tagged_desc, menu_items

    @staticmethod
    async def search_dishes(
        session: AsyncSession,
        user: User,
        filters: DishSearchFilters,
        settings: Settings | None = None,
    ) -> tuple[list[MenuDishItem], int]:
        """Filter dishes server-side while enforcing authenticated user safety."""
        speed_kmh = settings.eta_speed_kmh if settings else DEFAULT_SPEED_KMH
        buffer_minutes = float(settings.eta_buffer_minutes) if settings else DEFAULT_BUFFER_MINUTES

        if filters.diet is not None:
            validate_diet(filters.diet)

        stmt = select(Dish, Restaurant).join(Restaurant, Dish.restaurant_id == Restaurant.id)
        if filters.restaurant_id:
            stmt = stmt.where(Dish.restaurant_id == filters.restaurant_id.strip())
        if filters.city:
            stmt = stmt.where(Restaurant.city.ilike(filters.city.strip()))
        if filters.cuisine:
            stmt = stmt.where(Restaurant.cuisine.ilike(filters.cuisine.strip()))
        if filters.veg_type is not None:
            stmt = stmt.where(Dish.veg_type == filters.veg_type)
        if filters.jain_friendly is not None:
            stmt = stmt.where(Dish.jain_friendly.is_(filters.jain_friendly))
        if filters.max_price is not None:
            stmt = stmt.where(Dish.price <= filters.max_price)
        if filters.min_price is not None:
            stmt = stmt.where(Dish.price >= filters.min_price)
        if filters.spice_level is not None:
            stmt = stmt.where(Dish.spice_level == filters.spice_level)
        if filters.max_spice is not None:
            stmt = stmt.where(Dish.spice_level <= filters.max_spice)
        if filters.min_rating is not None:
            stmt = stmt.where(Dish.rating >= filters.min_rating)
        if filters.q:
            stmt = stmt.where(Dish.name.ilike(f"%{filters.q.strip()}%"))

        stmt = stmt.order_by(Dish.rating.desc(), Dish.id.asc())
        rows = (await session.execute(stmt)).all()

        matched: list[MenuDishItem] = []
        for dish, restaurant in rows:
            # Always evaluate authenticated user diet, allergens, and restaurant openness.
            safety = evaluate_dish_safety(
                diet=user.diet,
                user_allergens=list(user.allergens),
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                dish_allergens=dish.allergens,
                is_open=restaurant.is_open,
            )
            if filters.safe_only and not safety.is_safe:
                continue

            if filters.diet is not None and not is_diet_compatible(
                filters.diet, dish.veg_type, dish.jain_friendly
            ):
                continue

            user_lat, user_lng = _resolve_user_coords_with_restaurant_fallback(user, restaurant)
            eta = compute_delivery_eta_minutes(
                prep_minutes=dish.prep_minutes,
                restaurant_lat=restaurant.lat,
                restaurant_lng=restaurant.lng,
                delivery_lat=user_lat,
                delivery_lng=user_lng,
                speed_kmh=speed_kmh,
                buffer_minutes=buffer_minutes,
            )
            if filters.max_eta_minutes is not None and eta > filters.max_eta_minutes:
                continue

            matched.append(
                MenuDishItem(
                    dish=dish,
                    restaurant=restaurant,
                    estimated_eta_minutes=eta,
                    is_safe_for_user=safety.is_safe,
                    blocked_reasons=safety.blocked_reasons,
                )
            )

        total_matched = len(matched)
        paged = matched[filters.offset : filters.offset + filters.limit]
        return paged, total_matched
