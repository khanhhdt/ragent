"""Reconcile PostgreSQL, S3 object storage, and Qdrant to prune stale jobs and orphaned data."""
import argparse
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, delete, func, or_, select

from ragent.config import Settings
from ragent.ingestion.documents import chunks_cache_key
from ragent.models import Document, DocumentVersion, Job, utc_time, utcnow
from ragent.services import configure

logger = logging.getLogger("ragent")


@dataclass
class GCReport:
    pruned_jobs: int
    pruned_s3_objects: int
    pruned_qdrant_versions: int
    dry_run: bool


def reconcile_and_prune(
    services,
    *,
    dry_run: bool = False,
    job_retention_days: int = 30,
    orphan_grace_hours: int = 24,
) -> GCReport:
    now = utcnow()
    job_cutoff = now - timedelta(days=max(0, job_retention_days))
    s3_cutoff = now - timedelta(hours=max(0, orphan_grace_hours))

    # Step 1: Prune old terminal jobs and snapshot authoritative live references from PostgreSQL.
    with services.sessions.begin() as db:
        job_filter = and_(
            Job.status.in_(("succeeded", "failed")),
            Job.available_at < job_cutoff,
        )
        if dry_run:
            pruned_jobs = db.scalar(select(func.count()).select_from(Job).where(job_filter)) or 0
        else:
            pruned_jobs = db.execute(delete(Job).where(job_filter)).rowcount or 0

        live_object_keys = list(
            db.scalars(select(DocumentVersion.object_key).where(DocumentVersion.status != "deleted"))
        )
        live_s3_keys: set[str] = set()
        for key in live_object_keys:
            live_s3_keys.add(key)
            live_s3_keys.add(chunks_cache_key(key))

        valid_qdrant_versions = set(
            db.execute(
                select(Document.tenant_id, DocumentVersion.id)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(
                    Document.deleted.is_(False),
                    or_(
                        and_(Document.active_version_id == DocumentVersion.id, DocumentVersion.status == "ready"),
                        DocumentVersion.status.in_(("queued", "processing")),
                    ),
                )
            ).all()
        )

    # Step 2: Reconcile orphan S3 objects older than the safety grace period.
    pruned_s3_objects = 0
    if services.storage is not None:
        orphan_keys = [
            key
            for key, modified in services.storage.list_objects()
            if key not in live_s3_keys and utc_time(modified) < s3_cutoff
        ]
        pruned_s3_objects = len(orphan_keys)
        if not dry_run:
            for key in orphan_keys:
                services.storage.delete(key)

    # Step 3: Reconcile orphan Qdrant version vectors not referenced by any active/in-flight version.
    pruned_qdrant_versions = 0
    if services.indexes is not None:
        orphans_by_tenant: dict[str, list[str]] = defaultdict(list)
        for tenant_id, version_id in services.indexes.list_versions():
            if (tenant_id, version_id) not in valid_qdrant_versions:
                orphans_by_tenant[tenant_id].append(version_id)
                pruned_qdrant_versions += 1
        if not dry_run:
            for tenant_id, version_ids in orphans_by_tenant.items():
                for offset in range(0, len(version_ids), 500):
                    services.indexes.delete(tenant_id, version_ids[offset:offset + 500])

    report = GCReport(
        pruned_jobs=pruned_jobs,
        pruned_s3_objects=pruned_s3_objects,
        pruned_qdrant_versions=pruned_qdrant_versions,
        dry_run=dry_run,
    )
    logger.info(
        "gc_completed dry_run=%s pruned_jobs=%s pruned_s3_objects=%s pruned_qdrant_versions=%s",
        report.dry_run, report.pruned_jobs, report.pruned_s3_objects, report.pruned_qdrant_versions,
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Report counts without deleting data")
    parser.add_argument("--job-retention-days", type=int, default=30, help="Days to keep terminal job rows")
    parser.add_argument("--orphan-grace-hours", type=int, default=24, help="Minimum age in hours before deleting orphan S3 objects")
    args = parser.parse_args()
    report = reconcile_and_prune(
        configure(Settings()),
        dry_run=args.dry_run,
        job_retention_days=args.job_retention_days,
        orphan_grace_hours=args.orphan_grace_hours,
    )
    print(
        f"GC ({'dry-run' if report.dry_run else 'applied'}): "
        f"jobs={report.pruned_jobs}, s3_objects={report.pruned_s3_objects}, qdrant_versions={report.pruned_qdrant_versions}"
    )


if __name__ == "__main__":
    main()
