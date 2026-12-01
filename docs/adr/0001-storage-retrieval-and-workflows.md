# ADR 0001 · Truy xuất, phân quyền và tính nhất quán

## Truy xuất dense và BM25 trong Qdrant

Qdrant lưu embedding dense và sparse vector BM25 cùng payload của mỗi chunk. Qdrant tạo sparse vector bằng `qdrant/bm25` và tính IDF khi truy vấn. Ứng dụng chạy hai truy vấn có cùng bộ lọc rồi hợp nhất bằng RRF. Một lần upsert hoặc xóa áp dụng cho cả hai trường vector. Thay đổi này bỏ dịch vụ OpenSearch để giảm RAM và số dịch vụ phải vận hành. [BM25 trong Qdrant](https://qdrant.tech/documentation/inference/inference-bm25/)

PostgreSQL tính danh sách phiên bản active được phép. Mỗi truy vấn index buộc có tenant và danh sách đó. Hệ thống kiểm tra lại quyền trước khi gửi ngữ cảnh và trước khi trả trích dẫn. Khi danh sách vượt ngưỡng 10.000 phiên bản, truy vấn báo lỗi. Quy mô lớn hơn cần thử routing theo tenant, filter theo nhóm quyền và độ trễ thu hồi quyền, sau đó chứng minh ACL và p95 cùng đạt ở từng nấc.

## Dùng hàng đợi PostgreSQL và object storage S3

Job và trạng thái được commit cùng giao dịch. Worker khóa job bằng `FOR UPDATE SKIP LOCKED`, lưu lần thử và dùng backoff. Đọc và OCR trước khi lấy khóa tài liệu. Giữ khóa qua thao tác ghi index và công bố để các worker và xóa tài liệu không ghi đè nhau. Khóa dài có thể kéo dài thao tác sửa tài liệu đang ghi index. Có thể chuyển sang lease có fencing và outbox khi đo được tranh chấp. Object storage local dùng SeaweedFS. Metadata và file gốc phục hồi được index mới.

## Cố định luồng mua hàng

LangGraph lưu checkpoint bền vững qua PostgreSQL. Server quyết định những tool và dữ liệu được sử dụng. Quyết định duyệt gắn với hash đề xuất. Sandbox lưu khóa idempotency cùng đơn hàng. Checkpoint bị lỗi giữa gọi tool và lưu kết quả có thể chạy lại, nên worker đối chiếu receipt theo khóa trước mỗi lần ghi. API dừng sau retry có giới hạn và đánh dấu cần đối soát khi kết quả tiếp tục chưa rõ.
