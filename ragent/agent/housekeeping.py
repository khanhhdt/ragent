import logging
import time
from datetime import timedelta

from sqlalchemy import delete, select, text

from ragent.agent.connectors import get_connectors
from ragent.agent.execution import _record_run_metric, audit
from ragent.agent.notifications import dispatch_notifications, enqueue_notification
from ragent.models import AgentRun, Approval, NotificationOutbox, RateLimitCounter, utc_time, utcnow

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
    """Automatically revoke expired JIT access-request grants on IAM connector and record audit trail."""
    now = utcnow()
    revoked = 0
    iam = get_connectors(services).iam if getattr(services, "sandbox", None) or getattr(services, "connectors", None) else None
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
                revoke_info: dict = {}
                if iam is not None and hasattr(iam, "revoke_access_grant"):
                    try:
                        revoke_info = iam.revoke_access_grant(run.tenant_id, run.id) or {}
                    except Exception as error:
                        logger.warning(
                            "jit_revoke_connector_failed run_id=%s error=%s",
                            run.id,
                            type(error).__name__,
                        )
                        continue
                result["access_revoked_at"] = now.isoformat()
                if revoke_info.get("keycloak_role"):
                    result["revoked_role"] = revoke_info["keycloak_role"]
                run.result = result
                run.updated_at = now
                audit(
                    db,
                    run,
                    "access_revoked",
                    details={
                        "grant_id": result.get("grant_id"),
                        "reason": "jit_expired",
                        **({"keycloak_role": revoke_info["keycloak_role"]} if revoke_info.get("keycloak_role") else {}),
                    },
                )
                enqueue_notification(
                    db,
                    run,
                    "access_revoked",
                    {"grant_id": result.get("grant_id"), "reason": "jit_expired"},
                    recipient_id=run.requester_id,
                    settings=services.settings,
                )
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


def emit_sla_warnings(services) -> int:
    now = utcnow()
    warning_window = timedelta(seconds=services.settings.agent_sla_warning_seconds)
    cutoff = now + warning_window
    warned = 0
    with services.sessions.begin() as db:
        rows = list(db.execute(
            select(AgentRun, Approval)
            .join(Approval, Approval.run_id == AgentRun.id)
            .where(
                AgentRun.status == "pending_approval",
                Approval.decision.is_(None),
                Approval.expires_at > now,
                Approval.expires_at <= cutoff,
            )
        ))
        if not rows:
            return 0
        run_ids = [run.id for run, _ in rows]
        existing_warnings = {
            (n.run_id, (n.payload or {}).get("approval_id"))
            for n in db.scalars(select(NotificationOutbox).where(
                NotificationOutbox.run_id.in_(run_ids),
                NotificationOutbox.event_type == "approval_sla_warning",
            ))
        }
        for run, approval in rows:
            if (run.id, approval.id) in existing_warnings:
                continue
            remaining_sec = int(max(0.0, (utc_time(approval.expires_at) - now).total_seconds()))
            enqueue_notification(
                db,
                run,
                "approval_sla_warning",
                {
                    "approval_id": approval.id,
                    "step_order": approval.step_order,
                    "required_role": approval.required_role,
                    "remaining_seconds": remaining_sec,
                },
                recipient_role=approval.required_role,
                settings=services.settings,
            )
            audit(
                db,
                run,
                "approval_sla_warning",
                details={"approval_id": approval.id, "remaining_seconds": remaining_sec},
            )
            warned += 1
    return warned


def run_housekeeping(services, *, retention_days: int | None = None) -> dict[str, int]:
    expired = expire_all_stale_approvals(services)
    sla_warnings = emit_sla_warnings(services)
    dispatched = dispatch_notifications(services)
    revoked_jit = revoke_expired_jit_access(services)
    pruned_checkpoints = prune_old_checkpoints(services, retention_days=retention_days)
    cleaned_windows = cleanup_rate_limit_windows(services)
    summary = {
        "expired_approvals": expired,
        "sla_warnings": sla_warnings,
        "notifications_sent": dispatched["sent"],
        "notifications_failed": dispatched["failed"],
        "revoked_jit_grants": revoked_jit,
        "pruned_checkpoints": pruned_checkpoints,
        "cleaned_rate_limit_windows": cleaned_windows,
    }
    if any(summary.values()):
        logger.info("agent_housekeeping %s", " ".join(f"{k}={v}" for k, v in summary.items()))
    return summary
