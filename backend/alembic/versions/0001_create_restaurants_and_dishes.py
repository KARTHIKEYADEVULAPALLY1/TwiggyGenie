"""Create restaurants and dishes tables.

Revision ID: 0001_catalog_tables
Revises:
Create Date: 2026-12-26 19:12:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_catalog_tables"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "restaurants",
        sa.Column("id", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("city", sa.String(length=64), nullable=False),
        sa.Column("cuisine", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("lat", sa.Double(), nullable=False),
        sa.Column("lng", sa.Double(), nullable=False),
        sa.Column("rating", sa.Double(), nullable=False),
        sa.Column("open_hours", sa.String(length=32), nullable=False),
        sa.Column("is_open", sa.Boolean(), nullable=False),
        sa.Column("price_band", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("rating >= 0.0 AND rating <= 5.0", name="ck_restaurants_rating_range"),
        sa.CheckConstraint(
            "price_band BETWEEN 1 AND 3", name="ck_restaurants_price_band_range"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_restaurants_city_open_rating",
        "restaurants",
        ["city", "is_open", sa.literal_column("rating DESC")],
        unique=False,
    )
    op.create_index(
        "idx_restaurants_cuisine_price",
        "restaurants",
        ["cuisine", "price_band"],
        unique=False,
    )

    op.create_table(
        "dishes",
        sa.Column("id", sa.String(length=10), nullable=False),
        sa.Column("restaurant_id", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("veg_type", sa.String(length=16), nullable=False),
        sa.Column("jain_friendly", sa.Boolean(), nullable=False),
        sa.Column("spice_level", sa.SmallInteger(), nullable=False),
        sa.Column(
            "allergens",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("prep_minutes", sa.Integer(), nullable=False),
        sa.Column("rating", sa.Double(), nullable=False),
        sa.CheckConstraint("veg_type IN ('veg', 'egg', 'nonveg')", name="ck_dishes_veg_type"),
        sa.CheckConstraint("spice_level BETWEEN 0 AND 5", name="ck_dishes_spice_level_range"),
        sa.CheckConstraint("price > 0", name="ck_dishes_price_positive"),
        sa.CheckConstraint("prep_minutes > 0", name="ck_dishes_prep_minutes_positive"),
        sa.CheckConstraint("rating >= 0.0 AND rating <= 5.0", name="ck_dishes_rating_range"),
        sa.ForeignKeyConstraint(["restaurant_id"], ["restaurants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_dishes_allergens_gin",
        "dishes",
        ["allergens"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "idx_dishes_diet_price_spice",
        "dishes",
        ["veg_type", "jain_friendly", "price", "spice_level"],
        unique=False,
    )
    op.create_index("idx_dishes_restaurant_id", "dishes", ["restaurant_id"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_dishes_restaurant_id", table_name="dishes")
    op.drop_index("idx_dishes_diet_price_spice", table_name="dishes")
    op.drop_index("idx_dishes_allergens_gin", table_name="dishes", postgresql_using="gin")
    op.drop_table("dishes")
    op.drop_index("idx_restaurants_cuisine_price", table_name="restaurants")
    op.drop_index("idx_restaurants_city_open_rating", table_name="restaurants")
    op.drop_table("restaurants")
