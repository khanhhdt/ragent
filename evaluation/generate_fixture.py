"""Build the versioned synthetic corpus and its annotated questions."""
import json
from pathlib import Path

FACTS = [
    ("purchase-approval", "thời hạn duyệt mua hàng", "purchase approval deadline", "48 giờ", "48 hours"),
    ("remote-work", "hạn mức làm từ xa", "remote work allowance", "2 ngày mỗi tuần", "2 days per week"),
    ("travel-meals", "mức ăn công tác", "travel meal allowance", "450.000 VND", "450,000 VND"),
    ("backup-retention", "thời hạn lưu bản sao lưu", "backup retention period", "35 ngày", "35 days"),
    ("password-reset", "thời hạn liên kết đặt lại mật khẩu", "password reset link expiry", "20 phút", "20 minutes"),
    ("expense-receipts", "hạn nộp hóa đơn", "expense receipt submission deadline", "7 ngày làm việc", "7 business days"),
    ("office-hours", "giờ mở cửa văn phòng", "office opening time", "08:30", "08:30"),
    ("support-hours", "giờ bắt đầu hỗ trợ cuối tuần", "weekend support start time", "09:15", "09:15"),
    ("equipment-return", "hạn trả thiết bị", "equipment return deadline", "3 ngày làm việc", "3 business days"),
    ("security-incident", "hạn báo cáo sự cố bảo mật", "security incident reporting deadline", "30 phút", "30 minutes"),
    ("expense-audit", "chu kỳ kiểm toán chi phí", "expense audit frequency", "mỗi quý", "every quarter"),
    ("trial-licenses", "thời hạn bản quyền dùng thử", "trial license duration", "14 ngày", "14 days"),
    ("meeting-rooms", "giới hạn đặt phòng họp", "meeting room booking limit", "90 phút", "90 minutes"),
    ("account-review", "chu kỳ rà soát tài khoản", "account review frequency", "60 ngày", "60 days"),
    ("desk-reservation", "thời gian đặt chỗ ngồi trước", "desk reservation lead time", "5 ngày", "5 days"),
    ("vendor-renewal", "thời hạn báo gia hạn nhà cung cấp", "vendor renewal notice period", "45 ngày", "45 days"),
    ("course-budget", "ngân sách học tập", "training budget", "8.000.000 VND", "8,000,000 VND"),
    ("temporary-access", "thời hạn quyền truy cập tạm thời", "temporary access expiry", "72 giờ", "72 hours"),
    ("file-transfer", "giới hạn kích thước chuyển tệp", "file transfer size limit", "250 MB", "250 MB"),
    ("equipment-warranty", "thời hạn bảo hành thiết bị", "equipment warranty term", "18 tháng", "18 months"),
    ("expense-filing", "kỳ hạn quyết toán công tác", "travel expense settlement deadline", "10 ngày làm việc", "10 business days"),
    ("call-oncall", "thời gian phản hồi trực sự cố", "on-call response time", "12 phút", "12 minutes"),
    ("visitor-pass", "thời hạn thẻ khách", "visitor badge duration", "8 giờ", "8 hours"),
    ("timesheet-lock", "giờ khóa bảng công", "timesheet lock time", "17:45", "17:45"),
]

UNSUPPORTED = [
    ("tiền bồi thường thú cưng", "pet insurance reimbursement"),
    ("hoàn tiền mua vé tàu vũ trụ", "space flight refund"),
    ("ngày ra mắt dây chuyền xe điện", "electric vehicle production launch date"),
    ("hạn sử dụng gói bảo hiểm nha khoa", "dental insurance expiration"),
    ("điểm trúng tuyển chương trình sinh viên", "student program admission score"),
    ("mức trợ cấp thuê nhà", "housing subsidy amount"),
    ("hạn đóng phí đỗ xe tháng", "monthly parking fee due date"),
    ("giá thay khóa căn hộ", "apartment lock replacement price"),
    ("thời hạn hủy hội nghị mùa hè", "summer conference cancellation deadline"),
    ("mức thưởng giới thiệu khách hàng", "customer referral bonus"),
    ("ngân sách chuyển văn phòng sang Hà Nội", "office relocation budget for Hanoi"),
    ("giá cước chuyển phát quốc tế", "international shipping rates"),
]


def generate(directory: Path):
    documents = []
    cases = []
    for number, (key, vi, en, value_vi, value_en) in enumerate(FACTS, 1):
        title = f"{key}.txt"
        documents.append({
            "title": title,
            "text": f"Chính sách nội bộ. Quy định về {vi} là {value_vi}.\n\n"
                    f"Internal policy. The {en} is {value_en}.\n",
        })
        questions = (
            ("vi", f"Quy định về {vi} là bao nhiêu?", value_vi),
            ("vi", f"Tôi muốn biết {vi} theo chính sách nội bộ.", value_vi),
            ("en", f"What is the {en}?", value_en),
            ("en", f"Find the policy value for the {en}.", value_en),
        )
        for phrase, (language, question, expected) in enumerate(questions, 1):
            cases.append({
                "id": f"{key}-{phrase}", "language": language, "split": "test" if number % 3 == 0 else "tune",
                "question": question, "expected": expected, "relevant_titles": [title],
            })
    for number, (vi, en) in enumerate(UNSUPPORTED, 1):
        for language, question in (("vi", f"Quy định về {vi} là gì?"), ("en", f"What is the {en}?")):
            cases.append({
                "id": f"unsupported-{number}-{language}", "language": language,
                "split": "test" if number % 3 == 0 else "tune", "question": question,
                "expected": "", "relevant_titles": [],
            })
    for name, payload in (
        ("golden-v1.json", {"version": "golden-v1", "cases": cases}),
        ("corpus-v1.json", {"version": "corpus-v1", "documents": documents}),
    ):
        (directory / name).write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    generate(Path(__file__).parent)
