"""Build evaluation/golden-viedocbench-v2.json grounded in 29/50 stratified VieDocBench scanned PDFs.

Improvements over v1:
- Expands unique target PDFs in `test` from 10/50 (20.0%) to 29/50 (58.0%), adding 20 new PDFs
  from the 39 newly ingested files across all 6 domains and all 3 subsets (meddies, mdpvi, vidocparse).
- Eliminates single-file skew: caps every file at <= 3 `test` cases (max share <= 6.25%,
  down from 30.8% on finance_vidocparse_bctc_02.pdf in v1).
- Grounded strictly in human-annotated ground truth from artifacts/viedocbench/raw/.
"""

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = Path(__file__).resolve().parent / "golden-viedocbench-v2.json"
CORPUS_50 = ROOT / "artifacts/viedocbench/ingested_corpus_50.json"


def build() -> dict:
    cases: list[dict] = [
        # ====================================================================
        # 1. SINGLE-HOP (24 cases: 18 test [3/domain], 6 tune [1/domain])
        # ====================================================================
        # --- Finance (test: 3) ---
        {
            "id": "v2_fin_sh_01",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "finance",
            "question": "Theo thông tin doanh nghiệp của VNDIRECT, mã số doanh nghiệp (Giấy CNĐKKD) và vốn điều lệ của công ty là bao nhiêu?",
            "expected": "0102065366",
            "expected_aliases": ["12.178.440.090.000"],
            "relevant_titles": ["finance_meddies_table_01.pdf"],
            "expected_evidence": ["0102065366", "12.178.440.090.000"],
        },
        {
            "id": "v2_fin_sh_02",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "finance",
            "question": "Theo Thuyết minh BCTC riêng giữa niên độ năm 2025 của Công ty Cổ phần Phát triển Bất động sản Phát Đạt, giá gốc hàng tồn kho được xác định theo phương pháp nào?",
            "expected": "bình quân gia quyền",
            "expected_aliases": ["phương pháp bình quân gia quyền"],
            "relevant_titles": ["finance_vidocparse_bctc_01.pdf"],
            "expected_evidence": ["bình quân gia quyền"],
        },
        {
            "id": "v2_fin_sh_03",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "finance",
            "question": "Theo kết quả khảo sát tháng 4/2013 trong tài liệu công khai thông tin DNNN tại Việt Nam, trong số 100 DNNN được lấy mẫu có bao nhiêu doanh nghiệp đã lập được trang web?",
            "expected": "89",
            "expected_aliases": ["89 doanh nghiệp"],
            "relevant_titles": ["finance_meddies_text_only_02.pdf"],
            "expected_evidence": ["89 doanh nghiệp có trang web"],
        },
        # --- Legal (test: 3) ---
        {
            "id": "v2_leg_sh_01",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "legal",
            "question": "Trong Sơ yếu lý lịch ứng viên HĐQT gửi Công ty cổ phần Mirae, ứng viên Kim Myung Joo đang nắm giữ bao nhiêu cổ phiếu (chiếm bao nhiêu phần trăm vốn điều lệ)?",
            "expected": "127.636",
            "expected_aliases": ["127,636", "0.22%", "0,22%"],
            "relevant_titles": ["legal_meddies_table_01.pdf"],
            "expected_evidence": ["127.636 CP", "0.22%"],
        },
        {
            "id": "v2_leg_sh_02",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "legal",
            "question": "Thông tư số 25/2016/TT-BNNPTNT quy định về kiểm dịch động vật, sản phẩm động vật trên cạn có hiệu lực thi hành kể từ ngày nào?",
            "expected": "15 tháng 8 năm 2016",
            "expected_aliases": ["15/8/2016", "15/08/2016"],
            "relevant_titles": ["legal_meddies_text_only_01.pdf"],
            "expected_evidence": ["15 tháng 8 năm 2016"],
        },
        {
            "id": "v2_leg_sh_03",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "legal",
            "question": "Trong thể lệ cuộc thi ảnh và video Du lịch A Lưới năm 2023, giải nhất đối với tác phẩm video có giá trị bao nhiêu tiền mặt?",
            "expected": "8.000.000",
            "expected_aliases": ["8.000.000đ", "8,000,000"],
            "relevant_titles": ["legal_meddies_text_only_02.pdf"],
            "expected_evidence": ["8.000.000đ"],
        },
        # --- Policy (test: 3) ---
        {
            "id": "v2_pol_sh_01",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "policy",
            "question": "Trong Kế hoạch của Bộ Giáo dục và Đào tạo triển khai Phong trào thi đua xây dựng xã hội học tập giai đoạn 2023 - 2030, Đề án 'Xây dựng xã hội học tập giai đoạn 2021 - 2030' được Thủ tướng phê duyệt theo Quyết định số bao nhiêu?",
            "expected": "1373/QĐ-TTg",
            "expected_aliases": ["Quyết định số 1373/QĐ-TTg"],
            "relevant_titles": ["policy_meddies_text_only_01.pdf"],
            "expected_evidence": ["1373/QĐ-TTg"],
        },
        {
            "id": "v2_pol_sh_02",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "policy",
            "question": "Mã đơn vị của Công ty TNHH Baza Life trong Thông báo kết quả đóng bảo hiểm xã hội của BHXH Quận 9 là gì?",
            "expected": "TI3826I",
            "relevant_titles": ["policy_mdpvi_report_01.pdf"],
            "expected_evidence": ["TI3826I"],
        },
        {
            "id": "v2_pol_sh_03",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "policy",
            "question": "Nghị quyết thay thế Nghị quyết số 17/2017/NQ-HĐND của HĐND TP.HCM khóa X có hiệu lực từ ngày nào?",
            "expected": "01 tháng 6 năm 2023",
            "expected_aliases": ["01/6/2023", "1/6/2023"],
            "relevant_titles": ["policy_meddies_text_only_03.pdf"],
            "expected_evidence": ["01 tháng 6 năm 2023"],
        },
        # --- Technical (test: 3) ---
        {
            "id": "v2_tec_sh_01",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "technical",
            "question": "Tiêu chuẩn quốc gia TCVN 12514:2018 về thép có lớp phủ kẽm dùng làm cốt bê tông quy định mấy cấp lớp phủ và không áp dụng cho loại cốt thép nào?",
            "expected": "ba cấp",
            "expected_aliases": ["3 cấp", "cấp A, cấp B và cấp C", "dự ứng lực"],
            "relevant_titles": ["technical_meddies_text_only_02.pdf"],
            "expected_evidence": ["cấp A, cấp B và cấp C", "cốt thép dự ứng lực"],
        },
        {
            "id": "v2_tec_sh_02",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "technical",
            "question": "Trong Phiếu kết quả thử nghiệm số 04928/2023/PKQ của Viện Công nghệ Môi trường, hai thông số Coliform tổng số và E.Coli của 3 mẫu nước sạch được thử theo phương pháp TCVN nào và kết quả là bao nhiêu?",
            "expected": "TCVN 6187-1:2019",
            "expected_aliases": ["<1", "nhỏ hơn 1"],
            "relevant_titles": ["technical_meddies_table_span_01.pdf"],
            "expected_evidence": ["TCVN 6187-1:2019", "<1"],
        },
        {
            "id": "v2_tec_sh_03",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "technical",
            "question": "Trong danh mục công bố khoa học trên Tạp chí Cơ khí Việt Nam (ISSN 0866-7056), bài báo 'Đánh giá độ chính xác bề mặt gia công nhờ sự hỗ trợ của máy tính với thiết bị ATOS Compact Scan' được đăng năm nào và ở số bao nhiêu?",
            "expected": "2019",
            "expected_aliases": ["Số 10", "41-46"],
            "relevant_titles": ["technical_meddies_table_01.pdf"],
            "expected_evidence": ["Số 10, 41-46", "2019"],
        },
        # --- Business (test: 3) ---
        {
            "id": "v2_bus_sh_01",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "business",
            "question": "Trong Bản mô tả công việc vị trí Trưởng phòng An ninh an toàn thông tin tại GPBank, vị trí này báo cáo trực tiếp cho ai?",
            "expected": "Giám đốc/PGĐ Khối CNTT",
            "expected_aliases": ["Giám đốc Khối CNTT", "PGĐ Khối CNTT"],
            "relevant_titles": ["business_meddies_table_01.pdf"],
            "expected_evidence": ["Giám đốc/PGĐ Khối CNTT"],
        },
        {
            "id": "v2_bus_sh_02",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "business",
            "question": "Theo tài liệu giới thiệu nhà máy sản xuất gương - kính thương hiệu DQ, nguyên liệu gương được nhập khẩu từ hai nhà cung cấp danh tiếng nào?",
            "expected": "Guardian",
            "expected_aliases": ["Saint GoBain", "Saint-Gobain"],
            "relevant_titles": ["business_meddies_text_only_04.pdf"],
            "expected_evidence": ["Guardian (Hoa Kỳ)", "Saint GoBain (Đức)"],
        },
        {
            "id": "v2_bus_sh_03",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "business",
            "question": "Trong slide bài giảng về phương thức vận chuyển thuốc qua màng theo cơ chế khuếch tán thụ động, giá trị pH được nêu cùng phương trình Handerson - Hasselbalch là bao nhiêu?",
            "expected": "7.4",
            "expected_aliases": ["7,4", "pH = 7.4"],
            "relevant_titles": ["business_mdpvi_slide_02.pdf"],
            "expected_evidence": ["pH = 7.4"],
        },
        # --- Academic (test: 3) ---
        {
            "id": "v2_aca_sh_01",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "academic",
            "question": "Theo phần Tiểu dẫn bài 'Vào phủ chúa Trịnh', bộ sách 'Hải Thượng y tông tâm lĩnh' của Lê Hữu Trác gồm bao nhiêu quyển và tập 'Thượng kinh kí sự' được hoàn thành năm nào?",
            "expected": "66 quyển",
            "expected_aliases": ["66", "1783"],
            "relevant_titles": ["academic_mdpvi_textbook_03.pdf"],
            "expected_evidence": ["66 quyển", "1783"],
        },
        {
            "id": "v2_aca_sh_02",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "academic",
            "question": "Trong bài học về đèn pin lắc (Chủ đề 4: Điện từ), khi nào thì trong cuộn dây dẫn kín xuất hiện dòng điện cảm ứng?",
            "expected": "số đường sức từ xuyên qua tiết diện của cuộn dây dẫn kín biến thiên",
            "expected_aliases": ["đường sức từ", "biến thiên"],
            "relevant_titles": ["academic_vidocparse_textbook_01.pdf"],
            "expected_evidence": ["số đường sức từ xuyên qua tiết diện của cuộn dây dẫn kín biến thiên"],
        },
        {
            "id": "v2_aca_sh_03",
            "language": "vi",
            "split": "test",
            "category": "single_hop",
            "domain": "academic",
            "question": "Trong bản xem thử đề thi đọc hiểu trích truyện của Trần Hoài Dương (chim sâu, bông hoa và chiếc lá), số hotline liên hệ được ghi ở cuối trang là gì?",
            "expected": "084 283 45 85",
            "expected_aliases": ["0842834585"],
            "relevant_titles": ["academic_mdpvi_exam_paper_01.pdf"],
            "expected_evidence": ["084 283 45 85"],
        },
        # --- Tune Single-Hop (6 cases, 1/domain) ---
        {
            "id": "v2_fin_sh_t1",
            "language": "vi",
            "split": "tune",
            "category": "single_hop",
            "domain": "finance",
            "question": "Trong báo cáo tình hình tài chính năm 2020 có NMN Gia Tân, Công ty đã hoàn thành chi trả bao nhiêu triệu đồng cổ tức trong năm 2020?",
            "expected": "19.800",
            "expected_aliases": ["19.800 triệu đồng", "19,800"],
            "relevant_titles": ["finance_meddies_table_01.pdf"],
            "expected_evidence": ["19.800 triệu đồng"],
        },
        {
            "id": "v2_leg_sh_t1",
            "language": "vi",
            "split": "tune",
            "category": "single_hop",
            "domain": "legal",
            "question": "Trong Hợp đồng giữa Công ty CP Phát triển Đô thị Từ Liêm và CN Công ty TNHH Kiểm toán và Tư vấn A&C tại Hà Nội, hợp đồng gồm mấy trang và lập thành mấy bản chính?",
            "expected": "06 trang",
            "expected_aliases": ["6 trang", "04 bản chính", "4 bản chính"],
            "relevant_titles": ["legal_meddies_text_only_01.pdf"],
            "expected_evidence": ["06 trang", "04 bản chính"],
        },
        {
            "id": "v2_pol_sh_t1",
            "language": "vi",
            "split": "tune",
            "category": "single_hop",
            "domain": "policy",
            "question": "Theo Quyết định số 431/QĐ-UBND ngày 25/03/2023 của UBND tỉnh Sơn La, xã nào thuộc huyện Mộc Châu được công nhận đạt chuẩn nông thôn mới năm 2023?",
            "expected": "Nà Mường",
            "expected_aliases": ["xã Nà Mường"],
            "relevant_titles": ["policy_meddies_text_only_03.pdf"],
            "expected_evidence": ["xã Nà Mường"],
        },
        {
            "id": "v2_tec_sh_t1",
            "language": "vi",
            "split": "tune",
            "category": "single_hop",
            "domain": "technical",
            "question": "Theo Bảng 3 tiêu chuẩn chiếu sáng đường phố, đường cấp C có lưu lượng dưới 500 xe/h quy định độ chói trung bình và độ rọi trung bình lần lượt là bao nhiêu?",
            "expected": "0,4",
            "expected_aliases": ["0.4", "8", "8 Lx"],
            "relevant_titles": ["technical_meddies_table_span_01.pdf"],
            "expected_evidence": ["Dưới 500", "0,4", "8"],
        },
        {
            "id": "v2_bus_sh_t1",
            "language": "vi",
            "split": "tune",
            "category": "single_hop",
            "domain": "business",
            "question": "Trong bài tạp chí so sánh hai game MMORPG (LRO và World of Warcraft), mức phí hằng tháng mà người chơi phải trả cho thế giới ảo được nhắc đến là bao nhiêu?",
            "expected": "15$/tháng",
            "expected_aliases": ["15$", "15 USD"],
            "relevant_titles": ["business_mdpvi_magazine_01.pdf"],
            "expected_evidence": ["15$/tháng"],
        },
        {
            "id": "v2_aca_sh_t1",
            "language": "vi",
            "split": "tune",
            "category": "single_hop",
            "domain": "academic",
            "question": "Theo bài học về Internet (Bài 5), để máy tính kết nối được Internet người sử dụng cần đăng kí với đơn vị nào (tên viết tắt tiếng Anh)?",
            "expected": "ISP",
            "expected_aliases": ["Internet Service Provider"],
            "relevant_titles": ["academic_vidocparse_textbook_01.pdf"],
            "expected_evidence": ["Internet Service Provider - ISP"],
        },

        # ====================================================================
        # 2. TABLE EXTRACTION (12 cases: 8 test, 4 tune)
        # ====================================================================
        {
            "id": "v2_tbl_01",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "finance",
            "question": "Trong bảng Thống kê giao dịch của Saigon - Hanoi Securities (SHS), trên sàn HOSE mã cổ phiếu nào đứng đầu top NĐT nước ngoài bán ròng và khối lượng bán ròng là bao nhiêu?",
            "expected": "LPB",
            "expected_aliases": ["15,289,700", "15.289.700"],
            "relevant_titles": ["finance_meddies_table_02.pdf"],
            "expected_evidence": ["LPB", "15,289,700"],
        },
        {
            "id": "v2_tbl_02",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "policy",
            "question": "Theo Phụ lục 03 kèm Quyết định số 42/2024/QĐ-UBND ngày 31/10/2024 của UBND tỉnh Bắc Ninh, đơn giá bồi thường đối với cây Thanh long và cây Đinh lăng là bao nhiêu đồng/m²?",
            "expected": "80.600",
            "expected_aliases": ["78.700", "80,600", "78,700"],
            "relevant_titles": ["policy_meddies_table_01.pdf"],
            "expected_evidence": ["Thanh long", "80.600", "Đinh lăng", "78.700"],
        },
        {
            "id": "v2_tbl_03",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "policy",
            "question": "Trong Thuyết minh Các khoản đầu tư của Công ty TNHH Bảo hiểm Nhân thọ Chubb Việt Nam (Mẫu B 09 - DNNT), giá gốc Tiền gửi có kỳ hạn ngắn hạn năm 2017 là bao nhiêu (đơn vị 1.000 đồng)?",
            "expected": "230.404.000",
            "expected_aliases": ["230,404,000"],
            "relevant_titles": ["policy_meddies_table_span_02.pdf"],
            "expected_evidence": ["230.404.000"],
        },
        {
            "id": "v2_tbl_04",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "technical",
            "question": "Theo bảng 3 về trị số độ chói trung bình và độ rọi trung bình trên mặt đường, đối với đường cấp A có lưu lượng từ 3000 xe/h trở lên thì độ chói trung bình tối thiểu là bao nhiêu Cd/m²?",
            "expected": "1,6",
            "expected_aliases": ["1.6", "1,6 Cd/m2"],
            "relevant_titles": ["technical_meddies_table_span_01.pdf"],
            "expected_evidence": ["Từ 3000 trở lên", "1,6"],
        },
        {
            "id": "v2_tbl_05",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "academic",
            "question": "Theo bảng Đánh giá và cho điểm học phần (phần VI), điểm quá trình chiếm bao nhiêu phần trăm và điểm thi cuối kì chiếm bao nhiêu phần trăm?",
            "expected": "30%",
            "expected_aliases": ["70%", "30", "70"],
            "relevant_titles": ["academic_meddies_table_03.pdf"],
            "expected_evidence": ["Điểm quá trình: 30%", "Điểm thi cuối kì: 70%"],
        },
        {
            "id": "v2_tbl_06",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "academic",
            "question": "Theo Bảng 7.3 Điện trở suất ở 20 °C của một số vật liệu, điện trở suất của Nhôm (Aluminium) và Nichrome là bao nhiêu Ωm?",
            "expected": "2,8.10",
            "expected_aliases": ["2.8", "1,10", "1.10"],
            "relevant_titles": ["academic_vidocparse_textbook_01.pdf"],
            "expected_evidence": ["Nhôm", "Nichrome"],
        },
        {
            "id": "v2_tbl_07",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "finance",
            "question": "Trong BCTC hợp nhất năm 2015 của Công ty Cổ phần Du lịch Hương Giang, giá gốc khoản đầu tư vào Công ty TNHH Sài Gòn Morin Huế là bao nhiêu VND?",
            "expected": "50.720.625.000",
            "expected_aliases": ["50,720,625,000"],
            "relevant_titles": ["finance_mdpvi_bctc_01.pdf"],
            "expected_evidence": ["50.720.625.000"],
        },
        {
            "id": "v2_tbl_08",
            "language": "vi",
            "split": "test",
            "category": "table",
            "domain": "technical",
            "question": "Theo bảng danh mục vật tư thiết bị quan trắc khí thải, đơn giá của Đèn hồng ngoại cho thiết bị đo CO (Model GFC 3000) là bao nhiêu đồng?",
            "expected": "299.600.000",
            "expected_aliases": ["299,600,000"],
            "relevant_titles": ["technical_meddies_table_02.pdf"],
            "expected_evidence": ["299.600.000"],
        },
        # --- Tune Table (4 cases) ---
        {
            "id": "v2_tbl_t1",
            "language": "vi",
            "split": "tune",
            "category": "table",
            "domain": "policy",
            "question": "Theo Bảng 8 Định mức giảng dạy theo chức vụ tham gia quản lý, định mức của Hiệu trưởng và Phó Hiệu trưởng là bao nhiêu phần trăm?",
            "expected": "15",
            "expected_aliases": ["15%", "20%", "20"],
            "relevant_titles": ["policy_meddies_table_span_02.pdf"],
            "expected_evidence": ["Hiệu trưởng", "15", "Phó Hiệu trưởng", "20"],
        },
        {
            "id": "v2_tbl_t2",
            "language": "vi",
            "split": "tune",
            "category": "table",
            "domain": "finance",
            "question": "Trong bảng Chương trình ĐHĐCĐ thường niên 2020 của Tổng Công ty LICOGI - CTCP, khung giờ từ 9h15 đến 9h30 có nội dung gì?",
            "expected": "Kết quả SXKD 2019",
            "expected_aliases": ["Kế hoạch SXKD 2020", "BC của TGĐ"],
            "relevant_titles": ["finance_meddies_table_02.pdf"],
            "expected_evidence": ["BC của TGĐ về Kết quả SXKD 2019 và Kế hoạch SXKD 2020"],
        },
        {
            "id": "v2_tbl_t3",
            "language": "vi",
            "split": "tune",
            "category": "table",
            "domain": "technical",
            "question": "Trong bảng danh mục ổ lăn (mục 3 và 5), Ổ bi tiếp xúc góc một dãy ở trang bao nhiêu và Ổ đũa một dãy ở trang bao nhiêu?",
            "expected": "506",
            "expected_aliases": ["604"],
            "relevant_titles": ["technical_meddies_table_01.pdf"],
            "expected_evidence": ["506", "604"],
        },
        {
            "id": "v2_tbl_t4",
            "language": "vi",
            "split": "tune",
            "category": "table",
            "domain": "finance",
            "question": "Trong Bảng cân đối kế toán hợp nhất của Tập đoàn Masan tại ngày 31/12/2025, Tổng cộng tài sản là bao nhiêu triệu VND?",
            "expected": "128.963.171",
            "expected_aliases": ["128,963,171"],
            "relevant_titles": ["finance_vidocparse_bctc_02.pdf"],
            "expected_evidence": ["128.963.171"],
        },

        # ====================================================================
        # 3. MULTI-EVIDENCE (8 cases: 6 test [1/domain], 2 tune)
        # ====================================================================
        {
            "id": "v2_multi_01",
            "language": "vi",
            "split": "test",
            "category": "multi_evidence",
            "domain": "finance",
            "question": "Theo Báo cáo tình hình tài chính năm 2020 của Công ty có NMN Gia Tân, ai là đơn vị kiểm toán BCTC năm 2020 và hai công ty con được hợp nhất gồm những công ty nào?",
            "expected": "AASCS",
            "expected_aliases": ["Địa Lợi", "Mêkông Rạch Giá"],
            "relevant_titles": ["finance_meddies_table_01.pdf"],
            "expected_evidence": ["AASCS", "Địa Lợi", "Mêkông Rạch Giá"],
        },
        {
            "id": "v2_multi_02",
            "language": "vi",
            "split": "test",
            "category": "multi_evidence",
            "domain": "legal",
            "question": "Trong báo cáo mục 6.3 và 6.4 về tiêu thụ năng lượng và nước, điện năng tiêu thụ trong năm và tổng khối lượng nước sử dụng trong năm (từ Công ty nước sạch Thái Bình) lần lượt là bao nhiêu?",
            "expected": "7.836.714",
            "expected_aliases": ["88.099", "7,836,714", "88,099"],
            "relevant_titles": ["legal_meddies_table_01.pdf"],
            "expected_evidence": ["7.836.714 KW", "88.099"],
        },
        {
            "id": "v2_multi_03",
            "language": "vi",
            "split": "test",
            "category": "multi_evidence",
            "domain": "policy",
            "question": "Theo Bảng 8 Định mức giảng dạy theo chức vụ tham gia quản lý, định mức giảng dạy của Trưởng Khoa và Phó Trưởng Khoa chênh lệch nhau bao nhiêu phần trăm (nêu rõ mức từng chức vụ)?",
            "expected": "70",
            "expected_aliases": ["80", "10%", "70%", "80%"],
            "relevant_titles": ["policy_meddies_table_span_02.pdf"],
            "expected_evidence": ["Trưởng Khoa", "70", "Phó Trưởng Khoa", "80"],
        },
        {
            "id": "v2_multi_04",
            "language": "vi",
            "split": "test",
            "category": "multi_evidence",
            "domain": "technical",
            "question": "Trong bảng đánh giá kết quả học tập bài thực hành máy biến áp (trang 26), mỗi nhóm có bao nhiêu sinh viên và tổng 10 điểm được phân bổ cho Kiến thức, Kỹ năng, Thái độ theo tỷ lệ nào?",
            "expected": "3 – 4",
            "expected_aliases": ["3 - 4", "4", "2"],
            "relevant_titles": ["technical_meddies_table_span_01.pdf"],
            "expected_evidence": ["3 – 4 SV", "Kiến thức", "Kỹ năng", "Thái độ"],
        },
        {
            "id": "v2_multi_05",
            "language": "vi",
            "split": "test",
            "category": "multi_evidence",
            "domain": "business",
            "question": "Trong Bản mô tả công việc Trưởng phòng An ninh an toàn thông tin tại GPBank, trụ sở GPBank đặt tại địa chỉ nào và vị trí này thuộc Khối nào?",
            "expected": "109 Trần Hưng Đạo",
            "expected_aliases": ["Công nghệ thông tin", "Khối CNTT"],
            "relevant_titles": ["business_meddies_table_01.pdf"],
            "expected_evidence": ["109 Trần Hưng Đạo", "Công nghệ thông tin"],
        },
        {
            "id": "v2_multi_06",
            "language": "vi",
            "split": "test",
            "category": "multi_evidence",
            "domain": "academic",
            "question": "Trong kết luận nghiên cứu các giống lúa, hai giống lúa nào có khả năng kháng oxy hóa cao và vì sao giống Phước Ly phù hợp với nhu cầu chọn giống hiện nay hơn giống Ngự?",
            "expected": "Phước Ly",
            "expected_aliases": ["Ngự", "amylose"],
            "relevant_titles": ["academic_mdpvi_academic_paper_01.pdf"],
            "expected_evidence": ["Phước Ly", "Ngự", "amylose"],
        },
        # --- Tune Multi-Evidence (2 cases) ---
        {
            "id": "v2_multi_t1",
            "language": "vi",
            "split": "tune",
            "category": "multi_evidence",
            "domain": "legal",
            "question": "Trong cuộc thi ảnh và video Du lịch A Lưới 2023, tổng giá trị tiền mặt của hai giải nhất (1 giải nhất video và 1 giải nhất ảnh chụp nghệ thuật) là bao nhiêu?",
            "expected": "13.000.000",
            "expected_aliases": ["8.000.000", "5.000.000"],
            "relevant_titles": ["legal_meddies_text_only_02.pdf"],
            "expected_evidence": ["8.000.000đ", "5.000.000đ"],
        },
        {
            "id": "v2_multi_t2",
            "language": "vi",
            "split": "tune",
            "category": "multi_evidence",
            "domain": "business",
            "question": "Trong bài báo về vụ thu hồi sữa công thức tại Việt Nam, Cục An toàn thực phẩm yêu cầu rà soát sản phẩm từ ngày nào và của tập đoàn dinh dưỡng nào?",
            "expected": "Abbott",
            "expected_aliases": ["01/01/2022", "1/1/2022"],
            "relevant_titles": ["business_vidocparse_newspaper_01.pdf"],
            "expected_evidence": ["Abbott", "01/01/2022"],
        },

        # ====================================================================
        # 4. CROSS-LINGUAL EN -> VI (8 cases: 6 test [1/domain], 2 tune)
        # ====================================================================
        {
            "id": "v2_xling_01",
            "language": "en",
            "split": "test",
            "category": "cross_lingual",
            "domain": "finance",
            "question": "What is the business registration address of Ben Thanh Service Joint Stock Company (Công ty Cổ phần Dịch vụ Bến Thành) stated in its consolidated financial statement notes?",
            "expected": "390 Nguyễn Công Trứ",
            "expected_aliases": ["390 Nguyen Cong Tru", "Quận 1"],
            "relevant_titles": ["finance_meddies_text_only_02.pdf"],
            "expected_evidence": ["390 Nguyễn Công Trứ"],
        },
        {
            "id": "v2_xling_02",
            "language": "en",
            "split": "test",
            "category": "cross_lingual",
            "domain": "legal",
            "question": "According to Circular 25/2016/TT-BNNPTNT on terrestrial animal quarantine, which later circular amended it and when did that amending circular take effect?",
            "expected": "35/2018/TT-BNNPTNT",
            "expected_aliases": ["10/02/2019", "10 tháng 02 năm 2019", "February 10, 2019"],
            "relevant_titles": ["legal_meddies_text_only_01.pdf"],
            "expected_evidence": ["35/2018/TT-BNNPTNT", "10 tháng 02 năm 2019"],
        },
        {
            "id": "v2_xling_03",
            "language": "en",
            "split": "test",
            "category": "cross_lingual",
            "domain": "policy",
            "question": "Under Bac Ninh People's Committee Decision 42/2024/QD-UBND (Appendix 03), what is the compensation unit price per square meter for mango (Xoài) and pomelo (Bưởi)?",
            "expected": "32.800",
            "expected_aliases": ["70.500", "32,800", "70,500"],
            "relevant_titles": ["policy_meddies_table_01.pdf"],
            "expected_evidence": ["32.800", "70.500"],
        },
        {
            "id": "v2_xling_04",
            "language": "en",
            "split": "test",
            "category": "cross_lingual",
            "domain": "technical",
            "question": "In the urban planning requirements referencing Ha Long City's Master Plan to 2040, which two Vietnamese construction technical standards (QCXDVN and QCVN) must be complied with?",
            "expected": "QCXDVN 01:2021/BXD",
            "expected_aliases": ["QCVN 07:2016/BXD", "01: 2021/BXD", "07: 2016/BXD"],
            "relevant_titles": ["technical_meddies_table_01.pdf"],
            "expected_evidence": ["01:2021/BXD", "07:2016/BXD"],
        },
        {
            "id": "v2_xling_05",
            "language": "en",
            "split": "test",
            "category": "cross_lingual",
            "domain": "business",
            "question": "According to the DQ mirror manufacturing profile, how many silver-coating layers do DQ mirrors have and what European standard do they meet?",
            "expected": "8",
            "expected_aliases": ["EN 1036", "8 lớp"],
            "relevant_titles": ["business_meddies_text_only_04.pdf"],
            "expected_evidence": ["8 LỚP", "EN 1036"],
        },
        {
            "id": "v2_xling_06",
            "language": "en",
            "split": "test",
            "category": "cross_lingual",
            "domain": "academic",
            "question": "In the textbook biography of Le Huu Trac (Hai Thuong Lan Ong), in what year was 'Thuong kinh ki su' completed and what language was it originally written in?",
            "expected": "1783",
            "expected_aliases": ["chữ Hán", "Classical Chinese", "Han"],
            "relevant_titles": ["academic_mdpvi_textbook_03.pdf"],
            "expected_evidence": ["1783", "chữ Hán"],
        },
        # --- Tune Cross-Lingual (2 cases) ---
        {
            "id": "v2_xling_t1",
            "language": "en",
            "split": "tune",
            "category": "cross_lingual",
            "domain": "finance",
            "question": "What annual interest rate applies to short-term loans granted to founding shareholders in Masan Group's 2025 consolidated financial statement notes?",
            "expected": "12%",
            "relevant_titles": ["finance_vidocparse_bctc_02.pdf"],
            "expected_evidence": ["12% một năm"],
        },
        {
            "id": "v2_xling_t2",
            "language": "en",
            "split": "tune",
            "category": "cross_lingual",
            "domain": "policy",
            "question": "In the Chubb Life Vietnam investment footnote, what was the 2017 cost (Giá gốc) of long-term corporate bonds (Trái phiếu doanh nghiệp) in thousand VND?",
            "expected": "45.000.000",
            "expected_aliases": ["45,000,000"],
            "relevant_titles": ["policy_meddies_table_span_02.pdf"],
            "expected_evidence": ["45.000.000"],
        },

        # ====================================================================
        # 5. FOLLOW-UP / MULTI-TURN (7 cases: 5 test [5 domains], 2 tune)
        # ====================================================================
        {
            "id": "v2_fu_01",
            "language": "vi",
            "split": "test",
            "category": "followup",
            "domain": "finance",
            "question": "Còn trên sàn HNX trong bảng thống kê đó thì mã nào đứng đầu top NĐT nước ngoài bán ròng và khối lượng bao nhiêu?",
            "expected": "SHS",
            "expected_aliases": ["445,900", "445.900"],
            "relevant_titles": ["finance_meddies_table_02.pdf"],
            "expected_evidence": ["SHS", "445,900"],
            "history": [
                [
                    "Trong bảng Thống kê giao dịch của Saigon - Hanoi Securities, trên sàn HOSE mã nào bị khối ngoại bán ròng nhiều nhất?",
                    "Trên sàn HOSE, mã LPB bị bán ròng nhiều nhất với khối lượng 15.289.700 cổ phiếu.",
                ]
            ],
        },
        {
            "id": "v2_fu_02",
            "language": "vi",
            "split": "test",
            "category": "followup",
            "domain": "legal",
            "question": "Còn đối với tác phẩm ảnh chụp nghệ thuật trong cuộc thi đó thì giải nhất và giải nhì nhận bao nhiêu tiền mặt?",
            "expected": "5.000.000",
            "expected_aliases": ["3.000.000", "5.000.000đ", "3.000.000đ"],
            "relevant_titles": ["legal_meddies_text_only_02.pdf"],
            "expected_evidence": ["5.000.000đ", "3.000.000đ"],
            "history": [
                [
                    "Trong cuộc thi ảnh và video Du lịch A Lưới năm 2023, giải nhất hạng mục video là bao nhiêu?",
                    "Giải nhất đối với tác phẩm video là 8.000.000đ tiền mặt.",
                ]
            ],
        },
        {
            "id": "v2_fu_03",
            "language": "vi",
            "split": "test",
            "category": "followup",
            "domain": "policy",
            "question": "Còn trong bảng đó, cây Đu đủ và cây Chuối có đơn giá bồi thường bao nhiêu đồng/m²?",
            "expected": "20.100",
            "expected_aliases": ["62.300", "20,100", "62,300"],
            "relevant_titles": ["policy_meddies_table_01.pdf"],
            "expected_evidence": ["Đu đủ", "20.100", "Chuối", "62.300"],
            "history": [
                [
                    "Theo Phụ lục 03 Quyết định 42/2024/QĐ-UBND tỉnh Bắc Ninh, đơn giá bồi thường cây Thanh long là bao nhiêu?",
                    "Đơn giá bồi thường cây Thanh long là 80.600 đồng/m².",
                ]
            ],
        },
        {
            "id": "v2_fu_04",
            "language": "vi",
            "split": "test",
            "category": "followup",
            "domain": "academic",
            "question": "Còn Rubric 2 (Kiểm tra giữa kì) trong bảng đó chiếm trọng số bao nhiêu phần trăm và thực hiện vào tuần nào?",
            "expected": "20",
            "expected_aliases": ["20%", "Tuần 5-8"],
            "relevant_titles": ["academic_meddies_table_03.pdf"],
            "expected_evidence": ["20", "Tuần 5-8"],
            "history": [
                [
                    "Trong bảng Đánh giá và cho điểm học phần (phần VI), điểm thi cuối kì chiếm bao nhiêu phần trăm?",
                    "Điểm thi cuối kì (Rubric 3) chiếm trọng số 70%.",
                ]
            ],
        },
        {
            "id": "v2_fu_05",
            "language": "vi",
            "split": "test",
            "category": "followup",
            "domain": "finance",
            "question": "Còn Vốn chủ sở hữu của họ tại cùng ngày 31/12/2025 đó là bao nhiêu triệu VND?",
            "expected": "45.078.644",
            "expected_aliases": ["45,078,644"],
            "relevant_titles": ["finance_vidocparse_bctc_02.pdf"],
            "expected_evidence": ["45.078.644"],
            "history": [
                [
                    "Tổng nguồn vốn của Tập đoàn Masan tại ngày 31/12/2025 là bao nhiêu?",
                    "Tổng nguồn vốn của Tập đoàn Masan tại ngày 31/12/2025 là 128.963.171 triệu VND.",
                ]
            ],
        },
        # --- Tune Follow-up (2 cases) ---
        {
            "id": "v2_fu_t1",
            "language": "vi",
            "split": "tune",
            "category": "followup",
            "domain": "academic",
            "question": "Hỗn hợp đó cần được ủ tối trong bao lâu trước khi đo?",
            "expected": "30 phút",
            "expected_aliases": ["30"],
            "relevant_titles": ["academic_mdpvi_academic_paper_01.pdf"],
            "expected_evidence": ["30 phút"],
            "history": [
                [
                    "Phương pháp đánh giá khả năng bắt gốc tự do FRAP của các giống lúa đo ở bước sóng nào?",
                    "Mẫu được đo ở bước sóng 593 nm.",
                ]
            ],
        },
        {
            "id": "v2_fu_t2",
            "language": "vi",
            "split": "tune",
            "category": "followup",
            "domain": "policy",
            "question": "Còn đơn vị đó đã chuyển số tiền đóng BHXH là bao nhiêu trong thông báo đó?",
            "expected": "31.592.320",
            "expected_aliases": ["31,592,320"],
            "relevant_titles": ["policy_mdpvi_report_01.pdf"],
            "expected_evidence": ["31.592.320"],
            "history": [
                [
                    "Thông báo kết quả đóng BHXH của BHXH Quận 9 được gửi cho doanh nghiệp nào?",
                    "Thông báo được gửi cho Công ty TNHH Baza Life.",
                ]
            ],
        },

        # ====================================================================
        # 6. FILTERED METADATA (7 cases: 5 test [5 domains], 2 tune)
        # ====================================================================
        {
            "id": "v2_flt_01",
            "language": "vi",
            "split": "test",
            "category": "filtered",
            "domain": "finance",
            "question": "Theo Quy chế làm việc Đại hội đồng cổ đông thường niên năm 2024 của Công ty cổ phần Khu Công nghiệp Cao su Bình Long, Quy chế này gồm bao nhiêu Điều?",
            "expected": "11 Điều",
            "expected_aliases": ["11"],
            "relevant_titles": ["finance_meddies_text_only_02.pdf"],
            "expected_evidence": ["11 Điều"],
            "filters": {"categories": ["finance"]},
        },
        {
            "id": "v2_flt_02",
            "language": "vi",
            "split": "test",
            "category": "filtered",
            "domain": "legal",
            "question": "Theo Phụ lục kèm theo Thông tư số 22/2021/TT-BTTTT, người dùng phản ánh tin nhắn rác qua đầu số nào?",
            "expected": "5656",
            "relevant_titles": ["legal_meddies_table_span_01.pdf"],
            "expected_evidence": ["5656"],
            "filters": {"categories": ["legal"]},
        },
        {
            "id": "v2_flt_03",
            "language": "vi",
            "split": "test",
            "category": "filtered",
            "domain": "technical",
            "question": "Trong danh mục sản phẩm nội thất, ghế ăn VENUS 16E có kích thước và giá bán là bao nhiêu?",
            "expected": "1.790.000",
            "expected_aliases": ["460x520x810", "1,790,000"],
            "relevant_titles": ["technical_meddies_text_only_02.pdf"],
            "expected_evidence": ["460x520x810", "1.790.000"],
            "filters": {"categories": ["technical"], "tags": ["meddies_text_only"]},
        },
        {
            "id": "v2_flt_04",
            "language": "vi",
            "split": "test",
            "category": "filtered",
            "domain": "business",
            "question": "Trong bảng các cuộc họp HĐQT, tỷ lệ tham dự họp của bà Trần Thu Oanh là bao nhiêu?",
            "expected": "25%",
            "expected_aliases": ["06/24"],
            "relevant_titles": ["business_meddies_table_span_03.pdf"],
            "expected_evidence": ["Trần Thu Oanh", "25%"],
            "filters": {"categories": ["business"]},
        },
        {
            "id": "v2_flt_05",
            "language": "vi",
            "split": "test",
            "category": "filtered",
            "domain": "academic",
            "question": "Theo định dạng đề thi đánh giá năng lực đọc hiểu tiếng Anh, người học bậc 3 có khả năng đọc hiểu những văn bản thuộc lĩnh vực nào?",
            "expected": "chuyên ngành",
            "expected_aliases": ["lĩnh vực yêu thích"],
            "relevant_titles": ["academic_vidocparse_exam_paper_01.pdf"],
            "expected_evidence": ["Bậc 3"],
            "filters": {"categories": ["academic"]},
        },
        # --- Tune Filtered (2 cases) ---
        {
            "id": "v2_flt_t1",
            "language": "vi",
            "split": "tune",
            "category": "filtered",
            "domain": "finance",
            "question": "Theo Thuyết minh BCTC riêng giữa niên độ năm 2025 của Công ty CP Phát triển BĐS Phát Đạt, tỷ lệ quyền sở hữu bao nhiêu phần trăm thì một khoản đầu tư được coi là nắm quyền kiểm soát công ty con?",
            "expected": "trên 50%",
            "expected_aliases": ["50%"],
            "relevant_titles": ["finance_vidocparse_bctc_01.pdf"],
            "expected_evidence": ["trên 50%"],
            "filters": {"tags": ["vidocparse_bctc"]},
        },
        {
            "id": "v2_flt_t2",
            "language": "vi",
            "split": "tune",
            "category": "filtered",
            "domain": "legal",
            "question": "Theo tài liệu giám sát rủi ro của Quỹ, rủi ro về xung đột lợi ích được bộ phận nào giám sát?",
            "expected": "KSNB&PC",
            "relevant_titles": ["legal_meddies_table_span_01.pdf"],
            "expected_evidence": ["KSNB&PC"],
            "filters": {"categories": ["legal"]},
        },

        # ====================================================================
        # 7. UNANSWERABLE / OUT-OF-SCOPE & CROSS-TENANT (6 cases: 4 test, 2 tune)
        # ====================================================================
        {
            "id": "v2_unans_01",
            "language": "vi",
            "split": "test",
            "category": "unanswerable",
            "domain": "out_of_scope",
            "question": "Giá cổ phiếu Vingroup (VIC) đóng cửa phiên giao dịch hôm nay là bao nhiêu?",
            "expected": "",
            "relevant_titles": [],
            "expected_evidence": [],
        },
        {
            "id": "v2_unans_02",
            "language": "vi",
            "split": "test",
            "category": "unanswerable",
            "domain": "out_of_scope",
            "question": "Chính sách làm việc từ xa (WFH) của Vietcombank quy định nhân viên được làm ở nhà tối đa bao nhiêu ngày mỗi tháng?",
            "expected": "",
            "relevant_titles": [],
            "expected_evidence": [],
        },
        {
            "id": "v2_unans_03",
            "language": "en",
            "split": "test",
            "category": "unanswerable",
            "domain": "out_of_scope",
            "question": "What were Apple's iPhone net sales in fiscal 2025 according to Form 10-K?",
            "expected": "",
            "relevant_titles": [],
            "expected_evidence": [],
        },
        {
            "id": "v2_unans_04",
            "language": "en",
            "split": "test",
            "category": "unanswerable",
            "domain": "out_of_scope",
            "question": "What was AstraZeneca's Total Revenue for 9M 2025 in its Q3 2025 results announcement?",
            "expected": "",
            "relevant_titles": [],
            "expected_evidence": [],
        },
        {
            "id": "v2_unans_t1",
            "language": "vi",
            "split": "tune",
            "category": "unanswerable",
            "domain": "out_of_scope",
            "question": "Mức phạt nồng độ cồn đối với ô tô theo Nghị định 168/2024/NĐ-CP tối đa là bao nhiêu?",
            "expected": "",
            "relevant_titles": [],
            "expected_evidence": [],
        },
        {
            "id": "v2_unans_t2",
            "language": "en",
            "split": "tune",
            "category": "unanswerable",
            "domain": "out_of_scope",
            "question": "What is NVIDIA's cumulative liability cap under the Grid AWS User License Agreement?",
            "expected": "",
            "relevant_titles": [],
            "expected_evidence": [],
        },
    ]

    chitchat_cases = [
        # 12 Positive chitchat (VI + EN)
        {"id": "cc-vi-1", "language": "vi", "text": "Xin chào!", "expect_chitchat": True, "expected_intent": "greeting"},
        {"id": "cc-vi-2", "language": "vi", "text": "Chào buổi sáng bạn nhé", "expect_chitchat": True, "expected_intent": "greeting"},
        {"id": "cc-vi-3", "language": "vi", "text": "Bạn là ai?", "expect_chitchat": True, "expected_intent": "help"},
        {"id": "cc-vi-4", "language": "vi", "text": "Bạn có thể giúp gì cho tôi?", "expect_chitchat": True, "expected_intent": "help"},
        {"id": "cc-vi-5", "language": "vi", "text": "Cảm ơn bạn rất nhiều nhé!", "expect_chitchat": True, "expected_intent": "thanks"},
        {"id": "cc-vi-6", "language": "vi", "text": "Tạm biệt, hẹn gặp lại", "expect_chitchat": True, "expected_intent": "goodbye"},
        {"id": "cc-en-1", "language": "en", "text": "Hello there!", "expect_chitchat": True, "expected_intent": "greeting"},
        {"id": "cc-en-2", "language": "en", "text": "Who are you?", "expect_chitchat": True, "expected_intent": "help"},
        {"id": "cc-en-3", "language": "en", "text": "What can you help me with?", "expect_chitchat": True, "expected_intent": "help"},
        {"id": "cc-en-4", "language": "en", "text": "Thanks a lot, that helps!", "expect_chitchat": True, "expected_intent": "thanks"},
        {"id": "cc-en-5", "language": "en", "text": "Goodbye, see you later", "expect_chitchat": True, "expected_intent": "goodbye"},
        {"id": "cc-en-6", "language": "en", "text": "How are you doing today?", "expect_chitchat": True, "expected_intent": "greeting"},
        # 12 Hard-negative VieDocBench document queries (MUST NOT route to chitchat)
        {"id": "neg-vi-1", "language": "vi", "text": "Vốn điều lệ của VNDIRECT là bao nhiêu?", "expect_chitchat": False},
        {"id": "neg-vi-2", "language": "vi", "text": "Xin chào, tra cứu giúp tôi Quyết định 42/2024/QĐ-UBND tỉnh Bắc Ninh", "expect_chitchat": False},
        {"id": "neg-vi-3", "language": "vi", "text": "Cảm ơn, cho tôi biết hiệu lực Thông tư 25/2016/TT-BNNPTNT", "expect_chitchat": False},
        {"id": "neg-vi-4", "language": "vi", "text": "Tiêu chuẩn TCVN 12514:2018 quy định mấy cấp lớp phủ kẽm?", "expect_chitchat": False},
        {"id": "neg-vi-5", "language": "vi", "text": "Đơn giá bồi thường cây Thanh long ở Bắc Ninh là bao nhiêu?", "expect_chitchat": False},
        {"id": "neg-vi-6", "language": "vi", "text": "Trưởng phòng An ninh an toàn thông tin GPBank báo cáo cho ai?", "expect_chitchat": False},
        {"id": "neg-vi-7", "language": "vi", "text": "Định mức giảng dạy của Hiệu trưởng theo Bảng 8 là bao nhiêu?", "expect_chitchat": False},
        {"id": "neg-vi-8", "language": "vi", "text": "Bộ Hải Thượng y tông tâm lĩnh gồm bao nhiêu quyển?", "expect_chitchat": False},
        {"id": "neg-en-1", "language": "en", "text": "Hello, what is the compensation price for mango in Bac Ninh?", "expect_chitchat": False},
        {"id": "neg-en-2", "language": "en", "text": "Thanks, what European standard do DQ mirrors comply with?", "expect_chitchat": False},
        {"id": "neg-en-3", "language": "en", "text": "What is the resistivity of Aluminium at 20 C in Table 7.3?", "expect_chitchat": False},
        {"id": "neg-en-4", "language": "en", "text": "How many shares does Kim Myung Joo hold in Mirae?", "expect_chitchat": False},
    ]

    return {
        "version": "viedocbench-v2",
        "description": (
            "Stratified 50-PDF Vietnamese scanned OCR RAG benchmark covering 29/50 unique target PDFs "
            "(58% of corpus) across all 6 domains and 3 sources (meddies, mdpvi, vidocparse), capped at "
            "<= 3 test cases per file for unbiased end-to-end RAG evaluation."
        ),
        "cases": cases,
        "chitchat_cases": chitchat_cases,
    }


def main() -> None:
    suite = build()
    ing = json.loads(CORPUS_50.read_text(encoding="utf-8"))
    ing_filenames = {d["filename"] for d in ing["documents"]}

    seen_ids = set()
    test_doc_counts: Counter[str] = Counter()
    all_doc_counts: Counter[str] = Counter()
    cat_split_counts: Counter[tuple[str, str]] = Counter()
    dom_test_counts: Counter[str] = Counter()

    for c in suite["cases"]:
        assert c["id"] not in seen_ids, f"Duplicate case id: {c['id']}"
        seen_ids.add(c["id"])
        cat_split_counts[(c["category"], c["split"])] += 1
        if c["split"] == "test" and c["category"] != "unanswerable":
            dom_test_counts[c["domain"]] += 1
        for title in c["relevant_titles"]:
            assert title in ing_filenames, f"Target PDF {title} not in 50 ingested PDFs!"
            all_doc_counts[title] += 1
            if c["split"] == "test":
                test_doc_counts[title] += 1

    max_test_per_file = max(test_doc_counts.values())
    total_test_ans = sum(1 for c in suite["cases"] if c["split"] == "test" and c["category"] != "unanswerable")
    total_test = sum(1 for c in suite["cases"] if c["split"] == "test")
    total_tune = sum(1 for c in suite["cases"] if c["split"] == "tune")

    assert max_test_per_file <= 3, f"Single-file concentration too high: {test_doc_counts.most_common(3)}"

    OUTPUT.write_text(json.dumps(suite, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT}")
    print(f"Total RAG cases: {len(suite['cases'])} (test={total_test} [{total_test_ans} ans + {total_test - total_test_ans} unans], tune={total_tune})")
    print(f"Chitchat cases: {len(suite['chitchat_cases'])}")
    print(f"Unique target PDFs: ALL={len(all_doc_counts)}/50 ({len(all_doc_counts)/50:.1%}), TEST={len(test_doc_counts)}/50 ({len(test_doc_counts)/50:.1%})")
    print(f"Max test cases per single PDF: {max_test_per_file}/{total_test_ans} ({max_test_per_file/total_test_ans:.1%})")
    print("Test domains:", dict(sorted(dom_test_counts.items())))
    print("Categories (test/tune):")
    for cat in sorted({k[0] for k in cat_split_counts}):
        print(f"  {cat:15s}: test={cat_split_counts[(cat, 'test')]:2d}, tune={cat_split_counts[(cat, 'tune')]:2d}")
    print("Top 5 test docs:", test_doc_counts.most_common(5))


if __name__ == "__main__":
    main()
