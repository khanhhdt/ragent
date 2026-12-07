from types import SimpleNamespace

from ragent.bootstrap import demo_id
from ragent.indexes import Chunk
from ragent.models import Member


def test_retrieval_uses_candidate_limit_and_rerank_top_n_independent_of_user_limit(env, monkeypatch):
    headers = env.auth("alice")
    doc = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("catalog.txt", b"Base document.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    tenant_id = demo_id("tenant", "alpha")
    version_id = doc["version_id"]
    # Populate 25 chunks in MemoryIndexes; target chunk sits at position 15 (would be missed if recall used limit=3).
    env.services.indexes.by_vector.clear()
    env.services.indexes.by_keyword.clear()
    chunks = [
        Chunk(f"c-{i:02d}", tenant_id, version_id, f"Generic section {i}", 1, chunk_index=i)
        for i in range(25)
    ]
    chunks[15] = Chunk("c-15", tenant_id, version_id, "EXACT_NEEDLE_TARGET answer", 2, chunk_index=15)
    env.services.indexes.write(chunks, [[0.1] * 32 for _ in chunks])

    observed_limits = []
    real_vector = env.services.indexes.vector
    real_keyword = env.services.indexes.keyword

    def spy_vector(tenant, versions, vector, limit):
        observed_limits.append(("vector", limit))
        return real_vector(tenant, versions, vector, limit)

    def spy_keyword(tenant, versions, query, limit):
        observed_limits.append(("keyword", limit))
        return real_keyword(tenant, versions, query, limit)

    monkeypatch.setattr(env.services.indexes, "vector", spy_vector)
    monkeypatch.setattr(env.services.indexes, "keyword", spy_keyword)

    # Reranker promotes EXACT_NEEDLE_TARGET to rank 1.
    rerank_pool_sizes = []

    def fake_rank(query, pool):
        rerank_pool_sizes.append(len(pool))
        return sorted(pool, key=lambda c: 1 if "EXACT_NEEDLE_TARGET" in c.text else 0, reverse=True)

    env.services.settings.enable_reranker = True
    env.services.settings.retrieval_candidate_limit = 30
    env.services.settings.rerank_top_n = 20
    env.services.rag.reranker = SimpleNamespace(rank=fake_rank)

    with env.db() as db:
        alice = db.get(Member, demo_id("membership", "alice"))
        results = env.services.rag.retrieve(db, alice, "needle", limit=3)

    assert ("vector", 30) in observed_limits
    assert ("keyword", 30) in observed_limits
    assert rerank_pool_sizes == [20]
    assert len(results) == 3
    assert results[0].id == "c-15"


def test_multiturn_chat_contextualizes_followup_and_excludes_revoked_history(env, monkeypatch):
    import json
    import httpx
    from ragent.config import Settings
    from ragent.gateway import APIGateway

    # 1. Multi-turn chat resolves follow-up pronoun using prior permitted turn.
    text = (
        "ZX-204 warranty lasts 48 months.\n\n"
        "ZX-204 rejection conditions include liquid damage and unauthorized repairs."
    )
    doc = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("zx204.txt", text.encode(), "text/plain")},
    ).raise_for_status().json()
    assert env.process()
    env.client.patch(
        f"/v1/documents/{doc['id']}/acl",
        headers=env.auth("alice"),
        json={"departments": ["ops"]},
    ).raise_for_status()

    turn1 = env.client.post(
        "/v1/chat", headers=env.auth("linh"), json={"question": "What is the ZX-204 warranty?"},
    ).raise_for_status().json()
    assert turn1["status"] == "answered"

    seen_queries = []
    real_retrieve = env.services.rag.retrieve

    def spy_retrieve(db, member, query, *args, **kwargs):
        seen_queries.append(query)
        return real_retrieve(db, member, query, *args, **kwargs)

    monkeypatch.setattr(env.services.rag, "retrieve", spy_retrieve)

    turn2 = env.client.post(
        "/v1/chat",
        headers=env.auth("linh"),
        json={"conversation_id": turn1["conversation_id"], "question": "What about its rejection conditions?"},
    ).raise_for_status().json()
    assert turn2["status"] == "answered"
    assert any("ZX-204" in q for q in seen_queries)
    assert "liquid damage" in turn2["answer"]

    # 2. After ACL revocation, prior turns citing the revoked doc MUST NOT enter contextualization history.
    env.client.patch(
        f"/v1/documents/{doc['id']}/acl",
        headers=env.auth("alice"),
        json={"departments": []},
    ).raise_for_status()

    seen_histories = []
    real_ctx = env.services.gateway.contextualize

    def spy_ctx(question, history):
        seen_histories.append(list(history))
        return real_ctx(question, history)

    monkeypatch.setattr(env.services.gateway, "contextualize", spy_ctx)
    turn3 = env.client.post(
        "/v1/chat",
        headers=env.auth("linh"),
        json={"conversation_id": turn1["conversation_id"], "question": "Tell me more about it."},
    ).raise_for_status().json()
    assert turn3["status"] == "insufficient_evidence"
    assert seen_histories == []

    # 3. APIGateway.contextualize parses rewritten query JSON and falls back cleanly on bad JSON.
    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-test"))
    responses = [
        json.dumps({"query": "ZX-204 rejection conditions"}),
        "not valid json",
    ]

    def respond(_request):
        body = responses.pop(0)
        delta = json.dumps({"choices": [{"delta": {"content": body}}]})
        return httpx.Response(200, text=f"data: {delta}\n\ndata: [DONE]\n\n")

    gateway.client = httpx.Client(base_url="https://model.example/v1/", transport=httpx.MockTransport(respond))
    assert gateway.contextualize("What about its rejection?", [("ZX-204 warranty?", "48 months")]) == "ZX-204 rejection conditions"
    assert gateway.contextualize("What about its rejection?", [("ZX-204 warranty?", "48 months")]) == "What about its rejection?"


def test_rich_chunk_metadata_in_prompt_and_neighbor_chunk_expansion(env, monkeypatch):
    import json
    from uuid import NAMESPACE_URL, uuid5
    import httpx
    from ragent.config import Settings
    from ragent.gateway import APIGateway, Claim, Grounding
    from ragent.indexes import SearchIndexes

    # 1. APIGateway sends title, headings, and page range to the LLM.
    captured_payloads = []

    def respond_llm(request):
        captured_payloads.append(json.loads(request.content))
        body = json.dumps({"status": "answered", "claims": [
            {"statement": "Budget is $5000.", "source_id": "c-1", "quote": "Budget is $5000."},
        ]})
        delta = json.dumps({"choices": [{"delta": {"content": body}}]})
        return httpx.Response(200, text=f"data: {delta}\n\ndata: [DONE]\n\n")

    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-test"))
    gateway.client = httpx.Client(base_url="https://model.example/v1/", transport=httpx.MockTransport(respond_llm))
    rich_chunk = Chunk(
        "c-1", "t", "v", "Budget is $5000.", 2,
        chunk_index=1, page_end=3, headings=["Finance", "Limits"], title="finance-2026.pdf",
    )
    gateway.ground("What is the budget?", [rich_chunk])
    sent = json.loads(captured_payloads[0]["messages"][1]["content"])
    assert sent["evidence"] == [{
        "source_id": "c-1",
        "text": "Budget is $5000.",
        "title": "finance-2026.pdf",
        "headings": ["Finance", "Limits"],
        "page": "2-3",
    }]

    # 2. SearchIndexes.fetch_neighbors uses deterministic UUID5 IDs and filters by tenant.
    expected_id = str(uuid5(NAMESPACE_URL, "ragent:v1:2"))
    requested_ids = []

    def respond_qdrant(request):
        body = json.loads(request.content)
        requested_ids.extend(body["ids"])
        return httpx.Response(200, json={"result": [
            {"payload": {"id": expected_id, "tenant_id": "t1", "version_id": "v1", "text": "Neighbor text", "page": 1, "chunk_index": 2}},
            {"payload": {"id": "cross-tenant", "tenant_id": "t-other", "version_id": "v1", "text": "Leaked", "page": 1, "chunk_index": 2}},
        ]})

    indexes = SearchIndexes(Settings(), 2)
    with httpx.Client(base_url="http://qdrant", transport=httpx.MockTransport(respond_qdrant)) as client:
        indexes.vectors = client
        neighbors = indexes.fetch_neighbors("t1", [("v1", 2)])
    assert requested_ids == [expected_id]
    assert len(neighbors) == 1 and neighbors[0].text == "Neighbor text"

    # 3. End-to-end neighbor expansion stitches adjacent chunk (chunk_index + 1) in reading order.
    doc = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("split.txt", b"placeholder", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    tenant_id = demo_id("tenant", "alpha")
    version_id = doc["version_id"]
    c0 = Chunk("c-split-0", tenant_id, version_id, "Section AlphaPolicy overview.", 1, chunk_index=0, title="split.txt")
    c1 = Chunk("c-split-1", tenant_id, version_id, "Maximum allowance is $5000.", 1, chunk_index=1, title="split.txt")
    env.services.indexes.by_vector.clear()
    env.services.indexes.by_keyword.clear()
    env.services.indexes.write([c0, c1], [[0.1] * 32, [0.1] * 32])

    # Retrieval returns ONLY c0; answer() must pull neighbor c1 and order [c0, c1].
    monkeypatch.setattr(env.services.rag, "retrieve", lambda *_a, **_kw: [c0])
    received_context = []

    def spy_ground(_q, ctx):
        received_context.extend(ctx)
        return Grounding(status="answered", claims=[
            Claim(statement="Max is $5000", quote="Maximum allowance is $5000.", source_id=c1.id),
        ])

    monkeypatch.setattr(env.services.gateway, "ground", spy_ground)
    resp = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "What is AlphaPolicy allowance?"},
    ).raise_for_status().json()
    assert resp["status"] == "answered"
    assert [c.chunk_index for c in received_context] == [0, 1]


def test_rerank_min_score_threshold_and_context_dedup_diversity(env, monkeypatch):
    import pytest
    from ragent.gateway import Claim, Grounding

    headers = env.auth("alice")
    doc_a = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("policy-a.txt", b"Policy A base.", "text/plain")},
    ).raise_for_status().json()
    doc_b = env.client.post(
        "/v1/documents", headers=headers, files={"file": ("policy-b.txt", b"Policy B base.", "text/plain")},
    ).raise_for_status().json()
    assert env.process() and env.process()

    # 1. rerank_min_score filters out low-scoring chunks so LLM is never called for out-of-domain queries.
    env.services.settings.enable_reranker = True
    env.services.settings.rerank_min_score = 0.0
    env.services.rag.reranker = SimpleNamespace(
        rank_with_scores=lambda _q, pool: [(c, -3.5) for c in pool],
    )
    monkeypatch.setattr(env.services.gateway, "ground", lambda *_a: pytest.fail("LLM should not be called below threshold"))
    abstain = env.client.post(
        "/v1/chat", headers=headers, json={"question": "Unrelated astronomy question?"},
    ).raise_for_status().json()
    assert abstain["status"] == "insufficient_evidence"

    # 2. Chunks scoring above threshold preserve score and enforce dedup + max_chunks_per_document diversity.
    tenant_id = demo_id("tenant", "alpha")
    va, vb = doc_a["version_id"], doc_b["version_id"]
    pool = [
        Chunk("a0", tenant_id, va, "Policy A clause zero.", 1, chunk_index=0),
        Chunk("a0-dup", tenant_id, va, "Policy A   clause   zero.", 1, chunk_index=1),  # duplicate normalized text
        Chunk("a1", tenant_id, va, "Policy A clause one.", 1, chunk_index=2),
        Chunk("a2", tenant_id, va, "Policy A clause two.", 1, chunk_index=3),
        Chunk("a3", tenant_id, va, "Policy A clause three.", 1, chunk_index=4),
        Chunk("a4", tenant_id, va, "Policy A clause four.", 1, chunk_index=5),
        Chunk("a5", tenant_id, va, "Policy A clause five.", 1, chunk_index=6),
        Chunk("b0", tenant_id, vb, "Policy B comparison clause.", 1, chunk_index=0),
        Chunk("b1", tenant_id, vb, "Policy B second clause.", 1, chunk_index=1),
    ]
    env.services.indexes.by_vector.clear()
    env.services.indexes.by_keyword.clear()
    env.services.indexes.write(pool, [[0.1] * 32 for _ in pool])
    env.services.settings.max_chunks_per_document = 3
    env.services.settings.context_neighbor_window = 0
    env.services.rag.reranker = SimpleNamespace(
        rank_with_scores=lambda _q, chunks: [(c, 2.5 - idx * 0.1) for idx, c in enumerate(chunks)],
    )

    with env.db() as db:
        alice = db.get(Member, demo_id("membership", "alice"))
        retrieved = env.services.rag.retrieve(db, alice, "compare", limit=10)
        assert retrieved and getattr(retrieved[0], "score", None) == 2.5

    seen_context = []

    def spy_ground(_q, ctx):
        seen_context.extend(ctx)
        return Grounding(status="answered", claims=[
            Claim(statement="B compared", quote="Policy B comparison clause.", source_id="b0"),
        ])

    monkeypatch.setattr(env.services.gateway, "ground", spy_ground)
    resp = env.client.post(
        "/v1/chat", headers=headers, json={"question": "Compare policy A and B"},
    ).raise_for_status().json()
    assert resp["status"] == "answered"
    assert "a0-dup" not in {c.id for c in seen_context}
    # Policy B chunks were NOT crowded out by Policy A's 6 chunks.
    assert "b0" in {c.id for c in seen_context} and "b1" in {c.id for c in seen_context}


def test_json_code_fence_parsing_unicode_quote_normalization_and_partial_claim_filtering(env, monkeypatch):
    import json
    from unicodedata import normalize
    import httpx
    from ragent.config import Settings
    from ragent.gateway import APIGateway, Claim, Grounding

    # 1. APIGateway parses JSON wrapped inside ```json ... ``` markdown fences.
    fenced = '```json\n{"status": "answered", "claims": [{"statement": "OK", "source_id": "c1", "quote": "48 hours"}]}\n```'
    delta = json.dumps({"choices": [{"delta": {"content": fenced}}]})
    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-test"))
    gateway.client = httpx.Client(
        base_url="https://model.example/v1/",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text=f"data: {delta}\n\ndata: [DONE]\n\n")),
    )
    parsed = gateway.ground("deadline?", [Chunk("c1", "t", "v", "Deadline is 48 hours.", None)])
    assert parsed.status == "answered" and parsed.claims[0].quote == "48 hours"

    # 2. Quote verification normalizes smart quotes, en-dash, and NFD/NFC Unicode; drops ONLY forged claims.
    body = "Chính sách \u201cbảo hành\u201d thiết bị ZX\u2013204 là 48 giờ."
    env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("typo.txt", body.encode("utf-8"), "text/plain")},
    ).raise_for_status()
    assert env.process()

    def mixed_claims(_q, chunks):
        c = chunks[0]
        return Grounding(status="answered", claims=[
            Claim(
                statement="Thời hạn bảo hành là 48 giờ.",
                quote=normalize("NFD", 'Chính sách "bảo hành" thiết bị ZX-204 là 48 giờ.'),
                source_id=c.id,
            ),
            Claim(
                statement="Bịa ra 99 giờ.",
                quote="không hề tồn tại 99 giờ",
                source_id=c.id,
            ),
        ])

    monkeypatch.setattr(env.services.gateway, "ground", mixed_claims)
    resp = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "Bảo hành ZX-204 bao lâu?"},
    ).raise_for_status().json()
    assert resp["status"] == "answered"
    assert resp["answer"] == "Thời hạn bảo hành là 48 giờ."
    assert len(resp["citations"]) == 1


def test_qdrant_native_hybrid_single_request_admin_large_scope_and_reduced_acl_queries(env, monkeypatch):
    import json
    import httpx
    from ragent.config import Settings
    from ragent.indexes import SearchIndexes
    from ragent.rag import retrieval as retrieval_module

    # 1. SearchIndexes.hybrid performs ONE single Qdrant /points/query call with prefetch + rrf fusion.
    requests_sent = []

    def respond_hybrid(request):
        body = json.loads(request.content)
        requests_sent.append((request.method, request.url.path, body))
        return httpx.Response(200, json={"result": {"points": [
            {"payload": {"id": "p1", "tenant_id": "t1", "version_id": "v1", "text": "Hybrid hit", "page": 1}},
        ]}})

    indexes = SearchIndexes(Settings(), 2)
    with httpx.Client(base_url="http://qdrant", transport=httpx.MockTransport(respond_hybrid)) as client:
        indexes.vectors = client
        hits = indexes.hybrid("t1", ["v1"], [1.0, 0.0], "Hybrid query", candidate_limit=30, limit=10)
    assert len(requests_sent) == 1
    assert requests_sent[0][2]["query"] == {"fusion": "rrf"}
    assert len(requests_sent[0][2]["prefetch"]) == 2
    assert {p["using"] for p in requests_sent[0][2]["prefetch"]} == {"dense", "bm25"}
    assert [h.id for h in hits] == ["p1"]

    # 2. Admin exceeds max_acl_versions gracefully via tenant filter; non-admin still gets 503.
    for idx in range(3):
        env.client.post(
            "/v1/documents",
            headers=env.auth("alice"),
            files={"file": (f"scope-{idx}.txt", f"Scope test document {idx} ZX-999.".encode(), "text/plain")},
        ).raise_for_status()
        assert env.process()

    # Patch MemoryIndexes.filtered to support version_ids=None (tenant-only filter).
    real_filtered = env.services.indexes.filtered

    def tenant_aware_filtered(index, name, tenant, versions, limit):
        if versions is None:
            return [c for c in index.values() if c.tenant_id == tenant][:limit]
        return real_filtered(index, name, tenant, versions, limit)

    monkeypatch.setattr(env.services.indexes, "filtered", tenant_aware_filtered)
    env.services.settings.max_acl_versions = 2

    non_admin = env.client.post("/v1/search", headers=env.auth("alice"), json={"query": "ZX-999"})
    assert non_admin.status_code == 503

    admin_search = env.client.post("/v1/search", headers=env.auth("admin"), json={"query": "ZX-999"})
    assert admin_search.status_code == 200 and len(admin_search.json()) >= 1

    # 3. /v1/chat calls permitted_versions at most twice (retrieve + post-LLM), eliminating redundant pre-LLM check.
    env.services.settings.max_acl_versions = 10_000
    acl_calls = []
    real_permitted = retrieval_module.permitted_versions

    def spy_permitted(*args, **kwargs):
        acl_calls.append(kwargs.get("active_only"))
        return real_permitted(*args, **kwargs)

    monkeypatch.setattr(retrieval_module, "permitted_versions", spy_permitted)
    chat = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "Scope test document 0 ZX-999?"},
    ).raise_for_status().json()
    assert chat["status"] == "answered"
    assert len(acl_calls) == 2


def test_query_embedding_lru_cache_and_openvino_concurrent_infer_pool(env, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue
    from threading import Barrier
    from ragent.openvino_model import OpenVINOModel

    # 1. Query embedding LRU cache reuses vector across repeated & whitespace-variant queries and evicts LRU.
    calls = []
    real_query = env.services.embedder.query

    def spy_query(text):
        calls.append(text)
        return real_query(text)

    monkeypatch.setattr(env.services.embedder, "query", spy_query)
    env.services.settings.query_embed_cache_size = 2

    v1 = env.services.rag._embed_query("warranty   deadline")
    v2 = env.services.rag._embed_query("warranty deadline")
    assert v1 == v2 and len(calls) == 1

    env.services.rag._embed_query("second query")
    env.services.rag._embed_query("third query")  # Evicts "warranty deadline"
    assert len(calls) == 3

    env.services.rag._embed_query("warranty deadline")  # Must recompute after eviction
    assert len(calls) == 4

    # 2. OpenVINOModel request pool allows 2 threads to execute infer() concurrently (Barrier(2) would deadlock if serialized).
    barrier = Barrier(2, timeout=2.0)

    class FakeInferRequest:
        def infer(self, feed):
            barrier.wait()
            return {"out": [len(feed["input_ids"])]}

    pool: Queue = Queue(maxsize=2)
    pool.put(FakeInferRequest())
    pool.put(FakeInferRequest())

    model = OpenVINOModel("/unused", num_requests=2)
    model.__dict__["runtime"] = (
        lambda texts, **_kw: {"input_ids": texts},
        pool,
        ["input_ids"],
        "out",
    )
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(model.predict, ["a"]), executor.submit(model.predict, ["b", "c"])]
        outputs = [f.result(timeout=3.0) for f in futures]
    assert outputs == [[1], [2]]
    assert pool.qsize() == 2


def test_separate_first_token_timeout_and_sse_chat_stream(env):
    import json
    import time
    import httpx
    import pytest
    from ragent.config import Settings
    from ragent.gateway import APIGateway, GatewayUnavailable

    # 1. Slow first token fails fast against llm_first_token_timeout_seconds (< llm_timeout_seconds).
    class SlowFirstTokenStream(httpx.SyncByteStream):
        def __iter__(self):
            time.sleep(0.12)
            yield b'data: {"choices": [{"delta": {"content": "late"}}]}\n\ndata: [DONE]\n\n'

    gateway = APIGateway(Settings(
        llm_mode="api", llm_model="model-test",
        llm_first_token_timeout_seconds=0.05, llm_timeout_seconds=2.0,
    ))
    gateway.client = httpx.Client(
        base_url="https://model.example/v1/",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, stream=SlowFirstTokenStream())),
    )
    with pytest.raises(GatewayUnavailable):
        gateway.complete("sys", {"q": "hi"}, 100)

    # 2. Fast first token followed by steady chunks exceeding first-token timeout succeeds within total timeout.
    class SteadyStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b'data: {"choices": [{"delta": {"content": "{\\"status\\":\\"answered\\","}}]}\n\n'
            time.sleep(0.08)
            yield b'data: {"choices": [{"delta": {"content": "\\"claims\\":[]}"}}]}\n\n'
            yield b"data: [DONE]\n\n"

    gateway_ok = APIGateway(Settings(
        llm_mode="api", llm_model="model-test",
        llm_first_token_timeout_seconds=0.05, llm_timeout_seconds=2.0,
    ))
    gateway_ok.client = httpx.Client(
        base_url="https://model.example/v1/",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, stream=SteadyStream())),
    )
    assert '"answered"' in gateway_ok.complete("sys", {"q": "hi"}, 100)

    # 3. POST /v1/chat/stream emits retrieving -> generating -> result -> done and persists conversation.
    env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("sse.txt", b"SSE streaming deadline is 48 hours.", "text/plain")},
    ).raise_for_status()
    assert env.process()

    response = env.client.post(
        "/v1/chat/stream",
        headers=env.auth("alice"),
        json={"question": "What is the SSE streaming deadline?"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"

    events = []
    for block in response.text.strip().split("\n\n"):
        lines = block.splitlines()
        event_name = lines[0].removeprefix("event: ")
        payload = json.loads(lines[1].removeprefix("data: "))
        events.append((event_name, payload))

    assert [name for name, _ in events] == ["status", "status", "result", "done"]
    assert events[0][1]["stage"] == "retrieving"
    assert events[1][1]["stage"] == "generating" and events[1][1]["candidates"] >= 1
    result = events[2][1]
    assert result["status"] == "answered" and len(result["citations"]) == 1
    history = env.client.get(f"/v1/conversations/{result['conversation_id']}", headers=env.auth("alice")).json()
    assert len(history) == 1


def test_chat_outcome_metrics_and_selective_circuit_breaker(env, monkeypatch):
    import json
    import httpx
    import pytest
    from ragent.config import Settings
    from ragent.gateway import APIGateway, Claim, GatewayUnavailable, Grounding
    from ragent.observability import CHAT_OUTCOMES

    # 1. Verify ragent_chat_outcomes_total tracks distinct reasons (no_context, citation_mismatch, json_parse_error, ok).
    before_no_ctx = CHAT_OUTCOMES.labels("insufficient_evidence", "no_context")._value.get()
    env.client.post("/v1/chat", headers=env.auth("alice"), json={"question": "Anything?"}).raise_for_status()
    assert CHAT_OUTCOMES.labels("insufficient_evidence", "no_context")._value.get() == before_no_ctx + 1

    env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("obs.txt", b"Observability policy deadline is 48 hours.", "text/plain")},
    ).raise_for_status()
    assert env.process()

    before_mismatch = CHAT_OUTCOMES.labels("insufficient_evidence", "citation_mismatch")._value.get()
    monkeypatch.setattr(
        env.services.gateway,
        "ground",
        lambda _q, chunks: Grounding(status="answered", claims=[Claim(statement="fake", quote="not present", source_id=chunks[0].id)]),
    )
    env.client.post("/v1/chat", headers=env.auth("alice"), json={"question": "deadline?"}).raise_for_status()
    assert CHAT_OUTCOMES.labels("insufficient_evidence", "citation_mismatch")._value.get() == before_mismatch + 1

    before_parse = CHAT_OUTCOMES.labels("insufficient_evidence", "json_parse_error")._value.get()

    def bad_parse(_q, _chunks):
        g = Grounding(status="insufficient_evidence")
        g._parse_error = True
        return g

    monkeypatch.setattr(env.services.gateway, "ground", bad_parse)
    env.client.post("/v1/chat", headers=env.auth("alice"), json={"question": "deadline?"}).raise_for_status()
    assert CHAT_OUTCOMES.labels("insufficient_evidence", "json_parse_error")._value.get() == before_parse + 1

    metrics_text = env.client.get("/metrics").raise_for_status().text
    assert 'ragent_chat_outcomes_total{reason="citation_mismatch",status="insufficient_evidence"}' in metrics_text

    # 2. Circuit breaker: per-request malformed responses do NOT open global circuit, whereas 3x 503 DO open it.
    malformed_gw = APIGateway(Settings(llm_mode="api", llm_model="model-test"))
    malformed_gw.client = httpx.Client(
        base_url="https://model.example/v1/",
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, text="data: {bad-json\n\n")),
    )
    for _ in range(3):
        with pytest.raises(GatewayUnavailable, match="temporarily unavailable"):
            malformed_gw.complete("sys", {"q": "hi"}, 100)
    assert malformed_gw.failures == 0 and malformed_gw.open_until == 0.0

    failing_gw = APIGateway(Settings(llm_mode="api", llm_model="model-test"))
    failing_gw.client = httpx.Client(
        base_url="https://model.example/v1/",
        transport=httpx.MockTransport(lambda _req: httpx.Response(503)),
    )
    for _ in range(3):
        with pytest.raises(GatewayUnavailable, match="temporarily unavailable"):
            failing_gw.complete("sys", {"q": "hi"}, 100)
    with pytest.raises(GatewayUnavailable, match="Model circuit is open"):
        failing_gw.complete("sys", {"q": "hi"}, 100)


def test_document_ids_filter_enforces_acl_and_exposes_rich_hit_and_citation_metadata(env):
    headers = env.auth("alice")
    doc1 = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("doc-one.md", b"# Finance\n\nBudget approval deadline is 24 hours.\n", "text/markdown")},
    ).raise_for_status().json()
    doc2 = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("doc-two.md", b"# Procurement\n\nBudget approval deadline is 72 hours.\n", "text/markdown")},
    ).raise_for_status().json()
    assert env.process() and env.process()

    # Attach page_end on doc1's chunk and enable scored reranker to verify metadata propagation.
    for chunk in env.services.indexes.by_vector.values():
        if chunk.version_id == doc1["version_id"]:
            chunk.page = 2
            chunk.page_end = 3
    env.services.settings.enable_reranker = True
    env.services.rag.reranker = SimpleNamespace(
        rank_with_scores=lambda _q, pool: [(c, 4.25) for c in pool],
    )

    # 1. /v1/search scoped strictly to doc1 returns only doc1 with page_end, headings, score.
    hits = env.client.post(
        "/v1/search",
        headers=headers,
        json={"query": "Budget approval", "document_ids": [doc1["id"]]},
    ).raise_for_status().json()
    assert len(hits) == 1
    assert hits[0]["document_id"] == doc1["id"]
    assert hits[0]["page"] == 2 and hits[0]["page_end"] == 3
    assert "Finance" in hits[0]["headings"]
    assert hits[0]["score"] == 4.25

    # 2. /v1/chat scoped to doc2 answers strictly from doc2 (72 hours, not 24 hours).
    chat = env.client.post(
        "/v1/chat",
        headers=headers,
        json={"question": "What is the budget approval deadline?", "document_ids": [doc2["id"]]},
    ).raise_for_status().json()
    assert chat["status"] == "answered"
    assert "72 hours" in chat["answer"]
    assert chat["citations"][0]["document_id"] == doc2["id"]
    assert "Procurement" in chat["citations"][0]["headings"]

    # 3. Bob passing Alice's private doc1 in document_ids gets empty hits / insufficient_evidence (ACL enforced).
    bob_hits = env.client.post(
        "/v1/search",
        headers=env.auth("bob"),
        json={"query": "Budget approval", "document_ids": [doc1["id"]]},
    ).raise_for_status().json()
    assert bob_hits == []

    bob_chat = env.client.post(
        "/v1/chat",
        headers=env.auth("bob"),
        json={"question": "What is the budget approval deadline?", "document_ids": [doc1["id"]]},
    ).raise_for_status().json()
    assert bob_chat["status"] == "insufficient_evidence"
