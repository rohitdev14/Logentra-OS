"""Require a password change after an administrator resets a password."""

from alembic import op
import sqlalchemy as sa

revision = "0013_must_change_password"
down_revision = "0012_reading_contract"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("must_change_password", sa.Integer(), nullable=False, server_default="0"))


def downgrade():
    op.drop_column("users", "must_change_password")
