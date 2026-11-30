"""Run closed-loop concurrency steps against a deployed demo and emit JSON."""
import argparse
import asyncio
import json
import math
import os
import platform
import time
from collections import Counter
from pathlib import Path

import httpx

from evaluation.seed import demo_token


def percentile(values: list[float], proportion: float):
    if not values:
        return None
    return round(sorted(values)[math.ceil(len(values) * proportion) - 1], 2)


async def measure(client, route, payload, concurrency, seconds):
    latencies = []
    outcomes = Counter()
    started = time.perf_counter()
    deadline = started + seconds

    async def worker():
        while time.perf_counter() < deadline:
            sent = time.perf_counter()
            try:
                response = await client.post(route, json=payload)
                code = str(response.status_code)
            except httpx.HTTPError:
                code = "transport_error"
            outcomes[code] += 1
            if code == "200":
                latencies.append((time.perf_counter() - sent) * 1000)

    await asyncio.gather(*(worker() for _ in range(concurrency)))
    elapsed = time.perf_counter() - started
    attempts = sum(outcomes.values())
    return {
        "concurrency": concurrency, "elapsed_seconds": round(elapsed, 2), "outcomes": dict(outcomes),
        "successes_per_second": round(len(latencies) / elapsed, 2),
        "error_rate": round(1 - len(latencies) / attempts, 4) if attempts else 1,
        "p50_ms": percentile(latencies, .50), "p95_ms": percentile(latencies, .95),
        "p99_ms": percentile(latencies, .99),
    }


async def run(args, token):
    limits = httpx.Limits(max_connections=max(args.concurrency), max_keepalive_connections=max(args.concurrency))
    async with httpx.AsyncClient(
        base_url=args.base, timeout=60, limits=limits, headers={"Authorization": f"Bearer {token}"},
    ) as client:
        user = (await client.get("/v1/me")).raise_for_status().json()
        payload = {"query" if args.route == "search" else "question": args.query}
        route = f"/v1/{args.route}"
        warmup = (await client.post(route, json=payload)).raise_for_status().json()
        if args.route == "search" and not warmup:
            raise SystemExit("Benchmark query returned no documents. Seed the evaluation corpus first.")
        if args.route == "chat" and warmup["status"] != "answered":
            raise SystemExit("Benchmark query produced no grounded answer. Check the corpus and model.")
        return {
            "route": route, "client_platform": platform.platform(), "model": user["model"],
            "server_hardware": args.hardware, "dataset": args.dataset, "cache_state": "one warmup request",
            "query_bytes": len(args.query.encode()), "server_context_bytes_limit": 12000,
            "steps": [await measure(client, route, payload, size, args.seconds) for size in args.concurrency],
        }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://localhost:3000")
    parser.add_argument("--oidc", default="http://localhost:8080")
    parser.add_argument("--route", choices=["search", "chat"], default="search")
    parser.add_argument("--concurrency", type=int, nargs="+", default=[10, 25, 50])
    parser.add_argument("--seconds", type=int, default=20)
    parser.add_argument("--query", default="What is the purchase approval deadline?")
    parser.add_argument("--dataset", default="corpus-v1")
    parser.add_argument("--hardware", required=True)
    parser.add_argument("--output", type=Path, default=Path("artifacts/load.json"))
    args = parser.parse_args()
    if args.seconds < 1 or min(args.concurrency) < 1:
        parser.error("Use a positive duration and positive concurrency")
    report = asyncio.run(run(args, os.environ.get("RAGENT_TOKEN") or demo_token(args.oidc, "alice")))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(args.output)


if __name__ == "__main__":
    main()
