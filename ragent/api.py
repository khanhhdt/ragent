from collections import defaultdict
from collections.abc import Iterator
from threading import Lock
from time import monotonic
from typing import Annotated
from urllib.parse import quote
from uuid import UUID

import httpx
from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from ragent.agent import audit
from ragent.config import Settings
from ragent.contracts import (
    ACLRequest, AgentRequest, ApprovalRequest, ChatRequest, ChatResponse, DocumentAccepted,
    EvaluationRequest, JobAccepted, SearchHit, SearchRequest,
)
from ragent.documents import InvalidDocument, upload_metadata
from ragent.gateway import GatewayUnavailable
from ragent.jobs import enqueue
from ragent.models import (
    AgentRun, Approval, Conversation, Document, DocumentGrant, DocumentVersion, EvaluationRun,
    Job, Member, Message, new_id, utcnow,
)
from ragent.observability import HTTP_REQUESTS, operation, setup_tracing
from ragent.retrieval import ProviderForbidden, RetrievalUnavailable
from ragent.security import authenticate, permitted_versions, readable_documents
from ragent.services import Services, configure


def create_app(settings: Settings | None = None, services: Services | None = None) -> FastAPI:
    settings = settings or Settings()
    services = services or configure(settings)
    setup_tracing(settings.otel_endpoint, "ragent-api")
    app = FastAPI(title="Ragent Enterprise AI", version="0.1.0")
    bearer = HTTPBearer(auto_error=False)
    counts = defaultdict(int)
    rate_lock = Lock()
    window = int(monotonic() // 60)

    def db_session() -> Iterator[Session]:
        with services.sessions() as db:
            yield db

    DB = Annotated[Session, Depends(db_session)]

    def identity(db: DB, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if not credentials:
            raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
        return authenticate(db, credentials.credentials, settings)

    Actor = Annotated[Member, Depends(identity)]

    def throttle(member: Member, operation_name: str, limit: int):
        nonlocal window
        with rate_lock:
            current = int(monotonic() // 60)
            if current != window:
                counts.clear()
                window = current
            key = (member.id, operation_name)
            if counts[key] >= limit:
                raise HTTPException(429, "Rate limit exceeded", headers={"Retry-After": "60"})
            counts[key] += 1

    @app.exception_handler(ProviderForbidden)
    def forbidden_provider(_request, _error):
        return JSONResponse({"detail": "Tenant policy forbids this model provider"}, status_code=403)

    @app.exception_handler(GatewayUnavailable)
    @app.exception_handler(RetrievalUnavailable)
    @app.exception_handler(BotoCoreError)
    @app.exception_handler(ClientError)
    @app.exception_handler(httpx.TransportError)
    def temporarily_unavailable(_request, _error):
        return JSONResponse({"detail": "A required service is temporarily unavailable"}, status_code=503)

    @app.middleware("http")
    async def trace_request(request: Request, call_next):
        with operation("api_request") as span:
            response = await call_next(request)
            route = request.scope.get("route")
            if route:
                span.set_attribute("http.route", route.path)
            span.set_attribute("http.response.status_code", response.status_code)
            response.headers["X-Content-Type-Options"] = "nosniff"
            if request.url.path.startswith("/v1/"):
                HTTP_REQUESTS.labels(f"{response.status_code // 100}xx").inc()
                response.headers["Cache-Control"] = "no-store"
            return response

    @app.get("/health/live", include_in_schema=False)
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    def ready(db: DB):
        db.execute(text("SELECT 1"))
        return {"status": "ready"}

    @app.get("/metrics", include_in_schema=False)
    def metrics(db: DB):
        backlog = db.execute(select(Job.kind, Job.status, func.count()).group_by(Job.kind, Job.status))
        job_metrics = ["# TYPE ragent_jobs gauge"]
        job_metrics.extend(
            f'ragent_jobs{{kind="{kind}",status="{status}"}} {count}'
            for kind, status, count in backlog if kind in {"ingest", "delete", "purchase", "evaluate"}
            and status in {"queued", "failed", "succeeded"}
        )
        payload = generate_latest() + ("\n".join(job_metrics) + "\n").encode()
        return Response(payload, headers={"Content-Type": CONTENT_TYPE_LATEST})

    @app.get("/v1/me")
    def me(member: Actor):
        return {
            "id": member.id, "tenant_id": member.tenant_id, "role": member.role,
            "department": member.department, "model": services.gateway.model,
        }

    @app.get("/v1/members")
    def members(db: DB, member: Actor):
        if member.role != "admin":
            raise HTTPException(403, "Tenant admin required")
        return [
            {"id": item.id, "subject": item.subject, "department": item.department, "role": item.role}
            for item in db.scalars(select(Member).where(
                Member.tenant_id == member.tenant_id, Member.active.is_(True)
            ).order_by(Member.department, Member.subject))
        ]

    def visible_document(db: Session, member: Member, doc_id: UUID):
        doc = db.scalar(select(Document).where(Document.id == str(doc_id), *readable_documents(member)))
        if not doc:
            raise HTTPException(404, "Document not found")
        return doc

    def mutable_document(db: Session, member: Member, doc_id: UUID, *, include_deleted=False):
        statement = select(Document).where(Document.id == str(doc_id), Document.tenant_id == member.tenant_id)
        if not include_deleted:
            statement = statement.where(Document.deleted.is_(False))
        if member.role != "admin":
            statement = statement.where(Document.owner_id == member.id)
        doc = db.scalar(statement.with_for_update())
        if not doc:
            raise HTTPException(404, "Document not found")
        return doc

    def save_upload(db: Session, member: Member, upload: UploadFile, doc: Document | None):
        throttle(member, "upload", settings.upload_limit_per_minute)
        content = upload.file.read(settings.max_upload_bytes + 1)
        if len(content) > settings.max_upload_bytes:
            raise HTTPException(413, "Upload exceeds the configured size limit")
        try:
            filename, media_type, checksum = upload_metadata(
                upload.filename or "", content, settings.max_upload_bytes,
            )
        except InvalidDocument as error:
            raise HTTPException(422, str(error)) from None

        if doc is None:
            doc = Document(tenant_id=member.tenant_id, owner_id=member.id, title=filename)
            db.add(doc)
            db.flush()
        version = db.scalar(select(DocumentVersion).where(
            DocumentVersion.document_id == doc.id, DocumentVersion.content_hash == checksum,
        ))
        if version:
            if version.status == "ready":
                doc.latest_version_id = doc.active_version_id = version.id
            elif version.status != "queued" or doc.latest_version_id != version.id:
                version.status = "queued"
                doc.latest_version_id = version.id
                enqueue(db, member.tenant_id, "ingest", version.id)
        else:
            version_id = new_id()
            object_key = f"{member.tenant_id}/{doc.id}/{version_id}"
            services.storage.put(object_key, content, media_type)
            version = DocumentVersion(
                id=version_id, document_id=doc.id, filename=filename, content_hash=checksum,
                media_type=media_type, object_key=object_key, status="queued",
            )
            db.add(version)
            doc.latest_version_id = version.id
            enqueue(db, member.tenant_id, "ingest", version.id)
        db.commit()
        return DocumentAccepted(id=doc.id, version_id=version.id, status=version.status)

    @app.post("/v1/documents", status_code=202, response_model=DocumentAccepted)
    def upload_document(db: DB, member: Actor, file: Annotated[UploadFile, File()]):
        return save_upload(db, member, file, None)

    @app.post("/v1/documents/{doc_id}/versions", status_code=202, response_model=DocumentAccepted)
    def upload_version(doc_id: UUID, db: DB, member: Actor, file: Annotated[UploadFile, File()]):
        return save_upload(db, member, file, mutable_document(db, member, doc_id))

    def document_status(db: Session, doc: Document, member: Member):
        latest = db.get(DocumentVersion, doc.latest_version_id) if doc.latest_version_id else None
        can_manage = member.role == "admin" or member.id == doc.owner_id
        result = {
            "id": doc.id, "title": doc.title, "active_version_id": doc.active_version_id,
            "latest_version_id": doc.latest_version_id, "status": latest.status if latest else "queued",
            "can_manage": can_manage,
        }
        if can_manage:
            if latest and latest.status == "failed":
                result["error"] = db.scalar(select(Job.error).where(
                    Job.tenant_id == member.tenant_id, Job.kind == "ingest", Job.target_id == latest.id,
                    Job.status == "failed",
                ).order_by(Job.available_at.desc()).limit(1))
            grants = list(db.scalars(select(DocumentGrant).where(DocumentGrant.document_id == doc.id)))
            result["acl"] = {
                "members": [grant.grantee for grant in grants if grant.kind == "member"],
                "departments": [grant.grantee for grant in grants if grant.kind == "department"],
            }
        return result

    @app.get("/v1/documents")
    def list_documents(db: DB, member: Actor, offset: int = 0):
        documents = db.scalars(select(Document).where(*readable_documents(member)).order_by(
            Document.title, Document.id
        ).offset(max(0, offset)).limit(100))
        return [document_status(db, doc, member) for doc in documents]

    @app.get("/v1/documents/{doc_id}/status")
    def status_document(doc_id: UUID, db: DB, member: Actor):
        return document_status(db, visible_document(db, member, doc_id), member)

    @app.patch("/v1/documents/{doc_id}/acl")
    def update_acl(doc_id: UUID, payload: ACLRequest, db: DB, member: Actor):
        doc = mutable_document(db, member, doc_id)
        member_ids = {str(value) for value in payload.members}
        valid_members = set(db.scalars(select(Member.id).where(
            Member.tenant_id == member.tenant_id, Member.id.in_(member_ids), Member.active.is_(True),
        )))
        departments = set(payload.departments)
        valid_departments = set(db.scalars(select(Member.department).where(
            Member.tenant_id == member.tenant_id, Member.department.in_(departments),
        )))
        if member_ids != valid_members or departments != valid_departments:
            raise HTTPException(422, "ACL grants must belong to the same tenant")
        target = {(kind, value) for kind, values in (
            ("member", member_ids), ("department", departments),
        ) for value in values}
        current = {
            (grant.kind, grant.grantee): grant for grant in db.scalars(
                select(DocumentGrant).where(DocumentGrant.document_id == doc.id)
            )
        }
        for pair in current.keys() - target:
            db.delete(current[pair])
        for kind, grantee in target - current.keys():
            db.add(DocumentGrant(document_id=doc.id, kind=kind, grantee=grantee))
        db.commit()
        return document_status(db, doc, member)

    @app.get("/v1/documents/{doc_id}/versions/{version_id}/content")
    def source(doc_id: UUID, version_id: UUID, db: DB, member: Actor):
        doc = visible_document(db, member, doc_id)
        version = db.get(DocumentVersion, str(version_id))
        if not version or version.document_id != doc.id or version.status != "ready":
            raise HTTPException(404, "Version not found")
        content = services.storage.read(version.object_key)
        if not permitted_versions(db, member, [version.id]):
            raise HTTPException(404, "Version not found")
        filename = quote(version.filename, safe="")
        return Response(content, media_type=version.media_type, headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
        })

    @app.delete("/v1/documents/{doc_id}", status_code=202, response_model=JobAccepted)
    def delete_document(doc_id: UUID, db: DB, member: Actor):
        doc = mutable_document(db, member, doc_id, include_deleted=True)
        if not doc.deleted:
            doc.deleted = True
            doc.active_version_id = None
            enqueue(db, member.tenant_id, "delete", doc.id)
            db.commit()
        return JobAccepted(id=doc.id, status="deleted")

    @app.post("/v1/documents/{doc_id}/retry", status_code=202, response_model=JobAccepted)
    def retry_document(doc_id: UUID, db: DB, member: Actor):
        doc = mutable_document(db, member, doc_id, include_deleted=True)
        version = db.get(DocumentVersion, doc.latest_version_id) if doc.latest_version_id else None
        if doc.deleted:
            job = db.scalar(select(Job).where(
                Job.kind == "delete", Job.target_id == doc.id,
            ).order_by(Job.available_at.desc()).limit(1))
            if not job or job.status != "failed":
                raise HTTPException(409, "No failed deletion to retry")
            enqueue(db, member.tenant_id, "delete", doc.id)
        elif version and version.status == "failed":
            version.status = "queued"
            enqueue(db, member.tenant_id, "ingest", version.id)
        else:
            raise HTTPException(409, "No failed ingestion to retry")
        db.commit()
        return JobAccepted(id=doc.id, status="queued")

    def conversation(db: Session, member: Member, conversation_id: UUID):
        result = db.scalar(select(Conversation).where(
            Conversation.id == str(conversation_id), Conversation.tenant_id == member.tenant_id,
            Conversation.member_id == member.id,
        ))
        if not result:
            raise HTTPException(404, "Conversation not found")
        return result

    @app.post("/v1/search", response_model=list[SearchHit])
    def search(payload: SearchRequest, db: DB, member: Actor):
        throttle(member, "query", settings.chat_limit_per_minute)
        chunks = services.rag.retrieve(db, member, payload.query, payload.limit)
        return services.rag.hits(db, member, chunks)

    @app.post("/v1/chat", response_model=ChatResponse)
    def chat(payload: ChatRequest, db: DB, member: Actor):
        throttle(member, "query", settings.chat_limit_per_minute)
        with operation("chat"):
            stream = conversation(db, member, payload.conversation_id) if payload.conversation_id else None
            chunks = services.rag.retrieve(db, member, payload.question)
            answer, versions = services.rag.answer(db, member, payload.question, chunks)
            if stream is None:
                stream = Conversation(tenant_id=member.tenant_id, member_id=member.id)
                db.add(stream)
                db.flush()
            result = ChatResponse(
                **answer.model_dump(), conversation_id=stream.id, model=services.gateway.model,
            )
            db.add(Message(
                conversation_id=stream.id, question=payload.question,
                response=result.model_dump(), source_versions=versions,
            ))
            db.commit()
            return result

    @app.get("/v1/conversations/{conversation_id}")
    def history(conversation_id: UUID, db: DB, member: Actor):
        stream = conversation(db, member, conversation_id)
        messages = list(db.scalars(select(Message).where(Message.conversation_id == stream.id).order_by(
            Message.created_at.desc(), Message.id.desc()
        ).limit(50)))
        version_ids = list({version for message in messages for version in message.source_versions})
        allowed = permitted_versions(db, member, version_ids)
        return [
            {"question": message.question, "response": message.response}
            for message in reversed(messages) if set(message.source_versions).issubset(allowed)
        ]

    def run_view(db: Session, run: AgentRun):
        approval = db.scalar(select(Approval).where(Approval.run_id == run.id))
        return {
            "id": run.id, "status": run.status, "request": run.request,
            "proposal": run.proposal, "result": run.result,
            "approval": {"id": approval.id, "proposal_hash": approval.proposal_hash,
                         "decision": approval.decision} if approval else None,
        }

    @app.post("/v1/agent/runs", status_code=202, response_model=JobAccepted)
    def create_run(payload: AgentRequest, db: DB, member: Actor):
        throttle(member, "agent", 10)
        run = AgentRun(
            tenant_id=member.tenant_id, requester_id=member.id, department=member.department,
            request=payload.request,
        )
        db.add(run)
        db.flush()
        audit(db, run, "run_created", member.id)
        enqueue(db, member.tenant_id, "purchase", run.id)
        db.commit()
        return JobAccepted(id=run.id, status=run.status)

    @app.get("/v1/agent/runs/{run_id}")
    def get_run(run_id: UUID, db: DB, member: Actor):
        run = db.get(AgentRun, str(run_id))
        if not run or run.tenant_id != member.tenant_id or (
            run.requester_id != member.id and not (member.role == "manager" and member.department == run.department)
        ):
            raise HTTPException(404, "Run not found")
        return run_view(db, run)

    @app.get("/v1/approvals")
    def approvals(db: DB, member: Actor):
        if member.role != "manager":
            raise HTTPException(403, "Manager role required")
        runs = db.scalars(select(AgentRun).where(
            AgentRun.tenant_id == member.tenant_id, AgentRun.department == member.department,
            AgentRun.requester_id != member.id, AgentRun.status == "pending_approval",
        ).order_by(AgentRun.id).limit(50))
        return [run_view(db, run) for run in runs]

    @app.post("/v1/approvals/{approval_id}/decision", status_code=202, response_model=JobAccepted)
    def decide(approval_id: UUID, payload: ApprovalRequest, db: DB, member: Actor):
        if member.role != "manager":
            raise HTTPException(403, "Manager role required")
        run = db.scalar(select(AgentRun).join(Approval, Approval.run_id == AgentRun.id).where(
            Approval.id == str(approval_id), AgentRun.tenant_id == member.tenant_id,
            AgentRun.department == member.department, AgentRun.requester_id != member.id,
        ).with_for_update(of=AgentRun))
        if not run:
            raise HTTPException(404, "Approval not found")
        approval = db.get(Approval, str(approval_id))
        if approval.proposal_hash != payload.proposal_hash:
            raise HTTPException(409, "Proposal changed")
        if approval.decision:
            if approval.decision != payload.decision:
                raise HTTPException(409, "A decision already exists")
            return JobAccepted(id=run.id, status=run.status)
        if run.status != "pending_approval":
            raise HTTPException(409, "Run is not awaiting approval")
        approval.decision = payload.decision
        approval.decided_by = member.id
        approval.decided_at = utcnow()
        run.status = "approved" if payload.decision == "approve" else "rejected_pending"
        audit(db, run, f"decision_{payload.decision}", member.id)
        enqueue(db, member.tenant_id, "purchase", run.id)
        db.commit()
        return JobAccepted(id=run.id, status=run.status)

    @app.post("/v1/evaluations", status_code=202, response_model=JobAccepted)
    def create_evaluation(payload: EvaluationRequest, db: DB, member: Actor):
        from evaluation.run import dataset_path

        if member.role != "operator":
            raise HTTPException(403, "Operator role required")
        if not dataset_path(settings.eval_dataset_dir, payload.dataset).is_file():
            raise HTTPException(404, "Dataset not found")
        item = EvaluationRun(tenant_id=member.tenant_id, operator_id=member.id, dataset=payload.dataset)
        db.add(item)
        db.flush()
        enqueue(db, member.tenant_id, "evaluate", item.id)
        db.commit()
        return JobAccepted(id=item.id, status=item.status)

    @app.get("/v1/evaluations/{evaluation_id}")
    def get_evaluation(evaluation_id: UUID, db: DB, member: Actor):
        if member.role != "operator":
            raise HTTPException(403, "Operator role required")
        item = db.get(EvaluationRun, str(evaluation_id))
        if not item or item.tenant_id != member.tenant_id or item.operator_id != member.id:
            raise HTTPException(404, "Evaluation not found")
        return {"id": item.id, "dataset": item.dataset, "status": item.status, "result": item.result}

    return app
