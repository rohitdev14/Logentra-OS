"""Store failure records and one selected code per dimension."""

import sqlalchemy as sa
from alembic import op

revision = "rel_0002_failure_records"
down_revision = "rel_0001_failure_codes"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "rel_work_order_failures",
        sa.Column("work_order_id", sa.Text(), sa.ForeignKey("work_orders.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("is_failure", sa.Integer()),
        sa.Column("failed_at", sa.Text()),
        sa.Column("restored_at", sa.Text()),
        sa.Column("kind", sa.Text(), nullable=False, server_default="failure"),
        sa.Column("note", sa.Text()),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.Column("updated_by_id", sa.Text(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.CheckConstraint("is_failure IN (0, 1)", name="ck_rel_work_order_failures_answer"),
        sa.CheckConstraint("kind IN ('failure', 'planned')", name="ck_rel_work_order_failures_kind"),
    )
    op.create_index("ix_rel_work_order_failures_failed_at", "rel_work_order_failures", ["failed_at"])
    op.create_table(
        "rel_failure_codes",
        sa.Column("work_order_id", sa.Text(), sa.ForeignKey("rel_work_order_failures.work_order_id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("dimension_key", sa.Text(), sa.ForeignKey("rel_dimensions.key", ondelete="RESTRICT"), primary_key=True),
        sa.Column("code_id", sa.Text(), sa.ForeignKey("rel_codes.id", ondelete="RESTRICT"), nullable=False),
    )
    op.create_index("ix_rel_failure_codes_code_id", "rel_failure_codes", ["code_id"])


def downgrade():
    op.drop_index("ix_rel_failure_codes_code_id", table_name="rel_failure_codes")
    op.drop_table("rel_failure_codes")
    op.drop_index("ix_rel_work_order_failures_failed_at", table_name="rel_work_order_failures")
    op.drop_table("rel_work_order_failures")
