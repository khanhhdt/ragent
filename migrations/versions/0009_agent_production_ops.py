"""Add workflow_policies for dynamic per-tenant governance and rate_limit_counters for distributed throttling."""

from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "workflow_policies",
        sa.Column("tenant_id", sa.String(length=36), nullable=False),
        sa.Column("workflow_id", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("approval_ttl_seconds", sa.Integer(), nullable=True),
        sa.Column("auto_approve_max_cents", sa.Integer(), nullable=True),
        sa.Column("escalation_threshold_cents", sa.Integer(), nullable=True),
        sa.Column("escalation_threshold_vnd", sa.BigInteger(), nullable=True),
        sa.Column("extended_leave_days", sa.Integer(), nullable=True),
        sa.Column("max_jit_days", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.String(length=36), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["members.id"]),
        sa.PrimaryKeyConstraint("tenant_id", "workflow_id"),
    )
    op.create_table(
        "rate_limit_counters",
        sa.Column("member_id", sa.String(length=36), nullable=False),
        sa.Column("operation", sa.String(length=32), nullable=False),
        sa.Column("window_start", sa.BigInteger(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("member_id", "operation", "window_start"),
    )
    op.create_index("ix_rate_limit_window", "rate_limit_counters", ["window_start"], unique=False)


def downgrade():
    op.drop_index("ix_rate_limit_window", table_name="rate_limit_counters")
    op.drop_table("rate_limit_counters")
    op.drop_table("workflow_policies")
