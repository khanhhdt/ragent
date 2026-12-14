"""Add agent_runs timestamps, idempotency_key, analysis, approval comment, and audit indexes."""

from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("agent_runs", sa.Column("idempotency_key", sa.String(length=128), nullable=True))
    op.add_column("agent_runs", sa.Column("analysis", sa.JSON(), nullable=True))
    op.add_column("agent_runs", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_runs", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    now = datetime.now(timezone.utc)
    agent_runs = sa.table(
        "agent_runs",
        sa.column("created_at", sa.DateTime(timezone=True)),
        sa.column("updated_at", sa.DateTime(timezone=True)),
    )
    op.execute(agent_runs.update().values(created_at=now, updated_at=now))

    with op.batch_alter_table("agent_runs") as batch:
        batch.alter_column("created_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        batch.alter_column("updated_at", existing_type=sa.DateTime(timezone=True), nullable=False)
        batch.create_unique_constraint(
            "uq_agent_runs_idempotency",
            ["tenant_id", "requester_id", "idempotency_key"],
        )

    op.create_index(
        "ix_agent_runs_tenant_requester_created",
        "agent_runs",
        ["tenant_id", "requester_id", "created_at"],
        unique=False,
    )
    op.add_column("approvals", sa.Column("comment", sa.String(length=500), nullable=True))
    op.create_index(
        "ix_audit_events_run_created",
        "audit_events",
        ["run_id", "created_at"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_audit_events_run_created", table_name="audit_events")
    with op.batch_alter_table("approvals") as batch:
        batch.drop_column("comment")
    op.drop_index("ix_agent_runs_tenant_requester_created", table_name="agent_runs")
    with op.batch_alter_table("agent_runs") as batch:
        batch.drop_constraint("uq_agent_runs_idempotency", type_="unique")
        batch.drop_column("updated_at")
        batch.drop_column("created_at")
        batch.drop_column("analysis")
        batch.drop_column("idempotency_key")
