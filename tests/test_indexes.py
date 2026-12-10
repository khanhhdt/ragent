import json
from dataclasses import asdict
from unicodedata import normalize

import httpx
import pytest

from ragent.config import Settings
from ragent.indexes import Chunk, HTTPReranker, SearchIndexes


def test_qdrant_shares_points_and_acl_between_dense_and_bm25():
    chunk = Chunk("point", "tenant", "version", "Thời hạn bảo hành ZX-204", None)
    document = {
        "model": "qdrant/bm25", "text": chunk.text,
        "options": {"language": "none", "tokenizer": "word"},
    }
    vector = [1.0, 0.0]
    filters = {"must": [
        {"key": "tenant_id", "match": {"value": "tenant"}},
        {"key": "version_id", "match": {"any": ["version"]}},
    ]}
    indexes = SearchIndexes(Settings(), len(vector))
    requests = []

    def respond(request):
        requests.append((request.method, request.url.path.removeprefix(indexes.collection), json.loads(request.content)))
        return httpx.Response(200, json={"result": {"points": [{"payload": asdict(chunk)}]}})

    with httpx.Client(base_url="http://qdrant", transport=httpx.MockTransport(respond)) as client:
        indexes.vectors = client
        indexes.write([chunk], [vector])
        assert indexes.vector("tenant", ["version"], vector, 5) == [chunk]
        assert indexes.keyword("tenant", ["version"], normalize("NFD", chunk.text), 5) == [chunk]
        indexes.delete("tenant", ["version"])

    common = {"filter": filters, "limit": 5, "with_payload": True}
    assert requests == [
        ("PUT", "/points", {"points": [
            {"id": "point", "vector": {"dense": vector, "bm25": document}, "payload": asdict(chunk)},
        ]}),
        ("POST", "/points/query", {"query": vector, "using": "dense", **common}),
        ("POST", "/points/query", {"query": document, "using": "bm25", **common}),
        ("POST", "/points/delete", {"filter": filters}),
    ]


def test_qdrant_provision_rejects_legacy_dense_only_collection():
    indexes = SearchIndexes(Settings(), 2)

    def respond(request):
        assert request.method == "GET"
        return httpx.Response(200, json={"result": {"config": {"params": {
            "vectors": {"size": 2, "distance": "Cosine"},
        }}}})

    with httpx.Client(base_url="http://qdrant", transport=httpx.MockTransport(respond)) as client:
        indexes.vectors = client
        with pytest.raises(RuntimeError, match="Reindex with a new INDEX_NAME"):
            indexes.provision()


def test_http_reranker_supports_vllm_and_tei_formats():
    chunks = [
        Chunk("c1", "t", "v", "Banana bread recipe.", 1),
        Chunk("c2", "t", "v", "Apple fiscal 2025 net sales were $416,161 million.", 2),
    ]

    # 1. vLLM /v1/rerank format
    seen = {}

    def respond_vllm(request: httpx.Request):
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "results": [
                {"index": 1, "relevance_score": 6.42},
                {"index": 0, "relevance_score": -4.15},
            ],
        })

    reranker = HTTPReranker("http://gpu:8082/v1/rerank", "BAAI/bge-reranker-v2-m3", api_key="vllm-local")
    reranker.client = httpx.Client(headers=reranker.client.headers, transport=httpx.MockTransport(respond_vllm))
    scored = reranker.rank_with_scores("Apple 2025 net sales", chunks)
    assert seen["auth"] == "Bearer vllm-local"
    assert seen["body"]["model"] == "BAAI/bge-reranker-v2-m3"
    assert len(seen["body"]["documents"]) == 2
    assert [c.id for c, _ in scored] == ["c2", "c1"]
    assert scored[0][1] == pytest.approx(6.42)

    # 2. Settings validator allows OpenVINO embedder + remote HTTP reranker
    cfg = Settings(
        embedder="bge",
        model_backend="openvino",
        model_device="cpu",
        embedding_model_path="/models/bge-m3-int8-ov",
        enable_reranker=True,
        reranker_url="http://gpu:8082/v1/rerank",
        reranker_model="BAAI/bge-reranker-v2-m3",
    )
    assert cfg.reranker_url == "http://gpu:8082/v1/rerank"
