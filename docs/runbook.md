# Runbook

## Phát hành và rollback

CI chạy test, migrate, build web, test Compose và lưu baseline. Tag `v*` đã qua CI kích hoạt publish ảnh backend và web lên GHCR. Để chạy release trên máy demo đã cài Compose, chọn tag bất biến cho cả hai ảnh, tải trước, rồi khởi động bằng `docker compose up -d --no-build --wait`. Web lấy URL OIDC từ cấu hình runtime. Môi trường chia sẻ cần reverse proxy TLS, sửa redirect URI của client Keycloak, xóa tài khoản mẫu và thay mật khẩu, token, khóa lưu trữ bằng secrets của môi trường.

Khi rollback phiên bản ứng dụng, trỏ `RAGENT_IMAGE` và `RAGENT_WEB_IMAGE` về cùng release đã kiểm chứng. Chạy smoke test đăng nhập, đọc tài liệu và phê duyệt trên dữ liệu thử. Nếu schema mới không tương thích, dùng bản backup nhất quán và restore ở môi trường biệt lập trước khi chuyển traffic. Một số checkpoint phụ thuộc cấu trúc graph. Giữ worker cùng phiên bản đến khi các run đang chờ được xử lý hoặc xác nhận tương thích trước khi nâng cấp.

## Chuyển sang BM25 trong Qdrant

Collection từ bản dùng OpenSearch chỉ có dense vector. Đặt `INDEX_NAME` mới để tạo collection có hai trường vector `dense` và `bm25`. Reindex đọc metadata từ PostgreSQL và file gốc từ object storage với cùng cấu hình embedding đang phục vụ. Các lệnh dưới đây dùng Compose dev/demo; với production, chạy cùng `docker compose -f docker-compose.prod.yml --env-file .env.prod`.

1. Sao lưu cấu hình hiện tại và ghi lại tên collection, image backend và cấu hình Compose cũ để rollback.
2. Build image mới và tạm dừng worker trong lúc chốt dữ liệu. API cũ tiếp tục đọc collection cũ trong khi job mới chờ trong PostgreSQL.
3. Chạy `INDEX_NAME=ragent_hybrid_chunks_v2 docker compose run --rm --no-deps worker python -m ragent.reindex`. Đối chiếu các phiên bản active và kiểm tra truy xuất trên collection mới. Dùng tên collection phù hợp với model hiện tại.
4. Lưu tên collection mới vào cấu hình của API và worker. Khởi động hai dịch vụ bằng cùng image và kiểm tra đọc, tìm kiếm, quyền và trích dẫn. Sau khi chuyển thành công, dừng container OpenSearch cũ và lưu volume trong thời gian rollback.

Nếu cần rollback sau khi đã ghi tài liệu mới, khôi phục cấu hình cũ và dựng lại index cũ bằng image tương ứng trước khi cho API đọc.

## Benchmark ingestion từ upload đến tìm kiếm

Runner mặc định dùng 70 tệp BizDocBench trên máy từ `artifacts/bizdocbench/` và danh sách trong `artifacts/bizdocbench-ingestion/KET-QUA-TUNG-TEP.csv`. Ba PDF hỗn hợp trong tập này có 15 trang ảnh không có lớp chữ để kiểm tra OCR. Ba mẫu scan BHL được giữ cho các lượt đo chọn đích danh, ví dụ `--only bhl-8992318`. Nếu có `artifacts/bge-retrieval/benchmark-qa.json`, báo cáo đo thêm số đoạn bằng chứng nằm trọn trong một chunk.

Docling chuyển PDF, DOCX và HTML thành `DoclingDocument`, sau đó `HybridChunker` chia theo cấu trúc với ngân sách 256 token mỗi đoạn. Worker đưa nội dung đã thêm ngữ cảnh tiêu đề và bảng vào embedding. Đoạn PDF lưu trang nguồn đầu tiên. Tệp TXT được đưa vào Docling dưới dạng các đoạn văn. PDF dùng Heron, TableFormer Fast và Tesseract `vie+eng` khi `OCR_ENABLED=true`. Docker đóng gói trọng số và tokenizer BGE-M3. Khi đổi chunker trên stack có dữ liệu, reindex vào một collection mới rồi kiểm tra trước khi chuyển API và worker. Giữ lại collection cũ để rollback cùng image cũ.

Chọn project Compose và thư mục kết quả riêng cho mỗi lần đo. Ví dụ dưới đây dùng BGE-M3 OpenVINO trên CPU với 4 luồng và tối đa 3 file đang xử lý. Cần có bản model cục bộ tại `artifacts/models/bge-m3-int8-ov` hoặc thư mục đã đặt qua `RAGENT_MODEL_DIR`.

```sh
export RAGENT_IMAGE=ragent/backend:docling RAGENT_WEB_IMAGE=ragent/web:docling INSTALL_MODELS=1 INSTALL_OPENVINO=1
export WEB_PORT=3026 KEYCLOAK_PORT=8186 OIDC_PUBLIC_URL=http://localhost:8186 JAEGER_PORT=16790
export EMBEDDER=bge MODEL_BACKEND=openvino MODEL_DEVICE=cpu MODEL_CPU_THREADS=4
export EMBEDDING_MODEL_PATH=/models/bge-m3-int8-ov MODEL_REVISION=138ab1770a737dc929654b2c5e35bf9d316ab80c
export INDEX_NAME=ragent_bizdocbench_docling_70
export ENABLE_RERANKER=false RERANKER_MODEL= LLM_MODE=fake LLM_API_KEY=
export UPLOAD_LIMIT_PER_MINUTE=120 CHAT_LIMIT_PER_MINUTE=120 OTEL_ENDPOINT=http://jaeger:4317

project=ragent-docling-bizdocbench
results="$PWD/artifacts/bizdocbench-docling-70"
mkdir -p "$results"
docker compose -p "$project" build api web
docker compose -p "$project" -f docker-compose.yml -f benchmarks/ingestion.resources.yml \
  --profile observe up -d --no-build --wait web worker jaeger
docker compose -p "$project" run --no-deps --rm -T \
  --user "$(id -u):$(id -g)" -e PYTHONPATH=/runner \
  -v "$PWD/benchmarks:/runner/benchmarks:ro" -v "$PWD/artifacts:/datasets:ro" \
  -v "$results:/results" worker \
  python -m benchmarks.ingestion --data /datasets --out /results --collection "$INDEX_NAME"
```

Runner upload qua Nginx và API. Khi phiên bản mới lên `ready`, runner dùng một đoạn đã index để thử hybrid search bằng tài khoản chủ sở hữu, rồi kiểm tra tenant khác. `progress.jsonl` ghi kết quả từng file và `BAO-CAO.json` tổng hợp khi hoàn tất. Khi tiếp tục sau gián đoạn, giữ thư mục kết quả và các volume. Nếu Jaeger đã khởi động lại, kết quả tìm kiếm và ACL vẫn được xác minh cho các file này. Báo cáo ghi nhận trace bị thiếu và chỉ tính p50/p95 đầu cuối trên các lượt đo liên tục. Thời gian chia đoạn được ghi riêng ở `docling_chunk`. Theo dõi RAM khả dụng trên máy và mức dùng bộ nhớ của API, worker bằng `free -h` và `docker compose -p "$project" stats` khi chạy.

### Đo Docling HybridChunker với 153 câu hỏi

Chạy `bash benchmarks/docling_hybrid.sh` khi đã có image web `ragent/web:docling`, hai model OpenVINO cục bộ và đủ RAM. Runner dùng collection mới và 46 tệp từ `artifacts/bizdocbench-docling/bizdocbench-only/KET-QUA-TUNG-TEP.csv`. P95 đo từ upload đến lần truy xuất BGE-M3 INT8 + BM25 thành công khi chưa nạp reranker. Sau khi indexing xong, runner dừng worker và bật BGE reranker INT8 để chấm 153 câu bằng `/v1/search` với quyền của Alice.

Xem tiến độ trong `artifacts/bizdocbench-docling-hybrid/ingestion.log` và mẫu RAM khả dụng trong `ram.log`. Worker có giới hạn 6 GiB, API 3 GiB. Runner kiểm tra RAM mỗi 2 giây và dừng khi máy còn dưới 1 GiB RAM khả dụng. `QA.json` ghi Hit@10, MRR@10, thứ hạng bằng chứng theo từng câu, số tệp `ready`, RAM và p95 theo số luồng CPU nếu tiếp tục một lượt đo với cấu hình khác. Nếu phải tiếp tục sau gián đoạn, giữ nguyên thư mục và volume của lượt đó.

## Sao lưu và khôi phục

1. Tạm dừng web, API, worker, sandbox và Keycloak để ngăn thay đổi trong cửa sổ backup.
2. Chạy `docker compose exec -T postgres pg_dump -U ragent -d ragent -Fc > ragent-db.dump`. Chụp snapshot volume dữ liệu SeaweedFS tại cùng thời điểm. Dump thêm DB `keycloak` trong cùng cửa sổ và giữ nguyên issuer cùng các subject khi khôi phục.
3. Dựng Compose với project name và cổng riêng. Khôi phục DB bằng `pg_restore -U ragent -d ragent --exit-on-error` trên DB trống và phục hồi snapshot object storage. Tạo index mới, giữ nguyên cấu hình model và chạy `python -m ragent.reindex` trong image backend.
4. Chạy smoke test trên môi trường đã phục hồi. Kiểm tra nguồn cũ, quyền, bản tài liệu active và run chờ duyệt trước khi mở ghi.

Index là dữ liệu dẫn xuất. Để đổi model hoặc cấu hình chunk không tương thích, dùng tên index mới rồi chạy reindex và xác minh chất lượng trước khi chuyển API và worker. File upload ghi vào object storage trước khi commit DB. Nếu tiến trình chết ở khoảng giữa hai bước, object mồ côi cần được dọn bằng cách đối chiếu với `document_versions.object_key` trong một cửa sổ bảo trì.

## Xử lý sự cố

- **Index lỗi hoặc backlog tăng.** Xem trace `job_ingest`, log worker và sức khỏe collection Qdrant. Phiên bản đang active trước lỗi vẫn được phục vụ. Với job đã hết retry, chủ tài liệu hoặc admin gọi API retry sau khi khôi phục dịch vụ. Khi xóa job thất bại, dùng cùng endpoint với ID từ audit vận hành để dọn lại.
- **LLM provider lỗi.** Xem tỷ lệ 5xx, TTFT, timeout và circuit breaker. Tìm kiếm vẫn chạy độc lập với LLM gateway. Thử lại bằng chính sách tenant hiện hành sau khi provider phục hồi.
- **Đơn cần đối soát.** Tra cứu sandbox theo tenant và run ID bằng tài khoản vận hành nội bộ. So checksum receipt với hash đề xuất đã duyệt. Tránh tạo lại bằng khóa mới. Ghi kết quả đối soát vào hồ sơ vận hành.
- **Chi phí tăng.** So số yêu cầu, input/output token, đơn giá và retry với baseline. Kiểm tra số chunk, ngân sách ngữ cảnh và thời gian tải. Chạy lại cùng dataset, context và concurrency trước khi kết luận.
- **Suy giảm chất lượng.** Tìm case thất bại trên báo cáo cùng phiên bản, phân nhóm theo ngôn ngữ, kênh truy xuất, nguồn và câu thiếu bằng chứng. So lại retrieval baseline trước khi chỉnh prompt hoặc reranker.
