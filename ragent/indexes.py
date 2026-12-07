import hashlib
import math
import re
from dataclasses import asdict, dataclass, field, fields
from functools import cached_property
from unicodedata import normalize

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
    chunk_index: int = 0
    page_end: int | None = None
    headings: list[str] = field(default_factory=list)
    title: str | None = None

    @classmethod
    def from_payload(cls, payload: dict) -> "Chunk":
        allowed = {item.name for item in fields(cls)}
        filtered = {key: value for key, value in payload.items() if key in allowed}
        if filtered.get("headings") is None and "headings" in filtered:
            filtered["headings"] = []
        return cls(**filtered)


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
        self.dimension = dimension
        self.vectors = httpx.Client(base_url=settings.qdrant_url, timeout=settings.qdrant_timeout_seconds)

    def provision(self):
        status = self.vectors.get(self.collection)
        if status.status_code == 404:
            self.vectors.put(self.collection, json={
                "vectors": {"dense": {"size": self.dimension, "distance": "Cosine"}},
                "sparse_vectors": {"bm25": {"modifier": "idf"}},
            }).raise_for_status()
        else:
            params = status.raise_for_status().json()["result"]["config"]["params"]
            dense = (params.get("vectors") or {}).get("dense", {})
            bm25 = (params.get("sparse_vectors") or {}).get("bm25", {})
            if (
                dense.get("size") != self.dimension or dense.get("distance") != "Cosine"
                or bm25.get("modifier") != "idf"
            ):
                raise RuntimeError("Incompatible Qdrant collection. Reindex with a new INDEX_NAME.")
        for field in ("tenant_id", "version_id"):
            self.vectors.put(f"{self.collection}/index", params={"wait": "true"}, json={
                "field_name": field, "field_schema": "keyword",
            }).raise_for_status()

    def write(self, chunks: list[Chunk], vectors: list[list[float]], *, wait: bool = True):
        points = [
            {
                "id": chunk.id,
                "vector": {"dense": vector, "bm25": self._bm25(self._bm25_source(chunk))},
                "payload": asdict(chunk),
            }
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        self.vectors.put(f"{self.collection}/points", params={"wait": "true" if wait else "false"}, json={
            "points": points,
        }).raise_for_status()

    def delete(self, tenant_id: str, version_ids: list[str]):
        if not version_ids:
            return
        self.vectors.post(f"{self.collection}/points/delete", params={"wait": "true"}, json={
            "filter": self._vector_filter(tenant_id, version_ids)
        }).raise_for_status()

    def list_versions(self) -> set[tuple[str, str]]:
        versions: set[tuple[str, str]] = set()
        offset = None
        while True:
            body: dict = {"limit": 500, "with_vector": False, "with_payload": ["tenant_id", "version_id"]}
            if offset is not None:
                body["offset"] = offset
            response = self.vectors.post(f"{self.collection}/points/scroll", json=body)
            if response.status_code == 404:
                return set()
            result = response.raise_for_status().json()["result"]
            for point in result.get("points", ()):
                payload = point.get("payload") or {}
                tenant_id = payload.get("tenant_id")
                version_id = payload.get("version_id")
                if tenant_id and version_id:
                    versions.add((tenant_id, version_id))
            offset = result.get("next_page_offset")
            if offset is None:
                break
        return versions

    def vector(self, tenant_id: str, version_ids: list[str], vector: list[float], limit: int) -> list[Chunk]:
        return self._query(tenant_id, version_ids, vector, "dense", limit)

    def keyword(self, tenant_id: str, version_ids: list[str], query: str, limit: int) -> list[Chunk]:
        return self._query(tenant_id, version_ids, self._bm25(query), "bm25", limit)

    def _query(
        self, tenant_id: str, version_ids: list[str], query: list[float] | dict, using: str, limit: int,
    ) -> list[Chunk]:
        response = self.vectors.post(f"{self.collection}/points/query", json={
            "query": query, "using": using, "filter": self._vector_filter(tenant_id, version_ids),
            "limit": limit, "with_payload": True,
        }).raise_for_status().json()
        return [Chunk.from_payload(item["payload"]) for item in response["result"]["points"]]

    @staticmethod
    def _bm25_source(chunk: Chunk) -> str:
        if chunk.title and chunk.title.casefold() not in chunk.text.casefold():
            return f"{chunk.title}\n{chunk.text}"
        return chunk.text

    @staticmethod
    def _bm25(text: str) -> dict:
        return {
            "model": "qdrant/bm25",
            "text": normalize("NFC", text),
            "options": {"language": "none", "tokenizer": "word"},
        }

    @staticmethod
    def _vector_filter(tenant_id: str, version_ids: list[str]) -> dict:
        return {"must": [
            {"key": "tenant_id", "match": {"value": tenant_id}},
            {"key": "version_id", "match": {"any": version_ids}},
        ]}
