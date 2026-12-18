from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ragent.api import create_app
from ragent.bootstrap import IdentityManifest, demo_id, sync_identities
from ragent.config import Settings
from ragent.db import sessions
from ragent.gateway import APIGateway
from ragent.models import AgentRun, Approval, Base, Member, ToolExecution, utcnow
from ragent.services import configure
from ragent.ingestion.source_sync import SourceManifest, synchronize


def prod_settings(**overrides):
    values = {
        "_env_file": None,
        "deployment": "prod", "feature_profile": "agent",
        "oidc_issuer": "https://idp.example.test/realms/enterprise",
        "oidc_group_bindings": {"employee:ops": "/employees", "manager:ops": "/managers"},
        "llm_mode": "api", "llm_boundary": "internal", "llm_enable_thinking": False,
        "llm_base_url": "http://100.85.59.63:8081/v1", "llm_model": "Qwen/Qwen3.5-9B",
        "s3_secret_key": "test-prod-only-s3-secret",
    }
    return Settings(**(values | overrides))


@pytest.mark.parametrize(("profile", "rag", "agent"), [
    ("rag", True, False), ("agent", False, True), ("combined", True, True),
])
def test_profiles_only_wire_dependencies_and_routes_for_enabled_features(profile, rag, agent):
    settings = Settings(feature_profile=profile, database_url="sqlite://", embedder="fake")
    services = configure(settings)
    assert (services.storage is not None and services.indexes is not None and services.rag is not None) == rag
    assert (services.sandbox is not None) == agent
    paths = create_app(settings, services).openapi()["paths"]
    assert ("/v1/search" in paths and "/v1/chat" in paths) == rag
    assert ("/v1/agent/runs" in paths and "/v1/agent/workflows" in paths) == agent


@pytest.mark.parametrize("settings", [
    {"llm_boundary": "external"},
    {"llm_mode": "fake"},
    {"feature_profile": "combined", "embedder": "e5", "embedding_model_path": None},
    {"feature_profile": "combined", "embedder": "bge", "embedding_model_path": "/models/bge-m3-int8-ov", "s3_secret_key": "local-object-storage-key"},
])
def test_prod_rejects_incompatible_model_and_storage_configuration(settings):
    with pytest.raises(ValidationError):
        prod_settings(**settings)


def test_qwen_uses_internal_gateway_with_thinking_disabled():
    gateway = APIGateway(prod_settings())

    def respond(request):
        import json

        assert request.url.host == "100.85.59.63"
        payload = json.loads(request.content)
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        assert payload["response_format"] == {"type": "json_object"}
        answer = json.dumps({"sku": "LAP-100", "quantity": 2})
        delta = json.dumps({"choices": [{"delta": {"content": answer}}]})
        return httpx.Response(200, text=f"data: {delta}\n\ndata: [DONE]\n\n")

    gateway.client = httpx.Client(base_url=gateway.client.base_url, transport=httpx.MockTransport(respond))
    assert gateway.purchase("Mua 2 máy LAP-100").quantity == 2


def test_prod_requires_group_in_current_signed_token_when_bindings_configured(env):
    settings = env.services.settings
    settings.deployment = "prod"
    settings.oidc_group_bindings = {"employee:ops": "/employees"}
    assert env.client.get("/v1/me", headers=env.auth("alice", groups=["/other"])).status_code == 403
    assert env.client.get("/v1/me", headers=env.auth("alice", groups=["/employees"])).status_code == 200


def test_membership_sync_deactivates_removed_subject(tmp_path):
    db = sessions(f"sqlite:///{tmp_path / 'prod.db'}")
    Base.metadata.create_all(db.kw["bind"])
    services = replace(configure(prod_settings()), sessions=db)
    tenant = uuid4()
    snapshot = {"tenant_id": tenant, "tenant_name": "Company", "members": [
        {"subject": "subject-1", "department": "ops", "role": "employee"},
    ]}
    sync_identities(services, IdentityManifest.model_validate(snapshot))
    sync_identities(services, IdentityManifest.model_validate({**snapshot, "members": []}))
    from sqlalchemy import select

    with db() as session:
        assert not session.scalar(select(Member)).active


def source_snapshot(revision, entries):
    return SourceManifest.model_validate({"revision": revision, "entries": entries})


def test_source_snapshots_revoke_acl_and_retire_deleted_document(env, tmp_path):
    tenant, owner = demo_id("tenant", "alpha"), demo_id("membership", "admin")
    (tmp_path / "policy.txt").write_text("VPN support policy. Reset the client when connection fails.")
    item = {"id": "vpn", "path": "policy.txt", "departments": ["ops"]}
    apply = lambda snapshot: synchronize(env.services, tenant, owner, "it-policy", tmp_path, snapshot)
    assert apply(source_snapshot(1, [item]))
    assert env.process()
    hits = env.client.get("/v1/documents", headers=env.auth("alice")).json()
    doc_id = hits[0]["id"]
    assert env.client.patch(f"/v1/documents/{doc_id}/acl", headers=env.auth("admin"), json={}).status_code == 409
    assert apply(source_snapshot(2, [{**item, "departments": []}]))
    assert env.client.get(f"/v1/documents/{doc_id}/status", headers=env.auth("alice")).status_code == 404
    assert not apply(source_snapshot(1, [item]))
    assert apply(source_snapshot(3, []))
    assert env.client.get(f"/v1/documents/{doc_id}/status", headers=env.auth("admin")).status_code == 404
    assert env.process()
    assert not env.services.indexes.by_vector


def start_ticket(client, auth):
    response = client.post("/v1/agent/runs", headers=auth, json={
        "workflow_id": "it-ticket", "input": {"request": "VPN client connection fails"},
    })
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_ticket_uses_only_permitted_knowledge_and_same_approval_runtime(env):
    upload = env.client.post("/v1/documents", headers=env.auth("alice"), files={
        "file": ("vpn-guide.txt", b"VPN client connection fails. Restart the client.", "text/plain"),
    })
    assert upload.status_code == 202
    doc_id = upload.json()["id"]
    assert env.process()
    run_id = start_ticket(env.client, env.auth("alice"))
    assert env.process()
    path = f"/v1/agent/runs/{run_id}"
    view = env.client.get(path, headers=env.auth("alice")).json()
    assert view["workflow_id"] == "it-ticket" and view["workflow_version"] == 1
    assert view["knowledge"][0]["title"] == "vpn-guide.txt"
    assert env.client.get(path, headers=env.auth("linh")).json()["knowledge"] == []
    assert view["proposal"] == {"summary": "VPN client connection fails"}
    assert env.client.delete(f"/v1/documents/{doc_id}", headers=env.auth("alice")).status_code == 202
    assert env.client.get(path, headers=env.auth("alice")).json()["knowledge"] == []
    approval = view["approval"]
    reply = env.client.post(f"/v1/approvals/{approval['id']}/decision", headers=env.auth("linh"), json={
        "decision": "approve", "proposal_hash": approval["proposal_hash"],
    })
    assert reply.status_code == 202
    assert env.process() and env.process()
    with env.db() as db:
        run = db.get(AgentRun, run_id)
        assert run.status == "succeeded" and run.result["ticket_id"]
        execution = db.get(ToolExecution, (run_id, "ticket"))
        assert execution.status == "succeeded"


def test_agent_only_starts_ticket_without_search_and_rejects_expired_approval(env):
    settings = env.services.settings
    settings.feature_profile = "agent"
    services = replace(env.services, rag=None, storage=None, indexes=None, embedder=None)
    with TestClient(create_app(settings, services)) as client:
        run_id = start_ticket(client, env.auth("alice"))
        from ragent.jobs import process_one

        assert process_one(services)
        view = client.get(f"/v1/agent/runs/{run_id}", headers=env.auth("alice")).json()
        assert view["status"] == "pending_approval" and view["knowledge"] == []
        approval = view["approval"]
        with env.db.begin() as db:
            db.get(Approval, approval["id"]).expires_at = utcnow() - timedelta(seconds=1)
        response = client.post(f"/v1/approvals/{approval['id']}/decision", headers=env.auth("linh"), json={
            "decision": "approve", "proposal_hash": approval["proposal_hash"],
        })
        assert response.status_code == 409
