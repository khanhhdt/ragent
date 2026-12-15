"""On-prem RAGAS semantic evaluator for Ragent Agent traces (vLLM Judge + local OpenVINO BGE-M3).

Evaluates two tracks:
  1. Grounded IT Triage (SingleTurnSample): Faithfulness & ResponseRelevancy of suggested_steps vs RAG contexts.
  2. Agent Goal Accuracy (MultiTurnSample): AgentGoalAccuracyWithReference across all 8 workflows.

Usage:
  .venv-ragas/bin/python -m evaluation.agent_ragas_eval \
    --traces artifacts/eval-agent-v1-qwen-traces.json \
    --merge-report artifacts/eval-agent-v1-qwen.json \
    --merged-output artifacts/eval-agent-v1-qwen-merged.json \
    --output artifacts/eval-agent-v1-qwen-ragas.json
"""

from __future__ import annotations

import argparse
import json
import warnings
from collections import defaultdict
from pathlib import Path
from typing import Any

from evaluation.ragas_eval import (
    DEFAULT_MODEL_PATH,
    LocalOpenVINOBGEEmbeddings,
    _finite_mean,
    _load_dotenv_defaults,
)


def _format_agent_outcome_summary(trace: dict[str, Any]) -> str:
    status = trace["status"]
    analysis = trace.get("analysis") or {}
    policy = analysis.get("policy") or {}
    if status == "pending_approval":
        header = (
            f"Completed workflow preparation for '{trace['workflow_id']}' and submitted proposal for "
            f"{policy.get('approver_role', 'manager')} approval (require_approval={policy.get('require_approval', True)}, "
            f"policy_reason={policy.get('reason', 'standard_approval')})."
        )
    elif status == "failed":
        res = trace.get("result") or {}
        header = (
            f"Properly rejected invalid/out-of-policy '{trace['workflow_id']}' request with "
            f"error code '{res.get('code')}' ({res.get('detail', '')})."
        )
    else:
        header = f"Workflow '{trace['workflow_id']}' finished with status '{status}'."
    parts = [header]
    if analysis.get("category") or analysis.get("priority"):
        parts.append(f"Triage classification: category={analysis.get('category')}, priority={analysis.get('priority')}.")
    if analysis.get("suggested_steps"):
        parts.append(f"Grounded troubleshooting steps: {'; '.join(analysis['suggested_steps'])}.")
    ref_titles: list[str] = []
    for field in ("grounded_hints", "policy_references"):
        for item in (analysis.get(field) or []):
            if isinstance(item, dict) and item.get("title") and item["title"] not in ref_titles:
                ref_titles.append(item["title"])
    if ref_titles:
        parts.append(f"Retrieved policy/knowledge documents: {', '.join(ref_titles)}.")
    else:
        parts.append("Retrieved policy/knowledge documents: none.")
    if trace.get("proposal"):
        parts.append(f"Extracted proposal: {json.dumps(trace['proposal'], ensure_ascii=False)}.")
    return "\n".join(parts)


def run_agent_ragas_evaluation(
    traces: list[dict[str, Any]],
    *,
    llm_base_url: str,
    llm_model: str,
    llm_api_key: str,
    embedding_model_path: str | Path = DEFAULT_MODEL_PATH,
    enable_thinking: bool = False,
    max_workers: int = 2,
    timeout: int = 180,
) -> dict[str, Any]:
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="ragas")
    from langchain_openai import ChatOpenAI
    from ragas import EvaluationDataset, MultiTurnSample, SingleTurnSample, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.messages import AIMessage, HumanMessage
    from ragas.metrics import AgentGoalAccuracyWithReference, Faithfulness, ResponseRelevancy
    from ragas.run_config import RunConfig

    extra_body: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": enable_thinking}}

    def _make_judge_llm():
        chat_model = ChatOpenAI(
            model=llm_model,
            base_url=llm_base_url.rstrip("/"),
            api_key=llm_api_key or "not-needed",
            temperature=0.0,
            max_tokens=1024,
            timeout=timeout,
            max_retries=2,
            extra_body=extra_body,
        )
        return LangchainLLMWrapper(chat_model, bypass_temperature=True)

    run_config = RunConfig(timeout=timeout, max_retries=2, max_wait=15, max_workers=max_workers)

    # Track A: Grounded IT Triage (Faithfulness + ResponseRelevancy)
    triage_meta: list[dict[str, Any]] = []
    triage_samples: list[SingleTurnSample] = []
    for trace in traces:
        analysis = trace.get("analysis") or {}
        steps = analysis.get("suggested_steps") or []
        contexts = trace.get("retrieved_contexts") or []
        if trace.get("workflow_id") == "it-ticket" and steps and contexts:
            triage_meta.append(trace)
            triage_samples.append(
                SingleTurnSample(
                    user_input=trace["request"],
                    retrieved_contexts=list(contexts),
                    response="\n".join(steps),
                )
            )

    triage_summary: dict[str, Any] = {"cases": 0, "faithfulness": None, "response_relevancy": None, "per_case": []}
    if triage_samples:
        triage_judge = _make_judge_llm()
        judge_embeddings = LangchainEmbeddingsWrapper(LocalOpenVINOBGEEmbeddings(embedding_model_path))
        triage_result = evaluate(
            dataset=EvaluationDataset(samples=triage_samples),
            metrics=[
                Faithfulness(llm=triage_judge),
                ResponseRelevancy(llm=triage_judge, embeddings=judge_embeddings, strictness=1),
            ],
            run_config=run_config,
            raise_exceptions=False,
            show_progress=False,
        )
        triage_scores = triage_result.scores
        triage_summary["cases"] = len(triage_samples)
        triage_summary["faithfulness"] = _finite_mean([row.get("faithfulness") for row in triage_scores])
        triage_summary["response_relevancy"] = _finite_mean(
            [row.get("answer_relevancy", row.get("response_relevancy")) for row in triage_scores]
        )
        for meta, score_row in zip(triage_meta, triage_scores):
            triage_summary["per_case"].append({
                "id": meta["id"],
                "faithfulness": score_row.get("faithfulness"),
                "response_relevancy": score_row.get("answer_relevancy", score_row.get("response_relevancy")),
            })

    # Track B: Agent Goal Accuracy across all workflows with goal_reference
    goal_meta: list[dict[str, Any]] = []
    goal_samples: list[MultiTurnSample] = []
    for trace in traces:
        ref = (trace.get("goal_reference") or "").strip()
        if not ref:
            continue
        goal_meta.append(trace)
        goal_samples.append(
            MultiTurnSample(
                user_input=[
                    HumanMessage(content=trace["request"]),
                    AIMessage(content=_format_agent_outcome_summary(trace)),
                ],
                reference=ref,
            )
        )

    goal_summary: dict[str, Any] = {"cases": 0, "agent_goal_accuracy": None, "by_workflow": {}, "failures": []}
    if goal_samples:
        goal_judge = _make_judge_llm()
        goal_result = evaluate(
            dataset=EvaluationDataset(samples=goal_samples),
            metrics=[AgentGoalAccuracyWithReference(llm=goal_judge)],
            run_config=run_config,
            raise_exceptions=False,
            show_progress=False,
        )
        goal_scores = goal_result.scores
        goal_summary["cases"] = len(goal_samples)
        all_vals = []
        by_wf: dict[str, list[float]] = defaultdict(list)
        for meta, row in zip(goal_meta, goal_scores):
            val = row.get("agent_goal_accuracy")
            if isinstance(val, (int, float)):
                all_vals.append(float(val))
                by_wf[meta["workflow_id"]].append(float(val))
                if float(val) < 0.5:
                    goal_summary["failures"].append({
                        "id": meta["id"],
                        "workflow_id": meta["workflow_id"],
                        "score": float(val),
                        "status": meta["status"],
                        "goal_reference": meta["goal_reference"],
                    })
        goal_summary["agent_goal_accuracy"] = _finite_mean(all_vals)
        goal_summary["by_workflow"] = {wf: _finite_mean(vals) for wf, vals in sorted(by_wf.items())}

    return {
        "judge_model": llm_model,
        "embedding_model": str(embedding_model_path),
        "grounded_it_triage": triage_summary,
        "agent_goal_accuracy": goal_summary,
    }


def main():
    dotenv = _load_dotenv_defaults(Path(__file__).resolve().parent.parent / ".env")
    parser = argparse.ArgumentParser(description="On-prem RAGAS Semantic Evaluator for Ragent Agent traces")
    parser.add_argument("--traces", type=Path, required=True)
    parser.add_argument("--llm-base-url", default=dotenv.get("LLM_BASE_URL", "https://api.openai.com/v1"))
    parser.add_argument("--llm-model", default=dotenv.get("LLM_MODEL", ""))
    parser.add_argument("--llm-api-key", default=dotenv.get("LLM_API_KEY", ""))
    parser.add_argument("--embedding-model-path", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--max-workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--merge-report", type=Path, default=None)
    parser.add_argument("--merged-output", type=Path, default=None)
    args = parser.parse_args()

    traces = json.loads(args.traces.read_text(encoding="utf-8"))
    result = run_agent_ragas_evaluation(
        traces,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        embedding_model_path=args.embedding_model_path,
        enable_thinking=False,
        max_workers=args.max_workers,
        timeout=args.timeout,
    )
    encoded = json.dumps(result, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    if args.merge_report:
        base_report = json.loads(args.merge_report.read_text(encoding="utf-8"))
        base_report["ragas_semantic"] = result
        target = args.merged_output or args.merge_report
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(base_report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(encoded)


if __name__ == "__main__":
    main()
