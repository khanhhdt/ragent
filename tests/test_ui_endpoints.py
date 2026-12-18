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


def test_document_duplicate_naming_version_rename_recency_order_and_global_summary(env):
    headers = env.auth("alice")

    # 1. Uploading duplicate filenames appends (1), (2) before the extension.
    d1 = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("report.txt", b"Report one content.", "text/plain")},
    ).raise_for_status().json()
    d2 = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("report.txt", b"Report two content.", "text/plain")},
    ).raise_for_status().json()
    d3 = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("report.txt", b"Report three content.", "text/plain")},
    ).raise_for_status().json()

    assert env.client.get(f"/v1/documents/{d1['id']}/status", headers=headers).json()["title"] == "report.txt"
    assert env.client.get(f"/v1/documents/{d2['id']}/status", headers=headers).json()["title"] == "report (1).txt"
    assert env.client.get(f"/v1/documents/{d3['id']}/status", headers=headers).json()["title"] == "report (2).txt"

    # 2. Newest uploaded document appears FIRST on page 1.
    page1 = env.client.get("/v1/documents?offset=0&limit=2", headers=headers).raise_for_status().json()
    assert [row["id"] for row in page1] == [d3["id"], d2["id"]]

    # Process only 2 of the 3 documents so summary counts across all pages (2 ready, 1 queued).
    assert env.process() and env.process()

    # 3. /v1/documents/summary counts across ALL readable docs (not just page size=2) and obeys ACL.
    summary = env.client.get("/v1/documents/summary", headers=headers).raise_for_status().json()
    assert summary == {"total": 3, "ready": 2, "processing": 0, "queued": 1, "failed": 0, "bookmarked": 0}
    bob_summary = env.client.get("/v1/documents/summary", headers=env.auth("bob")).raise_for_status().json()
    assert bob_summary == {"total": 0, "ready": 0, "processing": 0, "queued": 0, "failed": 0, "bookmarked": 0}

    # 4. Uploading a new version replaces the document's title with the revised filename and moves it to top of page 1.
    env.client.post(
        f"/v1/documents/{d1['id']}/versions",
        headers=headers,
        files={"file": ("report-v2-final.txt", b"Revised version two content.", "text/plain")},
    ).raise_for_status()
    status_d1 = env.client.get(f"/v1/documents/{d1['id']}/status", headers=headers).raise_for_status().json()
    assert status_d1["title"] == "report-v2-final.txt"

    top_after_replace = env.client.get("/v1/documents?offset=0&limit=2", headers=headers).raise_for_status().json()
    assert top_after_replace[0]["id"] == d1["id"]
    assert top_after_replace[0]["title"] == "report-v2-final.txt"


def test_documents_server_side_search_and_status_filter_across_pages(env):
    headers = env.auth("alice")
    d_old = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("walmart-annual.txt", b"Walmart revenue summary.", "text/plain")},
        data={"category": "equity", "tags": "retail, q4"},
    ).raise_for_status().json()
    d_mid = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("hr-leave.txt", b"Leave quota.", "text/plain")},
        data={"category": "hr", "tags": "policy"},
    ).raise_for_status().json()
    d_new = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("vpn-guide.txt", b"VPN guide.", "text/plain")},
        data={"category": "it", "tags": "network"},
    ).raise_for_status().json()
    # Process only the first two jobs (d_old and d_mid ready; d_new stays queued).
    assert env.process() and env.process()

    # Even with limit=1 (where d_old would be on page 3), server-side q finds d_old by title or tag!
    by_title = env.client.get("/v1/documents?limit=1&q=WALMART", headers=headers)
    assert by_title.status_code == 200
    assert by_title.headers["X-Total-Count"] == "1"
    assert [row["id"] for row in by_title.json()] == [d_old["id"]]

    by_tag = env.client.get("/v1/documents?limit=1&q=retail", headers=headers)
    assert by_tag.headers["X-Total-Count"] == "1"
    assert [row["id"] for row in by_tag.json()] == [d_old["id"]]

    by_category = env.client.get("/v1/documents?q=hr", headers=headers)
    assert [row["id"] for row in by_category.json()] == [d_mid["id"]]

    # Status filter works across all pages.
    only_queued = env.client.get("/v1/documents?status=queued", headers=headers)
    assert only_queued.headers["X-Total-Count"] == "1"
    assert [row["id"] for row in only_queued.json()] == [d_new["id"]]

    only_ready = env.client.get("/v1/documents?status=ready", headers=headers)
    assert only_ready.headers["X-Total-Count"] == "2"
    assert {row["id"] for row in only_ready.json()} == {d_old["id"], d_mid["id"]}


def test_document_version_history_and_direct_rename_via_metadata(env):
    headers = env.auth("alice")
    doc = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("handbook-v1.txt", b"Handbook version one.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    other = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("official.txt", b"Other doc.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    # Upload revised version v2 -> v1 becomes archived, v2 becomes active.
    v2 = env.client.post(
        f"/v1/documents/{doc['id']}/versions",
        headers=headers,
        files={"file": ("handbook-v2.txt", b"Handbook version two.", "text/plain")},
    ).raise_for_status().json()
    assert env.process()

    versions = env.client.get(f"/v1/documents/{doc['id']}/versions", headers=headers).raise_for_status().json()
    assert len(versions) == 2
    assert versions[0]["id"] == v2["version_id"] and versions[0]["is_active"] is True
    assert versions[1]["id"] == doc["version_id"] and versions[1]["status"] == "archived"
    assert versions[1]["url"] == f"/v1/documents/{doc['id']}/versions/{doc['version_id']}/content"

    # Unauthorized user gets 404 for version history.
    assert env.client.get(f"/v1/documents/{doc['id']}/versions", headers=env.auth("bob")).status_code == 404

    # Direct rename via PATCH /metadata updates title and disambiguates against existing doc titles.
    renamed = env.client.patch(
        f"/v1/documents/{doc['id']}/metadata",
        headers=headers,
        json={"title": "official.txt", "category": "policy", "tags": ["v2"]},
    ).raise_for_status().json()
    assert renamed["title"] == "official (1).txt"
    assert renamed["category"] == "policy"
    assert other["id"] != doc["id"]


def test_directory_exposes_display_name_and_syncs_from_oidc_claims(env):
    from ragent.bootstrap import demo_id

    # Seeded demo users carry readable display names.
    initial = env.client.get("/v1/directory", headers=env.auth("alice")).raise_for_status().json()
    by_id = {item["id"]: item for item in initial["members"]}
    assert by_id[demo_id("membership", "alice")]["display_name"] == "alice"
    assert by_id[demo_id("membership", "linh")]["display_name"] == "linh"

    # Authenticating with an OIDC preferred_username claim updates display_name automatically.
    env.client.get("/v1/me", headers=env.auth("alice", preferred_username="Alice Nguyen")).raise_for_status()
    refreshed = env.client.get("/v1/directory", headers=env.auth("linh")).raise_for_status().json()
    by_id_after = {item["id"]: item for item in refreshed["members"]}
    assert by_id_after[demo_id("membership", "alice")]["display_name"] == "Alice Nguyen"


def test_acl_update_excludes_document_owner_self_grant(env):
    from ragent.bootstrap import demo_id

    headers = env.auth("alice")
    doc = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("self-acl.txt", b"Private note.", "text/plain")},
    ).raise_for_status().json()
    alice_id = demo_id("membership", "alice")
    linh_id = demo_id("membership", "linh")

    updated = env.client.patch(
        f"/v1/documents/{doc['id']}/acl",
        headers=headers,
        json={"members": [alice_id, linh_id], "departments": []},
    ).raise_for_status().json()
    assert updated["owner_id"] == alice_id
    assert updated["acl"]["members"] == [linh_id]
