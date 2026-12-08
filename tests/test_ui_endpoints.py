def test_conversations_list_acl_revocation_and_delete(env):
    doc = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("policy.txt", b"Approval deadline is 48 hours.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()
    env.client.patch(
        f"/v1/documents/{doc['id']}/acl",
        headers=env.auth("alice"),
        json={"departments": ["ops"]},
    ).raise_for_status()

    # Linh (ops) creates two conversations; first has 2 turns, second has 1 turn.
    c1 = env.client.post(
        "/v1/chat", headers=env.auth("linh"), json={"question": "What is the approval deadline?"},
    ).raise_for_status().json()
    assert c1["status"] == "answered"
    env.client.post(
        "/v1/chat",
        headers=env.auth("linh"),
        json={"conversation_id": c1["conversation_id"], "question": "Confirm approval deadline hours?"},
    ).raise_for_status()
    c2 = env.client.post(
        "/v1/chat", headers=env.auth("linh"), json={"question": "Summarize the deadline."},
    ).raise_for_status().json()

    listing = env.client.get("/v1/conversations", headers=env.auth("linh")).raise_for_status().json()
    assert len(listing) == 2
    by_id = {item["id"]: item for item in listing}
    assert by_id[c1["conversation_id"]]["message_count"] == 2
    assert by_id[c1["conversation_id"]]["title"] == "What is the approval deadline?"
    assert by_id[c2["conversation_id"]]["message_count"] == 1

    # Other users cannot see or delete Linh's conversations.
    assert env.client.get("/v1/conversations", headers=env.auth("alice")).raise_for_status().json() == []
    assert env.client.delete(
        f"/v1/conversations/{c1['conversation_id']}", headers=env.auth("alice"),
    ).status_code == 404

    # Delete c2 succeeds and removes it from list and history.
    deleted = env.client.delete(
        f"/v1/conversations/{c2['conversation_id']}", headers=env.auth("linh"),
    ).raise_for_status().json()
    assert deleted == {"id": c2["conversation_id"], "status": "deleted"}
    assert env.client.get(
        f"/v1/conversations/{c2['conversation_id']}", headers=env.auth("linh"),
    ).status_code == 404
    assert len(env.client.get("/v1/conversations", headers=env.auth("linh")).raise_for_status().json()) == 1

    # Revoking ACL hides conversations whose messages depend on the revoked document.
    env.client.patch(
        f"/v1/documents/{doc['id']}/acl",
        headers=env.auth("alice"),
        json={"departments": []},
    ).raise_for_status()
    assert env.client.get("/v1/conversations", headers=env.auth("linh")).raise_for_status().json() == []


def test_agent_runs_list_isolation_and_status_filter(env):
    r1 = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "purchase", "input": {"request": "Mua 1 máy LAP-100"}},
    ).raise_for_status().json()
    assert env.process()

    r2 = env.client.post(
        "/v1/agent/runs",
        headers=env.auth("alice"),
        json={"workflow_id": "it-ticket", "input": {"request": "VPN client cannot connect"}},
    ).raise_for_status().json()
    # Leave r2 in queued state while r1 is pending_approval.

    all_alice = env.client.get("/v1/agent/runs", headers=env.auth("alice")).raise_for_status().json()
    assert {item["id"] for item in all_alice} == {r1["id"], r2["id"]}
    # Newest run (r2) appears first.
    assert all_alice[0]["id"] == r2["id"]

    pending = env.client.get(
        "/v1/agent/runs?status=pending_approval", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert [item["id"] for item in pending] == [r1["id"]]

    queued = env.client.get(
        "/v1/agent/runs?status=queued", headers=env.auth("alice"),
    ).raise_for_status().json()
    assert [item["id"] for item in queued] == [r2["id"]]

    # Other users in same tenant or other tenant cannot see Alice's runs via list endpoint.
    assert env.client.get("/v1/agent/runs", headers=env.auth("linh")).raise_for_status().json() == []
    assert env.client.get("/v1/agent/runs", headers=env.auth("bob")).raise_for_status().json() == []


def test_tenant_directory_returns_same_tenant_active_members_and_departments(env):
    from ragent.bootstrap import demo_id
    from ragent.models import Member

    # Non-admin employee in alpha can fetch directory for ACL sharing.
    alpha_dir = env.client.get("/v1/directory", headers=env.auth("alice")).raise_for_status().json()
    assert "ops" in alpha_dir["departments"]
    assert "finance" in alpha_dir["departments"]
    alpha_ids = {item["id"] for item in alpha_dir["members"]}
    assert demo_id("membership", "alice") in alpha_ids
    assert demo_id("membership", "linh") in alpha_ids
    # Must NOT leak beta tenant members.
    assert demo_id("membership", "bob") not in alpha_ids

    # Inactive members are excluded.
    with env.db.begin() as db:
        minh = db.get(Member, demo_id("membership", "minh"))
        minh.active = False
    after_disable = env.client.get("/v1/directory", headers=env.auth("alice")).raise_for_status().json()
    assert demo_id("membership", "minh") not in {item["id"] for item in after_disable["members"]}
