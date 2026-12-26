"""Live PostgreSQL integration tests for Phase 4 catalog filters and menu safety."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.db.seed import seed_database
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


async def test_pg_catalog_search_menu_and_filters(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        await seed_database(session)

    settings = Settings(
        DATABASE_URL=_get_db_url(),
        JWT_SECRET_KEY="pg-catalog-secret-key-at-least-32-bytes",
    )
    app = create_app(settings)

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_session

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        tok_res = await client.post(
            "/api/eval/token",
            json={"diet": "jain", "allergens": ["gluten"], "city": "Bengaluru"},
        )
        assert tok_res.status_code == 201
        token = tok_res.json()["token"]

        menu_res = await client.get(
            "/api/restaurants/R001/menu",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert menu_res.status_code == 200
        assert len(menu_res.json()["dishes"]) == 25

        dishes_res = await client.get(
            "/api/dishes?city=Bengaluru&max_spice=0&limit=50",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dishes_res.status_code == 200
        for dish in dishes_res.json()["dishes"]:
            assert dish["veg_type"] == "veg"
            assert dish["jain_friendly"] is True
            assert "gluten" not in dish["allergens"]
            assert dish["spice_level"] == 0
