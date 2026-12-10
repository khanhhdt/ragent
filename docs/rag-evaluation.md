# Đánh giá hệ thống RAG (RAG Evaluation Guide & Results)

Tài liệu này tóm tắt kiến trúc đánh giá luồng RAG Query của Ragent, cách chạy kiểm thử (xác định/truy xuất + RAGAS/ngữ nghĩa + phản hồi người dùng) và kết quả đo thực tế trên tập 46 tài liệu BizDocBench đã hoàn tất ingestion.

---

## 1. Kiến trúc đánh giá 3 tầng

| Tầng | Thành phần trong dự án | Mục đích | Chỉ số chính |
| :--- | :--- | :--- | :--- |
| **1. Xác định & Truy xuất (Deterministic)** | `evaluation/run.py`, `evaluation/golden-bizdocbench-v1.json`, UI tab **Đánh giá** | Chặn hồi quy nhanh, ổn định, so sánh chiến lược truy xuất & kiểm tra guardrails | `Recall@10`, `MRR@10`, `nDCG@10`, `Evidence@10`, `Follow-up@10`, `Filter Precision`, `Answer Coverage`, `Reference Match`, `Citation Accuracy`, `Abstention Accuracy`, **Chitchat Router** (Precision/Recall/FPR/Intent) |
| **2. Ngữ nghĩa (RAGAS On-Prem)** | `evaluation/ragas_eval.py`, môi trường `.venv-ragas` | Đánh giá độ trung thực và mức độ bám sát câu hỏi theo ngữ nghĩa (khắc phục hạn chế khớp chuỗi cứng) | `Faithfulness`, `ResponseRelevancy`, `LLMContextRecall` (chạy 100% on-prem với vLLM + `bge-m3-int8-ov`) |
| **3. Vòng lặp Production (Flywheel)** | `ragent/observability.py`, nút 👍/👎 trên tab **Hỏi đáp**, `GET /v1/evaluations/feedback` | Theo dõi vận hành thực tế và chuyển ca lỗi thành test case mới | Latency/TTFT, `ragent_chat_outcomes_total`, `ragent_chat_feedback_total`, tỷ lệ hài lòng, phân loại lỗi 👎 & xuất JSON mẫu Golden Dataset |

---

## 2. Bộ Golden Dataset (`evaluation/golden-bizdocbench-v1.json`)

- **Nguồn dữ liệu:** 46 tài liệu BizDocBench đã pass ingestion (lưu manifest tại `artifacts/bizdocbench-docling/bizdocbench-only/KET-QUA-TUNG-TEP.csv`), bao phủ 6 lĩnh vực (`academic`, `business`, `finance`, `legal`, `policy`, `technical`) và 3 định dạng (`PDF`, `DOCX`, `HTML`).
- **Script tái tạo:** `python3 evaluation/build_bizdocbench_golden.py`.
- **Cơ cấu:** **84 câu hỏi RAG** (`41 tune` dùng để tinh chỉnh + `43 test` làm holdout kiểm định) và **24 câu kiểm thử Semantic Chitchat Router** (12 xã giao Việt–Anh + 12 câu hỏi tài liệu dễ nhầm).
- **7 nhóm kịch bản RAG:**
  - `single_hop` (30), `multi_evidence` (12), `cross_lingual` Việt→Anh (12), `table` bảng tài chính (10), `unanswerable` ngoài phạm vi (8), `followup` nhiều lượt có `history` (6), `filtered` lọc `media_types` (6).

---

## 3. Cách chạy đánh giá

### A. Trên giao diện Web (tab Đánh giá)
1. Đăng nhập tài khoản `operator` → mở tab **Đánh giá** (`EvalPage`).
2. Chọn bộ dữ liệu `golden-bizdocbench-v1` → bấm **Chạy đánh giá** (`POST /v1/evaluations`, chạy trên split `test`).
3. Theo dõi log **Phản hồi người dùng (👍 / 👎)** ngay phía dưới và dùng nút **Xuất JSON (Golden)** để gom các ca 👎 bổ sung vào Golden Dataset.

### B. Qua CLI (đánh giá Retrieval, End-to-End và RAGAS)

```bash
# 1. Đánh giá Retrieval (4 chế độ: bm25, vector, hybrid, hybrid_rerank) + Chitchat Router
docker compose exec -T api python -m evaluation.run \
  --dataset /app/evaluation/golden-bizdocbench-v1.json \
  --split test --retrieval-only \
  --member-id <MEMBER_ID> \
  --output /tmp/eval-retrieval.json

# 2. Đánh giá End-to-End (Retrieval + Generation + Citations + Abstention) & xuất traces
docker compose exec -T api python -m evaluation.run \
  --dataset /app/evaluation/golden-bizdocbench-v1.json \
  --split test --modes hybrid_rerank \
  --member-id <MEMBER_ID> \
  --output /tmp/eval-e2e.json \
  --save-traces /tmp/eval-traces.json
docker compose cp api:/tmp/eval-e2e.json artifacts/eval-bizdocbench-v1-e2e-test-v2.json
docker compose cp api:/tmp/eval-traces.json artifacts/eval-bizdocbench-v1-traces-v2.json

# 3. Chấm RAGAS 100% on-prem (vLLM Judge + OpenVINO bge-m3-int8-ov) và gộp vào báo cáo
.venv-ragas/bin/python -m evaluation.ragas_eval \
  --traces artifacts/eval-bizdocbench-v1-traces-v2.json \
  --merge-report artifacts/eval-bizdocbench-v1-e2e-test-v2.json \
  --merged-output artifacts/eval-bizdocbench-v1-e2e-test-v2-merged.json \
  --output artifacts/eval-bizdocbench-v1-ragas-v2.json \
  --max-workers 2 --relevancy-strictness 1
```

*(Có thể tách Judge LLM riêng qua biến môi trường `EVAL_LLM_BASE_URL`, `EVAL_LLM_MODEL`, `EVAL_LLM_API_KEY` để tránh dùng chung GPU với vLLM production.)*

---

## 4. Kết quả đánh giá thực tế (tập `test`: 43 câu RAG + 24 câu Router)

**Cấu hình đo:** Qdrant Hybrid (`ragent_bizdocbench_docling_hybrid_ready46_v1`), OpenVINO `bge-m3-int8-ov` + `bge-reranker-v2-m3-int8-ov`, vLLM `Qwen3.5-9B` (`enable_thinking=false`, `temperature=0`, `max_tokens=2048`, tối đa 4 citations).

### 4.1. Semantic Chitchat Router (24 câu, ngưỡng `0.78`)

| Precision | Recall | Tỷ lệ bắt nhầm (FPR) | Đúng ý định (Intent) | Số lỗi |
| :---: | :---: | :---: | :---: | :---: |
| **100%** (12/12) | **100%** (12/12) | **0.0%** (0/12) | **100%** (12/12) | **0** |

### 4.2. So sánh 4 chiến lược truy xuất (Retrieval)

| Phương pháp | Recall@10 | MRR@10 | nDCG@10 | Evidence@10 | Follow-up@10 | Filter Precision |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| `bm25` | 84.62% | 78.85% | 80.32% | 52.56% | 66.67% | 100% |
| `vector` | 100% | 94.44% | 95.88% | 73.08% | 100% | 100% |
| `hybrid` | 100% | 93.38% | 95.03% | 78.21% | 100% | 100% |
| **`hybrid_rerank`** | **100%** | **97.44%** | **98.11%** | **78.21%** | **100%** | **100%** |

### 4.3. Điểm RAGAS theo nhóm kịch bản (39 câu có đáp án, 0 NaN)

*(4 câu `unanswerable` được loại khỏi RAGAS vì đã đo bằng `abstention_accuracy = 100%`.)*

| Nhóm câu hỏi | Answer Coverage | Reference Match | RAGAS Faithfulness | RAGAS Relevancy | RAGAS Context Recall |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **Tổng thể (39 câu)** | **94.87%** | **87.18%** | **91.07%** *(96.0% trên 37 câu có trả lời)* | **86.63%** *(91.3% trên 37 câu có trả lời)* | **82.05%** |
| `single_hop` (16) | 100% | 93.8% | **100.0%** | **93.6%** | **87.5%** |
| `cross_lingual` Việt→Anh (6) | 100% | 100% | **91.7%** | **93.0%** | **88.9%** |
| `filtered` (3) | 100% | 100% | **100.0%** | 69.1% | **100.0%** |
| `followup` (3) | 100% | 100% | **86.7%** | **80.9%** | 66.7% |
| `multi_evidence` (6) | 83.3% | 50.0% | **83.3%** *(100% trên 5 câu trả lời)* | 79.1% | 69.5% |
| `table` (5) | 80.0% | 80.0% | 68.3% | 79.6% | **70.0%** |

> **Ghi chú:**
> - Trong 6 ca bị bộ khớp chuỗi cứng đánh `generation_miss`, RAGAS xác nhận **4 ca đã trả lời đúng & trung thực** (`Faithfulness` 94%–100%, chỉ khác định dạng số làm tròn như `£1,380m` vs `£1,380.3m` hoặc khác câu trích dẫn). Chỉ còn **2/39 ca** rơi về `insufficient_evidence` an toàn (không bịa đặt).
> - Không dùng `FactualCorrectness (F1)` khi `reference` là cụm số liệu ngắn, vì câu trả lời hoàn chỉnh kèm giải thích sẽ bị phạt precision; chỉ dùng khi `reference` được viết thành câu trả lời đầy đủ.

---

## 5. Điểm lưu ý khi mở rộng Production

1. **Tăng độ chính xác khi kho tài liệu lớn (nhiều công ty / nhiều năm trùng chỉ số):** gắn thêm `[Tiêu đề tài liệu]` vào đầu chunk khi đưa vào reranker (tránh nhầm bảng *Gross Margin* giữa các báo cáo tài chính khác nhau).
2. **Tối ưu độ trễ Reranker:** `bge-reranker-v2-m3` trên CPU tốn ~4–6 giây/câu ở `rerank_top_n = 20`; khi lưu lượng đồng thời tăng, nên giảm `rerank_top_n` (10–12) hoặc chuyển reranker sang GPU.
3. **Mở rộng Golden Dataset liên tục:** định kỳ xuất các ca bị 👎 từ tab **Đánh giá** để nâng dần quy mô bộ kiểm thử lên 150–200+ câu và thỉnh thoảng chấm chéo RAGAS bằng model judge lớn hơn hoặc rà soát thủ công.
