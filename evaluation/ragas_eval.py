"""On-prem RAGAS evaluator for Ragent traces (vLLM OpenAI-compatible Judge + local OpenVINO BGE-M3 embeddings).

Usage (2-step reproducible pipeline):
  1. Collect traces from Ragent deterministic eval:
     docker compose exec -T api python -m evaluation.run \
       --dataset /app/evaluation/golden-bizdocbench-v1.json \
       --split test --modes hybrid_rerank \
       --member-id <MEMBER_ID> \
       --output /tmp/eval-e2e.json \
       --save-traces /tmp/eval-traces.json
     docker compose cp api:/tmp/eval-e2e.json artifacts/eval-e2e.json
     docker compose cp api:/tmp/eval-traces.json artifacts/eval-traces.json

  2. Score traces with RAGAS using local vLLM + local OpenVINO BGE-M3:
     .venv-ragas/bin/python -m evaluation.ragas_eval \
       --traces artifacts/eval-traces.json \
       --merge-report artifacts/eval-e2e.json \
       --output artifacts/eval-ragas.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import warnings
from collections import defaultdict
from pathlib import Path
from statistics import mean
from threading import Lock
from typing import Any

import numpy as np
from langchain_core.embeddings import Embeddings

DEFAULT_MODEL_PATH = Path(__file__).resolve().parent.parent / "artifacts/models/bge-m3-int8-ov"


def _load_dotenv_defaults(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


class LocalOpenVINOBGEEmbeddings(Embeddings):
    """LangChain Embeddings adapter running Ragent's local OpenVINO BGE-M3 artifact (zero cloud calls)."""

    def __init__(self, model_path: str | Path, *, max_length: int = 1024):
        from openvino import Core
        from transformers import AutoTokenizer

        path = Path(model_path)
        if not (path / "openvino_model.xml").is_file():
            raise FileNotFoundError(f"OpenVINO BGE-M3 model not found at {path}")
        self._tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True)
        compiled = Core().compile_model(
            path / "openvino_model.xml",
            "CPU",
            {"PERFORMANCE_HINT": "LATENCY", "INFERENCE_NUM_THREADS": str(os.environ.get("MODEL_CPU_THREADS", "4"))},
        )
        self._inputs = [port.get_any_name() for port in compiled.inputs]
        self._output = compiled.output(0)
        self._request = compiled.create_infer_request()
        self._max_length = max_length
        self._lock = Lock()

    def _encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors: list[list[float]] = []
        with self._lock:
            for offset in range(0, len(texts), 16):
                batch = texts[offset:offset + 16]
                encoded = self._tokenizer(
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=self._max_length,
                    return_tensors="np",
                )
                feed = {name: encoded[name] for name in self._inputs}
                cls_vecs = self._request.infer(feed)[self._output][:, 0, :]
                norms = np.linalg.norm(cls_vecs, axis=1, keepdims=True)
                norms = np.where(norms == 0, 1.0, norms)
                normalized = cls_vecs / norms
                vectors.extend(normalized.tolist())
        return vectors

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts)

    def embed_query(self, text: str) -> list[float]:
        return self._encode([text])[0]


def _finite_mean(values: list[float]) -> float | None:
    clean = [float(v) for v in values if isinstance(v, (int, float)) and not math.isnan(v) and math.isfinite(v)]
    return round(mean(clean), 4) if clean else None


def build_ragas_samples(traces: list[dict[str, Any]], *, include_unanswerable: bool = False) -> tuple[list[dict[str, Any]], list[Any]]:
    from ragas import SingleTurnSample

    kept_meta: list[dict[str, Any]] = []
    samples: list[SingleTurnSample] = []
    for item in traces:
        is_unanswerable = not item.get("relevant_titles")
        if is_unanswerable and not include_unanswerable:
            continue
        reference = item.get("reference") or ""
        aliases = item.get("expected_aliases") or []
        if reference and aliases:
            ref_with_aliases = f"{reference} (equivalent forms: {', '.join(aliases)})"
        else:
            ref_with_aliases = reference
        samples.append(
            SingleTurnSample(
                user_input=item["user_input"],
                retrieved_contexts=list(item.get("retrieved_contexts") or []),
                response=item.get("response") or "",
                reference=ref_with_aliases or None,
            )
        )
        kept_meta.append(item)
    return kept_meta, samples


def run_ragas_evaluation(
    traces: list[dict[str, Any]],
    *,
    llm_base_url: str,
    llm_model: str,
    llm_api_key: str,
    embedding_model_path: str | Path = DEFAULT_MODEL_PATH,
    enable_thinking: bool = False,
    max_workers: int = 2,
    timeout: int = 180,
    relevancy_strictness: int = 1,
    include_unanswerable: bool = False,
    judge_llm: Any = None,
    judge_embeddings: Any = None,
) -> dict[str, Any]:
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="ragas")
    from langchain_openai import ChatOpenAI
    from ragas import EvaluationDataset, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import (
        FactualCorrectness,
        Faithfulness,
        LLMContextRecall,
        ResponseRelevancy,
    )
    from ragas.run_config import RunConfig

    meta_rows, samples = build_ragas_samples(traces, include_unanswerable=include_unanswerable)
    if not samples:
        raise ValueError("No answerable traces available for RAGAS evaluation")

    if judge_llm is None:
        extra_body: dict[str, Any] = {"chat_template_kwargs": {"enable_thinking": enable_thinking}}
        chat_model = ChatOpenAI(
            base_url=llm_base_url,
            api_key=llm_api_key or "vllm-local",
            model=llm_model,
            temperature=0,
            max_tokens=1536,
            timeout=timeout,
            extra_body=extra_body,
        )
        judge_llm = LangchainLLMWrapper(chat_model)

    if judge_embeddings is None:
        judge_embeddings = LangchainEmbeddingsWrapper(LocalOpenVINOBGEEmbeddings(embedding_model_path))

    has_reference = all(bool(s.reference) for s in samples)
    metrics: list[Any] = [
        Faithfulness(),
        ResponseRelevancy(strictness=relevancy_strictness),
    ]
    if has_reference:
        metrics.extend([
            LLMContextRecall(),
            FactualCorrectness(mode="f1"),
        ])

    result = evaluate(
        dataset=EvaluationDataset(samples=samples),
        metrics=metrics,
        llm=judge_llm,
        embeddings=judge_embeddings,
        run_config=RunConfig(max_workers=max_workers, timeout=timeout, max_retries=2),
        raise_exceptions=False,
        show_progress=False,
    )
    df = result.to_pandas()

    # Map RAGAS dataframe column names to standardized ragent metric keys
    col_map: dict[str, str] = {}
    for col in df.columns:
        low = col.lower()
        if low == "faithfulness":
            col_map[col] = "ragas_faithfulness"
        elif low in {"answer_relevancy", "response_relevancy"}:
            col_map[col] = "ragas_response_relevancy"
        elif low in {"context_recall", "llm_context_recall"}:
            col_map[col] = "ragas_context_recall"
        elif low.startswith("factual_correctness"):
            col_map[col] = "ragas_factual_correctness"

    overall_buckets: dict[str, list[float]] = defaultdict(list)
    by_category_buckets: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    per_sample: list[dict[str, Any]] = []

    for idx, meta in enumerate(meta_rows):
        row = df.iloc[idx]
        cat = meta.get("category") or "general"
        scores: dict[str, float | None] = {}
        for raw_col, key in col_map.items():
            val = row[raw_col]
            if isinstance(val, (int, float, np.floating)) and not math.isnan(float(val)):
                fval = round(float(val), 4)
                scores[key] = fval
                overall_buckets[key].append(fval)
                by_category_buckets[cat][key].append(fval)
            else:
                scores[key] = None
        per_sample.append({
            "id": meta["id"],
            "category": cat,
            "language": meta.get("language", ""),
            "status": meta.get("status", ""),
            "user_input": meta["user_input"],
            "response": meta.get("response", ""),
            "reference": meta.get("reference", ""),
            "scores": scores,
        })

    overall_metrics = {
        key: avg for key, vals in overall_buckets.items() if (avg := _finite_mean(vals)) is not None
    }
    denominators = {key: len(vals) for key, vals in overall_buckets.items()}
    by_category = {
        cat: {key: avg for key, vals in buckets.items() if (avg := _finite_mean(vals)) is not None}
        for cat, buckets in sorted(by_category_buckets.items())
    }

    return {
        "judge_model": llm_model,
        "judge_base_url": llm_base_url,
        "embedding_model": str(embedding_model_path),
        "evaluated_samples": len(samples),
        "skipped_unanswerable": len(traces) - len(samples),
        "metrics": overall_metrics,
        "denominators": denominators,
        "by_category": by_category,
        "samples": per_sample,
    }


def merge_into_ragent_report(report: dict[str, Any], ragas_summary: dict[str, Any], mode: str = "hybrid_rerank") -> dict[str, Any]:
    merged = json.loads(json.dumps(report))
    variant = merged.get("variants", {}).get(mode)
    if variant is not None:
        variant.setdefault("metrics", {}).update(ragas_summary["metrics"])
        variant.setdefault("denominators", {}).update(ragas_summary["denominators"])
        for cat, cat_metrics in ragas_summary.get("by_category", {}).items():
            variant.setdefault("by_category", {}).setdefault(cat, {}).update(cat_metrics)
    merged["ragas"] = {
        "judge_model": ragas_summary["judge_model"],
        "evaluated_samples": ragas_summary["evaluated_samples"],
        "skipped_unanswerable": ragas_summary["skipped_unanswerable"],
        "metrics": ragas_summary["metrics"],
    }
    return merged


def main() -> None:
    dotenv = _load_dotenv_defaults(Path(__file__).resolve().parent.parent / ".env")
    parser = argparse.ArgumentParser(description="Score Ragent traces with RAGAS (100% on-prem vLLM + BGE-M3).")
    parser.add_argument("--traces", type=Path, required=True, help="JSON trace file generated by evaluation.run --save-traces")
    parser.add_argument("--mode", default="hybrid_rerank", help="Trace mode to evaluate")
    parser.add_argument("--llm-base-url", default=os.environ.get("EVAL_LLM_BASE_URL") or os.environ.get("LLM_BASE_URL") or dotenv.get("LLM_BASE_URL", "http://100.85.59.63:8081/v1"))
    parser.add_argument("--llm-model", default=os.environ.get("EVAL_LLM_MODEL") or os.environ.get("LLM_MODEL") or dotenv.get("LLM_MODEL", "Qwen3.5-9B"))
    parser.add_argument("--llm-api-key", default=os.environ.get("EVAL_LLM_API_KEY") or os.environ.get("LLM_API_KEY") or dotenv.get("LLM_API_KEY", "vllm-local"))
    parser.add_argument("--embedding-model-path", type=Path, default=DEFAULT_MODEL_PATH)
    parser.add_argument("--max-workers", type=int, default=2)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--relevancy-strictness", type=int, default=1)
    parser.add_argument("--merge-report", type=Path, help="Optional deterministic report JSON to merge RAGAS metrics into")
    parser.add_argument("--merged-output", type=Path, help="Output path for the merged deterministic + RAGAS report")
    parser.add_argument("--output", type=Path, help="Output path for the standalone RAGAS JSON report")
    args = parser.parse_args()

    all_traces = json.loads(args.traces.read_text(encoding="utf-8"))
    traces = [t for t in all_traces if not args.mode or t.get("mode", args.mode) == args.mode]
    summary = run_ragas_evaluation(
        traces,
        llm_base_url=args.llm_base_url,
        llm_model=args.llm_model,
        llm_api_key=args.llm_api_key,
        embedding_model_path=args.embedding_model_path,
        max_workers=args.max_workers,
        timeout=args.timeout,
        relevancy_strictness=args.relevancy_strictness,
    )

    output_text = json.dumps(summary, indent=2, ensure_ascii=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output_text + "\n", encoding="utf-8")
    else:
        print(output_text)

    if args.merge_report:
        base_report = json.loads(args.merge_report.read_text(encoding="utf-8"))
        merged = merge_into_ragent_report(base_report, summary, mode=args.mode)
        target = args.merged_output or args.merge_report
        target.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
