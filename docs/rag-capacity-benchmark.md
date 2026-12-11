# Đánh giá hiệu năng & Năng lực chịu tải RAG (Capacity Benchmark)

Tài liệu này ghi nhận kết quả đo hiệu năng thực tế (live benchmark) của luồng RAG Query trên kiến trúc hiện tại — chạy đồng thời **LLM `Qwen3.5-9B`** và **Reranker `BAAI/bge-reranker-v2-m3`** trên máy chủ GPU **RTX 4090 (24 GB VRAM)** — và chốt các ngưỡng vận hành production chính xác.

---

## 1. Cấu hình hệ thống khi đo

| Thành phần | Cấu hình thực tế |
| :--- | :--- |
| **App Server** | 16 CPU threads, 30 GiB RAM (Docker Compose: `api`, `worker`, `web`, `postgres`, `qdrant`, `seaweed`, `keycloak`) |
| **GPU Server** | 1× NVIDIA **RTX 4090 (24 GB VRAM)** chạy đồng thời 2 tiến trình vLLM |
| **LLM Generation** | `Qwen3.5-9B` qua vLLM (`:8081`, `max_model_len=65536`, `enable_thinking=false`, `temperature=0`, `max_tokens=2048`, streaming SSE) |
| **Reranker** | `BAAI/bge-reranker-v2-m3` qua vLLM `--runner pooling` (`:8082`, `max_model_len=2048`, `RERANK_TOP_N=20`, trả raw logit `use_activation=false`) |
| **Embedding (CPU)** | OpenVINO `bge-m3-int8-ov` (`OPENVINO_INFER_STREAMS=4`) |
| **Database & API** | PostgreSQL pool `DB_POOL_SIZE=20`, `DB_MAX_OVERFLOW=30`; tách 2 session ngắn trong `/v1/chat/stream` (0 kết nối DB bị giữ trong lúc stream LLM); Uvicorn sync threadpool 40 luồng |
| **Timeout & Rate Limit** | `LLM_FIRST_TOKEN_TIMEOUT_SECONDS=15s`, `LLM_TIMEOUT_SECONDS=45s`, `RERANKER_TIMEOUT_SECONDS=15s`, `CHAT_LIMIT_PER_MINUTE=30` (tính theo từng user) |
| **Tập câu hỏi kiểm thử** | 78 câu hỏi độc lập (single-turn, answerable) từ `evaluation/golden-bizdocbench-v1.json` trên kho 46 tài liệu BizDocBench (Qdrant Hybrid Dense + BM25) |

---

## 2. Hiệu quả khi chuyển Reranker từ CPU sang GPU RTX 4090

Đo riêng tầng **Retrieval + Rerank** (`hybrid_rerank`, `RERANK_TOP_N=20`, ACL thực tế):

| Cấu hình Reranker | Concurrency (`C`) | Thông lượng (`QPS`) | Thông lượng (`câu/phút`) | Latency `p50` | Latency `p95` |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **CPU OpenVINO** (16 CPU threads, 4 streams) | 4 | 0.56 | ~33.6 | ~6,800 ms | ~8,200 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 1 | 8.86 | 532 | 110.6 ms | 158.2 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 4 | 28.22 | 1,694 | 117.9 ms | 251.0 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 8 | 27.64 | 1,659 | 218.3 ms | 329.2 ms |
| **GPU RTX 4090 vLLM** (`:8082`) | 16 | **30.38** | **1,823** | 470.5 ms | 532.0 ms |

- Tầng Retrieval + Rerank tăng tốc **~55×** và giữ nguyên chất lượng truy xuất trên tập `test` (43 câu): `Recall@10 = 100%`, `MRR@10 = 97.44%`, `nDCG@10 = 98.11%`, `Evidence@10 = 78.21%`, `Follow-up@10 = 100%`, `Filter Precision = 100%` (chạy xong 43 câu trong `4.41s`, trung bình `102.6 ms/câu`).

---

## 3. Kết quả đo End-to-End RAG Query theo mức đồng thời

Luồng đo bao gồm toàn bộ bước của `/v1/chat/stream`: `Chitchat Router` → `ACL Postgres` → `OpenVINO bge-m3` → `Qdrant Hybrid` → `GPU Reranker (:8082)` → `GPU Qwen3.5-9B streaming (:8081)` → `Citation verification`. Tổng cộng **186 lượt hỏi** qua 7 mức đồng thời (sau 2 lượt warmup), **0% lỗi / 0 timeout**.

| Đồng thời (`C`) | Số câu (`N`) | Thời gian tổng (`Wall`) | Thông lượng (`QPS`) | Thông lượng (`câu/phút`) | Retrieval + Rerank (`p50` / `p95`) | TTFT hiện chữ đầu (`p50` / `p95`) | Tổng thời gian (`p50` / `p95` / `max`) | Tỷ lệ lỗi |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **1** | 6 | 32.83 s | 0.18 | **11.0** | 116 ms / 152 ms | 0.53 s / 0.77 s | 5.05 s / 8.57 s / 8.57 s | 0% |
| **4** | 12 | 24.13 s | 0.50 | **29.8** | 152 ms / 255 ms | 0.63 s / 1.07 s | 6.82 s / 10.76 s / 17.83 s | 0% |
| **8** | 24 | 23.23 s | 1.03 | **62.0** | 183 ms / 501 ms | 0.92 s / 2.64 s | 6.94 s / 11.33 s / 12.31 s | 0% |
| **12** | 24 | 18.74 s | 1.28 | **76.8** | 256 ms / 725 ms | 2.31 s / **2.85 s** | 5.95 s / **11.58 s** / 12.47 s | 0% |
| **16** | 32 | 20.14 s | 1.59 | **95.3** | 289 ms / 740 ms | 3.15 s / **4.78 s** | 8.49 s / **13.54 s** / 15.79 s | 0% |
| **20** | 40 | 19.59 s | **2.04** | **122.5** | 329 ms / 1.23 s | 3.08 s / 4.28 s | 9.15 s / 15.29 s / 18.56 s | 0% |
| **24** | 48 | 29.62 s | 1.62 | **97.2** | 186 ms / 1.55 s | 3.73 s / 6.90 s | 9.13 s / 19.27 s / 23.60 s | 0% |

---

## 4. Chốt con số năng lực vận hành chính xác

### 4.1. Ngưỡng đồng thời theo mức vận hành (Request bấm Gửi cùng thời điểm)

| Mức áp dụng | Dòng tương ứng trong bảng | Số request đồng thời | Thông lượng | TTFT (`p95`) | Tổng thời gian (`p95`) | Ghi chú vận hành |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **Chuẩn mượt UX (Sweet spot)** | **`C = 12`** | **~10 – 12** | **~77 câu/phút** (`1.28 QPS`) | `< 3.0 s` (`2.85 s`) | `< 12 s` (`11.58 s`) | Trải nghiệm mượt nhất cho người dùng cuối. |
| **Trần khuyến nghị giờ cao điểm (Recommended max)** | **`C = 16`** | **~16** | **~95 câu/phút** (`1.59 QPS`) | `~4.8 s` (`4.78 s`) | `~13.5 s` (`13.54 s`) | Khai thác ~78% công suất đỉnh, giữ **~22% headroom** hấp thụ các đợt gửi đột biến. |
| **Mức đỉnh bền vững (Peak, 0% lỗi)** | **`C = 20`** | **~20** | **~122 câu/phút** (`2.04 QPS`) | `~4.3 s` (`4.28 s`) | `~15.3 s` (`15.29 s`) | Sát mép bão hòa; không nên đặt làm tải thường trực. |
| **Vùng bão hòa (Saturation)** | **`C ≥ 24`** | **≥ 24** | Tụt còn **~97 câu/phút** | `~6.9 s` | `~19.3 s` (max `23.6 s`) | RTX 4090 (24 GB VRAM) bắt đầu nghẽn KV-cache & tranh chấp compute giữa 2 model. |

> **Khuyến nghị vận hành production:** Đặt tải thiết kế trong vùng **`C = 12` đến `C = 16`** (**~80 – 100 câu/phút**, tức 65–80% mức đỉnh `C = 20`) để đảm bảo độ trễ ổn định và có vùng đệm cho các nhịp tăng tải ngắn hạn.

### 4.2. Quy đổi sang số người dùng đồng thời (Active Concurrent Users)

Tính trên dải vận hành an toàn **~95 – 110 câu/phút** (đã chừa biên an toàn cho các đợt bấm Gửi trùng nhau):

| Kịch bản sử dụng | Tần suất hỏi trung bình / người | **Số người dùng hoạt động đồng thời** |
| :--- | :---: | :---: |
| **Hỏi liên tục cường độ cao** (đọc câu trả lời + đối chiếu trích dẫn ~35–40s rồi hỏi tiếp) | ~1.5 câu/phút | **~60 – 75 người** |
| **Văn phòng tiêu chuẩn** (hỏi đáp xen kẽ đọc tài liệu và làm việc) | ~0.5 – 1.0 câu/phút | **~100 – 180 người** |
| **Tổng quy mô tổ chức / tài khoản đăng ký** (tỷ lệ active giờ cao điểm ~15–25%) | — | **~400 – 800 nhân sự** |

---

## 5. Phân tích nút thắt & biên an toàn các tầng

- **Nút thắt duy nhất hiện tại:** **GPU RTX 4090 cho bước sinh câu trả lời (`Qwen3.5-9B`)**, chiếm **> 92%** tổng thời gian xử lý. Phần Retrieval + GPU Rerank chỉ tốn `150–330 ms` (`p50`) và không còn là điểm nghẽn.
- **Mức cải thiện tổng thể:** So với cấu hình trước khi chuyển reranker lên GPU (reranker CPU OpenVINO đạt ~33 câu/phút, ~3–4 request đồng thời mượt), thông lượng End-to-End đã tăng **~3 – 3.7×** và số request đồng thời mượt tăng **~4 – 5×**.
- **Các tầng backend đã đủ biên an toàn:**
  - **PostgreSQL Pool (`20 + 30 = 50`)**: Dư tải do `/v1/chat/stream` đã nhả session trước khi stream LLM.
  - **FastAPI / Uvicorn threadpool (`40` luồng)**: Cao hơn mức đỉnh `20–24` của RTX 4090.
  - **Timeout (`TTFT 15s` / `Total 45s`)**: Vẫn còn biên rộng so với `max 23.6s` ở `C = 24`.
  - **Rate limit (`CHAT_LIMIT_PER_MINUTE=30`)**: Áp dụng theo từng người dùng, không cản trở nhiều người dùng hỏi cùng lúc.
- **Hướng mở rộng khi vượt ngưỡng 180 active users:** Bổ sung thêm GPU (tách riêng `Qwen3.5-9B` sang GPU lớn hơn hoặc chạy 2 replica vLLM phía sau load balancer) và tăng số worker Uvicorn tương ứng.
