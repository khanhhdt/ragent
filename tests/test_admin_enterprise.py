import pytest

from ragent.models import AgentRun, AuditEvent


@pytest.fixture
def tokenizer_path(tmp_path):
    return str(tmp_path)


class _FakeSessionsIdp:
    def __init__(self, sessions_by_sub: dict[str, list[dict]]):
        self.enabled = True
        self._sessions = {k: [dict(s) for s in v] for k, v in sessions_by_sub.items()}
        self.revoked: list[str] = []

    def list_user_sessions(self, subject: str):
        return [dict(s) for s in self._sessions.get(subject, [])]

    def revoke_session(self, session_id: str):
        self.revoked.append(session_id)
        for sub, items in self._sessions.items():
            self._sessions[sub] = [s for s in items if s["id"] != session_id]


def test_active_sessions_list_revoke_idor_and_logout_others(env):
    alice_headers = env.auth("alice", sid="sess-current")
    alice_me = env.client.get("/v1/me", headers=alice_headers).json()
    bob_me = env.client.get("/v1/me", headers=env.auth("bob")).json()

    from ragent.models import Member

    with env.services.sessions() as db:
        alice_sub = db.get(Member, alice_me["id"]).subject
        bob_sub = db.get(Member, bob_me["id"]).subject

    fake_idp = _FakeSessionsIdp({
        alice_sub: [
            {"id": "sess-current", "ip_address": "10.0.0.1", "started_at": "2026-12-17T08:00:00+00:00", "last_access_at": "2026-12-17T09:00:00+00:00", "clients": ["ragent-web"]},
            {"id": "sess-phone", "ip_address": "10.0.0.2", "started_at": "2026-12-16T08:00:00+00:00", "last_access_at": "2026-12-16T18:00:00+00:00", "clients": ["ragent-web"]},
            {"id": "sess-laptop", "ip_address": "10.0.0.3", "started_at": "2026-12-15T08:00:00+00:00", "last_access_at": "2026-12-15T18:00:00+00:00", "clients": ["ragent-web"]},
        ],
        bob_sub: [
            {"id": "sess-bob", "ip_address": "192.168.1.9", "started_at": "2026-12-17T08:00:00+00:00", "last_access_at": "2026-12-17T09:00:00+00:00", "clients": ["ragent-web"]},
        ],
    })
    env.services.identity_provider = fake_idp

    # List Alice's sessions -> marks sess-current as is_current=True
    listed = env.client.get("/v1/me/sessions", headers=alice_headers)
    assert listed.status_code == 200
    body = listed.json()
    assert body["enabled"] is True
    assert body["current_session_id"] == "sess-current"
    assert len(body["items"]) == 3
    by_id = {item["id"]: item for item in body["items"]}
    assert by_id["sess-current"]["is_current"] is True
    assert by_id["sess-phone"]["is_current"] is False

    # IDOR check: Alice cannot revoke Bob's session
    idor = env.client.delete("/v1/me/sessions/sess-bob", headers=alice_headers)
    assert idor.status_code == 404

    # Alice revokes her phone session
    rev = env.client.delete("/v1/me/sessions/sess-phone", headers=alice_headers)
    assert rev.status_code == 200
    assert "sess-phone" in fake_idp.revoked

    # Alice logs out all other sessions -> revokes sess-laptop but preserves sess-current
    others = env.client.post("/v1/me/sessions/logout-others", headers=alice_headers)
    assert others.status_code == 200
    assert others.json()["revoked"] == 1
    assert "sess-laptop" in fake_idp.revoked
    assert "sess-current" not in fake_idp.revoked


def test_admin_audit_analytics_feedback_and_branding_settings(env):
    alice_headers = env.auth("alice")
    admin_headers = env.auth("admin")

    # Employee is forbidden from admin audit, analytics, and settings
    assert env.client.get("/v1/admin/audit", headers=alice_headers).status_code == 403
    assert env.client.get("/v1/admin/analytics", headers=alice_headers).status_code == 403
    assert env.client.patch("/v1/admin/settings", headers=alice_headers, json={"brand_name": "X"}).status_code == 403

    alice_me = env.client.get("/v1/me", headers=alice_headers).json()

    # Seed an AgentRun + AuditEvent for alpha tenant
    with env.services.sessions.begin() as db:
        run = AgentRun(
            tenant_id=alice_me["tenant_id"],
            requester_id=alice_me["id"],
            department="ops",
            request="Mua 3 màn hình 27 inch cho đội ngũ",
            workflow_id="purchase",
            status="succeeded",
        )
        db.add(run)
        db.flush()
        db.add(
            AuditEvent(
                tenant_id=alice_me["tenant_id"],
                run_id=run.id,
                action="decision_approve",
                actor_id=alice_me["id"],
                details={"comment": "Đã duyệt theo ngân sách quý"},
            )
        )

    # Admin lists & searches audit events
    audit_res = env.client.get("/v1/admin/audit?q=màn+hình&workflow_id=purchase", headers=admin_headers)
    assert audit_res.status_code == 200
    audit_data = audit_res.json()
    assert audit_data["total"] >= 1
    assert audit_data["items"][0]["action"] == "decision_approve"
    assert "decision_approve" in audit_data["actions"]

    # Export CSV with UTF-8 BOM
    csv_res = env.client.get("/v1/admin/audit/export?workflow_id=purchase", headers=admin_headers)
    assert csv_res.status_code == 200
    assert csv_res.content.startswith(b"\xef\xbb\xbf")
    assert "decision_approve" in csv_res.text

    # Submit support feedback as Alice, then admin resolves it and checks analytics
    fb = env.client.post(
        "/v1/support/feedback",
        headers=alice_headers,
        json={"kind": "bug", "subject": "Lỗi hiển thị mobile", "description": "Nút bấm bị sát lề trên màn hình nhỏ."},
    ).json()

    analytics = env.client.get("/v1/admin/analytics", headers=admin_headers)
    assert analytics.status_code == 200
    adata = analytics.json()
    assert adata["kpis"]["total_runs"] >= 1
    assert adata["kpis"]["open_support_feedback"] >= 1
    assert len(adata["services_health"]) >= 4

    resolved = env.client.patch(
        f"/v1/admin/support/feedback/{fb['id']}",
        headers=admin_headers,
        json={"status": "resolved"},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"

    # Admin updates workspace branding & maintenance notice -> reflected live in GET /v1/me
    upd = env.client.patch(
        "/v1/admin/settings",
        headers=admin_headers,
        json={
            "brand_name": "Alpha Corp AI",
            "brand_tagline": "Cổng tri thức nội bộ Alpha",
            "maintenance_notice": "Hệ thống bảo trì lúc 23:00 hôm nay.",
        },
    )
    assert upd.status_code == 200
    assert upd.json()["brand_name"] == "Alpha Corp AI"

    alice_me_after = env.client.get("/v1/me", headers=alice_headers).json()
    assert alice_me_after["workspace"]["brand_name"] == "Alpha Corp AI"
    assert alice_me_after["workspace"]["brand_tagline"] == "Cổng tri thức nội bộ Alpha"
    assert alice_me_after["workspace"]["maintenance_notice"] == "Hệ thống bảo trì lúc 23:00 hôm nay."
