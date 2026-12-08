import json
from datetime import date

from ragent.bootstrap import demo_id
from ragent.ingestion.source_sync import SourceEntry, SourceManifest, synchronize


def test_tier1_upload_patch_and_prefilter_before_vector_and_bm25(env):
    headers = env.auth("alice")
    doc_2024 = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("leave-2024.md", b"# Leave Policy\n\nAnnual leave quota is 12 days.\n", "text/markdown")},
        data={"category": "HR-Policy", "tags": "hr, 2024, leave", "effective_date": "2024-01-01"},
    ).raise_for_status().json()
    doc_2026 = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("leave-2026.txt", b"Annual leave quota is 18 days.", "text/plain")},
        data={"category": "hr-policy", "tags": '["hr", "2026", "active"]', "effective_date": "2026-01-01"},
    ).raise_for_status().json()
    doc_finance = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("expense.txt", b"Annual leave quota is not covered here; expense limit is $500.", "text/plain")},
        data={"category": "finance", "tags": "2026, finance", "effective_date": "2026-03-01"},
    ).raise_for_status().json()
    assert env.process() and env.process() and env.process()

    # Verify metadata is normalized and returned by status & list endpoints.
    status_2024 = env.client.get(f"/v1/documents/{doc_2024['id']}/status", headers=headers).raise_for_status().json()
    assert status_2024["category"] == "hr-policy"
    assert status_2024["tags"] == ["2024", "hr", "leave"]
    assert status_2024["effective_date"] == "2024-01-01"
    assert status_2024["media_type"] == "text/markdown"

    # 1. Category + effective_from pre-filters BEFORE vector + keyword index calls.
    env.services.indexes.calls.clear()
    hits = env.client.post(
        "/v1/search",
        headers=headers,
        json={
            "query": "Annual leave quota",
            "filters": {"categories": ["HR-POLICY"], "effective_from": "2025-01-01"},
        },
    ).raise_for_status().json()
    assert [h["document_id"] for h in hits] == [doc_2026["id"]]
    assert env.services.indexes.calls
    for _mode, _tenant, queried_versions in env.services.indexes.calls:
        assert queried_versions == {doc_2026["version_id"]}

    # 2. Tags match modes: "any" vs "all".
    any_hits = env.client.post(
        "/v1/search",
        headers=headers,
        json={"query": "Annual leave quota", "filters": {"tags": ["2024", "finance"], "tags_match": "any"}},
    ).raise_for_status().json()
    assert {h["document_id"] for h in any_hits} == {doc_2024["id"], doc_finance["id"]}

    all_hits = env.client.post(
        "/v1/search",
        headers=headers,
        json={"query": "Annual leave quota", "filters": {"tags": ["hr", "2026"], "tags_match": "all"}},
    ).raise_for_status().json()
    assert [h["document_id"] for h in all_hits] == [doc_2026["id"]]

    # 3. Tier 0 media_types filter.
    md_hits = env.client.post(
        "/v1/search",
        headers=headers,
        json={"query": "Annual leave quota", "filters": {"media_types": ["text/markdown"]}},
    ).raise_for_status().json()
    assert [h["document_id"] for h in md_hits] == [doc_2024["id"]]

    # 4. PATCH /v1/documents/{id}/metadata takes effect immediately WITHOUT reindexing Qdrant.
    updated = env.client.patch(
        f"/v1/documents/{doc_finance['id']}/metadata",
        headers=headers,
        json={"category": "hr-policy", "tags": ["hr", "2026", "updated"], "effective_date": "2026-06-01"},
    ).raise_for_status().json()
    assert updated["category"] == "hr-policy"
    assert updated["tags"] == ["2026", "hr", "updated"]
    assert updated["effective_date"] == "2026-06-01"

    immediate_hits = env.client.post(
        "/v1/search",
        headers=headers,
        json={"query": "expense limit", "filters": {"tags": ["updated"]}},
    ).raise_for_status().json()
    assert [h["document_id"] for h in immediate_hits] == [doc_finance["id"]]

    # 5. Uploading a new version preserves existing document metadata.
    env.client.post(
        f"/v1/documents/{doc_2026['id']}/versions",
        headers=headers,
        files={"file": ("leave-2026.txt", b"Annual leave quota is 20 days.", "text/plain")},
    ).raise_for_status()
    assert env.process()
    after_v2 = env.client.get(f"/v1/documents/{doc_2026['id']}/status", headers=headers).raise_for_status().json()
    assert after_v2["category"] == "hr-policy"
    assert after_v2["tags"] == ["2026", "active", "hr"]
    assert after_v2["effective_date"] == "2026-01-01"

    # 6. /v1/chat and /v1/chat/stream respect filters (2024 vs 2026).
    chat_2024 = env.client.post(
        "/v1/chat",
        headers=headers,
        json={
            "question": "What is the annual leave quota?",
            "filters": {"effective_to": "2024-12-31"},
        },
    ).raise_for_status().json()
    assert chat_2024["status"] == "answered"
    assert "12 days" in chat_2024["answer"]
    assert chat_2024["citations"][0]["document_id"] == doc_2024["id"]

    stream_2026 = env.client.post(
        "/v1/chat/stream",
        headers=headers,
        json={
            "question": "What is the annual leave quota?",
            "filters": {"tags": ["active"]},
        },
    )
    assert stream_2026.status_code == 200
    events = [
        (block.splitlines()[0].removeprefix("event: "), json.loads(block.splitlines()[1].removeprefix("data: ")))
        for block in stream_2026.text.strip().split("\n\n")
    ]
    result_event = dict(events)["result"]
    assert result_event["status"] == "answered"
    assert "20 days" in result_event["answer"]
    assert result_event["citations"][0]["document_id"] == doc_2026["id"]


def test_tier0_departments_source_sync_facets_and_acl_isolation(env, tmp_path):
    source_root = tmp_path / "kb"
    source_root.mkdir()
    (source_root / "ops-guide.txt").write_text("VPN reset procedure takes 10 minutes.", encoding="utf-8")
    (source_root / "fin-guide.txt").write_text("VPN reset procedure for finance takes 30 minutes.", encoding="utf-8")

    tenant_id = demo_id("tenant", "alpha")
    admin_id = demo_id("membership", "admin")

    manifest_v1 = SourceManifest(
        revision=1,
        entries=[
            SourceEntry(
                id="ops-vpn",
                path="ops-guide.txt",
                departments=["ops"],
                category="runbook",
                tags=["it", "vpn"],
                effective_date=date(2026, 2, 1),
            ),
            SourceEntry(
                id="fin-vpn",
                path="fin-guide.txt",
                departments=["finance"],
                category="policy",
                tags=["finance", "secret-tag"],
                effective_date=date(2026, 2, 15),
            ),
        ],
    )
    assert synchronize(env.services, tenant_id, admin_id, "sharepoint-kb", source_root, manifest_v1)
    assert env.process() and env.process()

    # Upload an unmanaged doc owned by alice to verify source_ids exclusion.
    unmanaged = env.client.post(
        "/v1/documents",
        headers=env.auth("alice"),
        files={"file": ("personal-vpn.txt", b"VPN reset personal note takes 5 minutes.", "text/plain")},
        data={"category": "notes", "tags": "personal"},
    ).raise_for_status().json()
    assert env.process()

    # Admin filters by source_ids + departments -> gets strictly ops-vpn.
    admin_hits = env.client.post(
        "/v1/search",
        headers=env.auth("admin"),
        json={
            "query": "VPN reset procedure",
            "filters": {"source_ids": ["sharepoint-kb"], "departments": ["ops"]},
        },
    ).raise_for_status().json()
    assert len(admin_hits) == 1
    assert "10 minutes" in admin_hits[0]["text"]

    # Source-managed document metadata cannot be edited via PATCH /metadata (409 Conflict).
    ops_doc_id = admin_hits[0]["document_id"]
    assert env.client.patch(
        f"/v1/documents/{ops_doc_id}/metadata",
        headers=env.auth("admin"),
        json={"category": "hacked", "tags": []},
    ).status_code == 409

    # Facets endpoint obeys ACL strictly: alice (ops) MUST NOT see finance-only metadata ("secret-tag", "policy").
    alice_facets = env.client.get("/v1/documents/facets", headers=env.auth("alice")).raise_for_status().json()
    assert "runbook" in alice_facets["categories"]
    assert "notes" in alice_facets["categories"]
    assert "policy" not in alice_facets["categories"]
    assert "secret-tag" not in alice_facets["tags"]
    assert "sharepoint-kb" in alice_facets["source_ids"]
    assert "ops" in alice_facets["departments"]
    assert "finance" not in alice_facets["departments"]

    # Bob (different tenant) gets empty facets and empty search even when passing alpha's filters.
    bob_facets = env.client.get("/v1/documents/facets", headers=env.auth("bob")).raise_for_status().json()
    assert bob_facets == {"categories": [], "tags": [], "departments": [], "source_ids": [], "media_types": []}
    bob_hits = env.client.post(
        "/v1/search",
        headers=env.auth("bob"),
        json={"query": "VPN reset", "filters": {"source_ids": ["sharepoint-kb"], "categories": ["runbook"]}},
    ).raise_for_status().json()
    assert bob_hits == []

    # Alice (ops) cannot bypass ACL to read finance doc via department/tag filter.
    alice_fin_hits = env.client.post(
        "/v1/search",
        headers=env.auth("alice"),
        json={"query": "VPN reset", "filters": {"departments": ["finance"], "tags": ["secret-tag"]}},
    ).raise_for_status().json()
    assert alice_fin_hits == []

    # Sync revision 2 updates metadata on existing source document cleanly.
    manifest_v2 = SourceManifest(
        revision=2,
        entries=[
            SourceEntry(
                id="ops-vpn",
                path="ops-guide.txt",
                departments=["ops"],
                category="it-sop",
                tags=["vpn", "rev2"],
                effective_date=date(2026, 4, 1),
            ),
            SourceEntry(
                id="fin-vpn",
                path="fin-guide.txt",
                departments=["finance"],
                category="policy",
                tags=["finance", "secret-tag"],
                effective_date=date(2026, 2, 15),
            ),
        ],
    )
    assert synchronize(env.services, tenant_id, admin_id, "sharepoint-kb", source_root, manifest_v2)
    rev2_hits = env.client.post(
        "/v1/search",
        headers=env.auth("alice"),
        json={"query": "VPN reset", "filters": {"categories": ["it-sop"], "tags": ["rev2"]}},
    ).raise_for_status().json()
    assert [h["document_id"] for h in rev2_hits] == [ops_doc_id]
    assert unmanaged["id"] != ops_doc_id


def test_filter_edge_cases_validation_empty_intersection_and_admin_scope_cap(env):
    headers = env.auth("alice")
    docs = []
    for idx in range(3):
        docs.append(env.client.post(
            "/v1/documents",
            headers=headers,
            files={"file": (f"edge-{idx}.txt", f"Edge policy {idx} ZX-777.".encode(), "text/plain")},
            data={"category": "edge", "tags": "common"},
        ).raise_for_status().json())
        assert env.process()

    # 1. Invalid date range returns 422.
    bad_range = env.client.post(
        "/v1/search",
        headers=headers,
        json={"query": "ZX-777", "filters": {"effective_from": "2026-05-01", "effective_to": "2026-04-01"}},
    )
    assert bad_range.status_code == 422

    # 2. Invalid upload metadata date returns 422.
    bad_upload = env.client.post(
        "/v1/documents",
        headers=headers,
        files={"file": ("bad.txt", b"hello", "text/plain")},
        data={"effective_date": "not-a-date"},
    )
    assert bad_upload.status_code == 422

    # 3. Disjoint top-level document_ids and filters.document_ids returns [] without querying indexes.
    env.services.indexes.calls.clear()
    disjoint = env.client.post(
        "/v1/search",
        headers=headers,
        json={
            "query": "ZX-777",
            "document_ids": [docs[0]["id"]],
            "filters": {"document_ids": [docs[1]["id"]]},
        },
    ).raise_for_status().json()
    assert disjoint == []
    assert env.services.indexes.calls == []

    # 4. Explicit empty filter list returns [] without querying indexes.
    empty_cat = env.client.post(
        "/v1/search",
        headers=headers,
        json={"query": "ZX-777", "filters": {"categories": []}},
    ).raise_for_status().json()
    assert empty_cat == []
    assert env.services.indexes.calls == []

    # 5. Admin with explicit metadata filter exceeding max_acl_versions MUST fail (503) rather than silently drop filter.
    env.services.settings.max_acl_versions = 2
    capped_admin = env.client.post(
        "/v1/search",
        headers=env.auth("admin"),
        json={"query": "ZX-777", "filters": {"categories": ["edge"]}},
    )
    assert capped_admin.status_code == 503
