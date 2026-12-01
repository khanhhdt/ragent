from uuid import UUID

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ragent.contracts import ChatRequest, ChatResponse, EvaluationRequest, JobAccepted, SearchHit, SearchRequest
from ragent.jobs import enqueue
from ragent.models import Conversation, EvaluationRun, Member, Message
from ragent.observability import operation
from ragent.security import permitted_versions


def create_router(settings, services, DB, Actor, throttle) -> APIRouter:
    router = APIRouter()

    def conversation(db: Session, member: Member, conversation_id: UUID):
        result = db.scalar(select(Conversation).where(
            Conversation.id == str(conversation_id), Conversation.tenant_id == member.tenant_id,
            Conversation.member_id == member.id,
        ))
        if not result:
            raise HTTPException(404, "Conversation not found")
        return result

    @router.post("/v1/search", response_model=list[SearchHit])
    def search(payload: SearchRequest, db: DB, member: Actor):
        throttle(member, "query", settings.chat_limit_per_minute)
        chunks = services.rag.retrieve(db, member, payload.query, payload.limit)
        return services.rag.hits(db, member, chunks)

    @router.post("/v1/chat", response_model=ChatResponse)
    def chat(payload: ChatRequest, db: DB, member: Actor):
        throttle(member, "query", settings.chat_limit_per_minute)
        with operation("chat"):
            stream = conversation(db, member, payload.conversation_id) if payload.conversation_id else None
            answer, versions = services.rag.chat(db, member, payload.question)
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

    @router.get("/v1/conversations/{conversation_id}")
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

    @router.post("/v1/evaluations", status_code=202, response_model=JobAccepted)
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

    @router.get("/v1/evaluations/{evaluation_id}")
    def get_evaluation(evaluation_id: UUID, db: DB, member: Actor):
        if member.role != "operator":
            raise HTTPException(403, "Operator role required")
        item = db.get(EvaluationRun, str(evaluation_id))
        if not item or item.tenant_id != member.tenant_id or item.operator_id != member.id:
            raise HTTPException(404, "Evaluation not found")
        return {"id": item.id, "dataset": item.dataset, "status": item.status, "result": item.result}

    return router
