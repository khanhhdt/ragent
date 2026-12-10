"""Add message_feedback table for user thumbs-up/down ratings and evaluation flywheel logging."""

from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "message_feedback",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("message_id", sa.String(length=36), nullable=False),
        sa.Column("member_id", sa.String(length=36), nullable=False),
        sa.Column("rating", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=True),
        sa.Column("comment", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["member_id"], ["members.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("message_id"),
    )
    op.create_index("ix_message_feedback_tenant_id", "message_feedback", ["tenant_id"])
    op.create_index("ix_message_feedback_member_id", "message_feedback", ["member_id"])
    op.create_index(
        "ix_message_feedback_tenant_rating",
        "message_feedback",
        ["tenant_id", "rating", "updated_at"],
    )


def downgrade():
    op.drop_index("ix_message_feedback_tenant_rating", table_name="message_feedback")
    op.drop_index("ix_message_feedback_member_id", table_name="message_feedback")
    op.drop_index("ix_message_feedback_tenant_id", table_name="message_feedback")
    op.drop_table("message_feedback")
