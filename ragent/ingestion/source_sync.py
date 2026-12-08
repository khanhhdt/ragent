"""Synchronize a complete, monotonically versioned directory manifest."""
import argparse
from datetime import date
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, select

from ragent.config import Settings
from ragent.contracts import Category, Department, Tag
from ragent.ingestion.documents import upload_metadata
from ragent.ingestion.persistence import retire_document, save_document, set_document_metadata
from ragent.models import Document, DocumentGrant, DocumentSource, Member, SourceDocument, Tenant
from ragent.services import configure


class SourceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=255)
    path: str
    departments: list[Department] = Field(default_factory=list, max_length=100)
    members: list[UUID] = Field(default_factory=list, max_length=100)
    category: Category | None = None
    tags: list[Tag] = Field(default_factory=list, max_length=50)
    effective_date: date | None = None


class SourceManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)
    entries: list[SourceEntry]

    @model_validator(mode="after")
    def unique_entries(self):
        if len(self.entries) != len({entry.id for entry in self.entries}):
            raise ValueError("Manifest contains duplicate source IDs")
        return self


def synchronize(services, tenant_id, owner_id, source_id, root: Path, manifest: SourceManifest):
    if not services.settings.rag_enabled:
        raise ValueError("Source synchronization requires RAG")
    if not source_id or len(source_id) > 64:
        raise ValueError("Invalid source ID")
    root = root.resolve(strict=True)
    with services.sessions.begin() as db:
        # Serialize source snapshots, including the first synchronization.
        tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        owner = db.get(Member, owner_id)
        if not tenant or not owner or owner.tenant_id != tenant_id or not owner.active or owner.role != "admin":
            raise ValueError("Source owner must be an active tenant admin")
        source = db.get(DocumentSource, (tenant_id, source_id))
        if source and manifest.revision <= source.revision:
            return False

        members = list(db.scalars(select(Member).where(Member.tenant_id == tenant_id, Member.active.is_(True))))
        allowed_members = {member.id for member in members}
        allowed_departments = {member.department for member in members}
        prepared = []
        for entry in manifest.entries:
            relative = Path(entry.path)
            path = (root / relative).resolve(strict=True)
            if relative.is_absolute() or not path.is_relative_to(root) or not path.is_file():
                raise ValueError("Manifest file lies outside the source directory")
            member_ids = {str(member) for member in entry.members}
            if member_ids - allowed_members or set(entry.departments) - allowed_departments:
                raise ValueError("Source grant must belong to this tenant")
            prepared.append((entry, path, member_ids))

        previous = {item.external_id: item for item in db.scalars(select(SourceDocument).where(
            SourceDocument.tenant_id == tenant_id, SourceDocument.source_id == source_id,
        ))}
        for entry, path, member_ids in prepared:
            record = previous.pop(entry.id, None)
            doc = db.scalar(select(Document).where(Document.id == record.document_id).with_for_update()) if record else None
            with path.open("rb") as stream:
                content = stream.read(services.settings.max_upload_bytes + 1)
            filename, media_type, checksum = upload_metadata(
                path.name, content, services.settings.max_upload_bytes,
            )
            doc, _ = save_document(db, services, owner, filename, media_type, checksum, content, doc)
            doc.title = filename
            set_document_metadata(
                db, doc, category=entry.category, tags=entry.tags, effective_date=entry.effective_date,
            )
            if record is None:
                db.add(SourceDocument(
                    tenant_id=tenant_id, source_id=source_id, external_id=entry.id, document_id=doc.id,
                ))
            db.execute(delete(DocumentGrant).where(DocumentGrant.document_id == doc.id))
            for kind, values in (("member", member_ids), ("department", set(entry.departments))):
                db.add_all(DocumentGrant(document_id=doc.id, kind=kind, grantee=value) for value in values)

        for record in previous.values():
            doc = db.scalar(select(Document).where(Document.id == record.document_id).with_for_update())
            retire_document(db, doc)
            db.delete(record)
        if source:
            source.revision = manifest.revision
        else:
            db.add(DocumentSource(tenant_id=tenant_id, source_id=source_id, revision=manifest.revision))
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", type=UUID, required=True)
    parser.add_argument("--owner", type=UUID, required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    manifest = SourceManifest.model_validate_json(args.manifest.read_bytes())
    changed = synchronize(
        configure(Settings()), str(args.tenant), str(args.owner), args.source, args.root, manifest,
    )
    print(f"Source revision {manifest.revision}: {'applied' if changed else 'already superseded'}")


if __name__ == "__main__":
    main()
