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
