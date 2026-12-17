import logging
import random
from contextlib import contextmanager
from datetime import timedelta
from threading import Event, Thread

from opentelemetry import context, propagate
from sqlalchemy import and_, or_, select, update

from ragent.agent.jobs import mark_workflow_failed, workflow, workflow_detached
from ragent.agent.sandbox import TerminalSandboxError
from ragent.agent.workflows import TerminalWorkflowError
from ragent.ingestion.documents import InvalidDocument
from ragent.ingestion.jobs import delete_document, ingest, ingest_detached, mark_ingest_failed
from ragent.models import AgentRun, DocumentVersion, Job, utc_time, utcnow
from ragent.observability import JOB_FAILURES, operation
from ragent.rag.jobs import evaluate, mark_evaluation_failed

logger = logging.getLogger("ragent")
MAX_ATTEMPTS = 4


def enqueue(db, tenant_id: str, kind: str, target_id: str):
    carrier = {}
    propagate.inject(carrier)
    db.add(Job(tenant_id=tenant_id, kind=kind, target_id=target_id, trace_context=carrier))


HANDLERS = {"ingest": ingest, "delete": delete_document, "purchase": workflow, "workflow": workflow, "evaluate": evaluate}


def mark_terminal(db, job: Job):
    if job.kind == "ingest":
        mark_ingest_failed(db, job)
    elif job.kind in {"purchase", "workflow"}:
        mark_workflow_failed(db, job)
    elif job.kind == "evaluate":
        mark_evaluation_failed(db, job)


def _claim_criteria(kinds: list[str], now):
    return (
        Job.kind.in_(kinds),
        or_(
            and_(Job.status == "queued", Job.available_at <= now),
            and_(Job.status == "running", Job.locked_until.is_not(None), Job.locked_until <= now),
        ),
    )


def _format_job_error(error: Exception) -> str:
    if isinstance(error, InvalidDocument):
        return str(error)[:500]
    detail = " ".join(str(error).split())
    text = f"{type(error).__name__}: {detail}" if detail else type(error).__name__
    return text[:500]


@contextmanager
def _lease_heartbeat(services, job_id: str, expected_attempts: int):
    stop = Event()
    lease_seconds = services.settings.job_lease_seconds
    interval = min(float(services.settings.job_heartbeat_seconds), max(0.05, lease_seconds / 3.0))

    def _beat():
        while not stop.wait(interval):
            try:
                with services.sessions.begin() as db:
                    result = db.execute(
                        update(Job)
                        .where(Job.id == job_id, Job.status == "running", Job.attempts == expected_attempts)
                        .values(locked_until=utcnow() + timedelta(seconds=lease_seconds))
                    )
                    if result.rowcount == 0:
                        logger.warning("job_heartbeat_lost job_id=%s attempt=%s", job_id, expected_attempts)
                        return
            except Exception as error:
                logger.warning("job_heartbeat_error job_id=%s error=%s", job_id, type(error).__name__)

    thread = Thread(target=_beat, name=f"lease-{job_id[:8]}", daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=2.0)


def _run_detached_ingest(services, job_id: str, tenant_id: str, target_id: str, attempts: int, trace_context: dict, queue_wait_ms: float):
    token = context.attach(propagate.extract(trace_context))
    try:
        with operation("job_ingest") as span, _lease_heartbeat(services, job_id, attempts):
            span.set_attribute("job.target_id", target_id)
            span.set_attribute("job.attempt", attempts)
            span.set_attribute("job.queue_wait_ms", queue_wait_ms)
            ingest_detached(services, job_id, tenant_id, target_id, attempts)
    except Exception as error:
        error_text = _format_job_error(error)
        terminal = isinstance(error, InvalidDocument) or attempts >= MAX_ATTEMPTS
        with services.sessions.begin() as db:
            job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
            if job and job.status == "running" and job.attempts == attempts:
                job.error = error_text
                job.locked_until = None
                job.updated_at = utcnow()
                if terminal:
                    job.status = "failed"
                    JOB_FAILURES.labels(job.kind).inc()
                    mark_ingest_failed(db, job)
                else:
                    job.status = "queued"
                    job.available_at = utcnow() + timedelta(seconds=2 ** attempts + random.random())
                    version = db.get(DocumentVersion, target_id)
                    if version and version.status == "processing":
                        version.status = "queued"
        logger.warning("job_kind=ingest attempt=%s terminal=%s error=%s", attempts, terminal, error_text)
    finally:
        context.detach(token)


def _run_detached_workflow(
    services,
    job_id: str,
    tenant_id: str,
    target_id: str,
    attempts: int,
    trace_context: dict,
    queue_wait_ms: float,
    job_kind: str,
):
    token = context.attach(propagate.extract(trace_context))
    try:
        with operation(f"job_{job_kind}") as span, _lease_heartbeat(services, job_id, attempts):
            span.set_attribute("job.target_id", target_id)
            span.set_attribute("job.attempt", attempts)
            span.set_attribute("job.queue_wait_ms", queue_wait_ms)
            workflow_detached(services, job_id, tenant_id, target_id, attempts)
    except Exception as error:
        error_text = _format_job_error(error)
        terminal = isinstance(error, (TerminalWorkflowError, TerminalSandboxError)) or attempts >= MAX_ATTEMPTS
        with services.sessions.begin() as db:
            job = db.scalar(select(Job).where(Job.id == job_id).with_for_update())
            if job and job.status == "running" and job.attempts == attempts:
                job.error = error_text
                job.locked_until = None
                job.updated_at = utcnow()
                if terminal:
                    job.status = "failed"
                    JOB_FAILURES.labels(job.kind).inc()
                    mark_workflow_failed(db, job, error=error, settings=services.settings)
                else:
                    job.status = "queued"
                    job.available_at = utcnow() + timedelta(seconds=2 ** attempts + random.random())
                    run = db.scalar(select(AgentRun).where(
                        AgentRun.id == target_id, AgentRun.tenant_id == tenant_id,
                    ).with_for_update())
                    if run and run.status == "running":
                        run.status = "queued"
                        run.updated_at = utcnow()
        logger.warning("job_kind=%s attempt=%s terminal=%s error=%s", job_kind, attempts, terminal, error_text)
    finally:
        context.detach(token)


def enabled_job_kinds(settings) -> list[str]:
    allowed = []
    if settings.rag_enabled:
        allowed.extend(("ingest", "delete", "evaluate"))
    if settings.agent_enabled:
        allowed.extend(("purchase", "workflow"))
    if settings.worker_kinds:
        selected = set(settings.worker_kinds)
        return [kind for kind in allowed if kind in selected]
    return allowed


def process_one(services, kinds: list[str] | None = None) -> bool:
    active_kinds = enabled_job_kinds(services.settings) if kinds is None else list(kinds)
    if not active_kinds:
        return False

    detached_ingest = None
    detached_workflow = None
    with services.sessions.begin() as db:
        now = utcnow()
        job = db.scalar(
            select(Job).where(*_claim_criteria(active_kinds, now))
            .order_by(Job.available_at, Job.id).limit(1).with_for_update(skip_locked=True)
        )
        if job is None:
            return False
        queue_wait_ms = max(0.0, (now - utc_time(job.available_at)).total_seconds() * 1000)
        job.attempts += 1
        job.updated_at = now

        if job.kind == "ingest":
            job.status = "running"
            job.locked_until = now + timedelta(seconds=services.settings.job_lease_seconds)
            version = db.get(DocumentVersion, job.target_id)
            if version and version.status == "queued":
                version.status = "processing"
            detached_ingest = (
                job.id, job.tenant_id, job.target_id, job.attempts,
                dict(job.trace_context or {}), queue_wait_ms,
            )
        elif job.kind in {"workflow", "purchase"}:
            job.status = "running"
            job.locked_until = now + timedelta(seconds=services.settings.job_lease_seconds)
            run = db.scalar(select(AgentRun).where(
                AgentRun.id == job.target_id, AgentRun.tenant_id == job.tenant_id,
            ).with_for_update())
            if run and run.status == "queued":
                run.status = "running"
                run.updated_at = now
            detached_workflow = (
                job.id, job.tenant_id, job.target_id, job.attempts,
                dict(job.trace_context or {}), queue_wait_ms, job.kind,
            )
        else:
            token = context.attach(propagate.extract(job.trace_context))
            try:
                with db.begin_nested(), operation(f"job_{job.kind}"):
                    HANDLERS[job.kind](db, services, job)
                job.status = "succeeded"
                job.locked_until = None
                job.updated_at = utcnow()
            except Exception as error:
                error_text = _format_job_error(error)
                job.error = error_text
                job.locked_until = None
                job.updated_at = utcnow()
                terminal = isinstance(error, InvalidDocument) or job.attempts >= MAX_ATTEMPTS
                if terminal:
                    job.status = "failed"
                    JOB_FAILURES.labels(job.kind).inc()
                    mark_terminal(db, job)
                else:
                    job.status = "queued"
                    job.available_at = utcnow() + timedelta(seconds=2 ** job.attempts + random.random())
                logger.warning("job_kind=%s attempt=%s terminal=%s error=%s", job.kind, job.attempts, terminal, error_text)
            finally:
                context.detach(token)

    if detached_ingest is not None:
        _run_detached_ingest(services, *detached_ingest)
    elif detached_workflow is not None:
        _run_detached_workflow(services, *detached_workflow)
    return True
