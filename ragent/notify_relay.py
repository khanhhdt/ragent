"""Lightweight Gmail / SMTP Notification Relay for Ragent Agent Webhooks.

Receives HMAC-SHA256 signed webhook deliveries from `worker-agent` (`AGENT_WEBHOOK_URL`),
verifies `X-Ragent-Signature`, formats Vietnamese plain-text + HTML emails, and delivers via
Gmail SMTP (STARTTLS port 587) using `GMAIL_USER` + `GMAIL_APP_PASSWORD`.
"""

from __future__ import annotations

import hmac
import html
import json
import logging
import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any, Callable

from fastapi import FastAPI, Header, HTTPException, Request

from ragent.agent.notifications import sign_webhook_payload

logger = logging.getLogger("ragent.notify_relay")

WORKFLOW_LABELS: dict[str, str] = {
    "purchase": "Mua hàng",
    "it-ticket": "Ticket IT",
    "expense-claim": "Thanh toán chi phí",
    "leave-request": "Đăng ký nghỉ phép",
    "access-request": "Xin cấp quyền hệ thống",
    "document-publish": "Ban hành tài liệu",
    "onboarding": "Onboarding nhân sự mới",
    "vendor-contract": "Duyệt nhà cung cấp / Hợp đồng",
}

EVENT_TITLES: dict[str, str] = {
    "approval_requested": "Yêu cầu phê duyệt mới",
    "approval_escalated": "Chuyển cấp phê duyệt tiếp theo",
    "approval_sla_warning": "Cảnh báo sắp quá hạn duyệt (SLA)",
    "changes_requested": "Người duyệt yêu cầu bổ sung thông tin",
    "decision_approve": "Yêu cầu đã được phê duyệt",
    "decision_reject": "Yêu cầu đã bị từ chối",
    "run_succeeded": "Yêu cầu nghiệp vụ đã hoàn tất",
    "access_revoked": "Đã thu hồi quyền truy cập có thời hạn (JIT)",
    "needs_reconciliation": "[KHẨN] Cần Admin đối soát hệ thống đích",
}

ROLE_LABELS: dict[str, str] = {
    "manager": "Quản lý phòng ban (Manager)",
    "admin": "Quản trị viên (Admin)",
    "operator": "Vận hành (Operator)",
}


def _split_emails(raw: str) -> list[str]:
    return [item.strip() for item in raw.split(",") if item.strip() and "@" in item]


@dataclass(frozen=True)
class RelayConfig:
    webhook_secret: str
    smtp_host: str
    smtp_port: int
    smtp_use_tls: bool
    gmail_user: str
    gmail_app_password: str
    from_name: str
    default_emails: tuple[str, ...]
    manager_emails: tuple[str, ...]
    admin_emails: tuple[str, ...]
    web_url: str

    @property
    def smtp_configured(self) -> bool:
        return bool(self.gmail_user and self.gmail_app_password)

    @classmethod
    def from_env(cls) -> RelayConfig:
        gmail_user = os.environ.get("GMAIL_USER", "").strip()
        # Google displays App Passwords in 4-char space-separated groups; strip whitespace cleanly.
        app_password = "".join(os.environ.get("GMAIL_APP_PASSWORD", "").split())
        default_raw = os.environ.get("NOTIFY_DEFAULT_EMAIL", "").strip() or gmail_user
        return cls(
            webhook_secret=os.environ.get("AGENT_WEBHOOK_SECRET", "").strip(),
            smtp_host=os.environ.get("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com",
            smtp_port=int(os.environ.get("SMTP_PORT", "587")),
            smtp_use_tls=os.environ.get("SMTP_USE_TLS", "true").strip().lower() not in {"0", "false", "no"},
            gmail_user=gmail_user,
            gmail_app_password=app_password,
            from_name=os.environ.get("NOTIFY_FROM_NAME", "Ragent Workflow").strip() or "Ragent Workflow",
            default_emails=tuple(_split_emails(default_raw)),
            manager_emails=tuple(_split_emails(os.environ.get("NOTIFY_MANAGER_EMAIL", ""))),
            admin_emails=tuple(_split_emails(os.environ.get("NOTIFY_ADMIN_EMAIL", ""))),
            web_url=os.environ.get("NOTIFY_WEB_URL", "http://localhost:3000").strip().rstrip("/"),
        )


def resolve_recipients(config: RelayConfig, payload: dict[str, Any], recipient_role: str | None = None) -> list[str]:
    role = (recipient_role or payload.get("recipient_role") or payload.get("required_role") or "").strip().casefold()
    if role == "admin" and config.admin_emails:
        return list(config.admin_emails)
    if role == "manager" and config.manager_emails:
        return list(config.manager_emails)
    if config.default_emails:
        return list(config.default_emails)
    return [config.gmail_user] if config.gmail_user else []


def format_email(config: RelayConfig, event_type: str, payload: dict[str, Any]) -> tuple[str, str, str]:
    workflow_id = str(payload.get("workflow_id") or "workflow")
    workflow_label = WORKFLOW_LABELS.get(workflow_id, workflow_id)
    event_title = EVENT_TITLES.get(event_type, f"Thông báo sự kiện: {event_type}")
    run_id = str(payload.get("run_id") or "")
    status = str(payload.get("status") or "")
    required_role = str(payload.get("required_role") or payload.get("recipient_role") or "")
    role_label = ROLE_LABELS.get(required_role, required_role)
    step_order = payload.get("step_order")
    total_steps = payload.get("total_steps")
    comment = payload.get("comment")
    remaining_seconds = payload.get("remaining_seconds")
    receipt = payload.get("receipt")
    result_info = payload.get("result")

    subject = f"[Ragent] {event_title} — {workflow_label}"
    if run_id:
        subject = f"{subject} (#{run_id[:8]})"

    rows: list[tuple[str, str]] = [
        ("Sự kiện", event_title),
        ("Quy trình", f"{workflow_label} ({workflow_id})"),
        ("Mã yêu cầu", run_id or "—"),
        ("Trạng thái hiện tại", status or "—"),
    ]
    if role_label:
        rows.append(("Cấp xử lý", role_label))
    if step_order is not None:
        step_text = f"Bước {step_order}/{total_steps}" if total_steps else f"Bước {step_order}"
        rows.append(("Bước duyệt", step_text))
    if remaining_seconds is not None:
        mins = max(1, int(round(float(remaining_seconds) / 60.0)))
        rows.append(("Thời gian còn lại", f"~{mins} phút trước khi hết hạn SLA"))
    if comment:
        rows.append(("Ghi chú người duyệt", str(comment)))
    if isinstance(receipt, dict) and receipt:
        receipt_str = ", ".join(f"{k}={v}" for k, v in receipt.items())
        rows.append(("Biên nhận hệ thống", receipt_str))
    if isinstance(result_info, dict) and result_info:
        detail = result_info.get("detail") or result_info.get("code") or json.dumps(result_info, ensure_ascii=False)
        rows.append(("Chi tiết", str(detail)))

    plain_lines = [
        f"Ragent Enterprise AI — {event_title}",
        "-" * 52,
        *[f"{label}: {val}" for label, val in rows],
        "",
        f"Mở giao diện xử lý tại: {config.web_url}",
    ]
    plain_body = "\n".join(plain_lines)

    html_rows = "".join(
        f'<tr><td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;color:#4b5563;font-weight:600;white-space:nowrap;">{html.escape(label)}</td>'
        f'<td style="padding:8px 12px;border-bottom:1px solid #e5e7eb;color:#111827;">{html.escape(val)}</td></tr>'
        for label, val in rows
    )
    accent = "#dc2626" if event_type in {"needs_reconciliation", "decision_reject", "approval_sla_warning"} else "#2563eb"
    html_body = f"""<!doctype html>
<html lang="vi">
  <body style="margin:0;padding:24px;background:#f3f4f6;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
    <div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:12px;overflow:hidden;border:1px solid #e5e7eb;">
      <div style="background:{accent};color:#ffffff;padding:18px 24px;">
        <div style="font-size:12px;opacity:0.9;text-transform:uppercase;letter-spacing:0.06em;">Ragent Enterprise Workflow</div>
        <h2 style="margin:4px 0 0;font-size:18px;font-weight:600;">{html.escape(event_title)}</h2>
      </div>
      <div style="padding:20px 24px;">
        <table style="width:100%;border-collapse:collapse;font-size:14px;">
          {html_rows}
        </table>
        <div style="margin-top:22px;text-align:center;">
          <a href="{html.escape(config.web_url)}" style="display:inline-block;background:{accent};color:#ffffff;text-decoration:none;padding:10px 22px;border-radius:8px;font-weight:600;font-size:14px;">
            Mở Ragent Web UI
          </a>
        </div>
        <p style="margin-top:18px;font-size:12px;color:#6b7280;text-align:center;">
          Email tự động từ hệ thống Ragent. Dữ liệu nhạy cảm (PII) đã được ẩn theo chính sách bảo mật.
        </p>
      </div>
    </div>
  </body>
</html>"""
    return subject, plain_body, html_body


def send_smtp_email(
    config: RelayConfig,
    recipients: list[str],
    subject: str,
    plain_body: str,
    html_body: str,
) -> None:
    msg = EmailMessage()
    msg["From"] = f"{config.from_name} <{config.gmail_user}>"
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = subject
    msg.set_content(plain_body, subtype="plain", charset="utf-8")
    msg.add_alternative(html_body, subtype="html", charset="utf-8")

    with smtplib.SMTP(config.smtp_host, config.smtp_port, timeout=15) as server:
        server.ehlo()
        if config.smtp_use_tls:
            server.starttls(context=ssl.create_default_context())
            server.ehlo()
        server.login(config.gmail_user, config.gmail_app_password)
        server.send_message(msg)


def create_app(
    config: RelayConfig | None = None,
    sender: Callable[[RelayConfig, list[str], str, str, str], None] | None = None,
) -> FastAPI:
    cfg = config or RelayConfig.from_env()
    deliver = sender or send_smtp_email
    app = FastAPI(title="Ragent Gmail Notification Relay", version="0.1.0")

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "smtp_configured": cfg.smtp_configured,
            "smtp_host": cfg.smtp_host,
            "smtp_port": cfg.smtp_port,
            "default_recipients": len(cfg.default_emails),
        }

    @app.post("/webhook")
    async def receive_webhook(
        request: Request,
        x_ragent_event: str = Header(default="", alias="X-Ragent-Event"),
        x_ragent_signature: str = Header(default="", alias="X-Ragent-Signature"),
        x_ragent_delivery: str = Header(default="", alias="X-Ragent-Delivery"),
        x_ragent_recipient_role: str = Header(default="", alias="X-Ragent-Recipient-Role"),
    ):
        raw_body = await request.body()
        if cfg.webhook_secret:
            expected = sign_webhook_payload(cfg.webhook_secret, raw_body)
            if not x_ragent_signature or not hmac.compare_digest(x_ragent_signature, expected):
                raise HTTPException(401, "Invalid webhook signature")

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            raise HTTPException(400, "Invalid JSON payload") from None
        if not isinstance(payload, dict):
            raise HTTPException(400, "Webhook payload must be a JSON object")

        event_type = x_ragent_event or str(payload.get("event_type") or "unknown")
        if not cfg.smtp_configured:
            raise HTTPException(503, "Gmail SMTP is not configured (set GMAIL_USER and GMAIL_APP_PASSWORD)")

        recipients = resolve_recipients(cfg, payload, x_ragent_recipient_role or None)
        if not recipients:
            raise HTTPException(503, "No notification recipient email configured")

        subject, plain_body, html_body = format_email(cfg, event_type, payload)
        try:
            deliver(cfg, recipients, subject, plain_body, html_body)
        except Exception as error:
            logger.exception("notify_relay_smtp_failed delivery=%s event=%s", x_ragent_delivery, event_type)
            raise HTTPException(502, f"SMTP delivery failed: {type(error).__name__}") from None

        logger.info(
            "notify_relay_sent delivery=%s event=%s recipients=%s",
            x_ragent_delivery,
            event_type,
            len(recipients),
        )
        return {"status": "sent", "event": event_type, "recipients": recipients}

    return app
