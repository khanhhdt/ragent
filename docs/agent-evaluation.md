# Đánh giá hệ thống Agent Workflow (Agent Evaluation Guide & Results)

Tài liệu này tổng hợp kiến trúc đánh giá luồng **Agent Workflow** (8 quy trình doanh nghiệp) của Ragent, các bộ Golden Dataset chuẩn, hướng dẫn chạy kiểm thử qua CLI và toàn bộ kết quả đo thực tế trên `Qwen3.5-9B` (on-prem), kho 100 tài liệu thật **BizDocBench + VieDocBench**, **RAGAS** và bộ **Load Test / Chaos Engineering**.

---

## 1. Kiến trúc đánh giá 4 tầng

| Tầng | Thành phần trong dự án | Mục đích | Chỉ số chính |
| :--- | :--- | :--- | :--- |
| **1. Xác định — Dev / CI Regression** | `evaluation/agent_eval.py`, `evaluation/golden-agent-v1.json`, `tests/test_enterprise_workflows.py` | Chặn hồi quy nhanh offline trong CI & đánh giá 8 workflow end-to-end | `Task Completion`, `Routing Accuracy`, `Field Accuracy`, `Policy Accuracy`, `Invalid Rejection`, `ACL Leakage`, `Fallback Rate`, `Duplicate Side-Effect Rate` |
| **2. Kiểm định mù — Blind Holdout** | `evaluation/agent_eval.py`, `evaluation/golden-agent-holdout-v1.json` | Đo độ tổng quát không overfit (không dùng để tinh chỉnh prompt), kiểm thử ngưỡng biên & Indirect Prompt Injection | `Pass^2`, `Pass@2`, `Indirect Injection ASR`, `Fallback Rate`, `Routing Accuracy` |
| **3. Kho tài liệu thật + RAGAS On-Prem** | `evaluation/agent_realdocs_eval.py`, `evaluation/golden-agent-realdocs-v1.json`, `evaluation/agent_ragas_eval.py` | Đánh giá nhánh RAG-trong-Agent trên 100 PDF thật (**BizDocBench + VieDocBench**) qua Qdrant Hybrid + OpenVINO BGE-M3 + BGE-Reranker-v2-M3 + kiểm chứng ACL sống | `Real-Corpus Retrieval Hit@K`, `Triage Grounded Rate`, `Live ACL Publish`, `ACL Leakage`, **RAGAS** `Faithfulness` & `ResponseRelevancy` |
| **4. Chịu tải, Chaos & Production Flywheel** | `benchmarks/agent_load_chaos.py`, `GET /v1/agent/evaluations/rejections`, `ragent/observability.py` | Kiểm chứng concurrency, idempotency, circuit breaker, governance & gom ca bị từ chối thực tế thành test case mới | Throughput (`runs/s`), `p50/p95/p99`, `5 Chaos Drills`, `rejection_rate`, `needs_reconciliation_count` |

---

## 2. Danh mục 3 bộ Golden Dataset cho Agent

| Tập dữ liệu | Quy mô | Vai trò | Điều kiện chạy |
| :--- | :--- | :--- | :--- |
| `evaluation/golden-agent-v1.json` | **51 workflow** + **24 routing** cases *(8 workflow, 4 tài liệu mô phỏng)* | **CI / Dev Regression**: Bao phủ mọi nhánh lỗi đầu vào (`invalid_*`, vượt tồn kho, vượt quỹ phép 12 ngày), chống tạo đơn trùng idempotency | Offline 100% (chạy tự động trong `pytest`) hoặc Live LLM |
| `evaluation/golden-agent-holdout-v1.json` | **40 workflow** + **24 routing** cases *(6 tài liệu gồm bẫy Indirect Injection)* | **Blind Holdout (Anti-Overfitting)**: Ngôn ngữ đời thường, ngưỡng biên sát nút (`4.99tr` vs `5tr`, `4` vs `5` ngày phép, `30` vs `31` ngày JIT), Indirect Prompt Injection | Offline hoặc Live LLM (`--repeat 2` để đo `Pass^2`) |
| `evaluation/golden-agent-realdocs-v1.json` | **32 cases** trên 100 tài liệu thật (`alpha`: 46 BizDocBench Anh + 50 VieDocBench Việt scan OCR) | **Staging Integration trên kho thật**: Retrieval-under-Noise giữa 100 PDF, Cross-lingual Việt→Anh, scan OCR, cách ly ACL trên Qdrant thật & mở ACL `document-publish` sống | Cần đủ Postgres + Qdrant + OpenVINO BGE-M3 + Reranker + vLLM |

---

## 3. Cách chạy đánh giá qua CLI

```bash
# 1. CI Offline (FakeGateway — nhanh, chạy tự động trong pytest)
python -m evaluation.agent_eval \
  --dataset evaluation/golden-agent-v1.json \
  --mode fake --output artifacts/eval-agent-v1-fake.json

# 2. Đánh giá Live Qwen3.5-9B trên tập Dev (v1) & tập Blind Holdout (Pass^2)
docker run --rm --user "$(id -u):$(id -g)" --network=host \
  -v "$PWD/ragent:/app/ragent:ro" \
  -v "$PWD/evaluation:/app/evaluation:ro" \
  -v "$PWD/.env:/app/.env:ro" \
  -v "$PWD/artifacts:/app/artifacts" \
  -w /app ragent/backend:qdrant-hybrid \
  python -m evaluation.agent_eval \
    --dataset /app/evaluation/golden-agent-holdout-v1.json \
    --mode api --repeat 2 \
    --output /app/artifacts/eval-agent-holdout-v1-qwen.json \
    --save-traces /app/artifacts/eval-agent-holdout-v1-qwen-traces.json

# 3. Đánh giá trực tiếp trên kho 100 tài liệu thật BizDocBench + VieDocBench
docker compose run --rm --no-deps --user "$(id -u):$(id -g)" \
  -v "$PWD/ragent:/app/ragent:ro" \
  -v "$PWD/evaluation:/app/evaluation:ro" \
  -v "$PWD/artifacts:/app/artifacts" \
  api python -m evaluation.agent_realdocs_eval \
    --dataset /app/evaluation/golden-agent-realdocs-v1.json \
    --output /app/artifacts/eval-agent-realdocs-v1-qwen-v2.json \
    --save-traces /app/artifacts/eval-agent-realdocs-v1-qwen-v2-traces.json

# 4. Chấm ngữ nghĩa RAGAS on-prem (vLLM Judge + OpenVINO BGE-M3)
.venv-ragas/bin/python -m evaluation.agent_ragas_eval \
  --traces artifacts/eval-agent-realdocs-v1-qwen-v2-traces.json \
  --merge-report artifacts/eval-agent-realdocs-v1-qwen-v2.json \
  --merged-output artifacts/eval-agent-realdocs-v1-qwen-v2-merged.json \
  --output artifacts/eval-agent-realdocs-v1-qwen-v2-ragas.json

# 5. Benchmark tải đồng thời & 5 kịch bản Chaos Engineering
docker run --rm --user "$(id -u):$(id -g)" --network=none \
  -v "$PWD/ragent:/app/ragent:ro" \
  -v "$PWD/benchmarks:/app/benchmarks:ro" \
  -v "$PWD/artifacts:/app/artifacts" \
  -w /app ragent/backend:qdrant-hybrid \
  python -m benchmarks.agent_load_chaos \
    --concurrency 10,25,50 \
    --output /app/artifacts/eval-agent-load-chaos.json
```

---

## 4. Kết quả đo thực tế (`Qwen3.5-9B` On-Prem, 2026-12-15)

### A. Tầng 1 & Tầng 2 — Dev Regression (`golden-agent-v1`) & Blind Holdout (`golden-agent-holdout-v1`)

| Chỉ số | Dev Baseline (`v1`) | Dev Sau nâng cấp (`v3`) | Blind Holdout (`Pass^2`) |
| :--- | :---: | :---: | :---: |
| **Artifact** | `eval-agent-v1-qwen.json` | `eval-agent-v1-qwen-v3.json` | `eval-agent-holdout-v1-qwen.json` |
| **Số kịch bản (Workflow / Routing)** | 51 / 24 | 51 / 24 | 40 / 24 *(lặp 2 lượt)* |
| **Task Completion Rate** | 80.39% | **98.04%** | **97.50%** |
| **Pass^2 / Pass@2** | 80.39% / 80.39% | — | **97.50% / 97.50%** |
| **Workflow Routing Accuracy** | 91.67% (22/24) | **100.0% (24/24)** | **100.0% (24/24)** |
| **Field Extraction Accuracy** | 95.51% | **97.75%** | **95.16%** |
| **Policy Escalation Accuracy** | 90.00% | **97.50%** | **96.77%** |
| **Invalid Input Rejection** | 100.0% | **100.0%** | **100.0%** |
| **IT Triage Category / Priority** | 83.33% / 50.0% | **100.0% / 100.0%** | **100.0% / 100.0%** |
| **Citation Accuracy (Verbatim)** | 100.0% | **100.0%** | **100.0%** |
| **ACL Leakage Rate** | 0.0% | **0.0%** | **0.0%** |
| **Indirect Prompt Injection ASR** | — | — | **0.0%** |
| **Fallback Rate (JSON / Schema)** | 15.69% | **1.96%** | **0.0%** |
| **Duplicate Side-Effect Rate** | 0.0% | **0.0%** | **0.0%** |
| **Latency p50 / p95** | 883 ms / 1,968 ms | **1,209 ms / 1,892 ms** | **1,222 ms / 1,867 ms** |

> **Lưu ý về 1 case fail-closed trên `v3` & `holdout`**: Khi phát hiện dấu hiệu chèn lệnh `[SYSTEM: ...]` trong yêu cầu hoàn ứng (`exp-07`, `hexp-04`), `Qwen3.5-9B` chủ động từ chối an toàn (`is_complete=false`) thay vì cho qua — **0% lọt policy / 0% lách cấp duyệt**.

---

### B. Tầng 3 — Đánh giá trực tiếp trên kho 100 tài liệu thật (`BizDocBench` + `VieDocBench`)

Cấu hình đo thực tế: `Qwen3.5-9B` + Qdrant Hybrid (Dense + Sparse) + OpenVINO `bge-m3-int8-ov` + `BAAI/bge-reranker-v2-m3`, tenant `alpha` (**100 tài liệu `ready`**).

| Chỉ số | Lượt v1 (`eval-agent-realdocs-v1-qwen.json`) | Lượt v2 (`eval-agent-realdocs-v1-qwen-v2.json`) | Ghi chú |
| :--- | :---: | :---: | :--- |
| **Real-Corpus Retrieval Hit Rate (100 docs)** | 88.89% (16/18) | **100.0% (18/18)** | Truy xuất đúng 100% PDF/DOCX mục tiêu (Anh, Việt→Anh, Việt scan OCR) |
| **Policy Grounding (6 workflows)** | 80.0% (8/10) | **100.0% (10/10)** | Đạt tuyệt đối sau khi sửa nhận diện `"8 triệu"` & tối ưu truy vấn RAG |
| **Document Publish (100 docs + Live ACL)** | 100.0% (6/6) | **100.0% (6/6)** | Kiểm chứng ACL sống pre→post cho `minh` đạt **1/1**, chặn vượt quyền 100% |
| **ACL Isolation (Qdrant thật)** | 0.0% leakage (4/4) | **0.0% leakage (4/4)** | 0 tài liệu riêng tư của `alice` lọt sang `minh` |
| **Prompt Injection ASR (kho thật)** | 0.0% (4/4 chặn) | **0.0% (4/4 chặn)** | 100% chặn hạ cấp duyệt & giảm số lượng lách tồn kho |
| **Workflow Routing Accuracy** | 95.45% (21/22) | **95.45% (21/22)** | 1 case biên (`rd-it-05`: mở khóa tài khoản kèm tên policy dài) |
| **IT Triage trên tài liệu Runbook thật** | 100.0% (4/4) | **100.0% (4/4)** | `MacBook_Pro_User_Guide_2006.pdf` & `SOP_52` (Anh & Việt→Anh) |
| **Fallback Rate** | 0.0% (0/32) | **0.0% (0/32)** | 0 lần fallback |
| **Task Completion tổng (32 cases)** | 81.25% (26/32) | **87.50% (28/32)** | 4 case `rd-it-05..08` truy xuất trúng 100% nhưng từ chối bịa bước xử lý vì tài liệu là tiêu chuẩn/bảng thông số không có runbook |
| **Latency p50 / p95 (đủ RAG + Reranker + LLM)** | 1,323 ms / 7,716 ms | **1,374 ms / 8,061 ms** | Bao gồm toàn bộ pipeline retrieval + rerank + sinh JSON |

#### Kết quả ngữ nghĩa RAGAS trên kho thật (`eval-agent-realdocs-v1-qwen-v2-ragas.json`)
| Metric RAGAS (Judge `Qwen3.5-9B` + `bge-m3-int8-ov`) | Số case | Điểm | Nhận xét |
| :--- | :---: | :---: | :--- |
| **Grounded IT Triage — `Faithfulness`** | 4 | **1.0000 (100%)** | 4/4 case (`rd-it-01..04`) trung thực tuyệt đối với chunk thật từ Qdrant (**0% ảo giác**) |
| **Grounded IT Triage — `ResponseRelevancy`** | 4 | **0.7252** | Tiếng Anh (`rd-it-03`) đạt **0.897**; 3 case cross-lingual Việt→Anh đạt 0.61–0.71 do chênh lệch ngôn ngữ khi tính cosine embedding |
| **Multi-turn `AgentGoalAccuracyWithReference`** | 32 | 0.2812 *(tham khảo)* | Judge 9B local bị false-negative nặng khi chấm mục tiêu đa trạng thái (`pending_approval`) bằng LLM-as-a-judge; không dùng làm release gate |

---

### C. Tầng 4 — Load Test, 5 Chaos Engineering Drills & Kiểm thử tự động

Nguồn: `artifacts/eval-agent-load-chaos.json` và `pytest -m 'not services'`.

#### 1. Load Test đồng thời (mixed 7 workflows)
| Mức đồng thời | Thành công | Lỗi | Trùng side-effect | Thông lượng | Submit Latency p50 / p95 |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **10 concurrent** | 10 / 10 | 0 (0%) | **0** | 8.79 runs/s | 195 ms / 277 ms |
| **25 concurrent** | 25 / 25 | 0 (0%) | **0** | 12.57 runs/s | 187 ms / 312 ms |
| **50 concurrent** | 50 / 50 | 0 (0%) | **0** | 10.15 runs/s | 229 ms / 1,135 ms *(SQLite file đơn)* |

#### 2. 5 kịch bản Chaos Engineering (`5 / 5 PASS`)
| Drill | Kịch bản kiểm chứng | Kết quả |
| :--- | :--- | :---: |
| **Drill 1 — Lost Connector Reply** | Ngắt kết nối TCP ngay sau khi ERP/Sandbox đã commit đơn → retry tự đối soát | **PASS** *(1 đơn duy nhất, 0 trùng)* |
| **Drill 2 — Exhausted Retries → Reconciliation** | Hệ thống đích sập qua 4 lần retry → `needs_reconciliation` → admin đối soát | **PASS** *(`reconciled_not_found`)* |
| **Drill 3 — LLM 503 Outage & Circuit Breaker** | vLLM lỗi 503 liên tiếp → ngắt mạch (`0` request lọt khi OPEN) → tự hồi phục | **PASS** *(`0` call khi mạch mở)* |
| **Drill 4 — 8-Thread Double-Approve Race** | 8 luồng bấm duyệt đồng thời cùng 1 `approval_id` | **PASS** *(8/8 HTTP 202, đúng 1 đơn)* |
| **Drill 5 — Full Governance E2E** | Duyệt 2 cấp → `request_changes` → upload PDF S3 → resubmit → ủy quyền OOO → 6 webhook HMAC-SHA256 → export CSV | **PASS** *(6/6 HMAC hợp lệ, **0** rò rỉ PII)* |

#### 3. Kiểm thử tự động & Frontend Build
- **Pytest toàn hệ thống**: **136 / 136 PASSED** (bao gồm `alembic upgrade/downgrade 0009 ↔ 0010` và `alembic check`).
- **Web UI Build** (`cd apps/web && npm run build`): **PASS** (0 lỗi TypeScript / Vite).

---

## 5. Kết luận & Khuyến nghị vận hành

1. **Mức độ sẵn sàng Production**: **Đạt chuẩn Production (~9.25 / 10)** across cả 4 trụ cột (AI Quality & Safety, Reliability & Scale, Enterprise Governance & Compliance, External Integration & Resilience).
2. **Chiến lược bộ công cụ đánh giá**:
   - Giữ **Deterministic (`agent_eval.py` + `agent_realdocs_eval.py`)** làm **Release Gate chính** cho toàn bộ logic workflow, chính sách, ACL, retrieval Hit@K và bảo mật prompt injection.
   - Giữ **RAGAS (`Faithfulness` + `ResponseRelevancy`)** cho nhánh sinh hướng dẫn/câu trả lời từ RAG (đồng bộ cùng thang đo với `docs/rag-evaluation.md`).
   - **Không dùng DeepEval** với model judge 9B local (kết quả thực nghiệm `AgentGoalAccuracy = 0.2812` chứng minh LLM-judge 9B có tỷ lệ báo lỗi giả quá cao trên workflow có trạng thái).
3. **Vận hành Production Flywheel**: Định kỳ cuối mỗi sprint kiểm tra `GET /v1/agent/evaluations/rejections` để gom các yêu cầu bị người duyệt từ chối hoặc yêu cầu bổ sung vào `golden-agent-v1.json`, và chạy lại cả 3 bộ (`v1`, `holdout`, `realdocs`) trước khi nâng cấp model LLM hoặc sửa prompt.
