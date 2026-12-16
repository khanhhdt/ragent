"""Add profile customization columns (job_title, display_name_custom, avatar_bytes, avatar_updated_at) to members."""

from alembic import op
import sqlalchemy as sa

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("members") as batch:
        batch.add_column(sa.Column("job_title", sa.String(length=120), nullable=True))
        batch.add_column(
            sa.Column(
                "display_name_custom",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(sa.Column("avatar_bytes", sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column("avatar_updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table("members") as batch:
        batch.drop_column("avatar_updated_at")
        batch.drop_column("avatar_bytes")
        batch.drop_column("display_name_custom")
        batch.drop_column("job_title")
