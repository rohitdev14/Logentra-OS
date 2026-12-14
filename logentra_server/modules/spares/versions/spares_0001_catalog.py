"""Create the spare parts catalog and seed standard units."""

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "spares_0001_catalog"
down_revision = None
branch_labels = ("spares",)
depends_on = "0019_work_order_type"


def upgrade():
    units = op.create_table(
        "spares_units",
        sa.Column("code", sa.Text(), primary_key=True),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("decimals", sa.Integer(), nullable=False),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("decimals BETWEEN 0 AND 3", name="ck_spares_units_decimals"),
        sa.CheckConstraint("active IN (0, 1)", name="ck_spares_units_active"),
    )
    op.create_table(
        "spares_parts",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("part_number", sa.Text(), nullable=False),
        sa.Column("part_key", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("category", sa.Text()),
        sa.Column("unit_code", sa.Text(), sa.ForeignKey("spares_units.code", ondelete="RESTRICT"), nullable=False),
        sa.Column("manufacturer", sa.Text()),
        sa.Column("manufacturer_part_number", sa.Text()),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("active IN (0, 1)", name="ck_spares_parts_active"),
    )
    op.create_index("ix_spares_parts_category", "spares_parts", ["category"])
    op.create_index("ix_spares_parts_active", "spares_parts", ["active"])
    op.create_table(
        "spares_storerooms",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("code", sa.Text(), nullable=False, unique=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("site_id", sa.Text(), sa.ForeignKey("sites.id", ondelete="SET NULL")),
        sa.Column("area_id", sa.Text(), sa.ForeignKey("areas.id", ondelete="SET NULL")),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("active IN (0, 1)", name="ck_spares_storerooms_active"),
    )
    op.create_index("ix_spares_storerooms_site_id", "spares_storerooms", ["site_id"])
    settings = op.create_table(
        "spares_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    op.bulk_insert(units, [
        {"code": code, "label": label, "decimals": decimals, "active": 1,
         "sort_order": index * 10, "updated_at": stamp}
        for index, (code, label, decimals) in enumerate(
            (("ea", "Each", 0), ("pair", "Pair", 0), ("set", "Set", 0), ("box", "Box", 0),
             ("m", "Metre", 2), ("l", "Litre", 2), ("kg", "Kilogram", 3)), start=1)
    ])
    op.bulk_insert(settings, [{"key": "negative_stock", "value": "allow", "updated_at": stamp}])


def downgrade():
    op.drop_table("spares_settings")
    op.drop_index("ix_spares_storerooms_site_id", table_name="spares_storerooms")
    op.drop_table("spares_storerooms")
    op.drop_index("ix_spares_parts_active", table_name="spares_parts")
    op.drop_index("ix_spares_parts_category", table_name="spares_parts")
    op.drop_table("spares_parts")
    op.drop_table("spares_units")
