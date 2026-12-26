"""Create carts, cart_items, order_confirmations, orders, and order_items tables.

Revision ID: 0003_carts_confirmations_orders
Revises: 0002_users_table
Create Date: 2026-12-26 20:03:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0003_carts_confirmations_orders"
down_revision: str | Sequence[str] | None = "0002_users_table"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "carts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("restaurant_id", sa.String(length=10), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["restaurant_id"], ["restaurants.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
    )

    op.create_table(
        "cart_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dish_id", sa.String(length=10), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_cart_items_quantity_positive"),
        sa.ForeignKeyConstraint(["cart_id"], ["carts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dish_id"], ["dishes.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("cart_id", "dish_id", name="uq_cart_items_cart_dish"),
    )

    op.create_table(
        "order_confirmations",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("cart_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("confirmation_type", sa.String(length=24), nullable=False),
        sa.Column("parent_confirmation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("parent_type", sa.String(length=24), nullable=True),
        sa.Column("cart_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("cart_hash", sa.String(length=64), nullable=False),
        sa.Column("profile_hash", sa.String(length=64), nullable=False),
        sa.Column("delivery_address", sa.Text(), nullable=True),
        sa.Column("delivery_lat", sa.Double(), nullable=False),
        sa.Column("delivery_lng", sa.Double(), nullable=False),
        sa.Column("total_amount", sa.Integer(), nullable=False),
        sa.Column("prep_minutes", sa.Integer(), nullable=False),
        sa.Column("eta_minutes", sa.Integer(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalidated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("invalidation_reason", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "confirmation_type IN ('PREVIEW', 'RENEWED_HIGH_VALUE')",
            name="ck_order_confirmations_type",
        ),
        sa.CheckConstraint("total_amount > 0", name="ck_order_confirmations_total_positive"),
        sa.CheckConstraint(
            "confirmation_type != 'RENEWED_HIGH_VALUE' OR total_amount > 2000",
            name="ck_order_confirmations_high_value_threshold",
        ),
        sa.CheckConstraint(
            "(confirmation_type = 'PREVIEW' AND parent_confirmation_id IS NULL "
            "AND parent_type IS NULL) OR "
            "(confirmation_type = 'RENEWED_HIGH_VALUE' AND parent_confirmation_id IS NOT NULL "
            "AND parent_type = 'PREVIEW')",
            name="ck_order_confirmations_parent_consistency",
        ),
        sa.ForeignKeyConstraint(["cart_id"], ["carts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            [
                "parent_confirmation_id",
                "user_id",
                "parent_type",
                "cart_hash",
                "profile_hash",
                "total_amount",
            ],
            [
                "order_confirmations.id",
                "order_confirmations.user_id",
                "order_confirmations.confirmation_type",
                "order_confirmations.cart_hash",
                "order_confirmations.profile_hash",
                "order_confirmations.total_amount",
            ],
            name="fk_order_confirmations_parent_binding",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
        sa.UniqueConstraint(
            "id",
            "user_id",
            "confirmation_type",
            "cart_hash",
            "profile_hash",
            "total_amount",
            name="uq_order_confirmations_parent_binding",
        ),
    )
    op.create_index(
        "idx_confirmations_user_active",
        "order_confirmations",
        ["user_id", "expires_at"],
        unique=False,
        postgresql_where=sa.text("consumed_at IS NULL AND invalidated_at IS NULL"),
    )
    op.create_index(
        "uq_active_renewed_per_preview",
        "order_confirmations",
        ["parent_confirmation_id"],
        unique=True,
        postgresql_where=sa.text("parent_confirmation_id IS NOT NULL AND invalidated_at IS NULL"),
    )

    op.create_table(
        "orders",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("restaurant_id", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("total_amount", sa.Integer(), nullable=False),
        sa.Column("prep_minutes", sa.Integer(), nullable=False),
        sa.Column("eta_minutes", sa.Integer(), nullable=False),
        sa.Column("delivery_address", sa.Text(), nullable=True),
        sa.Column("delivery_lat", sa.Double(), nullable=False),
        sa.Column("delivery_lng", sa.Double(), nullable=False),
        sa.Column("preview_confirmation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("renewed_confirmation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "status_updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("next_transition_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY', "
            "'DELIVERED', 'CANCELLED')",
            name="ck_orders_status",
        ),
        sa.CheckConstraint("total_amount > 0", name="ck_orders_total_positive"),
        sa.ForeignKeyConstraint(["preview_confirmation_id"], ["order_confirmations.id"]),
        sa.ForeignKeyConstraint(["renewed_confirmation_id"], ["order_confirmations.id"]),
        sa.ForeignKeyConstraint(["restaurant_id"], ["restaurants.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("preview_confirmation_id"),
        sa.UniqueConstraint("renewed_confirmation_id"),
    )
    op.create_index(
        "idx_orders_simulator_due",
        "orders",
        ["next_transition_at"],
        unique=False,
        postgresql_where=sa.text(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY')"
        ),
    )
    op.create_index(
        "idx_orders_user_created",
        "orders",
        ["user_id", sa.literal_column("created_at DESC")],
        unique=False,
    )

    op.create_table(
        "order_items",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("dish_id", sa.String(length=10), nullable=False),
        sa.Column("dish_name", sa.String(length=160), nullable=False),
        sa.Column("unit_price", sa.Integer(), nullable=False),
        sa.Column("prep_minutes", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_order_items_quantity_positive"),
        sa.ForeignKeyConstraint(["dish_id"], ["dishes.id"]),
        sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("order_items")
    op.drop_index("idx_orders_user_created", table_name="orders")
    op.drop_index(
        "idx_orders_simulator_due",
        table_name="orders",
        postgresql_where=sa.text(
            "status IN ('PLACED', 'ACCEPTED', 'PREPARING', 'OUT_FOR_DELIVERY')"
        ),
    )
    op.drop_table("orders")
    op.drop_index(
        "uq_active_renewed_per_preview",
        table_name="order_confirmations",
        postgresql_where=sa.text("parent_confirmation_id IS NOT NULL AND invalidated_at IS NULL"),
    )
    op.drop_index(
        "idx_confirmations_user_active",
        table_name="order_confirmations",
        postgresql_where=sa.text("consumed_at IS NULL AND invalidated_at IS NULL"),
    )
    op.drop_table("order_confirmations")
    op.drop_table("cart_items")
    op.drop_table("carts")
