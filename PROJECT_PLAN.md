# Ragent Enterprise AI Platform

> Bộ khung AI self-hosted cho doanh nghiệp, với RAG và AI Agent có thể chạy độc lập hoặc phối hợp.

## 1. Tổng quan dự án

Ragent giúp doanh nghiệp triển khai tìm kiếm, hỏi đáp có dẫn nguồn và tự động hóa nghiệp vụ trong hạ tầng của mình. Phiên bản đầu đặt mục tiêu một bản cài đặt cho mỗi doanh nghiệp. Doanh nghiệp cấu hình nguồn tài liệu, nhóm quyền, quy trình và hệ thống tích hợp qua các hợp đồng của nền tảng.

Lõi chung cung cấp xác thực, phân quyền, truy xuất, thực thi workflow, tích hợp mô hình và vận hành. Quy trình mua hàng và tạo ticket IT là hai workflow tham chiếu để kiểm chứng khả năng tái sử dụng.

## 2. Mục tiêu

- Hỏi đáp trên tài liệu nội bộ với trích dẫn nguồn có thể kiểm chứng.
- Tìm kiếm kết hợp semantic search và keyword search.
- Kết nối SSO doanh nghiệp và phân quyền theo tổ chức, nhóm và người dùng.
- Cung cấp ba cấu hình cài đặt gồm RAG, Agent và RAG kết hợp Agent.
- Tự động hóa nghiệp vụ bằng AI Agent có kiểm soát và phê duyệt của con người.
- Chạy mô hình nội bộ theo mặc định. Chỉ dùng endpoint ngoài khi chính sách triển khai cho phép đích và dữ liệu được gửi.
- Theo dõi chất lượng, latency, throughput, token usage và chi phí.
- Xây dựng quy trình kiểm thử, triển khai, rollback và vận hành hệ thống.

## 3. Đối tượng sử dụng

| Vai trò | Chức năng |
|---|---|
| Nhân viên | Hỏi đáp, tìm kiếm tài liệu, yêu cầu thực hiện nghiệp vụ |
| Người phê duyệt | Xem nội dung hành động, duyệt hoặc từ chối theo thẩm quyền |
| Quản trị viên | Cấu hình SSO, nhóm quyền, nguồn tài liệu, workflow và connector được phép |
| AI Engineer / Operator | Đánh giá chất lượng, benchmark, giám sát và vận hành |

## 4. Phạm vi chức năng

### 4.1. Document Ingestion

- Tiếp nhận PDF, DOCX, TXT; OCR cho tài liệu scan khi cần.
- Đồng bộ qua connector nguồn với ID và phiên bản tài liệu ổn định. Tiếp nhận cả thay đổi nội dung, thay đổi quyền và sự kiện xóa.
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

- Xác thực qua OIDC/JWT và ánh xạ nhóm từ nhà cung cấp danh tính doanh nghiệp. Dùng RBAC cho vai trò và ACL cho tài liệu.
- Server xác định phạm vi tổ chức và người dùng từ danh tính đã xác thực.
- Áp dụng bộ lọc quyền ở cả keyword search và vector search trước khi nội dung được đưa vào LLM.
- Kiểm tra lại quyền khi mở tài liệu, đọc lịch sử hoặc thực thi công cụ. Khi Agent gọi RAG, áp dụng cùng phạm vi quyền của người yêu cầu.
- Cô lập cache, lịch sử, index và log theo tenant; kiểm thử rò rỉ dữ liệu chéo tenant.

### 4.4. AI Agent Runtime

**Lõi Agent Runtime** quản lý registry workflow và công cụ, schema đầu vào và đầu ra, checkpoint, audit, timeout và ngân sách thực thi. Mỗi lần chạy gắn với một phiên bản workflow bất biến để tiếp tục đúng quy trình sau khi gián đoạn.

**Mô-đun nghiệp vụ** đăng ký các bước, quy tắc nghiệp vụ, nhóm duyệt và connector. Quản trị viên kích hoạt các workflow và công cụ được phép trong bản cài đặt. Runtime thực thi chính sách và kiểm tra quyền ở phía server.

- Phê duyệt theo từng hành động có tác động. Bản duyệt gắn với phiên bản workflow, nội dung hành động và thời hạn. Thay đổi nội dung yêu cầu duyệt lại. Kiểm tra lại quyền và hiệu lực ngay trước khi thực thi.
- Mỗi hành động ghi có khóa idempotency ổn định. Khi mất phản hồi, đối soát theo khóa hoặc mã từ hệ thống đích trước khi quyết định thử lại. Connector thiếu cơ chế đối soát đưa ca chưa rõ kết quả sang xử lý thủ công.
- Bản tham chiếu **mua hàng** kiểm tra tồn kho, lập đề xuất, xin duyệt và tạo đơn sandbox. Bản tham chiếu **ticket IT** xác thực yêu cầu và tạo ticket qua connector riêng. Cấu hình phối hợp cho phép tra cứu hướng dẫn IT theo quyền người yêu cầu trước khi lập ticket.

### 4.5. LLM Gateway & Model Serving

- Giao diện thống nhất cho mô hình chạy trong mạng doanh nghiệp. Hồ sơ endpoint khai báo nơi dữ liệu được xử lý, phiên bản mô hình và loại dữ liệu được phép gửi. Endpoint HTTP nội bộ thuộc phạm vi nội bộ.
- Streaming, rate limiting, timeout, retry và circuit breaker.
- Mặc định định tuyến đến mô hình nội bộ. Endpoint ngoài và fallback phải được phê duyệt rõ ràng theo đích và loại dữ liệu. Mô hình nội bộ lỗi thì trả trạng thái tạm thời không khả dụng hoặc chuyển sang mô hình nội bộ đã được duyệt.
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
    U["Người dùng và hệ thống nội bộ"] --> A
    SSO["SSO và nhóm quyền doanh nghiệp"] --> A
    SOURCE["Nguồn tài liệu và ACL"] --> I
    subgraph RAGENT["Ragent self-hosted"]
        A["Web / API và phân quyền"] --> R["RAG · truy xuất và trích dẫn"]
        A --> I["Ingestion · worker xử lý nền"]
        A --> W["Agent Runtime · workflow có phiên bản"]
        I --> INDEX[("Kho tài liệu · chỉ mục BM25 và vector")]
        R --> INDEX
        W -. Tra cứu tùy chọn theo quyền người yêu cầu .-> R
        I --> G["Model Gateway"]
        R --> G
        W --> G
        G --> M["Mô hình trong mạng doanh nghiệp"]
        W --> P[("PostgreSQL · trạng thái và audit")]
        W --> T["Chính sách · phê duyệt · connector"]
        A -.-> X["Metrics · logs · traces"]
        I -.-> X
        W -.-> X
    end
    T --> SYS["ERP · ITSM · API doanh nghiệp"]
```

Bắt đầu bằng modular monolith và worker xử lý nền. Cả ba cấu hình dùng chung codebase, xác thực, quản lý bí mật và quan sát vận hành. Mỗi cấu hình khởi động các dịch vụ theo mô-đun đã bật.

- **Chỉ RAG** bật ingestion, kho tài liệu, chỉ mục và API hỏi đáp.
- **Chỉ Agent** bật workflow, phê duyệt và connector. Cấu hình này chạy được khi kho tài liệu và các chỉ mục RAG chưa được cài.
- **RAG + Agent** bật cả hai. Agent gọi RAG qua công cụ chỉ đọc theo quyền hiện hành của người yêu cầu.

Mô-đun có thể được tách thành dịch vụ riêng khi đo được nhu cầu mở rộng, cách ly lỗi hoặc triển khai độc lập. Mô hình HA và số node được xác định theo SLO và yêu cầu phục hồi của doanh nghiệp.

## 6. Technology Stack đề xuất

| Thành phần | Công nghệ | Lý do |
|---|---|---|
| Backend | Python, FastAPI, Pydantic | API async, validation |
| RAG | LangChain | Kiểm soát retrieval và evaluation |
| Agent | LangGraph | Stateful workflow, checkpoint |
| Vector search | Qdrant | Metadata filtering, triển khai thuận tiện |
| Keyword search | OpenSearch | BM25 và full-text search |
| Embedding / reranker | BGE (bge-m3 / bge-reranker-v2-m3) | Benchmark trên dữ liệu tiếng Việt và tiếng Anh |
| Database | PostgreSQL | Metadata, ACL, workflow state |
| Queue | PostgreSQL | Dùng hàng đợi hiện có và đo tải trước khi tách |
| Object storage | Kho tương thích S3, SeaweedFS mặc định | Lưu tài liệu gốc trong phạm vi triển khai |
| LLM | Endpoint tương thích OpenAI trong mạng nội bộ, vLLM khi cấu hình GPU phù hợp | Chuẩn hóa hợp đồng gọi model và tách cấu hình theo môi trường |
| Observability | OpenTelemetry, Prometheus, Grafana | Tracing và metrics |
| Deployment | Docker Compose, GitHub Actions; Kubernetes ở giai đoạn mở rộng | Giảm độ phức tạp ban đầu |
| Testing | pytest, k6 | Unit, integration, load test |

Stack là đề xuất, không phải yêu cầu bắt buộc. Chọn model dựa trên chất lượng, giấy phép, tài nguyên và chi phí thực tế.

## 7. Luồng xử lý chính

### Document ingestion

Upload hoặc đồng bộ nguồn → xác định quyền → lưu file → enqueue → parse/OCR → chunk → embedding → index → cập nhật trạng thái. Chỉ công bố phiên bản mới khi các index cần thiết đã sẵn sàng. Đồng bộ ACL và xóa phải loại bỏ nội dung khỏi phạm vi truy xuất theo thời hạn thu hồi đã chốt.

### RAG query

Authenticate → xác định tenant và ACL → hybrid retrieval có lọc quyền → rerank → context assembly → LLM generation → kiểm tra citation → trả lời/streaming → ghi metrics.

### Agent execution

Xác thực đầu vào → chọn workflow đã đăng ký và ghim phiên bản → kiểm tra quyền từng công cụ → phê duyệt khi chính sách yêu cầu → kiểm tra lại quyền → thực thi và đối soát khi cần → checkpoint và audit.

## 8. Data model và API sơ bộ

### Hợp đồng mở rộng cần chốt trước khi viết code

- **Nguồn tri thức và ACL.** Connector trả ID và phiên bản tài liệu, nguồn, nội dung hoặc tham chiếu, quyền đọc và sự kiện xóa. Lõi ánh xạ quyền nguồn vào danh tính doanh nghiệp, kiểm tra lại quyền và lưu thông tin để truy ngược nguồn.
- **Workflow.** Mô-đun khai báo `workflow_id`, phiên bản, schema đầu vào và đầu ra, các bước và công cụ được phép. Bộ chạy quản lý trạng thái và checkpoint. Các bản đang chạy tiếp tục dùng phiên bản đã ghi trên run qua lần nâng cấp.
- **Công cụ nghiệp vụ.** Công cụ khai báo phiên bản, schema, quyền và loại thao tác đọc hoặc ghi. Với thao tác ghi, khai báo cách truyền khóa idempotency, cách kiểm tra trạng thái ở hệ thống đích và điều kiện chuyển sang xử lý thủ công. Connector nhận danh tính đã được cấp quyền và tham chiếu bí mật do nền tảng quản lý.

Dữ liệu mới gồm nguồn đồng bộ và trạng thái cursor, định nghĩa và phiên bản workflow, định nghĩa công cụ, từng bước hoặc hành động đã thực thi và quyết định duyệt tương ứng. `agent_runs` tham chiếu workflow đã ghim. `approvals` tham chiếu hành động và hash của nội dung duyệt. Dữ liệu mua hàng hiện có được ánh xạ tới phiên bản workflow tham chiếu khi lập migration.

| Method | Endpoint | Mục đích |
|---|---|---|
| POST | `/v1/documents` | Upload tài liệu |
| GET | `/v1/documents/{id}/status` | Trạng thái ingestion |
| DELETE | `/v1/documents/{id}` | Xóa tài liệu theo quyền |
| POST | `/v1/chat` | Hỏi đáp RAG |
| POST | `/v1/search` | Tìm kiếm tài liệu |
| POST | `/v1/agent/runs` | Khởi tạo workflow đang được phép qua `workflow_id` và `input`. Server ghi nhận phiên bản thực thi |
| GET | `/v1/agent/runs/{id}` | Theo dõi workflow |
| POST | `/v1/approvals/{id}/decision` | Phê duyệt hoặc từ chối |
| POST | `/v1/evaluations` | Chạy evaluation (quyền operator) |

## 9. Non-functional requirements và tiêu chí đánh giá

Các con số dưới đây là **mục tiêu thử nghiệm đề xuất**. Trước khi pilot, thống nhất SLO cho từng cấu hình triển khai dựa trên phần cứng, mô hình, corpus, tải đồng thời và yêu cầu của doanh nghiệp.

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

Báo cáo benchmark ghi model, phần cứng, dataset, context length, tải đồng thời, cache state, thời lượng và tỷ lệ lỗi. Đo riêng retrieval, độ trễ đầu cuối và TTFT. Tập đánh giá pilot gồm câu có nguồn, câu thiếu bằng chứng, quyền truy cập khác nhau và ca workflow lỗi hoặc bị từ chối.

Benchmark bản demo ghi nhận p95 đầu cuối của `/v1/search` lần lượt 309 ms, 937 ms và 1,94 giây ở tải 10, 25 và 50 người dùng đồng thời trên 25 tài liệu. Đây là số đo của cấu hình demo với embedding giả lập. Chạy lại với ứng dụng, mô hình thật và dữ liệu đại diện để nghiệm thu pilot. [Kết quả kiểm chứng bản demo](docs/case-study.md)

## 10. Security và reliability

- Xem tài liệu và kết quả công cụ là dữ liệu đầu vào chưa tin cậy. Kiểm thử prompt injection, đặc biệt khi Agent có thể vừa đọc tài liệu vừa đề xuất thao tác ghi.
- Giới hạn công cụ theo workflow và quyền người dùng. Kiểm tra schema và quyền ở server, dùng credential có quyền tối thiểu tại hệ thống đích. Khi xác thực hoặc quyết định quyền lỗi, từ chối tác vụ chịu ảnh hưởng.
- Dùng TLS, quản lý và luân chuyển bí mật, giới hạn kích thước tệp, rate limit và ngân sách thực thi. Tách audit khỏi log chẩn đoán và che dữ liệu nhạy cảm.
- Mặc định chặn egress ngoài mạng doanh nghiệp. Chỉ cho phép đích đã duyệt. Gói cài đặt có phiên bản image, mô hình, checksum và tài liệu cập nhật. Xác nhận nhu cầu air-gap của pilot trước khi chốt cách phân phối.
- Chốt RPO (mức mất dữ liệu tối đa) và RTO (thời gian phục hồi tối đa). Diễn tập sao lưu, phục hồi kho dữ liệu, dựng lại chỉ mục và nâng cấp hoặc rollback khi còn workflow đang chạy.
- Kiểm thử quyền bị thu hồi giữa các bước, tài liệu bị xóa khỏi nguồn, phê duyệt hết hạn hoặc bị từ chối, worker dừng đột ngột, model hoặc index lỗi và mất phản hồi sau khi hệ thống đích nhận lệnh. Ghi bằng chứng và kết quả đối soát cho từng ca.

Tham khảo [OWASP về quyền thực thi của Agent](https://genai.owasp.org/llm2026/llm032026-excessive-agency/) và [NIST AI RMF cho GenAI](https://doi.org/10.6028/NIST.AI.600-1).

## 11. Roadmap 12 tuần

Thứ tự dưới đây là kế hoạch tham chiếu cho giai đoạn sau demo. Nghiệm thu theo từng mốc.

| Tuần | Công việc | Bằng chứng nghiệm thu |
|---|---|---|
| 1 | Chốt ba hợp đồng mở rộng ở §8, ranh giới dữ liệu, hồ sơ cài đặt, SLO và phương án chuyển từ demo | ADR, hợp đồng API và các kịch bản chấp nhận trước khi viết code |
| 2–3 | Tích hợp IdP doanh nghiệp và mô hình nội bộ, tách cấu hình demo và pilot | Cài đặt có phiên bản, ánh xạ nhóm quyền và kiểm chứng egress |
| 4–5 | Hoàn thiện RAG độc lập, đồng bộ thay đổi ACL và xóa tài liệu | Cấu hình RAG khởi động độc lập. Đo truy xuất và trích dẫn với dữ liệu đại diện |
| 6–7 | Đưa mua hàng vào registry, thêm tool executor và phê duyệt theo hành động | Cấu hình chỉ Agent khởi động độc lập. Kiểm chứng resume, retry và đối soát |
| 8–9 | Thêm workflow ticket IT và tra cứu có ACL trong cấu hình phối hợp | Cả hai workflow chạy qua cùng hợp đồng và runtime. Tra cứu từ Agent giữ nguyên quyền người yêu cầu |
| 10–11 | Load test, kiểm thử bảo mật, thiết lập cảnh báo, diễn tập phục hồi và nâng cấp | Kết quả SLO, RPO/RTO, restore và rollback trên hạ tầng pilot |
| 12 | Nghiệm thu pilot và đóng gói bản phát hành on-prem | Gói cài đặt, tài liệu vận hành, hạn chế đã biết và quyết định phát hành |

## 12. Cấu trúc repository đề xuất

```text
ragent/
├── apps/web/
├── ragent/                  # API, worker và các mô-đun lõi
│   ├── workflows/          # Mua hàng và ticket IT tham chiếu
│   └── connectors/         # Adapter nguồn tri thức và hệ thống nghiệp vụ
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

- Gói cài đặt có phiên bản cho ba cấu hình. Kèm hướng dẫn tích hợp IdP, mô hình nội bộ, nguồn tài liệu và công cụ nghiệp vụ.
- Kiểm chứng cài đặt và smoke test theo từng cấu hình. Cấu hình phối hợp kiểm tra Agent tra cứu có ACL và tiếp tục qua bước duyệt.
- Tài liệu kiến trúc, data model, API, ba hợp đồng mở rộng và hướng dẫn đăng ký workflow thứ hai qua cùng registry.
- Evaluation report có baseline, experiment và phân tích failure cases.
- Benchmark report có latency, throughput, quality và cost.
- CI/CD, automated tests, security tests và load tests có kết quả lưu lại.
- Dashboard, runbook, kết quả diễn tập rollback/restore và biên bản đo RPO/RTO.
- Engineering case study giải thích vấn đề, lựa chọn, trade-off, kết quả và giới hạn còn tồn tại.

Bản cài đặt pilot được nghiệm thu khi các ca thu hồi quyền, phê duyệt, chống trùng và đối soát đều qua. SLO và RPO/RTO phải đạt trên cấu hình và tải đã thống nhất, có người phụ trách vận hành tiếp nhận và xác nhận.

## 14. Các vấn đề kỹ thuật cần chứng minh

- Vì sao chọn Qdrant thay vì Milvus hoặc pgvector? Khi nào cần đổi?
- Làm thế nào mở rộng từ 100.000 lên 10 triệu tài liệu mà vẫn bảo đảm ACL?
- Làm thế nào chứng minh hybrid search và reranking tốt hơn baseline?
- Xử lý LLM API outage, GPU OOM và latency tăng đột biến ra sao?
- Làm thế nào tránh duplicate side effects khi agent crash sau tool execution?
- Điều tra chi phí inference tăng gấp đôi như thế nào?
- Khi nào cần microservices, Kubernetes hoặc distributed inference?

## 15. Phạm vi bản demo và bản cài đặt đầu tiên

Bản demo hiện tại dùng Docker Compose, dữ liệu tổng hợp, mô hình giả lập cho hỏi đáp và sandbox mua hàng. Xem [kiến trúc bản demo](docs/architecture.md) và [kết quả kiểm chứng](docs/case-study.md).

Bản cài đặt đầu tiên hướng tới pilot trong hạ tầng của một doanh nghiệp. Phạm vi gồm mô hình thật chạy trong mạng nội bộ, IdP doanh nghiệp, ba cấu hình triển khai, một nguồn tài liệu đại diện và hai workflow tham chiếu. Doanh nghiệp phê duyệt dữ liệu và quyền truy cập trước khi đưa vào pilot. Quy mô HA, Kubernetes và yêu cầu air-gap được quyết định theo điều kiện triển khai và SLO đã chốt.
