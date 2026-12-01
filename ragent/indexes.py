import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from functools import cached_property

import httpx

from ragent.config import Settings
from ragent.openvino_model import OpenVINOModel


@dataclass
class Chunk:
    id: str
    tenant_id: str
    version_id: str
    text: str
    page: int | None


class E5Embedder:
    dimension = 384
    model_id = "intfloat/multilingual-e5-small"
    query_prefix = "query: "
    passage_prefix = "passage: "

    def __init__(self, revision: str, path: str | None = None, device: str = "cpu"):
        self.revision = revision
        self.path = path
        self.device = device

    @cached_property
    def model(self):
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(
            self.path or self.model_id, revision=None if self.path else self.revision,
            device=self.device, local_files_only=bool(self.path),
        )

    def passages(self, texts: list[str]) -> list[list[float]]:
        return self.model.encode(
            [self.passage_prefix + text for text in texts], batch_size=16, normalize_embeddings=True,
        ).tolist()

    def query(self, text: str) -> list[float]:
        return self.model.encode(self.query_prefix + text, normalize_embeddings=True).tolist()


class BGEEmbedder(E5Embedder):
    dimension = 1024
    model_id = "BAAI/bge-m3"
    query_prefix = ""
    passage_prefix = ""


class OpenVINOBGEEmbedder:
    dimension = BGEEmbedder.dimension

    def __init__(self, path: str):
        self.model = OpenVINOModel(path)

    def passages(self, texts: list[str]) -> list[list[float]]:
        from numpy.linalg import norm

        # Group similar lengths to keep padding from dominating CPU inference.
        order = sorted(range(len(texts)), key=lambda index: len(texts[index]))
        vectors = [[] for _ in texts]
        for offset in range(0, len(texts), 16):
            batch = order[offset:offset + 16]
            cls_vectors = self.model.predict([texts[index] for index in batch])[:, 0, :]
            normalized = cls_vectors / norm(cls_vectors, axis=1, keepdims=True)
            for index, vector in zip(batch, normalized.tolist(), strict=True):
                vectors[index] = vector
        return vectors

    def query(self, text: str) -> list[float]:
        return self.passages([text])[0]


class FakeEmbedder:
    dimension = 32

    def passages(self, texts: list[str]) -> list[list[float]]:
        return [self.query(text) for text in texts]

    def query(self, text: str) -> list[float]:
        vector = [0.0] * self.dimension
        for word in re.findall(r"\w+", text.casefold()):
            slot = hashlib.sha256(word.encode()).digest()[0] % self.dimension
            vector[slot] += 1
        norm = math.sqrt(sum(value * value for value in vector)) or 1
        return [value / norm for value in vector]


class Reranker:
    def __init__(
        self, name: str, revision: str | None, device: str = "cpu", local_only=False,
        backend: str = "torch",
    ):
        self.name = name
        self.revision = revision
        self.device = device
        self.local_only = local_only
        self.openvino_model = OpenVINOModel(name) if backend == "openvino" else None

    @cached_property
    def model(self):
        from sentence_transformers import CrossEncoder

        return CrossEncoder(
            self.name, revision=self.revision, device=self.device, local_files_only=self.local_only,
        )

    def rank(self, query: str, chunks: list[Chunk]) -> list[Chunk]:
        if self.openvino_model is not None:
            scores = []
            for offset in range(0, len(chunks), 8):
                passages = [chunk.text for chunk in chunks[offset:offset + 8]]
                scores.extend(self.openvino_model.predict([query] * len(passages), passages).ravel().tolist())
        else:
            scores = self.model.predict([(query, chunk.text) for chunk in chunks], batch_size=8)
        ranked = sorted(zip(scores, chunks, strict=True), key=lambda item: float(item[0]), reverse=True)
        return [chunk for _, chunk in ranked]


class SearchIndexes:
    def __init__(self, settings: Settings, dimension: int):
        self.collection = f"/collections/{settings.index_name}"
        self.index = f"/{settings.index_name}"
        self.dimension = dimension
        self.vectors = httpx.Client(base_url=settings.qdrant_url, timeout=10)
        self.keywords = httpx.Client(base_url=settings.opensearch_url, timeout=10)

    def provision(self):
        status = self.vectors.get(self.collection)
        if status.status_code == 404:
            self.vectors.put(self.collection, json={
                "vectors": {"size": self.dimension, "distance": "Cosine"}
            }).raise_for_status()
        else:
            info = status.raise_for_status().json()["result"]["config"]["params"]["vectors"]
            if info["size"] != self.dimension:
                raise RuntimeError("Existing index dimension does not match configured model")
        for field in ("tenant_id", "version_id"):
            self.vectors.put(f"{self.collection}/index", params={"wait": "true"}, json={
                "field_name": field, "field_schema": "keyword",
            }).raise_for_status()
        status = self.keywords.head(self.index)
        if status.status_code == 404:
            self.keywords.put(self.index, json={
                "settings": {"number_of_shards": 1, "number_of_replicas": 0},
                "mappings": {"properties": {
                    "id": {"type": "keyword"}, "tenant_id": {"type": "keyword"},
                    "version_id": {"type": "keyword"}, "text": {"type": "text"},
                    "page": {"type": "integer"},
                }},
            }).raise_for_status()
        else:
            status.raise_for_status()

    def write(self, chunks: list[Chunk], vectors: list[list[float]]):
        points = [
            {"id": chunk.id, "vector": vector, "payload": asdict(chunk)}
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        self.vectors.put(f"{self.collection}/points", params={"wait": "true"}, json={
            "points": points,
        }).raise_for_status()

        lines = []
        for chunk in chunks:
            lines.extend([json.dumps({"index": {"_id": chunk.id}}), json.dumps(asdict(chunk))])
        result = self.keywords.post(
            f"{self.index}/_bulk", params={"refresh": "wait_for"},
            content="\n".join(lines) + "\n", headers={"Content-Type": "application/x-ndjson"},
        ).raise_for_status().json()
        if result.get("errors"):
            raise RuntimeError("OpenSearch rejected a bulk write")

    def delete(self, tenant_id: str, version_ids: list[str]):
        if not version_ids:
            return
        self.vectors.post(f"{self.collection}/points/delete", params={"wait": "true"}, json={
            "filter": self._vector_filter(tenant_id, version_ids)
        }).raise_for_status()
        result = self.keywords.post(
            f"{self.index}/_delete_by_query", params={"refresh": "true"},
            json={"query": {"bool": {"filter": self._keyword_filters(tenant_id, version_ids)}}},
        ).raise_for_status().json()
        if result.get("failures") or result.get("timed_out"):
            raise RuntimeError("OpenSearch did not complete deletion")

    def vector(self, tenant_id: str, version_ids: list[str], vector: list[float], limit: int) -> list[Chunk]:
        response = self.vectors.post(f"{self.collection}/points/query", json={
            "query": vector, "filter": self._vector_filter(tenant_id, version_ids),
            "limit": limit, "with_payload": True,
        }).raise_for_status().json()
        return [Chunk(**item["payload"]) for item in response["result"]["points"]]

    def keyword(self, tenant_id: str, version_ids: list[str], query: str, limit: int) -> list[Chunk]:
        response = self.keywords.post(f"{self.index}/_search", json={
            "size": limit, "query": {"bool": {
                "must": [{"match": {"text": query}}], "filter": self._keyword_filters(tenant_id, version_ids),
            }},
        }).raise_for_status().json()
        if response.get("timed_out") or response.get("_shards", {}).get("failed"):
            raise RuntimeError("OpenSearch returned a partial result")
        return [Chunk(**item["_source"]) for item in response["hits"]["hits"]]

    @staticmethod
    def _vector_filter(tenant_id: str, version_ids: list[str]) -> dict:
        return {"must": [
            {"key": "tenant_id", "match": {"value": tenant_id}},
            {"key": "version_id", "match": {"any": version_ids}},
        ]}

    @staticmethod
    def _keyword_filters(tenant_id: str, version_ids: list[str]) -> list[dict]:
        return [{"term": {"tenant_id": tenant_id}}, {"terms": {"version_id": version_ids}}]
