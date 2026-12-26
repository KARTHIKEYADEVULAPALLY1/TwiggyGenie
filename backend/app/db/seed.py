"""Dataset validation and idempotent PostgreSQL seeding for Twiggy Genie.

Reads supplied immutable files in ``data/`` strictly as read-only inputs,
verifies JSON vs CSV parity, enforces schema/count/ID/foreign-key invariants,
and seeds ``restaurants`` and ``dishes`` idempotently inside a transaction.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Dish, Restaurant
from app.db.session import dispose_engine, get_session_factory

EXPECTED_RESTAURANT_COUNT = 120
EXPECTED_DISH_COUNT = 3000
EXPECTED_DISHES_PER_RESTAURANT = 25
ALLOWED_VEG_TYPES = frozenset({"veg", "egg", "nonveg"})
ALLOWED_PRICE_BANDS = frozenset({1, 2, 3})


class DatasetValidationError(ValueError):
    """Raised when supplied dataset files fail parity, schema, or invariant checks."""


class RestaurantSeedRecord(BaseModel):
    """Validated restaurant seed row matching data/restaurants.json."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1, max_length=120)
    city: str = Field(min_length=1, max_length=64)
    cuisine: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=1)
    lat: float
    lng: float
    rating: float = Field(ge=0.0, le=5.0)
    open_hours: str = Field(min_length=1, max_length=32)
    is_open: bool
    price_band: int = Field(ge=1, le=3)


class DishSeedRecord(BaseModel):
    """Validated dish seed row matching data/dishes.json."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^D\d{4}$")
    restaurant_id: str = Field(pattern=r"^R\d{3}$")
    name: str = Field(min_length=1, max_length=160)
    veg_type: str = Field(pattern=r"^(veg|egg|nonveg)$")
    jain_friendly: bool
    spice_level: int = Field(ge=0, le=5)
    allergens: list[str]
    price: int = Field(gt=0)
    prep_minutes: int = Field(gt=0)
    rating: float = Field(ge=0.0, le=5.0)


@dataclass(frozen=True)
class DatasetSummary:
    """Verification metrics computed during dataset validation."""

    restaurant_count: int
    dish_count: int
    zero_spice_count: int
    duplicate_dish_name_occurrences: int
    closed_restaurant_count: int
    price_bands: tuple[int, ...]


@dataclass(frozen=True)
class SeedResult:
    """Outcome summary of an idempotent database seed run."""

    summary: DatasetSummary
    restaurants_inserted: int
    dishes_inserted: int
    total_restaurants_in_db: int
    total_dishes_in_db: int


def default_data_dir() -> Path:
    """Locate repository ``data/`` directory from backend/app/db/seed.py."""
    return Path(__file__).resolve().parents[3] / "data"


def _load_json(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise DatasetValidationError(f"Missing dataset JSON file: {path}")
    with path.open(encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, list):
        raise DatasetValidationError(f"Expected JSON array in {path}")
    return payload


def _load_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        raise DatasetValidationError(f"Missing dataset CSV file: {path}")
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _verify_restaurant_parity(
    json_rows: list[dict[str, Any]],
    csv_rows: list[dict[str, str]],
) -> None:
    if len(json_rows) != len(csv_rows):
        raise DatasetValidationError(
            f"Restaurant count mismatch: JSON={len(json_rows)} vs CSV={len(csv_rows)}"
        )
    csv_by_id = {row.get("id", ""): row for row in csv_rows}
    if len(csv_by_id) != len(csv_rows):
        raise DatasetValidationError("Duplicate restaurant ID found in restaurants.csv")

    diffs: list[str] = []
    for json_row in json_rows:
        rid = str(json_row.get("id", ""))
        csv_row = csv_by_id.get(rid)
        if csv_row is None:
            diffs.append(f"{rid}: missing from restaurants.csv")
            continue
        if set(json_row.keys()) != set(csv_row.keys()):
            diffs.append(f"{rid}: column mismatch {set(json_row.keys())} vs {set(csv_row.keys())}")
            continue
        for key, j_val in json_row.items():
            c_val = csv_row[key]
            if str(j_val) != c_val:
                diffs.append(f"{rid}.{key}: JSON={j_val!r} vs CSV={c_val!r}")
    if diffs:
        raise DatasetValidationError(
            f"Restaurant JSON vs CSV parity failed ({len(diffs)} diffs): {diffs[:5]}"
        )


def _verify_dish_parity(
    json_rows: list[dict[str, Any]],
    csv_rows: list[dict[str, str]],
) -> None:
    if len(json_rows) != len(csv_rows):
        raise DatasetValidationError(
            f"Dish count mismatch: JSON={len(json_rows)} vs CSV={len(csv_rows)}"
        )
    csv_by_id = {row.get("id", ""): row for row in csv_rows}
    if len(csv_by_id) != len(csv_rows):
        raise DatasetValidationError("Duplicate dish ID found in dishes.csv")

    diffs: list[str] = []
    for json_row in json_rows:
        did = str(json_row.get("id", ""))
        csv_row = csv_by_id.get(did)
        if csv_row is None:
            diffs.append(f"{did}: missing from dishes.csv")
            continue
        if set(json_row.keys()) != set(csv_row.keys()):
            diffs.append(f"{did}: column mismatch {set(json_row.keys())} vs {set(csv_row.keys())}")
            continue
        for key, j_val in json_row.items():
            expected_csv = ";".join(j_val) if key == "allergens" else str(j_val)
            c_val = csv_row[key]
            if expected_csv != c_val:
                diffs.append(f"{did}.{key}: JSON={j_val!r} vs CSV={c_val!r}")
    if diffs:
        raise DatasetValidationError(
            f"Dish JSON vs CSV parity failed ({len(diffs)} diffs): {diffs[:5]}"
        )


def load_and_validate_datasets(
    data_dir: Path | None = None,
) -> tuple[list[RestaurantSeedRecord], list[DishSeedRecord], DatasetSummary]:
    """Load and validate restaurants and dishes without modifying ``data/``."""
    resolved_dir = data_dir or default_data_dir()

    r_json = _load_json(resolved_dir / "restaurants.json")
    r_csv = _load_csv(resolved_dir / "restaurants.csv")
    d_json = _load_json(resolved_dir / "dishes.json")
    d_csv = _load_csv(resolved_dir / "dishes.csv")

    _verify_restaurant_parity(r_json, r_csv)
    _verify_dish_parity(d_json, d_csv)

    restaurants = [RestaurantSeedRecord.model_validate(row) for row in r_json]
    dishes = [DishSeedRecord.model_validate(row) for row in d_json]

    if len(restaurants) != EXPECTED_RESTAURANT_COUNT:
        raise DatasetValidationError(
            f"Expected {EXPECTED_RESTAURANT_COUNT} restaurants, found {len(restaurants)}"
        )
    if len(dishes) != EXPECTED_DISH_COUNT:
        raise DatasetValidationError(f"Expected {EXPECTED_DISH_COUNT} dishes, found {len(dishes)}")

    expected_r_ids = [f"R{i:03d}" for i in range(1, EXPECTED_RESTAURANT_COUNT + 1)]
    actual_r_ids = [r.id for r in restaurants]
    if actual_r_ids != expected_r_ids:
        raise DatasetValidationError("Restaurant IDs must match exact sequence R001..R120")

    expected_d_ids = [f"D{i:04d}" for i in range(1, EXPECTED_DISH_COUNT + 1)]
    actual_d_ids = [d.id for d in dishes]
    if actual_d_ids != expected_d_ids:
        raise DatasetValidationError("Dish IDs must match exact sequence D0001..D3000")

    restaurant_id_set = set(actual_r_ids)
    orphan_ids = {d.restaurant_id for d in dishes} - restaurant_id_set
    if orphan_ids:
        raise DatasetValidationError(
            f"Dishes reference unknown restaurant_ids: {sorted(orphan_ids)}"
        )

    per_restaurant_counts = Counter(d.restaurant_id for d in dishes)
    bad_counts = {
        rid: cnt
        for rid, cnt in per_restaurant_counts.items()
        if cnt != EXPECTED_DISHES_PER_RESTAURANT
    }
    if len(per_restaurant_counts) != EXPECTED_RESTAURANT_COUNT or bad_counts:
        raise DatasetValidationError(
            f"Each restaurant must have {EXPECTED_DISHES_PER_RESTAURANT} dishes: {bad_counts}"
        )

    zero_spice_count = sum(1 for d in dishes if d.spice_level == 0)
    if zero_spice_count == 0:
        raise DatasetValidationError("Expected spice_level=0 dishes to be preserved, found 0")

    price_bands = tuple(sorted({r.price_band for r in restaurants}))
    if not set(price_bands).issubset(ALLOWED_PRICE_BANDS):
        raise DatasetValidationError(f"Unexpected price_band values: {price_bands}")

    # Count duplicate dish names within the same restaurant to assert dish_id keying is required.
    duplicate_dish_names = 0
    for rid in actual_r_ids:
        name_counts = Counter(d.name for d in dishes if d.restaurant_id == rid)
        duplicate_dish_names += sum(1 for count in name_counts.values() if count > 1)

    closed_count = sum(1 for r in restaurants if not r.is_open)

    summary = DatasetSummary(
        restaurant_count=len(restaurants),
        dish_count=len(dishes),
        zero_spice_count=zero_spice_count,
        duplicate_dish_name_occurrences=duplicate_dish_names,
        closed_restaurant_count=closed_count,
        price_bands=price_bands,
    )
    return restaurants, dishes, summary


async def seed_database(session: AsyncSession, data_dir: Path | None = None) -> SeedResult:
    """Validate datasets and idempotently seed ``restaurants`` and ``dishes`` in a transaction."""
    restaurants, dishes, summary = load_and_validate_datasets(data_dir=data_dir)

    tx_ctx = session.begin_nested() if session.in_transaction() else session.begin()
    async with tx_ctx:
        r_stmt = (
            pg_insert(Restaurant)
            .values([r.model_dump() for r in restaurants])
            .on_conflict_do_nothing(index_elements=[Restaurant.id])
            .returning(Restaurant.id)
        )
        r_inserted = len((await session.execute(r_stmt)).scalars().all())

        d_stmt = (
            pg_insert(Dish)
            .values([d.model_dump() for d in dishes])
            .on_conflict_do_nothing(index_elements=[Dish.id])
            .returning(Dish.id)
        )
        d_inserted = len((await session.execute(d_stmt)).scalars().all())

        total_restaurants = int(
            (await session.execute(select(func.count()).select_from(Restaurant))).scalar_one()
        )
        total_dishes = int(
            (await session.execute(select(func.count()).select_from(Dish))).scalar_one()
        )

        if total_restaurants != summary.restaurant_count or total_dishes != summary.dish_count:
            raise DatasetValidationError(
                f"Post-seed DB count mismatch: restaurants={total_restaurants} "
                f"(expected {summary.restaurant_count}), dishes={total_dishes} "
                f"(expected {summary.dish_count})"
            )

    return SeedResult(
        summary=summary,
        restaurants_inserted=r_inserted,
        dishes_inserted=d_inserted,
        total_restaurants_in_db=total_restaurants,
        total_dishes_in_db=total_dishes,
    )


async def _run_cli(data_dir: Path | None, validate_only: bool) -> int:
    if validate_only:
        _, _, summary = load_and_validate_datasets(data_dir=data_dir)
        print(
            json.dumps(
                {
                    "mode": "validate_only",
                    "restaurant_count": summary.restaurant_count,
                    "dish_count": summary.dish_count,
                    "zero_spice_count": summary.zero_spice_count,
                    "duplicate_dish_name_occurrences": summary.duplicate_dish_name_occurrences,
                    "closed_restaurant_count": summary.closed_restaurant_count,
                    "price_bands": list(summary.price_bands),
                }
            )
        )
        return 0

    factory = get_session_factory()
    if factory is None:
        raise RuntimeError("DATABASE_URL must be configured to seed the database.")

    try:
        async with factory() as session:
            result = await seed_database(session, data_dir=data_dir)
        print(
            json.dumps(
                {
                    "mode": "seed",
                    "restaurants_inserted": result.restaurants_inserted,
                    "dishes_inserted": result.dishes_inserted,
                    "total_restaurants_in_db": result.total_restaurants_in_db,
                    "total_dishes_in_db": result.total_dishes_in_db,
                    "zero_spice_count": result.summary.zero_spice_count,
                    "duplicate_dish_name_occurrences": (
                        result.summary.duplicate_dish_name_occurrences
                    ),
                }
            )
        )
    finally:
        await dispose_engine()
    return 0


def main() -> int:
    """CLI entrypoint: ``python -m app.db.seed``."""
    parser = argparse.ArgumentParser(description="Validate and seed Twiggy Genie catalog datasets.")
    parser.add_argument("--data-dir", type=Path, default=None, help="Path to data directory.")
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate dataset parity and invariants without connecting to PostgreSQL.",
    )
    args = parser.parse_args()
    return asyncio.run(_run_cli(data_dir=args.data_dir, validate_only=args.validate_only))


if __name__ == "__main__":
    raise SystemExit(main())
