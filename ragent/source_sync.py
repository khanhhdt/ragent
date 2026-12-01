"""CLI for synchronizing a document source snapshot."""

from ragent.ingestion.source_sync import SourceEntry, SourceManifest, main, synchronize

__all__ = ["SourceEntry", "SourceManifest", "main", "synchronize"]

if __name__ == "__main__":
    main()
