import json

import httpx

from ragent.config import Settings
from ragent.gateway import APIGateway, StatementStreamParser
from ragent.indexes import Chunk


def test_api_gateway_retries_transient_failure_and_reads_streamed_json():
    attempts = 0

    def respond(request: httpx.Request):
        nonlocal attempts
        attempts += 1
        payload = json.loads(request.content)
        assert payload["stream"] and payload["stream_options"]["include_usage"]
        assert payload["model"] == "model-under-test"
        assert payload["temperature"] == 0.0
        assert payload["max_tokens"] == 2048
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


def test_statement_stream_parser_handles_escapes_unicode_and_ignores_quotes():
    payload = (
        "```json\n"
        '{"status":"answered","claims":['
        '{"quote":"Fake \\"statement\\": \\"do not emit\\"","source_id":"c1",'
        '"statement":"Xin ch\\u00e0o \\"b\\u1ea1n\\"\\nD\\u00f2ng 2 \\uD83D\\uDE00"},'
        '{"statement":"Ý thứ hai","source_id":"c2","quote":"another quote"}'
        "]}\n```"
    )
    parser = StatementStreamParser()
    deltas: list[str] = []
    # Feed 2 characters at a time to exercise escape/unicode boundaries across chunks.
    for i in range(0, len(payload), 2):
        piece = parser.feed(payload[i:i + 2])
        if piece:
            deltas.append(piece)

    assert len(deltas) > 5
    assert "".join(deltas) == 'Xin chào "bạn"\nDòng 2 😀\nÝ thứ hai'


def test_api_gateway_ground_stream_emits_deltas_and_validates_grounding():
    answer = json.dumps(
        {
            "status": "answered",
            "claims": [
                {"statement": "Thời hạn duyệt là 48 giờ.", "source_id": "chunk-1", "quote": "48 giờ"},
                {"statement": "Áp dụng cho mọi phòng ban.", "source_id": "chunk-1", "quote": "mọi phòng ban"},
            ],
        },
        ensure_ascii=False,
    )

    def respond(_request: httpx.Request):
        chunks = [answer[i:i + 10] for i in range(0, len(answer), 10)]
        sse = "".join(
            f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]}, ensure_ascii=False)}\n\n"
            for piece in chunks
        ) + "data: [DONE]\n\n"
        return httpx.Response(200, content=sse.encode("utf-8"))

    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-under-test"))
    gateway.client = httpx.Client(base_url="https://model.example/v1/", transport=httpx.MockTransport(respond))
    deltas: list[str] = []
    grounding = None
    for event_type, data in gateway.ground_stream(
        "Thời hạn duyệt là bao lâu?",
        [Chunk("chunk-1", "tenant-1", "version-1", "Thời hạn duyệt là 48 giờ cho mọi phòng ban.", 1)],
    ):
        if event_type == "delta":
            deltas.append(data)
        elif event_type == "grounding":
            grounding = data

    assert len(deltas) >= 2
    assert "".join(deltas) == "Thời hạn duyệt là 48 giờ.\nÁp dụng cho mọi phòng ban."
    assert grounding is not None
    assert grounding.status == "answered"
    assert len(grounding.claims) == 2


def test_chat_stream_endpoint_emits_delta_events(env):
    from ragent.gateway import Claim, Grounding

    uploaded = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("policy.txt", b"The approval deadline is 48 hours for all requests.", "text/plain")},
        data={"title": "Approval Policy", "visibility": "tenant"},
    )
    assert uploaded.status_code == 202
    assert env.process() >= 1

    original_gateway = env.services.rag.gateway

    class StreamingMockGateway:
        model = "streaming-mock"

        def ground_stream(self, _question, chunks):
            yield "delta", "Thời hạn duyệt "
            yield "delta", "là 48 giờ."
            yield "grounding", Grounding(
                status="answered",
                claims=[Claim(statement="Thời hạn duyệt là 48 giờ.", source_id=chunks[0].id, quote="48 hours")],
            )

    env.services.rag.gateway = StreamingMockGateway()
    env.services.gateway = env.services.rag.gateway
    try:
        res = env.client.post(
            "/v1/chat/stream",
            headers=env.auth("alice"),
            json={"question": "What is the approval deadline?"},
        )
    finally:
        env.services.rag.gateway = original_gateway
        env.services.gateway = original_gateway

    assert res.status_code == 200
    events = []
    for block in res.text.strip().split("\n\n"):
        lines = block.splitlines()
        name = next((line[6:].strip() for line in lines if line.startswith("event:")), "")
        data_line = next((line[5:].strip() for line in lines if line.startswith("data:")), "{}")
        events.append((name, json.loads(data_line)))

    event_names = [name for name, _ in events]
    assert "delta" in event_names
    assert "result" in event_names
    assert "done" in event_names
    deltas = [payload["text"] for name, payload in events if name == "delta"]
    assert deltas == ["Thời hạn duyệt ", "là 48 giờ."]
    result_payload = next(payload for name, payload in events if name == "result")
    assert result_payload["status"] == "answered"
    assert result_payload["answer"] == "Thời hạn duyệt là 48 giờ."
    assert len(result_payload["citations"]) == 1


def test_continuous_answer_schema_streams_without_interleaving_quotes_and_emits_verifying():
    body = json.dumps(
        {
            "status": "answered",
            "answer": "Thời hạn duyệt là **48 giờ**.\n\n- Áp dụng cho mọi phòng ban.",
            "citations": [
                {"source_id": "chunk-1", "quote": "48 giờ cho mọi phòng ban"},
            ],
        },
        ensure_ascii=False,
    )

    def respond(_request: httpx.Request):
        chunks = [body[i:i + 8] for i in range(0, len(body), 8)]
        sse = "".join(
            f"data: {json.dumps({'choices': [{'delta': {'content': piece}}]}, ensure_ascii=False)}\n\n"
            for piece in chunks
        ) + "data: [DONE]\n\n"
        return httpx.Response(200, content=sse.encode("utf-8"))

    gateway = APIGateway(Settings(llm_mode="api", llm_model="model-under-test"))
    gateway.client = httpx.Client(base_url="https://model.example/v1/", transport=httpx.MockTransport(respond))

    events = list(
        gateway.ground_stream(
            "Thời hạn duyệt là bao lâu?",
            [Chunk("chunk-1", "tenant-1", "version-1", "Thời hạn duyệt là 48 giờ cho mọi phòng ban.", 1)],
        )
    )
    deltas = [data for kind, data in events if kind == "delta"]
    stages = [data for kind, data in events if kind == "stage"]
    grounding = next(data for kind, data in events if kind == "grounding")

    assert "".join(deltas) == "Thời hạn duyệt là **48 giờ**.\n\n- Áp dụng cho mọi phòng ban."
    assert stages == ["verifying"]
    # Verifying stage fires AFTER all answer deltas finish and BEFORE grounding completes.
    last_delta_idx = max(idx for idx, (kind, _) in enumerate(events) if kind == "delta")
    stage_idx = next(idx for idx, (kind, _) in enumerate(events) if kind == "stage")
    assert stage_idx == last_delta_idx + 1
    assert grounding.status == "answered"
    assert grounding.answer == "Thời hạn duyệt là **48 giờ**.\n\n- Áp dụng cho mọi phòng ban."
    assert len(grounding.citations) == 1
    assert grounding.citations[0].quote == "48 giờ cho mọi phòng ban"
