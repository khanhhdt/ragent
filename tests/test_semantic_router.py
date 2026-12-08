import json

from ragent.observability import CHAT_OUTCOMES


def test_semantic_router_handles_chitchat_without_hitting_indexes_or_llm(env, monkeypatch):
    import pytest

    # Ensure retrieval indexes and LLM grounding are never touched for chitchat utterances.
    env.services.indexes.calls.clear()
    monkeypatch.setattr(env.services.gateway, "ground", lambda *_a, **_kw: pytest.fail("LLM must not be called for chitchat"))

    before_greeting = CHAT_OUTCOMES.labels("chitchat", "greeting")._value.get()
    resp_en = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "hello"},
    ).raise_for_status().json()
    assert resp_en["status"] == "chitchat"
    assert resp_en["citations"] == []
    assert "Hello!" in resp_en["answer"]
    assert env.services.indexes.calls == []
    assert CHAT_OUTCOMES.labels("chitchat", "greeting")._value.get() == before_greeting + 1

    resp_vi = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "xin chào"},
    ).raise_for_status().json()
    assert resp_vi["status"] == "chitchat"
    assert "Xin chào" in resp_vi["answer"]

    resp_thanks = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "cảm ơn bạn"},
    ).raise_for_status().json()
    assert resp_thanks["status"] == "chitchat"
    assert "Không có gì" in resp_thanks["answer"]

    # SSE /v1/chat/stream also short-circuits chitchat directly to result + done.
    stream = env.client.post(
        "/v1/chat/stream", headers=env.auth("alice"), json={"question": "what can you do"},
    )
    assert stream.status_code == 200
    events = [
        (block.splitlines()[0].removeprefix("event: "), json.loads(block.splitlines()[1].removeprefix("data: ")))
        for block in stream.text.strip().split("\n\n")
    ]
    assert [name for name, _ in events] == ["result", "done"]
    assert events[0][1]["status"] == "chitchat"
    assert env.services.indexes.calls == []


def test_semantic_router_guardrails_and_embed_cache_reuse_for_real_rag_queries(env, monkeypatch):
    doc = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("greeting-guide.txt", b"Standard greeting policy says hello must be logged in 24 hours.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    # 1. Explicit document_ids or metadata filters ALWAYS bypass chitchat router and query RAG.
    env.services.indexes.calls.clear()
    scoped = env.client.post(
        "/v1/chat",
        headers=env.auth("alice"),
        json={"question": "hello", "document_ids": [doc["id"]]},
    ).raise_for_status().json()
    assert scoped["status"] != "chitchat"
    assert len(env.services.indexes.calls) >= 1

    # 2. Non-chitchat real query reuses the cached query embedding (embedder.query called ONCE across router + RAG).
    embed_calls = []
    real_query = env.services.embedder.query

    def spy_query(text):
        embed_calls.append(text)
        return real_query(text)

    monkeypatch.setattr(env.services.embedder, "query", spy_query)
    # Warm anchors once so embed_calls only measures query embedding.
    env.services.rag.chitchat_router._ensure_anchors()
    embed_calls.clear()
    env.services.rag._embed_cache.clear()

    rag_resp = env.client.post(
        "/v1/chat",
        headers=env.auth("alice"),
        json={"question": "Standard greeting policy logged hours?"},
    ).raise_for_status().json()
    assert rag_resp["status"] == "answered"
    assert len(embed_calls) == 1

    # 3. Chitchat turn inside a conversation is excluded from contextualization history on the next RAG turn.
    conv = env.client.post(
        "/v1/chat", headers=env.auth("alice"), json={"question": "hello"},
    ).raise_for_status().json()
    assert conv["status"] == "chitchat"

    seen_histories = []
    real_ctx = env.services.gateway.contextualize

    def spy_ctx(question, history):
        seen_histories.append(list(history))
        return real_ctx(question, history)

    monkeypatch.setattr(env.services.gateway, "contextualize", spy_ctx)
    env.client.post(
        "/v1/chat",
        headers=env.auth("alice"),
        json={"conversation_id": conv["conversation_id"], "question": "What about its deadline?"},
    ).raise_for_status()
    assert seen_histories == []
