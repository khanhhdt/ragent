import json
from datetime import timedelta

import httpx
from fastapi.testclient import TestClient

from ragent.agent.connectors import ConnectorBundle, HTTPConnectorAdapter
from ragent.agent.housekeeping import run_housekeeping
from ragent.bootstrap import demo_id
from ragent.db import sessions
from ragent.keycloak_iam_bridge import (
    KeycloakAdminClient,
    KeycloakIAMConfig,
    create_app,
    make_jit_role_name,
)
from ragent.models import AgentRun, Base, utcnow


class FakeKeycloakTransport:
    """In-memory mock of Keycloak 26 Admin REST API (master token, realm, users, realm roles, role-mappings)."""

    def __init__(self, users: dict[str, dict]):
        self.users = users  # user_id -> {"id": ..., "username": ...}
        self.roles: dict[str, dict] = {}
        self.user_roles: dict[str, set[str]] = {uid: set() for uid in users}
        self.role_seq = 1

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST" and path == "/realms/master/protocol/openid-connect/token":
            return httpx.Response(200, json={"access_token": "kc-admin-tok", "expires_in": 300})

        assert request.headers.get("authorization") == "Bearer kc-admin-tok"

        if request.method == "GET" and path == "/admin/realms/ragent":
            return httpx.Response(200, json={"realm": "ragent", "enabled": True})

        if request.method == "GET" and path == "/admin/realms/ragent/users":
            uname = request.url.params.get("username")
            matched = [u for u in self.users.values() if u["username"] == uname]
            return httpx.Response(200, json=matched)

        if request.method == "GET" and path.startswith("/admin/realms/ragent/users/") and "/role-mappings" not in path:
            uid = path.rsplit("/", 1)[-1]
            if uid in self.users:
                return httpx.Response(200, json=self.users[uid])
            return httpx.Response(404)

        if request.method == "POST" and path == "/admin/realms/ragent/roles":
            body = json.loads(request.content.decode("utf-8"))
            name = body["name"]
            if name in self.roles:
                return httpx.Response(409)
            self.roles[name] = {"id": f"role-{self.role_seq}", "name": name, "description": body.get("description", "")}
            self.role_seq += 1
            return httpx.Response(201)

        if request.method == "GET" and path.startswith("/admin/realms/ragent/roles/"):
            name = path.rsplit("/", 1)[-1]
            if name in self.roles:
                return httpx.Response(200, json=self.roles[name])
            return httpx.Response(404)

        if path.endswith("/role-mappings/realm"):
            parts = path.split("/")
            uid = parts[-3]
            if uid not in self.users:
                return httpx.Response(404)
            items = json.loads(request.content.decode("utf-8"))
            if request.method == "POST":
                for item in items:
                    self.user_roles[uid].add(item["name"])
                return httpx.Response(204)
            if request.method == "DELETE":
                for item in items:
                    self.user_roles[uid].discard(item["name"])
                return httpx.Response(204)

        return httpx.Response(404)


def _make_config(**overrides) -> KeycloakIAMConfig:
    base = dict(
        connector_token="iam-bridge-secret",
        database_url="",
        keycloak_url="http://keycloak.test:8080",
        keycloak_realm="ragent",
        keycloak_admin="local-admin",
        keycloak_admin_password="local-keycloak-admin",
    )
    base.update(overrides)
    return KeycloakIAMConfig(**base)


def test_keycloak_iam_bridge_health_grant_idempotency_and_revoke(tmp_path):
    assert make_jit_role_name("Database Staging", "read") == "jit-database-staging-read"
    assert make_jit_role_name("Cơ sở dữ liệu Tài chính", "admin") == "jit-co-so-du-lieu-tai-chinh-admin"

    alice_uid = demo_id("subject", "alice")
    fake_kc = FakeKeycloakTransport({alice_uid: {"id": alice_uid, "username": "alice"}})
    cfg = _make_config()
    kc_http = httpx.Client(transport=httpx.MockTransport(fake_kc.handler), base_url=cfg.keycloak_url)
    kc_client = KeycloakAdminClient(cfg, http_client=kc_http)

    sf = sessions(f"sqlite:///{tmp_path / 'iam_bridge.db'}")
    Base.metadata.create_all(sf.kw["bind"])
    client = TestClient(create_app(cfg, session_factory=sf, kc_client=kc_client))

    # Health verify
    h = client.get("/health?verify=1")
    assert h.status_code == 200
    assert h.json()["keycloak_verified"] is True

    headers = {"Authorization": "Bearer iam-bridge-secret"}
    tenant_id = "11111111-1111-1111-1111-111111111111"
    run_id = "22222222-2222-2222-2222-222222222222"

    assert client.get(f"/access-grants/{tenant_id}/{run_id}").status_code == 403

    payload = {
        "resource": "database staging",
        "access_level": "read",
        "duration_days": 7,
        "justification": "Kiểm thử tích hợp",
        "risk_level": "low",
    }
    r1 = client.put(f"/access-grants/{tenant_id}/{run_id}", json=payload, headers=headers)
    assert r1.status_code == 200
    assert r1.json()["grant_id"].startswith("KC-JIT-")
    assert "jit-database-staging-read" in fake_kc.user_roles[alice_uid]

    # Idempotent replay
    r2 = client.put(f"/access-grants/{tenant_id}/{run_id}", json=payload, headers=headers)
    assert r2.status_code == 200 and r2.json()["grant_id"] == r1.json()["grant_id"]

    # Conflict -> 409
    assert client.put(
        f"/access-grants/{tenant_id}/{run_id}",
        json={**payload, "access_level": "admin"},
        headers=headers,
    ).status_code == 409

    # Revoke removes role from Keycloak user
    rev = client.delete(f"/access-grants/{tenant_id}/{run_id}", headers=headers)
    assert rev.status_code == 200
    assert rev.json()["revoked"] is True
    assert "jit-database-staging-read" not in fake_kc.user_roles[alice_uid]


def test_end_to_end_access_request_jit_grant_auto_expiry_and_manual_revoke(env):
    alice_uid = demo_id("subject", "alice")
    fake_kc = FakeKeycloakTransport({alice_uid: {"id": alice_uid, "username": "alice"}})
    cfg = _make_config()
    kc_http = httpx.Client(transport=httpx.MockTransport(fake_kc.handler), base_url=cfg.keycloak_url)
    kc_client = KeycloakAdminClient(cfg, http_client=kc_http)
    bridge_app = create_app(cfg, session_factory=env.db, kc_client=kc_client)

    iam_adapter = HTTPConnectorAdapter("http://keycloak-iam-bridge.test", "iam-bridge-secret")
    iam_adapter.http = TestClient(bridge_app, headers={"Authorization": "Bearer iam-bridge-secret"})
    env.services.connectors = ConnectorBundle(
        erp=env.services.sandbox,
        itsm=env.services.sandbox,
        hrm=env.services.sandbox,
        iam=iam_adapter,
    )

    # 1. Standard access-request -> Manager approves -> Keycloak grants JIT role!
    r1 = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "access-request", "input": {"request": "Xin quyền đọc database staging trong 7 ngày để kiểm thử"}},
        headers=env.auth("alice"),
    )
    run_id_1 = r1.json()["id"]
    for _ in range(10):
        if not env.process():
            break
    run1 = env.client.get(f"/v1/agent/runs/{run_id_1}", headers=env.auth("alice")).json()
    assert run1["status"] == "pending_approval"
    env.client.post(
        f"/v1/approvals/{run1['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run1["approval"]["proposal_hash"]},
        headers=env.auth("linh"),
    )
    for _ in range(10):
        if not env.process():
            break
    done1 = env.client.get(f"/v1/agent/runs/{run_id_1}", headers=env.auth("alice")).json()
    assert done1["status"] == "succeeded"
    assert done1["result"]["grant_id"].startswith("KC-JIT-")
    expected_role_1 = make_jit_role_name(done1["proposal"]["resource"], done1["proposal"]["access_level"])
    assert expected_role_1 in fake_kc.user_roles[alice_uid]

    # Simulate 8 days elapsed -> housekeeping automatically revokes JIT role in Keycloak!
    with env.db.begin() as db:
        row = db.get(AgentRun, run_id_1)
        row.updated_at = utcnow() - timedelta(days=8)

    hk = run_housekeeping(env.services)
    assert hk["revoked_jit_grants"] == 1
    assert expected_role_1 not in fake_kc.user_roles[alice_uid]
    after_hk = env.client.get(f"/v1/agent/runs/{run_id_1}", headers=env.auth("alice")).json()
    assert after_hk["result"]["access_revoked_at"]
    assert any(ev["action"] == "access_revoked" for ev in after_hk["audit_events"])

    # 2. High-risk Admin access -> Admin approves -> Emergency manual break-glass revoke via POST /revoke!
    r2 = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "access-request", "input": {"request": "Xin quyền admin AWS Production trong 3 ngày để xử lý sự cố"}},
        headers=env.auth("alice"),
    )
    run_id_2 = r2.json()["id"]
    for _ in range(10):
        if not env.process():
            break
    run2 = env.client.get(f"/v1/agent/runs/{run_id_2}", headers=env.auth("alice")).json()
    assert run2["approval"]["required_role"] == "admin"
    env.client.post(
        f"/v1/approvals/{run2['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run2["approval"]["proposal_hash"]},
        headers=env.auth("admin"),
    )
    for _ in range(10):
        if not env.process():
            break
    done2 = env.client.get(f"/v1/agent/runs/{run_id_2}", headers=env.auth("alice")).json()
    expected_role_2 = make_jit_role_name(done2["proposal"]["resource"], done2["proposal"]["access_level"])
    assert expected_role_2 in fake_kc.user_roles[alice_uid]

    # Non-admin employee cannot call /revoke -> 403
    assert env.client.post(f"/v1/agent/runs/{run_id_2}/revoke", headers=env.auth("alice")).status_code == 403

    # Admin break-glass revoke immediately removes the role from Keycloak!
    rev2 = env.client.post(f"/v1/agent/runs/{run_id_2}/revoke", headers=env.auth("admin"))
    assert rev2.status_code == 200
    assert rev2.json()["result"]["access_revoked_at"]
    assert expected_role_2 not in fake_kc.user_roles[alice_uid]
