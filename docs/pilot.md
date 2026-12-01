# Cài đặt và kiểm thử pilot on-prem

Dùng [PROJECT_PLAN.md](../PROJECT_PLAN.md) để theo dõi phạm vi và điều kiện nghiệm thu. Mỗi chặng lưu cấu hình đã sử dụng, kết quả kiểm thử và các mục còn chờ xác nhận.

## 1. Hợp đồng và baseline

- **Nguồn tri thức.** Đồng bộ một snapshot hoàn chỉnh có số `revision` tăng dần. Mỗi mục có ID ổn định, đường dẫn tương đối và ACL. Mục vắng mặt trong snapshot mới được thu hồi và xếp hàng xóa. Thay đổi ACL có hiệu lực khi giao dịch đồng bộ commit. File và ACL chỉnh qua manifest nguồn.
- **Workflow.** `GET /v1/agent/workflows` trả danh sách đã bật, phiên bản và schema đầu vào. `POST /v1/agent/runs` nhận `{"workflow_id":"it-ticket","input":{"request":"VPN không kết nối"}}`. Mỗi run ghim phiên bản lúc tạo. Request cũ dạng `{"request":"Mua 2 máy LAP-100"}` ánh xạ tới workflow mua hàng. Migration `0002` gắn các run cũ với `purchase@1` và giữ khóa checkpoint.
- **Công cụ.** Mỗi workflow tham chiếu khai báo schema đầu vào, công cụ ghi và vai trò duyệt. Hai workflow hiện hỗ trợ một hành động ghi đã duyệt mỗi run. Hành động dùng khóa idempotency ổn định gắn với run, hash payload và phiên bản công cụ. Connector sandbox đọc lại receipt theo khóa này trước khi thử ghi. Khi hết retry mà chưa xác định kết quả, run chuyển sang `needs_reconciliation`.
- **Kiểm thử nền.** Chạy `uv run --locked --extra test pytest -m 'not services'` và bộ smoke test Compose trong README. Chốt RPO, RTO, tải mục tiêu và ngưỡng theo endpoint với người vận hành trước khi đánh giá pilot.

## 2. SSO, model thật và cấu hình SSH

Sao chép [.env.pilot.example](../.env.pilot.example) thành `.env.pilot`. Đặt mật khẩu PostgreSQL dạng URL-safe, credential S3 và sandbox riêng theo profile. Đặt `GRAFANA_ADMIN_PASSWORD` riêng khi bật profile `observe`. Cấp quyền đọc tệp cấu hình và secret cho tiến trình triển khai. Dùng IdP HTTPS với RS256, audience API, group claim có giá trị khớp `OIDC_GROUP_BINDINGS` và client trình duyệt có redirect URI và CORS cho origin pilot.

- Đặt `VLLM_SSH_HOST`, `VLLM_SSH_USER` và cổng. Cấp khóa xác thực riêng cho dịch vụ và file `known_hosts` đã kiểm chứng ngoài băng. Tài khoản SSH cần quyền local port forwarding đến đúng `127.0.0.1:VLLM_REMOTE_PORT` trên máy chủ model và chỉ quyền cần cho việc chuyển tiếp. Compose mount hai file SSH dưới dạng secret. Tunnel nằm trên mạng inference riêng và chỉ API cùng worker truy cập được.
- Model Gateway trỏ tới `http://llm-tunnel:18000/v1`. Đặt `LLM_MODEL` bằng ID vLLM công bố qua `/v1/models`; mặc định là `Qwen/Qwen3.5-9B`. Cấu hình API key nếu endpoint yêu cầu. Gateway tắt thinking cho đầu ra JSON có cấu trúc. Lỗi tunnel đi qua timeout và circuit breaker của gateway.
- Trên môi trường pilot, đội vận hành áp dụng allowlist egress ở firewall hoặc hạ tầng container cho IdP, SSH và các endpoint nội bộ đã duyệt. Dùng reverse proxy TLS trước cổng web loopback. Giữ kho dữ liệu, chỉ mục và metrics trong mạng vận hành. Xác nhận phạm vi dữ liệu được phép gửi đến máy chủ vLLM trước khi dùng dữ liệu thật.
- Đặt artifact từ revision đã phê duyệt vào `RAGENT_MODEL_DIR/bge-m3` cho profile có RAG. Đặt `EMBEDDING_MODEL_REVISION` đúng với artifact và lưu SHA-256 của artifact trong hồ sơ phát hành. Có thể đặt reranker tại `RAGENT_MODEL_DIR/bge-reranker-v2-m3`, cấu hình `RERANKER_MODEL=/models/bge-reranker-v2-m3` và `RERANKER_REVISION` để so sánh. Chỉ bật `ENABLE_RERANKER=true` sau khi đạt mục tiêu chất lượng và độ trễ.

Dùng một Compose project mới cho mỗi cấu hình khi kiểm chứng cài đặt độc lập. Profile `rag` dùng Qdrant cho dense và BM25. Profile `agent` dùng sandbox. Profile `combined` dùng cả Qdrant và sandbox. Profile `observe` bật Prometheus, Grafana và Jaeger.

```sh
sh infra/pilot.sh combined --profile observe up -d --build --wait
sh infra/pilot.sh combined --profile observe exec -T api python -m ragent.model_probe
```

Model probe kiểm tra đúng ID mô hình, JSON và streaming bằng một yêu cầu tổng hợp. Để kiểm tra mất kết nối, dừng tunnel trong môi trường test, gọi chat trên một tài liệu có nguồn và xác nhận phản hồi 503. Khởi động tunnel và probe lại sau khi circuit breaker hết thời gian chờ.

Tạo manifest danh tính ngoài repo, ví dụ:

```json
{
  "tenant_id": "b2b2b2b2-0000-4000-8000-000000000001",
  "tenant_name": "Pilot",
  "members": [
    {"subject": "oidc-subject-of-admin", "department": "ops", "role": "admin"}
  ]
}
```

```sh
sh infra/pilot.sh combined run --rm --no-deps \
  -v /absolute/path/to/identities.json:/inputs/identities.json:ro api \
  python -m ragent.bootstrap sync-identities --manifest /inputs/identities.json
```

Dùng snapshot do người quản trị kiểm soát khi thay đổi tài khoản. Snapshot mới vô hiệu hóa các subject đã bị bỏ. Từng request pilot cần cả membership còn hiệu lực trong DB và nhóm hợp lệ trong token. Worker còn kiểm tra lại membership đã đồng bộ khi thực thi hành động.

## 3. RAG và Agent

- **Chỉ RAG.** Sau khi cài đặt, đồng bộ một thư mục read-only. Manifest mẫu `{"revision":1,"entries":[{"id":"vpn","path":"vpn-guide.pdf","departments":["ops"]}]}`. Thay đổi ACL bằng revision tiếp theo và dùng revision mới với mục đã bỏ để kiểm tra xóa. Giữ snapshot trước đó để đối chiếu.
- **Chỉ Agent.** Tạo yêu cầu mua hàng, đọc đề xuất và duyệt từ một tài khoản được phép. Kiểm tra ca duyệt hết hạn, thu hồi quyền trước khi chạy, restart worker khi đang chờ duyệt và đối soát receipt sau mất phản hồi.
- **Phối hợp.** Tạo ticket IT từ tài khoản có hướng dẫn VPN. Người yêu cầu nhìn thấy tham chiếu nguồn theo ACL hiện tại. Approver nhìn thấy đề xuất để duyệt. Connector ticket nhận nội dung yêu cầu đã duyệt. Thu hồi ACL rồi kiểm tra tham chiếu biến mất.

```sh
sh infra/pilot.sh rag run --rm --no-deps \
  -v /absolute/path/to/knowledge:/inputs:ro worker \
  python -m ragent.source_sync --source it-policy --root /inputs \
  --manifest /inputs/manifest.json --tenant TENANT_UUID --owner ADMIN_MEMBER_UUID
```

Đổi embedding bằng tên index mới và reindex từ file gốc. Thử read và citation trên index mới trước khi chuyển traffic. Dữ liệu evaluation pilot có thể mount read-only và chạy `python -m evaluation.run --operator-id OPERATOR_MEMBER_UUID --dataset /inputs/golden.json --split test` trong worker. Báo cáo lưu riêng BM25, vector, hybrid và hybrid có reranker.

## 4. Tải, phục hồi và phát hành

- **Tải.** Chuẩn bị file JSON chứa token của các danh tính test khác nhau, mỗi token một người dùng ảo. Dùng `benchmarks/k6/pilot.js` với tải 10, 25 và 50, riêng cho `search`, `chat` và `workflows` tùy profile. Chỉ chạy với dữ liệu được phê duyệt. Dùng ngưỡng p95 và tỷ lệ lỗi đã chốt theo endpoint. Đo retrieval và TTFT từ Prometheus vì ngưỡng k6 đo HTTP đầu cuối. Lưu cả cấu hình server, corpus, cache và kết quả theo tải.
- **Phục hồi.** Chụp bản sao PostgreSQL và kho object nhất quán ở một cửa sổ bảo trì. Dựng môi trường riêng, khôi phục dữ liệu, reindex từ file gốc, kiểm tra quyền nguồn và một workflow đang chờ. Đo số dữ liệu mất và thời gian phục hồi. Với migration `0002`, lưu snapshot trước nâng cấp. Sau khi phát sinh workflow mới hoặc nguồn được quản lý, rollback schema dùng snapshot đã kiểm chứng.
- **Phát hành.** CI tạo báo cáo và kiểm tra demo bằng pytest. Tag phát hành đóng gói image web, backend pilot và SSH tunnel. Trên pilot đặt `RAGENT_WEB_IMAGE`, `RAGENT_IMAGE` và `RAGENT_TUNNEL_IMAGE` theo tag hoặc digest đã kiểm chứng rồi chạy `sh infra/pilot.sh combined --profile observe up -d --no-build --wait`. Giữ manifest image và model, cấu hình thử nghiệm, dashboard, hướng dẫn xử lý sự cố và quyết định phát hành cùng hồ sơ nghiệm thu.

```sh
RAGENT_BASE_URL=https://ragent.example.internal \
RAGENT_TOKEN_FILE=/absolute/path/to/approved-test-tokens.json \
RAGENT_LOAD_OPERATION=search RAGENT_VUS=10 \
RAGENT_P95_MS=750 RAGENT_MAX_ERROR_RATE=0.01 \
k6 run --summary-export artifacts/pilot-search-10.json benchmarks/k6/pilot.js
```

Ngưỡng HTTP trong ví dụ chỉ minh họa cú pháp. Dùng ngưỡng đã chốt của doanh nghiệp khi lưu báo cáo nghiệm thu.

## Kết quả kiểm thử cục bộ trước khi chuyển BM25 sang Qdrant

- **Hợp đồng và nâng cấp.** 29 ca pytest qua, gồm 4 ca trên Compose với PostgreSQL, Keycloak, SeaweedFS, Qdrant và OpenSearch. Bao gồm migration 0002 với run và receipt cũ, đổi ACL, thu hồi quyền, duyệt đồng thời và tạo ticket sau duyệt. Báo cáo `artifacts/on-prem-complete-tests.xml`.
- **Cấu hình và SSH.** Ba profile `rag`, `agent` và `combined` khởi động trong các Compose project riêng với endpoint model giả lập. Image tunnel mở được `/v1/models` trên loopback của máy SSH bằng khóa dịch vụ và kiểm tra host key. Báo cáo `artifacts/on-prem-ssh-smoke.json` và `artifacts/on-prem-*-profile.log`.
- **Truy xuất.** BGE-M3 nạp offline trên CPU và dựng chỉ mục riêng cho 24 tài liệu demo. Trên 32 câu có nguồn trong tập test, Recall@10 của vector tăng từ 93,75% với embedding giả lập lên 100% với BGE-M3. BM25 và hybrid đạt 100% ở cả hai lần chạy trên tập tổng hợp này. Báo cáo `artifacts/on-prem-evaluation-fake.json` và `artifacts/on-prem-evaluation-bge.json`.
- **Tải và observability.** Smoke test k6 với một người dùng demo qua endpoint danh sách workflow. Prometheus lấy metrics từ API và worker, Jaeger nhận trace API và Grafana phản hồi health check. Báo cáo `artifacts/on-prem-k6-smoke.log` và `artifacts/on-prem-observe.json`.
- **Phục hồi.** Khôi phục PostgreSQL và SeaweedFS thử nghiệm, dựng lại chỉ mục cho 24 tài liệu và xác nhận một run còn chờ duyệt. Khôi phục, dựng lại chỉ mục và xác minh bộ truy xuất tổng hợp mất 84 giây trên máy kiểm thử. Một yêu cầu khác tiếp tục từ checkpoint và hoàn tất sau khi restart worker và được duyệt. Báo cáo `artifacts/on-prem-restore.json` và `artifacts/on-prem-worker-resume.json`.

Các báo cáo cục bộ nằm trong thư mục `artifacts/` được Git bỏ qua. Nghiệm thu pilot cần chạy lại với IdP doanh nghiệp, Qwen qua SSH, dữ liệu đại diện và tải đã thống nhất. Ghi kết quả SLO, RPO/RTO, kiểm chứng egress và quyết định phát hành trong hồ sơ vận hành.
