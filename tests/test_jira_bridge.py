import json

import httpx
from fastapi.testclient import TestClient

from ragent.agent.connectors import ConnectorBundle, HTTPConnectorAdapter
from ragent.jira_bridge import JiraBridgeConfig, create_app
from ragent.models import Base


def _make_config(**overrides) -> JiraBridgeConfig:
    base = dict(
        connector_token="itsm-bridge-secret",
        database_url="",
        jira_base_url="https://demo-org.atlassian.net",
        jira_email="ops@demo-org.com",
        jira_api_token="jira-api-token-xyz",
        jira_project_key="IT",
        jira_issue_type="Task",
        jira_api_version="3",
        web_url="http://localhost:3000",
    )
    base.update(overrides)
    return JiraBridgeConfig(**base)


def test_jira_bridge_auth_creation_idempotency_and_health_verify(tmp_path):
    created_issues: list[dict] = []

    def mock_jira(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("authorization", "").startswith("Basic ")
        if request.method == "GET" and request.url.path == "/rest/api/3/myself":
            return httpx.Response(200, json={"displayName": "Ops Bot", "emailAddress": "ops@demo-org.com"})
        if request.method == "GET" and request.url.path == "/rest/api/3/project/IT":
            return httpx.Response(200, json={"key": "IT", "name": "IT Service Desk"})
        if request.method == "POST" and request.url.path == "/rest/api/3/issue":
            body = json.loads(request.content.decode("utf-8"))
            if "BAD_PROJECT" in body["fields"]["summary"]:
                return httpx.Response(400, json={"errors": {"project": "Project not found"}})
            created_issues.append(body)
            key = f"IT-{100 + len(created_issues)}"
            return httpx.Response(201, json={"id": "10001", "key": key})
        return httpx.Response(404)

    from ragent.db import sessions
    sf = sessions(f"sqlite:///{tmp_path / 'bridge.db'}")
    Base.metadata.create_all(sf.kw["bind"])

    jira_http = httpx.Client(
        transport=httpx.MockTransport(mock_jira),
        base_url="https://demo-org.atlassian.net",
        headers={"Authorization": "Basic ZHVtbXk="},
    )
    cfg = _make_config()
    client = TestClient(create_app(cfg, session_factory=sf, jira_client=jira_http))

    # Health + live verify check
    h = client.get("/health?verify=1")
    assert h.status_code == 200
    assert h.json()["jira_verified"] is True
    assert h.json()["jira_project_name"] == "IT Service Desk"

    tenant_id = "11111111-1111-1111-1111-111111111111"
    run_id = "22222222-2222-2222-2222-222222222222"
    headers = {"Authorization": "Bearer itsm-bridge-secret"}

    # Missing / wrong bearer token -> 403
    assert client.get(f"/tickets/{tenant_id}/{run_id}").status_code == 403
    assert client.get(f"/tickets/{tenant_id}/{run_id}", headers={"Authorization": "Bearer wrong"}).status_code == 403

    # Initially 404
    assert client.get(f"/tickets/{tenant_id}/{run_id}", headers=headers).status_code == 404

    # First PUT creates Jira issue with ADF description & ragent labels
    r1 = client.put(
        f"/tickets/{tenant_id}/{run_id}",
        json={"summary": "Máy MacBook không kết nối được VPN nội bộ"},
        headers=headers,
    )
    assert r1.status_code == 200
    data1 = r1.json()
    assert data1["ticket_id"] == "IT-101"
    assert data1["issue_url"] == "https://demo-org.atlassian.net/browse/IT-101"
    assert len(created_issues) == 1
    assert created_issues[0]["fields"]["project"]["key"] == "IT"
    assert created_issues[0]["fields"]["description"]["type"] == "doc"
    assert "ragent" in created_issues[0]["fields"]["labels"]

    # Idempotent replay with same payload returns exact same Jira key WITHOUT creating a 2nd issue!
    r2 = client.put(
        f"/tickets/{tenant_id}/{run_id}",
        json={"summary": "Máy MacBook không kết nối được VPN nội bộ"},
        headers=headers,
    )
    assert r2.status_code == 200
    assert r2.json()["ticket_id"] == "IT-101"
    assert len(created_issues) == 1

    # Conflicting payload with same execution_key -> 409
    r_conflict = client.put(
        f"/tickets/{tenant_id}/{run_id}",
        json={"summary": "Yêu cầu khác hoàn toàn"},
        headers=headers,
    )
    assert r_conflict.status_code == 409

    # Jira 400 validation error maps cleanly to 409 (terminal, no useless retries)
    run_id_bad = "33333333-3333-3333-3333-333333333333"
    r_bad = client.put(
        f"/tickets/{tenant_id}/{run_id_bad}",
        json={"summary": "BAD_PROJECT trigger"},
        headers=headers,
    )
    assert r_bad.status_code == 409
    assert "Project not found" in r_bad.json()["detail"]


def test_end_to_end_ragent_it_ticket_workflow_into_jira_bridge(env, tmp_path):
    created_in_jira: list[dict] = []

    def mock_jira(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/rest/api/3/issue":
            created_in_jira.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(201, json={"id": "10099", "key": "KAN-42"})
        return httpx.Response(404)

    from ragent.db import sessions
    bridge_sf = sessions(f"sqlite:///{tmp_path / 'jira_e2e.db'}")
    Base.metadata.create_all(bridge_sf.kw["bind"])
    jira_http = httpx.Client(
        transport=httpx.MockTransport(mock_jira),
        base_url="https://demo-org.atlassian.net",
    )
    bridge_app = create_app(
        _make_config(jira_project_key="KAN"),
        session_factory=bridge_sf,
        jira_client=jira_http,
    )

    # Wire ONLY ITSM connector to jira-bridge via HTTPConnectorAdapter; keep ERP/HRM/IAM on sandbox!
    itsm_adapter = HTTPConnectorAdapter("http://jira-bridge.test", "itsm-bridge-secret")
    itsm_adapter.http = TestClient(bridge_app, headers={"Authorization": "Bearer itsm-bridge-secret"})
    env.services.connectors = ConnectorBundle(
        erp=env.services.sandbox,
        itsm=itsm_adapter,
        hrm=env.services.sandbox,
        iam=env.services.sandbox,
    )

    # 1. Employee submits it-ticket
    r = env.client.post(
        "/v1/agent/runs",
        json={"workflow_id": "it-ticket", "input": {"request": "Laptop không vào được VPN công ty từ sáng"}},
        headers=env.auth("alice"),
    )
    assert r.status_code == 202
    run_id = r.json()["id"]
    for _ in range(10):
        if not env.process():
            break

    run = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()
    assert run["status"] == "pending_approval"

    # 2. Manager approves -> executes against Jira Bridge -> returns real Jira issue key KAN-42!
    dec = env.client.post(
        f"/v1/approvals/{run['approval']['id']}/decision",
        json={"decision": "approve", "proposal_hash": run["approval"]["proposal_hash"]},
        headers=env.auth("linh"),
    )
    assert dec.status_code == 202
    for _ in range(10):
        if not env.process():
            break

    final = env.client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()
    assert final["status"] == "succeeded"
    assert final["result"]["ticket_id"] == "KAN-42"
    assert len(created_in_jira) == 1
    assert created_in_jira[0]["fields"]["project"]["key"] == "KAN"
