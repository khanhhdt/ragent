import json
from dataclasses import asdict
from unicodedata import normalize

import httpx
import pytest

from ragent.config import Settings
from ragent.indexes import Chunk, SearchIndexes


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
