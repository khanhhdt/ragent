from datetime import timedelta
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from opentelemetry.trace import get_current_span
from sqlalchemy import func, select

from ragent.agent.connectors import get_connectors
from ragent.agent.notifications import enqueue_notification
from ragent.agent.redaction import redact_dict
from ragent.agent.sandbox import TerminalSandboxError, payload_hash
from ragent.agent.workflows import (
    REGISTRY,
    TerminalWorkflowError,
    effective_approval_ttl,
    evaluate_policy,
    is_workflow_enabled,
    load_workflow_policy,
    may_review,
    run_approval_steps,
)
from ragent.models import AgentRun, Approval, AuditEvent, Document, DocumentGrant, Member, ToolExecution, utc_time, utcnow
from ragent.observability import AGENT_RUNS, operation


class WorkflowState(TypedDict, total=False):
    request: str
    proposal: dict
    approved: bool
    auto_approved: bool
    knowledge_versions: list
    analysis: dict
    result: dict
    error: str
    error_detail: str
    error_meta: dict


def audit(db, run: AgentRun, action: str, actor_id: str | None = None, details: dict | None = None):
    payload = redact_dict(details) if details is not None else None
    span = get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and getattr(ctx, "is_valid", False) and ctx.trace_id:
        payload = dict(payload or {})
        payload.setdefault("trace_id", f"{ctx.trace_id:032x}")
    db.add(AuditEvent(
        tenant_id=run.tenant_id,
        run_id=run.id,
        action=action,
        actor_id=actor_id,
        details=payload,
    ))


def latest_approval(db, run_id: str, action_key: str) -> Approval | None:
    return db.scalar(
        select(Approval)
        .where(Approval.run_id == run_id, Approval.action_key == action_key)
        .order_by(Approval.step_order.desc())
    )


def approval_chain_position(db, run_id: str, action_key: str, step_order: int) -> int:
    last_reset = db.scalar(
        select(func.max(Approval.step_order)).where(
            Approval.run_id == run_id,
            Approval.action_key == action_key,
            Approval.step_order < step_order,
            Approval.decision == "changes_requested",
        )
    ) or 0
    return int(db.scalar(
        select(func.count())
        .select_from(Approval)
        .where(
            Approval.run_id == run_id,
            Approval.action_key == action_key,
            Approval.step_order > last_reset,
            Approval.step_order <= step_order,
        )
    ) or 0)


def _record_run_metric(workflow_id: str, status: str):
    AGENT_RUNS.labels(workflow_id, status).inc()


def _upsert_tool_execution(
    db,
    run_id: str,
    action_key: str,
    tool_version: int,
    proposal_hash: str,
    status: str,
    receipt: dict | None = None,
):
    existing = db.get(ToolExecution, (run_id, action_key))
    if existing is None:
        db.add(ToolExecution(
            run_id=run_id,
            action_key=action_key,
            tool_version=tool_version,
            execution_key=run_id,
            payload_hash=proposal_hash,
            status=status,
            receipt=receipt,
        ))
    else:
        existing.tool_version = tool_version
        existing.payload_hash = proposal_hash
        existing.status = status
        if receipt is not None:
            existing.receipt = receipt


def _build_and_invoke_graph(
    services,
    run_snapshot: dict,
    approval_decision: str | None,
    *,
    shared_db=None,
) -> dict:
    definition = REGISTRY[(run_snapshot["workflow_id"], run_snapshot["workflow_version"])]
    tool = definition.tool
    run_id = run_snapshot["id"]
    tenant_id = run_snapshot["tenant_id"]
    requester_id = run_snapshot["requester_id"]
    department = run_snapshot["department"]

    def _with_read_db(fn):
        if shared_db is not None:
            return fn(shared_db)
        with services.sessions() as read_db:
            return fn(read_db)

    def prepare(state: WorkflowState):
        raw_input = {
            k: v for k, v in (run_snapshot["workflow_input"] or {}).items()
            if not str(k).startswith("_")
        }
        payload = definition.input_schema.model_validate(
            raw_input or {"request": state["request"]}
        )

        def _run_prepare(read_db):
            run_obj = read_db.get(AgentRun, run_id, populate_existing=True)
            requester = read_db.get(Member, requester_id, populate_existing=True)
            if (
                not run_obj or not requester or not requester.active
                or requester.tenant_id != tenant_id or requester.department != department
            ):
                return {"error": "requester_access_revoked"}
            return definition.prepare(read_db, services, run_obj, requester, payload)

        return _with_read_db(_run_prepare)

    def approval_gate(state: WorkflowState):
        return {"approved": interrupt({"proposal_hash": payload_hash(state["proposal"])}) == "approve"}

    def execute(state: WorkflowState):
        proposal_dict = state["proposal"]
        expected_hash = payload_hash(proposal_dict)
        is_auto = bool(state.get("auto_approved"))

        def _verify_and_check_existing(read_db):
            run_obj = read_db.get(AgentRun, run_id, populate_existing=True)
            requester = read_db.get(Member, requester_id, populate_existing=True)
            if (
                not run_obj or not requester or not requester.active
                or requester.tenant_id != tenant_id or requester.department != department
            ):
                return ("error", "approval_invalid")

            if is_auto:
                tenant_policy = load_workflow_policy(read_db, tenant_id, run_snapshot["workflow_id"])
                policy = evaluate_policy(definition, services.settings, proposal_dict, requester, tenant_policy)
                if policy.require_approval:
                    return ("error", "approval_invalid")
                expected_approval_hash = expected_hash
            else:
                approval = latest_approval(read_db, run_id, tool.key)
                reviewer = (
                    read_db.get(Member, approval.decided_by, populate_existing=True)
                    if approval and approval.decided_by else None
                )
                steps = run_approval_steps(run_obj)
                chain_pos = (
                    approval_chain_position(read_db, run_id, tool.key, approval.step_order)
                    if approval else 0
                )
                if (
                    not approval or approval.decision != "approve"
                    or utc_time(approval.expires_at) <= utcnow()
                    or expected_hash != approval.proposal_hash
                    or not reviewer or not may_review(reviewer, run_obj, db=read_db, approval=approval)
                    or (steps and chain_pos < len(steps))
                ):
                    return ("error", "approval_invalid")
                expected_approval_hash = approval.proposal_hash

            existing = read_db.get(ToolExecution, (run_id, tool.key))
            if existing and existing.status == "succeeded":
                if existing.payload_hash != expected_approval_hash or existing.tool_version != tool.version:
                    raise TerminalWorkflowError(
                        "Stored receipt does not match approved action",
                        code="receipt_mismatch",
                        needs_reconciliation=True,
                    )
                return ("cached", existing.receipt)
            return ("execute", expected_approval_hash)

        verdict, detail = _with_read_db(_verify_and_check_existing)
        if verdict == "error":
            return {"error": detail}
        if verdict == "cached":
            return {"result": detail}

        expected_approval_hash = detail
        with operation(f"tool_{tool.key}"):
            try:
                receipt = tool.execute(
                    services, tenant_id, run_id, tool.schema.model_validate(proposal_dict),
                )
            except TerminalSandboxError as error:
                is_conflict = "bound to a different proposal" in str(error)
                raise TerminalWorkflowError(
                    str(error),
                    code="connector_conflict" if is_conflict else "connector_rejected",
                    needs_reconciliation=is_conflict,
                ) from error
            except httpx.HTTPStatusError as error:
                if 400 <= error.response.status_code < 500 and error.response.status_code != 429:
                    raise TerminalWorkflowError(
                        f"Connector rejected request ({error.response.status_code})",
                        code="connector_rejected",
                        needs_reconciliation=False,
                    ) from error
                raise
        if receipt.get("payload_hash") != expected_approval_hash or not receipt.get(tool.receipt_field):
            raise TerminalWorkflowError(
                "Invalid connector receipt",
                code="invalid_connector_receipt",
                needs_reconciliation=True,
            )
        return {"result": {tool.receipt_field: receipt[tool.receipt_field]}}

    def after_prepare(state: WorkflowState):
        if state.get("error"):
            return END
        if state.get("auto_approved"):
            return tool.key
        return "approval"

    workflow = StateGraph(WorkflowState)
    workflow.add_node("prepare", prepare)
    workflow.add_node("approval", approval_gate)
    # The purchase node retains its name so deployed v1 checkpoints are resumable.
    workflow.add_node(tool.key, execute)
    workflow.add_edge(START, "prepare")
    workflow.add_conditional_edges("prepare", after_prepare)
    workflow.add_conditional_edges("approval", lambda state: tool.key if state["approved"] else END)
    workflow.add_edge(tool.key, END)
    graph = workflow.compile(checkpointer=services.checkpointer)
    revision = int((run_snapshot.get("workflow_input") or {}).get("_revision") or 0)
    thread_id = f"{tenant_id}:{run_id}" if revision == 0 else f"{tenant_id}:{run_id}:r{revision}"
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 8}
    snapshot = graph.get_state(config)
    suspended = any(task.interrupts for task in snapshot.tasks)
    if not snapshot.values:
        return graph.invoke({"request": run_snapshot["request"]}, config, durability="sync")
    if suspended and approval_decision:
        return graph.invoke(Command(resume=approval_decision), config, durability="sync")
    if snapshot.next and not suspended:
        return graph.invoke(None, config, durability="sync")
    return snapshot.values


def apply_workflow_state(db, run: AgentRun, services, state: dict):
    definition = REGISTRY[(run.workflow_id, run.workflow_version)]
    tool = definition.tool
    approval = latest_approval(db, run.id, tool.key)
    now = utcnow()
    run.knowledge_versions = state.get("knowledge_versions", [])
    if "analysis" in state and state["analysis"] is not None:
        run.analysis = state["analysis"]
    if proposal := state.get("proposal"):
        run.proposal = proposal

    if error := state.get("error"):
        run.status = "denied" if error in {"approval_invalid", "tenant_provider_policy", "requester_access_revoked"} else "failed"
        result: dict = {"code": error}
        if detail := state.get("error_detail"):
            result["detail"] = detail
        if meta := state.get("error_meta"):
            result["meta"] = meta
        run.result = result
        run.updated_at = now
        audit(db, run, error, details={"code": error})
        _record_run_metric(run.workflow_id, run.status)
    elif state.get("result"):
        run.status = "succeeded"
        run.result = state["result"]
        run.updated_at = now
        expected_hash = approval.proposal_hash if approval else payload_hash(state["proposal"])
        _upsert_tool_execution(
            db, run.id, tool.key, tool.version, expected_hash, "succeeded", receipt=state["result"],
        )
        if state.get("auto_approved"):
            audit(db, run, "approval_auto_approved")
        audit(db, run, f"{tool.key}_created", details={"receipt": state["result"]})
        enqueue_notification(
            db,
            run,
            "run_succeeded",
            {"receipt": state["result"]},
            recipient_id=run.requester_id,
            settings=services.settings,
        )
        _record_run_metric(run.workflow_id, "succeeded")
    elif state.get("approved") is False:
        run.status = "rejected"
        run.updated_at = now
        audit(db, run, "workflow_rejected")
        _record_run_metric(run.workflow_id, "rejected")
    elif proposal := state.get("proposal"):
        run.proposal = proposal
        run.status = "pending_approval"
        run.updated_at = now
        if approval is None or approval.decision == "changes_requested":
            tenant_policy = load_workflow_policy(db, run.tenant_id, run.workflow_id)
            ttl = effective_approval_ttl(services.settings, tenant_policy)
            steps = run_approval_steps(run)
            first_role = steps[0] if steps else definition.approver_role
            next_step = (approval.step_order + 1) if approval else 1
            db.add(Approval(
                run_id=run.id,
                action_key=tool.key,
                step_order=next_step,
                required_role=first_role,
                proposal_hash=payload_hash(proposal),
                expires_at=now + timedelta(seconds=ttl),
            ))
            audit(
                db,
                run,
                "approval_requested",
                details={"step_order": next_step, "required_role": first_role, "total_steps": len(steps) or 1},
            )
            enqueue_notification(
                db,
                run,
                "approval_requested",
                {"step_order": next_step, "required_role": first_role, "total_steps": len(steps) or 1},
                recipient_role=first_role,
                settings=services.settings,
            )
            _record_run_metric(run.workflow_id, "pending_approval")
    else:
        raise RuntimeError("Workflow finished without a result or an approval checkpoint")

    span = get_current_span()
    span.set_attribute("agent.workflow_id", run.workflow_id)
    span.set_attribute("agent.run_id", run.id)
    span.set_attribute("agent.status", run.status)


def advance_workflow(db, run: AgentRun, services):
    definition = REGISTRY.get((run.workflow_id, run.workflow_version))
    if not definition or not is_workflow_enabled(db, services.settings, run.tenant_id, run.workflow_id):
        run.status = "denied"
        run.result = {"code": "workflow_unavailable", "detail": "Quy trình này hiện không được bật."}
        run.updated_at = utcnow()
        audit(db, run, "workflow_unavailable")
        _record_run_metric(run.workflow_id, "denied")
        return
    requester = db.get(Member, run.requester_id, populate_existing=True)
    if (
        not requester or not requester.active
        or requester.tenant_id != run.tenant_id or requester.department != run.department
    ):
        run.status = "denied"
        run.result = {"code": "requester_access_revoked", "detail": "Quyền truy cập của người yêu cầu đã bị thu hồi."}
        run.updated_at = utcnow()
        audit(db, run, "requester_access_revoked")
        _record_run_metric(run.workflow_id, "denied")
        return
    approval = latest_approval(db, run.id, definition.tool.key)
    if (
        run.status == "pending_approval"
        and approval is not None
        and not approval.decision
        and utc_time(approval.expires_at) <= utcnow()
    ):
        run.status = "expired"
        run.updated_at = utcnow()
        audit(db, run, "approval_expired")
        _record_run_metric(run.workflow_id, "expired")
        return
    run_snapshot = {
        "id": run.id,
        "tenant_id": run.tenant_id,
        "requester_id": run.requester_id,
        "department": run.department,
        "request": run.request,
        "workflow_id": run.workflow_id,
        "workflow_version": run.workflow_version,
        "workflow_input": run.workflow_input,
    }
    resume_decision = (
        approval.decision if (approval and approval.decision in {"approve", "reject"}) else None
    )
    state = _build_and_invoke_graph(
        services,
        run_snapshot,
        resume_decision,
        shared_db=db,
    )
    apply_workflow_state(db, run, services, state)


def reconcile_run(db, run: AgentRun, services, actor_id: str) -> AgentRun:
    definition = REGISTRY.get((run.workflow_id, run.workflow_version))
    if not definition:
        raise TerminalWorkflowError("Workflow definition not found", code="workflow_unavailable")
    tool = definition.tool
    approval = latest_approval(db, run.id, tool.key)
    existing = db.get(ToolExecution, (run.id, tool.key))
    expected_hash = (
        (approval.proposal_hash if approval else None)
        or (existing.payload_hash if existing else None)
        or (payload_hash(run.proposal) if run.proposal else None)
    )
    if not expected_hash:
        raise TerminalWorkflowError("Cannot reconcile run without proposal hash", code="missing_proposal_hash")

    with operation(f"reconcile_{tool.key}"):
        if tool.key == "publish" and isinstance(run.proposal, dict):
            doc_id = run.proposal.get("document_id")
            targets = set(run.proposal.get("target_departments") or [])
            doc = db.scalar(select(Document).where(
                Document.id == doc_id,
                Document.tenant_id == run.tenant_id,
                Document.deleted.is_(False),
            ))
            existing_depts = set(db.scalars(select(DocumentGrant.grantee).where(
                DocumentGrant.document_id == doc_id,
                DocumentGrant.kind == "department",
            ))) if doc else set()
            if doc and targets and targets.issubset(existing_depts):
                receipt = {tool.receipt_field: f"pub-{str(doc_id)[:8]}-{run.id[:8]}"}
            else:
                receipt = None
        else:
            receipt = get_connectors(services).lookup_receipt(tool.key, run.tenant_id, run.id, expected_hash)

    now = utcnow()
    if receipt and receipt.get(tool.receipt_field):
        result_payload = {tool.receipt_field: receipt[tool.receipt_field]}
        run.status = "succeeded"
        run.result = result_payload
        run.updated_at = now
        _upsert_tool_execution(
            db, run.id, tool.key, tool.version, expected_hash, "succeeded", receipt=result_payload,
        )
        audit(db, run, "reconciled_succeeded", actor_id)
        _record_run_metric(run.workflow_id, "succeeded")
    else:
        run.status = "failed"
        run.result = {
            "code": "reconciled_not_found",
            "detail": "Đã đối soát với hệ thống đích: không tìm thấy đơn/ticket được tạo.",
        }
        run.updated_at = now
        _upsert_tool_execution(
            db, run.id, tool.key, tool.version, expected_hash, "failed", receipt=None,
        )
        audit(db, run, "reconciled_not_found", actor_id)
        _record_run_metric(run.workflow_id, "failed")
    return run
