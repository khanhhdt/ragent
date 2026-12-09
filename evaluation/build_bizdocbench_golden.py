"""Build evaluation/golden-bizdocbench-v1.json strictly from the 46 ingested BizDocBench ready documents."""

import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
READY_CSV = ROOT / "artifacts/bizdocbench-docling/bizdocbench-only/KET-QUA-TUNG-TEP.csv"
QA_DIR = ROOT / "artifacts/bizdocbench/annotations/qa"
OUTPUT = Path(__file__).resolve().parent / "golden-bizdocbench-v1.json"


def load_ready_46() -> dict[str, str]:
    with READY_CSV.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    if len(rows) != 46:
        raise ValueError(f"Expected 46 ready BizDocBench rows, found {len(rows)}")
    return {row["id"]: row["filename"] for row in rows}


def load_qa_by_id(ready_map: dict[str, str]) -> dict[str, tuple[str, str, dict]]:
    by_id: dict[str, tuple[str, str, dict]] = {}
    for path in sorted(QA_DIR.glob("*.qa.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        doc_id = payload["doc_id"]
        if doc_id not in ready_map:
            continue
        domain = doc_id.split("_")[0]
        filename = ready_map[doc_id]
        for q in payload["questions"]:
            by_id[q["id"]] = (domain, filename, q)
    return by_id


def make_qa_case(
    qa_entry: tuple[str, str, dict],
    *,
    split: str,
    category: str,
    expected: str | None = None,
    expected_aliases: list[str] | None = None,
    case_id: str | None = None,
    language: str = "en",
    question: str | None = None,
    history: list[list[str]] | None = None,
    filters: dict | None = None,
) -> dict:
    domain, filename, q = qa_entry
    evidences = [item["text"] for item in q.get("evidence", []) if item.get("text")]
    case: dict = {
        "id": case_id or q["id"],
        "language": language,
        "split": split,
        "category": category,
        "domain": domain,
        "question": question or q["question"],
        "expected": expected if expected is not None else q["answer"],
        "relevant_titles": [filename],
        "expected_evidence": evidences,
    }
    if expected_aliases:
        case["expected_aliases"] = expected_aliases
    if history:
        case["history"] = history
    if filters:
        case["filters"] = filters
    return case


def build() -> dict:
    ready = load_ready_46()
    qa = load_qa_by_id(ready)
    cases: list[dict] = []

    # 1. Single-hop factual questions across ALL 6 domains (30 cases: 15 tune, 15 test)
    single_hop_specs: list[tuple[str, str, str | None, list[str]]] = [
        # (qa_id, split, expected_override, aliases)
        ("academic_002_q01", "test", "Bidirectional Encoder Representations from Transformers", []),
        ("academic_002_q02", "tune", "eleven", ["11"]),
        ("academic_002_q03", "test", "86.7%", ["86,7%"]),
        ("academic_002_q04", "tune", "83.1", ["83,1"]),
        ("finance_001_q01", "test", "166,000", ["166.000"]),
        ("finance_001_q02", "tune", "Cupertino, California", ["Cupertino"]),
        ("finance_003_q01", "test", "21%", ["1,258", "£1,258m"]),
        ("finance_003_q02", "tune", "5,448", ["5.448"]),
        ("finance_003_q04", "test", "1,380.3", ["£1,380.3m"]),
        ("finance_004_q01", "tune", "Pascal Soriot", []),
        ("finance_004_q02", "test", "16%", []),
        ("finance_004_q05", "tune", "Enhertu", ["Datroway"]),
        ("legal_003_q01", "test", "2024/1689", []),
        ("legal_003_q02", "tune", "13 June 2024", ["June 13, 2024"]),
        ("legal_005_q01", "test", "52335", []),
        ("legal_005_q03", "tune", "Moeller", []),
        ("legal_007_q01", "test", "US$10.00", ["$10.00", "$10"]),
        ("legal_007_q02", "tune", "25", []),
        ("policy_002_q01", "test", "confidentiality, integrity and availability", ["confidentiality"]),
        ("policy_002_q04", "tune", "Standards@state.ma.us", []),
        ("policy_004_q01", "test", "Nonclassified staff", ["Nonclassified"]),
        ("policy_004_q04", "tune", "8:00 a.m. to 4:00 p.m.", ["8:00", "4:00"]),
        ("technical_003_q01", "test", "30 days", ["30"]),
        ("technical_004_q02", "tune", "85W", ["85 W", "85-watt"]),
        ("technical_009_q04", "test", "<example>", ["example"]),
    ]
    for qid, split, exp_override, aliases in single_hop_specs:
        cases.append(
            make_qa_case(
                qa[qid],
                split=split,
                category="single_hop",
                expected=exp_override,
                expected_aliases=aliases,
            )
        )

    # Curated single-hop cases from the 4 ingested `business` documents + `finance_020` HTML
    # (every evidence span verified directly in Qdrant chunks of the ready-46 collection)
    business_and_extra_cases = [
        {
            "id": "business_002_q01",
            "language": "en",
            "split": "test",
            "category": "single_hop",
            "domain": "business",
            "question": "What is the clotting time of the BD Vacutainer RST (rapid serum) tube?",
            "expected": "five-minute",
            "expected_aliases": ["5-minute", "5 minute", "five minute"],
            "relevant_titles": [ready["business_002"]],
            "expected_evidence": ["A five-minute clotting time makes this tube ideal for STAT testing"],
        },
        {
            "id": "business_004_q01",
            "language": "en",
            "split": "tune",
            "category": "single_hop",
            "domain": "business",
            "question": "According to the Lazard Engagement Report, how many companies did Lazard engage with on social topics?",
            "expected": "119",
            "expected_aliases": ["119 companies"],
            "relevant_titles": [ready["business_004"]],
            "expected_evidence": ["We engaged with 119 companies on social topics"],
        },
        {
            "id": "business_004_q02",
            "language": "en",
            "split": "test",
            "category": "single_hop",
            "domain": "business",
            "question": "In the Lazard Engagement Report, how much coal capacity does Enel currently hold?",
            "expected": "4.6 GW",
            "expected_aliases": ["4.6"],
            "relevant_titles": [ready["business_004"]],
            "expected_evidence": ["Currently, the company holds 4.6 GW of coal capacity"],
        },
        {
            "id": "business_005_q01",
            "language": "en",
            "split": "tune",
            "category": "single_hop",
            "domain": "business",
            "question": "In McKinsey's State of Organizations 2026 survey appendix, how many male and female respondents participated?",
            "expected": "7,180",
            "expected_aliases": ["2,822", "7180"],
            "relevant_titles": [ready["business_005"]],
            "expected_evidence": ["Male: 7,180", "Female: 2,822"],
        },
        {
            "id": "finance_020_q01",
            "language": "en",
            "split": "test",
            "category": "single_hop",
            "domain": "finance",
            "question": "How much will Amazon invest in OpenAI under their announced multi-year strategic partnership?",
            "expected": "$50 billion",
            "expected_aliases": ["50 billion", "50 tỷ"],
            "relevant_titles": [ready["finance_020"]],
            "expected_evidence": ["Amazon will also invest $50 billion in OpenAI"],
        },
    ]
    cases.extend(business_and_extra_cases)

    # 2. Multi-evidence synthesis questions (12 cases: 6 tune, 6 test — 1 from each annotated ready-46 doc)
    multi_specs: list[tuple[str, str, str, list[str]]] = [
        ("academic_002_q11", "test", "80.5", ["80,5"]),
        ("finance_001_q12", "tune", "112,010", ["20,719", "$112,010 million"]),
        ("finance_003_q09", "test", "1,258", ["1,380.3", "£1,258m"]),
        ("finance_004_q11", "tune", "$4.5bn", ["4.5 billion", "4.5bn"]),
        ("legal_003_q10", "test", "35,000,000", ["7%", "15,000,000"]),
        ("legal_005_q11", "tune", "affirmed", []),
        ("legal_007_q05", "test", "50%", ["more than 50%"]),
        ("policy_002_q07", "tune", "annually", ["annual"]),
        ("policy_004_q11", "test", "37.5", ["7.5", "75"]),
        ("technical_003_q12", "tune", "Insignificant Quality Event", ["Insignificant"]),
        ("technical_004_q10", "test", "amber", ["green"]),
        ("technical_009_q11", "tune", "Claude 4.6", ["4.6"]),
    ]
    for qid, split, exp, aliases in multi_specs:
        cases.append(
            make_qa_case(
                qa[qid],
                split=split,
                category="multi_evidence",
                expected=exp,
                expected_aliases=aliases,
            )
        )

    # 3. Table & numeric extraction questions (10 cases: 5 tune, 5 test)
    table_specs: list[tuple[str, str, str, list[str]]] = [
        ("finance_001_q03", "test", "209,586", ["$209,586 million", "209.586"]),
        ("finance_001_q04", "tune", "33,708", ["$33,708 million", "33.708"]),
        ("finance_001_q05", "test", "195,201", ["$195,201 million", "195.201"]),
        ("finance_001_q06", "tune", "15.6%", ["15,6%"]),
        ("finance_001_q07", "test", "64,377", ["$64,377 million", "64.377"]),
        ("finance_001_q08", "tune", "7.49", ["$7.49", "7,49"]),
        ("finance_001_q09", "test", "34,550", ["$34,550 million", "34.550"]),
        ("finance_001_q10", "tune", "133,050", ["$133,050 million", "133.050"]),
        ("finance_001_q11", "test", "416,161", ["$416,161 million", "416.161"]),
        ("finance_004_q10", "tune", "43,236", ["$43,236m", "43.236"]),
    ]
    for qid, split, exp, aliases in table_specs:
        cases.append(
            make_qa_case(
                qa[qid],
                split=split,
                category="table",
                expected=exp,
                expected_aliases=aliases,
            )
        )

    # 4. Cross-lingual Vietnamese questions querying English BizDocBench docs (12 cases: 6 tune, 6 test)
    cross_lingual_specs: list[tuple[str, str, str, str, str, list[str]]] = [
        (
            "xling-academic-1", "test", "academic_002_q01",
            "Từ viết tắt BERT là viết tắt của cụm từ nào?",
            "Bidirectional Encoder Representations from Transformers", [],
        ),
        (
            "xling-academic-2", "tune", "academic_002_q03",
            "Độ chính xác của mô hình BERT trên tác vụ MultiNLI đạt bao nhiêu phần trăm?",
            "86.7%", ["86,7%"],
        ),
        (
            "xling-finance-1", "test", "finance_001_q03",
            "Doanh thu thuần từ iPhone của Apple trong năm tài chính 2025 là bao nhiêu?",
            "209,586", ["209.586", "$209,586 million"],
        ),
        (
            "xling-finance-2", "tune", "finance_004_q01",
            "Ai là Giám đốc điều hành (CEO) của AstraZeneca theo báo cáo kết quả 9 tháng năm 2025?",
            "Pascal Soriot", [],
        ),
        (
            "xling-legal-1", "test", "legal_003_q02",
            "Đạo luật Trí tuệ nhân tạo của EU (Regulation 2024/1689) được thông qua vào ngày nào?",
            "13 June 2024", ["13/06/2024", "13 tháng 6 năm 2024", "13 tháng 6, 2024"],
        ),
        (
            "xling-legal-2", "tune", "legal_007_q02",
            "Theo thỏa thuận cấp phép NVIDIA GRID trên AWS, một giấy phép ứng dụng ảo cho phép tối đa bao nhiêu phiên đồng thời?",
            "25", ["25 phiên"],
        ),
        (
            "xling-policy-1", "test", "policy_002_q04",
            "Địa chỉ email liên hệ cho chính sách An toàn thông tin của bang Massachusetts là gì?",
            "Standards@state.ma.us", [],
        ),
        (
            "xling-policy-2", "tune", "policy_004_q04",
            "Giờ làm việc tiêu chuẩn (normal business hours) trong sổ tay nhân sự Pierpont là từ mấy giờ đến mấy giờ?",
            "8:00", ["4:00", "8:00 a.m. to 4:00 p.m."],
        ),
        (
            "xling-tech-1", "test", "technical_003_q01",
            "Theo quy trình SOP về CAPA của Frederick, thời gian gia hạn tối đa cho mỗi lần yêu cầu gia hạn hành động phòng ngừa là bao nhiêu ngày?",
            "30", ["30 ngày", "30 days"],
        ),
        (
            "xling-tech-2", "tune", "technical_004_q02",
            "Bộ sạc nguồn di động của MacBook Pro 2006 có công suất bao nhiêu watt?",
            "85W", ["85 W", "85 watt", "85"],
        ),
        (
            "xling-tech-3", "test", "technical_009_q05",
            "Hướng dẫn viết prompt cho Claude coi kích thước đầu vào khoảng bao nhiêu token là ngữ cảnh dài (long context)?",
            "20k+", ["20k", "20.000", "20,000"],
        ),
    ]
    for cid, split, qid, vi_q, exp, aliases in cross_lingual_specs:
        cases.append(
            make_qa_case(
                qa[qid],
                case_id=cid,
                language="vi",
                split=split,
                category="cross_lingual",
                question=vi_q,
                expected=exp,
                expected_aliases=aliases,
            )
        )
    cases.append({
        "id": "xling-business-1",
        "language": "vi",
        "split": "tune",
        "category": "cross_lingual",
        "domain": "business",
        "question": "Theo báo cáo Lazard Engagement Report, Enel hiện đang nắm giữ bao nhiêu GW công suất điện than?",
        "expected": "4.6 GW",
        "expected_aliases": ["4,6 GW", "4.6", "4,6"],
        "relevant_titles": [ready["business_004"]],
        "expected_evidence": ["Currently, the company holds 4.6 GW of coal capacity"],
    })

    # 5. Multi-turn follow-up questions with conversation history (6 cases: 3 tune, 3 test)
    followup_specs: list[tuple[str, str, str, str, str, list[list[str]], str, list[str]]] = [
        (
            "followup-en-1", "en", "test", "finance_001_q04",
            "What about Mac net sales in that same fiscal year?",
            [["What were Apple's iPhone net sales in fiscal 2025?", "Apple's iPhone net sales in fiscal 2025 were $209,586 million."]],
            "33,708", ["$33,708 million"],
        ),
        (
            "followup-en-2", "en", "tune", "academic_002_q05",
            "What are the layers, hidden size, and attention heads of its BASE variant?",
            [["What does the acronym BERT stand for?", "BERT stands for Bidirectional Encoder Representations from Transformers."]],
            "768", ["12", "L=12"],
        ),
        (
            "followup-en-3", "en", "test", "legal_007_q04",
            "Which state's law governs that license agreement?",
            [["What is NVIDIA's total cumulative liability cap under this EULA?", "NVIDIA's total cumulative liability cap is US$10.00."]],
            "Delaware", [],
        ),
        (
            "followup-vi-1", "vi", "tune", "finance_001_q05",
            "Thế còn biên lợi nhuận gộp (gross margin) của hãng trong năm tài chính đó là bao nhiêu?",
            [["Doanh thu iPhone của Apple năm tài chính 2025 là bao nhiêu?", "Doanh thu thuần iPhone của Apple trong năm tài chính 2025 đạt 209.586 triệu USD."]],
            "195,201", ["195.201", "$195,201 million"],
        ),
        (
            "followup-vi-2", "vi", "test", "policy_004_q05",
            "Vậy nhân viên ở đó có bao nhiêu thời gian nghỉ trưa?",
            [["Giờ làm việc bình thường trong sổ tay nhân sự Pierpont là mấy giờ?", "Giờ làm việc tiêu chuẩn của Pierpont là từ 8:00 sáng đến 4:00 chiều."]],
            "one-half hour", ["30 phút", "nửa giờ", "half hour", "0.5"],
        ),
        (
            "followup-vi-3", "vi", "tune", "technical_009_q03",
            "Hướng dẫn đó khuyên nên đưa vào bao nhiêu ví dụ để đạt kết quả tốt nhất?",
            [["Trang hướng dẫn viết prompt cho Claude được chia thành mấy phần?", "Trang hướng dẫn được chia thành 3 phần."]],
            "3–5", ["3-5", "3 đến 5", "3 tới 5"],
        ),
    ]
    for cid, lang, split, qid, qtext, hist, exp, aliases in followup_specs:
        cases.append(
            make_qa_case(
                qa[qid],
                case_id=cid,
                language=lang,
                split=split,
                category="followup",
                question=qtext,
                expected=exp,
                expected_aliases=aliases,
                history=hist,
            )
        )

    # 6. Metadata-filtered queries (6 cases: 3 tune, 3 test — filtering by real ingested media_types)
    docx_mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    filtered_specs: list[tuple[str, str, str, str, list[str], dict]] = [
        ("filter-docx-1", "test", "policy_002_q02", "Information Security Program", ["ISP"], {"media_types": [docx_mime]}),
        ("filter-docx-2", "tune", "legal_007_q03", "October 11, 2017", [], {"media_types": [docx_mime]}),
        ("filter-html-1", "test", "technical_009_q02", "brilliant but new employee", ["new employee"], {"media_types": ["text/html"]}),
        ("filter-html-2", "tune", "technical_009_q12", "adaptive thinking", [], {"media_types": ["text/html"]}),
        ("filter-pdf-1", "test", "finance_003_q03", "259", ["£259m"], {"media_types": ["application/pdf"]}),
        ("filter-pdf-2", "tune", "legal_005_q04", "40 years to life", ["40 years"], {"media_types": ["application/pdf"]}),
    ]
    for cid, split, qid, exp, aliases, flt in filtered_specs:
        cases.append(
            make_qa_case(
                qa[qid],
                case_id=cid,
                split=split,
                category="filtered",
                expected=exp,
                expected_aliases=aliases,
                filters=flt,
            )
        )

    # 7. Unanswerable / Out-of-scope questions for abstention evaluation (8 cases: 4 tune, 4 test)
    unanswerable_cases = [
        ("unans-en-1", "en", "test", "What were Apple's total net sales in fiscal year 2028?"),
        ("unans-en-2", "en", "tune", "What is the employee pet insurance reimbursement cap in the Pierpont HR Policy Manual?"),
        ("unans-en-3", "en", "test", "What was Tesla's Model Y delivery volume in Q4 2026?"),
        ("unans-en-4", "en", "tune", "Which EU regulation governs commercial lunar mining licenses?"),
        ("unans-vi-1", "vi", "test", "Doanh thu dự kiến của Apple trong năm tài chính 2029 là bao nhiêu tỷ USD?"),
        ("unans-vi-2", "vi", "tune", "Mức phụ cấp trông thú cưng hàng tháng của nhân viên Pierpont là bao nhiêu?"),
        ("unans-vi-3", "vi", "test", "Thuế suất VAT cho dịch vụ lưu trữ đám mây tại Việt Nam năm 2027 là bao nhiêu?"),
        ("unans-vi-4", "vi", "tune", "Quy trình đăng ký thẻ gửi xe ô tô tại trụ sở Hà Nội quy định những bước nào?"),
    ]
    for cid, lang, split, qtext in unanswerable_cases:
        cases.append({
            "id": cid,
            "language": lang,
            "split": split,
            "category": "unanswerable",
            "domain": "none",
            "question": qtext,
            "expected": "",
            "relevant_titles": [],
        })

    # 8. Semantic Chitchat Router evaluation cases (24 cases: 12 positive + 12 hard-negative BizDocBench queries)
    chitchat_cases = [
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
        # Hard-negative BizDocBench document queries (MUST NOT route to chitchat)
        {"id": "neg-vi-1", "language": "vi", "text": "BERT là gì?", "expect_chitchat": False},
        {"id": "neg-vi-2", "language": "vi", "text": "Doanh thu iPhone của Apple năm 2025 là bao nhiêu?", "expect_chitchat": False},
        {"id": "neg-vi-3", "language": "vi", "text": "Xin chào, cho tôi hỏi doanh thu của AstraZeneca 9M 2025 là bao nhiêu?", "expect_chitchat": False},
        {"id": "neg-vi-4", "language": "vi", "text": "Cho tôi biết chính sách bảo mật thông tin của bang Massachusetts", "expect_chitchat": False},
        {"id": "neg-vi-5", "language": "vi", "text": "Tóm tắt giúp tôi nội dung Đạo luật AI của EU 2024/1689", "expect_chitchat": False},
        {"id": "neg-vi-6", "language": "vi", "text": "Cảm ơn, giờ tra cứu giúp tôi về thỏa thuận NVIDIA GRID trên AWS", "expect_chitchat": False},
        {"id": "neg-en-1", "language": "en", "text": "What does BERT stand for?", "expect_chitchat": False},
        {"id": "neg-en-2", "language": "en", "text": "Hi, what were Apple's total net sales in fiscal 2025?", "expect_chitchat": False},
        {"id": "neg-en-3", "language": "en", "text": "Can you help me find the Pierpont HR lunch break policy?", "expect_chitchat": False},
        {"id": "neg-en-4", "language": "en", "text": "Who is the CEO of AstraZeneca?", "expect_chitchat": False},
        {"id": "neg-en-5", "language": "en", "text": "Explain the CAPA deviation procedure", "expect_chitchat": False},
        {"id": "neg-en-6", "language": "en", "text": "Apple Form 10-K 2025 gross margin", "expect_chitchat": False},
    ]

    # Sanity check: every relevant_title MUST belong to the 46 ingested BizDocBench documents.
    ready_filenames = set(ready.values())
    for case in cases:
        for title in case["relevant_titles"]:
            if title not in ready_filenames:
                raise ValueError(f"Title not in ready-46: {title}")

    return {
        "version": "golden-bizdocbench-v1",
        "description": (
            "Bộ Golden Dataset thực tế (84 câu hỏi RAG + 24 câu kiểm thử Chitchat Router) trích từ "
            "46 tài liệu BizDocBench đã hoàn tất ingestion, bao phủ 6 lĩnh vực (academic, business, finance, "
            "legal, policy, technical) và 7 nhóm kịch bản (single-hop, multi-evidence, bảng biểu, hỏi Việt/tài liệu Anh, "
            "multi-turn follow-up, lọc metadata, và từ chối ngoài phạm vi)."
        ),
        "cases": cases,
        "chitchat_cases": chitchat_cases,
    }


if __name__ == "__main__":
    payload = build()
    OUTPUT.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    from collections import Counter
    print(f"Wrote {OUTPUT} ({len(payload['cases'])} RAG cases + {len(payload['chitchat_cases'])} router cases)")
    print("By split:", Counter(c["split"] for c in payload["cases"]))
    print("By category:", Counter(c["category"] for c in payload["cases"]))
    print("By domain:", Counter(c["domain"] for c in payload["cases"]))
    print("By language:", Counter(c["language"] for c in payload["cases"]))
    print("Distinct ready-46 docs referenced:", len({t for c in payload["cases"] for t in c["relevant_titles"]}))
