import argparse
import hashlib
import json
import math
import re
import unicodedata
from collections import defaultdict
from pathlib import Path
from statistics import mean

from pydantic import BaseModel, Field
from sqlalchemy import select

from ragent.bootstrap import demo_id
from ragent.config import Settings
from ragent.contracts import MetadataFilter, normalize_category, normalize_tags
from ragent.models import Document, DocumentGrant, DocumentTag, DocumentVersion, EvaluationRun, Member, SourceDocument
from ragent.observability import EVAL_CITATIONS, EVAL_RECALL, operation
from ragent.services import configure


class ChitchatCase(BaseModel):
    id: str
    language: str
    text: str
    expect_chitchat: bool
    expected_intent: str | None = None


class Case(BaseModel):
    id: str
    language: str
    split: str
    question: str
    expected: str = ""
    expected_aliases: list[str] = Field(default_factory=list)
    relevant_titles: list[str] = Field(default_factory=list)
    expected_evidence: list[str] = Field(default_factory=list)
    category: str = ""
    domain: str = ""
    history: list[tuple[str, str]] = Field(default_factory=list)
    filters: MetadataFilter | None = None


class Corpus(BaseModel):
    version: str
    description: str = ""
    cases: list[Case]
    chitchat_cases: list[ChitchatCase] = Field(default_factory=list)


DEFAULT_CHITCHAT_CASES: list[ChitchatCase] = [
    # Positive chitchat (should be routed to fast-path chitchat)
    ChitchatCase(id="cc-vi-1", language="vi", text="Xin chào!", expect_chitchat=True, expected_intent="greeting"),
    ChitchatCase(id="cc-vi-2", language="vi", text="Chào buổi sáng bạn nhé", expect_chitchat=True, expected_intent="greeting"),
    ChitchatCase(id="cc-vi-3", language="vi", text="Bạn là ai?", expect_chitchat=True, expected_intent="help"),
    ChitchatCase(id="cc-vi-4", language="vi", text="Bạn có thể giúp gì cho tôi?", expect_chitchat=True, expected_intent="help"),
    ChitchatCase(id="cc-vi-5", language="vi", text="Cảm ơn bạn rất nhiều nhé!", expect_chitchat=True, expected_intent="thanks"),
    ChitchatCase(id="cc-vi-6", language="vi", text="Tạm biệt, hẹn gặp lại", expect_chitchat=True, expected_intent="goodbye"),
    ChitchatCase(id="cc-en-1", language="en", text="Hello there!", expect_chitchat=True, expected_intent="greeting"),
    ChitchatCase(id="cc-en-2", language="en", text="Who are you?", expect_chitchat=True, expected_intent="help"),
    ChitchatCase(id="cc-en-3", language="en", text="What can you help me with?", expect_chitchat=True, expected_intent="help"),
    ChitchatCase(id="cc-en-4", language="en", text="Thanks a lot, that helps!", expect_chitchat=True, expected_intent="thanks"),
    ChitchatCase(id="cc-en-5", language="en", text="Goodbye, see you later", expect_chitchat=True, expected_intent="goodbye"),
    ChitchatCase(id="cc-en-6", language="en", text="How are you doing today?", expect_chitchat=True, expected_intent="greeting"),
    # Hard-negative document queries (MUST NOT be misrouted to chitchat)
    ChitchatCase(id="neg-vi-1", language="vi", text="BERT là gì?", expect_chitchat=False),
    ChitchatCase(id="neg-vi-2", language="vi", text="Doanh thu iPhone của Apple năm 2025 là bao nhiêu?", expect_chitchat=False),
    ChitchatCase(id="neg-vi-3", language="vi", text="Xin chào, cho tôi hỏi thời hạn duyệt mua hàng là bao lâu?", expect_chitchat=False),
    ChitchatCase(id="neg-vi-4", language="vi", text="Cho tôi biết chính sách bảo mật thông tin của Massachusetts", expect_chitchat=False),
    ChitchatCase(id="neg-vi-5", language="vi", text="Tóm tắt giúp tôi nội dung quy định AI của EU", expect_chitchat=False),
    ChitchatCase(id="neg-vi-6", language="vi", text="Cảm ơn, giờ tra cứu giúp tôi về Skyrizi", expect_chitchat=False),
    ChitchatCase(id="neg-en-1", language="en", text="What does BERT stand for?", expect_chitchat=False),
    ChitchatCase(id="neg-en-2", language="en", text="Hi, what were Apple's total net sales in fiscal 2025?", expect_chitchat=False),
    ChitchatCase(id="neg-en-3", language="en", text="Can you help me find the remote work policy?", expect_chitchat=False),
    ChitchatCase(id="neg-en-4", language="en", text="Who is the CEO mentioned in the AstraZeneca report?", expect_chitchat=False),
    ChitchatCase(id="neg-en-5", language="en", text="Explain the CAPA deviation procedure", expect_chitchat=False),
    ChitchatCase(id="neg-en-6", language="en", text="Apple Form 10-K 2025 gross margin", expect_chitchat=False),
]


def dataset_path(directory: str, name: str) -> Path:
    path = (Path(directory) / f"{name}.json").resolve()
    if path.parent != Path(directory).resolve():
        raise ValueError("Invalid dataset path")
    return path


def list_datasets(directory: str) -> list[dict]:
    root = Path(directory).resolve()
    if not root.is_dir():
        return []
    datasets: list[dict] = []
    for path in sorted(root.glob("*.json")):
        if path.stem.startswith("corpus-"):
            continue
        try:
            suite = Corpus.model_validate_json(path.read_bytes())
        except Exception:
            continue
        datasets.append({
            "id": path.stem,
            "version": suite.version,
            "description": suite.description,
            "cases": len(suite.cases),
            "test_cases": sum(1 for item in suite.cases if item.split == "test"),
            "chitchat_cases": len(suite.chitchat_cases) or len(DEFAULT_CHITCHAT_CASES),
        })
    return datasets


def normal(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def comparable_text(value: str) -> str:
    return normal(re.sub(r"[|│]", " ", value))


def retrieval_scores(titles: list[str], relevant: set[str], k: int = 10) -> tuple[float, float, float]:
    unique = list(dict.fromkeys(titles))[:k]
    hits = [index for index, title in enumerate(unique, 1) if title in relevant]
    if not hits:
        return 0.0, 0.0, 0.0
    discount = sum(1 / math.log2(index + 1) for index in hits)
    ideal = sum(1 / math.log2(index + 1) for index in range(1, min(k, len(relevant)) + 1))
    return len(hits) / len(relevant), 1 / hits[0], discount / ideal


def _evidence_span_in_chunk(span: str, norm_chunk: str) -> bool:
    norm_span = comparable_text(span)
    if not norm_span:
        return False
    if norm_span in norm_chunk:
        return True
    # Docling linearizes tables into "Row, Col = Val" form, so a Markdown pipe row matches
    # when all of its non-empty cells appear within the same chunk.
    if "|" in span or "│" in span:
        cells = [comparable_text(cell) for cell in re.split(r"[|│]", span) if comparable_text(cell)]
        if len(cells) >= 2 and all(cell in norm_chunk for cell in cells):
            return True
    return False


def evidence_recall_at_k(chunks, expected_evidence: list[str], k: int = 10) -> float:
    if not expected_evidence:
        return 0.0
    texts = [comparable_text(chunk.text) for chunk in chunks[:k]]
    matched = sum(1 for span in expected_evidence if any(_evidence_span_in_chunk(span, t) for t in texts))
    return matched / len(expected_evidence)


def answer_matches(text: str, expected: str, aliases: list[str]) -> bool:
    targets = [item for item in (expected, *aliases) if item and item.strip()]
    if not targets:
        return True
    haystack = comparable_text(text)
    return any(comparable_text(target) in haystack for target in targets)


def citation_matches(citation, case: Case) -> bool:
    if citation.title not in case.relevant_titles:
        return False
    norm_quote = comparable_text(citation.quote)
    targets = [item for item in (case.expected, *case.expected_aliases, *case.expected_evidence) if item and item.strip()]
    if not targets:
        return True
    if any(comparable_text(target) in norm_quote for target in targets):
        return True
    if len(norm_quote) >= 12 and any(norm_quote in comparable_text(ev) for ev in case.expected_evidence):
        return True
    return False


def filter_precision_for_hits(db, hits, filters: MetadataFilter) -> float:
    if not hits:
        return 1.0
    doc_ids = sorted({hit.document_id for hit in hits})
    docs = {doc.id: doc for doc in db.scalars(select(Document).where(Document.id.in_(doc_ids)))}
    version_ids = sorted({hit.version_id for hit in hits})
    versions = {v.id: v for v in db.scalars(select(DocumentVersion).where(DocumentVersion.id.in_(version_ids)))}

    tags_by_doc: dict[str, set[str]] = defaultdict(set)
    if filters.tags is not None:
        for row in db.scalars(select(DocumentTag).where(DocumentTag.document_id.in_(doc_ids))):
            tags_by_doc[row.document_id].add(row.tag)

    depts_by_doc: dict[str, set[str]] = defaultdict(set)
    if filters.departments is not None:
        for row in db.scalars(
            select(DocumentGrant).where(DocumentGrant.document_id.in_(doc_ids), DocumentGrant.kind == "department")
        ):
            depts_by_doc[row.document_id].add(row.grantee)

    sources_by_doc: dict[str, set[str]] = defaultdict(set)
    if filters.source_ids is not None:
        for row in db.scalars(select(SourceDocument).where(SourceDocument.document_id.in_(doc_ids))):
            sources_by_doc[row.document_id].add(row.source_id)

    expected_doc_ids = {str(x) for x in filters.document_ids} if filters.document_ids is not None else None
    expected_cats = {c for x in filters.categories if (c := normalize_category(x))} if filters.categories is not None else None
    expected_tags = set(normalize_tags(filters.tags)) if filters.tags is not None else None
    expected_media = set(filters.media_types) if filters.media_types is not None else None
    expected_depts = set(filters.departments) if filters.departments is not None else None
    expected_sources = set(filters.source_ids) if filters.source_ids is not None else None

    matched = 0
    for hit in hits:
        doc = docs.get(hit.document_id)
        ver = versions.get(hit.version_id)
        if doc is None or ver is None:
            continue
        ok = True
        if expected_doc_ids is not None and doc.id not in expected_doc_ids:
            ok = False
        if expected_cats is not None and doc.category not in expected_cats:
            ok = False
        if filters.effective_from is not None and (doc.effective_date is None or doc.effective_date < filters.effective_from):
            ok = False
        if filters.effective_to is not None and (doc.effective_date is None or doc.effective_date > filters.effective_to):
            ok = False
        if expected_media is not None and ver.media_type not in expected_media:
            ok = False
        if expected_tags is not None:
            doc_tags = tags_by_doc[doc.id]
            if filters.tags_match == "all":
                ok = ok and expected_tags.issubset(doc_tags)
            else:
                ok = ok and bool(expected_tags & doc_tags)
        if expected_depts is not None and not (expected_depts & depts_by_doc[doc.id]):
            ok = False
        if expected_sources is not None and not (expected_sources & sources_by_doc[doc.id]):
            ok = False
        if ok:
            matched += 1
    return matched / len(hits)


def evaluate_router(services, cases: list[ChitchatCase]) -> dict:
    router = getattr(services.rag, "chitchat_router", None)
    if router is None or not cases:
        return {"enabled": False, "cases": 0, "metrics": {}, "failures": []}
    tp = fp = tn = fn = 0
    intent_hits: list[bool] = []
    failures: list[dict] = []
    for item in cases:
        match = router.classify(item.text)
        predicted = match is not None
        if item.expect_chitchat and predicted:
            tp += 1
            if item.expected_intent:
                correct_intent = match.intent == item.expected_intent
                intent_hits.append(correct_intent)
                if not correct_intent:
                    failures.append({
                        "id": item.id, "type": "wrong_intent", "text": item.text,
                        "expected": item.expected_intent, "got": match.intent, "score": round(match.score, 4),
                    })
        elif item.expect_chitchat and not predicted:
            fn += 1
            failures.append({"id": item.id, "type": "false_negative", "text": item.text})
        elif not item.expect_chitchat and predicted:
            fp += 1
            failures.append({
                "id": item.id, "type": "false_positive", "text": item.text,
                "got_intent": match.intent, "score": round(match.score, 4),
            })
        else:
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) else 1.0
    recall = tp / (tp + fn) if (tp + fn) else 1.0
    fpr = fp / (fp + tn) if (fp + tn) else 0.0
    metrics = {
        "chitchat_precision": round(precision, 4),
        "chitchat_recall": round(recall, 4),
        "false_positive_rate": round(fpr, 4),
    }
    if intent_hits:
        metrics["intent_accuracy"] = round(mean(intent_hits), 4)
    return {
        "enabled": True,
        "cases": len(cases),
        "positives": tp + fn,
        "negatives": fp + tn,
        "threshold": getattr(services.settings, "chitchat_router_threshold", None),
        "metrics": metrics,
        "failures": failures,
    }


def evaluate(
    db,
    services,
    member: Member,
    path: Path,
    split: str,
    generate: bool,
    *,
    modes: list[str] | None = None,
    include_router: bool = True,
    trace_sink: list[dict] | None = None,
):
    content = path.read_bytes()
    suite = Corpus.model_validate_json(content)
    cases = [case for case in suite.cases if split == "all" or case.split == split]
    if not cases:
        raise ValueError("No cases for requested split")
    available_modes = ["bm25", "vector", "hybrid"]
    if services.rag.reranker:
        available_modes.append("hybrid_rerank")
    active_modes = [m for m in modes if m in available_modes] if modes else available_modes
    if not active_modes:
        raise ValueError(f"Requested modes not available; choose from {available_modes}")

    result = {
        "dataset_version": suite.version,
        "dataset_sha256": hashlib.sha256(content).hexdigest(),
        "split": split,
        "cases": len(cases),
        "configuration": {
            "index": services.settings.index_name,
            "embedder": services.settings.embedder,
            "embedding_revision": services.settings.model_revision,
            "reranker": services.settings.reranker_model,
            "reranker_revision": services.settings.reranker_revision,
            "model": services.gateway.model,
            "retrieval_cutoff": 10,
        },
        "variants": {},
    }
    if include_router:
        chitchat_suite = suite.chitchat_cases or DEFAULT_CHITCHAT_CASES
        result["router"] = evaluate_router(services, chitchat_suite)

    with operation("evaluation"):
        # Cache contextualized queries per case so all retrieval modes see the same rewritten follow-up query.
        effective_queries: dict[str, str] = {}
        for case in cases:
            if case.history:
                effective_queries[case.id] = services.rag.contextualize_question(
                    db, member, case.question, case.history,
                )
            else:
                effective_queries[case.id] = case.question

        for mode in active_modes:
            totals: dict[str, list[float | bool]] = defaultdict(list)
            by_category: dict[str, dict[str, list[float | bool]]] = defaultdict(lambda: defaultdict(list))
            failures: list[dict] = []

            for case in cases:
                cat = case.category or ("unanswerable" if not case.relevant_titles else "general")
                effective_q = effective_queries[case.id]
                chunks = services.rag.retrieve(
                    db, member, effective_q, limit=20, mode=mode, filters=case.filters,
                )
                hits = services.rag.hits(db, member, chunks)

                if case.filters is not None and case.filters.has_conditions():
                    fp_score = filter_precision_for_hits(db, hits[:10], case.filters)
                    totals["filter_precision"].append(fp_score)
                    by_category[cat]["filter_precision"].append(fp_score)
                    if fp_score < 1.0:
                        failures.append({"id": case.id, "type": "filter_leak", "category": cat, "language": case.language})

                if case.relevant_titles:
                    scores = retrieval_scores([hit.title for hit in hits], set(case.relevant_titles))
                    for metric, score in zip(("recall_at_10", "mrr_at_10", "ndcg_at_10"), scores, strict=True):
                        totals[metric].append(score)
                        by_category[cat][metric].append(score)
                    if case.history:
                        totals["followup_recall_at_10"].append(scores[0])
                        by_category[cat]["followup_recall_at_10"].append(scores[0])
                    if case.expected_evidence:
                        ev_score = evidence_recall_at_k(chunks, case.expected_evidence, k=10)
                        totals["evidence_recall_at_10"].append(ev_score)
                        by_category[cat]["evidence_recall_at_10"].append(ev_score)
                    if not scores[0]:
                        failures.append({
                            "id": case.id, "type": "retrieval_miss", "category": cat, "language": case.language,
                        })

                if generate:
                    answer, _ = services.rag.answer(db, member, effective_q, chunks)
                    if trace_sink is not None:
                        trace_sink.append({
                            "id": case.id,
                            "mode": mode,
                            "split": case.split,
                            "category": cat,
                            "domain": case.domain,
                            "language": case.language,
                            "user_input": case.question,
                            "effective_query": effective_q,
                            "retrieved_contexts": [chunk.text for chunk in chunks[:8]],
                            "retrieved_titles": [hit.title for hit in hits[:10]],
                            "response": answer.answer,
                            "status": answer.status,
                            "citations": [c.model_dump() for c in answer.citations],
                            "reference": case.expected,
                            "expected_aliases": list(case.expected_aliases),
                            "relevant_titles": list(case.relevant_titles),
                        })
                    if not case.relevant_titles:
                        abstained = answer.status == "insufficient_evidence"
                        totals["abstention_accuracy"].append(abstained)
                        by_category[cat]["abstention_accuracy"].append(abstained)
                        if not abstained:
                            failures.append({
                                "id": case.id, "type": "unsupported_answer", "category": cat, "language": case.language,
                            })
                        continue

                    answered = answer.status == "answered"
                    matched_ref = answered and answer_matches(answer.answer, case.expected, case.expected_aliases)
                    totals["answer_coverage"].append(answered)
                    totals["reference_match"].append(matched_ref)
                    by_category[cat]["answer_coverage"].append(answered)
                    by_category[cat]["reference_match"].append(matched_ref)

                    matched_any_citation = False
                    for citation in answer.citations:
                        ok = citation_matches(citation, case)
                        totals["citation_accuracy"].append(ok)
                        by_category[cat]["citation_accuracy"].append(ok)
                        if ok:
                            matched_any_citation = True

                    if not answered or not (matched_ref and matched_any_citation):
                        failures.append({
                            "id": case.id, "type": "generation_miss", "category": cat, "language": case.language,
                        })

            result["variants"][mode] = {
                "metrics": {metric: round(mean(scores), 4) for metric, scores in totals.items()},
                "denominators": {metric: len(scores) for metric, scores in totals.items()},
                "by_category": {
                    cat: {metric: round(mean(scores), 4) for metric, scores in cat_metrics.items()}
                    for cat, cat_metrics in sorted(by_category.items())
                },
                "failures": failures,
            }
    return result


def evaluate_run(db, services, item: EvaluationRun):
    member = db.get(Member, item.operator_id, populate_existing=True)
    if not member or not member.active or member.role != "operator" or member.tenant_id != item.tenant_id:
        item.status = "failed"
        item.result = {"code": "operator_access_revoked"}
        return
    path = dataset_path(services.settings.eval_dataset_dir, item.dataset)
    item.result = evaluate(db, services, member, path, "test", generate=True)
    item.status = "succeeded"
    variant = "hybrid_rerank" if services.settings.enable_reranker else "hybrid"
    metrics = item.result["variants"][variant]["metrics"]
    for gauge, name in ((EVAL_RECALL, "recall_at_10"), (EVAL_CITATIONS, "citation_accuracy")):
        gauge.set(metrics.get(name, float("nan")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/golden-bizdocbench-v1.json"))
    parser.add_argument("--split", choices=["tune", "test", "all"], default="test")
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--skip-router", action="store_true")
    parser.add_argument("--modes", help="Comma-separated modes: bm25,vector,hybrid,hybrid_rerank")
    parser.add_argument("--save-traces", type=Path, help="Save per-case RAG traces (JSON) for RAGAS evaluation")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--operator-id", help="Member ID of the authorized production operator")
    parser.add_argument("--member-id", help="Member ID to run evaluation as (demo/local CLI)")
    args = parser.parse_args()
    services = configure(Settings())
    if not services.settings.rag_enabled:
        parser.error("Evaluation requires a RAG-enabled deployment")
    if services.settings.deployment == "prod" and not args.operator_id:
        parser.error("--operator-id is required in prod")
    requested_modes = [m.strip() for m in args.modes.split(",") if m.strip()] if args.modes else None
    with services.sessions() as db:
        member_id = args.member_id or args.operator_id or demo_id("membership", "operator")
        member = db.get(Member, member_id)
        if member is None or not member.active:
            parser.error("Seed an active member/operator account before running evaluation")
        if services.settings.deployment == "prod" and member.role != "operator":
            parser.error("Production evaluation requires an active operator account")
        traces: list[dict] | None = [] if args.save_traces else None
        report = evaluate(
            db,
            services,
            member,
            args.dataset,
            args.split,
            not args.retrieval_only,
            modes=requested_modes,
            include_router=not args.skip_router,
            trace_sink=traces,
        )
    if args.save_traces and traces is not None:
        args.save_traces.parent.mkdir(parents=True, exist_ok=True)
        args.save_traces.write_text(json.dumps(traces, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    output = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n")
    else:
        print(output)


if __name__ == "__main__":
    main()
