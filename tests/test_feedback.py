import json


def test_feedback_lifecycle_acl_and_evaluation_flywheel(env):
    # 1. Upload a private document owned by alice (not shared with operator) and ask a question.
    uploaded = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("secret.txt", b"The internal approval deadline is 48 hours.", "text/plain")},
        data={"title": "secret.txt", "visibility": "private"},
    )
    assert uploaded.status_code == 202
    assert env.process() is True

    chat_res = env.client.post(
        "/v1/chat",
        headers=env.auth("alice"),
        json={"question": "What is the internal approval deadline?"},
    )
    assert chat_res.status_code == 200
    body = chat_res.json()
    assert body["message_id"]
    msg_id = body["message_id"]
    conv_id = body["conversation_id"]

    # 2. Another user cannot submit or delete feedback on alice's message.
    other_put = env.client.put(
        f"/v1/messages/{msg_id}/feedback",
        headers=env.auth("bob"),
        json={"rating": "up"},
    )
    assert other_put.status_code == 404
    other_del = env.client.delete(f"/v1/messages/{msg_id}/feedback", headers=env.auth("bob"))
    assert other_del.status_code == 404

    # 3. Alice gives thumbs-up, then changes to thumbs-down with reason + comment.
    up_res = env.client.put(
        f"/v1/messages/{msg_id}/feedback",
        headers=env.auth("alice"),
        json={"rating": "up"},
    )
    assert up_res.status_code == 200
    assert up_res.json()["rating"] == "up"
    assert up_res.json()["reason"] is None

    down_res = env.client.put(
        f"/v1/messages/{msg_id}/feedback",
        headers=env.auth("alice"),
        json={"rating": "down", "reason": "bad_citation", "comment": "Thiếu trích dẫn bảng gốc"},
    )
    assert down_res.status_code == 200
    down_data = down_res.json()
    assert down_data["rating"] == "down"
    assert down_data["reason"] == "bad_citation"
    assert down_data["comment"] == "Thiếu trích dẫn bảng gốc"

    # 4. Conversation history returns message_id + saved feedback.
    hist = env.client.get(f"/v1/conversations/{conv_id}", headers=env.auth("alice"))
    assert hist.status_code == 200
    turns = hist.json()
    assert len(turns) == 1
    assert turns[0]["message_id"] == msg_id
    assert turns[0]["feedback"]["rating"] == "down"
    assert turns[0]["feedback"]["reason"] == "bad_citation"

    # 5. Also test SSE /v1/chat/stream returns message_id and can be rated up.
    stream_res = env.client.post(
        "/v1/chat/stream",
        headers=env.auth("alice"),
        json={"question": "Xin chào!", "conversation_id": conv_id},
    )
    assert stream_res.status_code == 200
    result_event = None
    for block in stream_res.text.strip().split("\n\n"):
        lines = block.splitlines()
        if any(line.startswith("event: result") for line in lines):
            data_line = next(line[5:].strip() for line in lines if line.startswith("data:"))
            result_event = json.loads(data_line)
    assert result_event is not None and result_event["message_id"]
    msg2_id = result_event["message_id"]
    assert env.client.put(
        f"/v1/messages/{msg2_id}/feedback",
        headers=env.auth("alice"),
        json={"rating": "up"},
    ).status_code == 200

    # 6. Feedback evaluation endpoint RBAC & ACL masking.
    assert env.client.get("/v1/evaluations/feedback", headers=env.auth("alice")).status_code == 403

    op_report = env.client.get("/v1/evaluations/feedback", headers=env.auth("operator"))
    assert op_report.status_code == 200
    op_data = op_report.json()
    assert op_data["summary"]["total"] == 2
    assert op_data["summary"]["up"] == 1
    assert op_data["summary"]["down"] == 1
    assert op_data["summary"]["satisfaction_rate"] == 0.5
    assert op_data["summary"]["by_reason"] == {"bad_citation": 1}
    by_msg = {item["message_id"]: item for item in op_data["items"]}
    # Operator has no read access to alice's private document -> question/answer masked!
    assert by_msg[msg_id]["readable"] is False
    assert "48 hours" not in by_msg[msg_id]["answer"]

    # Admin can inspect full readable details and filter by rating=down.
    admin_down = env.client.get("/v1/evaluations/feedback?rating=down", headers=env.auth("admin"))
    assert admin_down.status_code == 200
    admin_items = admin_down.json()["items"]
    assert len(admin_items) == 1
    assert admin_items[0]["message_id"] == msg_id
    assert admin_items[0]["readable"] is True
    assert "approval deadline" in admin_items[0]["question"]

    # 7. Deleting feedback and deleting conversation work cleanly.
    del_fb = env.client.delete(f"/v1/messages/{msg2_id}/feedback", headers=env.auth("alice"))
    assert del_fb.status_code == 200
    del_conv = env.client.delete(f"/v1/conversations/{conv_id}", headers=env.auth("alice"))
    assert del_conv.status_code == 200
    after = env.client.get("/v1/evaluations/feedback", headers=env.auth("admin")).json()
    assert after["summary"]["total"] == 0
