from datetime import timedelta

import pytest
from sqlalchemy import select

from ragent.models import Document, DocumentVersion, Job, Member, utcnow


@pytest.fixture
def tokenizer_path(tmp_path):
    return str(tmp_path)


def test_delegation_creates_notification_and_supports_scheduled_window(env):
    alice_me = env.client.get("/v1/me", headers=env.auth("alice")).json()
    mgr_headers = env.auth("linh")
    mgr_me = env.client.get("/v1/me", headers=mgr_headers).json()
    assert mgr_me["role"] == "manager"

    starts = utcnow() + timedelta(hours=1)
    expires = starts + timedelta(days=3)
    res = env.client.post(
        "/v1/agent/delegations",
        headers=mgr_headers,
        json={
            "delegate_id": alice_me["id"],
            "workflow_id": "purchase",
            "starts_at": starts.isoformat(),
            "expires_at": expires.isoformat(),
        },
    )
    assert res.status_code == 201, res.text
    created = res.json()
    assert created["delegate_id"] == alice_me["id"]
    assert created["workflow_id"] == "purchase"
    assert created["delegator_name"]
    assert created["delegate_name"]

    # Alice should receive an in-app notification for the delegation
    inbox = env.client.get("/v1/notifications", headers=env.auth("alice")).json()
    assert inbox["unread_count"] >= 1
    assert any(item["kind"] == "delegation_granted" and item["link_path"] == "/approvals" for item in inbox["items"])

    # Mark single notification read
    notif_id = inbox["items"][0]["id"]
    read_res = env.client.post(f"/v1/notifications/{notif_id}/read", headers=env.auth("alice"))
    assert read_res.status_code == 200
    assert read_res.json()["read"] is True

    # Bob (other tenant) cannot read or mark Alice's notification
    bob_read = env.client.post(f"/v1/notifications/{notif_id}/read", headers=env.auth("bob"))
    assert bob_read.status_code == 404

    # Revoke delegation
    rev = env.client.delete(f"/v1/agent/delegations/{created['id']}", headers=mgr_headers)
    assert rev.status_code == 200
    assert rev.json()["active"] is False


def test_document_share_notifications_and_job_queue_retry(env):
    alice_headers = env.auth("alice")
    mgr_headers = env.auth("linh")
    mgr_me = env.client.get("/v1/me", headers=mgr_headers).json()

    # Upload a document as Alice (creates an ingest job)
    upload = env.client.post(
        "/v1/documents",
        headers=alice_headers,
        files={"file": ("policy.txt", b"Enterprise leave policy details.", "text/plain")},
    )
    assert upload.status_code == 202, upload.text
    doc_id = upload.json()["id"]
    version_id = upload.json()["version_id"]

    # Job appears in Alice's queue as queued
    jobs_res = env.client.get("/v1/jobs", headers=alice_headers)
    assert jobs_res.status_code == 200
    jobs_data = jobs_res.json()
    assert jobs_data["active_count"] >= 1
    ingest_job = next(j for j in jobs_data["items"] if j["target_id"] == version_id)
    assert ingest_job["status"] == "queued"
    assert ingest_job["can_retry"] is False

    # Manager (not owner, not admin) cannot see Alice's job or retry it
    mgr_jobs = env.client.get("/v1/jobs", headers=mgr_headers).json()
    assert all(j["target_id"] != version_id for j in mgr_jobs["items"])

    # Simulate terminal failure of the ingest job
    with env.services.sessions.begin() as db:
        job = db.scalar(select(Job).where(Job.target_id == version_id))
        version = db.get(DocumentVersion, version_id)
        job.status = "failed"
        job.error = "Simulated OCR timeout"
        version.status = "failed"

    # Alice sees failed job with can_retry=True and retries it
    failed_jobs = env.client.get("/v1/jobs", headers=alice_headers).json()
    failed_item = next(j for j in failed_jobs["items"] if j["id"] == ingest_job["id"])
    assert failed_item["status"] == "failed"
    assert failed_item["can_retry"] is True

    # Manager is forbidden from retrying Alice's job
    forbidden = env.client.post(f"/v1/jobs/{ingest_job['id']}/retry", headers=mgr_headers)
    assert forbidden.status_code == 403

    retried = env.client.post(f"/v1/jobs/{ingest_job['id']}/retry", headers=alice_headers)
    assert retried.status_code == 200
    assert retried.json()["status"] == "queued"

    # Share document with Manager -> Manager receives document_shared notification
    acl_res = env.client.patch(
        f"/v1/documents/{doc_id}/acl",
        headers=alice_headers,
        json={"members": [mgr_me["id"]], "departments": []},
    )
    assert acl_res.status_code == 200, acl_res.text

    mgr_inbox = env.client.get("/v1/notifications", headers=mgr_headers).json()
    assert mgr_inbox["unread_count"] >= 1
    assert any(item["kind"] == "document_shared" for item in mgr_inbox["items"])

    # Mark all read
    mark_all = env.client.post("/v1/notifications/read-all", headers=mgr_headers)
    assert mark_all.status_code == 200
    assert mark_all.json()["marked"] >= 1
    after = env.client.get("/v1/notifications", headers=mgr_headers).json()
    assert after["unread_count"] == 0


def test_home_summary_endpoint(env):
    alice_headers = env.auth("alice")
    res = env.client.get("/v1/home/summary", headers=alice_headers)
    assert res.status_code == 200, res.text
    data = res.json()
    assert "counts" in data
    assert set(data["counts"].keys()) >= {
        "pending_approvals",
        "my_active_runs",
        "total_documents",
        "active_jobs",
        "unread_notifications",
        "active_delegations_out",
        "active_delegations_in",
    }
    assert isinstance(data["pending_approvals"], list)
    assert isinstance(data["my_recent_runs"], list)
    assert isinstance(data["recent_documents"], list)
    assert isinstance(data["recent_conversations"], list)
    assert isinstance(data["active_delegations"], list)


def test_conversation_rename_pin_and_search(env):
    from ragent.models import Conversation, Message

    alice_headers = env.auth("alice")
    alice_me = env.client.get("/v1/me", headers=alice_headers).json()

    # Seed two conversations for Alice
    with env.services.sessions.begin() as db:
        c1 = Conversation(tenant_id=alice_me["tenant_id"], member_id=alice_me["id"])
        c2 = Conversation(tenant_id=alice_me["tenant_id"], member_id=alice_me["id"])
        db.add_all([c1, c2])
        db.flush()
        db.add(
            Message(
                conversation_id=c1.id,
                question="Chính sách làm việc từ xa là gì?",
                response={"answer": "Cho phép làm việc từ xa tối đa 2 ngày mỗi tuần.", "citations": [], "status": "ok"},
                source_versions=[],
            )
        )
        db.add(
            Message(
                conversation_id=c2.id,
                question="Quy trình hoàn ứng công tác?",
                response={"answer": "Gửi hóa đơn VAT trong vòng 7 ngày.", "citations": [], "status": "ok"},
                source_versions=[],
            )
        )
        c1_id, c2_id = c1.id, c2.id

    # Rename & pin c1
    upd = env.client.patch(
        f"/v1/conversations/{c1_id}",
        headers=alice_headers,
        json={"title": "Quy định WFH 2026", "pinned": True},
    )
    assert upd.status_code == 200, upd.text
    assert upd.json() == {"id": c1_id, "title": "Quy định WFH 2026", "pinned": True}

    # Pinned conversation sorts first
    listed = env.client.get("/v1/conversations", headers=alice_headers).json()
    assert listed[0]["id"] == c1_id
    assert listed[0]["pinned"] is True
    assert listed[0]["title"] == "Quy định WFH 2026"

    # Search inside message answer content ("hóa đơn VAT") finds c2
    searched = env.client.get("/v1/conversations?q=hóa+đơn+VAT", headers=alice_headers).json()
    assert len(searched) == 1
    assert searched[0]["id"] == c2_id

    # Other tenant cannot rename Alice's conversation
    bob_upd = env.client.patch(
        f"/v1/conversations/{c1_id}",
        headers=env.auth("bob"),
        json={"title": "Hacked"},
    )
    assert bob_upd.status_code == 404


def test_document_bookmarks_and_support_feedback(env):
    alice_headers = env.auth("alice")
    admin_headers = env.auth("admin")

    # Upload a doc as Alice
    upload = env.client.post(
        "/v1/documents",
        headers=alice_headers,
        files={"file": ("handbook.txt", b"Company onboarding handbook.", "text/plain")},
    )
    assert upload.status_code == 202
    doc_id = upload.json()["id"]

    # Bookmark document
    bm = env.client.post(f"/v1/documents/{doc_id}/bookmark", headers=alice_headers)
    assert bm.status_code == 200
    assert bm.json()["bookmarked"] is True

    # Filter bookmarked documents returns it and summary counts it
    docs_bm = env.client.get("/v1/documents?bookmarked=true", headers=alice_headers).json()
    assert len(docs_bm) == 1
    assert docs_bm[0]["id"] == doc_id
    assert docs_bm[0]["bookmarked"] is True

    summary = env.client.get("/v1/documents/summary", headers=alice_headers).json()
    assert summary["bookmarked"] == 1

    # Bob (other tenant) cannot bookmark Alice's doc
    bob_bm = env.client.post(f"/v1/documents/{doc_id}/bookmark", headers=env.auth("bob"))
    assert bob_bm.status_code == 404

    # Remove bookmark
    unbm = env.client.delete(f"/v1/documents/{doc_id}/bookmark", headers=alice_headers)
    assert unbm.status_code == 200
    assert unbm.json()["bookmarked"] is False
    assert env.client.get("/v1/documents?bookmarked=true", headers=alice_headers).json() == []

    # Support feedback submission creates ticket & notifies tenant admin
    fb = env.client.post(
        "/v1/support/feedback",
        headers=alice_headers,
        json={
            "kind": "suggestion",
            "subject": "Thêm bộ lọc theo phòng ban",
            "description": "Đề xuất bổ sung bộ lọc nhanh theo phòng ban trong thư viện tài liệu.",
            "page_path": "/docs",
        },
    )
    assert fb.status_code == 201, fb.text
    fb_data = fb.json()
    assert fb_data["kind"] == "suggestion"
    assert fb_data["status"] == "open"

    # Admin receives notification about feedback
    admin_notifs = env.client.get("/v1/notifications", headers=admin_headers).json()
    assert any(n["kind"] == "support_feedback" for n in admin_notifs["items"])

    # Alice can view her own submitted feedback
    my_fb = env.client.get("/v1/support/feedback", headers=alice_headers).json()
    assert any(item["id"] == fb_data["id"] for item in my_fb)
