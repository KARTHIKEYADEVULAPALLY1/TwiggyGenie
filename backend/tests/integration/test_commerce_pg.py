"""Live PostgreSQL integration tests for Phase 5 cart, confirmations, orders, and simulator."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.db.seed import seed_database
from app.db.session import get_db_session
from app.main import create_app
from app.services.simulator_service import OrderSimulatorService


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


async def test_pg_full_high_value_order_and_simulator_lifecycle(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        await seed_database(session)

    settings = Settings(
        DATABASE_URL=_get_db_url(),
        JWT_SECRET_KEY="pg-phase5-secret-key-at-least-32-bytes",
        ORDER_SIMULATOR_ENABLED=False,
    )
    app = create_app(settings)

    async def _override_session() -> AsyncIterator[AsyncSession]:
        async with pg_session_factory() as session:
            yield session

    app.dependency_overrides[get_db_session] = _override_session

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        tok_res = await client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
        )
        assert tok_res.status_code == 201
        headers = {"Authorization": f"Bearer {tok_res.json()['token']}"}

        await client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 7},
        )
        prev = await client.post("/api/orders/preview", headers=headers)
        assert prev.status_code == 200
        assert prev.json()["requires_additional_confirmation"] is True
        p_tok = prev.json()["confirmation_token"]

        ren = await client.post(
            "/api/orders/renew-confirmation",
            headers=headers,
            json={"confirmation_token": p_tok},
        )
        assert ren.status_code == 200
        r_tok = ren.json()["renewed_confirmation_token"]

        placed = await client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_token": p_tok, "renewed_confirmation_token": r_tok},
        )
        assert placed.status_code == 201
        oid = uuid.UUID(placed.json()["order_id"])

        async with pg_session_factory() as sim_session:
            ev = await OrderSimulatorService.step_order(
                sim_session, oid, event_bus=app.state.order_event_bus
            )
            assert ev is not None and ev.status == "ACCEPTED"

        cancelled = await client.post(f"/api/orders/{oid}/cancel", headers=headers)
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "CANCELLED"
