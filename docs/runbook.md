# Runbook

## Phát hành và rollback

CI chạy test, migrate, build web, test Compose và lưu baseline. Tag `v*` đã qua CI kích hoạt publish ảnh backend và web lên GHCR. Để chạy release trên máy demo đã cài Compose, chọn tag bất biến cho cả hai ảnh, tải trước, rồi khởi động bằng `docker compose up -d --no-build --wait`. Web lấy URL OIDC từ cấu hình runtime. Môi trường chia sẻ cần reverse proxy TLS, sửa redirect URI của client Keycloak, xóa tài khoản mẫu và thay mật khẩu, token, khóa lưu trữ bằng secrets của môi trường.

Khi rollback phiên bản ứng dụng, trỏ `RAGENT_IMAGE` và `RAGENT_WEB_IMAGE` về cùng release đã kiểm chứng. Chạy smoke test đăng nhập, đọc tài liệu và phê duyệt trên dữ liệu thử. Nếu schema mới không tương thích, dùng bản backup nhất quán và restore ở môi trường biệt lập trước khi chuyển traffic. Một số checkpoint phụ thuộc cấu trúc graph. Giữ worker cùng phiên bản đến khi các run đang chờ được xử lý hoặc xác nhận tương thích trước khi nâng cấp.

## Chuyển sang BM25 trong Qdrant

Collection từ bản dùng OpenSearch chỉ có dense vector. Đặt `INDEX_NAME` mới để tạo collection có hai trường vector `dense` và `bm25`. Reindex đọc metadata từ PostgreSQL và file gốc từ object storage với cùng cấu hình embedding đang phục vụ. Các lệnh dưới đây dùng Compose demo. Với pilot, dùng `infra/pilot.sh` cùng profile có RAG và image mới tương ứng.

1. Sao lưu cấu hình hiện tại và ghi lại tên collection, image backend và cấu hình Compose cũ để rollback.
2. Build image mới và tạm dừng worker trong lúc chốt dữ liệu. API cũ tiếp tục đọc collection cũ trong khi job mới chờ trong PostgreSQL.
3. Chạy `INDEX_NAME=ragent_hybrid_chunks_v2 docker compose run --rm --no-deps worker python -m ragent.reindex`. Đối chiếu các phiên bản active và kiểm tra truy xuất trên collection mới. Dùng tên collection phù hợp với model hiện tại.
4. Lưu tên collection mới vào cấu hình của API và worker. Khởi động hai dịch vụ bằng cùng image và kiểm tra đọc, tìm kiếm, quyền và trích dẫn. Sau khi chuyển thành công, dừng container OpenSearch cũ và lưu volume trong thời gian rollback.

Nếu cần rollback sau khi đã ghi tài liệu mới, khôi phục cấu hình cũ và dựng lại index cũ bằng image tương ứng trước khi cho API đọc.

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
