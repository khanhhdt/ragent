# Ragent Enterprise AI Platform

Ragent là demo nội bộ cho tìm kiếm tài liệu có phân quyền, hỏi đáp có trích dẫn và quy trình mua hàng có quản lý phê duyệt. Kiến trúc và mục tiêu ban đầu nằm trong [PROJECT_PLAN.md](PROJECT_PLAN.md).

Triển khai môi trường production tách biệt nằm trong [docker-compose.prod.yml](docker-compose.prod.yml) và mẫu cấu hình [.env.prod.example](.env.prod.example).

## Chạy demo

Cần Docker Engine với Compose, khoảng 6 GB RAM trống và các cổng local 3000, 8080.

```sh
docker compose up -d --build --wait --wait-timeout 300
```

Mở [ứng dụng](http://localhost:3000). Các tài khoản mẫu dùng mật khẩu `ragent-demo`.

- `alice` tải và chia sẻ tài liệu trong tenant alpha, phòng `ops`, và gửi yêu cầu mua hàng.
- `linh` cùng phòng với Alice, có quyền duyệt yêu cầu.
- `minh` ở phòng `finance`, `bob` ở tenant beta. Dùng hai tài khoản này để kiểm tra cách ly.
- `admin` xem các tài liệu và thành viên của tenant alpha. `operator` chạy evaluation khi có quyền đọc corpus.

Để thử từ đầu, tải một file TXT có câu “Thời hạn duyệt mua hàng là 48 giờ.”, đợi trạng thái **Sẵn sàng** và đặt câu hỏi “Thời hạn duyệt mua hàng là bao lâu?”. Chọn nguồn để mở đúng phiên bản. Tạo yêu cầu “Mua 2 máy LAP-100”, rồi dùng tài khoản Linh trong cửa sổ riêng để duyệt. Tài khoản Alice thấy mã đơn sandbox khi workflow hoàn thành.

Cấu hình Compose mặc định dùng embedding và LLM giả lập để chạy bằng CPU và không cần API key. Các dịch vụ OIDC, PostgreSQL, Qdrant, object storage và sandbox vẫn chạy thật. Qdrant lưu dense vector và sparse BM25 cùng một collection, còn ứng dụng hợp nhất hai danh sách bằng RRF. Thay cấu hình qua [.env.example](.env.example). Với dữ liệu từ bản dùng OpenSearch, làm theo [quy trình chuyển index](docs/runbook.md#chuyển-sang-bm25-trong-qdrant).

Để dùng Qwen qua vLLM nội bộ trên Tailscale, đặt `LLM_MODE=api`, `LLM_BOUNDARY=internal` và `LLM_ENABLE_THINKING=false` trong `.env` cục bộ. Đặt `LLM_BASE_URL` theo địa chỉ vLLM với hậu tố `/v1`, `LLM_MODEL` theo ID do `/v1/models` công bố và `LLM_API_KEY` theo credential của vLLM. Sau khi nạp lại Compose, kiểm tra model bằng `docker compose exec -T api python -m ragent.model_probe`.

## Evaluation và benchmark

```sh
uv sync --locked --extra test
uv run python -m evaluation.seed
docker compose exec -T worker python -m evaluation.run --split test
RAGENT_COMPOSE_TEST=1 uv run pytest -m services
uv run pytest -m 'not services'
```

Corpus thử nghiệm có 24 tài liệu và 120 câu hỏi có nhãn. Tập tune gồm 80 câu, tập test gồm 40 câu. Các phiên bản corpus và câu hỏi được lưu ở [evaluation/](evaluation/). Lệnh seed gửi các tài liệu qua API bằng tài khoản Alice và cấp quyền đọc cho phòng `ops`. Báo cáo ghi hash dataset và kết quả của từng phương pháp.

Để đánh giá embedding thật, đặt `INSTALL_MODELS=1`, `EMBEDDER=e5` và `INDEX_NAME=ragent_e5_hybrid_chunks_v2`. Build lại và dựng index mới từ các tài liệu đã tải.

```sh
docker compose up -d --build --wait --wait-timeout 300
docker compose exec -T worker python -m ragent.reindex
docker compose exec -T worker python -m evaluation.run --split test --retrieval-only
```

Để chạy BGE-M3 từ artifact cục bộ, đặt `EMBEDDER=bge`, `EMBEDDING_MODEL_PATH=/models/bge-m3` và `MODEL_REVISION` theo revision đã tải. Compose mount `RAGENT_MODEL_DIR` ở `/models`. Dựng index riêng bằng image đã cài `INSTALL_MODELS=1`, kiểm tra dữ liệu trước khi chuyển API và worker sang tên index mới. Để bật reranking, đặt `RERANKER_MODEL=/models/bge-reranker-v2-m3`, `RERANKER_REVISION` theo artifact và `ENABLE_RERANKER=true`.

Bản INT8 trên CPU dùng `INSTALL_MODELS=1`, `INSTALL_OPENVINO=1`, `EMBEDDER=bge`, `MODEL_BACKEND=openvino`, `MODEL_DEVICE=cpu`, `EMBEDDING_MODEL_PATH=/models/bge-m3-int8-ov` và `RERANKER_MODEL=/models/bge-reranker-v2-m3-int8-ov`. Đặt các revision theo artifact tương ứng và dùng tên index mới khi chuyển từ Torch sang OpenVINO, kể cả khi số chiều vector giống nhau. `MODEL_CPU_THREADS` điều khiển số luồng suy luận mỗi model.

Để đo generation thật, cấu hình `LLM_MODE=api`, `LLM_MODEL`, `LLM_BASE_URL`, nguồn bí mật `LLM_API_KEY` và đơn giá input/output. Adapter cần endpoint Chat Completions hỗ trợ JSON mode, streaming và usage. Với môi trường mới chứa corpus tổng hợp, bật `DEMO_ALLOW_EXTERNAL_LLM=true` trước khi seed tenant alpha. Giá trị này chỉ áp dụng khi tạo tenant. Với môi trường đã seed, operator cập nhật cờ chính sách của tenant bằng quy trình quản trị DB đã được cấp quyền. Tenant beta giữ mặc định từ chối. Đặt `RERANKER_MODEL=BAAI/bge-reranker-v2-m3` và pin `RERANKER_REVISION` khi so sánh reranking. Chỉ đặt `ENABLE_RERANKER=true` sau khi kết quả evaluation phù hợp.

Chạy benchmark trên môi trường demo riêng. Đặt `CHAT_LIMIT_PER_MINUTE` đủ lớn cho tốc độ thử nghiệm vì runner dùng một danh tính demo. Mỗi bước là tải vòng kín, báo riêng 429 và lỗi khác.

```sh
uv run python -m benchmarks.load --hardware "CPU, RAM, storage" --concurrency 10 25 50 --seconds 20
```

## Vận hành và phát hành

```sh
OTEL_ENDPOINT=http://jaeger:4317 docker compose --profile observe up -d
```

Grafana chạy ở cổng 3001, Prometheus ở 9090 và Jaeger ở 16686, giới hạn trên loopback. Mở dashboard **Ragent Operations** để xem thời gian truy xuất, TTFT, thông lượng, hàng đợi, token và chi phí ước lượng. Hướng dẫn phát hành, xử lý lỗi và khôi phục nằm trong [runbook](docs/runbook.md). Xem [kiến trúc và API](docs/architecture.md) và [kết quả kiểm chứng](docs/case-study.md#kết-quả-kiểm-chứng-ngày-27112026) để tái lập số liệu.
