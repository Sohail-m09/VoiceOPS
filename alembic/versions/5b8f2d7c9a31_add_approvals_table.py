
"""add approvals table

Revision ID: 5b8f2d7c9a31
Revises: 1e144494dfec
Create Date: 2026-11-30 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "5b8f2d7c9a31"
down_revision: str | Sequence[str] | None = "1e144494dfec"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "approvals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("action_type", sa.String(length=50), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=True),
        sa.Column("warehouse_id", sa.Uuid(), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decision_reason", sa.String(length=500), nullable=True),
        sa.Column(
            "request_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("result_reference", sa.String(length=100), nullable=True),
        sa.Column("failure_reason", sa.String(length=500), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "action_type IN ('order_approval')",
            name="ck_approvals_action_type",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', "
            "'cancelled', 'expired', 'executed', 'failed')",
            name="ck_approvals_status",
        ),
        sa.CheckConstraint(
            "action_type <> 'order_approval' OR order_id IS NOT NULL",
            name="ck_approvals_order_reference",
        ),
        sa.CheckConstraint(
            "status <> 'rejected' OR decision_reason IS NOT NULL",
            name="ck_approvals_rejection_reason",
        ),
        sa.ForeignKeyConstraint(
            ["order_id"],
            ["orders.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["warehouse_id"],
            ["warehouses.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"],
            ["users.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_index(
        "ix_approvals_status_warehouse_id",
        "approvals",
        ["status", "warehouse_id"],
        unique=False,
    )

    op.create_index(
        "ix_approvals_requested_by_created_at",
        "approvals",
        ["requested_by", "created_at"],
        unique=False,
    )

    op.create_index(
        "uq_approvals_one_open_per_order",
        "approvals",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text(
            "status IN ('pending', 'approved')"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_approvals_one_open_per_order",
        table_name="approvals",
    )

    op.drop_index(
        "ix_approvals_requested_by_created_at",
        table_name="approvals",
    )

    op.drop_index(
        "ix_approvals_status_warehouse_id",
        table_name="approvals",
    )

    op.drop_table("approvals")
