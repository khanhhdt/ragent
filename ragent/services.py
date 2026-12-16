from dataclasses import dataclass
from typing import Any

from ragent.config import Settings
from ragent.db import sessions
from ragent.gateway import APIGateway, FakeGateway
from ragent.indexes import BGEEmbedder, E5Embedder, FakeEmbedder, HTTPReranker, OpenVINOBGEEmbedder, Reranker, SearchIndexes
from ragent.rag.retrieval import RAG
from ragent.agent.connectors import build_connectors
from ragent.agent.sandbox import SandboxClient
from ragent.keycloak_admin import KeycloakAdminClient
from ragent.storage import S3Storage


@dataclass
class Services:
    settings: Settings
    sessions: Any
    storage: Any
    indexes: Any
    embedder: Any
    gateway: Any
    rag: RAG | None
    sandbox: Any
    checkpointer: Any = None
    connectors: Any = None
    identity_provider: Any = None


def configure(settings: Settings) -> Services:
    gateway = APIGateway(settings) if settings.llm_mode == "api" else FakeGateway()
    storage = indexes = embedder = rag = None
    if settings.rag_enabled:
        storage = S3Storage(settings)
        if settings.embedder == "fake":
            embedder = FakeEmbedder()
        elif settings.model_backend == "openvino":
            embedder = OpenVINOBGEEmbedder(settings.embedding_model_path, num_requests=settings.openvino_infer_streams)
        else:
            model = BGEEmbedder if settings.embedder == "bge" else E5Embedder
            embedder = model(settings.model_revision, settings.embedding_model_path, settings.model_device)
        indexes = SearchIndexes(settings, embedder.dimension)
        reranker = None
        if settings.reranker_url:
            reranker = HTTPReranker(
                settings.reranker_url,
                settings.reranker_model,
                api_key=settings.reranker_api_key.get_secret_value(),
                timeout_seconds=settings.reranker_timeout_seconds,
            )
        elif settings.reranker_model:
            reranker = Reranker(
                settings.reranker_model, settings.reranker_revision, settings.model_device,
                local_only=settings.deployment == "pilot" or settings.reranker_model.startswith("/"),
                backend=settings.model_backend, num_requests=settings.openvino_infer_streams,
            )
        rag = RAG(indexes, embedder, gateway, settings, reranker)
    sandbox = SandboxClient(settings) if settings.agent_enabled else None
    connectors = build_connectors(settings, sandbox) if settings.agent_enabled else None
    identity_provider = KeycloakAdminClient(settings)
    return Services(
        settings,
        sessions(settings.database_url, pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow),
        storage, indexes, embedder, gateway,
        rag, sandbox, connectors=connectors, identity_provider=identity_provider,
    )
