import logging
import random
from datetime import timedelta

from opentelemetry import context, propagate
from sqlalchemy import select

from ragent.agent.jobs import mark_workflow_failed, workflow
from ragent.ingestion.documents import InvalidDocument
from ragent.ingestion.jobs import delete_document, ingest, mark_ingest_failed
from ragent.models import Job, utc_time, utcnow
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


def process_one(services) -> bool:
    kinds = []
    if services.settings.rag_enabled:
        kinds.extend(("ingest", "delete", "evaluate"))
    if services.settings.agent_enabled:
        kinds.extend(("purchase", "workflow"))
    with services.sessions.begin() as db:
        job = db.scalar(
            select(Job).where(Job.kind.in_(kinds), Job.status == "queued", Job.available_at <= utcnow())
            .order_by(Job.available_at, Job.id).limit(1).with_for_update(skip_locked=True)
        )
        if job is None:
            return False
        queue_wait_ms = max(0.0, (utcnow() - utc_time(job.available_at)).total_seconds() * 1000)
        job.attempts += 1
        token = context.attach(propagate.extract(job.trace_context))
        try:
            with db.begin_nested(), operation(f"job_{job.kind}") as span:
                if job.kind == "ingest":
                    span.set_attribute("job.target_id", job.target_id)
                    span.set_attribute("job.attempt", job.attempts)
                    span.set_attribute("job.queue_wait_ms", queue_wait_ms)
                HANDLERS[job.kind](db, services, job)
            job.status = "succeeded"
        except Exception as error:
            job.error = str(error) if isinstance(error, InvalidDocument) else type(error).__name__
            terminal = isinstance(error, InvalidDocument) or job.attempts >= MAX_ATTEMPTS
            if terminal:
                job.status = "failed"
                JOB_FAILURES.labels(job.kind).inc()
                mark_terminal(db, job)
            else:
                job.available_at = utcnow() + timedelta(seconds=2 ** job.attempts + random.random())
            logger.warning("job_kind=%s attempt=%s terminal=%s", job.kind, job.attempts, terminal)
        finally:
            context.detach(token)
        return True
