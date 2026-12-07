from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from ragent.api import create_app
from ragent.bootstrap import demo_id, seed
from ragent.config import Settings
from ragent.db import sessions
from ragent.gateway import FakeGateway
from ragent.indexes import FakeEmbedder
from ragent.jobs import process_one
from ragent.models import Base
from ragent.rag.retrieval import RAG
from ragent.agent.sandbox import SandboxClient, create_app as sandbox_app
from ragent.services import Services
from ragent.storage import LocalStorage


class MemoryIndexes:
    def __init__(self):
        self.by_vector = {}
        self.by_keyword = {}
        self.calls = []
        self.write_waits = []
        self.fail_write = False

    def provision(self):
        pass

    def write(self, chunks, vectors, *, wait: bool = True):
        self.write_waits.append(wait)
        self.by_vector.update((chunk.id, chunk) for chunk in chunks)
        self.by_keyword.update((chunk.id, chunk) for chunk in chunks)
        if self.fail_write:
            raise RuntimeError("index unavailable")

    def delete(self, tenant, versions):
        for index in (self.by_vector, self.by_keyword):
            for key, chunk in list(index.items()):
                if chunk.tenant_id == tenant and chunk.version_id in versions:
                    del index[key]

    def list_versions(self) -> set[tuple[str, str]]:
        return {
            (chunk.tenant_id, chunk.version_id)
            for index in (self.by_vector, self.by_keyword)
            for chunk in index.values()
        }

    def vector(self, tenant, versions, vector, limit):
        return self.filtered(self.by_vector, "vector", tenant, versions, limit)

    def keyword(self, tenant, versions, query, limit):
        return self.filtered(self.by_keyword, "keyword", tenant, versions, limit)

    def filtered(self, index, name, tenant, versions, limit):
        self.calls.append((name, tenant, set(versions)))
        return [
            chunk for chunk in index.values() if chunk.tenant_id == tenant and chunk.version_id in versions
        ][:limit]

    def fetch_neighbors(self, tenant: str, targets: list[tuple[str, int]]):
        wanted = set(targets)
        return [
            chunk for chunk in self.by_vector.values()
            if chunk.tenant_id == tenant and (chunk.version_id, chunk.chunk_index) in wanted
        ]


@pytest.fixture(autouse=True)
def ignore_local_deployment_settings(monkeypatch):
    monkeypatch.setitem(Settings.model_config, "env_file", None)


@pytest.fixture
def env(tmp_path, monkeypatch, tokenizer_path):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'app.db'}", embedder="fake", ocr_enabled=False,
        embedding_model_path=tokenizer_path,
        eval_dataset_dir="evaluation", llm_mode="fake", chat_limit_per_minute=100,
    )
    store = sessions(settings.database_url)
    business = sessions(f"sqlite:///{tmp_path / 'business.db'}")
    Base.metadata.create_all(store.kw["bind"])
    Base.metadata.create_all(business.kw["bind"])
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    monkeypatch.setattr("ragent.security.jwks", lambda _url: SimpleNamespace(
        get_signing_key_from_jwt=lambda _token: SimpleNamespace(key=key.public_key())
    ))

    def header(name, **overrides):
        now = datetime.now(timezone.utc)
        claims = {
            "sub": demo_id("subject", name),
            "iss": settings.oidc_issuer,
            "aud": settings.oidc_audience,
            "iat": now,
            "exp": now + timedelta(minutes=5),
        }
        claims.update(overrides)
        token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "test"})
        return {"Authorization": f"Bearer {token}"}

    embedder, gateway, indexes = FakeEmbedder(), FakeGateway(), MemoryIndexes()
    sandbox = SandboxClient(settings)
    sandbox.http = TestClient(sandbox_app(settings, business), headers={
        "X-Sandbox-Token": settings.sandbox_token.get_secret_value(),
    })
    services = Services(
        settings, store, LocalStorage(tmp_path / "objects"), indexes, embedder, gateway,
        RAG(indexes, embedder, gateway, settings), sandbox, InMemorySaver(),
    )
    seed(settings, services, external_llm=False)
    with TestClient(create_app(settings, services)) as client:
        yield SimpleNamespace(
            client=client, services=services, db=store, business=business,
            auth=header, process=lambda: process_one(services),
        )
    services.rag.threads.shutdown()


@pytest.fixture(scope="session")
def tokenizer_path(tmp_path_factory):
    from tokenizers import Tokenizer
    from tokenizers.models import WordLevel
    from tokenizers.pre_tokenizers import Whitespace
    from transformers import PreTrainedTokenizerFast

    tokenizer = Tokenizer(WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = Whitespace()
    path = tmp_path_factory.mktemp("chunk-tokenizer")
    PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="[UNK]").save_pretrained(path)
    return str(path)
