"""Rebuild a fresh derived index from PostgreSQL metadata and backed-up objects."""
from sqlalchemy import select

from ragent.config import Settings
from ragent.ingestion.documents import extract_chunks
from ragent.models import Document, DocumentVersion
from ragent.services import configure


def rebuild(services) -> int:
    services.indexes.provision()
    with services.sessions() as db:
        sources = db.execute(
            select(DocumentVersion, Document.tenant_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .where(Document.deleted.is_(False), DocumentVersion.status == "ready")
            .order_by(DocumentVersion.id)
            .execution_options(yield_per=10)
        )
        count = 0
        for version, tenant_id in sources:
            chunks = extract_chunks(
                services.storage.read(version.object_key), version.filename, tenant_id, version.id,
                services.settings,
            )
            for offset in range(0, len(chunks), 64):
                batch = chunks[offset:offset + 64]
                services.indexes.write(batch, services.embedder.passages([chunk.text for chunk in batch]))
            count += 1
    return count


def main():
    services = configure(Settings())
    count = rebuild(services)
    print(f"Indexed {count} ready versions into {services.settings.index_name}")


if __name__ == "__main__":
    main()
