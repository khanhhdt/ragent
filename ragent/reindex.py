"""CLI for rebuilding the document index."""

from ragent.ingestion.reindex import main, rebuild

__all__ = ["main", "rebuild"]

if __name__ == "__main__":
    main()
