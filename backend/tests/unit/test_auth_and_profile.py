"""Unit and API contract tests for Phase 3 auth, /api/eval/token, and ProfileService."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth.rate_limit import ProcessLocalRateLimiter
from app.auth.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.config import Settings
from app.db.models import User
from app.db.session import get_db_session
from app.errors import AuthenticationError, DomainValidationError, RateLimitError
from app.main import create_app
from app.services.profile_service import (
    ProfileService,
    ProfileUpdateInput,
    compute_profile_hash,
    validate_budget_nullable,
    validate_diet_strict,
)


def _test_settings(**overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "DATABASE_URL": None,
        "JWT_SECRET_KEY": "test-only-jwt-secret-key-at-least-32-bytes",
        "JWT_ALGORITHM": "HS256",
        "JWT_EXPIRE_MINUTES": 60,
        "AUTH_RATE_LIMIT_MAX_REQUESTS": 50,
        "AUTH_RATE_LIMIT_WINDOW_SECONDS": 60,
    }
    defaults.update(overrides)
    return Settings(**defaults)


class _FakeResult:
    def __init__(self, value: Any, rowcount: int = 0) -> None:
        self._value = value
        self.rowcount = rowcount

    def scalar_one_or_none(self) -> Any:
        return self._value


class InMemoryUserSession:
    """Minimal async session double backing unit API contract tests without a live DB."""

    def __init__(self) -> None:
        self.users: dict[uuid.UUID, User] = {}
        self._pending: list[User] = []

    def add(self, obj: User) -> None:
        if obj.id is None:
            obj.id = uuid.uuid4()
        if obj.allergens is None:
            obj.allergens = []
        self._pending.append(obj)

    async def commit(self) -> None:
        for obj in self._pending:
            self.users[obj.id] = obj
        self._pending.clear()

    async def rollback(self) -> None:
        self._pending.clear()

    async def refresh(self, obj: User) -> None:
        return None

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql_text = str(stmt)
        if "to_regclass" in sql_text:
            return _FakeResult(None)

        where_part = sql_text.split("WHERE", 1)[1] if "WHERE" in sql_text else ""
        compiled = stmt.compile()
        bound = compiled.params
        if "users.email" in where_part:
            email = next((v for k, v in bound.items() if k.startswith("email")), None)
            is_eval_filter = "is_eval_user" in where_part
            for user in self.users.values():
                if user.email == email and (not is_eval_filter or not user.is_eval_user):
                    if sql_text.startswith("SELECT users.id \nFROM") or sql_text.startswith(
                        "SELECT users.id FROM"
                    ):
                        return _FakeResult(user.id)
                    return _FakeResult(user)
            return _FakeResult(None)

        if "users.id" in where_part:
            uid = next((v for k, v in bound.items() if k.startswith("id")), None)
            if isinstance(uid, str):
                uid = uuid.UUID(uid)
            return _FakeResult(self.users.get(uid))

        return _FakeResult(None)


def _make_test_app(fake_session: InMemoryUserSession, **settings_overrides: Any) -> Any:
    app = create_app(_test_settings(**settings_overrides))

    async def _override_session() -> AsyncIterator[Any]:
        yield fake_session

    app.dependency_overrides[get_db_session] = _override_session
    return app


def test_password_hashing_and_jwt_validation() -> None:
    hashed = hash_password("StrongPass123!")
    assert hashed != "StrongPass123!"
    assert verify_password("StrongPass123!", hashed) is True
    assert verify_password("WrongPass!", hashed) is False

    settings = _test_settings()
    uid = uuid.uuid4()
    token = create_access_token(uid, settings)
    assert decode_access_token(token, settings) == uid

    expired_token = create_access_token(uid, settings, expires_delta=timedelta(seconds=-5))
    with pytest.raises(AuthenticationError, match="expired"):
        decode_access_token(expired_token, settings)

    other_settings = _test_settings(JWT_SECRET_KEY="different-secret-key-at-least-32-bytes")
    with pytest.raises(AuthenticationError, match="Invalid bearer token"):
        decode_access_token(token, other_settings)

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        create_access_token(uid, _test_settings(JWT_SECRET_KEY=None))


def test_profile_hash_includes_delivery_address_and_normalizes_fields() -> None:
    uid = uuid.uuid4()
    u1 = User(
        id=uid,
        diet="veg",
        allergens=["Peanut", "dairy"],
        city="Bengaluru",
        budget=500,
        delivery_address="12 MG Road, Bengaluru",
        delivery_lat=12.97,
        delivery_lng=77.59,
    )
    u2 = User(
        id=uid,
        diet="veg",
        allergens=["dairy", "peanut"],
        city="Bengaluru",
        budget=500,
        delivery_address="  12   mg road, bengaluru ",
        delivery_lat=12.97,
        delivery_lng=77.59,
    )
    u3 = User(
        id=uid,
        diet="veg",
        allergens=["dairy", "peanut"],
        city="Bengaluru",
        budget=500,
        delivery_address="99 Indiranagar, Bengaluru",
        delivery_lat=12.97,
        delivery_lng=77.59,
    )

    assert compute_profile_hash(u1) == compute_profile_hash(u2)
    assert compute_profile_hash(u1) != compute_profile_hash(u3)


def test_strict_diet_and_nullable_budget_validators() -> None:
    for diet in ("veg", "jain", "eggetarian", "nonveg"):
        assert validate_diet_strict(diet) == diet

    with pytest.raises(DomainValidationError):
        validate_diet_strict("vegan")

    assert validate_budget_nullable(None) is None
    assert validate_budget_nullable(400) == 400
    for bad in (0, -1, -500):
        with pytest.raises(DomainValidationError):
            validate_budget_nullable(bad)


def test_process_local_rate_limiter() -> None:
    limiter = ProcessLocalRateLimiter(max_requests=2, window_seconds=60)
    limiter.check("eval_token", "127.0.0.1")
    limiter.check("eval_token", "127.0.0.1")
    with pytest.raises(RateLimitError):
        limiter.check("eval_token", "127.0.0.1")
    # Separate IP/bucket remains unaffected.
    limiter.check("eval_token", "10.0.0.2")
    limiter.check("auth_login", "127.0.0.1")


async def test_eval_token_contract_omitted_null_and_invalid_inputs() -> None:
    session = InMemoryUserSession()
    app = _make_test_app(session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Omitted budget -> stored as None (SQL NULL), never invented default.
        r1 = await client.post(
            "/api/eval/token",
            json={"diet": "eggetarian", "allergens": ["peanut"], "city": "Bengaluru"},
        )
        assert r1.status_code == 201
        token1 = r1.json()["token"]
        assert isinstance(token1, str) and len(token1) > 20

        # Explicit null budget -> stored as None.
        r2 = await client.post(
            "/api/eval/token",
            json={"diet": "jain", "allergens": [], "city": "Mumbai", "budget": None},
        )
        assert r2.status_code == 201
        token2 = r2.json()["token"]
        assert token2 != token1

        # Positive budget -> persisted.
        r3 = await client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["dairy"], "city": "Pune", "budget": 400},
        )
        assert r3.status_code == 201
        token3 = r3.json()["token"]

        # Verify each token resolves to a distinct fresh isolated user.
        p1 = await client.get("/api/profile", headers={"Authorization": f"Bearer {token1}"})
        p2 = await client.get("/api/profile", headers={"Authorization": f"Bearer {token2}"})
        p3 = await client.get("/api/profile", headers={"Authorization": f"Bearer {token3}"})
        assert p1.status_code == 200 and p1.json()["budget"] is None
        assert p1.json()["diet"] == "eggetarian"
        assert p1.json()["using_city_centroid_fallback"] is True
        assert p2.status_code == 200 and p2.json()["budget"] is None
        assert p3.status_code == 200 and p3.json()["budget"] == 400
        assert len({p1.json()["id"], p2.json()["id"], p3.json()["id"]}) == 3

        # Unsupported diet -> 422.
        bad_diet = await client.post(
            "/api/eval/token",
            json={"diet": "vegan", "allergens": [], "city": "Delhi"},
        )
        assert bad_diet.status_code == 422

        # Budget <= 0 -> 422.
        for bad_budget in (0, -100):
            bad_b = await client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": [], "city": "Delhi", "budget": bad_budget},
            )
            assert bad_b.status_code == 422

        # Missing required fields -> 422.
        missing = await client.post("/api/eval/token", json={"diet": "veg"})
        assert missing.status_code == 422

        # Nested competition spec payload {"profile": {...}} -> 201 and persists fields
        r_nested = await client.post(
            "/api/eval/token",
            json={
                "profile": {
                    "diet": "eggetarian",
                    "allergens": ["peanut"],
                    "city": "Hyderabad",
                    "budget": 600,
                }
            },
        )
        assert r_nested.status_code == 201
        tok_nested = r_nested.json()["token"]
        p_nested = await client.get(
            "/api/profile", headers={"Authorization": f"Bearer {tok_nested}"}
        )
        assert p_nested.status_code == 200
        assert p_nested.json()["diet"] == "eggetarian"
        assert p_nested.json()["allergens"] == ["peanut"]
        assert p_nested.json()["city"] == "Hyderabad"
        assert p_nested.json()["budget"] == 600

        # Nested payload with omitted budget -> SQL NULL (None)
        r_nested_null = await client.post(
            "/api/eval/token",
            json={"profile": {"diet": "veg", "allergens": [], "city": "Chennai"}},
        )
        assert r_nested_null.status_code == 201
        p_nested_null = await client.get(
            "/api/profile",
            headers={"Authorization": f"Bearer {r_nested_null.json()['token']}"},
        )
        assert p_nested_null.status_code == 200 and p_nested_null.json()["budget"] is None

        # Nested payload with invalid diet -> 422
        bad_nested_diet = await client.post(
            "/api/eval/token",
            json={"profile": {"diet": "vegan", "allergens": [], "city": "Hyderabad"}},
        )
        assert bad_nested_diet.status_code == 422

        # Nested payload with budget <= 0 -> 422
        bad_nested_budget = await client.post(
            "/api/eval/token",
            json={"profile": {"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 0}},
        )
        assert bad_nested_budget.status_code == 422

        # Extra unexpected keys rejected on both flat and nested payloads -> 422
        extra_flat = await client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Delhi", "unexpected": True},
        )
        assert extra_flat.status_code == 422

        extra_nested_outer = await client.post(
            "/api/eval/token",
            json={
                "profile": {"diet": "veg", "allergens": [], "city": "Delhi"},
                "unexpected": True,
            },
        )
        assert extra_nested_outer.status_code == 422

        extra_nested_inner = await client.post(
            "/api/eval/token",
            json={
                "profile": {
                    "diet": "veg",
                    "allergens": [],
                    "city": "Delhi",
                    "unexpected": True,
                }
            },
        )
        assert extra_nested_inner.status_code == 422

        # Mixed flat + nested payload -> 422
        mixed = await client.post(
            "/api/eval/token",
            json={
                "diet": "veg",
                "profile": {"diet": "veg", "allergens": [], "city": "Delhi"},
            },
        )
        assert mixed.status_code == 422


async def test_register_login_profile_isolation_and_auth_failures() -> None:
    session = InMemoryUserSession()
    app = _make_test_app(session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Unauthenticated profile access -> 401.
        assert (await client.get("/api/profile")).status_code == 401
        assert (
            await client.get("/api/profile", headers={"Authorization": "Bearer not-a-jwt"})
        ).status_code == 401

        reg_a = await client.post(
            "/auth/register",
            json={
                "email": "alice@example.com",
                "password": "Password123!",
                "diet": "jain",
                "allergens": ["peanut"],
                "city": "Mumbai",
            },
        )
        assert reg_a.status_code == 201
        token_a = reg_a.json()["token"]
        assert reg_a.json()["user"]["budget"] is None

        # Duplicate email -> 409.
        dup = await client.post(
            "/auth/register",
            json={
                "email": "alice@example.com",
                "password": "Password123!",
                "diet": "veg",
                "allergens": [],
                "city": "Mumbai",
            },
        )
        assert dup.status_code == 409

        # Wrong password -> 401; valid login -> 200.
        bad_login = await client.post(
            "/auth/login",
            json={"email": "alice@example.com", "password": "WrongPassword!"},
        )
        assert bad_login.status_code == 401

        good_login = await client.post(
            "/auth/login",
            json={"email": "alice@example.com", "password": "Password123!"},
        )
        assert good_login.status_code == 200

        reg_b = await client.post(
            "/auth/register",
            json={
                "email": "bob@example.com",
                "password": "Password456!",
                "diet": "nonveg",
                "allergens": ["dairy"],
                "city": "Delhi",
                "budget": 750,
            },
        )
        assert reg_b.status_code == 201
        token_b = reg_b.json()["token"]

        # Updating User A's profile does not affect User B, and rejects extra user_id tampering.
        tamper = await client.patch(
            "/api/profile",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"user_id": reg_b.json()["user"]["id"], "diet": "nonveg"},
        )
        assert tamper.status_code == 422

        patch_a = await client.patch(
            "/api/profile",
            headers={"Authorization": f"Bearer {token_a}"},
            json={"delivery_address": "10 Marine Drive, Mumbai", "budget": 900},
        )
        assert patch_a.status_code == 200
        assert patch_a.json()["delivery_address"] == "10 Marine Drive, Mumbai"
        assert patch_a.json()["budget"] == 900

        prof_b = await client.get("/api/profile", headers={"Authorization": f"Bearer {token_b}"})
        assert prof_b.status_code == 200
        assert prof_b.json()["diet"] == "nonveg"
        assert prof_b.json()["budget"] == 750
        assert prof_b.json()["delivery_address"] is None


async def test_profile_update_triggers_confirmation_invalidation_hook() -> None:
    session = InMemoryUserSession()
    user = User(
        id=uuid.uuid4(),
        email="hook@example.com",
        password_hash="h",
        diet="veg",
        allergens=[],
        city="Bengaluru",
        budget=500,
    )
    session.users[user.id] = user

    calls: list[tuple[uuid.UUID, str]] = []
    original = ProfileService.invalidate_outstanding_confirmations

    async def _spy(
        _sess: Any, uid: uuid.UUID, *, reason: str = "PROFILE_MODIFIED"
    ) -> int:
        calls.append((uid, reason))
        return 1

    ProfileService.invalidate_outstanding_confirmations = staticmethod(_spy)  # type: ignore[assignment]
    try:
        updated, invalidated = await ProfileService.update_profile(
            session,  # type: ignore[arg-type]
            user.id,
            ProfileUpdateInput(
                fields_set=frozenset({"delivery_address"}),
                delivery_address="42 Church Street, Bengaluru",
            ),
        )
        assert updated.delivery_address == "42 Church Street, Bengaluru"
        assert invalidated is True
        assert calls == [(user.id, "PROFILE_MODIFIED")]
    finally:
        ProfileService.invalidate_outstanding_confirmations = original  # type: ignore[method-assign]


async def test_rate_limit_enforced_per_app_instance() -> None:
    session = InMemoryUserSession()
    app = _make_test_app(
        session,
        AUTH_RATE_LIMIT_MAX_REQUESTS=2,
        AUTH_RATE_LIMIT_WINDOW_SECONDS=60,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(2):
            r = await client.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
            )
            assert r.status_code == 201
        r_limited = await client.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Bengaluru"},
        )
        assert r_limited.status_code == 429
        assert r_limited.json()["error"]["code"] == "RATE_LIMIT_EXCEEDED"
