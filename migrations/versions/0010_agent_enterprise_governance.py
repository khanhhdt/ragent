"""Add attachments, multi-step approvals, delegations, notification outbox, and structured audit details."""

from alembic import op
import sqlalchemy as sa

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("approvals") as batch:
        batch.add_column(sa.Column("step_order", sa.Integer(), nullable=False, server_default="1"))
        batch.add_column(sa.Column("required_role", sa.String(length=20), nullable=False, server_default="manager"))
        batch.alter_column("decision", existing_type=sa.String(length=12), type_=sa.String(length=20))
        batch.drop_constraint("uq_approvals_run_action", type_="unique")
        batch.create_unique_constraint("uq_approvals_run_action_step", ["run_id", "action_key", "step_order"])

    op.add_column("audit_events", sa.Column("details", sa.JSON(), nullable=True))
    op.add_column(
        "workflow_policies",
        sa.Column("require_two_step_approval", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.create_table(
        "agent_attachments",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("uploader_id", sa.String(length=36), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("media_type", sa.String(length=120), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("object_key", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"]),
        sa.ForeignKeyConstraint(["uploader_id"], ["members.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_attachments_tenant_id", "agent_attachments", ["tenant_id"], unique=False)
    op.create_index("ix_agent_attachments_run", "agent_attachments", ["run_id", "created_at"], unique=False)

    op.create_table(
        "approval_delegations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("delegator_id", sa.String(length=36), nullable=False),
        sa.Column("delegate_id", sa.String(length=36), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["delegator_id"], ["members.id"]),
        sa.ForeignKeyConstraint(["delegate_id"], ["members.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_approval_delegations_tenant_id", "approval_delegations", ["tenant_id"], unique=False)
    op.create_index("ix_approval_delegations_delegator_id", "approval_delegations", ["delegator_id"], unique=False)
    op.create_index("ix_approval_delegations_delegate_id", "approval_delegations", ["delegate_id"], unique=False)
    op.create_index(
        "ix_approval_delegations_lookup",
        "approval_delegations",
        ["tenant_id", "delegate_id", "active", "expires_at"],
        unique=False,
    )

    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("run_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=40), nullable=False),
        sa.Column("recipient_role", sa.String(length=32), nullable=True),
        sa.Column("recipient_id", sa.String(length=36), nullable=True),
        sa.Column("channel", sa.String(length=24), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.String(length=300), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["run_id"], ["agent_runs.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_notification_outbox_tenant_id", "notification_outbox", ["tenant_id"], unique=False)
    op.create_index("ix_notification_outbox_run_id", "notification_outbox", ["run_id"], unique=False)
    op.create_index("ix_notification_outbox_status", "notification_outbox", ["status", "created_at"], unique=False)


def downgrade():
    op.drop_index("ix_notification_outbox_status", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_run_id", table_name="notification_outbox")
    op.drop_index("ix_notification_outbox_tenant_id", table_name="notification_outbox")
    op.drop_table("notification_outbox")

    op.drop_index("ix_approval_delegations_lookup", table_name="approval_delegations")
    op.drop_index("ix_approval_delegations_delegate_id", table_name="approval_delegations")
    op.drop_index("ix_approval_delegations_delegator_id", table_name="approval_delegations")
    op.drop_index("ix_approval_delegations_tenant_id", table_name="approval_delegations")
    op.drop_table("approval_delegations")

    op.drop_index("ix_agent_attachments_run", table_name="agent_attachments")
    op.drop_index("ix_agent_attachments_tenant_id", table_name="agent_attachments")
    op.drop_table("agent_attachments")

    with op.batch_alter_table("workflow_policies") as batch:
        batch.drop_column("require_two_step_approval")
    with op.batch_alter_table("audit_events") as batch:
        batch.drop_column("details")
    with op.batch_alter_table("approvals") as batch:
        batch.drop_constraint("uq_approvals_run_action_step", type_="unique")
        batch.create_unique_constraint("uq_approvals_run_action", ["run_id", "action_key"])
        batch.alter_column("decision", existing_type=sa.String(length=20), type_=sa.String(length=12))
        batch.drop_column("required_role")
        batch.drop_column("step_order")
