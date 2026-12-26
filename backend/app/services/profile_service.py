"""Profile management, canonical profile_hash, and confirmation-invalidation hooks."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import OrderConfirmation, User
from app.domain.constants import CITY_CENTROIDS, SUPPORTED_DIETS, normalize_allergens
from app.errors import DomainValidationError, NotFoundError


@dataclass(frozen=True)
class ProfileUpdateInput:
    """Explicitly tracked partial update fields for ``PATCH /api/profile``."""

    fields_set: frozenset[str]
    diet: str | None = None
    allergens: list[str] | None = None
    city: str | None = None
    budget: int | None = None
    delivery_address: str | None = None
    delivery_lat: float | None = None
    delivery_lng: float | None = None


def validate_diet_strict(diet: str) -> str:
    """Validate ``diet`` strictly without silent fallback or reinterpretation."""
    if diet not in SUPPORTED_DIETS:
        raise DomainValidationError(
            f"Unsupported diet '{diet}'. Allowed values: {sorted(SUPPORTED_DIETS)}.",
            code="INVALID_DIET",
            details={"diet": diet, "allowed": sorted(SUPPORTED_DIETS)},
        )
    return diet


def validate_budget_nullable(budget: int | None) -> int | None:
    """Preserve None as SQL NULL; reject non-positive budgets (<= 0)."""
    if budget is None:
        return None
    if budget <= 0:
        raise DomainValidationError(
            "Budget must be strictly greater than 0 INR when provided.",
            code="INVALID_BUDGET",
            details={"budget": budget},
        )
    return budget


def validate_coordinates_pair(
    lat: float | None,
    lng: float | None,
) -> tuple[float | None, float | None]:
    """Ensure delivery latitude and longitude are either both set or both None."""
    if (lat is None) != (lng is None):
        raise DomainValidationError(
            "Both delivery_lat and delivery_lng must be provided together.",
            code="INVALID_COORDINATES",
        )
    if lat is not None and not (-90.0 <= lat <= 90.0):
        raise DomainValidationError(
            "delivery_lat must be between -90 and 90.",
            code="INVALID_COORDINATES",
        )
    if lng is not None and not (-180.0 <= lng <= 180.0):
        raise DomainValidationError(
            "delivery_lng must be between -180 and 180.",
            code="INVALID_COORDINATES",
        )
    return lat, lng


def normalize_delivery_address(address: str | None) -> str | None:
    """Normalize whitespace in delivery_address while preserving None when blank/unset."""
    if address is None:
        return None
    stripped = " ".join(address.strip().split())
    return stripped if stripped else None


def resolve_delivery_coordinates(user: User) -> tuple[float | None, float | None, bool]:
    """Return ``(lat, lng, using_city_centroid_fallback)`` for ETA calculation."""
    if user.delivery_lat is not None and user.delivery_lng is not None:
        return user.delivery_lat, user.delivery_lng, False
    centroid = CITY_CENTROIDS.get(user.city)
    if centroid is not None:
        return centroid[0], centroid[1], True
    return None, None, False


def compute_profile_hash(user: User) -> str:
    """Compute canonical SHA-256 hash of all confirmation-relevant profile fields.

    Includes ``diet``, sorted ``allergens``, ``city``, normalized ``delivery_address``,
    ``delivery_lat``, ``delivery_lng``, and ``budget`` (Fix 1).
    """
    norm_addr = normalize_delivery_address(user.delivery_address)
    canonical_payload: dict[str, Any] = {
        "diet": user.diet,
        "allergens": normalize_allergens(list(user.allergens)),
        "city": user.city.strip(),
        "delivery_address": norm_addr.lower() if norm_addr is not None else None,
        "delivery_lat": round(user.delivery_lat, 6) if user.delivery_lat is not None else None,
        "delivery_lng": round(user.delivery_lng, 6) if user.delivery_lng is not None else None,
        "budget": user.budget,
    }
    encoded = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ProfileService:
    """Per-user isolated profile service with confirmation invalidation hook."""

    @staticmethod
    async def get_profile(session: AsyncSession, user_id: uuid.UUID) -> User:
        """Fetch user profile strictly scoped by authenticated ``user_id``."""
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user is None:
            raise NotFoundError("User profile not found.")
        return user

    @staticmethod
    async def invalidate_outstanding_confirmations(
        session: AsyncSession,
        user_id: uuid.UUID,
        *,
        reason: str = "PROFILE_MODIFIED",
    ) -> int:
        """Invalidate unconsumed confirmations for ``user_id`` inside the active transaction."""
        stmt = (
            update(OrderConfirmation)
            .where(
                OrderConfirmation.user_id == user_id,
                OrderConfirmation.consumed_at.is_(None),
                OrderConfirmation.invalidated_at.is_(None),
            )
            .values(
                invalidated_at=datetime.now(UTC),
                invalidation_reason=reason,
            )
        )
        result = await session.execute(stmt)
        return int(result.rowcount or 0)

    @classmethod
    async def update_profile(
        cls,
        session: AsyncSession,
        user_id: uuid.UUID,
        update: ProfileUpdateInput,
    ) -> tuple[User, bool]:
        """Update only ``user_id``'s profile and invalidate confirmations on relevant changes.

        Returns ``(updated_user, confirmations_invalidated)``.
        """
        user = await cls.get_profile(session, user_id)
        previous_hash = compute_profile_hash(user)

        if "diet" in update.fields_set:
            if update.diet is None:
                raise DomainValidationError("diet cannot be null.", code="INVALID_DIET")
            user.diet = validate_diet_strict(update.diet)

        if "allergens" in update.fields_set:
            if update.allergens is None:
                raise DomainValidationError("allergens cannot be null.", code="INVALID_ALLERGENS")
            user.allergens = normalize_allergens(update.allergens)

        if "city" in update.fields_set:
            if update.city is None or not update.city.strip():
                raise DomainValidationError("city cannot be empty.", code="INVALID_CITY")
            user.city = update.city.strip()

        if "budget" in update.fields_set:
            user.budget = validate_budget_nullable(update.budget)

        if "delivery_address" in update.fields_set:
            user.delivery_address = normalize_delivery_address(update.delivery_address)

        next_lat = user.delivery_lat
        next_lng = user.delivery_lng
        if "delivery_lat" in update.fields_set:
            next_lat = update.delivery_lat
        if "delivery_lng" in update.fields_set:
            next_lng = update.delivery_lng
        if "delivery_lat" in update.fields_set or "delivery_lng" in update.fields_set:
            user.delivery_lat, user.delivery_lng = validate_coordinates_pair(next_lat, next_lng)

        new_hash = compute_profile_hash(user)
        profile_changed = new_hash != previous_hash

        invalidated_count = 0
        if profile_changed:
            invalidated_count = await cls.invalidate_outstanding_confirmations(
                session,
                user.id,
                reason="PROFILE_MODIFIED",
            )

        await session.commit()
        await session.refresh(user)
        return user, profile_changed and invalidated_count > 0
