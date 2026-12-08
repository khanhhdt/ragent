"""Add document business metadata columns and document_tags table for pre-filtering."""

from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("documents") as batch:
        batch.add_column(sa.Column("category", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("effective_date", sa.Date(), nullable=True))
    op.create_index("ix_documents_tenant_category", "documents", ["tenant_id", "category"], unique=False)
    op.create_index(
        "ix_documents_tenant_effective_date", "documents", ["tenant_id", "effective_date"], unique=False,
    )
    op.create_table(
        "document_tags",
        sa.Column("document_id", sa.String(length=36), nullable=False),
        sa.Column("tag", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"]),
        sa.PrimaryKeyConstraint("document_id", "tag"),
    )
    op.create_index("ix_document_tags_tag", "document_tags", ["tag"], unique=False)


def downgrade():
    op.drop_index("ix_document_tags_tag", table_name="document_tags")
    op.drop_table("document_tags")
    op.drop_index("ix_documents_tenant_effective_date", table_name="documents")
    op.drop_index("ix_documents_tenant_category", table_name="documents")
    with op.batch_alter_table("documents") as batch:
        batch.drop_column("effective_date")
        batch.drop_column("category")
