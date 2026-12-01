# Case study · Secure hybrid RAG và workflow có phê duyệt

Ragent kiểm chứng hai bất biến cho một demo AI nội bộ. Truy xuất chỉ lấy các phiên bản người gọi có quyền đọc. Workflow mua hàng chạy lại được sau mất phản hồi mà vẫn chỉ tạo một đơn cho mỗi đề xuất đã duyệt.

Bộ test tách các dạng lỗi. Test ứng dụng dùng index giả lập có thể lỗi sau khi ghi vector để kiểm chứng quy tắc công bố. Test sandbox tạo một đơn rồi giả lập mất phản hồi để chứng minh lần chạy lại lấy đúng receipt. Test Compose thay backend giả lập bằng OIDC, PostgreSQL, object storage và search engine thật. Các mô hình giả lập vẫn dùng cho smoke test và không đại diện chất lượng NLP.

Quy mô thử nghiệm có 24 tài liệu Việt–Anh và 120 câu hỏi. Tập test giữ riêng tám chủ đề có nguồn cùng tám câu thiếu bằng chứng. Benchmark phải ghi phần cứng, trạng thái warm-up, niên bản index và model, tải, throughput và lỗi. Tỷ lệ trích dẫn so nguồn và sự có mặt của giá trị tham chiếu trong trích dẫn. Mức bao phủ câu có thể trả lời được báo riêng. Chấm faithfulness theo ngữ nghĩa cần thêm đánh giá thủ công.

Những giả định cần đo lại trước khi mở rộng gồm tốc độ tạo danh sách ACL khi số phiên bản tăng, RAM và độ trễ truy xuất Qdrant, thời gian khóa tài liệu khi ingest file lớn và mức độ hữu ích của reranker trên dữ liệu Việt–Anh thực tế. Self-host inference, GPU OOM và Kubernetes nằm ngoài phạm vi release demo.

## Kết quả kiểm chứng ngày 27/11/2026

- **Ứng dụng và cách ly dữ liệu.** 14 kiểm thử qua, gồm 3 ca chạy trên Compose với Keycloak, PostgreSQL, Qdrant, OpenSearch và SeaweedFS. Các ca kiểm tra bao gồm chặn truy cập chéo tenant và phòng ban, thu hồi quyền trên nguồn và lịch sử, OCR giữ số trang, cùng xử lý hai phê duyệt đồng thời. Chrome headless đã đăng nhập, tải file, tải lại nguồn trích dẫn, duyệt yêu cầu và nhận mã đơn sandbox. [JUnit](../artifacts/final-tests.xml) · [Ảnh giao diện](../artifacts/web-demo.png)
- **Khả năng hồi phục.** Workflow đang chờ duyệt tiếp tục thành công sau khi restart worker. Bài diễn tập phục hồi bản sao PostgreSQL và object storage đã xác minh checksum 25 tài liệu, dựng lại hai index và chạy tìm kiếm trên bản sao. [Restart worker](../artifacts/restart-drill.json) · [Khôi phục dữ liệu](../artifacts/restore-drill.json)
- **Retrieval.** Embedding E5 chạy thật trên CPU với revision `fd1525a9fd15316a2d503bf26ab031a61d056e98`. Trên 32 câu có nguồn trong tập test, BM25, E5 vector search và hybrid đều đạt Recall@10, MRR@10 và nDCG@10 bằng 1,00. Các câu tổng hợp chứa nhiều từ khóa trùng với tài liệu. Cần câu diễn đạt lại sâu hơn và nguồn gây nhiễu để phân biệt các phương pháp trước khi chọn reranker. [Kết quả retrieval E5](../artifacts/evaluation-e5.json)
- **Sinh câu trả lời trong demo.** Hybrid với cả embedding và LLM giả lập có 32/32 trích dẫn đạt rubric tổng hợp và từ chối 8/8 câu thiếu bằng chứng. Phiên bản đầu của adapter giả lập nhầm các từ chung như “policy” là bằng chứng. Sau khi yêu cầu từ khóa nội dung phải khớp, bài kiểm thử hồi quy xác minh trường hợp đó được từ chối. Kết quả này xác minh hành vi demo. Chất lượng sinh thực tế, TTFT và chi phí cần đo với endpoint LLM đã được cấp quyền. [Kết quả demo](../artifacts/evaluation-fake.json)
- **Độ trễ tìm kiếm.** Trên Intel Core i5-14400, 14 GiB RAM, cùng máy Docker, benchmark dùng 25 tài liệu, embedding giả lập, một request warm-up và khoảng 15 giây cho mỗi mức. p95 đầu cuối của `/v1/search` là 309 ms ở tải 10, 937 ms ở tải 25 và 1.944 ms ở tải 50. Throughput tương ứng là 60,1, 41,1 và 41,4 request/giây, với 0 lỗi HTTP trên 2.201 request. Hai mức tải cao vượt mốc tham chiếu 500 ms ở đầu cuối. Dấu hiệu bão hòa xuất hiện giữa 10 và 25 request đồng thời. Quy mô 10.000 tài liệu vẫn cần đo riêng. [Benchmark JSON](../artifacts/load-search.json)

- **Quan sát vận hành.** Operator hoàn thành evaluation qua API. Prometheus scrape được API và worker, Grafana báo database sẵn sàng và Jaeger nhận trace từ cả hai tiến trình. [Kiểm chứng observability](../artifacts/observe-verify.json)

Các tệp trong `artifacts/` được sinh khi chạy kiểm thử và benchmark local.

Pipeline CI/CD đã được cấu hình trong repository. Các kiểm chứng trên chạy ở môi trường local. Repository hiện chưa có remote để xác minh một lượt phát hành qua GitHub Actions.
