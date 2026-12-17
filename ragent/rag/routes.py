import json
from collections import Counter
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ragent.contracts import (
    ChatRequest,
    ChatResponse,
    ChatResult,
    ConversationUpdateRequest,
    EvaluationRequest,
    FeedbackRequest,
    FeedbackResponse,
    JobAccepted,
    SearchHit,
    SearchRequest,
)
from ragent.gateway import GatewayUnavailable
from ragent.jobs import enqueue
from ragent.models import Conversation, EvaluationRun, Member, Message, MessageFeedback, new_id, utc_time, utcnow
from ragent.observability import CHAT_FEEDBACK, logger, operation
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
            msg_id = new_id()
            result = ChatResponse(
                **answer.model_dump(), conversation_id=stream.id, message_id=msg_id, model=services.gateway.model,
            )
            db.add(Message(
                id=msg_id, conversation_id=stream.id, question=payload.question,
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
            with operation("chat"):
                try:
                    doc_ids = [str(item) for item in payload.document_ids] if payload.document_ids is not None else None
                    chitchat = services.rag.route_chitchat(
                        payload.question, document_ids=doc_ids, filters=payload.filters,
                    )
                    answer = None
                    versions: list[str] = []
                    context = []
                    output = None

                    if chitchat is not None:
                        answer, versions = chitchat, []
                    else:
                        yield sse("status", {"stage": "retrieving"})
                        # Short DB session for ACL check, retrieval & context prep — released before LLM streaming.
                        with services.sessions() as session:
                            actor = session.get(Member, member_id)
                            if not actor or not actor.active:
                                yield sse("error", {"detail": "Active membership required"})
                                return
                            conv = session.get(Conversation, existing_id) if existing_id else None
                            recent_history = load_recent_history(session, actor, conv)
                            effective_q = services.rag.contextualize_question(
                                session, actor, payload.question, recent_history,
                            )
                            chunks = services.rag.retrieve(
                                session, actor, effective_q, document_ids=doc_ids, filters=payload.filters,
                            )
                            verified = {chunk.version_id for chunk in chunks}
                            context = services.rag._prepare_answer_context(
                                session, actor, chunks, preverified_versions=verified,
                            )

                        yield sse("status", {"stage": "generating", "candidates": len(chunks)})
                        if not context:
                            answer = ChatResult(
                                status="insufficient_evidence",
                                answer="Không tìm thấy đủ bằng chứng trong các tài liệu bạn được phép truy cập.",
                            )
                        else:
                            # No DB connection held while waiting/streaming from the LLM gateway.
                            with operation("generation"):
                                if hasattr(services.rag.gateway, "ground_stream"):
                                    for event_type, event_payload in services.rag.gateway.ground_stream(
                                        effective_q, context,
                                    ):
                                        if event_type == "delta":
                                            yield sse("delta", {"text": event_payload})
                                        elif event_type == "reset":
                                            yield sse("delta", {"text": "", "reset": True})
                                        elif event_type == "stage":
                                            yield sse("status", {"stage": event_payload})
                                        elif event_type == "grounding":
                                            output = event_payload
                                else:
                                    output = services.rag.gateway.ground(effective_q, context)

                    # Short DB session for post-stream ACL re-check, citation verification & persistence.
                    with services.sessions() as session:
                        actor = session.get(Member, member_id)
                        if not actor or not actor.active:
                            yield sse("error", {"detail": "Active membership required"})
                            return
                        if answer is None:
                            if output is None:
                                services.rag._record_outcome("insufficient_evidence", "empty_stream")
                                answer, versions = ChatResult(
                                    status="insufficient_evidence",
                                    answer="Không tìm thấy đủ bằng chứng trong các tài liệu bạn được phép truy cập.",
                                ), []
                            else:
                                answer, versions = services.rag._finalize_grounding(session, actor, context, output)
                        conv = session.get(Conversation, existing_id) if existing_id else None
                        if conv is None:
                            conv = Conversation(tenant_id=actor.tenant_id, member_id=actor.id)
                            session.add(conv)
                            session.flush()
                        msg_id = new_id()
                        result = ChatResponse(
                            **answer.model_dump(), conversation_id=conv.id, message_id=msg_id,
                            model=services.gateway.model,
                        )
                        session.add(Message(
                            id=msg_id, conversation_id=conv.id, question=payload.question,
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
    def list_conversations(db: DB, member: Actor, limit: int = 50, q: str | None = None):
        page_limit = min(100, max(1, limit))
        convs = list(db.scalars(
            select(Conversation).where(
                Conversation.tenant_id == member.tenant_id,
                Conversation.member_id == member.id,
            )
        ))
        if not convs:
            return []
        conv_map = {c.id: c for c in convs}
        conv_ids = list(conv_map.keys())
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
        needle = q.strip().casefold() if q and q.strip() else None
        summaries = []
        for conv_id, visible in by_conv.items():
            conv = conv_map[conv_id]
            first = visible[0]
            last = visible[-1]
            if conv.title and conv.title.strip():
                title = conv.title.strip()
            else:
                title = " ".join(first.question.split())
                if len(title) > 120:
                    title = title[:117] + "..."
            if needle:
                in_title = needle in title.casefold()
                in_messages = any(
                    needle in (m.question or "").casefold()
                    or needle in str((m.response or {}).get("answer", "")).casefold()
                    for m in visible
                )
                if not in_title and not in_messages:
                    continue
            summaries.append({
                "id": conv_id,
                "title": title,
                "pinned": bool(conv.pinned),
                "message_count": len(visible),
                "updated_at": utc_time(last.created_at).isoformat(),
            })
        summaries.sort(
            key=lambda item: (1 if item["pinned"] else 0, item["updated_at"], item["id"]),
            reverse=True,
        )
        return summaries[:page_limit]

    @router.patch("/v1/conversations/{conversation_id}")
    def update_conversation(
        conversation_id: UUID,
        payload: ConversationUpdateRequest,
        db: DB,
        member: Actor,
    ):
        stream = conversation(db, member, conversation_id)
        if "title" in payload.model_fields_set:
            stream.title = payload.title
        if payload.pinned is not None:
            stream.pinned = payload.pinned
            stream.pinned_at = utcnow() if payload.pinned else None
        db.commit()
        first_msg = db.scalar(
            select(Message)
            .where(Message.conversation_id == stream.id)
            .order_by(Message.created_at.asc(), Message.id.asc())
            .limit(1)
        )
        fallback_title = " ".join((first_msg.question if first_msg else "Hội thoại").split())
        if len(fallback_title) > 120:
            fallback_title = fallback_title[:117] + "..."
        return {
            "id": stream.id,
            "title": stream.title or fallback_title,
            "pinned": bool(stream.pinned),
        }

    def serialize_feedback(fb: MessageFeedback) -> dict:
        return {
            "message_id": fb.message_id,
            "rating": fb.rating,
            "reason": fb.reason,
            "comment": fb.comment,
            "updated_at": utc_time(fb.updated_at).isoformat(),
        }

    def owned_message(db: Session, member: Member, message_id: UUID) -> Message:
        row = db.scalar(
            select(Message)
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.id == str(message_id),
                Conversation.tenant_id == member.tenant_id,
                Conversation.member_id == member.id,
            )
        )
        if not row:
            raise HTTPException(404, "Message not found")
        return row

    @router.get("/v1/conversations/{conversation_id}")
    def history(conversation_id: UUID, db: DB, member: Actor):
        stream = conversation(db, member, conversation_id)
        messages = list(db.scalars(select(Message).where(Message.conversation_id == stream.id).order_by(
            Message.created_at.desc(), Message.id.desc()
        ).limit(50)))
        version_ids = list({version for message in messages for version in message.source_versions})
        allowed = permitted_versions(db, member, version_ids)
        visible = [message for message in reversed(messages) if set(message.source_versions).issubset(allowed)]
        msg_ids = [message.id for message in visible]
        feedback_by_msg: dict[str, MessageFeedback] = {}
        if msg_ids:
            for fb in db.scalars(select(MessageFeedback).where(MessageFeedback.message_id.in_(msg_ids))):
                feedback_by_msg[fb.message_id] = fb
        result_turns = []
        for message in visible:
            resp = dict(message.response or {})
            resp.setdefault("message_id", message.id)
            fb = feedback_by_msg.get(message.id)
            result_turns.append({
                "message_id": message.id,
                "question": message.question,
                "response": resp,
                "feedback": serialize_feedback(fb) if fb else None,
            })
        return result_turns

    @router.delete("/v1/conversations/{conversation_id}")
    def delete_conversation(conversation_id: UUID, db: DB, member: Actor):
        stream = conversation(db, member, conversation_id)
        msg_ids = list(db.scalars(select(Message.id).where(Message.conversation_id == stream.id)))
        if msg_ids:
            db.execute(delete(MessageFeedback).where(MessageFeedback.message_id.in_(msg_ids)))
        db.execute(delete(Message).where(Message.conversation_id == stream.id))
        db.delete(stream)
        db.commit()
        return {"id": stream.id, "status": "deleted"}

    @router.put("/v1/messages/{message_id}/feedback", response_model=FeedbackResponse)
    def upsert_feedback(message_id: UUID, payload: FeedbackRequest, db: DB, member: Actor):
        msg = owned_message(db, member, message_id)
        now = utcnow()
        reason = payload.reason if payload.rating == "down" else None
        comment = payload.comment.strip() if payload.comment and payload.comment.strip() else None
        existing = db.scalar(select(MessageFeedback).where(MessageFeedback.message_id == msg.id))
        if existing is None:
            existing = MessageFeedback(
                tenant_id=member.tenant_id,
                message_id=msg.id,
                member_id=member.id,
                rating=payload.rating,
                reason=reason,
                comment=comment,
                created_at=now,
                updated_at=now,
            )
            db.add(existing)
        else:
            existing.rating = payload.rating
            existing.reason = reason
            existing.comment = comment
            existing.updated_at = now
        db.commit()
        CHAT_FEEDBACK.labels(payload.rating, reason or "none").inc()
        logger.info(
            "chat_feedback tenant=%s message=%s rating=%s reason=%s",
            member.tenant_id, msg.id, payload.rating, reason or "none",
        )
        return FeedbackResponse(**serialize_feedback(existing))

    @router.delete("/v1/messages/{message_id}/feedback")
    def delete_feedback(message_id: UUID, db: DB, member: Actor):
        msg = owned_message(db, member, message_id)
        db.execute(delete(MessageFeedback).where(MessageFeedback.message_id == msg.id))
        db.commit()
        return {"message_id": msg.id, "status": "deleted"}

    @router.get("/v1/evaluations/feedback")
    def list_feedback(
        db: DB,
        member: Actor,
        rating: Literal["up", "down"] | None = None,
        limit: int = 50,
    ):
        if member.role not in {"operator", "admin"}:
            raise HTTPException(403, "Operator or admin role required")
        page_limit = min(200, max(1, limit))
        rows = db.execute(
            select(MessageFeedback, Message, Member)
            .join(Message, Message.id == MessageFeedback.message_id)
            .join(Member, Member.id == MessageFeedback.member_id)
            .where(MessageFeedback.tenant_id == member.tenant_id)
            .order_by(MessageFeedback.updated_at.desc(), MessageFeedback.id.desc())
        ).all()

        all_versions = list({ver for _, msg, _ in rows for ver in (msg.source_versions or [])})
        allowed = permitted_versions(db, member, all_versions)

        up_count = 0
        down_count = 0
        reasons: Counter[str] = Counter()
        items: list[dict] = []
        for fb, msg, author in rows:
            if fb.rating == "up":
                up_count += 1
            else:
                down_count += 1
                if fb.reason:
                    reasons[fb.reason] += 1
            if rating and fb.rating != rating:
                continue
            if len(items) >= page_limit:
                continue
            readable = set(msg.source_versions or []).issubset(allowed)
            resp = msg.response or {}
            citations = resp.get("citations") or []
            items.append({
                "message_id": fb.message_id,
                "rating": fb.rating,
                "reason": fb.reason,
                "comment": fb.comment,
                "status": resp.get("status", "unknown"),
                "question": msg.question if readable else "[Nội dung ngoài phạm vi quyền đọc]",
                "answer": resp.get("answer", "") if readable else "",
                "citations_count": len(citations),
                "cited_titles": list(dict.fromkeys(c.get("title", "") for c in citations if c.get("title"))) if readable else [],
                "member_name": author.display_name or author.subject,
                "readable": readable,
                "created_at": utc_time(fb.created_at).isoformat(),
                "updated_at": utc_time(fb.updated_at).isoformat(),
            })

        total = up_count + down_count
        return {
            "summary": {
                "total": total,
                "up": up_count,
                "down": down_count,
                "satisfaction_rate": round(up_count / total, 4) if total else None,
                "by_reason": dict(reasons),
            },
            "items": items,
        }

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
