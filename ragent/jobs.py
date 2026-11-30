import logging
import random
from datetime import timedelta

from opentelemetry import context, propagate
from sqlalchemy import select

from ragent.agent import advance_workflow, audit
from ragent.documents import InvalidDocument, extract_chunks
from ragent.models import AgentRun, Approval, Document, DocumentVersion, EvaluationRun, Job, ToolExecution, utcnow
from ragent.observability import JOB_FAILURES, operation
from ragent.workflows import REGISTRY

logger = logging.getLogger("ragent")
MAX_ATTEMPTS = 4


def enqueue(db, tenant_id: str, kind: str, target_id: str):
    carrier = {}
    propagate.inject(carrier)
    db.add(Job(tenant_id=tenant_id, kind=kind, target_id=target_id, trace_context=carrier))


def ingest(db, services, job: Job):
    version = db.get(DocumentVersion, job.target_id)
    if not version:
        return
    scope = select(Document).where(Document.id == version.document_id, Document.tenant_id == job.tenant_id)
    doc = db.scalar(scope)
    if not doc or doc.deleted or version.status == "ready":
        return
    with operation("parse_document"):
        content = services.storage.read(version.object_key)
        chunks = extract_chunks(content, version.filename, job.tenant_id, version.id, services.settings)
    # Parsing and OCR can take time. Lock only before publishing to the external indexes.
    doc = db.scalar(scope.with_for_update().execution_options(populate_existing=True))
    if not doc or doc.deleted:
        return
    if version.id != doc.latest_version_id:
        version.status = "superseded"
        return
    for offset in range(0, len(chunks), 64):
        batch = chunks[offset:offset + 64]
        with operation("embed_document"):
            vectors = services.embedder.passages([chunk.text for chunk in batch])
        with operation("index_document"):
            services.indexes.write(batch, vectors)
    version.status = "ready"
    doc.active_version_id = version.id


def delete_document(db, services, job: Job):
    doc = db.scalar(select(Document).where(
        Document.id == job.target_id, Document.tenant_id == job.tenant_id,
    ).with_for_update())
    if not doc or not doc.deleted:
        return
    versions = list(db.scalars(select(DocumentVersion).where(DocumentVersion.document_id == doc.id)))
    for offset in range(0, len(versions), 500):
        batch = versions[offset:offset + 500]
        services.indexes.delete(doc.tenant_id, [version.id for version in batch])
        for version in batch:
            services.storage.delete(version.object_key)
            version.status = "deleted"


def workflow(db, services, job: Job):
    run = db.scalar(select(AgentRun).where(
        AgentRun.id == job.target_id, AgentRun.tenant_id == job.tenant_id,
    ).with_for_update())
    if run and run.status in {"queued", "pending_approval", "approved", "rejected_pending"}:
        advance_workflow(db, run, services)


def evaluate(db, services, job: Job):
    from evaluation.run import evaluate_run

    item = db.get(EvaluationRun, job.target_id)
    if item and item.tenant_id == job.tenant_id:
        evaluate_run(db, services, item)


HANDLERS = {"ingest": ingest, "delete": delete_document, "purchase": workflow, "workflow": workflow, "evaluate": evaluate}


def mark_terminal(db, job: Job):
    if job.kind == "ingest":
        version = db.get(DocumentVersion, job.target_id)
        if version and version.status not in {"ready", "deleted", "superseded"}:
            version.status = "failed"
    elif job.kind in {"purchase", "workflow"}:
        run = db.get(AgentRun, job.target_id)
        if run:
            run.status = "needs_reconciliation" if run.status == "approved" else "failed"
            run.result = {"code": "workflow_retries_exhausted"}
            if run.status == "needs_reconciliation":
                definition = REGISTRY.get((run.workflow_id, run.workflow_version))
                if definition and not db.get(ToolExecution, (run.id, definition.tool.key)):
                    approval = db.scalar(select(Approval).where(
                        Approval.run_id == run.id, Approval.action_key == definition.tool.key,
                    ))
                    if approval:
                        db.add(ToolExecution(
                            run_id=run.id, action_key=definition.tool.key,
                            tool_version=definition.tool.version, execution_key=run.id,
                            payload_hash=approval.proposal_hash, status=run.status,
                        ))
            audit(db, run, run.status)
    elif job.kind == "evaluate":
        item = db.get(EvaluationRun, job.target_id)
        if item:
            item.status = "failed"
            item.result = {"code": job.error}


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
        job.attempts += 1
        token = context.attach(propagate.extract(job.trace_context))
        try:
            with db.begin_nested(), operation(f"job_{job.kind}"):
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
