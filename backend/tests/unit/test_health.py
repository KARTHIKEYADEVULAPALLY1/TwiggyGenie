"""Unit tests for Phase 1 foundation (/health and CORS)."""

from unittest.mock import AsyncMock, patch

from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


async def test_health_returns_ok_when_db_not_configured() -> None:
    app = create_app(Settings(DATABASE_URL=None, CORS_ORIGINS="http://localhost:5173"))
    with patch("app.main.check_database_readiness", new=AsyncMock(return_value="not_configured")):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "not_configured"}


async def test_health_returns_ok_when_db_ready() -> None:
    app = create_app(Settings(DATABASE_URL="postgresql+asyncpg://u:p@localhost/db"))
    with patch("app.main.check_database_readiness", new=AsyncMock(return_value="ok")):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "ok"}


async def test_health_returns_503_when_db_unavailable() -> None:
    app = create_app(Settings(DATABASE_URL="postgresql+asyncpg://u:p@localhost/db"))
    with patch("app.main.check_database_readiness", new=AsyncMock(return_value="unavailable")):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/health")

    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "database": "unavailable"}
