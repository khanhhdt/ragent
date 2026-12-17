"""Add user_notifications table and created_at/updated_at timestamps to jobs."""

from alembic import op
import sqlalchemy as sa

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "user_notifications",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("tenant_id", sa.String(length=36), sa.ForeignKey("tenants.id"), nullable=False),
        sa.Column("member_id", sa.String(length=36), sa.ForeignKey("members.id"), nullable=False),
        sa.Column("kind", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.String(length=500), nullable=False),
        sa.Column("link_path", sa.String(length=255), nullable=True),
        sa.Column("entity_type", sa.String(length=32), nullable=True),
        sa.Column("entity_id", sa.String(length=36), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index("ix_user_notifications_tenant_id", "user_notifications", ["tenant_id"])
    op.create_index("ix_user_notifications_member_id", "user_notifications", ["member_id"])
    op.create_index(
        "ix_user_notifications_inbox",
        "user_notifications",
        ["tenant_id", "member_id", "read_at", "created_at"],
    )

    with op.batch_alter_table("jobs") as batch:
        batch.add_column(
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=True,
                server_default=sa.func.now(),
            )
        )
        batch.add_column(
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=True,
                server_default=sa.func.now(),
            )
        )


def downgrade():
    with op.batch_alter_table("jobs") as batch:
        batch.drop_column("updated_at")
        batch.drop_column("created_at")

    op.drop_index("ix_user_notifications_inbox", table_name="user_notifications")
    op.drop_index("ix_user_notifications_member_id", table_name="user_notifications")
    op.drop_index("ix_user_notifications_tenant_id", table_name="user_notifications")
    op.drop_table("user_notifications")
