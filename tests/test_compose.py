"""Run against Compose with real OIDC, PostgreSQL, object storage and indexes."""
import os
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest

from evaluation.seed import demo_token

pytestmark = [
    pytest.mark.services,
    pytest.mark.skipif(os.environ.get("RAGENT_COMPOSE_TEST") != "1", reason="Compose test is opt-in"),
]
BASE = os.environ.get("RAGENT_BASE_URL", "http://localhost:3000")
OIDC = os.environ.get("RAGENT_OIDC_URL", "http://localhost:8080")


def http(name):
    return httpx.Client(
        base_url=BASE, headers={"Authorization": f"Bearer {demo_token(OIDC, name)}"}, timeout=20,
    )


def wait_status(client, path, target):
    timeout = time.monotonic() + 75
    result = None
    while time.monotonic() < timeout:
        result = client.get(path).raise_for_status().json()
        if result["status"] == target:
            return result
        if result["status"] in {"failed", "denied", "needs_reconciliation"}:
            break
        time.sleep(.5)
    pytest.fail(f"Expected {target}, last response: {result}")


def test_compose_documents_respect_grants_tenant_and_revocation():
    marker = f"smoke{uuid4().hex[:10]}"
    private = f"The {marker} compliance deadline is 48 hours."
    other = f"The {marker} compliance deadline is BLUE-887."
    with http("alice") as owner, http("linh") as colleague, http("minh") as other_department, http("bob") as other_tenant:
        records = [
            (owner, owner.post(
                "/v1/documents", files={"file": (f"{marker}.txt", private.encode(), "text/plain")},
            ).raise_for_status().json()),
            (other_tenant, other_tenant.post(
                "/v1/documents", files={"file": (f"{marker}.txt", other.encode(), "text/plain")},
            ).raise_for_status().json()),
        ]
        try:
            for client, record in records:
                wait_status(client, f"/v1/documents/{record['id']}/status", "ready")
            document, beta = (record for _, record in records)
            path = f"/v1/documents/{document['id']}"
            owner.patch(f"{path}/acl", json={"departments": ["ops"]}).raise_for_status()
            query = f"What is the {marker} compliance deadline?"
            for client, forbidden in ((colleague, beta), (other_department, document), (other_tenant, document)):
                hits = client.post("/v1/search", json={"query": query}).raise_for_status().json()
                assert forbidden["id"] not in {result["document_id"] for result in hits}
            answer = colleague.post("/v1/chat", json={"question": query}).raise_for_status().json()
            assert answer["status"] == "answered" and "48 hours" in answer["answer"]
            citation = answer["citations"][0]
            assert citation["document_id"] == document["id"]
            assert colleague.get(citation["url"]).raise_for_status().text == private
            assert other_tenant.get(citation["url"]).status_code == 404
            owner.patch(f"{path}/acl", json={}).raise_for_status()
            assert colleague.get(citation["url"]).status_code == 404
            assert colleague.get(f"/v1/conversations/{answer['conversation_id']}").json() == []
        finally:
            for client, record in records:
                client.delete(f"/v1/documents/{record['id']}").raise_for_status()


def test_compose_concurrent_approval_returns_one_order():
    with http("alice") as employee, http("linh") as manager, http("beta-manager") as other_tenant:
        run = employee.post("/v1/agent/runs", json={"request": "Mua 2 máy LAP-100"}).raise_for_status().json()
        path = f"/v1/agent/runs/{run['id']}"
        approval = wait_status(employee, path, "pending_approval")["approval"]
        decision = f"/v1/approvals/{approval['id']}/decision"
        args = {"decision": "approve", "proposal_hash": approval["proposal_hash"]}
        assert other_tenant.post(decision, json=args).status_code == 404
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: manager.post(decision, json=args), range(2)))
        assert all(response.status_code == 202 for response in replies)
        order = wait_status(employee, path, "succeeded")["result"]["order_id"]
        assert manager.post(decision, json=args).status_code == 202
        assert employee.get(path).json()["result"]["order_id"] == order


def test_compose_ocr_preserves_pdf_page_in_citation():
    import io

    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1400, 420), "white")
    ImageDraw.Draw(image).text(
        (45, 110), "The OCR policy deadline is 48 hours.",
        font=ImageFont.load_default(size=52), fill="black",
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PDF", resolution=144)
    with http("alice") as client:
        doc = client.post("/v1/documents", files={
            "file": (f"scanned-{uuid4().hex}.pdf", buffer.getvalue(), "application/pdf"),
        }).raise_for_status().json()
        path = f"/v1/documents/{doc['id']}"
        try:
            wait_status(client, f"{path}/status", "ready")
            hits = client.post("/v1/search", json={"query": "OCR policy deadline"}).raise_for_status().json()
            hit = next(result for result in hits if result["document_id"] == doc["id"])
            assert hit["page"] == 1 and "48 hours" in hit["text"]
        finally:
            client.delete(path).raise_for_status()


def test_compose_versioned_ticket_reaches_sandbox_receipt():
    with http("alice") as employee, http("linh") as manager:
        listing = employee.get("/v1/agent/workflows").raise_for_status().json()
        assert {"purchase", "it-ticket"}.issubset({item["id"] for item in listing})
        run = employee.post("/v1/agent/runs", json={
            "workflow_id": "it-ticket", "input": {"request": "VPN client requires assistance"},
        }).raise_for_status().json()
        path = f"/v1/agent/runs/{run['id']}"
        pending = wait_status(employee, path, "pending_approval")
        assert pending["workflow_version"] == 1 and pending["proposal"] == {
            "summary": "VPN client requires assistance",
        }
        approval = pending["approval"]
        manager.post(f"/v1/approvals/{approval['id']}/decision", json={
            "decision": "approve", "proposal_hash": approval["proposal_hash"],
        }).raise_for_status()
        assert wait_status(employee, path, "succeeded")["result"]["ticket_id"]
