"""Score labeled retrieval on the Docling BizDocBench collection."""

import argparse
import hashlib
import json
import re
import time
from pathlib import Path

import httpx
from pypdf import PdfReader

from benchmarks.ingestion import READY_CSV, load_cases, normalized
from evaluation.seed import demo_token
from ragent.config import Settings
from ragent.ingestion.documents import CHUNK_MAX_TOKENS

READY = {"searchable", "ready_not_found"}


def read_json(path):
    return json.loads(path.read_text())


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")
    temporary.replace(path)


def table_span(text):
    return len([cell for cell in text.split("|") if cell.strip()]) >= 3


def comparable_text(text):
    # A PDF text stream and Markdown can represent the same row with different delimiters.
    return normalized(re.sub(r"[|│]", " ", text))


def label_groups(questions, paths):
    locations = {}
    for question in questions:
        doc_id = question["doc_id"]
        page_numbers = locations.setdefault(doc_id, set())
        page_numbers.update(int(page) for page in question["evidence_pages"])
    scan_pages = {}
    for doc_id, numbers in locations.items():
        if paths[doc_id].suffix.lower() != ".pdf":
            continue
        with paths[doc_id].open("rb") as source:
            pdf = PdfReader(source)
            scan_pages[doc_id] = {
                number for number in numbers
                if 1 <= number <= len(pdf.pages)
                and not (pdf.pages[number - 1].extract_text() or "").strip()
                and pdf.pages[number - 1].images.keys()
            }
    for question in questions:
        tags = []
        if any(table_span(span) for span in question["evidence"]):
            tags.append("table")
            if all(table_span(span) for span in question["evidence"]):
                tags.append("table_only")
        if scan_pages.get(question["doc_id"], set()).intersection(map(int, question["evidence_pages"])):
            tags.append("ocr")
        yield tags or ["other"]


def evidence_ranks(labels, hits, expected_version):
    texts = [
        (rank, comparable_text(hit["text"]))
        for rank, hit in enumerate(hits[:10], 1) if hit["version_id"] == expected_version
    ]
    return [
        next((rank for rank, text in texts if span in text), None)
        for span in map(comparable_text, labels)
    ]


def score(rows):
    count = len(rows)
    ranks = [row["first_rank"] for row in rows if row["first_rank"] is not None]
    return {
        "questions": count,
        "hits_at_10": len(ranks),
        "hit_rate_at_10": len(ranks) / count if count else None,
        "mrr_at_10": sum(1 / rank for rank in ranks) / count if count else None,
        "first_rank_histogram": {rank: ranks.count(rank) for rank in range(1, 11)},
        "all_spans_found_at_10": sum(all(rank is not None for rank in row["span_ranks"]) for row in rows),
    }


def cohorts(rows):
    result = {"all": score(rows)}
    for group in ("table", "table_only", "ocr", "other"):
        result[group] = score([row for row in rows if group in row["groups"]])
    table_rows = [row for row in rows if "table" in row["groups"]]
    result["table"]["questions_with_table_span_found_at_10"] = sum(
        any(rank is not None for rank in row["table_span_ranks"]) for row in table_rows
    )
    return result


def evaluate(args):
    settings = Settings()
    if not settings.enable_reranker:
        raise ValueError("The labeled retrieval stage requires reranking")
    report = read_json(args.out / "BAO-CAO.json")
    if report["workload"].get("source") != READY_CSV.as_posix():
        raise ValueError("Expected ingestion results from the ready export")
    docs = {row["id"]: row for row in report["results"]}
    paths = {row["id"]: path for row, path, _owner in load_cases(args.data, ready_only=True)}
    labels = args.data / "bge-retrieval/benchmark-qa-ready.json"
    questions = read_json(labels)
    if len(questions) != 153 or len({q["id"] for q in questions}) != 153:
        raise ValueError("Expected the frozen set of 153 distinct questions")
    if len({q["doc_id"] for q in questions}) != 12 or any(
        not q["evidence"] or not all(map(comparable_text, q["evidence"])) for q in questions
    ):
        raise ValueError("Expected 12 labeled documents and nonempty evidence spans")
    if args.subset:
        questions = [q for q in questions if q["doc_id"] in docs]
    elif set(paths) != set(docs) or any(q["doc_id"] not in docs for q in questions):
        raise ValueError("The ingestion report is missing part of the labeled corpus")
    with httpx.Client(base_url=args.qdrant, timeout=20, trust_env=False) as index:
        collection = report["workload"]["collection"]
        parameters = index.get(f"/collections/{collection}").raise_for_status().json()["result"]["config"]["params"]
    groups = list(label_groups(questions, paths))
    rows = []
    with httpx.Client(base_url=args.base, timeout=90, trust_env=False) as api:
        api.headers["Authorization"] = "Bearer " + demo_token(args.oidc, "alice")
        for question, tags in zip(questions, groups, strict=True):
            document = docs[question["doc_id"]]
            version = document["version_id"] if document["outcome"] in READY else None
            query = {"query": question["question"], "limit": 10}
            started = time.monotonic()
            response = api.post("/v1/search", json=query)
            if response.status_code == 401:
                api.headers["Authorization"] = "Bearer " + demo_token(args.oidc, "alice")
                response = api.post("/v1/search", json=query)
            hits = response.raise_for_status().json()
            ranks = evidence_ranks(question["evidence"], hits, version)
            rows.append({
                "id": question["id"], "doc_id": question["doc_id"], "groups": tags,
                "outcome": document["outcome"], "target_version": version,
                "first_rank": min((rank for rank in ranks if rank is not None), default=None),
                "span_ranks": ranks,
                "table_span_ranks": [
                    rank for span, rank in zip(question["evidence"], ranks, strict=True) if table_span(span)
                ],
                "search_ms": round((time.monotonic() - started) * 1000, 2),
                "top_10": [
                    {key: hit[key] for key in ("version_id", "chunk_id", "page")} for hit in hits
                ],
            })
            if len(rows) % 10 == 0 or len(rows) == len(questions):
                print(f"Questions scored: {len(rows)}/{len(questions)}", flush=True)
    write_json(args.out / "QA.json", {
        "collection": collection, "labels_sha256": hashlib.sha256(labels.read_bytes()).hexdigest(),
        "input_csv": READY_CSV.as_posix(), "files": len(docs), "ready": report["ready_documents"],
        "acl_checks": report["acl_checks"], "upload_to_searchable": report["searchable_ms"],
        "upload_to_searchable_by_model_threads": report.get("searchable_ms_by_model_threads", {}),
        "ram": read_json(args.out / "RAM.json"),
        "chunking": {"method": "Docling HybridChunker", "max_tokens": CHUNK_MAX_TOKENS},
        "reranker": {"model": settings.reranker_model, "revision": settings.reranker_revision},
        "index_config": parameters, "cohorts": cohorts(rows), "questions": rows,
        "method": {
            "search": "Production /v1/search as Alice with hybrid retrieval and reranking.",
            "evidence": "Same indexed version, labeled text in one retrieved chunk after NFKC, whitespace and pipe normalization.",
            "table": "At least one labeled span has three or more pipe-delimited cells.",
            "ocr": "Labeled PDF page has images and PyPDF extracts no text.",
            "ready": "Questions for a failed document count as misses.",
        },
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--subset", action="store_true", help="Allow a subset for smoke tests")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--base", default="http://web")
    parser.add_argument("--oidc", default="http://keycloak:8080")
    parser.add_argument("--qdrant", default="http://qdrant:6333")
    evaluate(parser.parse_args())


if __name__ == "__main__":
    main()
