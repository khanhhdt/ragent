from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str = "postgresql+psycopg://ragent:ragent@localhost:5432/ragent"
    oidc_issuer: str = "http://localhost:8080/realms/ragent"
    oidc_jwks_url: str | None = None
    oidc_audience: str = "ragent-api"
    s3_url: str = "http://localhost:8333"
    s3_access_key: str = "ragent"
    s3_secret_key: SecretStr = SecretStr("local-object-storage-key")
    s3_bucket: str = "ragent"
    qdrant_url: str = "http://localhost:6333"
    opensearch_url: str = "http://localhost:9200"
    index_name: str = "ragent_chunks_v1"
    embedder: Literal["e5", "fake"] = "e5"
    model_revision: str = "fd1525a9fd15316a2d503bf26ab031a61d056e98"
    enable_reranker: bool = False
    reranker_model: str = ""
    reranker_revision: str | None = None
    ocr_enabled: bool = True
    max_upload_bytes: int = Field(20 * 1024 * 1024, gt=0)
    max_pages: int = Field(250, gt=0)
    max_acl_versions: int = Field(10_000, ge=1, le=65_536)
    upload_limit_per_minute: int = Field(30, gt=0)
    chat_limit_per_minute: int = Field(30, gt=0)

    llm_mode: Literal["fake", "api"] = "fake"
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_timeout_seconds: float = Field(20.0, gt=0)
    llm_input_usd_per_million: float = Field(0, ge=0)
    llm_output_usd_per_million: float = Field(0, ge=0)
    sandbox_url: str = "http://localhost:8001"
    sandbox_token: SecretStr = SecretStr("local-sandbox-token")
    eval_dataset_dir: str = "/app/evaluation"
    otel_endpoint: str = ""

    @model_validator(mode="after")
    def validate_api_provider(self):
        if self.llm_mode == "api" and not self.llm_model:
            raise ValueError("LLM_MODEL is required when LLM_MODE=api")
        if self.enable_reranker and not self.reranker_model:
            raise ValueError("RERANKER_MODEL is required when ENABLE_RERANKER=true")
        return self
