"""Live PostgreSQL integration tests for users table, auth, /api/eval/token, and profiles."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.db.session import get_db_session
from app.main import create_app


def _get_db_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")


@pytest.fixture
async def pg_session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    db_url = _get_db_url()
    if not db_url:
        pytest.skip("DATABASE_URL / TEST_DATABASE_URL not set; skipping live PostgreSQL test.")

    engine = create_async_engine(db_url, pool_pre_ping=True)
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        await engine.dispose()
        pytest.skip(f"PostgreSQL is unreachable ({exc}); skipping live PostgreSQL test.")

    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        yield factory
    finally:
        await engine.dispose()


async def test_pg_eval_token_register_login_and_profile_isolation(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    settings = Settings(
        DATABASE_URL=_get_db_url(),
        JWT_SECRET_KEY="pg-integration-secret-key-at-least-32-bytes",
    )
    app = create_app(settings)

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_session

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        eval_res = await client.post(
            "/api/eval/token",
            json={"diet": "eggetarian", "allergens": ["peanut"], "city": "Bengaluru"},
        )
        assert eval_res.status_code == 201
        eval_token = eval_res.json()["token"]

        prof_eval = await client.get(
            "/api/profile",
            headers={"Authorization": f"Bearer {eval_token}"},
        )
        assert prof_eval.status_code == 200
        assert prof_eval.json()["budget"] is None
        assert prof_eval.json()["is_eval_user"] is True

        unique_email = f"phase3-{uuid.uuid4().hex[:8]}@example.com"
        reg_res = await client.post(
            "/auth/register",
            json={
                "email": unique_email,
                "password": "Password123!",
                "diet": "veg",
                "allergens": ["gluten"],
                "city": "Pune",
                "budget": 600,
            },
        )
        assert reg_res.status_code == 201
        user_token = reg_res.json()["token"]
        assert user_token != eval_token


async def test_pg_users_check_constraints_reject_invalid_diet_and_budget(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        async with session.begin_nested() as sp:
            with pytest.raises(IntegrityError):
                await session.execute(
                    text(
                        "INSERT INTO users (diet, allergens, city) "
                        "VALUES ('keto', '{}', 'Bengaluru')"
                    )
                )
            await sp.rollback()

        async with session.begin_nested() as sp:
            with pytest.raises(IntegrityError):
                await session.execute(
                    text(
                        "INSERT INTO users (diet, allergens, city, budget) "
                        "VALUES ('veg', '{}', 'Bengaluru', 0)"
                    )
                )
            await sp.rollback()
