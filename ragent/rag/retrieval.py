import re
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from math import isfinite
from threading import Lock
from unicodedata import normalize

from langchain_core.runnables import RunnableLambda
from opentelemetry.trace import get_current_span
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from ragent.contracts import ChatResult, Citation, MetadataFilter, SearchHit, normalize_category, normalize_tags
from ragent.indexes import Chunk
from ragent.models import Document, DocumentGrant, DocumentTag, DocumentVersion, Member, SourceDocument, Tenant
from ragent.observability import CHAT_OUTCOMES, logger, operation
from ragent.rag.router import SemanticChitchatRouter
from ragent.security import permitted_versions, readable_documents


QUOTE_TRANSLATION = str.maketrans({
    "\u201c": '"', "\u201d": '"', "\u201e": '"',
    "\u2018": "'", "\u2019": "'",
    "\u2013": "-", "\u2014": "-", "\u2212": "-",
})


def _normalize_for_quote(text: str) -> str:
    return re.sub(r"\s+", " ", normalize("NFKC", text).translate(QUOTE_TRANSLATION)).strip()


def _quote_matches_chunk(quote: str, chunk_text: str) -> bool:
    norm_quote = _normalize_for_quote(quote)
    norm_chunk = _normalize_for_quote(chunk_text)
    if len(norm_quote) < 5 or not norm_chunk:
        return False
    if norm_quote in norm_chunk:
        return True
    # Allow outer wrapping quotation marks accidentally added by the LLM.
    stripped = norm_quote
    if len(stripped) >= 7 and stripped[0] == stripped[-1] and stripped[0] in {'"', "'"}:
        stripped = stripped[1:-1].strip()
        if len(stripped) >= 5 and stripped in norm_chunk:
            return True
    # Allow ellipsis ("...") joining contiguous verbatim spans from the SAME chunk in order.
    if "..." in stripped or "\u2026" in stripped:
        segments = [seg.strip() for seg in re.split(r"\s*(?:\.\.\.|\u2026)\s*", stripped) if seg.strip()]
        if 2 <= len(segments) <= 4 and all(len(seg) >= 3 for seg in segments) and sum(len(s) for s in segments) >= 12:
            cursor = 0
            for seg in segments:
                pos = norm_chunk.find(seg, cursor)
                if pos == -1:
                    return False
                cursor = pos + len(seg)
            return True
    return False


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
        self._embed_cache: OrderedDict[str, list[float]] = OrderedDict()
        self._embed_cache_lock = Lock()
        self.chitchat_router = (
            SemanticChitchatRouter(
                self._embed_query,
                getattr(embedder, "passages", None),
                threshold=getattr(settings, "chitchat_router_threshold", 0.78),
            )
            if getattr(settings, "enable_chitchat_router", True)
            else None
        )
        self.threads = ThreadPoolExecutor(max_workers=8, thread_name_prefix="retrieval")
        self.chat_pipeline = (
            RunnableLambda(self.retrieve_for_chat, name="authorized_retrieval")
            | RunnableLambda(self.answer_from_context, name="grounded_answer")
        )

    def retrieve_for_chat(self, request):
        if len(request) == 4:
            db, member, question, document_ids = request
            filters = None
        else:
            db, member, question, document_ids, filters = request
        chunks = self.retrieve(db, member, question, document_ids=document_ids, filters=filters)
        verified = {chunk.version_id for chunk in chunks}
        return db, member, question, chunks, verified

    def answer_from_context(self, context):
        db, member, question, chunks, verified = context
        return self.answer(db, member, question, chunks, preverified_versions=verified)

    def contextualize_question(self, db: Session, member: Member, question: str, history: list[tuple[str, str]] | None) -> str:
        if not history or not hasattr(self.gateway, "contextualize"):
            return question
        if self.settings.uses_external_llm:
            tenant = db.get(Tenant, member.tenant_id, populate_existing=True)
            if not tenant.allow_external_llm:
                raise ProviderForbidden("Tenant policy forbids external model calls")
        with operation("contextualize") as span:
            rewritten = self.gateway.contextualize(question, history)
            span.set_attribute("rag.query_rewritten", rewritten != question)
            return rewritten or question

    def route_chitchat(
        self,
        question: str,
        *,
        document_ids: list[str] | None = None,
        filters: MetadataFilter | None = None,
    ) -> ChatResult | None:
        if self.chitchat_router is None or not getattr(self.settings, "enable_chitchat_router", True):
            return None
        if document_ids is not None or (filters is not None and filters.has_conditions()):
            return None
        with operation("chitchat_route") as span:
            try:
                match = self.chitchat_router.classify(question)
            except Exception:
                return None
            if match is None:
                span.set_attribute("rag.chitchat_matched", False)
                return None
            span.set_attribute("rag.chitchat_matched", True)
            span.set_attribute("rag.chitchat_intent", match.intent)
            span.set_attribute("rag.chitchat_score", round(match.score, 4))
        self._record_outcome("chitchat", match.intent)
        return ChatResult(status="chitchat", answer=match.reply, citations=[])

    def chat(
        self,
        db: Session,
        member: Member,
        question: str,
        *,
        history: list[tuple[str, str]] | None = None,
        document_ids: list[str] | None = None,
        filters: MetadataFilter | None = None,
    ):
        if chitchat := self.route_chitchat(question, document_ids=document_ids, filters=filters):
            return chitchat, []
        effective_question = self.contextualize_question(db, member, question, history)
        return self.chat_pipeline.invoke(
            (db, member, effective_question, document_ids, filters), config={"callbacks": []},
        )

    @staticmethod
    def _apply_metadata_filters(
        member: Member,
        stmt,
        document_ids: list[str] | None,
        filters: MetadataFilter | None,
    ):
        filter_doc_ids = (
            [str(item) for item in filters.document_ids]
            if filters is not None and filters.document_ids is not None
            else None
        )
        if document_ids is not None and filter_doc_ids is not None:
            effective_doc_ids: list[str] | None = sorted(set(document_ids) & set(filter_doc_ids))
        elif document_ids is not None:
            effective_doc_ids = document_ids
        else:
            effective_doc_ids = filter_doc_ids

        has_explicit_filter = effective_doc_ids is not None or (filters is not None and filters.has_conditions())
        if effective_doc_ids is not None:
            if not effective_doc_ids:
                return stmt, True, has_explicit_filter
            stmt = stmt.where(Document.id.in_(effective_doc_ids))

        if filters is None:
            return stmt, False, has_explicit_filter

        if filters.categories is not None:
            categories = sorted({c for item in filters.categories if (c := normalize_category(item))})
            if not categories:
                return stmt, True, has_explicit_filter
            stmt = stmt.where(Document.category.in_(categories))

        if filters.effective_from is not None:
            stmt = stmt.where(Document.effective_date >= filters.effective_from)
        if filters.effective_to is not None:
            stmt = stmt.where(Document.effective_date <= filters.effective_to)

        if filters.media_types is not None:
            if not filters.media_types:
                return stmt, True, has_explicit_filter
            stmt = stmt.join(
                DocumentVersion, DocumentVersion.id == Document.active_version_id,
            ).where(DocumentVersion.media_type.in_(filters.media_types))

        if filters.source_ids is not None:
            if not filters.source_ids:
                return stmt, True, has_explicit_filter
            stmt = stmt.where(exists().where(
                SourceDocument.document_id == Document.id,
                SourceDocument.tenant_id == member.tenant_id,
                SourceDocument.source_id.in_(filters.source_ids),
            ))

        if filters.departments is not None:
            if not filters.departments:
                return stmt, True, has_explicit_filter
            stmt = stmt.where(exists().where(
                DocumentGrant.document_id == Document.id,
                DocumentGrant.kind == "department",
                DocumentGrant.grantee.in_(filters.departments),
            ))

        if filters.tags is not None:
            tags = normalize_tags(filters.tags)
            if not tags:
                return stmt, True, has_explicit_filter
            if filters.tags_match == "all":
                for tag in tags:
                    stmt = stmt.where(exists().where(
                        DocumentTag.document_id == Document.id,
                        DocumentTag.tag == tag,
                    ))
            else:
                stmt = stmt.where(exists().where(
                    DocumentTag.document_id == Document.id,
                    DocumentTag.tag.in_(tags),
                ))

        return stmt, False, has_explicit_filter

    def retrieve(
        self,
        db: Session,
        member: Member,
        query: str,
        limit=20,
        mode=None,
        document_ids: list[str] | None = None,
        filters: MetadataFilter | None = None,
    ) -> list[Chunk]:
        mode = mode or ("hybrid_rerank" if self.settings.enable_reranker else "hybrid")
        with operation("retrieval") as span:
            stmt = select(Document.active_version_id).where(
                *readable_documents(member), Document.active_version_id.is_not(None)
            )
            stmt, is_empty, has_explicit_filter = self._apply_metadata_filters(
                member, stmt, document_ids, filters,
            )
            span.set_attribute("rag.metadata_filter_active", has_explicit_filter)
            if is_empty:
                return []
            version_ids = list(db.scalars(stmt.limit(self.settings.max_acl_versions + 1)))
            if not version_ids:
                return []
            version_filter: list[str] | None = version_ids
            permitted: set[str] | None = set(version_ids)
            if len(version_ids) > self.settings.max_acl_versions:
                if member.role == "admin" and not has_explicit_filter:
                    # Admin without explicit filters can read all active non-deleted tenant documents;
                    # rely on tenant pre-filter + DB post-check.
                    version_filter = None
                    permitted = None
                else:
                    raise RetrievalUnavailable("Tenant retrieval scope exceeds the configured limit")
            candidate_limit = max(limit, self.settings.retrieval_candidate_limit)
            rerank_pool = max(limit, self.settings.rerank_top_n) if (self.reranker and mode == "hybrid_rerank") else limit
            try:
                if mode == "bm25":
                    ranked = self.indexes.keyword(member.tenant_id, version_filter, query, limit)
                elif mode == "vector":
                    ranked = self.vector(member.tenant_id, version_filter, query, limit)
                elif hasattr(self.indexes, "hybrid"):
                    query_vector = self._embed_query(query)
                    ranked = self.indexes.hybrid(
                        member.tenant_id, version_filter, query_vector, query, candidate_limit, max(limit, rerank_pool),
                    )
                else:
                    keyword = self.threads.submit(
                        self.indexes.keyword, member.tenant_id, version_filter, query, candidate_limit
                    )
                    vector = self.vector(member.tenant_id, version_filter, query, candidate_limit)
                    ranked = rrf(vector, keyword.result())
            except Exception as error:
                raise RetrievalUnavailable("Could not query the configured indexes") from error
            ranked = [
                chunk for chunk in ranked
                if chunk.tenant_id == member.tenant_id and (permitted is None or chunk.version_id in permitted)
            ]
            allowed_now = permitted_versions(db, member, [c.version_id for c in ranked], active_only=True)
            ranked = [chunk for chunk in ranked if chunk.version_id in allowed_now]
            if self.reranker and ranked and mode == "hybrid_rerank":
                with operation("reranking") as rerank_span:
                    try:
                        if hasattr(self.reranker, "rank_with_scores"):
                            scored = self.reranker.rank_with_scores(query, ranked[:rerank_pool])
                            if scored:
                                rerank_span.set_attribute("rag.top_rerank_score", round(scored[0][1], 4))
                            min_score = self.settings.rerank_min_score
                            if min_score is not None:
                                scored = [(chunk, score) for chunk, score in scored if score >= min_score]
                            ranked = []
                            for chunk, score in scored:
                                copy = replace(chunk)
                                copy.score = score
                                ranked.append(copy)
                        else:
                            ranked = self.reranker.rank(query, ranked[:rerank_pool])
                    except Exception as error:
                        rerank_span.set_attribute("rag.rerank_fallback", True)
                        logger.warning("reranker_fallback_hybrid error=%s", type(error).__name__)
            return ranked[:limit]

    def _embed_query(self, query: str) -> list[float]:
        cache_limit = getattr(self.settings, "query_embed_cache_size", 0)
        cache_key = " ".join(normalize("NFC", query).split())
        with operation("embedding") as span:
            if cache_limit > 0:
                with self._embed_cache_lock:
                    cached = self._embed_cache.get(cache_key)
                    if cached is not None:
                        self._embed_cache.move_to_end(cache_key)
                        span.set_attribute("rag.embed_cache_hit", True)
                        return list(cached)
            span.set_attribute("rag.embed_cache_hit", False)
            vector = self.embedder.query(query)
        if not all(isfinite(value) for value in vector):
            raise ValueError("Invalid embedding")
        if cache_limit > 0:
            with self._embed_cache_lock:
                self._embed_cache[cache_key] = list(vector)
                self._embed_cache.move_to_end(cache_key)
                while len(self._embed_cache) > cache_limit:
                    self._embed_cache.popitem(last=False)
        return vector

    def vector(self, tenant_id: str, version_ids: list[str] | None, query: str, limit: int):
        return self.indexes.vector(tenant_id, version_ids, self._embed_query(query), limit)

    def hits(self, db: Session, member: Member, chunks: list[Chunk]) -> list[SearchHit]:
        allowed = permitted_versions(db, member, [c.version_id for c in chunks], active_only=True)
        documents = metadata(db, allowed)
        return [
            SearchHit(
                document_id=documents[chunk.version_id][0], version_id=chunk.version_id,
                chunk_id=chunk.id, title=documents[chunk.version_id][1], page=chunk.page,
                page_end=chunk.page_end, headings=list(chunk.headings),
                score=getattr(chunk, "score", None), text=chunk.text,
            )
            for chunk in chunks if chunk.version_id in documents
        ]

    def _expand_and_order_context(self, member: Member, allowed: set[str], primary: list[Chunk], budget: int) -> list[Chunk]:
        context = list(primary)
        window = getattr(self.settings, "context_neighbor_window", 0)
        if window > 0 and len(context) < 8 and hasattr(self.indexes, "fetch_neighbors"):
            seen_ids = {chunk.id for chunk in context}
            seen_pos = {(chunk.version_id, chunk.chunk_index) for chunk in context}
            targets: list[tuple[str, int]] = []
            for chunk in context[:3]:
                for delta in range(-window, window + 1):
                    if delta == 0:
                        continue
                    neighbor_index = chunk.chunk_index + delta
                    if neighbor_index >= 0 and (chunk.version_id, neighbor_index) not in seen_pos:
                        targets.append((chunk.version_id, neighbor_index))
                        seen_pos.add((chunk.version_id, neighbor_index))
            if targets:
                try:
                    neighbors = self.indexes.fetch_neighbors(member.tenant_id, targets)
                except Exception:
                    neighbors = []
                for neighbor in neighbors:
                    if len(context) >= 8:
                        break
                    if neighbor.id in seen_ids or neighbor.tenant_id != member.tenant_id or neighbor.version_id not in allowed:
                        continue
                    size = len(neighbor.text.encode()) + 64
                    if size <= budget:
                        context.append(neighbor)
                        seen_ids.add(neighbor.id)
                        budget -= size
        # Keep document rank order by first appearance, and sort chunks within each document by reading order.
        version_order: dict[str, int] = {}
        for chunk in context:
            version_order.setdefault(chunk.version_id, len(version_order))
        context.sort(key=lambda chunk: (version_order[chunk.version_id], chunk.chunk_index))
        return context

    def _select_primary_context(self, chunks: list[Chunk], allowed: set[str], budget: int) -> tuple[list[Chunk], int]:
        context: list[Chunk] = []
        deferred: list[Chunk] = []
        seen_texts: set[str] = set()
        per_version: dict[str, int] = {}
        max_per_doc = getattr(self.settings, "max_chunks_per_document", 4)
        for chunk in chunks:
            if chunk.version_id not in allowed:
                continue
            normalized_text = re.sub(r"\s+", " ", chunk.text).strip().casefold()
            if not normalized_text or normalized_text in seen_texts:
                continue
            seen_texts.add(normalized_text)
            if per_version.get(chunk.version_id, 0) >= max_per_doc:
                deferred.append(chunk)
                continue
            size = len(chunk.text.encode()) + 64
            if size <= budget:
                context.append(chunk)
                per_version[chunk.version_id] = per_version.get(chunk.version_id, 0) + 1
                budget -= size
            if len(context) == 8:
                break
        # If slots remain (e.g. single-document corpus), backfill from deferred chunks.
        for chunk in deferred:
            if len(context) == 8:
                break
            size = len(chunk.text.encode()) + 64
            if size <= budget:
                context.append(chunk)
                budget -= size
        return context, budget

    @staticmethod
    def _record_outcome(status: str, reason: str):
        CHAT_OUTCOMES.labels(status, reason).inc()
        span = get_current_span()
        span.set_attribute("rag.outcome_status", status)
        span.set_attribute("rag.outcome_reason", reason)

    def _prepare_answer_context(
        self,
        db: Session,
        member: Member,
        chunks: list[Chunk],
        *,
        preverified_versions: set[str] | None = None,
    ) -> list[Chunk]:
        allowed = (
            preverified_versions
            if preverified_versions is not None
            else permitted_versions(db, member, [chunk.version_id for chunk in chunks], active_only=True)
        )
        context, budget = self._select_primary_context(chunks, allowed, 12_000)
        if not context:
            self._record_outcome("insufficient_evidence", "no_context")
            return []
        context = self._expand_and_order_context(member, allowed, context, budget)
        if self.settings.uses_external_llm:
            tenant = db.get(Tenant, member.tenant_id, populate_existing=True)
            if not tenant.allow_external_llm:
                raise ProviderForbidden("Tenant policy forbids external model calls")
        return context

    def _finalize_grounding(
        self,
        db: Session,
        member: Member,
        context: list[Chunk],
        output,
    ) -> tuple[ChatResult, list[str]]:
        unsupported = ChatResult(
            status="insufficient_evidence",
            answer="Không tìm thấy đủ bằng chứng trong các tài liệu bạn được phép truy cập.",
        )
        has_claims = bool(getattr(output, "claims", None))
        answer_text = (getattr(output, "answer", "") or "").strip()
        raw_citations = list(getattr(output, "citations", None) or [])
        has_answer_citations = bool(answer_text and raw_citations)
        if output.status != "answered" or not (has_claims or has_answer_citations):
            reason = "json_parse_error" if getattr(output, "_parse_error", False) else "llm_abstained"
            self._record_outcome("insufficient_evidence", reason)
            return unsupported, []
        # Every chunk shown to the model is a dependency of the response.
        versions = sorted({chunk.version_id for chunk in context})
        if set(versions) != permitted_versions(db, member, versions, active_only=True):
            self._record_outcome("insufficient_evidence", "acl_revoked")
            return unsupported, []
        sources = {chunk.id: chunk for chunk in context}
        documents = metadata(db, versions)
        citations: list[Citation] = []
        seen_citations: set[tuple[str, str]] = set()

        def verify_citation(source_id: str, raw_quote: str) -> bool:
            chunk = sources.get(source_id)
            quote = re.sub(r"\s+", " ", raw_quote).strip()
            if not chunk or not _quote_matches_chunk(quote, chunk.text):
                return False
            key = (chunk.id, quote)
            if key not in seen_citations:
                seen_citations.add(key)
                doc_id, title = documents[chunk.version_id]
                url = f"/v1/documents/{doc_id}/versions/{chunk.version_id}/content"
                citations.append(Citation(
                    document_id=doc_id, version_id=chunk.version_id, chunk_id=chunk.id,
                    title=title, page=chunk.page, page_end=chunk.page_end,
                    headings=list(chunk.headings), quote=quote, url=url,
                ))
            return True

        if has_claims:
            statements = []
            for claim in output.claims:
                if verify_citation(claim.source_id, claim.quote):
                    statements.append(claim.statement)
            if not statements:
                self._record_outcome("insufficient_evidence", "citation_mismatch")
                return unsupported, []
            final_answer = "\n".join(statements)
        else:
            for item in raw_citations:
                verify_citation(item.source_id, item.quote)
            if not citations:
                self._record_outcome("insufficient_evidence", "citation_mismatch")
                return unsupported, []
            final_answer = answer_text

        self._record_outcome("answered", "ok")
        return ChatResult(status="answered", answer=final_answer, citations=citations), versions

    def answer(
        self,
        db: Session,
        member: Member,
        question: str,
        chunks: list[Chunk],
        *,
        preverified_versions: set[str] | None = None,
    ):
        unsupported = ChatResult(
            status="insufficient_evidence",
            answer="Không tìm thấy đủ bằng chứng trong các tài liệu bạn được phép truy cập.",
        )
        context = self._prepare_answer_context(
            db, member, chunks, preverified_versions=preverified_versions,
        )
        if not context:
            return unsupported, []
        with operation("generation"):
            output = self.gateway.ground(question, context)
        return self._finalize_grounding(db, member, context, output)

    def answer_stream(
        self,
        db: Session,
        member: Member,
        question: str,
        chunks: list[Chunk],
        *,
        preverified_versions: set[str] | None = None,
    ):
        unsupported = ChatResult(
            status="insufficient_evidence",
            answer="Không tìm thấy đủ bằng chứng trong các tài liệu bạn được phép truy cập.",
        )
        context = self._prepare_answer_context(
            db, member, chunks, preverified_versions=preverified_versions,
        )
        if not context:
            yield "result", (unsupported, [])
            return
        output = None
        with operation("generation"):
            if hasattr(self.gateway, "ground_stream"):
                for event_type, payload in self.gateway.ground_stream(question, context):
                    if event_type in {"delta", "reset", "stage"}:
                        yield event_type, payload
                    elif event_type == "grounding":
                        output = payload
            else:
                output = self.gateway.ground(question, context)
        if output is None:
            self._record_outcome("insufficient_evidence", "empty_stream")
            yield "result", (unsupported, [])
            return
        yield "result", self._finalize_grounding(db, member, context, output)


def metadata(db: Session, version_ids) -> dict[str, tuple[str, str]]:
    if not version_ids:
        return {}
    rows = db.execute(
        select(DocumentVersion.id, Document.id, Document.title)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentVersion.id.in_(version_ids))
    )
    return {version: (doc, title) for version, doc, title in rows}
