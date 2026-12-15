import logging
import time
from datetime import timedelta

from sqlalchemy import delete, select, text

from ragent.agent.execution import _record_run_metric, audit
from ragent.models import AgentRun, Approval, RateLimitCounter, utc_time, utcnow

logger = logging.getLogger("ragent")
TERMINAL_RUN_STATUSES = ("succeeded", "rejected", "cancelled", "expired", "failed", "denied")


def expire_all_stale_approvals(services) -> int:
    now = utcnow()
    with services.sessions.begin() as db:
        stale_runs = list(db.scalars(
            select(AgentRun)
            .join(Approval, Approval.run_id == AgentRun.id)
            .where(
                AgentRun.status == "pending_approval",
                Approval.decision.is_(None),
                Approval.expires_at <= now,
            )
            .with_for_update(of=AgentRun)
        ))
        for run in stale_runs:
            run.status = "expired"
            run.updated_at = now
            audit(db, run, "approval_expired")
            _record_run_metric(run.workflow_id, "expired")
        return len(stale_runs)


def revoke_expired_jit_access(services) -> int:
    """Automatically mark expired JIT access-request grants as revoked and record audit trail."""
    now = utcnow()
    revoked = 0
    with services.sessions.begin() as db:
        runs = list(db.scalars(
            select(AgentRun)
            .where(
                AgentRun.workflow_id == "access-request",
                AgentRun.status == "succeeded",
            )
            .with_for_update()
        ))
        for run in runs:
            result = dict(run.result or {})
            if result.get("access_revoked_at"):
                continue
            proposal = run.proposal or {}
            duration_days = int(proposal.get("duration_days") or 7)
            grant_expires_at = utc_time(run.updated_at) + timedelta(days=duration_days)
            if grant_expires_at <= now:
                result["access_revoked_at"] = now.isoformat()
                run.result = result
                run.updated_at = now
                audit(db, run, "access_revoked")
                revoked += 1
    return revoked


def prune_old_checkpoints(services, retention_days: int | None = None) -> int:
    """Prune PostgreSQL LangGraph checkpoints for terminal runs older than retention_days."""
    days = retention_days if retention_days is not None else services.settings.checkpoint_retention_days
    cutoff = utcnow() - timedelta(days=days)
    pruned = 0
    with services.sessions.begin() as db:
        if db.bind.dialect.name != "postgresql":
            return 0
        old_runs = list(db.execute(
            select(AgentRun.tenant_id, AgentRun.id).where(
                AgentRun.status.in_(TERMINAL_RUN_STATUSES),
                AgentRun.updated_at <= cutoff,
            ).limit(500)
        ))
        if not old_runs:
            return 0
        thread_ids = [f"{tenant_id}:{run_id}" for tenant_id, run_id in old_runs]
        for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
            exists_table = db.scalar(text("SELECT to_regclass(:name)"), {"name": f"public.{table}"})
            if not exists_table:
                continue
            res = db.execute(
                text(f"DELETE FROM {table} WHERE thread_id = ANY(:threads)"),
                {"threads": thread_ids},
            )
            if table == "checkpoints":
                pruned = res.rowcount or 0
    return pruned


def cleanup_rate_limit_windows(services) -> int:
    cutoff_window = int(time.time() // 60) - 5
    with services.sessions.begin() as db:
        res = db.execute(delete(RateLimitCounter).where(RateLimitCounter.window_start < cutoff_window))
        return res.rowcount or 0


def run_housekeeping(services, *, retention_days: int | None = None) -> dict[str, int]:
    expired = expire_all_stale_approvals(services)
    revoked_jit = revoke_expired_jit_access(services)
    pruned_checkpoints = prune_old_checkpoints(services, retention_days=retention_days)
    cleaned_windows = cleanup_rate_limit_windows(services)
    summary = {
        "expired_approvals": expired,
        "revoked_jit_grants": revoked_jit,
        "pruned_checkpoints": pruned_checkpoints,
        "cleaned_rate_limit_windows": cleaned_windows,
    }
    if any(summary.values()):
        logger.info("agent_housekeeping %s", " ".join(f"{k}={v}" for k, v in summary.items()))
    return summary
