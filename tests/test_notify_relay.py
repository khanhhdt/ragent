import json

import httpx
from fastapi.testclient import TestClient

from ragent.agent.notifications import dispatch_notifications, sign_webhook_payload
from ragent.notify_relay import RelayConfig, create_app, format_email, resolve_recipients


def _make_config(**overrides) -> RelayConfig:
    base = dict(
        webhook_secret="relay-test-secret",
        smtp_host="smtp.gmail.com",
        smtp_port=587,
        smtp_use_tls=True,
        gmail_user="sender@gmail.com",
        gmail_app_password="abcdefghijklmnop",
        from_name="Ragent Workflow",
        default_emails=("default@gmail.com",),
        manager_emails=("mgr@gmail.com",),
        admin_emails=("admin@gmail.com",),
        web_url="http://localhost:3000",
    )
    base.update(overrides)
    return RelayConfig(**base)


def test_relay_config_strips_app_password_spaces(monkeypatch):
    monkeypatch.setenv("GMAIL_USER", "bot@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setenv("NOTIFY_DEFAULT_EMAIL", "")
    cfg = RelayConfig.from_env()
    assert cfg.smtp_configured is True
    assert cfg.gmail_app_password == "abcdefghijklmnop"
    assert cfg.default_emails == ("bot@gmail.com",)


def test_relay_hmac_signature_role_routing_and_html_escaping():
    sent: list[dict] = []

    def fake_sender(_cfg, recipients, subject, plain_body, html_body):
        sent.append({
            "recipients": recipients,
            "subject": subject,
            "plain": plain_body,
            "html": html_body,
        })

    cfg = _make_config()
    client = TestClient(create_app(cfg, sender=fake_sender))
    assert client.get("/health").json()["smtp_configured"] is True

    payload = {
        "event_type": "approval_requested",
        "workflow_id": "document-publish",
        "run_id": "11111111-2222-3333-4444-555555555555",
        "status": "pending_approval",
        "required_role": "admin",
        "comment": "<script>alert(1)</script> Kiểm tra kỹ",
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")

    # Missing or invalid signature -> 401
    assert client.post("/webhook", content=raw, headers={"X-Ragent-Event": "approval_requested"}).status_code == 401
    assert client.post(
        "/webhook",
        content=raw,
        headers={"X-Ragent-Event": "approval_requested", "X-Ragent-Signature": "sha256=deadbeef"},
    ).status_code == 401

    # Valid signature -> 200 and routed to admin_emails with escaped HTML
    sig = sign_webhook_payload(cfg.webhook_secret, raw)
    resp = client.post(
        "/webhook",
        content=raw,
        headers={
            "X-Ragent-Event": "approval_requested",
            "X-Ragent-Signature": sig,
            "X-Ragent-Recipient-Role": "admin",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["recipients"] == ["admin@gmail.com"]
    assert len(sent) == 1
    assert "Ban hành tài liệu" in sent[0]["subject"]
    assert "<script>" not in sent[0]["html"]
    assert "&lt;script&gt;" in sent[0]["html"]
    assert "http://localhost:3000" in sent[0]["html"]

    # Manager routing vs default fallback
    assert resolve_recipients(cfg, {}, "manager") == ["mgr@gmail.com"]
    assert resolve_recipients(cfg, {}, None) == ["default@gmail.com"]


def test_relay_503_when_gmail_not_configured():
    cfg = _make_config(gmail_user="", gmail_app_password="")
    client = TestClient(create_app(cfg))
    assert client.get("/health").json()["smtp_configured"] is False
    raw = json.dumps({"event_type": "approval_requested"}).encode("utf-8")
    sig = sign_webhook_payload(cfg.webhook_secret, raw)
    r = client.post("/webhook", content=raw, headers={"X-Ragent-Signature": sig})
    assert r.status_code == 503


def test_end_to_end_outbox_to_gmail_relay(env):
    sent: list[dict] = []

    def fake_sender(_cfg, recipients, subject, plain_body, html_body):
        sent.append({"recipients": recipients, "subject": subject, "plain": plain_body})

    secret = "e2e-gmail-secret"
    relay_cfg = _make_config(webhook_secret=secret)
    relay_client = TestClient(create_app(relay_cfg, sender=fake_sender))

    env.services.settings.agent_webhook_url = "http://notify-relay/webhook"
    env.services.settings.agent_webhook_secret = type(env.services.settings.agent_webhook_secret)(secret)

    # Create a purchase run -> enqueues approval_requested for manager
    r = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
        headers=env.auth("alice"),
    )
    assert r.status_code == 202
    for _ in range(10):
        if not env.process():
            break

    # Dispatch outbox directly into the Gmail relay ASGI app
    res = dispatch_notifications(env.services, http_client=relay_client)
    assert res["sent"] >= 1
    assert res["failed"] == 0
    assert len(sent) >= 1
    assert sent[0]["recipients"] == ["mgr@gmail.com"]
    assert "Mua hàng" in sent[0]["subject"]

    # Verify formatting for SLA warning and changes_requested
    subj, plain, _ = format_email(relay_cfg, "approval_sla_warning", {
        "workflow_id": "expense-claim",
        "run_id": "aaaa1111-2222-3333-4444-555555555555",
        "status": "pending_approval",
        "remaining_seconds": 900,
    })
    assert "SLA" in subj and "15 phút" in plain
