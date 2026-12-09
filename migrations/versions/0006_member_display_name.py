"""Add display_name column to members for human-readable ACL sharing."""

from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("members") as batch:
        batch.add_column(sa.Column("display_name", sa.String(length=120), nullable=True))


def downgrade():
    with op.batch_alter_table("members") as batch:
        batch.drop_column("display_name")
