"""Pydantic v2 request and response schemas for Auth and Profile endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domain.constants import DietType, normalize_allergens
from app.services.profile_service import (
    compute_profile_hash,
    normalize_delivery_address,
    resolve_delivery_coordinates,
)


class RegisterRequest(BaseModel):
    """Request schema for ``POST /auth/register``."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    diet: DietType
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=64)
    budget: int | None = None
    delivery_address: str | None = None
    delivery_lat: float | None = None
    delivery_lng: float | None = None

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if "@" not in cleaned or "." not in cleaned.split("@", 1)[-1]:
            raise ValueError("Invalid email address.")
        return cleaned

    @field_validator("city")
    @classmethod
    def _clean_city(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("city cannot be empty.")
        return cleaned

    @field_validator("allergens")
    @classmethod
    def _clean_allergens(cls, value: list[str]) -> list[str]:
        return normalize_allergens(value)

    @field_validator("budget")
    @classmethod
    def _check_budget(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("budget must be greater than 0 INR when provided.")
        return value

    @field_validator("delivery_address")
    @classmethod
    def _clean_address(cls, value: str | None) -> str | None:
        return normalize_delivery_address(value)


class LoginRequest(BaseModel):
    """Request schema for ``POST /auth/login``."""

    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, value: str) -> str:
        return value.strip().lower()


class EvalTokenRequest(BaseModel):
    """Exact contract for ``POST /api/eval/token`` (PRD AC-2 / API.md §2.1)."""

    model_config = ConfigDict(extra="forbid")

    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str]
    city: str = Field(min_length=1, max_length=64)
    budget: int | None = None

    @field_validator("city")
    @classmethod
    def _clean_city(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("city cannot be empty.")
        return cleaned

    @field_validator("allergens")
    @classmethod
    def _clean_allergens(cls, value: list[str]) -> list[str]:
        return normalize_allergens(value)

    @field_validator("budget")
    @classmethod
    def _check_budget(cls, value: int | None) -> int | None:
        if value is not None and value <= 0:
            raise ValueError("budget must be greater than 0 INR when provided.")
        return value


class EvalTokenNestedRequest(BaseModel):
    """Nested competition spec wrapper for ``POST /api/eval/token``."""

    model_config = ConfigDict(extra="forbid")

    profile: EvalTokenRequest


class EvalTokenResponse(BaseModel):
    """Response schema for ``POST /api/eval/token``."""

    token: str


class ProfileUpdateRequest(BaseModel):
    """Partial update payload for ``PATCH /api/profile``."""

    model_config = ConfigDict(extra="forbid")

    diet: DietType | None = None
    allergens: list[str] | None = None
    city: str | None = None
    budget: int | None = None
    delivery_address: str | None = None
    delivery_lat: float | None = None
    delivery_lng: float | None = None


class UserProfileResponse(BaseModel):
    """Authenticated user profile representation."""

    id: uuid.UUID
    email: str | None
    is_eval_user: bool
    diet: DietType
    allergens: list[str]
    city: str
    budget: int | None
    delivery_address: str | None
    delivery_lat: float | None
    delivery_lng: float | None
    resolved_lat: float | None
    resolved_lng: float | None
    using_city_centroid_fallback: bool
    profile_hash: str

    @classmethod
    def from_user(cls, user: object) -> UserProfileResponse:
        from app.db.models import User

        assert isinstance(user, User)
        resolved_lat, resolved_lng, using_fallback = resolve_delivery_coordinates(user)
        return cls(
            id=user.id,
            email=user.email,
            is_eval_user=user.is_eval_user,
            diet=user.diet,  # type: ignore[arg-type]
            allergens=list(user.allergens),
            city=user.city,
            budget=user.budget,
            delivery_address=user.delivery_address,
            delivery_lat=user.delivery_lat,
            delivery_lng=user.delivery_lng,
            resolved_lat=resolved_lat,
            resolved_lng=resolved_lng,
            using_city_centroid_fallback=using_fallback,
            profile_hash=compute_profile_hash(user),
        )


class AuthResponse(BaseModel):
    """Response schema for ``POST /auth/register`` and ``POST /auth/login``."""

    token: str
    user: UserProfileResponse


class ProfilePatchResponse(UserProfileResponse):
    """Response schema for ``PATCH /api/profile`` including invalidation signal."""

    confirmations_invalidated: bool = False


class RestaurantSummaryResponse(BaseModel):
    """Restaurant catalog item with untrusted description tagging."""

    id: str
    name: str
    city: str
    cuisine: str
    description: str
    description_untrusted: bool = True
    tagged_description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    eta_min_minutes: int | None = None
    matching_dish_count: int | None = None


class RestaurantListResponse(BaseModel):
    """Paginated restaurant discovery response."""

    restaurants: list[RestaurantSummaryResponse]
    total_matched: int


class DishItemResponse(BaseModel):
    """Dish record with server-computed user safety and ``blocked_reasons``."""

    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    estimated_eta_minutes: int
    is_safe_for_user: bool
    blocked_reasons: list[str]


class RestaurantMenuResponse(BaseModel):
    """Response schema for ``GET /api/restaurants/{restaurant_id}/menu``."""

    restaurant: RestaurantSummaryResponse
    dishes: list[DishItemResponse]


class DishSearchResponse(BaseModel):
    """Paginated response schema for ``GET /api/dishes``."""

    dishes: list[DishItemResponse]
    total_matched: int


class AddCartItemRequest(BaseModel):
    """Request schema for ``POST /api/cart/items``."""

    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=10)
    quantity: int = Field(default=1, gt=0)
    replace_existing: bool = False


class UpdateCartItemRequest(BaseModel):
    """Request schema for ``PATCH /api/cart/items/{dish_id}``."""

    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=0)


class CartLineResponse(BaseModel):
    """Single item in a user's cart."""

    dish_id: str
    name: str
    unit_price: int
    prep_minutes: int
    quantity: int
    line_total: int


class CartResponse(BaseModel):
    """Response schema for ``GET /api/cart``."""

    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLineResponse]
    total_amount: int
    max_prep_minutes: int | None
    estimated_eta_minutes: int | None
    version: int


class CartMutationResponse(CartResponse):
    """Response schema for cart mutations including confirmation-invalidation flag."""

    previous_confirmations_invalidated: bool = False


class PreviewOrderResponse(BaseModel):
    """Response schema for ``POST /api/orders/preview``."""

    confirmation_token: str
    expires_at: datetime
    restaurant_id: str
    restaurant_name: str
    delivery_address: str | None
    items: list[CartLineResponse]
    total_amount: int
    max_prep_minutes: int
    eta_minutes: int
    requires_additional_confirmation: bool


class RenewConfirmationRequest(BaseModel):
    """Request schema for ``POST /api/orders/renew-confirmation``."""

    model_config = ConfigDict(extra="forbid")

    confirmation_token: str = Field(min_length=1)


class RenewConfirmationResponse(BaseModel):
    """Response schema for ``POST /api/orders/renew-confirmation``."""

    renewed_confirmation_token: str
    expires_at: datetime
    total_amount: int
    parent_confirmation_valid: bool = True


class PlaceOrderRequest(BaseModel):
    """Request schema for ``POST /api/orders``; extra boolean bypass fields forbidden."""

    model_config = ConfigDict(extra="forbid")

    confirmation_token: str = Field(min_length=1)
    renewed_confirmation_token: str | None = None


class OrderItemResponse(BaseModel):
    """Persisted order item snapshot."""

    dish_id: str
    dish_name: str
    unit_price: int
    prep_minutes: int
    quantity: int


class OrderResponse(BaseModel):
    """Response schema for placed/tracked/cancelled orders."""

    order_id: uuid.UUID
    restaurant_id: str
    status: Literal[
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
        "CANCELLED",
    ]
    total_amount: int
    prep_minutes: int
    eta_minutes: int
    delivery_address: str | None
    items: list[OrderItemResponse]
    status_updated_at: datetime
    created_at: datetime
    is_simulated_tracking: bool = True


class OrderListResponse(BaseModel):
    """Response schema for ``GET /api/orders``."""

    orders: list[OrderResponse]


class GenieChatRequest(BaseModel):
    """Request schema for ``POST /api/genie/chat/stream``."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=2000)
    session_id: uuid.UUID | None = None


class GenieMessageResponse(BaseModel):
    """Redacted Genie chat turn record."""

    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    tool_traces: list[dict[str, object]]
    created_at: datetime


class GenieSessionHistoryResponse(BaseModel):
    """Authenticated user's Genie session with ordered redacted messages."""

    session_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
    messages: list[GenieMessageResponse]


class GenieHistoryResponse(BaseModel):
    """Response schema for ``GET /api/genie/history``."""

    sessions: list[GenieSessionHistoryResponse]
