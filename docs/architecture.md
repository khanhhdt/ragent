# Kiến trúc và API

```mermaid
flowchart LR
    Browser -->|OIDC PKCE| Keycloak
    Browser --> Nginx --> API[FastAPI]
    API --> PG[(PostgreSQL)]
    API --> S3[(SeaweedFS S3)]
    API --> Q[(Qdrant)]
    API --> OS[(OpenSearch)]
    API --> Model[LLM gateway]
    PG -->|Job queue| Worker
    Worker -->|parse OCR and embed| S3
    Worker --> Q
    Worker --> OS
    Worker -->|LangGraph checkpoint| PG
    Worker --> Sandbox[Purchase sandbox API]
    Worker --> Model
    Sandbox --> PG
    API -. traces and metrics .-> Ops[Jaeger and Prometheus]
    Worker -. traces and metrics .-> Ops
```

PostgreSQL lưu danh tính ứng dụng và nguồn sự thật cho quyền truy cập. `members` ánh xạ issuer và subject OIDC đến đúng một tenant, vai trò và phòng. `documents` giữ con trỏ đến bản đang hoạt động và bản mới nhất. `document_versions` lưu checksum, khóa object và trạng thái. `document_grants` lưu quyền đọc trực tiếp hoặc theo phòng. Các bản ready cũ vẫn mở được qua trích dẫn khi người dùng giữ quyền trên tài liệu.

`conversations` và `messages` thuộc tenant và người tạo. Mỗi câu trả lời lưu mọi phiên bản đã gửi vào ngữ cảnh để việc thu hồi quyền áp dụng cả vào lịch sử. Mỗi lần hỏi dùng ngữ cảnh truy xuất mới. `agent_runs`, `approvals` và `audit_events` giữ workflow và vết kiểm toán. Bảng checkpoint của LangGraph tách khỏi trạng thái hiển thị. Sandbox giữ cặp duy nhất tenant và khóa thực thi trong `sandbox_orders`. `evaluation_runs` lưu cấu hình và kết quả có phiên bản.

FastAPI tạo OpenAPI từ schema. Có thể xem ở `/docs` bên trong dịch vụ API hoặc xuất bằng lệnh sau.

```sh
uv run python -c 'import json; from ragent.api import create_app; print(json.dumps(create_app().openapi(), indent=2))'
```

- `POST /v1/documents` và `POST /v1/documents/{id}/versions` nhận multipart `file`. `GET /v1/documents/{id}/status` có phiên bản active và latest. `PATCH /v1/documents/{id}/acl` thay toàn bộ danh sách `members` và `departments`. `DELETE /v1/documents/{id}` vô hiệu hóa ngay và xếp hàng dọn dữ liệu.
- `POST /v1/search` nhận `query` và `limit`. `POST /v1/chat` nhận `question` và `conversation_id` tùy chọn. Phản hồi có `answered` hoặc `insufficient_evidence` cùng nguồn. Tải nội dung nguồn vẫn cần Bearer token còn hiệu lực.
- `POST /v1/agent/runs` nhận mô tả yêu cầu. Manager cùng tenant và phòng dùng `POST /v1/approvals/{id}/decision` với `decision` và hash của đề xuất. Đọc kết quả qua `GET /v1/agent/runs/{id}`.
- Operator dùng `POST /v1/evaluations` với tên dataset đã cài đặt, rồi đọc kết quả ở `GET /v1/evaluations/{id}`.

Giả định v1 gồm một API replica, nhiều worker có thể lấy job bằng khóa hàng PostgreSQL, một nhà cung cấp LLM mỗi môi trường và bucket nội bộ. Redis, Kubernetes, bộ lập kế hoạch agent mở và routing nhiều provider là các hướng mở rộng khi có nhu cầu đo được.
