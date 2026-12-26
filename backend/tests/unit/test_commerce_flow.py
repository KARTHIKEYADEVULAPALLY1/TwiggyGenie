"""Unit and API/SSE contract tests for Phase 5 cart, confirmations, orders, and simulator."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth.security import create_access_token
from app.config import Settings
from app.db.models import (
    Cart,
    CartItem,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
)
from app.db.seed import load_and_validate_datasets
from app.db.session import get_db_session
from app.errors import DomainValidationError
from app.main import create_app
from app.services.confirmation_service import ConfirmationService
from app.services.order_service import OrderService
from app.services.simulator_service import OrderEventBus, OrderSimulatorService


def _load_catalog() -> tuple[dict[str, Restaurant], dict[str, Dish]]:
    r_recs, d_recs, _ = load_and_validate_datasets()
    return (
        {r.id: Restaurant(**r.model_dump()) for r in r_recs},
        {d.id: Dish(**d.model_dump()) for d in d_recs},
    )


_RESTAURANTS, _DISHES = _load_catalog()


class _FakeQueryResult:
    def __init__(self, rows: list[Any], *, rowcount: int = 0) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def scalars(self) -> _FakeQueryResult:
        return self

    def all(self) -> list[Any]:
        return self._rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None


class InMemoryCommerceSession:
    """Relational in-memory session double faithfully enforcing Phase 5 SQL operations."""

    def __init__(self) -> None:
        self.users: dict[uuid.UUID, User] = {}
        self.carts: dict[uuid.UUID, Cart] = {}
        self.cart_items: dict[uuid.UUID, CartItem] = {}
        self.confirmations: dict[uuid.UUID, OrderConfirmation] = {}
        self.orders: dict[uuid.UUID, Order] = {}
        self.order_items: dict[uuid.UUID, OrderItem] = {}
        self._pending: list[Any] = []

    def add(self, obj: Any) -> None:
        if getattr(obj, "id", None) is None:
            obj.id = uuid.uuid4()
        self._pending.append(obj)

    def add_all(self, objs: list[Any]) -> None:
        for obj in objs:
            self.add(obj)

    async def flush(self) -> None:
        for obj in self._pending:
            if isinstance(obj, User):
                self.users[obj.id] = obj
            elif isinstance(obj, Cart):
                self.carts[obj.id] = obj
            elif isinstance(obj, CartItem):
                self.cart_items[obj.id] = obj
            elif isinstance(obj, OrderConfirmation):
                self.confirmations[obj.id] = obj
            elif isinstance(obj, Order):
                self.orders[obj.id] = obj
            elif isinstance(obj, OrderItem):
                self.order_items[obj.id] = obj
        self._pending.clear()

    async def commit(self) -> None:
        await self.flush()

    async def rollback(self) -> None:
        self._pending.clear()

    async def refresh(self, obj: Any) -> None:
        return None

    async def delete(self, obj: Any) -> None:
        if isinstance(obj, CartItem):
            self.cart_items.pop(obj.id, None)

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeQueryResult:
        sql_text = str(stmt)
        bound = stmt.compile().params

        # 1. DELETE FROM cart_items
        if sql_text.startswith("DELETE FROM cart_items"):
            cart_ids = [
                c.id
                for c in self.carts.values()
                if c.id == bound.get("id_1") and c.user_id == bound.get("user_id_1")
            ]
            if not cart_ids:
                uid = next((v for k, v in bound.items() if "user_id" in k), None)
                cid = next((v for k, v in bound.items() if k.startswith("id")), None)
                cart_ids = [
                    c.id
                    for c in self.carts.values()
                    if (cid is None or c.id == cid) and (uid is None or c.user_id == uid)
                ]
            to_del = [k for k, ci in self.cart_items.items() if ci.cart_id in cart_ids]
            for k in to_del:
                self.cart_items.pop(k, None)
            return _FakeQueryResult([], rowcount=len(to_del))

        # 2. UPDATE order_confirmations
        if sql_text.startswith("UPDATE order_confirmations"):
            uid = bound.get("user_id_1")
            inv_at = bound.get("invalidated_at")
            reason = bound.get("invalidation_reason")
            count = 0
            for conf in self.confirmations.values():
                if conf.user_id == uid and conf.consumed_at is None and conf.invalidated_at is None:
                    conf.invalidated_at = inv_at
                    conf.invalidation_reason = reason
                    count += 1
            return _FakeQueryResult([], rowcount=count)

        # 3. UPDATE orders (cancel_order or simulator step_order)
        if sql_text.startswith("UPDATE orders"):
            oid = bound.get("id_1")
            order = self.orders.get(oid)
            if order is None:
                return _FakeQueryResult([], rowcount=0)

            if "status IN" in sql_text:
                # cancel_order
                uid = bound.get("user_id_1")
                if order.user_id != uid or order.status not in ("PLACED", "ACCEPTED"):
                    return _FakeQueryResult([], rowcount=0)
                order.status = bound["status"]
                order.version += 1
                order.status_updated_at = bound["status_updated_at"]
                order.next_transition_at = bound["next_transition_at"]
                return _FakeQueryResult(
                    [
                        (
                            order.id,
                            order.user_id,
                            order.status,
                            order.eta_minutes,
                            order.status_updated_at,
                        )
                    ],
                    rowcount=1,
                )

            # simulator step_order (`version_1` is the `+ 1` increment in SET, `version_2` is WHERE)
            exp_status = bound.get("status_1")
            exp_version = bound.get("version_2") if "version_2" in bound else bound.get("version_1")
            if order.status != exp_status or order.version != exp_version:
                return _FakeQueryResult([], rowcount=0)
            order.status = bound["status"]
            order.version += 1
            order.status_updated_at = bound["status_updated_at"]
            order.next_transition_at = bound["next_transition_at"]
            return _FakeQueryResult(
                [
                    (
                        order.id,
                        order.user_id,
                        order.status,
                        order.eta_minutes,
                        order.status_updated_at,
                    )
                ],
                rowcount=1,
            )

        where_part = sql_text.split("WHERE", 1)[1] if "WHERE" in sql_text else ""

        # 4. SELECT queries
        if "FROM users" in sql_text and "users.id =" in where_part:
            uid = next((v for k, v in bound.items() if k.startswith("id")), None)
            u = self.users.get(uid)
            return _FakeQueryResult([u] if u else [])

        if "FROM dishes JOIN restaurants" in sql_text:
            did = str(next((v for k, v in bound.items() if k.startswith("id")), ""))
            dish = _DISHES.get(did)
            if dish is None:
                return _FakeQueryResult([])
            return _FakeQueryResult([(dish, _RESTAURANTS[dish.restaurant_id])])

        if "FROM restaurants" in sql_text and "restaurants.id =" in where_part:
            rid = str(next((v for k, v in bound.items() if k.startswith("id")), ""))
            r = _RESTAURANTS.get(rid)
            return _FakeQueryResult([r] if r else [])

        if "FROM carts" in sql_text and "carts.user_id =" in where_part:
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            cart = next((c for c in self.carts.values() if c.user_id == uid), None)
            return _FakeQueryResult([cart] if cart else [])

        if "FROM cart_items" in sql_text and "JOIN restaurants" in sql_text:
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            did = next((v for k, v in bound.items() if k.startswith("dish_id")), None)
            rows = []
            for ci in self.cart_items.values():
                cart = self.carts.get(ci.cart_id)
                dish = _DISHES.get(ci.dish_id)
                if cart and dish and cart.user_id == uid and ci.dish_id == did:
                    rows.append((ci, cart, dish, _RESTAURANTS[dish.restaurant_id]))
            return _FakeQueryResult(rows)

        if "FROM cart_items" in sql_text and "JOIN dishes" in sql_text:
            cid = next((v for k, v in bound.items() if k.startswith("id")), None)
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            rows = []
            for ci in self.cart_items.values():
                cart = self.carts.get(ci.cart_id)
                dish = _DISHES.get(ci.dish_id)
                if cart and dish and cart.id == cid and cart.user_id == uid:
                    rows.append((ci, dish))
            rows.sort(key=lambda pair: pair[1].id)
            return _FakeQueryResult(rows)

        if "FROM cart_items" in sql_text:
            cid = next((v for k, v in bound.items() if k.startswith("id")), None)
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            rows = [
                ci.id
                for ci in self.cart_items.values()
                if (c := self.carts.get(ci.cart_id)) and c.id == cid and c.user_id == uid
            ]
            return _FakeQueryResult(rows)

        if "FROM order_confirmations" in sql_text:
            if "order_confirmations.token_hash =" in where_part:
                th = next((v for k, v in bound.items() if k.startswith("token_hash")), None)
                uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
                match = next(
                    (
                        c
                        for c in self.confirmations.values()
                        if c.token_hash == th and c.user_id == uid
                    ),
                    None,
                )
                return _FakeQueryResult([match] if match else [])
            if "order_confirmations.parent_confirmation_id =" in where_part:
                pid = next(
                    (v for k, v in bound.items() if k.startswith("parent_confirmation_id")), None
                )
                match = next(
                    (
                        c.id
                        for c in self.confirmations.values()
                        if c.parent_confirmation_id == pid and c.invalidated_at is None
                    ),
                    None,
                )
                return _FakeQueryResult([match] if match else [])

        if "FROM order_items JOIN orders" in sql_text:
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            if "order_items.order_id IN" in where_part:
                oids = set(next((v for k, v in bound.items() if k.startswith("order_id")), []))
                items = [
                    oi
                    for oi in self.order_items.values()
                    if (o := self.orders.get(oi.order_id))
                    and o.user_id == uid
                    and oi.order_id in oids
                ]
            else:
                oid = next((v for k, v in bound.items() if k.startswith("id")), None)
                items = [
                    oi
                    for oi in self.order_items.values()
                    if (o := self.orders.get(oi.order_id)) and o.id == oid and o.user_id == uid
                ]
            items.sort(key=lambda item: item.dish_id)
            return _FakeQueryResult(items)

        if "FROM orders" in sql_text:
            if "orders.id =" in where_part and "orders.user_id =" in where_part:
                oid = next((v for k, v in bound.items() if k.startswith("id")), None)
                uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
                o = self.orders.get(oid)
                if o is not None and o.user_id == uid:
                    return _FakeQueryResult([o])
                return _FakeQueryResult([])
            if "orders.id =" in where_part:
                oid = next((v for k, v in bound.items() if k.startswith("id")), None)
                o = self.orders.get(oid)
                if o is None:
                    return _FakeQueryResult([])
                return _FakeQueryResult([(o.id, o.user_id, o.status, o.version, o.eta_minutes)])
            if "orders.user_id =" in where_part:
                uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
                matched = [o for o in self.orders.values() if o.user_id == uid]
                matched.sort(key=lambda o: o.created_at, reverse=True)
                return _FakeQueryResult(matched)
            if "orders.next_transition_at <=" in where_part:
                now_val = next(
                    (v for k, v in bound.items() if k.startswith("next_transition_at")), None
                )
                due = [
                    o.id
                    for o in self.orders.values()
                    if o.status in ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY")
                    and o.next_transition_at is not None
                    and o.next_transition_at <= now_val
                ]
                return _FakeQueryResult(due)

        return _FakeQueryResult([])


def _make_commerce_app(session: InMemoryCommerceSession) -> tuple[Any, Settings, OrderEventBus]:
    settings = Settings(
        DATABASE_URL=None,
        JWT_SECRET_KEY="phase5-commerce-secret-key-at-least-32-bytes",
        CONFIRMATION_TTL_MINUTES=10,
        HIGH_VALUE_THRESHOLD_INR=2000,
        ORDER_SIMULATOR_ENABLED=False,
        ORDER_SIMULATOR_STEP_SECONDS=15.0,
    )
    app = create_app(settings)

    async def _override_session() -> AsyncIterator[Any]:
        yield session

    app.dependency_overrides[get_db_session] = _override_session
    return app, settings, app.state.order_event_bus


def test_phase5_orm_constraints_and_order_item_ownership_schema() -> None:
    checks = {c.name for c in OrderConfirmation.__table__.constraints if c.name}
    fks = {fk.name for fk in OrderConfirmation.__table__.foreign_keys if fk.name}
    indexes = {idx.name for idx in OrderConfirmation.__table__.indexes if idx.name}

    assert "ck_order_confirmations_high_value_threshold" in checks
    assert "ck_order_confirmations_parent_consistency" in checks
    assert "uq_order_confirmations_parent_binding" in checks
    assert "fk_order_confirmations_parent_binding" in fks
    assert "uq_active_renewed_per_preview" in indexes
    assert "idx_confirmations_user_active" in indexes

    # order_items must NOT have a user_id column; ownership is via orders.user_id.
    assert "user_id" not in {col.name for col in OrderItem.__table__.columns}


async def test_single_restaurant_cart_conflict_and_backend_safety() -> None:
    session = InMemoryCommerceSession()
    uid = uuid.uuid4()
    session.users[uid] = User(
        id=uid, diet="veg", allergens=["gluten"], city="Bengaluru", is_eval_user=False
    )
    app, settings, _ = _make_commerce_app(session)
    token = create_access_token(uid, settings)
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Closed restaurant R013 (D0301) -> 422 RESTAURANT_CLOSED
        r_closed = await client.post("/api/cart/items", headers=headers, json={"dish_id": "D0301"})
        assert r_closed.status_code == 422
        assert r_closed.json()["error"]["code"] == "RESTAURANT_CLOSED"

        # Diet violation (veg user adding D0002 Chettinad Chicken) -> 422 DIETARY_VIOLATION
        r_diet = await client.post("/api/cart/items", headers=headers, json={"dish_id": "D0002"})
        assert r_diet.status_code == 422
        assert r_diet.json()["error"]["code"] == "DIETARY_VIOLATION"

        # Allergen violation (gluten user adding D0003 Rava Upma) -> 422 ALLERGEN_VIOLATION
        r_allergen = await client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0003"},
        )
        assert r_allergen.status_code == 422
        assert r_allergen.json()["error"]["code"] == "ALLERGEN_VIOLATION"

        # Add valid veg gluten-free dish D0001 from R001
        ok_add = await client.post(
            "/api/cart/items", headers=headers, json={"dish_id": "D0001", "quantity": 2}
        )
        assert ok_add.status_code == 200
        assert ok_add.json()["restaurant_id"] == "R001"
        assert ok_add.json()["total_amount"] == 686

        # Adding veg gluten-free dish from R002 (D0027) without replace_existing -> 409 conflict
        conflict = await client.post(
            "/api/cart/items", headers=headers, json={"dish_id": "D0027", "quantity": 1}
        )
        assert conflict.status_code == 409
        assert conflict.json()["error"]["code"] == "CART_RESTAURANT_CONFLICT"

        cart_still_r1 = await client.get("/api/cart", headers=headers)
        assert cart_still_r1.status_code == 200
        assert cart_still_r1.json()["restaurant_id"] == "R001"
        assert cart_still_r1.json()["items"][0]["dish_id"] == "D0001"

        # Explicit replace_existing=true replaces cart cleanly
        replaced = await client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0027", "quantity": 1, "replace_existing": True},
        )
        assert replaced.status_code == 200
        assert replaced.json()["restaurant_id"] == "R002"
        assert [i["dish_id"] for i in replaced.json()["items"]] == ["D0027"]


async def test_confirmation_invalidation_expiry_replay_and_address_snapshot() -> None:
    session = InMemoryCommerceSession()
    uid = uuid.uuid4()
    user = User(
        id=uid,
        diet="veg",
        allergens=[],
        city="Bengaluru",
        delivery_address="10 MG Road",
        is_eval_user=False,
    )
    session.users[uid] = user
    app, settings, _ = _make_commerce_app(session)
    token = create_access_token(uid, settings)
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        await client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
        )

        # 1. Cart mutation invalidates prior preview confirmation
        p1 = await client.post("/api/orders/preview", headers=headers)
        assert p1.status_code == 200
        tok1 = p1.json()["confirmation_token"]
        assert p1.json()["requires_additional_confirmation"] is False

        upd = await client.patch("/api/cart/items/D0001", headers=headers, json={"quantity": 2})
        assert upd.status_code == 200
        assert upd.json()["previous_confirmations_invalidated"] is True

        stale = await client.post("/api/orders", headers=headers, json={"confirmation_token": tok1})
        assert stale.status_code == 409
        assert stale.json()["error"]["code"] == "CONFIRMATION_INVALIDATED"

        # 2. Delivery address change invalidates preview confirmation
        p2 = await client.post("/api/orders/preview", headers=headers)
        tok2 = p2.json()["confirmation_token"]
        prof_patch = await client.patch(
            "/api/profile",
            headers=headers,
            json={"delivery_address": "99 Indiranagar, Bengaluru"},
        )
        assert prof_patch.status_code == 200
        assert prof_patch.json()["confirmations_invalidated"] is True

        stale_addr = await client.post(
            "/api/orders", headers=headers, json={"confirmation_token": tok2}
        )
        assert stale_addr.status_code == 409
        assert stale_addr.json()["error"]["code"] == "CONFIRMATION_INVALIDATED"

        # 3. 10-minute expiration check (service clock > +10m)
        t0 = datetime.now(UTC)
        preview_exp = await ConfirmationService.preview_order(session, user, settings, now=t0)
        with pytest.raises(DomainValidationError, match="expired"):
            await OrderService.place_order(
                session,
                user,
                confirmation_token=preview_exp.confirmation_token,
                settings=settings,
                now=t0 + timedelta(minutes=10, seconds=1),
            )

        # 4. Valid preview -> place_order -> snapshot address -> replay rejected
        p3 = await client.post("/api/orders/preview", headers=headers)
        tok3 = p3.json()["confirmation_token"]
        placed = await client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_token": tok3},
        )
        assert placed.status_code == 201
        assert placed.json()["status"] == "PLACED"
        assert placed.json()["delivery_address"] == "99 Indiranagar, Bengaluru"

        # Re-add item and try replaying consumed token -> 409 CONFIRMATION_ALREADY_USED
        await client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 1},
        )
        replay = await client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_token": tok3},
        )
        assert replay.status_code == 409
        assert replay.json()["error"]["code"] == "CONFIRMATION_ALREADY_USED"


async def test_high_value_above_2000_requires_renew_order_confirmation_no_bypass() -> None:
    session = InMemoryCommerceSession()
    uid = uuid.uuid4()
    session.users[uid] = User(
        id=uid, diet="veg", allergens=[], city="Bengaluru", is_eval_user=False
    )
    app, settings, _ = _make_commerce_app(session)
    token = create_access_token(uid, settings)
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 7 x 343 = ₹2,401 (> ₹2,000)
        await client.post(
            "/api/cart/items",
            headers=headers,
            json={"dish_id": "D0001", "quantity": 7},
        )
        prev = await client.post("/api/orders/preview", headers=headers)
        assert prev.status_code == 200
        assert prev.json()["total_amount"] == 2401
        assert prev.json()["requires_additional_confirmation"] is True
        p_tok = prev.json()["confirmation_token"]

        # Reject missing renewed token
        no_renew = await client.post(
            "/api/orders", headers=headers, json={"confirmation_token": p_tok}
        )
        assert no_renew.status_code == 422
        assert no_renew.json()["error"]["code"] == "RENEWED_CONFIRMATION_REQUIRED"

        # Reject client-supplied boolean bypass field
        bypass = await client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_token": p_tok, "confirmed": True},
        )
        assert bypass.status_code == 422

        # Renew via dedicated endpoint
        renewed = await client.post(
            "/api/orders/renew-confirmation",
            headers=headers,
            json={"confirmation_token": p_tok},
        )
        assert renewed.status_code == 200
        r_tok = renewed.json()["renewed_confirmation_token"]

        # Second renewal attempt for same preview -> 409
        dup_renew = await client.post(
            "/api/orders/renew-confirmation",
            headers=headers,
            json={"confirmation_token": p_tok},
        )
        assert dup_renew.status_code == 409

        # Place order with both tokens -> 201 PLACED
        placed = await client.post(
            "/api/orders",
            headers=headers,
            json={"confirmation_token": p_tok, "renewed_confirmation_token": r_tok},
        )
        assert placed.status_code == 201
        assert placed.json()["total_amount"] == 2401
        assert placed.json()["status"] == "PLACED"


async def test_simulator_cancellation_isolation_and_sse_events() -> None:
    session = InMemoryCommerceSession()
    uid_a, uid_b = uuid.uuid4(), uuid.uuid4()
    user_a = User(id=uid_a, diet="veg", allergens=[], city="Bengaluru", is_eval_user=False)
    user_b = User(id=uid_b, diet="veg", allergens=[], city="Bengaluru", is_eval_user=False)
    session.users[uid_a] = user_a
    session.users[uid_b] = user_b

    app, settings, bus = _make_commerce_app(session)
    tok_a = create_access_token(uid_a, settings)
    tok_b = create_access_token(uid_b, settings)
    hdr_a = {"Authorization": f"Bearer {tok_a}"}
    hdr_b = {"Authorization": f"Bearer {tok_b}"}

    q_a = bus.subscribe(uid_a)
    q_b = bus.subscribe(uid_b)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Unauthenticated SSE -> 401
        assert (await client.get("/api/orders/events")).status_code == 401

        # User A places order 1 (to be cancelled in ACCEPTED)
        await client.post(
            "/api/cart/items",
            headers=hdr_a,
            json={"dish_id": "D0001", "quantity": 1},
        )
        p1 = await client.post("/api/orders/preview", headers=hdr_a)
        o1 = await client.post(
            "/api/orders",
            headers=hdr_a,
            json={"confirmation_token": p1.json()["confirmation_token"]},
        )
        oid1 = uuid.UUID(o1.json()["order_id"])
        assert (await q_a.get())["status"] == "PLACED"
        assert q_b.empty()

        # Cross-user track/cancel isolation -> 404
        assert (await client.get(f"/api/orders/{oid1}", headers=hdr_b)).status_code == 404
        assert (await client.post(f"/api/orders/{oid1}/cancel", headers=hdr_b)).status_code == 404
        assert q_b.empty()

        # Simulator advances PLACED -> ACCEPTED
        ev1 = await OrderSimulatorService.step_order(session, oid1, event_bus=bus)
        assert ev1 is not None and ev1.status == "ACCEPTED"
        assert (await q_a.get())["status"] == "ACCEPTED"

        # Cancel in ACCEPTED -> CANCELLED + SSE event emitted AFTER commit; User B gets nothing
        cancel_res = await client.post(f"/api/orders/{oid1}/cancel", headers=hdr_a)
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "CANCELLED"
        cancel_ev = await q_a.get()
        assert cancel_ev["status"] == "CANCELLED"
        assert cancel_ev["order_id"] == str(oid1)
        assert q_b.empty()

        # Simulator cannot overwrite CANCELLED order
        assert await OrderSimulatorService.step_order(session, oid1, event_bus=bus) is None
        assert q_a.empty()

        # Order 2 advances to PREPARING -> cancel rejected (409) & NO SSE event emitted
        await client.post(
            "/api/cart/items",
            headers=hdr_a,
            json={"dish_id": "D0001", "quantity": 1},
        )
        p2 = await client.post("/api/orders/preview", headers=hdr_a)
        o2 = await client.post(
            "/api/orders",
            headers=hdr_a,
            json={"confirmation_token": p2.json()["confirmation_token"]},
        )
        oid2 = uuid.UUID(o2.json()["order_id"])
        await q_a.get()  # PLACED

        await OrderSimulatorService.step_order(session, oid2, event_bus=bus)  # ACCEPTED
        await q_a.get()
        await OrderSimulatorService.step_order(session, oid2, event_bus=bus)  # PREPARING
        await q_a.get()

        fail_cancel = await client.post(f"/api/orders/{oid2}/cancel", headers=hdr_a)
        assert fail_cancel.status_code == 409
        assert fail_cancel.json()["error"]["code"] == "ORDER_NOT_CANCELLABLE"
        assert q_a.empty()

        # Finish progression PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
        ev_ofd = await OrderSimulatorService.step_order(session, oid2, event_bus=bus)
        assert ev_ofd is not None and ev_ofd.status == "OUT_FOR_DELIVERY"
        ev_del = await OrderSimulatorService.step_order(session, oid2, event_bus=bus)
        assert ev_del is not None and ev_del.status == "DELIVERED"
        assert await OrderSimulatorService.step_order(session, oid2, event_bus=bus) is None

        # Verify SSE endpoint emits initial snapshot + live order_status event
        asyncio.get_running_loop().call_later(
            0.05,
            bus.publish,
            uid_a,
            {
                "order_id": str(oid2),
                "status": "DELIVERED",
                "eta_minutes": 20,
                "simulated": True,
            },
        )
        async with client.stream(
            "GET",
            "/api/orders/events?keepalive_seconds=0.2&max_events=2",
            headers=hdr_a,
        ) as sse_resp:
            assert sse_resp.status_code == 200
            raw_sse = (await sse_resp.aread()).decode("utf-8")
            assert "event: snapshot" in raw_sse
            assert "event: order_status" in raw_sse
            assert '"status": "DELIVERED"' in raw_sse
            assert '"simulated": true' in raw_sse

    bus.unsubscribe(uid_a, q_a)
    bus.unsubscribe(uid_b, q_b)
