"""Add created_at and updated_at timestamps to documents for recency ordering."""

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("documents", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))
    now = datetime.now(timezone.utc)
    documents = sa.table(
        "documents",
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.execute(documents.update().values(created_at=now, updated_at=now))
    with op.batch_alter_table("documents") as batch:
        batch.alter_column("created_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        batch.alter_column("updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)
    op.create_index("ix_documents_tenant_updated", "documents", ["tenant_id", "updated_at", "created_at"], unique=False)


def downgrade():
    op.drop_index("ix_documents_tenant_updated", table_name="documents")
    with op.batch_alter_table("documents") as batch:
        batch.drop_column("updated_at")
        batch.drop_column("created_at")
