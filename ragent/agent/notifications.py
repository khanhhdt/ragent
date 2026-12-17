import hashlib
import hmac
import json
import logging

import httpx
from sqlalchemy import select

from ragent.agent.redaction import redact_dict
from ragent.models import AgentRun, NotificationOutbox, utcnow
from ragent.notifications import notify_agent_event

logger = logging.getLogger("ragent")
MAX_NOTIFICATION_ATTEMPTS = 4


def sign_webhook_payload(secret: str, body: bytes) -> str:
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def enqueue_notification(
    db,
    run: AgentRun,
    event_type: str,
    payload: dict,
    *,
    recipient_role: str | None = None,
    recipient_id: str | None = None,
    settings=None,
) -> NotificationOutbox:
    webhook_url = getattr(settings, "agent_webhook_url", "") if settings else ""
    channel = "webhook" if webhook_url else "log"
    safe_payload = redact_dict({
        "event_type": event_type,
        "tenant_id": run.tenant_id,
        "run_id": run.id,
        "workflow_id": run.workflow_id,
        "status": run.status,
        **({"recipient_role": recipient_role} if recipient_role else {}),
        **payload,
    }) or {}
    row = NotificationOutbox(
        tenant_id=run.tenant_id,
        run_id=run.id,
        event_type=event_type,
        recipient_role=recipient_role,
        recipient_id=recipient_id,
        channel=channel,
        payload=safe_payload,
        status="queued",
        attempts=0,
    )
    db.add(row)
    try:
        notify_agent_event(
            db,
            run,
            event_type,
            payload if isinstance(payload, dict) else {},
            recipient_role=recipient_role,
            recipient_id=recipient_id,
        )
    except Exception:
        logger.exception("in_app_notification_failed event=%s run_id=%s", event_type, run.id)
    return row


def dispatch_notifications(services, *, limit: int = 50, http_client: httpx.Client | None = None) -> dict[str, int]:
    sent = 0
    failed = 0
    webhook_url = getattr(services.settings, "agent_webhook_url", "")
    webhook_secret = (
        services.settings.agent_webhook_secret.get_secret_value()
        if hasattr(services.settings, "agent_webhook_secret") else ""
    )

    with services.sessions.begin() as db:
        rows = list(db.scalars(
            select(NotificationOutbox)
            .where(
                NotificationOutbox.status == "queued",
                NotificationOutbox.attempts < MAX_NOTIFICATION_ATTEMPTS,
            )
            .order_by(NotificationOutbox.created_at.asc(), NotificationOutbox.id.asc())
            .limit(limit)
            .with_for_update(skip_locked=True)
        ))
        if not rows:
            return {"sent": 0, "failed": 0}

        client = http_client
        owns_client = False
        if client is None and any(row.channel == "webhook" for row in rows) and webhook_url:
            client = httpx.Client(timeout=httpx.Timeout(6.0, connect=3.0))
            owns_client = True

        try:
            for row in rows:
                now = utcnow()
                row.attempts += 1
                if row.channel == "webhook" and webhook_url and client is not None:
                    body = json.dumps(row.payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
                    headers = {
                        "Content-Type": "application/json",
                        "X-Ragent-Event": row.event_type,
                        "X-Ragent-Delivery": row.id,
                    }
                    if row.recipient_role:
                        headers["X-Ragent-Recipient-Role"] = row.recipient_role
                    if webhook_secret:
                        headers["X-Ragent-Signature"] = sign_webhook_payload(webhook_secret, body)
                    try:
                        response = client.post(webhook_url, content=body, headers=headers)
                        response.raise_for_status()
                        row.status = "sent"
                        row.sent_at = now
                        row.last_error = None
                        sent += 1
                    except Exception as error:
                        row.last_error = str(error)[:300]
                        if row.attempts >= MAX_NOTIFICATION_ATTEMPTS:
                            row.status = "failed"
                            failed += 1
                else:
                    logger.info(
                        "agent_notification event=%s run_id=%s role=%s recipient=%s",
                        row.event_type,
                        row.run_id,
                        row.recipient_role,
                        row.recipient_id,
                    )
                    row.status = "sent"
                    row.sent_at = now
                    row.last_error = None
                    sent += 1
        finally:
            if owns_client and client is not None:
                client.close()

    return {"sent": sent, "failed": failed}
