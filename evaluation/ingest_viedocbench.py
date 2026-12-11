"""Ingest a VieDocBench scanned PDF corpus into an isolated tenant & Qdrant collection (with parallel workers)."""

import argparse
import hashlib
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select

from ragent.config import Settings
from ragent.contracts import normalize_category, normalize_tags
from ragent.ingestion.documents import extract_chunks
from ragent.models import Document, DocumentTag, DocumentVersion, Member, Tenant, new_id, utcnow
from ragent.services import configure

DEFAULT_DOC_IDS = [
    "vn_finance_001",
    "vn_finance_011",
    "vn_legal_002",
    "vn_policy_001",
    "vn_policy_007",
    "vn_business_003",
    "vn_business_012",
    "vn_business_017",
    "vn_academic_001",
    "vn_academic_033",
    "vn_technical_002",
]

_W_SETTINGS = None
_W_SERVICES = None
_W_TENANT_ID = None
_W_MEMBER_ID = None
_W_VIEDOC_ROOT = None
_W_FORCE_REINDEX = False


def ensure_isolated_actor(db, tenant_name: str = "viedocbench") -> tuple[Tenant, Member]:
    tenant_id = str(uuid5(NAMESPACE_URL, f"ragent:tenant:{tenant_name}"))
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        tenant = Tenant(id=tenant_id, name=tenant_name, allow_external_llm=False)
        db.add(tenant)
        db.flush()

    member_id = str(uuid5(NAMESPACE_URL, f"ragent:member:{tenant_name}:operator"))
    member = db.get(Member, member_id)
    if member is None:
        member = Member(
            id=member_id,
            tenant_id=tenant_id,
            issuer="eval://viedocbench",
            subject="viedocbench-operator",
            display_name="VieDocBench Evaluator",
            department="ops",
            role="admin",
            active=True,
        )
        db.add(member)
        db.flush()
    return tenant, member


def _init_worker(index_name: str, tenant_id: str, member_id: str, viedoc_root: str, force_reindex: bool = False):
    global _W_SETTINGS, _W_SERVICES, _W_TENANT_ID, _W_MEMBER_ID, _W_VIEDOC_ROOT, _W_FORCE_REINDEX
    _W_SETTINGS = Settings(index_name=index_name)
    _W_SERVICES = configure(_W_SETTINGS)
    _W_TENANT_ID = tenant_id
    _W_MEMBER_ID = member_id
    _W_VIEDOC_ROOT = Path(viedoc_root)
    _W_FORCE_REINDEX = force_reindex


def _ingest_one(meta: dict) -> dict:
    services = _W_SERVICES
    settings = _W_SETTINGS
    tenant_id = _W_TENANT_ID
    member_id = _W_MEMBER_ID
    pdf_path = _W_VIEDOC_ROOT / meta["path"]
    content = pdf_path.read_bytes()
    checksum = hashlib.sha256(content).hexdigest()
    filename = pdf_path.name
    tags = sorted({*meta.get("subsets", []), meta["sub_group"], "pdf_scan"})

    t0 = time.perf_counter()
    with services.sessions.begin() as db:
        doc = db.scalar(
            select(Document).where(
                Document.tenant_id == tenant_id,
                Document.title == filename,
                Document.deleted.is_(False),
            )
        )
        now = utcnow()
        if doc is None:
            doc = Document(
                tenant_id=tenant_id,
                owner_id=member_id,
                title=filename,
                category=normalize_category(meta["domain"]),
                created_at=now,
                updated_at=now,
            )
            db.add(doc)
            db.flush()
            for tag in normalize_tags(tags):
                db.add(DocumentTag(document_id=doc.id, tag=tag))

        version = db.scalar(
            select(DocumentVersion).where(
                DocumentVersion.document_id == doc.id,
                DocumentVersion.content_hash == checksum,
            )
        )
        if version is None:
            version_id = new_id()
            object_key = f"{tenant_id}/{doc.id}/{version_id}"
            services.storage.put(object_key, content, "application/pdf")
            version = DocumentVersion(
                id=version_id,
                document_id=doc.id,
                filename=filename,
                content_hash=checksum,
                media_type="application/pdf",
                object_key=object_key,
                status="processing",
            )
            db.add(version)
            doc.latest_version_id = version.id
        doc_id = doc.id
        version_id = version.id
        already_ready = version.status == "ready" and doc.active_version_id == version.id

    if already_ready and not _W_FORCE_REINDEX:
        return {
            "viedoc_id": meta["id"],
            "domain": meta["domain"],
            "sub_group": meta["sub_group"],
            "filename": filename,
            "pages": meta["pages"],
            "document_id": doc_id,
            "version_id": version_id,
            "status": "ready",
            "skipped": True,
        }

    t_parse = time.perf_counter()
    chunks = extract_chunks(content, filename, tenant_id, version_id, settings)
    parse_s = time.perf_counter() - t_parse

    t_emb = time.perf_counter()
    batch_size = settings.index_write_batch_size
    for offset in range(0, len(chunks), batch_size):
        batch = chunks[offset : offset + batch_size]
        is_last = offset + batch_size >= len(chunks)
        vectors = services.embedder.passages([c.text for c in batch])
        services.indexes.write(batch, vectors, wait=is_last)
    embed_index_s = time.perf_counter() - t_emb

    with services.sessions.begin() as db:
        doc = db.get(Document, doc_id)
        version = db.get(DocumentVersion, version_id)
        version.status = "ready"
        doc.active_version_id = version_id

    elapsed_s = time.perf_counter() - t0
    return {
        "viedoc_id": meta["id"],
        "domain": meta["domain"],
        "sub_group": meta["sub_group"],
        "subsets": meta.get("subsets", []),
        "filename": filename,
        "pages": meta["pages"],
        "document_id": doc_id,
        "version_id": version_id,
        "chunks": len(chunks),
        "parse_ocr_s": round(parse_s, 2),
        "embed_index_s": round(embed_index_s, 2),
        "total_s": round(elapsed_s, 2),
        "status": "ready",
        "skipped": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--viedoc-root", default="/work/artifacts/viedocbench")
    parser.add_argument("--doc-ids", default="")
    parser.add_argument("--doc-ids-file", default="")
    parser.add_argument("--index-name", default="ragent_viedocbench_tesseract_v1")
    parser.add_argument("--tenant-name", default="viedocbench")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--force-reindex", action="store_true")
    parser.add_argument("--resume-index", action="store_true", help="Skip versions that already have points in target Qdrant index")
    parser.add_argument("--output", default="/work/artifacts/viedocbench/ingested_corpus_50.json")
    args = parser.parse_args()

    viedoc_root = Path(args.viedoc_root)
    all_meta = {d["id"]: d for d in json.loads((viedoc_root / "documents.json").read_text(encoding="utf-8"))}
    if args.doc_ids_file:
        doc_ids = json.loads(Path(args.doc_ids_file).read_text(encoding="utf-8"))
    elif args.doc_ids:
        doc_ids = [d.strip() for d in args.doc_ids.split(",") if d.strip()]
    else:
        doc_ids = DEFAULT_DOC_IDS
    docs_to_ingest = [all_meta[d] for d in doc_ids]

    settings = Settings(index_name=args.index_name)
    services = configure(settings)
    services.storage.provision()
    services.indexes.provision()

    with services.sessions.begin() as db:
        tenant, member = ensure_isolated_actor(db, args.tenant_name)
        tenant_id = tenant.id
        member_id = member.id

    print(
        f"Ingesting {len(docs_to_ingest)} VieDocBench PDFs ({sum(d['pages'] for d in docs_to_ingest)} pages) "
        f"into tenant={tenant_id} member={member_id} index={args.index_name} workers={args.workers}",
        flush=True,
    )

    records = []
    failed = []
    t_total = time.perf_counter()

    # Check which ones are already ready in main process to skip quickly
    pending = []
    with services.sessions() as db:
        existing_ready = {
            row[0]: (row[1], row[2])
            for row in db.execute(
                select(Document.title, Document.id, Document.active_version_id)
                .where(
                    Document.tenant_id == tenant_id,
                    Document.deleted.is_(False),
                    Document.active_version_id.is_not(None),
                )
            )
        }
    indexed_versions: set[str] = set()
    if args.resume_index:
        import httpx
        qdrant_url = settings.qdrant_url.rstrip("/")
        with httpx.Client(timeout=15.0) as hclient:
            for fname, (doc_id, ver_id) in existing_ready.items():
                try:
                    resp = hclient.post(
                        f"{qdrant_url}/collections/{args.index_name}/points/count",
                        json={"filter": {"must": [{"key": "version_id", "match": {"value": ver_id}}]}, "exact": True},
                    )
                    if resp.status_code == 200 and resp.json().get("result", {}).get("count", 0) > 0:
                        indexed_versions.add(ver_id)
                except Exception:
                    pass

    for meta in docs_to_ingest:
        fname = Path(meta["path"]).name
        if fname in existing_ready:
            doc_id, ver_id = existing_ready[fname]
            if (not args.force_reindex) or (args.resume_index and ver_id in indexed_versions):
                records.append({
                    "viedoc_id": meta["id"],
                    "domain": meta["domain"],
                    "sub_group": meta["sub_group"],
                    "filename": fname,
                    "pages": meta["pages"],
                    "document_id": doc_id,
                    "version_id": ver_id,
                    "status": "ready",
                    "skipped": True,
                })
                continue
        pending.append(meta)

    print(f"Already ready: {len(records)} PDFs | Pending to ingest: {len(pending)} PDFs ({sum(d['pages'] for d in pending)} pages)", flush=True)

    if pending:
        done_count = len(records)
        with ProcessPoolExecutor(
            max_workers=args.workers,
            initializer=_init_worker,
            initargs=(args.index_name, tenant_id, member_id, str(viedoc_root), args.force_reindex),
        ) as pool:
            futs = {pool.submit(_ingest_one, meta): meta for meta in pending}
            for fut in as_completed(futs):
                meta = futs[fut]
                done_count += 1
                try:
                    rec = fut.result()
                    records.append(rec)
                    print(
                        f"  [{done_count:2}/{len(docs_to_ingest)}] OK {rec['viedoc_id']:16} ({rec['pages']:2}p) -> "
                        f"{rec.get('chunks', 0):3} chunks | parse+ocr={rec.get('parse_ocr_s', 0):5.1f}s "
                        f"emb+idx={rec.get('embed_index_s', 0):5.1f}s total={rec.get('total_s', 0):5.1f}s",
                        flush=True,
                    )
                except Exception as err:
                    failed.append({"viedoc_id": meta["id"], "error": f"{type(err).__name__}: {err}"})
                    print(f"  [{done_count:2}/{len(docs_to_ingest)}] FAIL {meta['id']}: {type(err).__name__}: {err}", flush=True)

    records.sort(key=lambda x: x["viedoc_id"])
    manifest = {
        "tenant_id": tenant_id,
        "tenant_name": args.tenant_name,
        "member_id": member_id,
        "index_name": args.index_name,
        "total_wall_s": round(time.perf_counter() - t_total, 2),
        "ready_count": len(records),
        "failed_count": len(failed),
        "failed": failed,
        "documents": records,
    }
    Path(args.output).write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(
        f"\nIngestion complete: {len(records)} ready, {len(failed)} failed in {manifest['total_wall_s']}s. "
        f"Saved to {args.output}",
        flush=True,
    )


if __name__ == "__main__":
    main()
