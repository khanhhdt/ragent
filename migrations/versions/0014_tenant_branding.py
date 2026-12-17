"""Add tenant branding and maintenance notice columns to tenants."""

from alembic import op
import sqlalchemy as sa

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("tenants") as batch:
        batch.add_column(sa.Column("brand_name", sa.String(length=120), nullable=True))
        batch.add_column(sa.Column("brand_tagline", sa.String(length=200), nullable=True))
        batch.add_column(sa.Column("maintenance_notice", sa.String(length=300), nullable=True))


def downgrade():
    with op.batch_alter_table("tenants") as batch:
        batch.drop_column("maintenance_notice")
        batch.drop_column("brand_tagline")
        batch.drop_column("brand_name")
