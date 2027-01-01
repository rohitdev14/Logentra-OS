"""Link spare parts to equipment."""

import sqlalchemy as sa
from alembic import op

revision = "spares_0003_where_used"
down_revision = "spares_0002_stock_ledger"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "spares_equipment_parts",
        sa.Column(
            "equipment_id",
            sa.Text(),
            sa.ForeignKey("equipment.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "part_id",
            sa.Text(),
            sa.ForeignKey("spares_parts.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    op.create_index(
        "ix_spares_equipment_parts_part_id", "spares_equipment_parts", ["part_id"]
    )


def downgrade():
    op.drop_index(
        "ix_spares_equipment_parts_part_id", table_name="spares_equipment_parts"
    )
    op.drop_table("spares_equipment_parts")
