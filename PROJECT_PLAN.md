# Enterprise AI Platform

> Nền tảng AI nội bộ doanh nghiệp tích hợp RAG, AI Agent, LLM Serving, Evaluation và Observability theo định hướng production-ready.

## 1. Tổng quan dự án

Enterprise AI Platform giúp doanh nghiệp khai thác tri thức nội bộ, tìm kiếm tài liệu, hỏi đáp có dẫn nguồn và tự động hóa quy trình nghiệp vụ bằng AI. Hệ thống được thiết kế để mở rộng, bảo mật dữ liệu, kiểm soát chi phí và đánh giá chất lượng một cách liên tục.

Dự án đồng thời là một portfolio kỹ thuật hướng tới năng lực Senior AI Engineer: thiết kế kiến trúc, triển khai production, tối ưu inference, xử lý sự cố, đánh giá chất lượng và giải thích các trade-off kỹ thuật.

## 2. Mục tiêu

- Hỏi đáp trên tài liệu nội bộ với trích dẫn nguồn có thể kiểm chứng.
- Tìm kiếm kết hợp semantic search và keyword search.
- Phân quyền theo tổ chức, phòng ban và người dùng; cô lập dữ liệu giữa các tenant.
- Tự động hóa nghiệp vụ bằng AI Agent có kiểm soát và phê duyệt của con người.
- Hỗ trợ LLM API và mô hình self-hosted.
- Theo dõi chất lượng, latency, throughput, token usage và chi phí.
- Xây dựng quy trình kiểm thử, triển khai, rollback và vận hành hệ thống.

## 3. Đối tượng sử dụng

| Vai trò | Chức năng |
|---|---|
| Nhân viên | Hỏi đáp, tìm kiếm tài liệu, yêu cầu thực hiện nghiệp vụ |
| Quản lý | Phê duyệt hành động, theo dõi quy trình |
| Quản trị viên | Quản lý tenant, người dùng, quyền truy cập, nguồn tài liệu |
| AI Engineer / Operator | Đánh giá chất lượng, benchmark, giám sát và vận hành |

## 4. Phạm vi chức năng

### 4.1. Document Ingestion

- Tiếp nhận PDF, DOCX, TXT; OCR cho tài liệu scan khi cần.
- Trích xuất nội dung, metadata, số trang và cấu trúc tài liệu.
- Chunking, embedding, indexing bất đồng bộ.
- Deduplication, document versioning, incremental indexing và xóa dữ liệu khỏi index.
- Theo dõi trạng thái xử lý; retry các tác vụ lỗi.

### 4.2. Hybrid RAG Engine

- Query rewriting khi cần thiết.
- Kết hợp BM25 và vector search, hợp nhất kết quả bằng Reciprocal Rank Fusion (RRF) hoặc phương pháp được benchmark.
- Reranking, context selection và token budget management.
- Sinh câu trả lời kèm nguồn tài liệu và số trang nếu có.
- Từ chối trả lời khi không có đủ bằng chứng.
- Lưu lịch sử hội thoại theo phạm vi quyền truy cập.

### 4.3. Authentication, ACL và Multi-tenancy

- Xác thực qua OIDC/JWT; RBAC cho vai trò và ACL cho tài liệu.
- Tenant ID lấy từ danh tính đã xác thực, không tin giá trị tùy ý từ client.
- Áp dụng bộ lọc quyền ở cả keyword search và vector search trước khi nội dung được đưa vào LLM.
- Kiểm tra lại quyền khi mở tài liệu hoặc thực thi công cụ.
- Cô lập cache, lịch sử, index và log theo tenant; kiểm thử rò rỉ dữ liệu chéo tenant.

### 4.4. AI Agent Runtime

- Tool calling với schema và validation rõ ràng.
- Workflow có trạng thái, checkpoint bền vững và khả năng khôi phục sau lỗi.
- Timeout, retry có giới hạn, execution budget và giới hạn số bước.
- Idempotency key cho thao tác thay đổi dữ liệu; đối soát khi kết quả thực thi không rõ ràng.
- Human-in-the-loop cho hành động nhạy cảm; audit log cho mỗi lần thực thi.

**Use case mẫu:** tạo yêu cầu mua hàng → kiểm tra thông tin → kiểm tra tồn kho → lập đề xuất → quản lý phê duyệt → thực thi qua API nghiệp vụ giả lập → báo cáo kết quả.

### 4.5. LLM Gateway & Model Serving

- Giao diện thống nhất cho LLM API và mô hình self-hosted.
- Streaming, rate limiting, timeout, retry và circuit breaker.
- Model routing và fallback theo chính sách bảo mật, chất lượng và chi phí.
- Triển khai vLLM khi có GPU; thử nghiệm continuous batching, prefix caching và quantization.
- Benchmark TTFT, TPOT, tokens/s, GPU utilization và VRAM.

### 4.6. Evaluation Platform

- Golden dataset gồm câu hỏi, đáp án tham chiếu, tài liệu liên quan và trường hợp không đủ bằng chứng.
- Retrieval evaluation: Recall@K, MRR, nDCG.
- Generation evaluation: faithfulness, answer relevance, citation accuracy; kiểm tra thủ công một tập mẫu.
- So sánh chunking, embedding, hybrid search, reranker và LLM.
- Versioning dataset/configuration; regression test trước khi phát hành.

### 4.7. Observability & Operations

- Distributed tracing cho ingestion, retrieval, reranking, generation và tool execution.
- Dashboard latency p50/p95/p99, error rate, throughput, token usage và cost.
- Alert cho lỗi, queue backlog, GPU OOM và chất lượng suy giảm.
- Structured logging có redaction dữ liệu nhạy cảm.
- CI/CD, integration test, load test, deployment và rollback.

## 5. Kiến trúc tổng thể

```mermaid
flowchart TD
    U[Web Client] --> A[API Gateway / Auth]
    A --> B[AI Application API]
    B --> R[RAG Engine]
    B --> W[Agent Runtime]
    B --> I[Ingestion API]
    I --> Q[Task Queue]
    Q --> D[Document Workers]
    D --> O[Object Storage]
    D --> V[Vector Index]
    D --> S[Keyword Index]
    R --> V
    R --> S
    R --> K[Reranker]
    K --> G[LLM Gateway]
    W --> G
    W --> T[Business Tools / Approval]
    G --> L[External LLM API]
    G --> M[vLLM / GPU Serving]
    B --> P[PostgreSQL]
    W --> P
    B --> C[Redis]
    B -.-> X[Observability]
    W -.-> X
    G -.-> X
    D -.-> X
    E[Evaluation Pipeline] --> B
```

Bắt đầu bằng modular monolith cho application API và worker riêng cho ingestion. Chỉ tách thêm service khi có nhu cầu scaling, isolation hoặc deployment độc lập được chứng minh bằng số liệu.

## 6. Technology Stack đề xuất

| Thành phần | Công nghệ | Lý do |
|---|---|---|
| Backend | Python, FastAPI, Pydantic | API async, validation |
| RAG | LlamaIndex hoặc pipeline Python tự xây | Kiểm soát retrieval và evaluation |
| Agent | LangGraph | Stateful workflow, checkpoint |
| Vector search | Qdrant | Metadata filtering, triển khai thuận tiện |
| Keyword search | OpenSearch | BM25 và full-text search |
| Embedding / reranker | BGE hoặc multilingual model phù hợp | Benchmark trên dữ liệu tiếng Việt và tiếng Anh |
| Database | PostgreSQL | Metadata, ACL, workflow state |
| Cache / queue | Redis, Celery | Cache và xử lý tác vụ nền |
| Object storage | MinIO hoặc S3 | Lưu tài liệu gốc |
| LLM | API provider hoặc Qwen/Llama qua vLLM | Linh hoạt giữa API và self-hosted |
| Observability | OpenTelemetry, Prometheus, Grafana | Tracing và metrics |
| Deployment | Docker Compose, GitHub Actions; Kubernetes ở giai đoạn mở rộng | Giảm độ phức tạp ban đầu |
| Testing | pytest, Locust hoặc k6 | Unit, integration, load test |

Stack là đề xuất, không phải yêu cầu bắt buộc. Chọn model dựa trên chất lượng, giấy phép, tài nguyên và chi phí thực tế.

## 7. Luồng xử lý chính

### Document ingestion

Upload → xác thực quyền → lưu file → enqueue → parse/OCR → chunk → embedding → index → cập nhật trạng thái. Chỉ công bố phiên bản tài liệu mới khi các index cần thiết đã sẵn sàng; retry không được tạo bản ghi trùng.

### RAG query

Authenticate → xác định tenant và ACL → hybrid retrieval có lọc quyền → rerank → context assembly → LLM generation → kiểm tra citation → trả lời/streaming → ghi metrics.

### Agent execution

Validate request → tạo workflow state → lập kế hoạch có giới hạn → kiểm tra quyền tool → phê duyệt nếu cần → thực thi idempotent → checkpoint → trả kết quả và audit log.

## 8. Data model và API sơ bộ

Các entity chính: `tenants`, `users`, `roles`, `documents`, `document_versions`, `document_acl`, `chunks`, `ingestion_jobs`, `conversations`, `messages`, `agent_runs`, `tool_executions`, `approvals`, `evaluation_runs`.

| Method | Endpoint | Mục đích |
|---|---|---|
| POST | `/v1/documents` | Upload tài liệu |
| GET | `/v1/documents/{id}/status` | Trạng thái ingestion |
| DELETE | `/v1/documents/{id}` | Xóa tài liệu theo quyền |
| POST | `/v1/chat` | Hỏi đáp RAG |
| POST | `/v1/search` | Tìm kiếm tài liệu |
| POST | `/v1/agent/runs` | Khởi tạo workflow |
| GET | `/v1/agent/runs/{id}` | Theo dõi workflow |
| POST | `/v1/approvals/{id}/decision` | Phê duyệt hoặc từ chối |
| POST | `/v1/evaluations` | Chạy evaluation (quyền operator) |

## 9. Non-functional requirements và tiêu chí đánh giá

Các con số dưới đây là **mục tiêu thử nghiệm đề xuất**, chưa phải kết quả đo hay SLA cam kết. Điều chỉnh sau khi có baseline và cấu hình phần cứng.

| Chỉ số | Mục tiêu ban đầu |
|---|---|
| Dataset | 100–200 câu hỏi đánh giá có nhãn |
| Quy mô dữ liệu | 10.000 tài liệu hoặc 100.000 chunks; mở rộng benchmark theo tài nguyên |
| Recall@10 | ≥ 85% trên golden dataset |
| Citation accuracy | ≥ 90% trên tập đánh giá |
| Retrieval latency p95 | ≤ 500 ms ở tải mục tiêu đã công bố |
| TTFT p95 | ≤ 3 giây ở cấu hình model và tải đã công bố |
| Load test | 10–50 concurrent users, tăng dần để tìm saturation point |
| ACL leakage | 0 trường hợp trong bộ kiểm thử bảo mật |
| Duplicate side effects | 0 trong các kịch bản retry/recovery đã kiểm thử |
| Cost | Đo chi phí mỗi truy vấn và mỗi 1 triệu token; so sánh với baseline |

Báo cáo benchmark phải ghi rõ model, hardware, dataset, context length, concurrency, cache state, thời lượng test và error rate. Quy mô hàng triệu tài liệu là mục tiêu thiết kế mở rộng, không mặc định đã đạt được.

## 10. Security và reliability

- Xem tài liệu và tool output là dữ liệu không đáng tin cậy; kiểm thử indirect prompt injection.
- Không cấp quyền thực thi tùy ý cho LLM; tool allowlist, schema validation và authorization phía server.
- Secrets management, TLS, giới hạn kích thước file và rate limiting.
- Không gửi dữ liệu nhạy cảm sang model provider ngoài nếu chính sách tenant không cho phép.
- Backup/restore, dead-letter queue, retry có backoff và jitter.
- Kiểm thử worker crash, provider outage, GPU OOM, index failure, quyền bị thu hồi và phê duyệt bị từ chối.

## 11. Roadmap 12 tuần

| Tuần | Công việc | Deliverable |
|---|---|---|
| 1 | Requirements, architecture, database, ADR | Architecture document |
| 2 | Ingestion, parsing, chunking, queue | Ingestion pipeline |
| 3 | Embedding, vector search, BM25 | RAG v1 |
| 4 | Reranking, query rewriting, citation | RAG v2 + baseline |
| 5 | Authentication, ACL, multi-tenancy | Secure RAG + security tests |
| 6 | Golden dataset, evaluation, regression | Evaluation report |
| 7 | Agent workflow, tool calling | Agent demo |
| 8 | Checkpoint, retry, idempotency, approval | Recovery tests |
| 9 | LLM gateway, serving, caching, benchmark | Inference report |
| 10 | Tracing, metrics, cost dashboard | Observability dashboard |
| 11 | CI/CD, deployment, load test | Deployable release |
| 12 | Security test, benchmark tổng hợp, documentation | Portfolio release |

## 12. Cấu trúc repository đề xuất

```text
ragent/
├── apps/api/
├── apps/web/
├── workers/ingestion/
├── packages/rag/
├── packages/agent/
├── packages/llm_gateway/
├── packages/security/
├── evaluation/
├── benchmarks/
├── tests/
├── infra/
├── docs/adr/
├── .github/workflows/
├── docker-compose.yml
├── .env.example
└── README.md
```

## 13. Deliverables và Definition of Done

- Source code có README, hướng dẫn chạy local và cấu hình mẫu không chứa secret.
- Demo end-to-end: upload → index → hỏi đáp có nguồn → agent workflow có phê duyệt.
- Architecture document, data model, API specification và ADR cho quyết định quan trọng.
- Evaluation report có baseline, experiment và phân tích failure cases.
- Benchmark report có latency, throughput, quality và cost.
- CI/CD, automated tests, security tests và load tests có kết quả lưu lại.
- Dashboard, runbook xử lý sự cố và hướng dẫn rollback/restore.
- Engineering case study giải thích vấn đề, lựa chọn, trade-off, kết quả và giới hạn còn tồn tại.

## 14. Các vấn đề kỹ thuật cần chứng minh

- Vì sao chọn Qdrant thay vì Milvus hoặc pgvector? Khi nào cần đổi?
- Làm thế nào mở rộng từ 100.000 lên 10 triệu tài liệu mà vẫn bảo đảm ACL?
- Làm thế nào chứng minh hybrid search và reranking tốt hơn baseline?
- Xử lý LLM API outage, GPU OOM và latency tăng đột biến ra sao?
- Làm thế nào tránh duplicate side effects khi agent crash sau tool execution?
- Điều tra chi phí inference tăng gấp đôi như thế nào?
- Khi nào cần microservices, Kubernetes hoặc distributed inference?

## 15. Phạm vi MVP và giới hạn

MVP ưu tiên ingestion, secure hybrid RAG, citation, evaluation và một workflow agent có phê duyệt. Dùng dữ liệu công khai hoặc giả lập, API nghiệp vụ sandbox và Docker Compose. Không cần GPU riêng để bắt đầu; self-hosted inference và Kubernetes là giai đoạn mở rộng tùy ngân sách. Không sử dụng dữ liệu doanh nghiệp thật khi chưa có quyền và biện pháp bảo vệ phù hợp.

Thành công của dự án được đánh giá bằng chất lượng kỹ thuật có thể kiểm chứng, không phải số lượng công nghệ tích hợp. Đây là dự án thực hành theo định hướng production-ready, chưa phải hệ thống đã được chứng nhận hoặc vận hành production thực tế.
