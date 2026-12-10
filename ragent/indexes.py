import hashlib
import math
import re
from dataclasses import asdict, dataclass, field, fields
from functools import cached_property
from unicodedata import normalize
from uuid import NAMESPACE_URL, uuid5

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

    def __init__(self, path: str, *, num_requests: int = 2):
        self.model = OpenVINOModel(path, num_requests=num_requests)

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
        backend: str = "torch", num_requests: int = 2,
    ):
        self.name = name
        self.revision = revision
        self.device = device
        self.local_only = local_only
        self.openvino_model = OpenVINOModel(name, num_requests=num_requests) if backend == "openvino" else None

    @cached_property
    def model(self):
        from sentence_transformers import CrossEncoder

        return CrossEncoder(
            self.name, revision=self.revision, device=self.device, local_files_only=self.local_only,
        )

    def rank_with_scores(self, query: str, chunks: list[Chunk]) -> list[tuple[Chunk, float]]:
        if not chunks:
            return []
        if self.openvino_model is not None:
            # Group similar-length passages to minimize padding FLOPs on CPU.
            order = sorted(range(len(chunks)), key=lambda idx: len(chunks[idx].text))
            scores = [0.0] * len(chunks)
            for offset in range(0, len(order), 6):
                batch = order[offset:offset + 6]
                passages = [chunks[idx].text for idx in batch]
                batch_scores = self.openvino_model.predict([query] * len(passages), passages).ravel().tolist()
                for idx, val in zip(batch, batch_scores, strict=True):
                    scores[idx] = float(val)
        else:
            scores = self.model.predict([(query, chunk.text) for chunk in chunks], batch_size=8)
        return sorted(
            ((chunk, float(score)) for score, chunk in zip(scores, chunks, strict=True)),
            key=lambda item: item[1],
            reverse=True,
        )

    def rank(self, query: str, chunks: list[Chunk]) -> list[Chunk]:
        return [chunk for chunk, _ in self.rank_with_scores(query, chunks)]


class HTTPReranker:
    """Remote GPU reranker client compatible with vLLM (/v1/rerank) and HuggingFace TEI (/rerank)."""

    def __init__(
        self,
        url: str,
        model: str = "",
        *,
        api_key: str = "",
        timeout_seconds: float = 15.0,
        max_doc_chars: int = 3600,
    ):
        self.url = url.strip()
        self.model = model.strip()
        self.max_doc_chars = max_doc_chars
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.client = httpx.Client(
            headers=headers,
            timeout=httpx.Timeout(timeout_seconds, connect=4.0),
            trust_env=False,
        )

    def _is_tei_endpoint(self) -> bool:
        return self.url.rstrip("/").endswith("/rerank") and "/v1/" not in self.url and not self.model

    def rank_with_scores(self, query: str, chunks: list[Chunk]) -> list[tuple[Chunk, float]]:
        if not chunks:
            return []
        passages = [chunk.text[:self.max_doc_chars] for chunk in chunks]
        if self._is_tei_endpoint():
            payload: dict = {"query": query, "texts": passages, "raw_scores": True}
        else:
            payload = {"query": query, "documents": passages, "use_activation": False}
            if self.model:
                payload["model"] = self.model
        response = self.client.post(self.url, json=payload)
        response.raise_for_status()
        body = response.json()
        raw_items = body.get("results", []) if isinstance(body, dict) else body
        scored_by_idx: dict[int, float] = {}
        for item in raw_items:
            idx = int(item["index"])
            score = item.get("relevance_score", item.get("score"))
            if 0 <= idx < len(chunks) and score is not None:
                scored_by_idx[idx] = float(score)
        if not scored_by_idx:
            raise ValueError("Remote reranker returned no scores")
        return sorted(
            ((chunks[idx], score) for idx, score in scored_by_idx.items()),
            key=lambda pair: pair[1],
            reverse=True,
        )

    def rank(self, query: str, chunks: list[Chunk]) -> list[Chunk]:
        return [chunk for chunk, _ in self.rank_with_scores(query, chunks)]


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

    def vector(self, tenant_id: str, version_ids: list[str] | None, vector: list[float], limit: int) -> list[Chunk]:
        return self._query(tenant_id, version_ids, vector, "dense", limit)

    def keyword(self, tenant_id: str, version_ids: list[str] | None, query: str, limit: int) -> list[Chunk]:
        return self._query(tenant_id, version_ids, self._bm25(query), "bm25", limit)

    def hybrid(
        self,
        tenant_id: str,
        version_ids: list[str] | None,
        vector: list[float],
        query: str,
        candidate_limit: int,
        limit: int,
    ) -> list[Chunk]:
        flt = self._vector_filter(tenant_id, version_ids)
        response = self.vectors.post(f"{self.collection}/points/query", json={
            "prefetch": [
                {"query": vector, "using": "dense", "filter": flt, "limit": candidate_limit},
                {"query": self._bm25(query), "using": "bm25", "filter": flt, "limit": candidate_limit},
            ],
            "query": {"fusion": "rrf"},
            "limit": limit,
            "with_payload": True,
        }).raise_for_status().json()
        return [Chunk.from_payload(item["payload"]) for item in response["result"]["points"]]

    def fetch_neighbors(self, tenant_id: str, targets: list[tuple[str, int]]) -> list[Chunk]:
        if not targets:
            return []
        ids = [
            str(uuid5(NAMESPACE_URL, f"ragent:{version_id}:{chunk_index}"))
            for version_id, chunk_index in dict.fromkeys(targets)
            if chunk_index >= 0
        ]
        if not ids:
            return []
        response = self.vectors.post(f"{self.collection}/points", json={
            "ids": ids, "with_payload": True, "with_vector": False,
        })
        if response.status_code == 404:
            return []
        points = response.raise_for_status().json().get("result") or []
        allowed_versions = {version_id for version_id, _ in targets}
        chunks = []
        for item in points:
            payload = item.get("payload")
            if not payload:
                continue
            chunk = Chunk.from_payload(payload)
            if chunk.tenant_id == tenant_id and chunk.version_id in allowed_versions:
                chunks.append(chunk)
        return chunks

    def _query(
        self, tenant_id: str, version_ids: list[str] | None, query: list[float] | dict, using: str, limit: int,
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
    def _vector_filter(tenant_id: str, version_ids: list[str] | None) -> dict:
        must: list[dict] = [{"key": "tenant_id", "match": {"value": tenant_id}}]
        if version_ids is not None:
            must.append({"key": "version_id", "match": {"any": version_ids}})
        return {"must": must}
