"""Promote the 50 evaluated VieDocBench PDFs (docling-hybrid-v2) into the live Tenant `alpha` Document Library.

Copies each PDF to S3 under Tenant `alpha`, creates Document / DocumentVersion / DocumentTag / DocumentGrant
records (visible to all `ops` and `finance` department members + admins), and transfers the pre-computed
dense+sparse Qdrant points directly from `ragent_viedocbench_tesseract_v2` into the active library collection
with remapped `id`, `tenant_id`, and `version_id` (zero redundant OCR/embedding).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx
from sqlalchemy import select

from ragent.config import Settings
from ragent.contracts import normalize_category, normalize_tags
from ragent.indexes import Chunk
from ragent.ingestion.documents import _parse_fingerprint, chunks_cache_key
from ragent.models import Document, DocumentGrant, DocumentTag, DocumentVersion, Member, Tenant, new_id, utcnow
from ragent.services import configure


def scroll_version_points(client: httpx.Client, qdrant_url: str, collection: str, version_id: str) -> list[dict]:
    points: list[dict] = []
    offset = None
    while True:
        body: dict = {
            "filter": {"must": [{"key": "version_id", "match": {"value": version_id}}]},
            "limit": 256,
            "with_payload": True,
            "with_vector": True,
        }
        if offset is not None:
            body["offset"] = offset
        resp = client.post(f"{qdrant_url}/collections/{collection}/points/scroll", json=body)
        resp.raise_for_status()
        res = resp.json()["result"]
        batch = res.get("points") or []
        points.extend(batch)
        offset = res.get("next_page_offset")
        if offset is None or not batch:
            break
    points.sort(key=lambda p: (p["payload"].get("chunk_index", 0), p["id"]))
    return points


def upsert_points(client: httpx.Client, qdrant_url: str, collection: str, points: list[dict], batch_size: int = 64) -> None:
    for start in range(0, len(points), batch_size):
        batch = points[start : start + batch_size]
        wait = "true" if start + batch_size >= len(points) else "false"
        resp = client.put(
            f"{qdrant_url}/collections/{collection}/points?wait={wait}",
            json={"points": batch},
        )
        resp.raise_for_status()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=Path("/work/artifacts/viedocbench/ingested_corpus_50_v2.json"))
    parser.add_argument("--docs-meta", type=Path, default=Path("/work/artifacts/viedocbench/documents.json"))
    parser.add_argument("--viedoc-root", type=Path, default=Path("/work/artifacts/viedocbench"))
    parser.add_argument("--source-collection", default="ragent_viedocbench_tesseract_v2")
    parser.add_argument("--target-collection", default="ragent_bizdocbench_docling_hybrid_ready46_v1")
    parser.add_argument("--target-tenant", default="alpha")
    parser.add_argument("--owner-role", default="operator")
    parser.add_argument("--grant-departments", default="ops,finance")
    args = parser.parse_args()

    settings = Settings(index_name=args.target_collection)
    services = configure(settings)
    qdrant_url = settings.qdrant_url.rstrip("/")

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    meta_by_id = {d["id"]: d for d in json.loads(args.docs_meta.read_text(encoding="utf-8"))}
    grant_depts = [d.strip() for d in args.grant_departments.split(",") if d.strip()]
    fingerprint = _parse_fingerprint(settings)

    with services.sessions() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.name == args.target_tenant))
        if tenant is None:
            raise SystemExit(f"Target tenant {args.target_tenant!r} not found")
        owner = db.scalar(
            select(Member).where(Member.tenant_id == tenant.id, Member.role == args.owner_role, Member.active.is_(True))
        )
        if owner is None:
            owner = db.scalar(select(Member).where(Member.tenant_id == tenant.id, Member.active.is_(True)))
        if owner is None:
            raise SystemExit(f"No active member found in tenant {args.target_tenant!r}")
        target_tenant_id = tenant.id
        owner_id = owner.id
        owner_name = owner.display_name or owner.subject

    print(
        f"Promoting {len(manifest['documents'])} VieDocBench PDFs -> tenant={args.target_tenant} ({target_tenant_id}), "
        f"owner={owner_name} ({owner_id}), grants={grant_depts}, "
        f"{args.source_collection} -> {args.target_collection}",
        flush=True,
    )

    promoted = 0
    skipped = 0
    total_points_copied = 0

    with httpx.Client(timeout=60.0) as client:
        for idx, rec in enumerate(manifest["documents"], 1):
            viedoc_id = rec["viedoc_id"]
            meta = meta_by_id[viedoc_id]
            pdf_path = args.viedoc_root / meta["path"]
            content = pdf_path.read_bytes()
            checksum = hashlib.sha256(content).hexdigest()
            filename = pdf_path.name
            old_version_id = rec["version_id"]
            tags = sorted({*meta.get("subsets", []), meta["sub_group"], "pdf_scan", "viedocbench"})

            with services.sessions.begin() as db:
                doc = db.scalar(
                    select(Document).where(
                        Document.tenant_id == target_tenant_id,
                        Document.title == filename,
                        Document.deleted.is_(False),
                    )
                )
                now = utcnow()
                if doc is None:
                    doc = Document(
                        tenant_id=target_tenant_id,
                        owner_id=owner_id,
                        title=filename,
                        category=normalize_category(meta["domain"]),
                        created_at=now,
                        updated_at=now,
                    )
                    db.add(doc)
                    db.flush()

                existing_tags = set(db.scalars(select(DocumentTag.tag).where(DocumentTag.document_id == doc.id)))
                for tag in normalize_tags(tags):
                    if tag not in existing_tags:
                        db.add(DocumentTag(document_id=doc.id, tag=tag))

                existing_grants = {
                    (g.kind, g.grantee)
                    for g in db.scalars(select(DocumentGrant).where(DocumentGrant.document_id == doc.id))
                }
                for dept in grant_depts:
                    if ("department", dept) not in existing_grants:
                        db.add(DocumentGrant(document_id=doc.id, kind="department", grantee=dept))

                version = db.scalar(
                    select(DocumentVersion).where(
                        DocumentVersion.document_id == doc.id,
                        DocumentVersion.content_hash == checksum,
                    )
                )
                if version is not None and version.status == "ready" and doc.active_version_id == version.id:
                    skipped += 1
                    continue

                if version is None:
                    new_version_id = new_id()
                    object_key = f"{target_tenant_id}/{doc.id}/{new_version_id}"
                    services.storage.put(object_key, content, "application/pdf")
                    version = DocumentVersion(
                        id=new_version_id,
                        document_id=doc.id,
                        filename=filename,
                        content_hash=checksum,
                        media_type="application/pdf",
                        object_key=object_key,
                        status="processing",
                    )
                    db.add(version)
                    doc.latest_version_id = new_version_id
                else:
                    new_version_id = version.id
                    object_key = version.object_key
                doc_id = doc.id

            src_points = scroll_version_points(client, qdrant_url, args.source_collection, old_version_id)
            if not src_points:
                raise RuntimeError(f"No Qdrant points found for {filename} (version={old_version_id}) in {args.source_collection}")

            remapped_points: list[dict] = []
            chunks_for_cache: list[dict] = []
            for c_idx, pt in enumerate(src_points):
                payload = dict(pt["payload"])
                chunk_index = payload.get("chunk_index", c_idx)
                new_point_id = str(uuid5(NAMESPACE_URL, f"ragent:{new_version_id}:{chunk_index}"))
                payload["id"] = new_point_id
                payload["tenant_id"] = target_tenant_id
                payload["version_id"] = new_version_id
                payload["chunk_index"] = chunk_index
                payload.setdefault("title", filename)
                remapped_points.append({
                    "id": new_point_id,
                    "vector": pt["vector"],
                    "payload": payload,
                })
                chunks_for_cache.append(asdict(Chunk.from_payload(payload)))

            upsert_points(client, qdrant_url, args.target_collection, remapped_points)

            # Write parsed chunks cache to S3 so future reindexes skip OCR.
            cache_payload = json.dumps({"fingerprint": fingerprint, "chunks": chunks_for_cache}).encode("utf-8")
            services.storage.put(chunks_cache_key(object_key), cache_payload, "application/json")

            with services.sessions.begin() as db:
                doc = db.get(Document, doc_id)
                ver = db.get(DocumentVersion, new_version_id)
                ver.status = "ready"
                doc.active_version_id = new_version_id
                doc.updated_at = utcnow()

            promoted += 1
            total_points_copied += len(remapped_points)
            if idx % 10 == 0 or idx == len(manifest["documents"]):
                print(f"  [{idx:2d}/50] promoted={promoted} skipped={skipped} points_copied={total_points_copied}", flush=True)

    col_info = httpx.get(f"{qdrant_url}/collections/{args.target_collection}", timeout=15.0).json()["result"]
    print(
        f"\nDone! promoted={promoted}, skipped={skipped}, points_copied={total_points_copied}. "
        f"Target collection {args.target_collection} now has {col_info['points_count']} total points.",
        flush=True,
    )


if __name__ == "__main__":
    main()
