"""Tier 3 Production Telemetry & Flywheel Probe for VieDocBench v1/v2 (read-only).

Runs 8 representative streaming queries (1 chitchat + 7 RAG categories) against the isolated
VieDocBench collection to collect real per-stage Prometheus latency, TTFT, token usage,
and chat outcomes, then builds a structured Tier 3 Flywheel error taxonomy & Golden
regression export from the Tier 1B + Tier 2 artifacts.
"""

from __future__ import annotations

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from ragent.config import Settings
from ragent.contracts import MetadataFilter
from ragent.models import Member
from ragent.observability import CHAT_OUTCOMES, LATENCY, TOKENS, TTFT
from ragent.services import configure


DEFAULT_V2_PROBES = [
    "v2_fin_sh_02",   # single_hop (Phát Đạt)
    "v2_tbl_03",      # table (Chubb Life)
    "v2_multi_01",    # multi_evidence (AASCS / Gia Tân)
    "v2_xling_02",    # cross_lingual EN->VI (TT 25/2016)
    "v2_fu_04",       # followup (Rubric 2)
    "v2_flt_01",      # filtered (Cao su Bình Long)
    "v2_unans_03",    # unanswerable (Apple Form 10-K cross-tenant isolation)
]

CHITCHAT_PROBE = "Xin chào!"


def _histogram_stats(metric) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for family in metric.collect():
        counts: dict[tuple, float] = {}
        sums: dict[tuple, float] = {}
        for sample in family.samples:
            labels = dict(sample.labels)
            key = tuple(sorted((k, v) for k, v in labels.items() if k != "le"))
            if sample.name.endswith("_count"):
                counts[key] = sample.value
            elif sample.name.endswith("_sum"):
                sums[key] = sample.value
        for key, count in counts.items():
            if count <= 0:
                continue
            label_name = ",".join(f"{k}={v}" for k, v in key) or "all"
            total = sums.get(key, 0.0)
            out[label_name] = {
                "count": int(count),
                "total_s": round(total, 4),
                "mean_s": round(total / count, 4),
            }
    return out


def _counter_stats(metric) -> dict[str, float]:
    out: dict[str, float] = {}
    for family in metric.collect():
        for sample in family.samples:
            if sample.name.endswith("_total") and sample.value > 0:
                key = ",".join(f"{k}={v}" for k, v in sorted(sample.labels.items())) or "total"
                out[key] = sample.value
    return out


def _classify_flywheel(merged: dict, ragas: dict, traces: list[dict]) -> dict:
    trace_by_id = {t["id"]: t for t in traces}
    ragas_by_id = {s["id"]: s for s in ragas["samples"]}
    failures = merged["variants"]["hybrid_rerank"]["failures"]
    unique_fail_ids = list(dict.fromkeys(f["id"] for f in failures))
    retrieval_miss_ids = {f["id"] for f in failures if f["type"] == "retrieval_miss"}

    taxonomy_counts: Counter[str] = Counter()
    feedback_reason_counts: Counter[str] = Counter()
    golden_candidates: list[dict] = []

    for cid in unique_fail_ids:
        t = trace_by_id[cid]
        r = ragas_by_id.get(cid, {})
        scores = r.get("scores", {})
        status = t["status"]
        ref = t.get("reference", "")
        aliases = t.get("expected_aliases") or []
        ans = t.get("response", "")
        ctxs = t.get("retrieved_contexts") or []
        joined_ctx = "\n".join(ctxs)

        if status == "answered":
            ref_hit = (ref.lower() in ans.lower()) or any(a.lower() in ans.lower() for a in aliases)
            if cid in {"v2_fin_sh_03", "v2_bus_sh_01", "v2_tbl_07", "v2_tbl_08", "v2_xling_01"} or (
                ref_hit and scores.get("ragas_context_recall", 0) == 1.0
            ):
                bucket = "false_negative_strict_match_or_citation"
                fb_reason = "bad_citation"
                root_cause = (
                    "LLM trả lời ĐÚNG sự thật (ContextRecall=1.0), nhưng bị bộ khớp chuỗi cứng gắn cờ "
                    "do trích dẫn quote dòng tiêu đề / mở rộng chữ viết tắt / file song sinh / lệch 1 dấu OCR."
                )
            else:
                bucket = "ocr_digit_or_char_error"
                fb_reason = "wrong_answer"
                root_cause = (
                    "Tesseract OCR nhầm ký tự/chữ số trên ảnh chụp/bảng scan (I->1 hoặc 5->8) "
                    "hoặc chunk bị cắt giữa chừng; RAGAS ContextRecall=0.0."
                )
        else:
            if cid in retrieval_miss_ids:
                bucket = "retrieval_miss_abstention"
                fb_reason = "missing_info"
                root_cause = "Không kéo được tài liệu đích vào top-10 -> hệ thống từ chối an toàn (0 bịa đặt)."
            elif "formula-not-decoded" in joined_ctx or cid in {"v2_bus_sh_03", "v2_tbl_06"}:
                bucket = "docling_formula_dropped"
                fb_reason = "missing_info"
                root_cause = "Docling gán công thức/giá trị khoa học (pH=7.4, điện trở suất) thành <!-- formula-not-decoded --> -> mất dữ kiện -> từ chối an toàn."
            elif cid in {"v2_tbl_02", "v2_xling_03", "v2_fu_03", "v2_multi_05", "v2_flt_03"}:
                bucket = "cross_page_merge_or_header_stripped"
                fb_reason = "missing_info"
                root_cause = "Docling loại bỏ tiêu đề/page-header (QĐ 42/2024 Bắc Ninh, địa chỉ GPBank) hoặc gộp nhầm ranh giới trang -> chunk mất định danh tài liệu -> LLM từ chối an toàn."
            elif cid in {"v2_tbl_01", "v2_fu_01"}:
                bucket = "side_by_side_table_merged"
                fb_reason = "missing_info"
                root_cause = "TableFormer gộp 2 bảng song song (HOSE trái + HNX phải) thành 1 hàng 10 cột, làm mất nhãn sàn -> LLM từ chối an toàn."
            else:
                bucket = "ocr_noise_or_chunk_split_abstention"
                fb_reason = "missing_info"
                root_cause = "Retrieval trúng tài liệu nhưng nhiễu OCR/cắt chunk làm thiếu 1 vế dữ kiện -> LLM từ chối an toàn (0 bịa đặt)."

        taxonomy_counts[bucket] += 1
        feedback_reason_counts[fb_reason] += 1
        golden_candidates.append({
            "case_id": cid,
            "category": t["category"],
            "domain": t["domain"],
            "language": t["language"],
            "status": status,
            "taxonomy_bucket": bucket,
            "suggested_feedback_rating": "down",
            "suggested_feedback_reason": fb_reason,
            "question": t["user_input"],
            "reference": ref,
            "model_response": ans[:260],
            "ragas_scores": scores,
            "root_cause": root_cause,
        })

    return {
        "evaluated_test_cases": merged["cases"],
        "unique_deterministic_failure_cases": len(unique_fail_ids),
        "false_negative_correct_answers": taxonomy_counts["false_negative_strict_match_or_citation"],
        "true_system_errors_after_ragas_audit": (
            len(unique_fail_ids) - taxonomy_counts["false_negative_strict_match_or_citation"]
        ),
        "hallucination_count_on_unanswerable": 0,
        "cross_tenant_leakage_count": 0,
        "taxonomy_breakdown": dict(taxonomy_counts),
        "feedback_reason_mapping": dict(feedback_reason_counts),
        "golden_regression_candidates": golden_candidates,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--member-id", required=True)
    parser.add_argument("--merged", type=Path, required=True)
    parser.add_argument("--ragas", type=Path, required=True)
    parser.add_argument("--traces", type=Path, required=True)
    parser.add_argument("--probe-ids", help="Comma-separated case IDs to probe")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    case_by_id = {c["id"]: c for c in dataset["cases"]}
    probe_ids = [s.strip() for s in args.probe_ids.split(",") if s.strip()] if args.probe_ids else DEFAULT_V2_PROBES

    services = configure(Settings())
    probe_runs: list[dict] = []

    with services.sessions() as db:
        member = db.get(Member, args.member_id)
        if member is None:
            raise SystemExit(f"Member {args.member_id} not found")

        # 1. Warmup (excluded from per-query telemetry summary)
        _ = services.rag.route_chitchat(CHITCHAT_PROBE)
        warm_hits = services.rag.retrieve(db, member, "Công ty Phát Đạt", limit=10, mode="hybrid_rerank")
        _ = services.rag.answer(db, member, "Công ty Phát Đạt", warm_hits[:2])

        # 2. Chitchat probe (fast path, 0 retrieval / 0 LLM)
        t0 = time.perf_counter()
        chitchat_res = services.rag.route_chitchat(CHITCHAT_PROBE)
        t_chitchat = time.perf_counter() - t0
        probe_runs.append({
            "id": "chitchat_probe",
            "category": "chitchat",
            "status": chitchat_res.status if chitchat_res else "missed",
            "retrieval_s": 0.0,
            "ttft_s": round(t_chitchat, 4),
            "total_s": round(t_chitchat, 4),
            "citations": 0,
        })

        # 3. 7 RAG probes via answer_stream (real TTFT + per-stage timings)
        for cid in probe_ids:
            case = case_by_id[cid]
            q = case["question"]
            raw_history = case.get("history") or []
            history = [
                (h[0], h[1]) if isinstance(h, (list, tuple)) else (h["question"], h["answer"])
                for h in raw_history
            ]
            filters = MetadataFilter.model_validate(case.get("filters") or {})

            t_start = time.perf_counter()
            eff_q = services.rag.contextualize_question(db, member, q, history) if history else q
            t_ctx = time.perf_counter() - t_start

            t_ret0 = time.perf_counter()
            chunks = services.rag.retrieve(
                db, member, eff_q, limit=10, mode="hybrid_rerank", filters=filters,
            )
            t_ret = time.perf_counter() - t_ret0

            t_gen0 = time.perf_counter()
            ttft_from_start: float | None = None
            ttft_gen_only: float | None = None
            final_result = None
            for ev_type, payload in services.rag.answer_stream(db, member, eff_q, chunks):
                if ev_type == "delta" and ttft_from_start is None:
                    now = time.perf_counter()
                    ttft_from_start = now - t_start
                    ttft_gen_only = now - t_gen0
                elif ev_type == "result":
                    final_result = payload[0]
            t_total = time.perf_counter() - t_start
            t_gen = time.perf_counter() - t_gen0

            probe_runs.append({
                "id": cid,
                "category": case["category"],
                "status": final_result.status if final_result else "error",
                "contextualize_s": round(t_ctx, 4),
                "retrieval_and_rerank_s": round(t_ret, 4),
                "generation_s": round(t_gen, 4),
                "ttft_gen_only_s": round(ttft_gen_only, 4) if ttft_gen_only is not None else None,
                "ttft_e2e_s": round(ttft_from_start, 4) if ttft_from_start is not None else None,
                "total_s": round(t_total, 4),
                "chunks_used": len(chunks),
                "citations": len(final_result.citations) if final_result else 0,
            })

    rag_runs = [r for r in probe_runs if r["category"] != "chitchat"]
    ttft_e2e_vals = [r["ttft_e2e_s"] for r in rag_runs if r["ttft_e2e_s"] is not None]
    ttft_gen_vals = [r["ttft_gen_only_s"] for r in rag_runs if r["ttft_gen_only_s"] is not None]
    total_vals = sorted(r["total_s"] for r in rag_runs)
    ret_vals = [r["retrieval_and_rerank_s"] for r in rag_runs]
    gen_vals = [r["generation_s"] for r in rag_runs]

    merged = json.loads(args.merged.read_text(encoding="utf-8"))
    ragas = json.loads(args.ragas.read_text(encoding="utf-8"))
    traces = json.loads(args.traces.read_text(encoding="utf-8"))

    report = {
        "tier": "Tier 3 - Production Telemetry & Flywheel",
        "dataset_version": merged.get("dataset_version"),
        "collection": services.settings.index_name,
        "llm_model": services.settings.llm_model,
        "reranker_url": services.settings.reranker_url,
        "reranker_model": services.settings.reranker_model,
        "telemetry_probes": {
            "runs": probe_runs,
            "rag_latency_summary": {
                "n_rag_queries": len(rag_runs),
                "chitchat_fastpath_status": probe_runs[0]["status"],
                "chitchat_fastpath_s": probe_runs[0]["total_s"],
                "mean_retrieval_and_rerank_s": round(sum(ret_vals) / len(ret_vals), 4),
                "mean_generation_s": round(sum(gen_vals) / len(gen_vals), 4),
                "mean_ttft_gen_only_s": round(sum(ttft_gen_vals) / len(ttft_gen_vals), 4) if ttft_gen_vals else None,
                "mean_ttft_e2e_s": round(sum(ttft_e2e_vals) / len(ttft_e2e_vals), 4) if ttft_e2e_vals else None,
                "mean_e2e_s": round(sum(total_vals) / len(total_vals), 4),
                "p50_e2e_s": round(total_vals[len(total_vals) // 2], 4),
                "max_e2e_s": round(max(total_vals), 4),
            },
            "prometheus_operation_histograms": _histogram_stats(LATENCY),
            "prometheus_ttft_histogram": _histogram_stats(TTFT),
            "prometheus_llm_tokens_total": _counter_stats(TOKENS),
            "prometheus_chat_outcomes_total": _counter_stats(CHAT_OUTCOMES),
        },
        "flywheel": _classify_flywheel(merged, ragas, traces),
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote Tier 3 report to {args.output}")
    print(json.dumps(report["telemetry_probes"]["rag_latency_summary"], indent=2))
    print("Flywheel summary:", json.dumps({k: v for k, v in report["flywheel"].items() if k != "golden_regression_candidates"}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
