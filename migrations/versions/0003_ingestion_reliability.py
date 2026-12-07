"""Add job lease tracking, indexes, idempotency key, and widen job error details."""

from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("documents") as batch:
        batch.add_column(sa.Column("idempotency_key", sa.String(128), nullable=True))
        batch.create_unique_constraint("uq_documents_idempotency", ["tenant_id", "owner_id", "idempotency_key"])
    with op.batch_alter_table("jobs") as batch:
        batch.add_column(sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
        batch.alter_column("error", existing_type=sa.String(80), type_=sa.String(500), existing_nullable=True)
    op.create_index("ix_jobs_target_lookup", "jobs", ["kind", "target_id", "status", "available_at"])
    op.create_index("ix_jobs_running_lease", "jobs", ["status", "locked_until"])


def downgrade():
    op.drop_index("ix_jobs_running_lease", table_name="jobs")
    op.drop_index("ix_jobs_target_lookup", table_name="jobs")
    with op.batch_alter_table("jobs") as batch:
        batch.alter_column("error", existing_type=sa.String(500), type_=sa.String(80), existing_nullable=True)
        batch.drop_column("locked_until")
    with op.batch_alter_table("documents") as batch:
        batch.drop_constraint("uq_documents_idempotency", type_="unique")
        batch.drop_column("idempotency_key")
