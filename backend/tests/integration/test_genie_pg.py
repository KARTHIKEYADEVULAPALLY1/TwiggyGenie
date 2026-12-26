"""Live PostgreSQL integration tests for Genie sessions, persistence, and history."""

from __future__ import annotations

import os

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.db.seed import load_and_validate_datasets, seed_database
from app.db.session import dispose_engine, get_session_factory
from app.main import create_app


@pytest.mark.asyncio
async def test_pg_genie_chat_persistence_and_history() -> None:
    db_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL / TEST_DATABASE_URL not configured for live PG Genie test.")

    settings = Settings(
        DATABASE_URL=db_url,
        JWT_SECRET_KEY="pg-genie-test-secret-key-at-least-32-bytes",
        ORDER_SIMULATOR_ENABLED=False,
        LLM_PROVIDER="offline",
    )
    app = create_app(settings)

    try:
        async with app.router.lifespan_context(app):
            factory = get_session_factory()
            assert factory is not None
            r_recs, d_recs, _ = load_and_validate_datasets()
            async with factory() as session:
                await seed_database(session, r_recs, d_recs)

            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                tok = (
                    await client.post(
                        "/api/eval/token",
                        json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
                    )
                ).json()["token"]
                resp = await client.post(
                    "/api/genie/chat/stream",
                    headers={"Authorization": f"Bearer {tok}"},
                    json={"message": "show menu for R001"},
                )
                assert resp.status_code == 200
                hist = await client.get(
                    "/api/genie/history",
                    headers={"Authorization": f"Bearer {tok}"},
                )
                assert hist.status_code == 200
                assert len(hist.json()["sessions"]) == 1
    finally:
        await dispose_engine()
