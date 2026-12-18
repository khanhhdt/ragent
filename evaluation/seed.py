import argparse
import json
import mimetypes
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
    parser.add_argument("--corpus", type=Path, default=Path("evaluation/ci/corpus-real-subset.json"))
    parser.add_argument("--timeout", type=int, default=300)
    args = parser.parse_args()
    corpus_path = args.corpus.resolve()
    corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
    token = os.environ.get("RAGENT_TOKEN") or demo_token(args.oidc, "alice")
    with httpx.Client(base_url=args.base, headers={"Authorization": f"Bearer {token}"}, timeout=60) as api:
        existing = {entry["title"]: entry for entry in api.get("/v1/documents?limit=200").raise_for_status().json()}
        ids = []
        for entry in corpus["documents"]:
            title = entry["title"]
            if title in existing:
                doc_id = existing[title]["id"]
            else:
                if "path" in entry:
                    file_path = (corpus_path.parent / entry["path"]).resolve()
                    payload = file_path.read_bytes()
                    media_type = entry.get("media_type") or mimetypes.guess_type(title)[0] or "application/octet-stream"
                else:
                    payload = entry["text"].encode("utf-8")
                    media_type = entry.get("media_type") or "text/plain"
                response = api.post("/v1/documents", files={"file": (title, payload, media_type)})
                doc_id = response.raise_for_status().json()["id"]
            api.patch(f"/v1/documents/{doc_id}/acl", json={"departments": ["ops"]}).raise_for_status()
            ids.append(doc_id)
        pending = set(ids)
        deadline = time.monotonic() + args.timeout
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
