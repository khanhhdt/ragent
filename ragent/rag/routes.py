import json
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ragent.contracts import ChatRequest, ChatResponse, EvaluationRequest, JobAccepted, SearchHit, SearchRequest
from ragent.gateway import GatewayUnavailable
from ragent.jobs import enqueue
from ragent.models import Conversation, EvaluationRun, Member, Message, utc_time
from ragent.observability import operation
from ragent.rag.retrieval import ProviderForbidden, RetrievalUnavailable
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
        doc_ids = [str(item) for item in payload.document_ids] if payload.document_ids is not None else None
        chunks = services.rag.retrieve(
            db, member, payload.query, payload.limit, document_ids=doc_ids, filters=payload.filters,
        )
        return services.rag.hits(db, member, chunks)

    def load_recent_history(db: Session, member: Member, stream: Conversation | None) -> list[tuple[str, str]]:
        if stream is None:
            return []
        recent = list(db.scalars(
            select(Message)
            .where(Message.conversation_id == stream.id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(3)
        ))
        if not recent:
            return []
        version_ids = list({version for msg in recent for version in msg.source_versions})
        allowed = permitted_versions(db, member, version_ids)
        return [
            (msg.question, (msg.response or {}).get("answer", ""))
            for msg in reversed(recent)
            if set(msg.source_versions).issubset(allowed)
            and (msg.response or {}).get("status") != "chitchat"
        ]

    @router.post("/v1/chat", response_model=ChatResponse)
    def chat(payload: ChatRequest, db: DB, member: Actor):
        throttle(member, "query", settings.chat_limit_per_minute)
        with operation("chat"):
            stream = conversation(db, member, payload.conversation_id) if payload.conversation_id else None
            recent_history = load_recent_history(db, member, stream)
            doc_ids = [str(item) for item in payload.document_ids] if payload.document_ids is not None else None
            answer, versions = services.rag.chat(
                db, member, payload.question, history=recent_history, document_ids=doc_ids, filters=payload.filters,
            )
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

    @router.post("/v1/chat/stream")
    def chat_stream(payload: ChatRequest, db: DB, member: Actor):
        throttle(member, "query", settings.chat_limit_per_minute)
        existing_stream = conversation(db, member, payload.conversation_id) if payload.conversation_id else None
        existing_id = existing_stream.id if existing_stream is not None else None
        member_id = member.id

        def sse(event_name: str, data: dict) -> str:
            return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        def generate():
            with operation("chat"), services.sessions() as session:
                actor = session.get(Member, member_id)
                if not actor or not actor.active:
                    yield sse("error", {"detail": "Active membership required"})
                    return
                conv = session.get(Conversation, existing_id) if existing_id else None
                try:
                    doc_ids = [str(item) for item in payload.document_ids] if payload.document_ids is not None else None
                    chitchat = services.rag.route_chitchat(
                        payload.question, document_ids=doc_ids, filters=payload.filters,
                    )
                    if chitchat is not None:
                        answer, versions = chitchat, []
                    else:
                        yield sse("status", {"stage": "retrieving"})
                        recent_history = load_recent_history(session, actor, conv)
                        effective_q = services.rag.contextualize_question(session, actor, payload.question, recent_history)
                        chunks = services.rag.retrieve(
                            session, actor, effective_q, document_ids=doc_ids, filters=payload.filters,
                        )
                        yield sse("status", {"stage": "generating", "candidates": len(chunks)})
                        verified = {chunk.version_id for chunk in chunks}
                        answer = None
                        versions = []
                        for event_type, event_payload in services.rag.answer_stream(
                            session, actor, effective_q, chunks, preverified_versions=verified,
                        ):
                            if event_type == "delta":
                                yield sse("delta", {"text": event_payload})
                            elif event_type == "reset":
                                yield sse("delta", {"text": "", "reset": True})
                            elif event_type == "stage":
                                yield sse("status", {"stage": event_payload})
                            elif event_type == "result":
                                answer, versions = event_payload
                        if answer is None:
                            raise GatewayUnavailable("No answer produced")
                    if conv is None:
                        conv = Conversation(tenant_id=actor.tenant_id, member_id=actor.id)
                        session.add(conv)
                        session.flush()
                    result = ChatResponse(
                        **answer.model_dump(), conversation_id=conv.id, model=services.gateway.model,
                    )
                    session.add(Message(
                        conversation_id=conv.id, question=payload.question,
                        response=result.model_dump(), source_versions=versions,
                    ))
                    session.commit()
                    yield sse("result", result.model_dump())
                    yield sse("done", {})
                except ProviderForbidden:
                    yield sse("error", {"detail": "Tenant policy forbids this model provider"})
                except (GatewayUnavailable, RetrievalUnavailable):
                    yield sse("error", {"detail": "A required service is temporarily unavailable"})

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    @router.get("/v1/conversations")
    def list_conversations(db: DB, member: Actor, limit: int = 50):
        page_limit = min(100, max(1, limit))
        conv_ids = list(db.scalars(
            select(Conversation.id).where(
                Conversation.tenant_id == member.tenant_id,
                Conversation.member_id == member.id,
            )
        ))
        if not conv_ids:
            return []
        messages = list(db.scalars(
            select(Message)
            .where(Message.conversation_id.in_(conv_ids))
            .order_by(Message.created_at.asc(), Message.id.asc())
        ))
        if not messages:
            return []
        version_ids = list({version for msg in messages for version in msg.source_versions})
        allowed = permitted_versions(db, member, version_ids)
        by_conv: dict[str, list[Message]] = {}
        for msg in messages:
            if set(msg.source_versions).issubset(allowed):
                by_conv.setdefault(msg.conversation_id, []).append(msg)
        summaries = []
        for conv_id, visible in by_conv.items():
            first = visible[0]
            last = visible[-1]
            title = " ".join(first.question.split())
            if len(title) > 120:
                title = title[:117] + "..."
            summaries.append({
                "id": conv_id,
                "title": title,
                "message_count": len(visible),
                "updated_at": utc_time(last.created_at).isoformat(),
            })
        summaries.sort(key=lambda item: (item["updated_at"], item["id"]), reverse=True)
        return summaries[:page_limit]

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

    @router.delete("/v1/conversations/{conversation_id}")
    def delete_conversation(conversation_id: UUID, db: DB, member: Actor):
        stream = conversation(db, member, conversation_id)
        db.execute(delete(Message).where(Message.conversation_id == stream.id))
        db.delete(stream)
        db.commit()
        return {"id": stream.id, "status": "deleted"}

    @router.get("/v1/evaluations/datasets")
    def list_evaluation_datasets(member: Actor):
        from evaluation.run import list_datasets

        if member.role != "operator":
            raise HTTPException(403, "Operator role required")
        return list_datasets(settings.eval_dataset_dir)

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
