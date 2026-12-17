"""Add conversation title/pinning, document_bookmarks, and support_feedback tables."""

from alembic import op
import sqlalchemy as sa

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("conversations") as batch:
        batch.add_column(sa.Column("title", sa.String(length=160), nullable=True))
        batch.add_column(
            sa.Column("pinned", sa.Boolean(), nullable=False, server_default=sa.false())
        )
        batch.add_column(sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "document_bookmarks",
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("member_id", sa.String(length=36), sa.ForeignKey("members.id"), primary_key=True),
        sa.Column(
            "document_id",
            sa.String(length=36),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_document_bookmarks_tenant_id", "document_bookmarks", ["tenant_id"])
    op.create_index(
        "ix_document_bookmarks_member",
        "document_bookmarks",
        ["tenant_id", "member_id", "created_at"],
    )

    op.create_table(
        "support_feedback",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("member_id", sa.String(length=36), sa.ForeignKey("members.id"), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False, server_default="suggestion"),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("page_path", sa.String(length=255), nullable=True),
        sa.Column("user_agent", sa.String(length=300), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="open"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_support_feedback_tenant_id", "support_feedback", ["tenant_id"])
    op.create_index("ix_support_feedback_member_id", "support_feedback", ["member_id"])
    op.create_index(
        "ix_support_feedback_tenant_created",
        "support_feedback",
        ["tenant_id", "created_at"],
    )


def downgrade():
    op.drop_index("ix_support_feedback_tenant_created", table_name="support_feedback")
    op.drop_index("ix_support_feedback_member_id", table_name="support_feedback")
    op.drop_index("ix_support_feedback_tenant_id", table_name="support_feedback")
    op.drop_table("support_feedback")

    op.drop_index("ix_document_bookmarks_member", table_name="document_bookmarks")
    op.drop_index("ix_document_bookmarks_tenant_id", table_name="document_bookmarks")
    op.drop_table("document_bookmarks")

    with op.batch_alter_table("conversations") as batch:
        batch.drop_column("pinned_at")
        batch.drop_column("pinned")
        batch.drop_column("title")
