"""Create genie_sessions and genie_messages tables.

Revision ID: 0004_genie_sessions
Revises: 0003_carts_confirmations_orders
Create Date: 2026-12-26 21:20:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0004_genie_sessions"
down_revision: str | Sequence[str] | None = "0003_carts_confirmations_orders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "genie_sessions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "user_id", name="uq_genie_sessions_id_user"),
    )
    op.create_index(
        "idx_genie_sessions_user_updated",
        "genie_sessions",
        ["user_id", sa.text("updated_at DESC")],
        unique=False,
    )

    op.create_table(
        "genie_messages",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "tool_traces",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('user', 'assistant')", name="ck_genie_messages_role"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["session_id", "user_id"],
            ["genie_sessions.id", "genie_sessions.user_id"],
            ondelete="CASCADE",
            name="fk_genie_messages_session_owner",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "idx_genie_messages_session_created",
        "genie_messages",
        ["session_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_genie_messages_session_created", table_name="genie_messages")
    op.drop_table("genie_messages")
    op.drop_index("idx_genie_sessions_user_updated", table_name="genie_sessions")
    op.drop_table("genie_sessions")
