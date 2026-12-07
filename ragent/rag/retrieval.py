import re
from concurrent.futures import ThreadPoolExecutor
from math import isfinite

from langchain_core.runnables import RunnableLambda
from sqlalchemy import select
from sqlalchemy.orm import Session

from ragent.contracts import ChatResult, Citation, SearchHit
from ragent.indexes import Chunk
from ragent.models import Document, DocumentVersion, Member, Tenant
from ragent.observability import operation
from ragent.security import permitted_versions, readable_documents


class RetrievalUnavailable(RuntimeError):
    pass


class ProviderForbidden(PermissionError):
    pass


def rrf(*rankings: list[Chunk], k: int = 60) -> list[Chunk]:
    scores: dict[str, float] = {}
    by_id: dict[str, Chunk] = {}
    for ranking in rankings:
        seen = set()
        for rank, chunk in enumerate(ranking, 1):
            if chunk.id in seen:
                continue
            seen.add(chunk.id)
            by_id[chunk.id] = chunk
            scores[chunk.id] = scores.get(chunk.id, 0) + 1 / (k + rank)
    return [by_id[chunk_id] for chunk_id in sorted(scores, key=lambda key: (-scores[key], key))]


class RAG:
    def __init__(self, indexes, embedder, gateway, settings, reranker=None):
        self.indexes = indexes
        self.embedder = embedder
        self.gateway = gateway
        self.settings = settings
        self.reranker = reranker
        self.threads = ThreadPoolExecutor(max_workers=8, thread_name_prefix="retrieval")
        self.chat_pipeline = (
            RunnableLambda(self.retrieve_for_chat, name="authorized_retrieval")
            | RunnableLambda(self.answer_from_context, name="grounded_answer")
        )

    def retrieve_for_chat(self, request):
        db, member, question = request
        return db, member, question, self.retrieve(db, member, question)

    def answer_from_context(self, context):
        return self.answer(*context)

    def chat(self, db: Session, member: Member, question: str):
        return self.chat_pipeline.invoke((db, member, question), config={"callbacks": []})

    def retrieve(self, db: Session, member: Member, query: str, limit=20, mode=None) -> list[Chunk]:
        mode = mode or ("hybrid_rerank" if self.settings.enable_reranker else "hybrid")
        with operation("retrieval"):
            version_ids = list(db.scalars(
                select(Document.active_version_id).where(
                    *readable_documents(member), Document.active_version_id.is_not(None)
                ).limit(self.settings.max_acl_versions + 1)
            ))
            if not version_ids:
                return []
            if len(version_ids) > self.settings.max_acl_versions:
                raise RetrievalUnavailable("Tenant retrieval scope exceeds the configured limit")
            permitted = set(version_ids)
            try:
                if mode == "bm25":
                    ranked = self.indexes.keyword(member.tenant_id, version_ids, query, limit)
                elif mode == "vector":
                    ranked = self.vector(member.tenant_id, version_ids, query, limit)
                else:
                    keyword = self.threads.submit(
                        self.indexes.keyword, member.tenant_id, version_ids, query, limit
                    )
                    vector = self.vector(member.tenant_id, version_ids, query, limit)
                    ranked = rrf(vector, keyword.result())
            except Exception as error:
                raise RetrievalUnavailable("Could not query the configured indexes") from error
            ranked = [
                chunk for chunk in ranked
                if chunk.tenant_id == member.tenant_id and chunk.version_id in permitted
            ]
            allowed_now = permitted_versions(db, member, [c.version_id for c in ranked], active_only=True)
            ranked = [chunk for chunk in ranked if chunk.version_id in allowed_now]
            if self.reranker and ranked and mode == "hybrid_rerank":
                with operation("reranking"):
                    ranked = self.reranker.rank(query, ranked[:20])
            return ranked[:limit]

    def vector(self, tenant_id: str, version_ids: list[str], query: str, limit: int):
        with operation("embedding"):
            vector = self.embedder.query(query)
        if not all(isfinite(value) for value in vector):
            raise ValueError("Invalid embedding")
        return self.indexes.vector(tenant_id, version_ids, vector, limit)

    def hits(self, db: Session, member: Member, chunks: list[Chunk]) -> list[SearchHit]:
        allowed = permitted_versions(db, member, [c.version_id for c in chunks], active_only=True)
        documents = metadata(db, allowed)
        return [
            SearchHit(
                document_id=documents[chunk.version_id][0], version_id=chunk.version_id,
                chunk_id=chunk.id, title=documents[chunk.version_id][1], page=chunk.page, text=chunk.text,
            )
            for chunk in chunks if chunk.version_id in documents
        ]

    def answer(self, db: Session, member: Member, question: str, chunks: list[Chunk]):
        unsupported = ChatResult(
            status="insufficient_evidence",
            answer="Không tìm thấy đủ bằng chứng trong các tài liệu bạn được phép truy cập.",
        )
        allowed = permitted_versions(db, member, [chunk.version_id for chunk in chunks], active_only=True)
        context = []
        budget = 12_000
        for chunk in chunks:
            size = len(chunk.text.encode()) + 64
            if chunk.version_id in allowed and size <= budget:
                context.append(chunk)
                budget -= size
            if len(context) == 8:
                break
        if not context:
            return unsupported, []
        if self.settings.uses_external_llm:
            tenant = db.get(Tenant, member.tenant_id, populate_existing=True)
            if not tenant.allow_external_llm:
                raise ProviderForbidden("Tenant policy forbids external model calls")
        with operation("generation"):
            output = self.gateway.ground(question, context)
        if output.status != "answered" or not output.claims:
            return unsupported, []
        # Every chunk shown to the model is a dependency of the response.
        versions = sorted({chunk.version_id for chunk in context})
        if set(versions) != permitted_versions(db, member, versions, active_only=True):
            return unsupported, []
        sources = {chunk.id: chunk for chunk in context}
        documents = metadata(db, versions)
        statements = []
        citations = []
        for claim in output.claims:
            chunk = sources.get(claim.source_id)
            quote = re.sub(r"\s+", " ", claim.quote).strip()
            chunk_text = re.sub(r"\s+", " ", chunk.text).strip() if chunk else ""
            if not chunk or len(quote) < 5 or quote not in chunk_text:
                return unsupported, []
            doc_id, title = documents[chunk.version_id]
            url = f"/v1/documents/{doc_id}/versions/{chunk.version_id}/content"
            citations.append(Citation(
                document_id=doc_id, version_id=chunk.version_id, chunk_id=chunk.id,
                title=title, page=chunk.page, quote=quote, url=url,
            ))
            statements.append(claim.statement)
        return ChatResult(status="answered", answer="\n".join(statements), citations=citations), versions


def metadata(db: Session, version_ids) -> dict[str, tuple[str, str]]:
    if not version_ids:
        return {}
    rows = db.execute(
        select(DocumentVersion.id, Document.id, Document.title)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentVersion.id.in_(version_ids))
    )
    return {version: (doc, title) for version, doc, title in rows}
