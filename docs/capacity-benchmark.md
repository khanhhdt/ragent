# Đánh giá hiệu năng & Năng lực chịu tải Toàn hệ thống (System Capacity Benchmark)

Tài liệu này tổng hợp kết quả đo hiệu năng thực tế (live benchmark) và năng lực chịu tải của **toàn bộ 3 luồng nghiệp vụ cốt lõi** trong Ragent:

1. **Luồng RAG Query & Retrieval** (`/v1/search`, `/v1/chat/stream`)
2. **Luồng Document Ingestion** (`POST /v1/documents` + `worker` Docling/OCR/Embedding)
3. **Luồng Agent Workflow & Enterprise Connectors** (`POST /v1/agent/runs`, `POST /v1/approvals/{id}/decision`, `worker-agent` + 5 bridge thật: Gmail, Jira, Odoo HRM/ERP, Keycloak IAM)

---

## 1. Kiến trúc & Cấu hình hạ tầng khi đo

| Thành phần | Cấu hình thực tế |
| :--- | :--- |
| **App Server** | 16 CPU threads, 30 GiB RAM (Docker Compose: `api`, `worker`, `worker-agent`, `web`, `postgres`, `qdrant`, `seaweed`, `keycloak`, `odoo`, 5 connector bridges) |
| **GPU Server** | 1× NVIDIA **RTX 4090 (24 GB VRAM)** qua Tailscale/LAN chạy đồng thời 2 tiến trình vLLM |
| **LLM Generation** | `Qwen3.5-9B` qua vLLM (`:8081`, `max_model_len=65536`, `enable_thinking=false`, `temperature=0`, `max_tokens=2048`, streaming SSE) |
| **Reranker** | `BAAI/bge-reranker-v2-m3` qua vLLM `--runner pooling` (`:8082`, `max_model_len=2048`, `RERANK_TOP_N=20`, raw logit `use_activation=false`) |
| **Embedding (CPU)** | OpenVINO `bge-m3-int8-ov` (`OPENVINO_INFER_STREAMS=4` trên `dev`, mặc định `2` trên `prod`) |
| **Document Parsing / OCR** | Docling (`Heron` layout + `TableFormer Fast` + Tesseract OCR `vie+eng`, `CHUNK_MAX_TOKENS=256`, `PDF_PAGE_BATCH_SIZE=30`) |
| **Workers & API** | `api` (Uvicorn `--workers 2` trên `prod`, sync threadpool 40 luồng/worker); `worker` (`INGEST_WORKER_CONCURRENCY=1`, `OMP_NUM_THREADS=12`); `worker-agent` (`AGENT_WORKER_CONCURRENCY=4`) |
| **Database & Queue** | PostgreSQL 17 (`DB_POOL_SIZE=20`, `DB_MAX_OVERFLOW=30`), hàng đợi `FOR UPDATE SKIP LOCKED` kèm lease/heartbeat; tách 2 session ngắn trong `/v1/chat/stream` (0 kết nối DB bị giữ lúc stream LLM) |
| **Timeout & Rate Limit** | `LLM_FIRST_TOKEN_TIMEOUT_SECONDS=15s`, `LLM_TIMEOUT_SECONDS=45s`, `RERANKER_TIMEOUT_SECONDS=15s`; rate limit theo từng user: `CHAT=30/phút`, `UPLOAD=30/phút`, `AGENT=20/phút` |

---

## 2. Luồng 1 — RAG Query & Retrieval (`/v1/search`, `/v1/chat/stream`)

Tập câu hỏi kiểm thử: **78 câu hỏi độc lập** từ `evaluation/golden-bizdocbench-v1.json` trên kho tài liệu thật trong Qdrant Hybrid (Dense + BM25).

### 2.1. Hiệu quả tầng Retrieval + Rerank (CPU OpenVINO vs GPU RTX 4090)

| Cấu hình Reranker | Concurrency (`C`) | Thông lượng (`QPS`) | Thông lượng (`câu/phút`) | Latency `p50` | Latency `p95` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **CPU OpenVINO** (16 CPU threads, 4 streams) | 4 | 0.56 | ~33.6 | ~6,800 ms | ~8,200 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 1 | 8.86 | 532 | 110.6 ms | 158.2 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 4 | 28.22 | 1,694 | 117.9 ms | 251.0 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 8 | 27.64 | 1,659 | 218.3 ms | 329.2 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 16 | **30.38** | **1,823** | 470.5 ms | 532.0 ms |

- Chuyển reranker lên GPU giúp tầng Retrieval + Rerank tăng tốc **~55×**, giữ nguyên chất lượng trên tập `test` (43 câu): `Recall@10 = 100%`, `MRR@10 = 97.44%`, `nDCG@10 = 98.11%`, `Filter Precision = 100%` (trung bình `102.6 ms/câu`).

### 2.2. Kết quả đo End-to-End `/v1/chat/stream` theo mức đồng thời

Luồng đo gồm: `Chitchat Router` → `ACL Postgres` → `OpenVINO bge-m3` → `Qdrant Hybrid` → `GPU Reranker (:8082)` → `GPU Qwen3.5-9B streaming (:8081)` → `Citation verification`. Tổng **186 lượt hỏi** qua 7 mức đồng thời, **0% lỗi / 0 timeout**.

| Đồng thời (`C`) | Số câu (`N`) | Wall time | Thông lượng (`QPS`) | Thông lượng (`câu/phút`) | Retrieval + Rerank (`p50` / `p95`) | TTFT hiện chữ đầu (`p50` / `p95`) | Tổng thời gian (`p50` / `p95` / `max`) | Tỷ lệ lỗi |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1** | 6 | 32.83 s | 0.18 | **11.0** | 116 ms / 152 ms | 0.53 s / 0.77 s | 5.05 s / 8.57 s / 8.57 s | 0% |
| **4** | 12 | 24.13 s | 0.50 | **29.8** | 152 ms / 255 ms | 0.63 s / 1.07 s | 6.82 s / 10.76 s / 17.83 s | 0% |
| **8** | 24 | 23.23 s | 1.03 | **62.0** | 183 ms / 501 ms | 0.92 s / 2.64 s | 6.94 s / 11.33 s / 12.31 s | 0% |
| **12** | 24 | 18.74 s | 1.28 | **76.8** | 256 ms / 725 ms | 2.31 s / **2.85 s** | 5.95 s / **11.58 s** / 12.47 s | 0% |
| **16** | 32 | 20.14 s | 1.59 | **95.3** | 289 ms / 740 ms | 3.15 s / **4.78 s** | 8.49 s / **13.54 s** / 15.79 s | 0% |
| **20** | 40 | 19.59 s | **2.04** | **122.5** | 329 ms / 1.23 s | 3.08 s / 4.28 s | 9.15 s / 15.29 s / 18.56 s | 0% |
| **24** | 48 | 29.62 s | 1.62 | **97.2** | 186 ms / 1.55 s | 3.73 s / 6.90 s | 9.13 s / 19.27 s / 23.60 s | 0% |

### 2.3. Ngưỡng vận hành luồng RAG Query

| Mức áp dụng | Request đồng thời | Thông lượng | TTFT (`p95`) | Tổng thời gian (`p95`) | Ghi chú |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **Chuẩn mượt UX (Sweet spot)** | **`C = 12`** | **~77 câu/phút** | `< 3.0 s` (`2.85 s`) | `< 12 s` (`11.58 s`) | Trải nghiệm mượt nhất cho người dùng cuối. |
| **Trần khuyến nghị giờ cao điểm** | **`C = 16`** | **~95 câu/phút** | `~4.8 s` (`4.78 s`) | `~13.5 s` (`13.54 s`) | Khai thác ~78% công suất đỉnh, chừa ~22% headroom. |
| **Đỉnh bền vững (Peak, 0% lỗi)** | **`C = 20`** | **~122 câu/phút** | `~4.3 s` (`4.28 s`) | `~15.3 s` (`15.29 s`) | Sát mép bão hòa; không dùng làm tải nền. |
| **Bão hòa (Saturation)** | **`C ≥ 24`** | Tụt ~97 câu/phút | `~6.9 s` | `~19.3 s` (max `23.6 s`) | RTX 4090 (24 GB VRAM) bắt đầu nghẽn KV-cache & compute. |

- **Nút thắt chính:** GPU RTX 4090 ở bước sinh token `Qwen3.5-9B` (>92% tổng độ trễ).
- **Quy đổi người dùng cho RAG Query (trên dải an toàn 95–110 câu/phút):**
  - Hỏi liên tục cường độ cao (~1.5 câu/phút/người): **~60 – 75 người dùng đồng thời**.
  - Văn phòng tiêu chuẩn (~0.5–1.0 câu/phút/người): **~100 – 180 người dùng đồng thời**.

---

## 3. Luồng 2 — Document Ingestion (`POST /v1/documents` + `worker`)

Luồng ingestion chạy **bất đồng bộ** qua 2 tầng tách biệt:
1. **Tầng tiếp nhận API (`POST /v1/documents`):** Kiểm tra kích thước (`≤ 20 MB`), lưu file gốc vào SeaweedFS S3, ghi metadata + enqueue `jobs` trong cùng 1 transaction PostgreSQL và trả `202 Accepted` (~100–300 ms). Rate limit `30 upload/phút/user` → có thể tiếp nhận **hàng chục người upload cùng lúc** không treo UI.
2. **Tầng xử lý nền (`worker`, `INGEST_WORKER_CONCURRENCY=1`):** Tải file → Docling layout/table + OCR (chỉ kích hoạt OCR với trang PDF `< 30` ký tự) → `HybridChunker` (256 token) → OpenVINO `bge-m3-int8-ov` → upsert Qdrant Hybrid (Dense + BM25) → chuyển `ready`.

### 3.1. Kết quả đo tốc độ thực tế trên máy hiện tại (`1 worker`)

| Loại tài liệu | Thời gian xử lý / tài liệu | Tốc độ theo trang | Thông lượng (`1 worker`) | Nguồn đo / ghi chú |
| :--- | :---: | :---: | :---: | :--- |
| **PDF scan tiếng Việt (OCR + bảng)** *(trung bình ~13 trang/file)* | **~23.6 s / file** | **~1.82 s / trang** | **~2.5 file/phút** (~150 file/giờ, ~2,000 trang/giờ) | Đo thực tế 50 file / 649 trang VieDocBench (`ingested_corpus_50_v2.json`: `1,179.68s`, **0 lỗi**) |
| **PDF scan cực nặng bảng biểu** *(>60% trang chứa bảng)* | **~27.5 s / file** *(tb 9.2 trang)* | **~2.99 s / trang** | **~2.2 file/phút** (~1,200 trang/giờ) | Đo thực tế 11 file / 101 trang (`ocr_benchmark_report.json`: `302.07s`, **0 lỗi**) |
| **PDF text chuẩn (có lớp chữ, không OCR)** *(5–20 trang)* | **~3 – 10 s / file** | **~0.3 – 0.6 s / trang** | **~6 – 20 file/phút** (~360 – 1,200 file/giờ) | Không kích hoạt Tesseract OCR |
| **DOCX / HTML / TXT / Markdown** | **~0.5 – 3 s / file** | — | **~20 – 60 file/phút** (~1,200+ file/giờ) | Không qua bước layout PDF Heron |
| **Tải hỗn hợp doanh nghiệp thực tế** | **~6 – 12 s / file** | — | **~5 – 10 file/phút** (**~300 – 600 file/giờ**) | Pha trộn DOCX + PDF text + một phần PDF scan |

### 3.2. Ngưỡng vận hành & Hành vi chịu tải Ingestion
- **Nút thắt chính:** CPU App Server (Docling Heron + Tesseract OCR + OpenVINO BGE-M3) và giới hạn `INGEST_WORKER_CONCURRENCY=1` (chủ động giữ tuần tự để giới hạn RAM đỉnh của worker ~3–6 GiB, tránh OOM).
- **Quy mô phục vụ:** Trong doanh nghiệp, chỉ ~5–15% nhân sự (Admin/HR/Pháp chế/Ops) thường xuyên tải tài liệu mới. Với **300–600 file/giờ** (tải hỗn hợp) hoặc **150 file/giờ** (thuần PDF scan), **1 worker dư sức đáp ứng tổ chức 400 – 800 nhân sự**.
- **Hành vi khi có burst upload đột biến:** Nếu 10–20 người cùng lúc đẩy 100 file PDF scan nặng, hệ thống tiếp nhận đủ 100% không mất job (lưu bền trong Postgres + S3), nhưng do xử lý tuần tự, file cuối trong hàng đợi sẽ hoàn tất sau khoảng **30–40 phút**.
- **Cách tăng gấp ~1.8× khi cần:** Tăng `INGEST_WORKER_CONCURRENCY=2` (và giảm `MODEL_CPU_THREADS=6` mỗi luồng) khi máy chủ còn dư ≥ 12–16 GiB RAM.

---

## 4. Luồng 3 — Agent Workflow & Enterprise Connectors

Luồng Agent bao gồm 8 quy trình doanh nghiệp (`purchase`, `it-ticket`, `expense-claim`, `leave-request`, `access-request`, `document-publish`, `onboarding`, `vendor-contract`), chạy bất đồng bộ trên container riêng **`worker-agent`** (`AGENT_WORKER_CONCURRENCY=4`) và kết nối tới 5 hệ thống thật (`notify-relay`/Gmail, `jira-bridge`/Jira Cloud, `odoo-hrm-bridge`/Odoo 18, `odoo-erp-bridge`/Odoo 18, `keycloak-iam-bridge`/Keycloak).

### 4.1. Đo chịu tải tầng API Submit & Approval (`benchmarks/agent_load_chaos.py`, mixed 7 workflows)

| Mức đồng thời (`C`) | Thành công | Lỗi | Trùng side-effect | Thông lượng Submit | Submit Latency (`p50` / `p95`) |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **10 concurrent** | 10 / 10 | 0 (0%) | **0** | **8.79 runs/s** | 195 ms / 277 ms |
| **25 concurrent** | 25 / 25 | 0 (0%) | **0** | **12.57 runs/s** | 187 ms / 312 ms |
| **50 concurrent** | 50 / 50 | 0 (0%) | **0** | **10.15 runs/s** | 229 ms / 1,135 ms *(SQLite file đơn; Postgres nhanh hơn)* |

### 4.2. Độ trễ thực thi AI & Connector trên kho 100 tài liệu thật (`Qwen3.5-9B` + GPU Reranker)

| Giai đoạn trong vòng đời Workflow | Latency `p50` | Latency `p95` | Ghi chú |
| :--- | :---: | :---: | :--- |
| **Routing + Extraction + Policy Check (không cần RAG nặng)** | **1.21 s** | **1.87 – 1.89 s** | Đo trên 51 case `v3` & 40×2 case `holdout` (`docs/agent-evaluation.md`) |
| **Full RAG-in-Agent (100 PDF thật + GPU Rerank + Qwen3.5-9B JSON)** | **1.37 s** | **8.06 s** | Đo trên 32 case `golden-agent-realdocs-v1` (100% Retrieval Hit, 0% ACL leakage) |
| **Thực thi Connector sau khi duyệt** (Odoo XML-RPC / Jira REST / Keycloak Admin / Ragent ACL) | **0.2 – 0.8 s** | **1.5 – 3.0 s** | Phụ thuộc mạng tới Jira Cloud; Odoo/Keycloak chạy nội bộ < 300 ms |
| **Thông báo Webhook Gmail (`notify-relay`)** | **0.5 – 1.5 s** | **~3 s** | Gửi bất đồng bộ có chữ ký HMAC-SHA256, không chặn luồng chính |

### 4.3. Độ tin cậy dưới tải & sự cố (5/5 Chaos Drills PASS)

| Kịch bản Chaos | Kết quả | Ý nghĩa vận hành |
| :--- | :---: | :--- |
| **Lost Connector Reply** (mất mạng ngay sau khi ERP/Odoo đã ghi) | **PASS** | Tự đối soát idempotency key → **0 đơn trùng** |
| **Exhausted Retries → Reconciliation** (hệ thống đích sập qua 4 lần retry) | **PASS** | Đánh dấu `needs_reconciliation`, admin đối soát 1 nút bấm |
| **LLM 503 Outage & Circuit Breaker** | **PASS** | Ngắt mạch ngay khi vLLM lỗi liên tiếp (`0` request lọt khi OPEN), tự hồi phục |
| **8-Thread Double-Approve Race** (8 luồng bấm duyệt đồng thời 1 đơn) | **PASS** | 8/8 HTTP 202, thực thi chính xác **1 side-effect duy nhất** |
| **Full Governance E2E** (duyệt 2 cấp + đính kèm S3 + ủy quyền OOO + HMAC + PII redaction) | **PASS** | 6/6 webhook hợp lệ, **0 rò rỉ PII** |

### 4.4. Năng lực phục vụ của luồng Agent Workflow
- Với `AGENT_WORKER_CONCURRENCY=4` và `p50 ~1.37 s/run`, `worker-agent` xử lý bền vững **~60 – 120 workflow runs/phút** (**3,600 – 7,200 yêu cầu/giờ**) — tương đương **50 – 100 người gửi/duyệt đồng thời** hoặc phục vụ thừa tải cho tổ chức **1,000+ nhân sự** nếu xét riêng luồng Agent.
- **Nút thắt tiềm ẩn:** Khi chạy chung GPU RTX 4090 với luồng RAG Chat giờ cao điểm, bước gọi `Qwen3.5-9B` chia sẻ hàng đợi inference với `/v1/chat/stream`; và khi gọi Jira Cloud phụ thuộc hạn mức API của Atlassian.

---

## 5. Ma trận tổng hợp Toàn hệ thống & Tương tác tải hỗn hợp

### 5.1. Tổng hợp năng lực từng luồng trên cấu hình chuẩn hiện tại (1 App Server + 1 GPU RTX 4090)

| Luồng hệ thống | Nút thắt chính | Thông lượng an toàn | Latency mục tiêu (`p50` / `p95`) | Quy mô tổ chức đáp ứng |
| :--- | :--- | :---: | :---: | :---: |
| **RAG Query (`/v1/chat/stream`)** | GPU RTX 4090 (`Qwen3.5-9B` streaming) | **80 – 100 câu/phút** (`C = 12–16`) | TTFT `2.3–3.2 s` / Total `6.0–13.5 s` | **100 – 180 active users** (~400 – 800 nhân sự) |
| **RAG Search (`/v1/search`)** | GPU Reranker (`:8082`) + CPU BGE-M3 | **~1,600 – 1,800 truy vấn/phút** (`28–30 QPS`) | `120–470 ms` / `250–530 ms` | **1,000+ active users** |
| **Document Ingestion (`worker`)** | CPU Docling/OCR + `CONCURRENCY=1` | **300 – 600 file/giờ** *(150 file/giờ nếu 100% PDF scan)* | `~6–24 s / file` | **400 – 800 nhân sự** *(đủ tải upload hằng ngày)* |
| **Agent Workflow (`worker-agent`)** | Chia sẻ GPU `Qwen3.5-9B` + API hệ thống đích | **60 – 120 runs/phút** (`CONCURRENCY=4`) | `1.2–1.4 s` / `1.9–8.1 s` | **400 – 1,000+ nhân sự** |

### 5.2. Tương tác tài nguyên khi cả 3 luồng chạy đồng thời (Mixed Workload)

1. **Chia sẻ GPU RTX 4090 (RAG Chat + Agent Workflow + Reranker):**
   - Trong thực tế doanh nghiệp, lưu lượng Agent Workflow chỉ bằng ~5–15% lưu lượng RAG Chat và mỗi lượt Agent sinh JSON ngắn (~150–400 token, nhẹ hơn nhiều so với câu trả lời RAG dài có trích dẫn).
   - Khi chạy hỗn hợp cả 3 luồng cùng lúc, nên chừa ~10–15% quỹ GPU cho Agent + Reranker → **tổng ngưỡng an toàn toàn hệ thống** là:
     - **Request AI đồng thời (Chat + Agent):** **`10 – 14` request tại cùng thời điểm** (đỉnh bền vững ~18–20).
     - **Người dùng hoạt động đồng thời (Active Concurrent Users):** **`~90 – 150 người`**.
     - **Tổng quy mô nhân sự tổ chức (tỷ lệ active giờ cao điểm 15–25%):** **`~400 – 800 nhân sự`**.
2. **Chia sẻ CPU App Server (API Embedding vs Ingestion Worker):**
   - Khi `worker` đang xử lý batch PDF scan lớn (`OMP_NUM_THREADS=12`), CPU có thể chạm tải cao và làm chậm nhẹ bước OpenVINO `bge-m3-int8-ov` của `api` (~50–150 ms).
   - **Khuyến nghị production:** Giới hạn CPU cho container `worker` (ví dụ `cpus: "8"` trong `docker-compose.prod.yml`) để luôn giữ tối thiểu 6–8 luồng CPU trống cho `api`, `postgres`, `qdrant` và `worker-agent`.
3. **Biên an toàn các tầng lõi:**
   - **PostgreSQL Pool (`20 + 30 = 50` × số API worker):** Dư tải cho cả RAG, Ingestion queue, LangGraph checkpoints, Keycloak và Odoo (chỉ cần theo dõi tổng `max_connections` của Postgres ≥ 200 nếu tăng `API_WORKERS > 2`).
   - **Timeout (`TTFT 15s` / `Total 45s`):** Còn biên rộng so với thực tế `p95 ≤ 13.5s` ở `C = 16`.
   - **Cách ly lỗi:** `worker` (ingest) và `worker-agent` chạy ở **2 container tách biệt** — một lô upload 100 file PDF scan nặng **không bao giờ chặn hay làm trễ** hàng đợi duyệt và thực thi Agent Workflow.

---

## 6. Lộ trình mở rộng theo quy mô người dùng

| Giai đoạn quy mô | Kiến trúc triển khai khuyến nghị | Nâng cấp trọng tâm |
| :--- | :--- | :--- |
| **≤ 400 – 800 nhân sự** *(hiện tại)* | `Docker Compose` (`docker-compose.prod.yml`) trên 1 App Server + 1 GPU RTX 4090 | Giữ nguyên cấu hình hiện tại; giới hạn CPU cho `worker` ingest; backup định kỳ bằng `scripts/backup_prod.sh`. |
| **800 – 1,500 nhân sự** *(150 – 300 active)* | Tách 2–3 máy (chưa cần K8s): 1 máy App/Workers, 1 máy DB/Qdrant, 2 máy GPU sau Nginx/HAProxy | Thêm GPU thứ 2 chạy replica `Qwen3.5-9B`; tăng `INGEST_WORKER_CONCURRENCY=2` hoặc thêm node `worker` phụ; tăng `API_WORKERS=4`. |
| **1,500+ nhân sự / SLA ≥ 99.9%** | Kubernetes (K8s/K3s) + Helm Chart + Multi-GPU cluster | Multi-node HA cho Postgres (CloudNativePG) & Qdrant Cluster; autoscaling (HPA) cho `api` và `worker`; bổ sung Redis nếu cần cache/Pub-Sub xuyên nhiều replica. |
