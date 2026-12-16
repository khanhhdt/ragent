"""Jira Cloud / Data Center ITSM Connector Bridge for Ragent `it-ticket` workflow.

Implements the idempotent Ragent `HTTPConnectorAdapter` REST contract:
  - GET  /tickets/{tenant_id}/{execution_key}  (idempotency & admin reconciliation lookup)
  - PUT  /tickets/{tenant_id}/{execution_key}  (create Jira issue once, bound to payload_hash)
  - GET  /health[?verify=1]                    (liveness + optional live Jira auth/project check)
"""

from __future__ import annotations

import base64
import logging
import os
import secrets
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ragent.agent.sandbox import payload_hash
from ragent.contracts import TicketProposal
from ragent.db import sessions
from ragent.models import SandboxOrder

logger = logging.getLogger("ragent.jira_bridge")


@dataclass(frozen=True)
class JiraBridgeConfig:
    connector_token: str
    database_url: str
    jira_base_url: str
    jira_email: str
    jira_api_token: str
    jira_project_key: str
    jira_issue_type: str
    jira_api_version: str
    web_url: str
    timeout_seconds: float = 15.0

    @property
    def jira_configured(self) -> bool:
        return bool(self.jira_base_url and self.jira_api_token and self.jira_project_key)

    @classmethod
    def from_env(cls) -> JiraBridgeConfig:
        return cls(
            connector_token=os.environ.get("ITSM_CONNECTOR_TOKEN", "").strip(),
            database_url=os.environ.get("DATABASE_URL", "").strip(),
            jira_base_url=os.environ.get("JIRA_BASE_URL", "").strip().rstrip("/"),
            jira_email=os.environ.get("JIRA_EMAIL", "").strip(),
            jira_api_token=os.environ.get("JIRA_API_TOKEN", "").strip(),
            jira_project_key=os.environ.get("JIRA_PROJECT_KEY", "").strip().upper(),
            jira_issue_type=os.environ.get("JIRA_ISSUE_TYPE", "Task").strip() or "Task",
            jira_api_version=os.environ.get("JIRA_API_VERSION", "3").strip() or "3",
            web_url=os.environ.get("NOTIFY_WEB_URL", "http://localhost:3000").strip().rstrip("/"),
        )


def _jira_headers(cfg: JiraBridgeConfig) -> dict[str, str]:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    if cfg.jira_email:
        # Jira Cloud: Basic auth with email:api_token
        raw = f"{cfg.jira_email}:{cfg.jira_api_token}".encode("utf-8")
        headers["Authorization"] = f"Basic {base64.b64encode(raw).decode('ascii')}"
    elif cfg.jira_api_token:
        # Jira Server / Data Center: Personal Access Token (Bearer)
        headers["Authorization"] = f"Bearer {cfg.jira_api_token}"
    return headers


def _clean_summary(text: str) -> str:
    single_line = " ".join(text.split())
    return (single_line[:240] or "Yêu cầu hỗ trợ IT từ Ragent")


def build_jira_issue_payload(
    cfg: JiraBridgeConfig,
    tenant_id: str,
    execution_key: str,
    proposal: TicketProposal,
) -> dict[str, Any]:
    summary = _clean_summary(proposal.summary)
    run_label = f"ragent-run-{execution_key[:12]}"
    meta_lines = [
        f"Yêu cầu gốc: {proposal.summary.strip()}",
        f"Ragent Run ID: {execution_key}",
        f"Tenant ID: {tenant_id}",
        f"Xem chi tiết tại Ragent: {cfg.web_url}",
    ]
    if cfg.jira_api_version == "2":
        description: Any = "\n".join(meta_lines)
    else:
        # Jira Cloud REST API v3 requires Atlassian Document Format (ADF).
        description = {
            "type": "doc",
            "version": 1,
            "content": [
                {
                    "type": "paragraph",
                    "content": [{"type": "text", "text": line}],
                }
                for line in meta_lines
            ],
        }
    return {
        "fields": {
            "project": {"key": cfg.jira_project_key},
            "issuetype": {"name": cfg.jira_issue_type},
            "summary": summary,
            "description": description,
            "labels": ["ragent", run_label],
        }
    }


def _extract_jira_error(response: httpx.Response) -> str:
    try:
        body = response.json()
        if isinstance(body, dict):
            messages = list(body.get("errorMessages") or [])
            errors = body.get("errors") or {}
            if isinstance(errors, dict):
                messages.extend(f"{k}: {v}" for k, v in errors.items())
            if messages:
                return "; ".join(str(m) for m in messages)[:300]
    except Exception:
        pass
    return (response.text or f"Jira HTTP {response.status_code}")[:300]


def create_app(
    config: JiraBridgeConfig | None = None,
    session_factory=None,
    jira_client: httpx.Client | None = None,
) -> FastAPI:
    cfg = config or JiraBridgeConfig.from_env()
    sf = session_factory or (sessions(cfg.database_url) if cfg.database_url else None)
    memory_store: dict[tuple[str, str], tuple[str, str]] = {}

    def _get_stored(tenant_id: str, execution_key: str) -> tuple[str, str] | None:
        if sf is not None:
            with sf() as db:
                row = db.get(SandboxOrder, (tenant_id, execution_key))
                if not row or row.kind != "jira_ticket":
                    return None
                return row.order_id, row.payload_hash
        return memory_store.get((tenant_id, execution_key))

    def _save_stored(tenant_id: str, execution_key: str, jira_key: str, checksum: str) -> tuple[str, str]:
        if sf is not None:
            with sf.begin() as db:
                insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
                db.execute(insert(SandboxOrder).values(
                    tenant_id=tenant_id,
                    execution_key=execution_key,
                    payload_hash=checksum,
                    order_id=jira_key,
                    kind="jira_ticket",
                ).on_conflict_do_nothing(index_elements=["tenant_id", "execution_key"]))
                row = db.get(SandboxOrder, (tenant_id, execution_key))
                return row.order_id, row.payload_hash
        existing = memory_store.get((tenant_id, execution_key))
        if existing is None:
            memory_store[(tenant_id, execution_key)] = (jira_key, checksum)
            return jira_key, checksum
        return existing

    def _make_jira_client() -> tuple[httpx.Client, bool]:
        if jira_client is not None:
            return jira_client, False
        client = httpx.Client(
            base_url=cfg.jira_base_url,
            headers=_jira_headers(cfg),
            timeout=httpx.Timeout(cfg.timeout_seconds, connect=5.0),
        )
        return client, True

    def authorized(authorization: str = Header(default="")):
        if not cfg.connector_token:
            return
        expected = f"Bearer {cfg.connector_token}".encode("utf-8")
        if not secrets.compare_digest(authorization.encode("utf-8"), expected):
            raise HTTPException(403, "Invalid ITSM connector token")

    app = FastAPI(title="Ragent Jira ITSM Bridge", version="0.1.0")

    @app.get("/health")
    def health(verify: bool = False):
        info: dict[str, Any] = {
            "status": "ok",
            "jira_configured": cfg.jira_configured,
            "jira_base_url": cfg.jira_base_url,
            "jira_project_key": cfg.jira_project_key,
            "jira_issue_type": cfg.jira_issue_type,
        }
        if verify:
            if not cfg.jira_configured:
                raise HTTPException(503, "Jira credentials not configured (JIRA_BASE_URL / JIRA_API_TOKEN / JIRA_PROJECT_KEY)")
            api_v = cfg.jira_api_version
            client, owns = _make_jira_client()
            try:
                me_resp = client.get(f"/rest/api/{api_v}/myself")
                if me_resp.status_code != 200:
                    raise HTTPException(502, f"Jira auth check failed ({me_resp.status_code}): {_extract_jira_error(me_resp)}")
                proj_resp = client.get(f"/rest/api/{api_v}/project/{cfg.jira_project_key}")
                if proj_resp.status_code != 200:
                    raise HTTPException(502, f"Jira project '{cfg.jira_project_key}' check failed ({proj_resp.status_code}): {_extract_jira_error(proj_resp)}")
                me_data = me_resp.json()
                proj_data = proj_resp.json()
                info["jira_verified"] = True
                info["jira_account"] = me_data.get("displayName") or me_data.get("emailAddress")
                info["jira_project_name"] = proj_data.get("name")
            finally:
                if owns:
                    client.close()
        return info

    @app.get("/tickets/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def get_ticket(tenant_id: UUID, execution_key: UUID):
        stored = _get_stored(str(tenant_id), str(execution_key))
        if stored is None:
            raise HTTPException(404, "Ticket receipt not found")
        jira_key, stored_hash = stored
        return {
            "ticket_id": jira_key,
            "payload_hash": stored_hash,
            "issue_url": f"{cfg.jira_base_url}/browse/{jira_key}" if cfg.jira_base_url else None,
        }

    @app.put("/tickets/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def create_ticket(tenant_id: UUID, execution_key: UUID, proposal: TicketProposal):
        t_id, e_key = str(tenant_id), str(execution_key)
        checksum = payload_hash(proposal.model_dump())

        existing = _get_stored(t_id, e_key)
        if existing is not None:
            jira_key, stored_hash = existing
            if stored_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {
                "ticket_id": jira_key,
                "payload_hash": stored_hash,
                "issue_url": f"{cfg.jira_base_url}/browse/{jira_key}" if cfg.jira_base_url else None,
            }

        if not cfg.jira_configured:
            raise HTTPException(503, "Jira is not configured (set JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN, JIRA_PROJECT_KEY)")

        issue_payload = build_jira_issue_payload(cfg, t_id, e_key, proposal)
        api_v = cfg.jira_api_version
        client, owns = _make_jira_client()
        try:
            response = client.post(f"/rest/api/{api_v}/issue", json=issue_payload)
        except httpx.TransportError as error:
            logger.warning("jira_bridge_transport_error run_id=%s error=%s", e_key, type(error).__name__)
            raise HTTPException(502, f"Jira unreachable: {type(error).__name__}") from None
        finally:
            if owns:
                client.close()

        if 400 <= response.status_code < 500 and response.status_code != 429:
            detail = _extract_jira_error(response)
            logger.warning("jira_bridge_rejected status=%s run_id=%s detail=%s", response.status_code, e_key, detail)
            raise HTTPException(409, f"Jira rejected ticket ({response.status_code}): {detail}")
        if response.status_code >= 500 or response.status_code == 429:
            raise HTTPException(502, f"Jira temporarily unavailable ({response.status_code})")

        data = response.json()
        jira_key = str(data.get("key") or data.get("id") or "").strip()
        if not jira_key:
            raise HTTPException(502, "Jira response missing issue key")

        saved_key, saved_hash = _save_stored(t_id, e_key, jira_key, checksum)
        if saved_hash != checksum:
            raise HTTPException(409, "Idempotency key is already bound to a different proposal")
        logger.info("jira_ticket_created run_id=%s jira_key=%s project=%s", e_key, saved_key, cfg.jira_project_key)
        return {
            "ticket_id": saved_key,
            "payload_hash": saved_hash,
            "issue_url": f"{cfg.jira_base_url}/browse/{saved_key}",
        }

    return app
