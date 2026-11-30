"""Version workflows, bind approvals to actions, and track document sources."""

from datetime import datetime, timedelta, timezone

from alembic import op
import sqlalchemy as sa

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("agent_runs", sa.Column("workflow_id", sa.String(64), nullable=False, server_default="purchase"))
    op.add_column("agent_runs", sa.Column("workflow_version", sa.Integer(), nullable=False, server_default="1"))
    op.add_column("agent_runs", sa.Column("workflow_input", sa.JSON(), nullable=True))
    op.add_column("agent_runs", sa.Column("knowledge_versions", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("sandbox_orders", sa.Column("kind", sa.String(24), nullable=False, server_default="order"))

    op.add_column("approvals", sa.Column("action_key", sa.String(64), nullable=False, server_default="order"))
    op.add_column("approvals", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    approvals = sa.table("approvals", sa.column("expires_at", sa.DateTime(timezone=True)))
    op.execute(approvals.update().values(expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
    with op.batch_alter_table(
        "approvals", naming_convention={"uq": "%(table_name)s_%(column_0_name)s_key"},
    ) as batch:
        batch.drop_constraint("approvals_run_id_key", type_="unique")
        batch.create_unique_constraint("uq_approvals_run_action", ["run_id", "action_key"])
        batch.alter_column("expires_at", existing_type=sa.DateTime(timezone=True), nullable=False)

    op.create_table(
        "tool_executions",
        sa.Column("run_id", sa.String(36), sa.ForeignKey("agent_runs.id"), primary_key=True),
        sa.Column("action_key", sa.String(64), primary_key=True),
        sa.Column("tool_version", sa.Integer(), nullable=False),
        sa.Column("execution_key", sa.String(36), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("receipt", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "document_sources",
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("source_id", sa.String(64), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
    )
    op.create_table(
        "source_documents",
        sa.Column("tenant_id", sa.String(36), sa.ForeignKey("tenants.id"), primary_key=True),
        sa.Column("source_id", sa.String(64), primary_key=True),
        sa.Column("external_id", sa.String(255), primary_key=True),
        sa.Column("document_id", sa.String(36), sa.ForeignKey("documents.id"), nullable=False, unique=True),
    )


def downgrade():
    bind = op.get_bind()
    if bind.scalar(sa.text("SELECT count(*) FROM agent_runs WHERE workflow_id <> 'purchase' OR workflow_version <> 1")):
        raise RuntimeError("Restore the pre-upgrade snapshot to roll back with versioned runs")
    if bind.scalar(sa.text("SELECT count(*) FROM document_sources")):
        raise RuntimeError("Restore the pre-upgrade snapshot to roll back with managed sources")
    op.execute(sa.text("UPDATE jobs SET kind = 'purchase' WHERE kind = 'workflow'"))
    op.drop_table("source_documents")
    op.drop_table("document_sources")
    op.drop_table("tool_executions")
    with op.batch_alter_table("approvals") as batch:
        batch.drop_constraint("uq_approvals_run_action", type_="unique")
        batch.create_unique_constraint("approvals_run_id_key", ["run_id"])
        batch.drop_column("expires_at")
        batch.drop_column("action_key")
    op.drop_column("sandbox_orders", "kind")
    for name in ("knowledge_versions", "workflow_input", "workflow_version", "workflow_id"):
        op.drop_column("agent_runs", name)
