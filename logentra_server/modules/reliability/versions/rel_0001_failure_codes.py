"""Create and seed the failure-code library dimensions and settings."""

from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "rel_0001_failure_codes"
down_revision = None
branch_labels = ("reliability",)
depends_on = "0019_work_order_type"


def upgrade():
    dimensions = op.create_table(
        "rel_dimensions",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("required", sa.Integer(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.CheckConstraint("required IN (0, 1)", name="ck_rel_dimensions_required"),
        sa.CheckConstraint("active IN (0, 1)", name="ck_rel_dimensions_active"),
    )
    op.create_table(
        "rel_codes",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("dimension_key", sa.Text(), sa.ForeignKey("rel_dimensions.key", ondelete="RESTRICT"), nullable=False),
        sa.Column("parent_id", sa.Text(), sa.ForeignKey("rel_codes.id", ondelete="RESTRICT")),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("equipment_category", sa.Text()),
        sa.Column("active", sa.Integer(), nullable=False),
        sa.Column("sort_order", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.UniqueConstraint("dimension_key", "code", name="uq_rel_codes_dimension_code"),
        sa.CheckConstraint("active IN (0, 1)", name="ck_rel_codes_active"),
    )
    op.create_index("ix_rel_codes_tree", "rel_codes", ["dimension_key", "parent_id", "sort_order"])
    settings = op.create_table(
        "rel_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("value", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
    )
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    op.bulk_insert(dimensions, [
        {"key": label.lower(), "label": label, "required": int(index == 0), "sort_order": index,
         "active": 1, "updated_at": now}
        for index, label in enumerate(("Problem", "Cause", "Remedy"))
    ])
    op.bulk_insert(settings, [{"key": key, "value": value, "updated_at": now}
                              for key, value in (("tracking_start", now), ("require_at", "off"))])


def downgrade():
    op.drop_table("rel_settings")
    op.drop_index("ix_rel_codes_tree", table_name="rel_codes")
    op.drop_table("rel_codes")
    op.drop_table("rel_dimensions")
