import argparse
import hashlib
import json
import math
import unicodedata
from collections import defaultdict
from pathlib import Path
from statistics import mean

from pydantic import BaseModel, Field

from ragent.bootstrap import demo_id
from ragent.config import Settings
from ragent.models import EvaluationRun, Member
from ragent.observability import EVAL_CITATIONS, EVAL_RECALL, operation
from ragent.services import configure


class Case(BaseModel):
    id: str
    language: str
    split: str
    question: str
    expected: str = ""
    relevant_titles: list[str] = Field(default_factory=list)


class Corpus(BaseModel):
    version: str
    cases: list[Case]


def dataset_path(directory: str, name: str) -> Path:
    path = (Path(directory) / f"{name}.json").resolve()
    if path.parent != Path(directory).resolve():
        raise ValueError("Invalid dataset path")
    return path


def normal(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def retrieval_scores(titles: list[str], relevant: set[str], k: int = 10) -> tuple[float, float, float]:
    unique = list(dict.fromkeys(titles))[:k]
    hits = [index for index, title in enumerate(unique, 1) if title in relevant]
    if not hits:
        return 0.0, 0.0, 0.0
    discount = sum(1 / math.log2(index + 1) for index in hits)
    ideal = sum(1 / math.log2(index + 1) for index in range(1, min(k, len(relevant)) + 1))
    return len(hits) / len(relevant), 1 / hits[0], discount / ideal


def evaluate(db, services, member: Member, path: Path, split: str, generate: bool):
    content = path.read_bytes()
    suite = Corpus.model_validate_json(content)
    cases = [case for case in suite.cases if split == "all" or case.split == split]
    if not cases:
        raise ValueError("No cases for requested split")
    modes = ["bm25", "vector", "hybrid"]
    if services.rag.reranker:
        modes.append("hybrid_rerank")
    result = {
        "dataset_version": suite.version,
        "dataset_sha256": hashlib.sha256(content).hexdigest(),
        "split": split,
        "cases": len(cases),
        "configuration": {
            "index": services.settings.index_name, "embedder": services.settings.embedder,
            "embedding_revision": services.settings.model_revision,
            "reranker": services.settings.reranker_model,
            "reranker_revision": services.settings.reranker_revision,
            "model": services.gateway.model, "retrieval_cutoff": 10,
        },
        "variants": {},
    }
    with operation("evaluation"):
        for mode in modes:
            totals = defaultdict(list)
            failures = []
            for case in cases:
                chunks = services.rag.retrieve(db, member, case.question, limit=20, mode=mode)
                hits = services.rag.hits(db, member, chunks)
                if case.relevant_titles:
                    scores = retrieval_scores([hit.title for hit in hits], set(case.relevant_titles))
                    for metric, score in zip(("recall_at_10", "mrr_at_10", "ndcg_at_10"), scores, strict=True):
                        totals[metric].append(score)
                    if not scores[0]:
                        failures.append({"id": case.id, "type": "retrieval_miss", "language": case.language})
                if generate:
                    answer, _ = services.rag.answer(db, member, case.question, chunks)
                    if not case.relevant_titles:
                        abstained = answer.status == "insufficient_evidence"
                        totals["abstention_accuracy"].append(abstained)
                        if not abstained:
                            failures.append({"id": case.id, "type": "unsupported_answer", "language": case.language})
                        continue
                    answered = answer.status == "answered"
                    totals["answer_coverage"].append(answered)
                    totals["reference_match"].append(answered and normal(case.expected) in normal(answer.answer))
                    for citation in answer.citations:
                        totals["citation_accuracy"].append(
                            citation.title in case.relevant_titles and normal(case.expected) in normal(citation.quote)
                        )
                    if not answered or not (
                        normal(case.expected) in normal(answer.answer)
                        and any(c.title in case.relevant_titles and normal(case.expected) in normal(c.quote)
                                for c in answer.citations)
                    ):
                        failures.append({"id": case.id, "type": "generation_miss", "language": case.language})
            result["variants"][mode] = {
                "metrics": {metric: round(mean(scores), 4) for metric, scores in totals.items()},
                "denominators": {metric: len(scores) for metric, scores in totals.items()},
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
    parser.add_argument("--dataset", type=Path, default=Path("evaluation/golden-v1.json"))
    parser.add_argument("--split", choices=["tune", "test", "all"], default="test")
    parser.add_argument("--retrieval-only", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--operator-id", help="Member ID of the authorized pilot operator")
    args = parser.parse_args()
    services = configure(Settings())
    if not services.settings.rag_enabled:
        parser.error("Evaluation requires a RAG-enabled deployment")
    if services.settings.deployment == "pilot" and not args.operator_id:
        parser.error("--operator-id is required in pilot")
    with services.sessions() as db:
        member = db.get(Member, args.operator_id or demo_id("membership", "operator"))
        if member is None or not member.active or member.role != "operator":
            parser.error("Seed an active operator account before running evaluation")
        report = evaluate(db, services, member, args.dataset, args.split, not args.retrieval_only)
    output = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output + "\n")
    else:
        print(output)


if __name__ == "__main__":
    main()
