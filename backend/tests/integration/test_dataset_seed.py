"""Integration tests for Alembic schema constraints and idempotent dataset seeding."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.models import Dish, Restaurant
from app.db.seed import seed_database


def _get_integration_db_url() -> str | None:
    return os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")


@pytest.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    db_url = _get_integration_db_url()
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
        async with factory() as session:
            yield session
    finally:
        await engine.dispose()


async def test_idempotent_seeding_and_preserved_records(db_session: AsyncSession) -> None:
    first = await seed_database(db_session)
    second = await seed_database(db_session)

    assert first.total_restaurants_in_db == 120
    assert first.total_dishes_in_db == 3000
    assert second.restaurants_inserted == 0
    assert second.dishes_inserted == 0
    assert second.total_restaurants_in_db == 120
    assert second.total_dishes_in_db == 3000

    zero_spice = (
        await db_session.execute(
            select(func.count()).select_from(Dish).where(Dish.spice_level == 0)
        )
    ).scalar_one()
    assert zero_spice == 430

    price_bands = set(
        (await db_session.execute(select(Restaurant.price_band).distinct())).scalars().all()
    )
    assert price_bands == {1, 2, 3}

    rava_upma_ids = (
        (
            await db_session.execute(
                select(Dish.id)
                .where(Dish.restaurant_id == "R001", Dish.name == "Rava Upma")
                .order_by(Dish.id)
            )
        )
        .scalars()
        .all()
    )
    assert rava_upma_ids == ["D0003", "D0004"]


async def test_db_rejects_price_band_4_and_invalid_spice(db_session: AsyncSession) -> None:
    await seed_database(db_session)

    async with db_session.begin_nested() as sp:
        with pytest.raises(IntegrityError):
            await db_session.execute(
                text(
                    "INSERT INTO restaurants "
                    "(id, name, city, cuisine, description, lat, lng, rating, open_hours, "
                    "is_open, price_band) "
                    "VALUES ('R999', 'Bad', 'Pune', 'Healthy', 'desc', 18.5, 73.8, 4.0, "
                    "'10:00-23:00', true, 4)"
                )
            )
        await sp.rollback()

    async with db_session.begin_nested() as sp:
        with pytest.raises(IntegrityError):
            await db_session.execute(
                text(
                    "INSERT INTO dishes "
                    "(id, restaurant_id, name, veg_type, jain_friendly, spice_level, "
                    "allergens, price, prep_minutes, rating) "
                    "VALUES ('D9999', 'R001', 'Bad Spice', 'veg', true, 6, '{}', 100, 10, 4.0)"
                )
            )
        await sp.rollback()
