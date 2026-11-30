from dataclasses import dataclass
from typing import Any

from ragent.config import Settings
from ragent.db import sessions
from ragent.gateway import APIGateway, FakeGateway
from ragent.indexes import E5Embedder, FakeEmbedder, Reranker, SearchIndexes
from ragent.retrieval import RAG
from ragent.sandbox import SandboxClient
from ragent.storage import S3Storage


@dataclass
class Services:
    settings: Settings
    sessions: Any
    storage: Any
    indexes: Any
    embedder: Any
    gateway: Any
    rag: RAG
    sandbox: Any
    checkpointer: Any = None


def configure(settings: Settings) -> Services:
    storage = S3Storage(settings)
    embedder = E5Embedder(settings.model_revision) if settings.embedder == "e5" else FakeEmbedder()
    indexes = SearchIndexes(settings, embedder.dimension)
    gateway = APIGateway(settings) if settings.llm_mode == "api" else FakeGateway()
    reranker = Reranker(settings.reranker_model, settings.reranker_revision) if settings.reranker_model else None
    return Services(
        settings, sessions(settings.database_url), storage, indexes, embedder, gateway,
        RAG(indexes, embedder, gateway, settings, reranker), SandboxClient(settings),
    )
