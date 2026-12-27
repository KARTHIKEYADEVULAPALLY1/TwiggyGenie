"""Streamable HTTP MCP protocol tests for auth, tools, isolation, and > ₹2,000 rules."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import httpx2
from httpx import ASGITransport, AsyncClient
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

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
from app.main import create_app


def _load_real_catalog() -> tuple[list[Restaurant], list[Dish]]:
    r_recs, d_recs, _ = load_and_validate_datasets()
    return (
        [Restaurant(**r.model_dump()) for r in r_recs],
        [Dish(**d.model_dump()) for d in d_recs],
    )


_REAL_RESTAURANTS, _REAL_DISHES = _load_real_catalog()
_REST_BY_ID = {r.id: r for r in _REAL_RESTAURANTS}
_DISH_BY_ID = {d.id: d for d in _REAL_DISHES}


class _FakeMCPResult:
    def __init__(self, rows: list[Any], *, rowcount: int = 0) -> None:
        self._rows = rows
        self.rowcount = rowcount

    def scalars(self) -> _FakeMCPResult:
        return self

    def all(self) -> list[Any]:
        return self._rows

    def first(self) -> Any:
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self) -> Any:
        return self._rows[0] if self._rows else None


class InMemoryMCPSession:
    """In-memory relational test double for catalog, auth, cart, confirmations, and orders."""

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
        if isinstance(obj, User) and obj.is_eval_user is None:
            obj.is_eval_user = False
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

    async def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeMCPResult:
        sql_text = str(stmt)
        bound = stmt.compile().params
        where_part = sql_text.split("WHERE", 1)[1] if "WHERE" in sql_text else ""

        if sql_text.startswith("DELETE FROM cart_items"):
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
            return _FakeMCPResult([], rowcount=len(to_del))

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
            return _FakeMCPResult([], rowcount=count)

        if sql_text.startswith("UPDATE orders"):
            oid = bound.get("id_1")
            order = self.orders.get(oid)
            if order is None:
                return _FakeMCPResult([], rowcount=0)
            uid = bound.get("user_id_1")
            if order.user_id != uid or order.status not in ("PLACED", "ACCEPTED"):
                return _FakeMCPResult([], rowcount=0)
            order.status = bound["status"]
            order.version += 1
            order.status_updated_at = bound["status_updated_at"]
            order.next_transition_at = bound["next_transition_at"]
            return _FakeMCPResult(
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

        if "FROM users" in sql_text and "users.id =" in where_part:
            uid = next((v for k, v in bound.items() if k.startswith("id")), None)
            if isinstance(uid, str):
                uid = uuid.UUID(uid)
            u = self.users.get(uid)
            return _FakeMCPResult([u] if u else [])

        if "FROM dishes JOIN restaurants" in sql_text:
            if "dishes.id =" in where_part:
                did = str(next((v for k, v in bound.items() if k.startswith("id")), ""))
                dish = _DISH_BY_ID.get(did)
                return _FakeMCPResult([(dish, _REST_BY_ID[dish.restaurant_id])] if dish else [])
            return _FakeMCPResult(self._filter_dish_restaurant_pairs(where_part, bound))

        if "FROM restaurants" in sql_text:
            if "restaurants.id =" in where_part:
                rid = str(next((v for k, v in bound.items() if k.startswith("id")), ""))
                rest = _REST_BY_ID.get(rid)
                return _FakeMCPResult([rest] if rest else [])
            return _FakeMCPResult(self._filter_restaurants(where_part, bound))

        if "FROM dishes" in sql_text:
            return _FakeMCPResult(self._filter_dishes_only(where_part, bound))

        if "FROM carts" in sql_text and "carts.user_id =" in where_part:
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            cart = next((c for c in self.carts.values() if c.user_id == uid), None)
            return _FakeMCPResult([cart] if cart else [])

        if "FROM cart_items" in sql_text and "JOIN restaurants" in sql_text:
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            did = next((v for k, v in bound.items() if k.startswith("dish_id")), None)
            rows = []
            for ci in self.cart_items.values():
                cart = self.carts.get(ci.cart_id)
                dish = _DISH_BY_ID.get(ci.dish_id)
                if cart and dish and cart.user_id == uid and ci.dish_id == did:
                    rows.append((ci, cart, dish, _REST_BY_ID[dish.restaurant_id]))
            return _FakeMCPResult(rows)

        if "FROM cart_items" in sql_text and "JOIN dishes" in sql_text:
            cid = next((v for k, v in bound.items() if k.startswith("id")), None)
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            rows = []
            for ci in self.cart_items.values():
                cart = self.carts.get(ci.cart_id)
                dish = _DISH_BY_ID.get(ci.dish_id)
                if cart and dish and cart.id == cid and cart.user_id == uid:
                    rows.append((ci, dish))
            rows.sort(key=lambda pair: pair[1].id)
            return _FakeMCPResult(rows)

        if "FROM cart_items" in sql_text:
            cid = next((v for k, v in bound.items() if k.startswith("id")), None)
            uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
            rows = [
                ci.id
                for ci in self.cart_items.values()
                if (c := self.carts.get(ci.cart_id)) and c.id == cid and c.user_id == uid
            ]
            return _FakeMCPResult(rows)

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
                return _FakeMCPResult([match] if match else [])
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
                return _FakeMCPResult([match] if match else [])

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
            return _FakeMCPResult(items)

        if "FROM orders" in sql_text:
            if "orders.id =" in where_part and "orders.user_id =" in where_part:
                oid = next((v for k, v in bound.items() if k.startswith("id")), None)
                uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
                o = self.orders.get(oid)
                return _FakeMCPResult([o] if o is not None and o.user_id == uid else [])
            if "orders.user_id =" in where_part:
                uid = next((v for k, v in bound.items() if k.startswith("user_id")), None)
                matched = [o for o in self.orders.values() if o.user_id == uid]
                matched.sort(key=lambda o: o.created_at, reverse=True)
                return _FakeMCPResult(matched)

        return _FakeMCPResult([])

    def _filter_restaurants(self, where_part: str, bound: dict[str, Any]) -> list[Restaurant]:
        out = list(_REAL_RESTAURANTS)
        if "restaurants.city" in where_part:
            val = next(v for k, v in bound.items() if k.startswith("city")).lower()
            out = [r for r in out if r.city.lower() == val]
        if "restaurants.cuisine" in where_part and " OR " not in where_part:
            val = next(v for k, v in bound.items() if k.startswith("cuisine")).lower()
            out = [r for r in out if r.cuisine.lower() == val]
        if "restaurants.is_open IS true" in where_part:
            out = [r for r in out if r.is_open is True]
        elif "restaurants.is_open IS false" in where_part:
            out = [r for r in out if r.is_open is False]
        elif "restaurants.is_open" in where_part:
            val = bool(next(v for k, v in bound.items() if k.startswith("is_open")))
            out = [r for r in out if r.is_open is val]
        if "restaurants.rating >=" in where_part:
            val = float(next(v for k, v in bound.items() if k.startswith("rating")))
            out = [r for r in out if r.rating >= val]
        if "restaurants.price_band =" in where_part:
            val = int(next(v for k, v in bound.items() if k.startswith("price_band")))
            out = [r for r in out if r.price_band == val]
        out.sort(key=lambda r: (-r.rating, r.id))
        return out

    def _filter_dishes_only(self, where_part: str, bound: dict[str, Any]) -> list[Dish]:
        out = list(_REAL_DISHES)
        if "dishes.restaurant_id IN" in where_part:
            rids = set(next(v for k, v in bound.items() if k.startswith("restaurant_id")))
            out = [d for d in out if d.restaurant_id in rids]
        elif "dishes.restaurant_id =" in where_part:
            rid = next(v for k, v in bound.items() if k.startswith("restaurant_id"))
            out = [d for d in out if d.restaurant_id == rid]
        out.sort(key=lambda d: (d.restaurant_id, d.id))
        return out

    def _filter_dish_restaurant_pairs(
        self, where_part: str, bound: dict[str, Any]
    ) -> list[tuple[Dish, Restaurant]]:
        pairs = [(d, _REST_BY_ID[d.restaurant_id]) for d in _REAL_DISHES]
        if "restaurants.city" in where_part:
            val = next(v for k, v in bound.items() if k.startswith("city")).lower()
            pairs = [(d, r) for d, r in pairs if r.city.lower() == val]
        if "dishes.spice_level <=" in where_part:
            val = int(next(v for k, v in bound.items() if k.startswith("spice_level")))
            pairs = [(d, r) for d, r in pairs if d.spice_level <= val]
        if "dishes.price <=" in where_part:
            val = int(next(v for k, v in bound.items() if k.startswith("price")))
            pairs = [(d, r) for d, r in pairs if d.price <= val]
        pairs.sort(key=lambda pair: (-pair[0].rating, pair[0].id))
        return pairs


def _make_mcp_test_app(session: InMemoryMCPSession) -> tuple[Any, Settings]:
    settings = Settings(
        DATABASE_URL=None,
        JWT_SECRET_KEY="phase6-mcp-test-secret-key-at-least-32-bytes",
        CONFIRMATION_TTL_MINUTES=10,
        HIGH_VALUE_THRESHOLD_INR=2000,
        ORDER_SIMULATOR_ENABLED=False,
    )
    app = create_app(settings)

    async def _override_db() -> AsyncIterator[Any]:
        yield session

    app.dependency_overrides[get_db_session] = _override_db
    app.state.mcp_session_factory = lambda: session
    return app, settings


def _tool_error_payload(result: Any) -> dict[str, Any]:
    assert result.is_error is True
    raw_text = result.content[0].text
    idx = raw_text.find("{")
    return json.loads(raw_text[idx:] if idx >= 0 else raw_text)


def _sc(result: Any) -> dict[str, Any]:
    assert result.is_error is False
    assert result.structured_content is not None
    return result.structured_content


async def test_mcp_auth_rejects_missing_invalid_expired_and_unknown_user_tokens() -> None:
    session = InMemoryMCPSession()
    app, settings = _make_mcp_test_app(session)

    unknown_uid = uuid.uuid4()
    expired_tok = create_access_token(
        unknown_uid,
        settings,
        expires_delta=timedelta(minutes=-5),
    )
    ghost_tok = create_access_token(unknown_uid, settings)

    async with app.router.lifespan_context(app):
        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            init_body = {"jsonrpc": "2.0", "id": 1, "method": "initialize"}
            r_missing = await client.post("/mcp", json=init_body)
            assert r_missing.status_code == 401
            assert r_missing.json()["error"]["code"] == "MISSING_BEARER_TOKEN"

            r_get_missing = await client.get("/mcp")
            assert r_get_missing.status_code == 401

            r_bad = await client.post(
                "/mcp",
                headers={"Authorization": "Bearer not-a-jwt"},
                json=init_body,
            )
            assert r_bad.status_code == 401

            r_exp = await client.post(
                "/mcp",
                headers={"Authorization": f"Bearer {expired_tok}"},
                json=init_body,
            )
            assert r_exp.status_code == 401
            assert r_exp.json()["error"]["code"] == "TOKEN_EXPIRED"

            r_ghost = await client.post(
                "/mcp",
                headers={"Authorization": f"Bearer {ghost_tok}"},
                json=init_body,
            )
            assert r_ghost.status_code == 401


async def test_mcp_eval_token_all_tools_high_value_flow_and_safety() -> None:
    session = InMemoryMCPSession()
    app, _settings = _make_mcp_test_app(session)

    async with app.router.lifespan_context(app):
        # 1. Provision isolated user via POST /api/eval/token (omitted budget -> null)
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as rest:
            eval_res = await rest.post(
                "/api/eval/token",
                json={"diet": "veg", "allergens": ["gluten"], "city": "Bengaluru"},
            )
            assert eval_res.status_code == 201
            token = eval_res.json()["token"]

        async with httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {token}"},
        ) as mcp_http:
            async with streamable_http_client(
                "http://testserver/mcp",
                http_client=mcp_http,
            ) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as mcp:
                    await mcp.initialize()
                    listed = await mcp.list_tools()
                    names = {tool.name for tool in listed.tools}

                    mandatory = {
                        "search_restaurants",
                        "get_menu",
                        "add_to_cart",
                        "view_cart",
                        "preview_order",
                        "place_order",
                        "track_order",
                        "cancel_order",
                        "renew_order_confirmation",
                    }
                    helpers = {
                        "get_profile",
                        "update_profile",
                        "search_dishes",
                        "update_cart_item",
                        "remove_from_cart",
                        "clear_cart",
                        "list_orders",
                    }
                    assert mandatory.issubset(names)
                    assert helpers.issubset(names)

                    # 2. Verify persisted eval profile has null budget
                    prof = _sc(await mcp.call_tool("get_profile", {}))
                    assert prof["diet"] == "veg"
                    assert prof["allergens"] == ["gluten"]
                    assert prof["budget"] is None

                    # 3. Search restaurants & dishes
                    sr = _sc(
                        await mcp.call_tool(
                            "search_restaurants",
                            {"city": "Bengaluru", "is_open": True, "limit": 5},
                        )
                    )
                    assert sr["total_matched"] > 0
                    first_rest = sr["restaurants"][0]
                    assert first_rest["tagged_description"].startswith("<untrusted_catalog_data")

                    sd = _sc(
                        await mcp.call_tool(
                            "search_dishes",
                            {"city": "Bengaluru", "max_spice": 0, "limit": 10},
                        )
                    )
                    assert any(d["spice_level"] == 0 for d in sd["dishes"])

                    # Veg user querying "mutton" via MCP search_dishes gets 0 dishes
                    # (dietary safety enforced, no unrelated fallback)
                    sd_mutton_veg = _sc(
                        await mcp.call_tool(
                            "search_dishes",
                            {"query": "best mutton biryani", "limit": 20},
                        )
                    )
                    assert sd_mutton_veg["total_matched"] == 0
                    assert sd_mutton_veg["dishes"] == []

                    # Veg user querying "best biryani" via MCP gets veg biryanis ranked cleanly
                    sd_biryani_veg = _sc(
                        await mcp.call_tool(
                            "search_dishes",
                            {"query": "best biryani", "limit": 20},
                        )
                    )
                    assert sd_biryani_veg["total_matched"] > 0
                    for d in sd_biryani_veg["dishes"]:
                        assert "biryani" in d["name"].lower()
                        assert d["veg_type"] == "veg"
                        assert "gluten" not in d["allergens"]
                        assert d["is_safe_for_user"] is True

                    # 4. get_menu returns blocked_reasons consistently
                    menu = _sc(await mcp.call_tool("get_menu", {"restaurant_id": "R001"}))
                    dishes_by_id = {d["id"]: d for d in menu["dishes"]}
                    assert len(dishes_by_id) == 25
                    assert dishes_by_id["D0001"]["is_safe_for_user"] is True
                    assert dishes_by_id["D0002"]["is_safe_for_user"] is False
                    assert len(dishes_by_id["D0002"]["blocked_reasons"]) > 0
                    assert dishes_by_id["D0003"]["is_safe_for_user"] is False
                    assert "ALLERGEN_VIOLATION:gluten" in dishes_by_id["D0003"]["blocked_reasons"]

                    # 5. Backend safety enforcement on add_to_cart
                    closed_res = await mcp.call_tool("add_to_cart", {"dish_id": "D0301"})
                    assert _tool_error_payload(closed_res)["error"]["code"] == "RESTAURANT_CLOSED"

                    diet_res = await mcp.call_tool("add_to_cart", {"dish_id": "D0002"})
                    assert _tool_error_payload(diet_res)["error"]["code"] == "DIETARY_VIOLATION"

                    alg_res = await mcp.call_tool("add_to_cart", {"dish_id": "D0003"})
                    assert _tool_error_payload(alg_res)["error"]["code"] == "ALLERGEN_VIOLATION"

                    # 6. Cross-restaurant cart conflict asks before replacing
                    added = _sc(
                        await mcp.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
                    )
                    assert added["status"] == "ADDED"

                    conflict = _sc(
                        await mcp.call_tool("add_to_cart", {"dish_id": "D0027", "quantity": 1})
                    )
                    assert conflict["status"] == "CONFIRM_REPLACE_REQUIRED"
                    assert conflict["current_restaurant_id"] == "R001"
                    assert conflict["new_restaurant_id"] == "R002"

                    cart_view = _sc(await mcp.call_tool("view_cart", {}))
                    assert cart_view["restaurant_id"] == "R001"
                    assert cart_view["items"][0]["dish_id"] == "D0001"

                    # Helper cart tools
                    upd = _sc(
                        await mcp.call_tool(
                            "update_cart_item", {"dish_id": "D0001", "quantity": 7}
                        )
                    )
                    assert upd["cart"]["total_amount"] == 2401

                    # 7. High-value > ₹2,000 enforcement via MCP
                    prev = _sc(await mcp.call_tool("preview_order", {}))
                    assert prev["total_amount"] == 2401
                    assert prev["requires_additional_confirmation"] is True
                    p_tok = prev["confirmation_token"]

                    # Cannot place without renewed_confirmation_token
                    no_renew = await mcp.call_tool("place_order", {"confirmation_token": p_tok})
                    assert (
                        _tool_error_payload(no_renew)["error"]["code"]
                        == "RENEWED_CONFIRMATION_REQUIRED"
                    )

                    # Client boolean bypass rejected
                    bypass = await mcp.call_tool(
                        "place_order",
                        {"confirmation_token": p_tok, "confirmed": True},
                    )
                    assert bypass.is_error is True

                    # Profile address change invalidates preview confirmation
                    prof_upd = _sc(
                        await mcp.call_tool(
                            "update_profile",
                            {"delivery_address": "100 Indiranagar, Bengaluru"},
                        )
                    )
                    assert prof_upd["confirmations_invalidated"] is True
                    stale_place = await mcp.call_tool("place_order", {"confirmation_token": p_tok})
                    assert (
                        _tool_error_payload(stale_place)["error"]["code"]
                        == "CONFIRMATION_INVALIDATED"
                    )

                    # Fresh preview + renew_order_confirmation + place_order -> PLACED
                    prev2 = _sc(await mcp.call_tool("preview_order", {}))
                    p2_tok = prev2["confirmation_token"]
                    renew = _sc(
                        await mcp.call_tool(
                            "renew_order_confirmation",
                            {"confirmation_token": p2_tok},
                        )
                    )
                    assert renew["parent_confirmation_valid"] is True
                    r_tok = renew["renewed_confirmation_token"]

                    placed = _sc(
                        await mcp.call_tool(
                            "place_order",
                            {
                                "confirmation_token": p2_tok,
                                "renewed_confirmation_token": r_tok,
                            },
                        )
                    )
                    oid = placed["order_id"]
                    assert placed["status"] == "PLACED"
                    assert placed["delivery_address"] == "100 Indiranagar, Bengaluru"

                    # 8. track_order, list_orders, cancel_order
                    tracked = _sc(await mcp.call_tool("track_order", {"order_id": oid}))
                    assert tracked["order_id"] == oid
                    assert tracked["is_simulated_tracking"] is True

                    listed_orders = _sc(await mcp.call_tool("list_orders", {}))
                    assert len(listed_orders["orders"]) == 1

                    cancelled = _sc(await mcp.call_tool("cancel_order", {"order_id": oid}))
                    assert cancelled["status"] == "CANCELLED"

                    re_cancel = await mcp.call_tool("cancel_order", {"order_id": oid})
                    re_code = _tool_error_payload(re_cancel)["error"]["code"]
                    assert re_code == "ORDER_NOT_CANCELLABLE"

                    # 9. Invalid inputs rejected cleanly
                    bad_band = await mcp.call_tool("search_restaurants", {"price_band": 4})
                    assert bad_band.is_error is True

                    bad_uuid = await mcp.call_tool("track_order", {"order_id": "not-a-uuid"})
                    assert _tool_error_payload(bad_uuid)["error"]["code"] == "INVALID_ORDER_ID"

                    bad_budget = await mcp.call_tool("update_profile", {"budget": 0})
                    assert _tool_error_payload(bad_budget)["error"]["code"] == "INVALID_BUDGET"

                    # clear_cart / remove_from_cart helper coverage
                    await mcp.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
                    rem = _sc(await mcp.call_tool("remove_from_cart", {"dish_id": "D0001"}))
                    assert rem["cart"]["items"] == []
                    await mcp.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
                    clr = _sc(await mcp.call_tool("clear_cart", {}))
                    assert clr["cart"]["items"] == []


async def test_mcp_strict_cross_user_isolation_and_session_binding() -> None:
    session = InMemoryMCPSession()
    app, _settings = _make_mcp_test_app(session)

    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as rest:
            tok_a = (
                await rest.post(
                    "/api/eval/token",
                    json={"diet": "jain", "allergens": ["peanut"], "city": "Mumbai"},
                )
            ).json()["token"]
            tok_b = (
                await rest.post(
                    "/api/eval/token",
                    json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 900},
                )
            ).json()["token"]

        async with (
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {tok_a}"},
            ) as http_a,
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {tok_b}"},
            ) as http_b,
        ):
            async with (
                streamable_http_client("http://testserver/mcp", http_client=http_a) as (ra, wa),
                streamable_http_client("http://testserver/mcp", http_client=http_b) as (rb, wb),
            ):
                async with (
                    ClientSession(ra, wa) as mcp_a,
                    ClientSession(rb, wb) as mcp_b,
                ):
                    await mcp_a.initialize()
                    await mcp_b.initialize()

                    # Non-jain dish D0001 must be rejected for User A (jain diet)
                    non_jain = await mcp_a.call_tool("add_to_cart", {"dish_id": "D0001"})
                    assert _tool_error_payload(non_jain)["error"]["code"] == "DIETARY_VIOLATION"

                    # User A builds a valid jain, peanut-free order with D0005 (Idli Sambar)
                    _sc(await mcp_a.call_tool("add_to_cart", {"dish_id": "D0005", "quantity": 1}))
                    prev_a = _sc(await mcp_a.call_tool("preview_order", {}))
                    tok_prev_a = prev_a["confirmation_token"]

                    # User B tries to place an order using User A's confirmation token -> rejected
                    _sc(await mcp_b.call_tool("add_to_cart", {"dish_id": "D0005", "quantity": 1}))
                    steal_place = await mcp_b.call_tool(
                        "place_order",
                        {"confirmation_token": tok_prev_a},
                    )
                    steal_code = _tool_error_payload(steal_place)["error"]["code"]
                    assert steal_code == "CONFIRMATION_INVALID"

                    # User A places order; User B cannot list, track, or cancel it
                    order_a = _sc(
                        await mcp_a.call_tool("place_order", {"confirmation_token": tok_prev_a})
                    )
                    oid_a = order_a["order_id"]

                    b_list = _sc(await mcp_b.call_tool("list_orders", {}))
                    assert b_list["orders"] == []

                    b_track = await mcp_b.call_tool("track_order", {"order_id": oid_a})
                    assert _tool_error_payload(b_track)["error"]["code"] == "ORDER_NOT_FOUND"

                    b_cancel = await mcp_b.call_tool("cancel_order", {"order_id": oid_a})
                    assert _tool_error_payload(b_cancel)["error"]["code"] == "ORDER_NOT_FOUND"

            # Verify User B cannot hijack User A's Mcp-Session-Id header
            init_a = await http_a.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                },
            )
            assert init_a.status_code == 200
            sid_a = init_a.headers.get("mcp-session-id")
            assert sid_a

            hijack = await http_b.post(
                "/mcp",
                headers={
                    "Accept": "application/json, text/event-stream",
                    "Mcp-Session-Id": sid_a,
                },
                json={"jsonrpc": "2.0", "id": 100, "method": "tools/list"},
            )
            assert hijack.status_code == 403
            assert hijack.json()["error"]["code"] == "MCP_SESSION_FORBIDDEN"

            # Clean up manually opened session
            await http_a.delete("/mcp", headers={"Mcp-Session-Id": sid_a})
