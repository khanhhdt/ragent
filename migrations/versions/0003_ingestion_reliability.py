"""Add job lease tracking and widen job error details for ingestion reliability."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
        batch.alter_column("error", existing_type=sa.String(80), type_=sa.String(500), existing_nullable=True)


def downgrade():
    with op.batch_alter_table("jobs") as batch:
        batch.alter_column("error", existing_type=sa.String(500), type_=sa.String(80), existing_nullable=True)
        batch.drop_column("locked_until")
