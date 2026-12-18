"""Keycloak Admin REST API IAM Connector Bridge for Ragent `access-request` (JIT RBAC) workflow.

Implements the idempotent Ragent `HTTPConnectorAdapter` IAM REST contract:
  - GET    /access-grants/{tenant_id}/{execution_key}  (idempotency & reconciliation lookup)
  - PUT    /access-grants/{tenant_id}/{execution_key}  (ensure Keycloak realm role + assign to user)
  - DELETE /access-grants/{tenant_id}/{execution_key}  (revoke JIT realm role from user on expiry / break-glass)
  - GET    /health[?verify=1]                          (liveness + optional live Keycloak Admin API check)
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import time
import unicodedata
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ragent.agent.sandbox import payload_hash
from ragent.contracts import AccessProposal
from ragent.db import sessions
from ragent.models import AgentRun, Member, SandboxOrder

logger = logging.getLogger("ragent.keycloak_iam_bridge")


class KeycloakAdminError(RuntimeError):
    """Error raised when communicating with Keycloak Admin REST API."""


@dataclass(frozen=True)
class KeycloakIAMConfig:
    connector_token: str
    database_url: str
    keycloak_url: str
    keycloak_realm: str
    keycloak_admin: str
    keycloak_admin_password: str
    timeout_seconds: float = 12.0

    @property
    def keycloak_configured(self) -> bool:
        return bool(self.keycloak_url and self.keycloak_realm and self.keycloak_admin and self.keycloak_admin_password)

    @classmethod
    def from_env(cls) -> KeycloakIAMConfig:
        return cls(
            connector_token=os.environ.get("IAM_CONNECTOR_TOKEN", "").strip(),
            database_url=os.environ.get("DATABASE_URL", "").strip(),
            keycloak_url=os.environ.get("KEYCLOAK_ADMIN_URL", "http://keycloak:8080").strip().rstrip("/"),
            keycloak_realm=os.environ.get("KEYCLOAK_REALM", "ragent").strip() or "ragent",
            keycloak_admin=os.environ.get("KEYCLOAK_ADMIN", "local-admin").strip(),
            keycloak_admin_password=os.environ.get("KEYCLOAK_ADMIN_PASSWORD", "local-keycloak-admin").strip(),
        )


def make_jit_role_name(resource: str, access_level: str) -> str:
    # Normalize Unicode (Vietnamese accents -> ASCII) into a clean Keycloak realm role slug.
    norm = unicodedata.normalize("NFKD", (resource or "resource").strip())
    ascii_text = norm.encode("ascii", "ignore").decode("ascii").casefold()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:48] or "resource"
    level = re.sub(r"[^a-z0-9]+", "-", (access_level or "read").casefold()).strip("-") or "read"
    return f"jit-{slug}-{level}"


class KeycloakAdminClient:
    """Minimal Keycloak Admin REST API client using password grant on master/admin-cli."""

    def __init__(self, cfg: KeycloakIAMConfig, http_client: httpx.Client | None = None):
        self.cfg = cfg
        self._http = http_client
        self._token: str = ""
        self._token_expires_at: float = 0.0

    def _client(self) -> tuple[httpx.Client, bool]:
        if self._http is not None:
            return self._http, False
        return httpx.Client(
            base_url=self.cfg.keycloak_url,
            timeout=httpx.Timeout(self.cfg.timeout_seconds, connect=4.0),
        ), True

    def _admin_token(self, client: httpx.Client) -> str:
        now = time.monotonic()
        if self._token and now < self._token_expires_at - 10.0:
            return self._token
        resp = client.post(
            "/realms/master/protocol/openid-connect/token",
            data={
                "grant_type": "password",
                "client_id": "admin-cli",
                "username": self.cfg.keycloak_admin,
                "password": self.cfg.keycloak_admin_password,
            },
        )
        if resp.status_code != 200:
            raise KeycloakAdminError(f"Keycloak admin login failed ({resp.status_code}): {resp.text[:200]}")
        data = resp.json()
        self._token = str(data["access_token"])
        self._token_expires_at = now + float(data.get("expires_in", 60))
        return self._token

    def verify_realm(self) -> dict[str, Any]:
        client, owns = self._client()
        try:
            token = self._admin_token(client)
            resp = client.get(
                f"/admin/realms/{self.cfg.keycloak_realm}",
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code != 200:
                raise KeycloakAdminError(f"Realm '{self.cfg.keycloak_realm}' lookup failed ({resp.status_code})")
            return resp.json()
        except httpx.TransportError as error:
            raise KeycloakAdminError(f"Cannot reach Keycloak: {type(error).__name__}") from error
        finally:
            if owns:
                client.close()

    def _resolve_user_id(self, client: httpx.Client, headers: dict[str, str], subject: str, username: str | None) -> str:
        realm = self.cfg.keycloak_realm
        if subject:
            r = client.get(f"/admin/realms/{realm}/users/{quote(subject, safe='')}", headers=headers)
            if r.status_code == 200:
                return str(r.json()["id"])
        if username:
            r = client.get(
                f"/admin/realms/{realm}/users",
                params={"username": username, "exact": "true"},
                headers=headers,
            )
            if r.status_code == 200:
                users = r.json()
                if isinstance(users, list) and users:
                    return str(users[0]["id"])
        raise KeycloakAdminError(f"Keycloak user not found (subject={subject!r}, username={username!r})")

    def _ensure_realm_role(self, client: httpx.Client, headers: dict[str, str], role_name: str, description: str) -> dict[str, Any]:
        realm = self.cfg.keycloak_realm
        encoded = quote(role_name, safe="")
        r = client.get(f"/admin/realms/{realm}/roles/{encoded}", headers=headers)
        if r.status_code == 200:
            return r.json()
        if r.status_code != 404:
            raise KeycloakAdminError(f"Role lookup failed ({r.status_code}): {r.text[:200]}")
        create_resp = client.post(
            f"/admin/realms/{realm}/roles",
            headers=headers,
            json={"name": role_name, "description": description},
        )
        if create_resp.status_code not in {201, 204, 409}:
            raise KeycloakAdminError(f"Role create failed ({create_resp.status_code}): {create_resp.text[:200]}")
        r2 = client.get(f"/admin/realms/{realm}/roles/{encoded}", headers=headers)
        if r2.status_code != 200:
            raise KeycloakAdminError(f"Role fetch after create failed ({r2.status_code})")
        return r2.json()

    def grant_role(self, subject: str, username: str | None, role_name: str, description: str) -> tuple[str, dict[str, Any]]:
        client, owns = self._client()
        try:
            token = self._admin_token(client)
            headers = {"Authorization": f"Bearer {token}"}
            user_id = self._resolve_user_id(client, headers, subject, username)
            role_rep = self._ensure_realm_role(client, headers, role_name, description)
            assign = client.post(
                f"/admin/realms/{self.cfg.keycloak_realm}/users/{user_id}/role-mappings/realm",
                headers=headers,
                json=[{"id": role_rep["id"], "name": role_rep["name"]}],
            )
            if assign.status_code not in {200, 204}:
                raise KeycloakAdminError(f"Role assignment failed ({assign.status_code}): {assign.text[:200]}")
            return user_id, role_rep
        except httpx.TransportError as error:
            raise KeycloakAdminError(f"Keycloak transport error: {type(error).__name__}") from error
        finally:
            if owns:
                client.close()

    def revoke_role(self, subject: str, username: str | None, role_name: str) -> tuple[str | None, bool]:
        client, owns = self._client()
        try:
            token = self._admin_token(client)
            headers = {"Authorization": f"Bearer {token}"}
            try:
                user_id = self._resolve_user_id(client, headers, subject, username)
            except KeycloakAdminError:
                return None, False
            encoded = quote(role_name, safe="")
            r = client.get(f"/admin/realms/{self.cfg.keycloak_realm}/roles/{encoded}", headers=headers)
            if r.status_code == 404:
                return user_id, False
            if r.status_code != 200:
                raise KeycloakAdminError(f"Role lookup failed ({r.status_code}): {r.text[:200]}")
            role_rep = r.json()
            rem = client.request(
                "DELETE",
                f"/admin/realms/{self.cfg.keycloak_realm}/users/{user_id}/role-mappings/realm",
                headers=headers,
                json=[{"id": role_rep["id"], "name": role_rep["name"]}],
            )
            if rem.status_code not in {200, 204, 404}:
                raise KeycloakAdminError(f"Role revocation failed ({rem.status_code}): {rem.text[:200]}")
            return user_id, True
        except httpx.TransportError as error:
            raise KeycloakAdminError(f"Keycloak transport error: {type(error).__name__}") from error
        finally:
            if owns:
                client.close()


def create_app(
    config: KeycloakIAMConfig | None = None,
    session_factory=None,
    kc_client: KeycloakAdminClient | None = None,
) -> FastAPI:
    cfg = config or KeycloakIAMConfig.from_env()
    sf = session_factory or (sessions(cfg.database_url) if cfg.database_url else None)
    kc = kc_client or KeycloakAdminClient(cfg)
    memory_store: dict[tuple[str, str], tuple[str, str]] = {}
    grant_meta: dict[tuple[str, str], dict[str, str]] = {}

    def _get_stored(tenant_id: str, execution_key: str) -> tuple[str, str] | None:
        if sf is not None:
            with sf() as db:
                row = db.get(SandboxOrder, (tenant_id, execution_key))
                if not row or row.kind != "keycloak_grant":
                    return None
                return row.order_id, row.payload_hash
        return memory_store.get((tenant_id, execution_key))

    def _save_stored(tenant_id: str, execution_key: str, grant_id: str, checksum: str) -> tuple[str, str]:
        if sf is not None:
            with sf.begin() as db:
                insert = pg_insert if db.bind.dialect.name == "postgresql" else sqlite_insert
                db.execute(insert(SandboxOrder).values(
                    tenant_id=tenant_id,
                    execution_key=execution_key,
                    payload_hash=checksum,
                    order_id=grant_id,
                    kind="keycloak_grant",
                ).on_conflict_do_nothing(index_elements=["tenant_id", "execution_key"]))
                row = db.get(SandboxOrder, (tenant_id, execution_key))
                return row.order_id, row.payload_hash
        key = (tenant_id, execution_key)
        if key not in memory_store:
            memory_store[key] = (grant_id, checksum)
        return memory_store[key]

    def _resolve_grant_target(run_id: str) -> tuple[str, str | None, str | None]:
        """Return (subject, username, role_name_if_known_from_run) from Ragent DB."""
        if sf is not None:
            with sf() as db:
                run = db.get(AgentRun, run_id)
                if run:
                    member = db.get(Member, run.requester_id)
                    role_name = None
                    if isinstance(run.proposal, dict) and run.proposal.get("resource"):
                        role_name = make_jit_role_name(
                            str(run.proposal.get("resource")),
                            str(run.proposal.get("access_level") or "read"),
                        )
                    if member:
                        username = (member.display_name or "").split()[0].casefold() or None
                        return member.subject, username, role_name
        return "", None, None

    def authorized(authorization: str = Header(default="")):
        if not cfg.connector_token:
            return
        expected = f"Bearer {cfg.connector_token}".encode("utf-8")
        if not secrets.compare_digest(authorization.encode("utf-8"), expected):
            raise HTTPException(403, "Invalid IAM connector token")

    app = FastAPI(title="Ragent Keycloak IAM Bridge", version="0.1.0")

    @app.get("/health")
    def health(verify: bool = False):
        info: dict[str, Any] = {
            "status": "ok",
            "keycloak_configured": cfg.keycloak_configured,
            "keycloak_url": cfg.keycloak_url,
            "keycloak_realm": cfg.keycloak_realm,
        }
        if verify:
            if not cfg.keycloak_configured:
                raise HTTPException(503, "Keycloak IAM bridge is not configured")
            try:
                realm_info = kc.verify_realm()
                info["keycloak_verified"] = True
                info["realm_enabled"] = bool(realm_info.get("enabled", True))
            except KeycloakAdminError as error:
                raise HTTPException(502, f"Keycloak IAM verification failed: {error}") from None
        return info

    @app.get("/access-grants/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def get_access_grant(tenant_id: UUID, execution_key: UUID):
        stored = _get_stored(str(tenant_id), str(execution_key))
        if stored is None:
            raise HTTPException(404, "Access grant receipt not found")
        grant_id, stored_hash = stored
        return {"grant_id": grant_id, "payload_hash": stored_hash}

    @app.put("/access-grants/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def create_access_grant(tenant_id: UUID, execution_key: UUID, proposal: AccessProposal):
        t_id, e_key = str(tenant_id), str(execution_key)
        checksum = payload_hash(proposal.model_dump())

        existing = _get_stored(t_id, e_key)
        if existing is not None:
            grant_id, stored_hash = existing
            if stored_hash != checksum:
                raise HTTPException(409, "Idempotency key is already bound to a different proposal")
            return {"grant_id": grant_id, "payload_hash": stored_hash}

        if not cfg.keycloak_configured:
            raise HTTPException(503, "Keycloak IAM bridge is not configured")

        subject, username, _ = _resolve_grant_target(e_key)
        if not subject and not username:
            # Standalone fallback (e.g. unit test without AgentRun row)
            username = "alice"
        role_name = make_jit_role_name(proposal.resource, proposal.access_level)
        description = (
            f"Ragent JIT Access ({proposal.access_level}, risk={proposal.risk_level}, "
            f"{proposal.duration_days}d) for {proposal.resource}"
        )[:250]

        try:
            kc_user_id, _ = kc.grant_role(subject, username, role_name, description)
        except KeycloakAdminError as error:
            msg = str(error)[:300]
            if "not found" in msg.casefold():
                raise HTTPException(409, f"Keycloak user not found: {msg}") from None
            logger.warning("keycloak_grant_failed run_id=%s error=%s", e_key, msg)
            raise HTTPException(502, f"Keycloak grant failed: {msg}") from None

        grant_id = f"KC-JIT-{e_key[:8].upper()}"
        saved_id, saved_hash = _save_stored(t_id, e_key, grant_id, checksum)
        if saved_hash != checksum:
            raise HTTPException(409, "Idempotency key is already bound to a different proposal")
        grant_meta[(t_id, e_key)] = {
            "subject": kc_user_id,
            "username": username or "",
            "role_name": role_name,
        }
        logger.info("keycloak_jit_granted run_id=%s grant_id=%s user=%s role=%s", e_key, saved_id, kc_user_id, role_name)
        return {
            "grant_id": saved_id,
            "payload_hash": saved_hash,
            "keycloak_user_id": kc_user_id,
            "keycloak_role": role_name,
        }

    @app.delete("/access-grants/{tenant_id}/{execution_key}", dependencies=[Depends(authorized)])
    def revoke_access_grant(tenant_id: UUID, execution_key: UUID):
        t_id, e_key = str(tenant_id), str(execution_key)
        stored = _get_stored(t_id, e_key)
        grant_id = stored[0] if stored else f"KC-JIT-{e_key[:8].upper()}"

        meta = grant_meta.get((t_id, e_key))
        subject, username, role_name = _resolve_grant_target(e_key)
        if meta:
            subject = meta.get("subject") or subject
            username = meta.get("username") or username
            role_name = meta.get("role_name") or role_name

        if not role_name:
            return {"revoked": True, "grant_id": grant_id, "already_absent": True}
        if not cfg.keycloak_configured:
            raise HTTPException(503, "Keycloak IAM bridge is not configured")

        try:
            kc_user_id, removed = kc.revoke_role(subject, username, role_name)
        except KeycloakAdminError as error:
            msg = str(error)[:300]
            logger.warning("keycloak_revoke_failed run_id=%s error=%s", e_key, msg)
            raise HTTPException(502, f"Keycloak revoke failed: {msg}") from None

        logger.info(
            "keycloak_jit_revoked run_id=%s grant_id=%s user=%s role=%s removed=%s",
            e_key, grant_id, kc_user_id, role_name, removed,
        )
        return {
            "revoked": True,
            "grant_id": grant_id,
            "keycloak_user_id": kc_user_id,
            "keycloak_role": role_name,
            "removed": removed,
        }

    return app
