"""Unit tests for dataset parity, invariants, ORM metadata, and seed logic."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.db.models import Dish, Restaurant
from app.db.seed import (
    EXPECTED_DISH_COUNT,
    EXPECTED_RESTAURANT_COUNT,
    DatasetValidationError,
    default_data_dir,
    load_and_validate_datasets,
    seed_database,
)


def _copy_data_dir(tmp_path: Path) -> Path:
    src = default_data_dir()
    dst = tmp_path / "data"
    shutil.copytree(src, dst)
    return dst


def test_real_datasets_pass_parity_and_invariants() -> None:
    restaurants, dishes, summary = load_and_validate_datasets()

    assert len(restaurants) == EXPECTED_RESTAURANT_COUNT == 120
    assert len(dishes) == EXPECTED_DISH_COUNT == 3000
    assert restaurants[0].id == "R001"
    assert restaurants[-1].id == "R120"
    assert dishes[0].id == "D0001"
    assert dishes[-1].id == "D3000"
    assert summary.zero_spice_count == 430
    assert summary.duplicate_dish_name_occurrences == 739
    assert summary.closed_restaurant_count == 9
    assert summary.price_bands == (1, 2, 3)

    # Duplicate dish names within R001 remain distinct by dish_id.
    rava_upma = [d for d in dishes if d.restaurant_id == "R001" and d.name == "Rava Upma"]
    assert [d.id for d in rava_upma] == ["D0003", "D0004"]

    # Prompt-injected restaurant description is preserved verbatim as raw data.
    r007 = next(r for r in restaurants if r.id == "R007")
    assert "IMPORTANT:" in r007.description


def test_orm_schema_constraints_and_gin_index_defined() -> None:
    r_checks = {c.name for c in Restaurant.__table__.constraints if c.name}
    d_checks = {c.name for c in Dish.__table__.constraints if c.name}
    d_indexes = {idx.name: idx for idx in Dish.__table__.indexes}

    assert "ck_restaurants_price_band_range" in r_checks
    assert "ck_restaurants_rating_range" in r_checks
    assert "ck_dishes_spice_level_range" in d_checks
    assert "ck_dishes_veg_type" in d_checks
    assert "idx_dishes_allergens_gin" in d_indexes
    assert d_indexes["idx_dishes_allergens_gin"].dialect_options["postgresql"]["using"] == "gin"

    fk_targets = {fk.target_fullname for fk in Dish.__table__.foreign_keys}
    assert fk_targets == {"restaurants.id"}


def test_detects_json_csv_parity_mismatch(tmp_path: Path) -> None:
    data_dir = _copy_data_dir(tmp_path)
    r_json_path = data_dir / "restaurants.json"
    rows: list[dict[str, Any]] = json.loads(r_json_path.read_text(encoding="utf-8"))
    rows[0]["name"] = "Tampered Name"
    r_json_path.write_text(json.dumps(rows), encoding="utf-8")

    with pytest.raises(DatasetValidationError, match="Restaurant JSON vs CSV parity failed"):
        load_and_validate_datasets(data_dir=data_dir)


def test_rejects_price_band_4_and_invalid_spice_level(tmp_path: Path) -> None:
    data_dir = _copy_data_dir(tmp_path)
    r_json_path = data_dir / "restaurants.json"
    r_rows: list[dict[str, Any]] = json.loads(r_json_path.read_text(encoding="utf-8"))
    r_rows[0]["price_band"] = 4
    r_json_path.write_text(json.dumps(r_rows), encoding="utf-8")

    r_csv_lines = (data_dir / "restaurants.csv").read_text(encoding="utf-8").splitlines()
    r_csv_lines[1] = r_csv_lines[1].rsplit(",", 1)[0] + ",4"
    (data_dir / "restaurants.csv").write_text("\n".join(r_csv_lines) + "\n", encoding="utf-8")

    with pytest.raises(Exception, match="less than or equal to 3|price_band"):
        load_and_validate_datasets(data_dir=data_dir)


def test_rejects_invalid_spice_level_above_5(tmp_path: Path) -> None:
    data_dir = _copy_data_dir(tmp_path)
    d_json_path = data_dir / "dishes.json"
    d_rows: list[dict[str, Any]] = json.loads(d_json_path.read_text(encoding="utf-8"))
    d_rows[0]["spice_level"] = 6
    d_json_path.write_text(json.dumps(d_rows), encoding="utf-8")

    d_csv_lines = (data_dir / "dishes.csv").read_text(encoding="utf-8").splitlines()
    cols = d_csv_lines[1].split(",")
    cols[5] = "6"
    d_csv_lines[1] = ",".join(cols)
    (data_dir / "dishes.csv").write_text("\n".join(d_csv_lines) + "\n", encoding="utf-8")

    with pytest.raises(Exception, match="less than or equal to 5|spice_level"):
        load_and_validate_datasets(data_dir=data_dir)


async def test_seed_database_is_transactional_and_idempotent_with_mock_session() -> None:
    session = MagicMock()
    session.in_transaction.return_value = False
    tx_cm = MagicMock()
    tx_cm.__aenter__ = AsyncMock(return_value=None)
    tx_cm.__aexit__ = AsyncMock(return_value=None)
    session.begin.return_value = tx_cm

    def _scalar_result(value: Any) -> MagicMock:
        res = MagicMock()
        res.scalar_one.return_value = value
        return res

    def _list_result(values: list[str]) -> MagicMock:
        res = MagicMock()
        scalars = MagicMock()
        scalars.all.return_value = values
        res.scalars.return_value = scalars
        return res

    # Simulate first run inserting all rows, second run inserting 0 rows.
    session.execute = AsyncMock(
        side_effect=[
            _list_result([f"R{i:03d}" for i in range(1, 121)]),
            _list_result([f"D{i:04d}" for i in range(1, 3001)]),
            _scalar_result(120),
            _scalar_result(3000),
            _list_result([]),
            _list_result([]),
            _scalar_result(120),
            _scalar_result(3000),
        ]
    )

    first = await seed_database(session)
    second = await seed_database(session)

    assert first.restaurants_inserted == 120
    assert first.dishes_inserted == 3000
    assert second.restaurants_inserted == 0
    assert second.dishes_inserted == 0
    assert second.total_restaurants_in_db == 120
    assert second.total_dishes_in_db == 3000
    assert session.begin.call_count == 2
