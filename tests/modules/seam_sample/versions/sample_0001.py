"""Create the test module's entries table."""
from alembic import op
import sqlalchemy as sa

revision = "seam_sample_0001"
down_revision = None
branch_labels = ("seam_sample",)
depends_on = "0012_reading_contract"


def upgrade():
    op.create_table(
        "seam_sample_entries",
        sa.Column("kind", sa.Text(), primary_key=True),
        sa.Column("subject", sa.Text(), primary_key=True),
    )


def downgrade():
    op.drop_table("seam_sample_entries")
