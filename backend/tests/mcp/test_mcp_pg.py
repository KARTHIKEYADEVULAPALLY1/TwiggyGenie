"""Live PostgreSQL Streamable HTTP MCP protocol integration test."""

from __future__ import annotations

import os

import httpx2
import pytest
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from app.config import Settings
from app.db.seed import load_and_validate_datasets, seed_database
from app.db.session import dispose_engine, get_session_factory
from app.main import create_app


@pytest.mark.asyncio
async def test_pg_mcp_streamable_http_end_to_end() -> None:
    db_url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL / TEST_DATABASE_URL not configured for live PostgreSQL MCP test.")

    settings = Settings(
        DATABASE_URL=db_url,
        JWT_SECRET_KEY="pg-mcp-test-secret-key-at-least-32-bytes-long",
        ORDER_SIMULATOR_ENABLED=False,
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
            ) as rest:
                tok = (
                    await rest.post(
                        "/api/eval/token",
                        json={"diet": "veg", "allergens": ["gluten"], "city": "Bengaluru"},
                    )
                ).json()["token"]

            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {tok}"},
            ) as mcp_http:
                async with streamable_http_client(
                    "http://test/mcp",
                    http_client=mcp_http,
                ) as (read_stream, write_stream):
                    async with ClientSession(read_stream, write_stream) as mcp:
                        await mcp.initialize()
                        added = await mcp.call_tool(
                            "add_to_cart",
                            {"dish_id": "D0001", "quantity": 1},
                        )
                        assert added.is_error is False
                        assert added.structured_content is not None
                        assert added.structured_content["status"] == "ADDED"

                        prev = await mcp.call_tool("preview_order", {})
                        assert prev.is_error is False
                        assert prev.structured_content is not None
                        tok_prev = prev.structured_content["confirmation_token"]

                        placed = await mcp.call_tool(
                            "place_order",
                            {"confirmation_token": tok_prev},
                        )
                        assert placed.is_error is False
                        assert placed.structured_content is not None
                        assert placed.structured_content["status"] == "PLACED"
    finally:
        await dispose_engine()
