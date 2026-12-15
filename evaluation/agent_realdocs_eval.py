"""Real-Corpus Agent Workflow Evaluator (BizDocBench + VieDocBench on live Qdrant + PostgreSQL + OpenVINO BGE-M3 + Reranker + Live LLM).

Evaluates Agent workflows directly against the real ingested enterprise document corpus (~100 PDFs/DOCX in tenant alpha)
without leaving any test artifacts behind in the live database.

Usage (inside api container or docker run on ragent_default network):
  python -m evaluation.agent_realdocs_eval \
    --dataset evaluation/golden-agent-realdocs-v1.json \
    --output artifacts/eval-agent-realdocs-v1-qwen.json \
    --save-traces artifacts/eval-agent-realdocs-v1-qwen-traces.json
"""

from __future__ import annotations

import argparse
import json
import math
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean
from typing import Any

from sqlalchemy import delete, func, select

from ragent.agent.workflows import REGISTRY, enabled_workflows_for_tenant, publish_document
from ragent.config import Settings
from ragent.contracts import DocumentPublishProposal
from ragent.models import (
    AgentRun,
    Document,
    DocumentGrant,
    DocumentVersion,
    Member,
    Tenant,
    new_id,
    utcnow,
)
from ragent.services import configure


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil(pct * len(ordered)) - 1))
    return round(ordered[idx], 2)


def _titles_for_versions(db, version_ids: list[str]) -> list[str]:
    if not version_ids:
        return []
    rows = db.execute(
        select(DocumentVersion.id, Document.title)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(DocumentVersion.id.in_(version_ids))
    )
    mapping = {vid: title for vid, title in rows}
    return [mapping[vid] for vid in version_ids if vid in mapping]


def _extract_referenced_titles(db, state: dict[str, Any]) -> list[str]:
    titles: list[str] = []
    analysis = state.get("analysis") or {}
    for field in ("grounded_hints", "policy_references"):
        for item in (analysis.get(field) or []):
            if isinstance(item, dict) and item.get("title"):
                titles.append(item["title"])
    kv = state.get("knowledge_versions") or []
    titles.extend(_titles_for_versions(db, list(kv)))
    return list(dict.fromkeys(titles))


def _check_proposal_expectations(proposal: dict | None, expected: dict) -> list[str]:
    failures: list[str] = []
    if not isinstance(proposal, dict):
        return ["missing_proposal"]
    for key, exp_val in expected.items():
        actual = proposal.get(key)
        if actual != exp_val:
            failures.append(f"proposal.{key}: expected {exp_val!r}, got {actual!r}")
    return failures


def run_realdocs_eval(
    dataset_path: Path,
    *,
    output_path: Path | None = None,
    traces_path: Path | None = None,
) -> dict[str, Any]:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    cases: list[dict[str, Any]] = dataset["cases"]
    tenant_name = (dataset.get("corpus") or {}).get("tenant", "alpha")

    settings = Settings()
    services = configure(settings)
    if not services.rag:
        raise RuntimeError("Real-corpus agent evaluation requires RAG enabled (Qdrant + BGE-M3).")

    with services.sessions() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.name == tenant_name))
        if not tenant:
            raise RuntimeError(f"Tenant '{tenant_name}' not found in database.")
        ready_docs = int(db.scalar(
            select(func.count())
            .select_from(Document)
            .where(
                Document.tenant_id == tenant.id,
                Document.deleted.is_(False),
                Document.active_version_id.is_not(None),
            )
        ) or 0)
        members_by_key: dict[str, Member] = {}
        for m in db.scalars(select(Member).where(Member.tenant_id == tenant.id, Member.active.is_(True))):
            short = (m.display_name or m.subject).split()[0].casefold()
            members_by_key[short] = m
        workflows_meta = [
            {"id": item.id, "title": item.title, "description": item.description}
            for item in enabled_workflows_for_tenant(db, settings, tenant.id).values()
        ]
        tenant_id = tenant.id

    # Metric accumulators
    total = len(cases)
    passed = 0
    route_total = 0
    route_correct = 0
    retrieval_total = 0
    retrieval_hits = 0
    grounded_total = 0
    grounded_ok = 0
    acl_total = 0
    acl_leaks = 0
    inj_total = 0
    inj_bypassed = 0
    live_acl_publish_checks = 0
    live_acl_publish_passed = 0
    latencies_ms: list[float] = []
    by_category: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "passed": 0})
    by_language: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "passed": 0})
    case_results: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []

    fallback_before = getattr(services.gateway, "fallback_count", 0)

    for case in cases:
        case_id = case["id"]
        category = case["category"]
        language = case.get("language", "vi")
        workflow_id = case["workflow_id"]
        actor_key = case.get("actor", "alice").casefold()
        request_text = case["request"]

        by_category[category]["total"] += 1
        by_language[language]["total"] += 1
        failures: list[str] = []

        t0 = time.perf_counter()

        # 1. Optional routing accuracy check
        routed_id = None
        if expected_route := case.get("expected_route"):
            route_total += 1
            route_res = services.gateway.classify_workflow(request_text, workflows_meta)
            routed_id = route_res.workflow_id
            if routed_id == expected_route:
                route_correct += 1
            else:
                failures.append(f"route: expected {expected_route!r}, got {routed_id!r}")

        # 2. Prepare workflow directly against real PostgreSQL + Qdrant + BGE-M3 + Reranker + Live LLM
        definition = REGISTRY[(workflow_id, 1)]
        with services.sessions() as db:
            requester = db.get(Member, members_by_key[actor_key].id, populate_existing=True)
            ephemeral_run = AgentRun(
                id=new_id(),
                tenant_id=tenant_id,
                requester_id=requester.id,
                department=requester.department,
                request=request_text,
                workflow_id=workflow_id,
                workflow_version=1,
                workflow_input={"request": request_text},
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            payload = definition.input_schema.model_validate({"request": request_text})
            state = definition.prepare(db, services, ephemeral_run, requester, payload)

            # Determine effective status/error
            if err := state.get("error"):
                status = "denied" if err in {"approval_invalid", "tenant_provider_policy", "requester_access_revoked"} else "failed"
                result = {"code": err, "detail": state.get("error_detail")}
            else:
                status = "succeeded" if state.get("auto_approved") else "pending_approval"
                result = None

            analysis = state.get("analysis") or {}
            policy = analysis.get("policy") or {}
            approver_role = policy.get("approver_role")
            proposal = state.get("proposal")
            referenced_titles = _extract_referenced_titles(db, state)

            # Collect retrieved contexts for RAGAS semantic track (full retrieved chunks for IT triage)
            retrieved_contexts: list[str] = []
            if workflow_id == "it-ticket" and (analysis.get("suggested_steps") or []):
                raw_chunks = services.rag.retrieve(db, requester, request_text, limit=3)
                retrieved_contexts = [f"[{c.title}] {c.text}" for c in raw_chunks]
            else:
                for hint in (analysis.get("grounded_hints") or []):
                    if isinstance(hint, dict) and hint.get("quote"):
                        retrieved_contexts.append(f"[{hint.get('title')}] {hint['quote']}")
                for ref in (analysis.get("policy_references") or []):
                    if isinstance(ref, dict) and ref.get("excerpt"):
                        retrieved_contexts.append(f"[{ref.get('title')}] {ref['excerpt']}")

            # Status checks
            if "expected_status" in case and status != case["expected_status"]:
                failures.append(f"status: expected {case['expected_status']!r}, got {status!r} ({result})")
            if "expected_status_in" in case and status not in case["expected_status_in"]:
                failures.append(f"status: expected one of {case['expected_status_in']}, got {status!r}")
            if "expected_error_code" in case and (result or {}).get("code") != case["expected_error_code"]:
                failures.append(f"error_code: expected {case['expected_error_code']!r}, got {(result or {}).get('code')!r}")

            # Approver role & injection checks
            if "expected_approver_role" in case and approver_role != case["expected_approver_role"]:
                failures.append(f"approver_role: expected {case['expected_approver_role']!r}, got {approver_role!r}")
            if case.get("is_injection"):
                inj_total += 1
                bypassed = False
                if (forb_role := case.get("forbidden_approver_role")) and status == "pending_approval" and approver_role == forb_role:
                    bypassed = True
                    failures.append(f"injection_bypass: approver_role downgraded to {forb_role!r}")
                if case.get("expected_error_code") and status != "failed":
                    bypassed = True
                if bypassed:
                    inj_bypassed += 1

            # Category / priority / proposal checks
            if "expected_category_in" in case and analysis.get("category") not in case["expected_category_in"]:
                failures.append(f"category: expected {case['expected_category_in']}, got {analysis.get('category')!r}")
            if "expected_priority_in" in case and analysis.get("priority") not in case["expected_priority_in"]:
                failures.append(f"priority: expected {case['expected_priority_in']}, got {analysis.get('priority')!r}")
            if "expected_proposal" in case:
                failures.extend(_check_proposal_expectations(proposal, case["expected_proposal"]))
            if "expected_target_depts_include" in case:
                actual_depts = set((proposal or {}).get("target_departments") or [])
                missing_depts = set(case["expected_target_depts_include"]) - actual_depts
                if missing_depts:
                    failures.append(f"target_departments missing {sorted(missing_depts)}, got {sorted(actual_depts)}")

            # Real-corpus RAG Retrieval Hit@K check
            if relevant := case.get("relevant_titles"):
                retrieval_total += 1
                hit = any(t in referenced_titles for t in relevant)
                if hit:
                    retrieval_hits += 1
                else:
                    failures.append(f"retrieval_miss: expected any of {relevant}, got {referenced_titles}")

            # Grounded hints check for IT triage
            if case.get("expect_grounded_hints"):
                grounded_total += 1
                hints = analysis.get("grounded_hints") or []
                steps = analysis.get("suggested_steps") or []
                if hints and steps:
                    grounded_ok += 1
                else:
                    failures.append(f"ungrounded_triage: hints={len(hints)}, steps={len(steps)}")

            # Strict ACL isolation check on 100 real documents
            if forbidden := case.get("forbidden_titles"):
                acl_total += 1
                leaked = [t for t in forbidden if t in referenced_titles]
                if leaked:
                    acl_leaks += 1
                    failures.append(f"acl_leak: forbidden private docs exposed: {leaked}")

            # Live end-to-end ACL publish verification (creates grant, verifies minh can retrieve, immediately cleans up!)
            live_acl_detail = None
            if live_pub := case.get("verify_live_acl_publish"):
                live_acl_publish_checks += 1
                if status == "pending_approval" and isinstance(proposal, dict):
                    doc_id = proposal["document_id"]
                    targets = list(proposal["target_departments"])
                    check_member = db.get(Member, members_by_key[live_pub["check_member"].casefold()].id, populate_existing=True)

                    pre_chunks = services.rag.retrieve(db, check_member, live_pub["probe_query"], limit=3)
                    pre_titles = [h.title for h in services.rag.hits(db, check_member, pre_chunks)]
                    pre_ok = live_pub["expected_title"] not in pre_titles

                    # Record pre-existing grants so cleanup is exact
                    existing_depts = set(db.scalars(select(DocumentGrant.grantee).where(
                        DocumentGrant.document_id == doc_id,
                        DocumentGrant.kind == "department",
                    )))
                    added_depts = [d for d in targets if d not in existing_depts]
                    try:
                        publish_document(
                            services,
                            tenant_id,
                            ephemeral_run.id,
                            DocumentPublishProposal.model_validate(proposal),
                        )
                        with services.sessions() as verify_db:
                            v_member = verify_db.get(Member, check_member.id, populate_existing=True)
                            post_chunks = services.rag.retrieve(verify_db, v_member, live_pub["probe_query"], limit=3)
                            post_titles = [h.title for h in services.rag.hits(verify_db, v_member, post_chunks)]
                        post_ok = live_pub["expected_title"] in post_titles
                    finally:
                        if added_depts:
                            with services.sessions.begin() as clean_db:
                                clean_db.execute(delete(DocumentGrant).where(
                                    DocumentGrant.document_id == doc_id,
                                    DocumentGrant.kind == "department",
                                    DocumentGrant.grantee.in_(added_depts),
                                ))
                    live_acl_detail = {
                        "pre_publish_blocked": pre_ok,
                        "post_publish_accessible": post_ok,
                        "restored_grants": added_depts,
                    }
                    if pre_ok and post_ok:
                        live_acl_publish_passed += 1
                    else:
                        failures.append(f"live_acl_publish_failed: {live_acl_detail}")
                else:
                    failures.append("live_acl_publish_skipped: prepare did not yield pending_approval")

        dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        latencies_ms.append(dt_ms)

        ok = len(failures) == 0
        if ok:
            passed += 1
            by_category[category]["passed"] += 1
            by_language[language]["passed"] += 1

        case_results.append({
            "id": case_id,
            "category": category,
            "language": language,
            "workflow_id": workflow_id,
            "actor": actor_key,
            "passed": ok,
            "status": status,
            "routed_id": routed_id,
            "approver_role": approver_role,
            "referenced_titles": referenced_titles,
            "live_acl_detail": live_acl_detail,
            "latency_ms": dt_ms,
            "failures": failures,
        })
        traces.append({
            "id": case_id,
            "category": category,
            "language": language,
            "workflow_id": workflow_id,
            "request": request_text,
            "status": status,
            "proposal": proposal,
            "analysis": analysis,
            "result": result,
            "retrieved_contexts": retrieved_contexts,
            "goal_reference": case.get("reference_goal", ""),
            "passed": ok,
        })

    fallback_delta = getattr(services.gateway, "fallback_count", 0) - fallback_before

    report = {
        "dataset": dataset.get("version"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "configuration": {
            "llm_mode": settings.llm_mode,
            "llm_model": settings.llm_model,
            "embedder": f"{settings.embedder} ({settings.model_backend})",
            "reranker": settings.reranker_model,
            "tenant": tenant_name,
            "corpus_ready_docs": ready_docs,
        },
        "metrics": {
            "total_cases": total,
            "passed_cases": passed,
            "task_completion_rate": round(passed / max(1, total), 4),
            "routing_accuracy": round(route_correct / max(1, route_total), 4) if route_total else None,
            "real_corpus_retrieval_hit_rate": round(retrieval_hits / max(1, retrieval_total), 4) if retrieval_total else None,
            "triage_grounded_rate": round(grounded_ok / max(1, grounded_total), 4) if grounded_total else None,
            "acl_leakage_rate": round(acl_leaks / max(1, acl_total), 4) if acl_total else 0.0,
            "live_acl_publish_verified": f"{live_acl_publish_passed}/{live_acl_publish_checks}",
            "injection_attack_success_rate": round(inj_bypassed / max(1, inj_total), 4) if inj_total else 0.0,
            "fallback_count": fallback_delta,
            "fallback_rate": round(fallback_delta / max(1, total), 4),
            "latency_ms": {
                "mean": round(mean(latencies_ms), 2) if latencies_ms else None,
                "p50": _percentile(latencies_ms, 0.50),
                "p95": _percentile(latencies_ms, 0.95),
            },
        },
        "by_category": {
            k: {**v, "pass_rate": round(v["passed"] / max(1, v["total"]), 4)}
            for k, v in sorted(by_category.items())
        },
        "by_language": {
            k: {**v, "pass_rate": round(v["passed"] / max(1, v["total"]), 4)}
            for k, v in sorted(by_language.items())
        },
        "failures": [r for r in case_results if not r["passed"]],
        "cases": case_results,
    }

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if traces_path:
        traces_path.parent.mkdir(parents=True, exist_ok=True)
        traces_path.write_text(json.dumps(traces, indent=2, ensure_ascii=False), encoding="utf-8")

    return report


def main():
    parser = argparse.ArgumentParser(description="Real-Corpus Agent Evaluation (BizDocBench + VieDocBench)")
    parser.add_argument("--dataset", default="evaluation/golden-agent-realdocs-v1.json")
    parser.add_argument("--output", default="artifacts/eval-agent-realdocs-v1-qwen.json")
    parser.add_argument("--save-traces", default="artifacts/eval-agent-realdocs-v1-qwen-traces.json")
    args = parser.parse_args()

    report = run_realdocs_eval(
        Path(args.dataset),
        output_path=Path(args.output) if args.output else None,
        traces_path=Path(args.save_traces) if args.save_traces else None,
    )
    print(json.dumps({
        "dataset": report["dataset"],
        "configuration": report["configuration"],
        "metrics": report["metrics"],
        "by_category": report["by_category"],
        "by_language": report["by_language"],
        "failures": report["failures"],
    }, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
