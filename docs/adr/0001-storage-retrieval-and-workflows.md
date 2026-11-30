# ADR 0001 · Truy xuất, phân quyền và tính nhất quán

## Chọn Qdrant và OpenSearch

Dùng OpenSearch để kiểm tra baseline BM25 độc lập, Qdrant để kiểm tra vector retrieval và hợp nhất bằng RRF. Hai index có thể đánh đổi chất lượng, p95, kích thước bộ nhớ và công vận hành một cách đo được. PostgreSQL + pgvector phù hợp nếu cần giảm số dịch vụ. Milvus đáng cân nhắc khi workload ANN và khả năng triển khai phân tán chi phối. So sánh trên cùng corpus, recall, tải và điều kiện ACL trước khi quyết định thay đổi.

PostgreSQL tính danh sách phiên bản active được phép. Mỗi truy vấn index buộc có tenant và danh sách đó. Hệ thống kiểm tra lại quyền trước khi gửi ngữ cảnh và trước khi trả trích dẫn. Khi danh sách vượt ngưỡng 10.000 phiên bản, truy vấn báo lỗi. Quy mô lớn hơn cần thử routing theo tenant, filter theo nhóm quyền và độ trễ thu hồi quyền, sau đó chứng minh ACL và p95 cùng đạt ở từng nấc.

## Dùng hàng đợi PostgreSQL và object storage S3

Job và trạng thái được commit cùng giao dịch. Worker khóa job bằng `FOR UPDATE SKIP LOCKED`, lưu lần thử và dùng backoff. Đọc và OCR trước khi lấy khóa tài liệu. Giữ khóa qua thao tác ghi index và công bố để các worker và xóa tài liệu không ghi đè nhau. Khóa dài có thể kéo dài thao tác sửa tài liệu đang ghi index. Có thể chuyển sang lease có fencing và outbox khi đo được tranh chấp. Object storage local dùng SeaweedFS. Metadata và file gốc phục hồi được index mới.

## Cố định luồng mua hàng

LangGraph lưu checkpoint bền vững qua PostgreSQL. Server quyết định những tool và dữ liệu được sử dụng. Quyết định duyệt gắn với hash đề xuất. Sandbox lưu khóa idempotency cùng đơn hàng. Checkpoint bị lỗi giữa gọi tool và lưu kết quả có thể chạy lại, nên worker đối chiếu receipt theo khóa trước mỗi lần ghi. API dừng sau retry có giới hạn và đánh dấu cần đối soát khi kết quả tiếp tục chưa rõ.
