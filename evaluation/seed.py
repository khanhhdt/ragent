import argparse
import json
import os
import time
from pathlib import Path

import httpx


def demo_token(oidc: str, username: str) -> str:
    response = httpx.post(
        f"{oidc.rstrip('/')}/realms/ragent/protocol/openid-connect/token",
        data={
            "client_id": "ragent-cli", "grant_type": "password",
            "username": username, "password": os.environ.get("RAGENT_DEMO_PASSWORD", "ragent-demo"),
        },
        timeout=10,
    )
    return response.raise_for_status().json()["access_token"]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:3000")
    parser.add_argument("--oidc", default="http://localhost:8080")
    parser.add_argument("--corpus", type=Path, default=Path("evaluation/corpus-v1.json"))
    args = parser.parse_args()
    corpus = json.loads(args.corpus.read_text())
    token = os.environ.get("RAGENT_TOKEN") or demo_token(args.oidc, "alice")
    with httpx.Client(base_url=args.base, headers={"Authorization": f"Bearer {token}"}, timeout=30) as api:
        existing = {entry["title"]: entry for entry in api.get("/v1/documents").raise_for_status().json()}
        ids = []
        for entry in corpus["documents"]:
            title = entry["title"]
            if title in existing:
                doc_id = existing[title]["id"]
            else:
                response = api.post("/v1/documents", files={"file": (title, entry["text"].encode(), "text/plain")})
                doc_id = response.raise_for_status().json()["id"]
            api.patch(f"/v1/documents/{doc_id}/acl", json={"departments": ["ops"]}).raise_for_status()
            ids.append(doc_id)
        pending = set(ids)
        deadline = time.monotonic() + 180
        while pending and time.monotonic() < deadline:
            for doc_id in list(pending):
                status = api.get(f"/v1/documents/{doc_id}/status").raise_for_status().json()["status"]
                if status == "ready":
                    pending.remove(doc_id)
                elif status == "failed":
                    raise SystemExit(f"Ingestion failed for {doc_id}")
            if pending:
                time.sleep(1)
        if pending:
            raise SystemExit(f"{len(pending)} documents are still processing")
    print(f"Indexed {len(ids)} documents for {corpus['version']}")


if __name__ == "__main__":
    main()
