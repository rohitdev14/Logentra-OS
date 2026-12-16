"""Add stock balances and the movement journal."""

import sqlalchemy as sa
from alembic import op

revision = "spares_0002_stock_ledger"
down_revision = "spares_0001_catalog"


def upgrade():
    op.create_table(
        "spares_stock_levels",
        sa.Column("part_id", sa.Text(), nullable=False),
        sa.Column("storeroom_id", sa.Text(), nullable=False),
        sa.Column("on_hand_milli", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("min_milli", sa.Integer(), nullable=True),
        sa.Column("reorder_milli", sa.Integer(), nullable=True),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("min_milli >= 0", name="ck_spares_min"),
        sa.CheckConstraint("reorder_milli >= 0", name="ck_spares_reorder"),
        sa.ForeignKeyConstraint(["part_id"], ["spares_parts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["storeroom_id"], ["spares_storerooms.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("part_id", "storeroom_id"),
    )
    op.create_index("ix_spares_levels_room", "spares_stock_levels", ["storeroom_id"], unique=False)
    op.create_table(
        "spares_movements",
        sa.Column(
            "id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), autoincrement=True, nullable=False
        ),
        sa.Column("part_id", sa.Text(), nullable=False),
        sa.Column("storeroom_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("quantity_milli", sa.BigInteger(), nullable=False),
        sa.Column("balance_after_milli", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("work_order_id", sa.Text(), nullable=True),
        sa.Column("transfer_id", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=True),
        sa.Column("demo_opening", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("is_count", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("actor", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "quantity_milli <> 0 AND (kind = 'adjustment' OR (kind IN ('receipt','return','transfer_in') AND quantity_milli > 0) OR (kind IN ('issue','transfer_out') AND quantity_milli < 0))",
            name="ck_spares_sign",
        ),
        sa.ForeignKeyConstraint(["part_id"], ["spares_parts.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["storeroom_id"], ["spares_storerooms.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["work_order_id"], ["work_orders.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_spares_created", "spares_movements", ["created_at"], unique=False)
    op.create_index("ix_spares_running", "spares_movements", ["part_id", "storeroom_id", "id"], unique=False)
    op.create_index("ix_spares_transfer", "spares_movements", ["transfer_id"], unique=False)
    op.create_index("ix_spares_work_order", "spares_movements", ["work_order_id"], unique=False)


def downgrade():
    op.drop_table("spares_movements")
    op.drop_table("spares_stock_levels")
