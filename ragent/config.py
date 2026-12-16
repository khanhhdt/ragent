from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    deployment: Literal["demo", "pilot"] = "demo"
    feature_profile: Literal["rag", "agent", "combined"] = "combined"
    database_url: str = "postgresql+psycopg://ragent:ragent@localhost:5432/ragent"
    db_pool_size: int = Field(20, ge=1, le=200)
    db_max_overflow: int = Field(30, ge=0, le=200)
    oidc_issuer: str = "http://localhost:8080/realms/ragent"
    oidc_jwks_url: str | None = None
    oidc_audience: str = "ragent-api"
    oidc_groups_claim: str = "groups"
    oidc_group_bindings: dict[str, str] = Field(default_factory=dict)
    keycloak_admin_url: str = ""
    keycloak_realm: str = "ragent"
    keycloak_admin_username: str = ""
    keycloak_admin_password: SecretStr = SecretStr("")
    keycloak_admin_client_id: str = ""
    keycloak_admin_client_secret: SecretStr = SecretStr("")
    keycloak_timeout_seconds: float = Field(10.0, gt=0)
    s3_url: str = "http://localhost:8333"
    s3_access_key: str = "ragent"
    s3_secret_key: SecretStr = SecretStr("local-object-storage-key")
    s3_bucket: str = "ragent"
    qdrant_url: str = "http://localhost:6333"
    qdrant_timeout_seconds: float = Field(30.0, gt=0)
    index_write_batch_size: int = Field(128, ge=1)
    index_name: str = "ragent_hybrid_chunks_v2"
    embedder: Literal["e5", "bge", "fake"] = "e5"
    model_revision: str = "fd1525a9fd15316a2d503bf26ab031a61d056e98"
    embedding_model_path: str | None = None
    model_backend: Literal["torch", "openvino"] = "torch"
    model_device: str = "cpu"
    enable_reranker: bool = False
    reranker_model: str = ""
    reranker_revision: str | None = None
    reranker_url: str = ""
    reranker_api_key: SecretStr = SecretStr("")
    reranker_timeout_seconds: float = Field(15.0, gt=0)
    ocr_enabled: bool = True
    pdf_ocr_min_chars: int = Field(30, ge=0)
    chunk_max_tokens: int = Field(256, ge=64, le=2048)
    table_mode: Literal["fast", "accurate"] = "fast"
    pdf_page_batch_size: int = Field(30, ge=1)
    max_upload_bytes: int = Field(20 * 1024 * 1024, gt=0)
    max_pages: int = Field(250, gt=0)
    max_acl_versions: int = Field(10_000, ge=1, le=65_536)
    retrieval_candidate_limit: int = Field(30, ge=1, le=200)
    rerank_top_n: int = Field(20, ge=1, le=100)
    rerank_min_score: float | None = None
    max_chunks_per_document: int = Field(4, ge=1, le=8)
    context_neighbor_window: int = Field(1, ge=0, le=2)
    query_embed_cache_size: int = Field(512, ge=0, le=10_000)
    enable_chitchat_router: bool = True
    chitchat_router_threshold: float = Field(0.78, ge=0.5, le=1.0)
    openvino_infer_streams: int = Field(2, ge=1, le=16)
    upload_limit_per_minute: int = Field(30, gt=0)
    chat_limit_per_minute: int = Field(30, gt=0)
    agent_limit_per_minute: int = Field(20, gt=0)
    rate_limit_backend: Literal["db", "memory"] = "db"

    llm_mode: Literal["fake", "api"] = "fake"
    llm_boundary: Literal["internal", "external"] = "external"
    llm_enable_thinking: bool | None = None
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_timeout_seconds: float = Field(45.0, gt=0)
    llm_first_token_timeout_seconds: float = Field(15.0, gt=0)
    llm_input_usd_per_million: float = Field(0, ge=0)
    llm_output_usd_per_million: float = Field(0, ge=0)
    sandbox_url: str = "http://localhost:8001"
    sandbox_token: SecretStr = SecretStr("local-sandbox-token")
    erp_connector_url: str = ""
    erp_connector_token: SecretStr = SecretStr("")
    itsm_connector_url: str = ""
    itsm_connector_token: SecretStr = SecretStr("")
    hrm_connector_url: str = ""
    hrm_connector_token: SecretStr = SecretStr("")
    iam_connector_url: str = ""
    iam_connector_token: SecretStr = SecretStr("")
    agent_webhook_url: str = ""
    agent_webhook_secret: SecretStr = SecretStr("")
    agent_sla_warning_seconds: int = Field(7200, ge=60)
    enabled_workflows: list[str] = Field(default_factory=lambda: [
        "purchase",
        "it-ticket",
        "expense-claim",
        "leave-request",
        "access-request",
        "document-publish",
        "onboarding",
        "vendor-contract",
    ])
    worker_kinds: list[str] = Field(default_factory=list)
    worker_concurrency: int = Field(1, ge=1, le=16)
    approval_ttl_seconds: int = Field(86_400, gt=0)
    agent_auto_approve_max_cents: int = Field(0, ge=0)
    agent_escalation_threshold_cents: int = Field(0, ge=0)
    housekeeping_interval_seconds: int = Field(300, ge=10)
    checkpoint_retention_days: int = Field(30, ge=1)
    job_lease_seconds: int = Field(180, gt=0)
    job_heartbeat_seconds: float = Field(45.0, gt=0)
    eval_dataset_dir: str = "/app/evaluation"
    otel_endpoint: str = ""

    @property
    def rag_enabled(self) -> bool:
        return self.feature_profile != "agent"

    @property
    def agent_enabled(self) -> bool:
        return self.feature_profile != "rag"

    @property
    def uses_external_llm(self) -> bool:
        return self.llm_mode == "api" and self.llm_boundary == "external"

    @model_validator(mode="after")
    def validate_api_provider(self):
        known_job_kinds = {"ingest", "delete", "evaluate", "purchase", "workflow"}
        if unknown := set(self.worker_kinds) - known_job_kinds:
            raise ValueError(f"Unknown WORKER_KINDS: {sorted(unknown)}")
        if self.llm_mode == "api" and not self.llm_model:
            raise ValueError("LLM_MODEL is required when LLM_MODE=api")
        if self.enable_reranker and not self.reranker_model and not self.reranker_url:
            raise ValueError("RERANKER_MODEL or RERANKER_URL is required when ENABLE_RERANKER=true")
        if self.rag_enabled and self.model_backend == "openvino":
            if self.model_device != "cpu" or self.embedder != "bge" or not self.embedding_model_path:
                raise ValueError("OpenVINO requires CPU and a local BGE-M3 artifact")
            if self.reranker_model and not self.reranker_url and not self.reranker_model.startswith("/"):
                raise ValueError("OpenVINO reranking requires an absolute local RERANKER_MODEL path")
        if self.deployment == "pilot":
            if self.llm_mode != "api" or self.llm_boundary != "internal":
                raise ValueError("Pilot requires a trusted internal model endpoint")
            if urlsplit(self.llm_base_url).hostname != "llm-tunnel":
                raise ValueError("Pilot model traffic must use the dedicated llm-tunnel service")
            if not self.oidc_issuer.startswith("https://") or not self.oidc_group_bindings:
                raise ValueError("Pilot requires an HTTPS OIDC issuer and group bindings")
            if self.oidc_jwks_url and not self.oidc_jwks_url.startswith("https://"):
                raise ValueError("Pilot requires HTTPS for a custom JWKS URL")
            if self.rag_enabled and (self.embedder != "bge" or not self.embedding_model_path):
                raise ValueError("Pilot RAG requires a local BGE-M3 artifact")
            if self.rag_enabled and self.s3_secret_key.get_secret_value() in {"", "local-object-storage-key"}:
                raise ValueError("Pilot RAG requires a non-demo S3 credential")
            if self.agent_enabled and self.sandbox_token.get_secret_value() in {"", "local-sandbox-token"}:
                raise ValueError("Pilot Agent requires a non-demo sandbox credential")
        return self
