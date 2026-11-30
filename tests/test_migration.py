from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from ragent.db import sessions
from ragent.models import AgentRun, Approval, SandboxOrder, utc_time


def test_migration_preserves_existing_purchase_approval_and_receipt(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'legacy.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    config = Config("alembic.ini")
    command.upgrade(config, "0001")
    db = sessions(url)
    with db.begin() as session:
        for statement in (
            "INSERT INTO tenants VALUES ('company','Company',0)",
            "INSERT INTO members (id,tenant_id,issuer,subject,department,role,active) "
            "VALUES ('user','company','https://idp.example.test','subject','ops','employee',1)",
            "INSERT INTO agent_runs (id,tenant_id,requester_id,department,request,status) "
            "VALUES ('run','company','user','ops','Mua 2 máy LAP-100','pending_approval')",
            "INSERT INTO approvals (id,run_id,proposal_hash) VALUES ('approval','run','old-hash')",
            "INSERT INTO sandbox_orders VALUES ('company','run','old-hash','receipt')",
        ):
            session.execute(sa.text(statement))
    command.upgrade(config, "head")
    with db() as session:
        run = session.get(AgentRun, "run")
        assert (run.workflow_id, run.workflow_version, run.request) == ("purchase", 1, "Mua 2 máy LAP-100")
        approval = session.get(Approval, "approval")
        assert approval.action_key == "order" and approval.proposal_hash == "old-hash"
        assert utc_time(approval.expires_at) > datetime.now(timezone.utc)
        assert session.get(SandboxOrder, ("company", "run")).order_id == "receipt"
    command.check(config)
