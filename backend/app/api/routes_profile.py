"""Authenticated user profile routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import ProfilePatchResponse, ProfileUpdateRequest, UserProfileResponse
from app.auth.dependencies import get_current_user
from app.db.models import User
from app.db.session import get_db_session
from app.services.profile_service import ProfileService, ProfileUpdateInput

router = APIRouter(prefix="/api/profile", tags=["profile"])


@router.get("", response_model=UserProfileResponse)
async def get_my_profile(
    current_user: Annotated[User, Depends(get_current_user)],
) -> UserProfileResponse:
    """Retrieve only the authenticated user's persisted profile preferences."""
    return UserProfileResponse.from_user(current_user)


@router.patch("", response_model=ProfilePatchResponse)
async def update_my_profile(
    payload: ProfileUpdateRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> ProfilePatchResponse:
    """Update only the authenticated user's profile and invalidate confirmations on changes."""
    update_input = ProfileUpdateInput(
        fields_set=frozenset(payload.model_fields_set),
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
        delivery_address=payload.delivery_address,
        delivery_lat=payload.delivery_lat,
        delivery_lng=payload.delivery_lng,
    )
    updated_user, invalidated = await ProfileService.update_profile(
        session,
        current_user.id,
        update_input,
    )
    base = UserProfileResponse.from_user(updated_user)
    return ProfilePatchResponse(
        **base.model_dump(),
        confirmations_invalidated=invalidated,
    )
