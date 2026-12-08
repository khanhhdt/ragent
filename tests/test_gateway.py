import json

import httpx

from ragent.config import Settings
from ragent.gateway import APIGateway
from ragent.indexes import Chunk


def test_api_gateway_retries_transient_failure_and_reads_streamed_json():
    attempts = 0

    def respond(request: httpx.Request):
        nonlocal attempts
        attempts += 1
        payload = json.loads(request.content)
        assert payload["stream"] and payload["stream_options"]["include_usage"]
        assert payload["model"] == "model-under-test"
        if attempts == 1:
            return httpx.Response(503)
        answer = json.dumps({"status": "answered", "claims": [
            {"statement": "48 hours", "source_id": "chunk-1", "quote": "48 hours"},
        ]})
        events = [
            {"choices": [{"delta": {"content": answer[:20]}}]},
            {"choices": [{"delta": {"content": answer[20:]}}]},
            {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 25}},
        ]
        sse = "".join(f"data: {json.dumps(event)}\n\n" for event in events) + "data: [DONE]\n\n"
        return httpx.Response(200, content=sse)

    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-under-test"))
    gateway.client = httpx.Client(base_url="https://model.example/v1/", transport=httpx.MockTransport(respond))
    result = gateway.ground("What is the deadline?", [
        Chunk("chunk-1", "tenant-1", "version-1", "The deadline is 48 hours.", None),
    ])
    assert result.claims[0].quote == "48 hours"
    assert attempts == 2



def test_api_gateway_uses_json_schema_and_falls_back_to_json_object():
    seen_formats = []

    def respond(request: httpx.Request):
        payload = json.loads(request.content)
        fmt = payload["response_format"]["type"]
        seen_formats.append(fmt)
        if fmt == "json_schema":
            return httpx.Response(400, json={"error": "json_schema unsupported"})
        body = json.dumps({"status": "answered", "claims": [
            {"statement": "BERT stands for Bidirectional Encoder Representations from Transformers.",
             "source_id": "c1",
             "quote": "BERT, which stands for Bidirectional Encoder Representations from Transformers."},
        ]})
        sse = f"data: {json.dumps({'choices': [{'delta': {'content': body}}]})}\n\ndata: [DONE]\n\n"
        return httpx.Response(200, content=sse)

    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-under-test"))
    gateway.client = httpx.Client(base_url="https://model.example/v1/", transport=httpx.MockTransport(respond))
    chunk = Chunk("c1", "t", "v", "BERT, which stands for Bidirectional Encoder Representations from Transformers.", 1)

    res1 = gateway.ground("What is BERT?", [chunk])
    assert res1.status == "answered" and len(res1.claims) == 1
    assert seen_formats == ["json_schema", "json_object"]
    assert gateway._supports_json_schema is False

    # Subsequent calls go straight to json_object without wasting a 400 round-trip.
    res2 = gateway.ground("What is BERT?", [chunk])
    assert res2.status == "answered"
    assert seen_formats == ["json_schema", "json_object", "json_object"]


def test_quote_matches_chunk_handles_outer_quotes_and_ordered_ellipsis_safely():
    from ragent.rag.retrieval import _quote_matches_chunk

    text = "Abstract We introduce BERT, which stands for Bidirectional Encoder Representations from Transformers."
    assert _quote_matches_chunk("BERT, which stands for Bidirectional Encoder Representations from Transformers.", text)
    assert _quote_matches_chunk('"BERT, which stands for Bidirectional Encoder Representations from Transformers."', text)
    assert _quote_matches_chunk("BERT... stands for Bidirectional Encoder Representations from Transformers.", text)
    # Out-of-order ellipsis or forged text MUST still be rejected.
    assert not _quote_matches_chunk("Transformers... introduce BERT", text)
    assert not _quote_matches_chunk("BERT... stands for GPT-5", text)
    assert not _quote_matches_chunk("AB... CD", text)
