"""Contract tests for CatalogService and catalog REST APIs over real supplied datasets."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from typing import Any

from httpx import ASGITransport, AsyncClient

from app.auth.security import create_access_token
from app.config import Settings
from app.db.models import Dish, Restaurant, User
from app.db.seed import load_and_validate_datasets
from app.db.session import get_db_session
from app.main import create_app


def _build_catalog_fixtures() -> tuple[list[Restaurant], list[Dish]]:
    r_records, d_records, _ = load_and_validate_datasets()
    restaurants = [Restaurant(**r.model_dump()) for r in r_records]
    dishes = [Dish(**d.model_dump()) for d in d_records]
    return restaurants, dishes


_REAL_RESTAURANTS, _REAL_DISHES = _build_catalog_fixtures()


class _FakeScalarResult:
    def __init__(self, items: list[Any]) -> None:
        self._items = items

    def scalars(self) -> _FakeScalarResult:
        return self

    def all(self) -> list[Any]:
        return self._items

    def scalar_one_or_none(self) -> Any:
        return self._items[0] if self._items else None


class InMemoryCatalogSession:
    """In-memory session serving immutable real dataset rows for catalog API testing."""

    def __init__(self, users: dict[uuid.UUID, User]) -> None:
        self.users = users
        self.restaurants = _REAL_RESTAURANTS
        self.dishes = _REAL_DISHES
        self.rest_by_id = {r.id: r for r in self.restaurants}

    async def execute(self, stmt: Any) -> _FakeScalarResult:
        sql_text = str(stmt)
        where_part = sql_text.split("WHERE", 1)[1] if "WHERE" in sql_text else ""
        bound = stmt.compile().params

        if "FROM users" in sql_text and "users.id" in where_part:
            uid = next((v for k, v in bound.items() if k.startswith("id")), None)
            if isinstance(uid, str):
                uid = uuid.UUID(uid)
            user = self.users.get(uid)
            return _FakeScalarResult([user] if user else [])

        if "FROM dishes JOIN restaurants" in sql_text:
            pairs = self._filter_dish_restaurant_pairs(where_part, bound)
            return _FakeScalarResult(pairs)

        if "FROM restaurants" in sql_text:
            if "restaurants.id =" in where_part:
                rid = next((v for k, v in bound.items() if k.startswith("id")), None)
                rest = self.rest_by_id.get(str(rid))
                return _FakeScalarResult([rest] if rest else [])
            filtered = self._filter_restaurants(where_part, bound)
            return _FakeScalarResult(filtered)

        if "FROM dishes" in sql_text:
            filtered_d = self._filter_dishes_only(where_part, bound)
            return _FakeScalarResult(filtered_d)

        return _FakeScalarResult([])

    def _filter_restaurants(self, where_part: str, bound: dict[str, Any]) -> list[Restaurant]:
        out = list(self.restaurants)
        if "restaurants.city" in where_part:
            val = next(v for k, v in bound.items() if k.startswith("city")).lower()
            out = [r for r in out if r.city.lower() == val]
        if "restaurants.cuisine" in where_part and " OR " not in where_part:
            val = next(v for k, v in bound.items() if k.startswith("cuisine")).lower()
            out = [r for r in out if r.cuisine.lower() == val]
        if "restaurants.is_open" in where_part:
            # SQLAlchemy renders boolean .is_(True/False) inline or via bound param
            if "is_open IS true" in where_part or "is_open IS 1" in where_part:
                out = [r for r in out if r.is_open]
            elif "is_open IS false" in where_part or "is_open IS 0" in where_part:
                out = [r for r in out if not r.is_open]
        if "restaurants.rating >=" in where_part:
            val = float(next(v for k, v in bound.items() if k.startswith("rating")))
            out = [r for r in out if r.rating >= val]
        if "restaurants.price_band =" in where_part:
            val = int(next(v for k, v in bound.items() if k.startswith("price_band")))
            out = [r for r in out if r.price_band == val]
        if "ILIKE" in where_part and "restaurants.name" in where_part:
            raw_name = next(v for k, v in bound.items() if k.startswith("name"))
            needle = str(raw_name).strip("%").lower()
            out = [r for r in out if needle in r.name.lower() or needle in r.cuisine.lower()]
        out.sort(key=lambda r: (-r.rating, r.id))
        return out

    def _filter_dishes_only(self, where_part: str, bound: dict[str, Any]) -> list[Dish]:
        if "dishes.restaurant_id IN" in where_part:
            rids = set()
            for k, v in bound.items():
                if k.startswith("restaurant_id"):
                    if isinstance(v, (list, tuple, set)):
                        rids.update(v)
                    else:
                        rids.add(v)
            out = [d for d in self.dishes if d.restaurant_id in rids]
        elif "dishes.restaurant_id =" in where_part:
            rid = next(v for k, v in bound.items() if k.startswith("restaurant_id"))
            out = [d for d in self.dishes if d.restaurant_id == rid]
        else:
            out = list(self.dishes)
        out.sort(key=lambda d: (d.restaurant_id, d.id))
        return out

    def _filter_dish_restaurant_pairs(
        self, where_part: str, bound: dict[str, Any]
    ) -> list[tuple[Dish, Restaurant]]:
        pairs = [(d, self.rest_by_id[d.restaurant_id]) for d in self.dishes]
        if "dishes.restaurant_id =" in where_part:
            val = next(v for k, v in bound.items() if k.startswith("restaurant_id"))
            pairs = [(d, r) for d, r in pairs if d.restaurant_id == val]
        if "restaurants.city" in where_part:
            val = str(next(v for k, v in bound.items() if k.startswith("city"))).lower()
            pairs = [(d, r) for d, r in pairs if r.city.lower() == val]
        if "restaurants.cuisine" in where_part:
            val = str(next(v for k, v in bound.items() if k.startswith("cuisine"))).lower()
            pairs = [(d, r) for d, r in pairs if r.cuisine.lower() == val]
        if "dishes.veg_type =" in where_part:
            val = str(next(v for k, v in bound.items() if k.startswith("veg_type")))
            pairs = [(d, r) for d, r in pairs if d.veg_type == val]
        if "dishes.jain_friendly IS true" in where_part:
            pairs = [(d, r) for d, r in pairs if d.jain_friendly]
        elif "dishes.jain_friendly IS false" in where_part:
            pairs = [(d, r) for d, r in pairs if not d.jain_friendly]
        if "dishes.price <=" in where_part:
            val = int(next(v for k, v in bound.items() if k.startswith("price")))
            pairs = [(d, r) for d, r in pairs if d.price <= val]
        if "dishes.spice_level =" in where_part:
            val = int(next(v for k, v in bound.items() if k.startswith("spice_level")))
            pairs = [(d, r) for d, r in pairs if d.spice_level == val]
        if "dishes.spice_level <=" in where_part:
            val = int(next(v for k, v in bound.items() if k.startswith("spice_level")))
            pairs = [(d, r) for d, r in pairs if d.spice_level <= val]
        if "dishes.name" in where_part:
            raw_name = next(v for k, v in bound.items() if k.startswith("name"))
            needle = str(raw_name).strip("%").lower()
            pairs = [(d, r) for d, r in pairs if needle in d.name.lower()]
        pairs.sort(key=lambda pair: (-pair[0].rating, pair[0].id))
        return pairs


def _make_catalog_app(users: dict[uuid.UUID, User]) -> tuple[Any, Settings]:
    settings = Settings(
        DATABASE_URL=None,
        JWT_SECRET_KEY="catalog-test-secret-key-at-least-32-bytes",
    )
    app = create_app(settings)
    session = InMemoryCatalogSession(users)

    async def _override_session() -> AsyncIterator[Any]:
        yield session

    app.dependency_overrides[get_db_session] = _override_session
    return app, settings


async def test_catalog_endpoints_require_auth() -> None:
    app, _ = _make_catalog_app({})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/api/restaurants")).status_code == 401
        assert (await client.get("/api/restaurants/R001/menu")).status_code == 401
        assert (await client.get("/api/dishes")).status_code == 401


async def test_get_menu_r001_safety_duplicate_names_and_zero_spice() -> None:
    uid = uuid.uuid4()
    veg_gluten_user = User(
        id=uid,
        diet="veg",
        allergens=["gluten"],
        city="Bengaluru",
    )
    app, settings = _make_catalog_app({uid: veg_gluten_user})
    token = create_access_token(uid, settings)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get(
            "/api/restaurants/R001/menu",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["restaurant"]["id"] == "R001"
        assert body["restaurant"]["description_untrusted"] is True
        dishes = body["dishes"]
        assert len(dishes) == 25

        by_id = {d["id"]: d for d in dishes}
        # Duplicate dish names D0003 and D0004 preserved by distinct dish_id
        assert by_id["D0003"]["name"] == "Rava Upma"
        assert by_id["D0004"]["name"] == "Rava Upma"
        assert by_id["D0003"]["price"] != by_id["D0004"]["price"]

        # D0013 preserves spice_level 0
        assert by_id["D0013"]["spice_level"] == 0
        assert by_id["D0013"]["is_safe_for_user"] is True
        assert by_id["D0013"]["blocked_reasons"] == []

        # D0002 Chettinad Chicken blocked for veg user
        assert by_id["D0002"]["is_safe_for_user"] is False
        assert "DIET_VIOLATION:veg_excludes_nonveg" in by_id["D0002"]["blocked_reasons"]

        # D0003 Rava Upma has gluten allergen -> blocked independently
        assert by_id["D0003"]["is_safe_for_user"] is False
        assert "ALLERGEN_VIOLATION:gluten" in by_id["D0003"]["blocked_reasons"]

        # Closed restaurant R013 marks every dish unsafe with RESTAURANT_CLOSED
        closed_res = await client.get(
            "/api/restaurants/R013/menu",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert closed_res.status_code == 200
        assert closed_res.json()["restaurant"]["is_open"] is False
        assert all(
            (not d["is_safe_for_user"]) and ("RESTAURANT_CLOSED" in d["blocked_reasons"])
            for d in closed_res.json()["dishes"]
        )


async def test_search_restaurants_filters_exists_and_untrusted_tagging() -> None:
    uid_soy = uuid.uuid4()
    soy_user = User(id=uid_soy, diet="veg", allergens=["soy"], city="Bengaluru")
    uid_peanut = uuid.uuid4()
    peanut_user = User(id=uid_peanut, diet="nonveg", allergens=["peanut"], city="Bengaluru")

    app, settings = _make_catalog_app({uid_soy: soy_user, uid_peanut: peanut_user})
    tok_soy = create_access_token(uid_soy, settings)
    tok_peanut = create_access_token(uid_peanut, settings)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Chinese + soy allergy => 0 matching restaurants across the dataset
        res_chinese = await client.get(
            "/api/restaurants?cuisine=Chinese",
            headers={"Authorization": f"Bearer {tok_soy}"},
        )
        assert res_chinese.status_code == 200
        assert res_chinese.json()["total_matched"] == 0

        # price_band=4 rejected with 422 (only 1..3 permitted)
        bad_band = await client.get(
            "/api/restaurants?price_band=4",
            headers={"Authorization": f"Bearer {tok_peanut}"},
        )
        assert bad_band.status_code == 422

        # Bengaluru open restaurants with max_spice=0 and max_price=300 and max_eta_minutes=35
        filtered = await client.get(
            "/api/restaurants?city=Bengaluru&is_open=true&max_spice=0&max_price=300&max_eta_minutes=35",
            headers={"Authorization": f"Bearer {tok_peanut}"},
        )
        assert filtered.status_code == 200
        data = filtered.json()
        assert data["total_matched"] > 0
        for r in data["restaurants"]:
            assert r["city"] == "Bengaluru"
            assert r["is_open"] is True
            assert r["matching_dish_count"] >= 1
            assert r["eta_min_minutes"] <= 35
            assert r["description_untrusted"] is True
            assert r["tagged_description"].startswith(
                '<untrusted_catalog_data field="description">'
            )


async def test_search_dishes_enforces_backend_safety_independently_of_query_diet() -> None:
    uid_veg = uuid.uuid4()
    veg_user = User(id=uid_veg, diet="veg", allergens=["peanut"], city="Bengaluru")
    uid_nonveg_egg = uuid.uuid4()
    nonveg_egg_user = User(id=uid_nonveg_egg, diet="nonveg", allergens=["egg"], city="Delhi")

    app, settings = _make_catalog_app({uid_veg: veg_user, uid_nonveg_egg: nonveg_egg_user})
    tok_veg = create_access_token(uid_veg, settings)
    tok_nonveg_egg = create_access_token(uid_nonveg_egg, settings)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Veg + peanut-allergic user requesting ?diet=nonveg still gets veg peanut-free dishes only
        res_veg = await client.get(
            "/api/dishes?city=Bengaluru&diet=nonveg&limit=200",
            headers={"Authorization": f"Bearer {tok_veg}"},
        )
        assert res_veg.status_code == 200
        for d in res_veg.json()["dishes"]:
            assert d["veg_type"] == "veg"
            assert "peanut" not in d["allergens"]
            assert d["is_safe_for_user"] is True

        # Nonveg user with egg allergen never receives Chicken Kathi Roll (nonveg + egg allergen)
        res_egg = await client.get(
            "/api/dishes?q=Chicken%20Kathi%20Roll&limit=200",
            headers={"Authorization": f"Bearer {tok_nonveg_egg}"},
        )
        assert res_egg.status_code == 200
        assert res_egg.json()["total_matched"] == 0

        # Passing safe_only=false returns them clearly marked unsafe with ALLERGEN_VIOLATION:egg
        res_unsafe = await client.get(
            "/api/dishes?q=Chicken%20Kathi%20Roll&safe_only=false&limit=10",
            headers={"Authorization": f"Bearer {tok_nonveg_egg}"},
        )
        assert res_unsafe.status_code == 200
        assert res_unsafe.json()["total_matched"] > 0
        for d in res_unsafe.json()["dishes"]:
            assert d["is_safe_for_user"] is False
            assert "ALLERGEN_VIOLATION:egg" in d["blocked_reasons"]


async def test_search_dishes_query_token_ranking_and_no_unrelated_fallback() -> None:
    uid_nonveg = uuid.uuid4()
    nonveg_user = User(id=uid_nonveg, diet="nonveg", allergens=[], city="Hyderabad")
    uid_veg = uuid.uuid4()
    veg_user = User(id=uid_veg, diet="veg", allergens=[], city="Hyderabad")

    app, settings = _make_catalog_app({uid_nonveg: nonveg_user, uid_veg: veg_user})
    tok_nonveg = create_access_token(uid_nonveg, settings)
    tok_veg = create_access_token(uid_veg, settings)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # "best mutton biryani" prioritizes dishes matching both mutton & biryani first
        res_mb = await client.get(
            "/api/dishes?city=Hyderabad&q=best%20mutton%20biryani&limit=50",
            headers={"Authorization": f"Bearer {tok_nonveg}"},
        )
        assert res_mb.status_code == 200
        dishes_mb = res_mb.json()["dishes"]
        assert len(dishes_mb) > 0
        # Top dishes must contain both "mutton" and "biryani", sorted by rating desc
        both_count = sum(
            1
            for d in dishes_mb
            if "mutton" in d["name"].lower() and "biryani" in d["name"].lower()
        )
        assert both_count > 0
        for d in dishes_mb[:both_count]:
            assert "mutton" in d["name"].lower()
            assert "biryani" in d["name"].lower()
        top_ratings = [d["rating"] for d in dishes_mb[:both_count]]
        assert top_ratings == sorted(top_ratings, reverse=True)
        # Never includes unrelated dishes like Chettinad Chicken / Masala Dosa / Crab Masala
        for d in dishes_mb:
            name_l = d["name"].lower()
            assert "mutton" in name_l or "biryani" in name_l
            assert "masala dosa" not in name_l
            assert "crab masala" not in name_l

        # "mutton" returns only mutton dishes (not 300+ unrelated dishes)
        res_mutton = await client.get(
            "/api/dishes?q=mutton&limit=120",
            headers={"Authorization": f"Bearer {tok_nonveg}"},
        )
        assert res_mutton.status_code == 200
        assert 0 < res_mutton.json()["total_matched"] < 100
        for d in res_mutton.json()["dishes"]:
            assert "mutton" in d["name"].lower()

        # Partial multi-token query when no dish has all tokens ranks 2/3 before 1/3
        # and excludes unrelated dishes
        res_hyb = await client.get(
            "/api/dishes?city=Hyderabad&q=hyderabadi%20mutton%20biryani&limit=30",
            headers={"Authorization": f"Bearer {tok_nonveg}"},
        )
        assert res_hyb.status_code == 200
        hyb_dishes = res_hyb.json()["dishes"]
        assert len(hyb_dishes) > 0
        for d in hyb_dishes:
            name_l = d["name"].lower()
            assert any(tok in name_l for tok in ("hyderabadi", "mutton", "biryani"))
            assert "masala dosa" not in name_l

        # Non-matching specific dish query never falls back to unrelated dishes
        res_none = await client.get(
            "/api/dishes?city=Hyderabad&q=dragonfruit%20sushi&limit=20",
            headers={"Authorization": f"Bearer {tok_nonveg}"},
        )
        assert res_none.status_code == 200
        assert res_none.json()["total_matched"] == 0
        assert res_none.json()["dishes"] == []

        # Veg user searching "mutton biryani" never receives nonveg dishes
        res_veg_mb = await client.get(
            "/api/dishes?city=Hyderabad&q=mutton%20biryani&limit=20",
            headers={"Authorization": f"Bearer {tok_veg}"},
        )
        assert res_veg_mb.status_code == 200
        assert res_veg_mb.json()["total_matched"] == 0
