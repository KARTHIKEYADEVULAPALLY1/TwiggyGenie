"""Authentication and evaluator token provisioning routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    AuthResponse,
    EvalTokenNestedRequest,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    RegisterRequest,
    UserProfileResponse,
)
from app.auth.dependencies import enforce_rate_limit, get_runtime_settings
from app.auth.security import create_access_token, hash_password, verify_password
from app.config import Settings
from app.db.models import User
from app.db.session import get_db_session
from app.errors import AuthenticationError, ConflictError
from app.services.profile_service import validate_coordinates_pair

router = APIRouter(tags=["auth"])


@router.post(
    "/auth/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_rate_limit("auth_register"))],
)
async def register_user(
    payload: RegisterRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> AuthResponse:
    """Register a normal user account and return a JWT Bearer token."""
    validate_coordinates_pair(payload.delivery_lat, payload.delivery_lng)

    existing = await session.execute(select(User.id).where(User.email == payload.email))
    if existing.scalar_one_or_none() is not None:
        raise ConflictError(
            "An account with this email already exists.",
            code="EMAIL_ALREADY_REGISTERED",
        )

    user = User(
        email=payload.email,
        password_hash=hash_password(payload.password),
        is_eval_user=False,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
        delivery_address=payload.delivery_address,
        delivery_lat=payload.delivery_lat,
        delivery_lng=payload.delivery_lng,
    )
    session.add(user)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise ConflictError(
            "An account with this email already exists.",
            code="EMAIL_ALREADY_REGISTERED",
        ) from exc
    await session.refresh(user)

    token = create_access_token(user.id, settings)
    return AuthResponse(token=token, user=UserProfileResponse.from_user(user))


@router.post(
    "/auth/login",
    response_model=AuthResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(enforce_rate_limit("auth_login"))],
)
async def login_user(
    payload: LoginRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> AuthResponse:
    """Authenticate an existing normal user and return a JWT Bearer token."""
    result = await session.execute(
        select(User).where(User.email == payload.email, User.is_eval_user.is_(False))
    )
    user = result.scalar_one_or_none()
    if user is None or not user.password_hash or not verify_password(
        payload.password, user.password_hash
    ):
        raise AuthenticationError("Invalid email or password.", code="INVALID_CREDENTIALS")

    token = create_access_token(user.id, settings)
    return AuthResponse(token=token, user=UserProfileResponse.from_user(user))


@router.post(
    "/api/eval/token",
    response_model=EvalTokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(enforce_rate_limit("eval_token"))],
)
async def create_eval_token(
    payload: EvalTokenRequest | EvalTokenNestedRequest,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    settings: Annotated[Settings, Depends(get_runtime_settings)],
) -> EvalTokenResponse:
    """Mandatory evaluator endpoint: provision a fresh isolated user and return a Bearer token."""
    profile = payload.profile if isinstance(payload, EvalTokenNestedRequest) else payload
    user = User(
        email=None,
        password_hash=None,
        is_eval_user=True,
        diet=profile.diet,
        allergens=profile.allergens,
        city=profile.city,
        budget=profile.budget,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)

    token = create_access_token(user.id, settings)
    return EvalTokenResponse(token=token)
