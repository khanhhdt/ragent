# Kiến trúc và API

```mermaid
flowchart LR
    Browser -->|OIDC PKCE| IdP[Keycloak or enterprise IdP]
    Browser --> Nginx --> API[FastAPI]
    API --> PG[(PostgreSQL)]
    API --> S3[(SeaweedFS S3)]
    API --> Q[("Qdrant · dense + BM25")]
    API --> Model[LLM gateway]
    Model -->|Internal LAN / Tailscale| vLLM[Internal vLLM]
    Source[Versioned source manifest] -->|Sync and ACL snapshot| PG
    PG -->|Job queue| Worker
    Worker -->|parse OCR and embed| S3
    Worker --> Q
    Worker -->|LangGraph checkpoint| PG
    Worker --> Sandbox[Purchase and ticket connectors]
    Worker --> Model
    Sandbox --> PG
    API -. traces and metrics .-> Ops[Jaeger and Prometheus]
    Worker -. traces and metrics .-> Ops
```

PostgreSQL lưu danh tính ứng dụng và nguồn sự thật cho quyền truy cập. `members` ánh xạ issuer và subject OIDC đến đúng một tenant, vai trò và phòng. `documents` giữ con trỏ đến bản đang hoạt động và bản mới nhất. `document_versions` lưu checksum, khóa object và trạng thái. `document_grants` lưu quyền đọc trực tiếp hoặc theo phòng. Các bản ready cũ vẫn mở được qua trích dẫn khi người dùng giữ quyền trên tài liệu.

`conversations` và `messages` thuộc tenant và người tạo. Mỗi câu trả lời lưu mọi phiên bản đã gửi vào ngữ cảnh để việc thu hồi quyền áp dụng cả vào lịch sử. Mỗi lần hỏi dùng ngữ cảnh truy xuất mới. `document_sources` và `source_documents` theo dõi revision và ID ổn định trong manifest. LangChain ghép truy xuất có ACL với bước tạo câu trả lời có trích dẫn.

`agent_runs` ghim ID và phiên bản workflow. `approvals` gắn với hành động, hash của đề xuất và hạn duyệt. LangGraph giữ checkpoint trong PostgreSQL. `tool_executions` lưu khóa idempotency và trạng thái đối soát. Connector mẫu ghi receipt theo tenant và khóa thực thi trong `sandbox_orders`, với cột `kind` phân biệt đơn hàng và ticket. `audit_events` giữ dấu vết xử lý. `evaluation_runs` lưu cấu hình và kết quả có phiên bản.

## Các package backend

- [`ragent/ingestion/`](../ragent/ingestion/) xử lý upload, phiên bản và quyền tài liệu, parse/OCR, đồng bộ nguồn, reindex và các job tài liệu.
- [`ragent/rag/`](../ragent/rag/) xử lý tìm kiếm, chọn ngữ cảnh, hỏi đáp có trích dẫn, lịch sử và evaluation.
- [`ragent/agent/`](../ragent/agent/) quản lý workflow LangGraph, phê duyệt, thực thi tool, receipt và sandbox.

`ragent/api.py` lắp các router theo profile. `ragent/worker.py` lấy job từ hàng đợi PostgreSQL và dùng `ragent/jobs.py` để dispatch và xử lý retry.

FastAPI tạo OpenAPI từ schema. Có thể xem ở `/docs` bên trong dịch vụ API hoặc xuất bằng lệnh sau.

```sh
uv run python -c 'import json; from ragent.api import create_app; print(json.dumps(create_app().openapi(), indent=2))'
```

- `POST /v1/documents` và `POST /v1/documents/{id}/versions` nhận multipart `file` (upload mới hỗ trợ thêm `category`, `tags`, `effective_date` tùy chọn). `GET /v1/documents/{id}/status` có phiên bản active, latest và metadata. `GET /v1/documents/facets` trả các giá trị metadata đang có trong phạm vi đọc của người dùng. `PATCH /v1/documents/{id}/metadata` cập nhật `category`, `tags`, `effective_date` mà không cần reindex. `PATCH /v1/documents/{id}/acl` thay toàn bộ danh sách `members` và `departments`. `DELETE /v1/documents/{id}` vô hiệu hóa ngay và xếp hàng dọn dữ liệu.
- `POST /v1/search` nhận `query`, `limit`, `document_ids` và `filters` tùy chọn (`document_ids`, `source_ids`, `media_types`, `departments`, `categories`, `tags`, `tags_match`, `effective_from`, `effective_to`) để pre-filter trong PostgreSQL trước khi chạy dense vector + BM25 trên Qdrant. `POST /v1/chat` và `POST /v1/chat/stream` nhận `question`, `conversation_id`, `document_ids` và `filters` tùy chọn. Phản hồi có `answered` hoặc `insufficient_evidence` cùng nguồn. Tải nội dung nguồn vẫn cần Bearer token còn hiệu lực.
- `GET /v1/agent/workflows` trả các workflow đã bật và schema đầu vào. `POST /v1/agent/runs` nhận `workflow_id` và `input`. Người có vai trò duyệt theo workflow trong cùng phạm vi dùng `POST /v1/approvals/{id}/decision` với `decision` và hash của đề xuất. Đọc trạng thái và kết quả qua `GET /v1/agent/runs/{id}`.
- Operator dùng `POST /v1/evaluations` với tên dataset đã cài đặt, rồi đọc kết quả ở `GET /v1/evaluations/{id}`.

Giả định v1 gồm một API replica, nhiều worker có thể lấy job bằng khóa hàng PostgreSQL, một nhà cung cấp LLM mỗi môi trường và bucket nội bộ. Redis, Kubernetes, bộ lập kế hoạch agent mở và routing nhiều provider là các hướng mở rộng khi có nhu cầu đo được.

Xem cấu hình dịch vụ production trong [docker-compose.prod.yml](../docker-compose.prod.yml) và [.env.prod.example](../.env.prod.example).
