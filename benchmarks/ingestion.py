"""Replay the local BizDocBench ingestion corpus against an isolated demo stack."""

import argparse
import csv
import hashlib
import json
import math
import os
import statistics
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock
from unicodedata import normalize

import httpx

from evaluation.seed import demo_token
from ragent.config import Settings
from ragent.ingestion.documents import FORMATS


READY_CSV = Path("bizdocbench-docling/bizdocbench-only/KET-QUA-TUNG-TEP.csv")
READY_FILE_COUNT = 46


def load_cases(root: Path, *, include_ocr_samples: bool = False, ready_only: bool = False):
    corpus = root / "bizdocbench"
    manifest = {
        item["id"]: item for item in json.loads((corpus / "documents.json").read_text())
    }
    prior = root / (READY_CSV if ready_only else Path("bizdocbench-ingestion/KET-QUA-TUNG-TEP.csv"))
    with prior.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    if ready_only and (
        len(rows) != READY_FILE_COUNT or len({row["id"] for row in rows}) != READY_FILE_COUNT
        or any(row["status"] != "ready" or not row["sha256"] for row in rows)
    ):
        raise ValueError(f"Expected {READY_FILE_COUNT} distinct ready fixtures in {prior}")
    for row in rows:
        item = manifest.get(row["id"])
        if not ready_only and item is None and row["id"].startswith("bhl-"):
            if not include_ocr_samples:
                continue
            path = root / "bizdocbench-ingestion/ocr" / row["filename"]
            owner = "bob"
        elif ready_only and row["id"] == "finance_020":
            path = corpus / "documents/finance" / row["filename"]
            owner = "alice"
        elif item is not None:
            path = corpus / item["path"] if item["path"] else next(
                (corpus / "documents").rglob(row["filename"]),
            )
            owner = "alice"
        else:
            raise ValueError(f"Unknown fixture: {row['id']}")
        if not path.is_file() or path.name != row["filename"] or path.stat().st_size != int(row["bytes"]):
            raise ValueError(f"Fixture differs from the original run: {row['id']} ({path})")
        yield row, path, owner


def state_log(path):
    if not path.exists():
        return {}
    entries = (json.loads(line) for line in path.read_text().splitlines())
    return {entry["id"]: entry for entry in entries}


def normalized(text):
    return " ".join(normalize("NFKC", text).split())


def distribution(values):
    ordered = sorted(values)
    if not ordered:
        return {"samples": 0}
    return {
        "samples": len(ordered),
        "p50_ms": round(statistics.median(ordered), 2),
        "p95_ms": round(ordered[math.ceil(.95 * len(ordered)) - 1], 2),
    }


def qdrant_call(client, collection, action, **body):
    return client.post(f"/collections/{collection}/points/{action}", json=body).raise_for_status().json()["result"]


def trace_details(client, version):
    traces = client.get("/api/traces", params={
        "service": "ragent-worker", "operation": "job_ingest", "limit": 20,
        "lookback": "24h", "tags": json.dumps({"job.target_id": version}),
    }).raise_for_status().json()["data"]
    totals = defaultdict(float)
    attempts = {}
    error_stages = set()
    pages = {}
    trace_ids = []
    seen = set()
    for trace in traces:
        own = {key for key, value in trace["processes"].items() if value["serviceName"] == "ragent-worker"}
        trace_ids.append(trace["traceID"])
        for span in trace["spans"]:
            if span["processID"] not in own or span["spanID"] in seen:
                continue
            seen.add(span["spanID"])
            name = span["operationName"]
            tags = {tag["key"]: tag["value"] for tag in span["tags"]}
            if name == "job_ingest":
                if tags.get("job.target_id") == version:
                    attempts[tags["job.attempt"]] = tags["job.queue_wait_ms"]
                continue
            totals[name] += span["duration"] / 1000
            if "document.docling_ocr_ms" in tags:
                totals["docling_ocr"] += tags["document.docling_ocr_ms"]
            if tags.get("error.type"):
                error_stages.add(name)
            if "document.pdf_pages" in tags:
                pages["pdf_pages"] = tags["document.pdf_pages"]
                if "document.pdf_pages_needing_ocr" in tags:
                    pages["pdf_pages_needing_ocr"] = tags["document.pdf_pages_needing_ocr"]
    if "parse_document" in totals:
        totals["parse_and_ocr"] = max(
            0.0, totals["parse_document"] - totals.get("read_document", 0.0) - totals.get("docling_chunk", 0.0),
        )
        if "docling_convert" not in totals:
            totals["parse_only"] = max(0.0, totals["parse_and_ocr"] - totals.get("ocr_document", 0.0))
    return {
        "trace_ids": trace_ids, "attempts": len(attempts), "queue_ms": attempts.get(1),
        "stage_ms": {name: round(value, 2) for name, value in totals.items()},
        "error_stages": sorted(error_stages), **pages,
    }


def group(result):
    if result["format"] != "pdf":
        return result["format"]
    ocr_pages = result.get("pdf_pages_needing_ocr")
    if ocr_pages is None:
        return "pdf_unclassified"
    if ocr_pages == 0:
        return "pdf_text"
    return "pdf_scan" if ocr_pages == result["pdf_pages"] else "pdf_mixed"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="Directory containing the local benchmark artifacts")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--base", default="http://web")
    parser.add_argument("--oidc", default="http://keycloak:8080")
    parser.add_argument("--qdrant", default="http://qdrant:6333")
    parser.add_argument("--jaeger", default="http://jaeger:16686")
    parser.add_argument("--collection", required=True)
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--timeout", type=int, default=2400)
    parser.add_argument("--ready-only", action="store_true", help="Replay the 46 previously ready Docling fixtures")
    parser.add_argument("--only", nargs="+", help="Optional list of fixture IDs to replay")
    args = parser.parse_args()
    model_threads = os.environ.get("OMP_NUM_THREADS")

    include_ocr_samples = any(case_id.startswith("bhl-") for case_id in args.only or ())
    cases = list(load_cases(args.data, include_ocr_samples=include_ocr_samples, ready_only=args.ready_only))
    if args.only:
        cases = [case for case in cases if case[0]["id"] in args.only]
        if len(cases) != len(set(args.only)):
            parser.error("Unknown fixture ID")
    args.out.mkdir(parents=True, exist_ok=True)
    log = args.out / "progress.jsonl"
    previous = state_log(log)
    corpus_config = {
        "ids": [case[0]["id"] for case in cases], "concurrency": args.concurrency, "collection": args.collection,
    }
    if args.ready_only:
        corpus_config["source"] = READY_CSV.as_posix()
    config_file = args.out / "workload.json"
    if config_file.exists() and json.loads(config_file.read_text()) != corpus_config:
        parser.error("Use a new --out directory for a different workload")
    config_file.write_text(json.dumps(corpus_config, indent=2))
    label_file = "benchmark-qa-ready.json" if args.ready_only else "benchmark-qa.json"
    label_path = args.data / "bge-retrieval" / label_file
    evidence = defaultdict(list)
    if label_path.is_file():
        for qa in json.loads(label_path.read_text()):
            evidence[qa["id"].rsplit("_q", 1)[0]].extend(qa["evidence"])

    file_lock = Lock()
    token_lock = Lock()
    tokens = {}

    def record(row):
        with file_lock, log.open("a") as output:
            output.write(json.dumps(row, ensure_ascii=False) + "\n")

    def auth(user, force=False):
        with token_lock:
            cached = tokens.get(user)
            if not force and cached and time.monotonic() < cached[1]:
                return cached[0]
            for attempt in range(3):
                try:
                    token = "Bearer " + demo_token(args.oidc, user)
                except httpx.TransportError:
                    if attempt == 2:
                        raise
                    time.sleep(1)
                else:
                    tokens[user] = (token, time.monotonic() + 240)
                    return token

    def read_api(api, user, method, path, **kwargs):
        for attempt in range(4):
            api.headers["Authorization"] = auth(user)
            try:
                response = api.request(method, path, **kwargs)
            except httpx.TransportError:
                if attempt == 3:
                    raise
            else:
                if response.status_code == 401 and attempt < 3:
                    auth(user, force=True)
                elif response.status_code not in (429, 502, 503, 504) or attempt == 3:
                    return response.raise_for_status()
            time.sleep(1)

    def run(case):
        original, path, owner = case
        item = previous.get(original["id"])
        if item and item.get("complete"):
            return item
        outsider = "bob" if owner == "alice" else "alice"
        with (
            httpx.Client(base_url=args.base, timeout=25, trust_env=False) as api,
            httpx.Client(base_url=args.qdrant, timeout=15, trust_env=False) as index,
            httpx.Client(base_url=args.jaeger, timeout=15, trust_env=False) as jaeger,
        ):
            api.headers["Authorization"] = auth(owner)
            filename = path.name
            if item and not item.get("version_id"):
                docs = read_api(api, owner, "GET", "/v1/documents").json()
                matches = [doc for doc in docs if doc["title"] == filename]
                if len(matches) > 1:
                    raise RuntimeError(f"Ambiguous pending upload: {filename}")
                if matches:
                    doc = matches[0]
                    item.update(upload_status=202, document_id=doc["id"], version_id=doc["latest_version_id"])
                else:
                    item = None
            if item is not None:
                item["resumed"] = True
            else:
                with path.open("rb") as content:
                    digest = hashlib.file_digest(content, "sha256").hexdigest()
                    if args.ready_only and digest != original["sha256"]:
                        raise ValueError(f"Fixture hash differs from the ready export: {original['id']}")
                    content.seek(0)
                    item = {
                        "id": original["id"], "filename": filename, "format": original["format"], "owner": owner,
                        "bytes": path.stat().st_size, "sha256": digest, "started_at": time.time(),
                        "model_threads": model_threads,
                        "prior_outcome": original["outcome"], "prior_error": original.get("error", ""),
                    }
                    record(item)
                    response = api.post("/v1/documents", files={"file": (filename, content)}, timeout=90)
                item.update(
                    upload_status=response.status_code, upload_ms=(time.time() - item["started_at"]) * 1000,
                )
                if response.status_code == 202:
                    accepted = response.json()
                    item.update(document_id=accepted["id"], version_id=accepted["version_id"])
                    record(item)
                elif response.status_code in (413, 422):
                    error = "request_body_too_large" if response.status_code == 413 else response.json()["detail"]
                    item.update(outcome="rejected", error=error, complete=True)
                    record(item)
                    return item
                else:
                    response.raise_for_status()
                    raise RuntimeError(f"Unexpected upload status: {response.status_code}")

            path_status = f"/v1/documents/{item['document_id']}/status"
            version = item["version_id"]
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                status = read_api(api, owner, "GET", path_status).json()
                if status["status"] in ("ready", "failed"):
                    break
                time.sleep(.7)
            else:
                raise TimeoutError(f"{item['id']} did not reach a terminal ingestion state")
            item["outcome"] = status["status"]
            if status["status"] == "failed":
                item["error"] = status.get("error")
            else:
                if not item.get("resumed"):
                    item["ready_ms"] = (time.time() - item["started_at"]) * 1000
                assert status["active_version_id"] == version
                filter_query = {"must": [{"key": "version_id", "match": {"value": version}}]}
                count = qdrant_call(index, args.collection, "count", filter=filter_query, exact=True)["count"]
                item["chunks"] = count
                assert count > 0, item["id"]
                response = qdrant_call(
                    index, args.collection, "scroll", filter=filter_query,
                    limit=min(8, count), with_payload=True, with_vector=False,
                )
                snippets = [point["payload"]["text"] for point in response["points"]]
                item["outcome"] = "ready_not_found"
                for text in sorted(snippets, key=len, reverse=True):
                    query = " ".join(text.split()[:25])[:400]
                    probe = {"query": query, "limit": 20}
                    hits = read_api(api, owner, "POST", "/v1/search", json=probe).json()
                    if any(hit["version_id"] == version for hit in hits):
                        item["outcome"] = "searchable"
                        if not item.get("resumed"):
                            item["searchable_ms"] = (time.time() - item["started_at"]) * 1000
                        outside = read_api(api, outsider, "POST", "/v1/search", json=probe).json()
                        assert all(hit["version_id"] != version for hit in outside), "Cross-tenant search returned a source"
                        item["acl_verified"] = True
                        break
                labels = evidence.get(item["id"], [])
                if labels:
                    texts = []
                    offset = None
                    while True:
                        body = {"filter": filter_query, "limit": 128, "with_payload": True}
                        if offset is not None:
                            body["offset"] = offset
                        result = qdrant_call(index, args.collection, "scroll", **body)
                        texts.extend(normalized(point["payload"]["text"]) for point in result["points"])
                        offset = result["next_page_offset"]
                        if offset is None:
                            break
                    item["evidence_spans"] = len(labels)
                    item["evidence_in_one_chunk"] = sum(any(normalized(label) in text for text in texts) for label in labels)

            # Older attempts can disappear if Jaeger's in-memory store restarted.
            trace_deadline = min(deadline, time.monotonic() + 8) if item.get("resumed") else deadline
            while True:
                trace = trace_details(jaeger, version)
                if trace["attempts"]:
                    break
                if time.monotonic() >= trace_deadline:
                    if item.get("resumed"):
                        item["trace_unavailable"] = True
                        break
                    raise TimeoutError(f"{item['id']} has no ingestion trace")
                time.sleep(.6)
            item.update(trace, complete=True)
            record(item)
            return item

    results, failures = [], []
    # Drain uploads already accepted by the worker before filling the upload window again.
    run_order = sorted(cases, key=lambda case: not (
        (row := previous.get(case[0]["id"])) and not row.get("complete") and row.get("version_id")
    ))
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        pending = {pool.submit(run, case): case[0]["id"] for case in run_order}
        for future in as_completed(pending):
            try:
                row = future.result()
            except Exception as error:
                failures.append(pending[future])
                print(f"{pending[future]}: {type(error).__name__}: {error}", file=sys.stderr, flush=True)
                continue
            results.append(row)
            print(json.dumps({
                "finished": len(results), "total": len(cases), "id": row["id"],
                "outcome": row["outcome"], "elapsed_ms": row.get("searchable_ms"),
            }), flush=True)
    if failures:
        raise RuntimeError(f"Replay incomplete. Resume with the same --out. Cases: {', '.join(failures)}")

    by_kind = defaultdict(list)
    for item in results:
        item["group"] = group(item)
        by_kind[item["group"]].append(item)
    policy_errors = {"unsupported_format", "invalid_pdf", "encrypted_pdf", "too_many_pages", "request_body_too_large"}
    eligible = [
        row for row in results
        if row["prior_error"] not in policy_errors
        or (row["prior_error"] == "unsupported_format" and Path(row["filename"]).suffix.lower() in FORMATS)
    ]
    settings = Settings()
    report = {
        "workload": corpus_config, "files": len(results), "outcomes": dict(Counter(row["outcome"] for row in results)),
        "errors": dict(Counter(row["error"] for row in results if row.get("error"))),
        "resumed_files": sum(bool(row.get("resumed")) for row in results),
        "eligible": {"files": len(eligible), "searchable": sum(row["outcome"] == "searchable" for row in eligible)},
        "stack": {
            "embedder": settings.embedder, "backend": settings.model_backend, "device": settings.model_device,
            "model_path": settings.embedding_model_path, "model_revision": settings.model_revision,
            "model_threads": model_threads, "reranker_enabled": settings.enable_reranker,
            "reranker_model": settings.reranker_model, "reranker_revision": settings.reranker_revision,
            "ocr_enabled": settings.ocr_enabled, "max_acl_versions": settings.max_acl_versions,
            "max_upload_bytes": settings.max_upload_bytes, "max_pages": settings.max_pages,
        },
        "acl_checks": sum(bool(row.get("acl_verified")) for row in results),
        "ready_documents": sum(row["outcome"] in {"searchable", "ready_not_found"} for row in results),
        "chunks": sum(row.get("chunks", 0) for row in results),
        "evidence_spans": sum(row.get("evidence_spans", 0) for row in results),
        "evidence_in_one_chunk": sum(row.get("evidence_in_one_chunk", 0) for row in results),
        "by_group": {
            name: {
                "outcomes": dict(Counter(row["outcome"] for row in rows)),
                "ready": distribution([row["ready_ms"] for row in rows if "ready_ms" in row]),
                "searchable": distribution([row["searchable_ms"] for row in rows if "searchable_ms" in row]),
                "queue": distribution([row["queue_ms"] for row in rows if row.get("queue_ms") is not None]),
                "successful_stages": {
                    stage: distribution([
                        row["stage_ms"][stage] for row in rows
                        if row["outcome"] == "searchable" and stage in row.get("stage_ms", {})
                    ]) for stage in ("read_document", "parse_and_ocr", "parse_only", "ocr_document",
                                      "docling_convert", "docling_ocr", "docling_chunk", "embed_document", "index_document")
                },
            } for name, rows in sorted(by_kind.items())
        },
        "results": sorted(results, key=lambda row: row["id"]),
    }
    for metric in ("ready_ms", "searchable_ms", "queue_ms"):
        report[metric] = distribution([row[metric] for row in results if row.get(metric) is not None])
    searchable_by_threads = defaultdict(list)
    for row in results:
        if row.get("searchable_ms") is not None:
            searchable_by_threads[row.get("model_threads") or "unrecorded"].append(row["searchable_ms"])
    report["searchable_ms_by_model_threads"] = {
        threads: distribution(times) for threads, times in sorted(searchable_by_threads.items())
    }
    (args.out / "BAO-CAO.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
