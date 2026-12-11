import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from PIL import Image, ImageOps

RAW_ROOT = Path("artifacts/viedocbench/raw")
OUT_ROOT = Path("artifacts/viedocbench")
DOCS_ROOT = OUT_ROOT / "documents"

MAX_PAGES_PER_PDF = 25
MAX_BYTES_PER_PDF = 16 * 1024 * 1024  # Safely under Ragent's 20 MB upload limit
PDF_JPEG_QUALITY = 88
PDF_RESOLUTION = 150.0

MEDDIES_DOMAIN_RULES: dict[str, list[tuple[str, int]]] = {
    "finance": [
        (r"\bngân sách\b", 3), (r"\bbảng cân đối\b", 4), (r"\blưu chuyển tiền\b", 4),
        (r"\bbáo cáo tài chính\b", 4), (r"\bkết quả hoạt động kinh doanh\b", 4),
        (r"\bquyết toán\b", 3), (r"\bdự toán\b", 3), (r"\bnsđp\b|\bnsnn\b", 3),
        (r"\btài chính\b", 2), (r"\bkế toán\b", 3), (r"\bkiểm toán\b", 3),
        (r"\bdoanh thu\b", 2), (r"\blợi nhuận\b", 2), (r"\bcổ phiếu\b|\bcổ đông\b", 3),
        (r"\btài sản\b", 2), (r"\bnợ phải trả\b|\bvốn chủ sở hữu\b", 3),
        (r"\bthuế\b|\blãi suất\b|\btín dụng\b|\bchứng khoán\b", 2),
        (r"\bchi phí\b|\bkinh phí\b|\btỷ đồng\b|\btriệu đồng\b|\bvnđ\b|\bvnd\b", 1),
    ],
    "legal": [
        (r"\bnghị định\b", 4), (r"\bthông tư\b", 4), (r"\bbộ luật\b|\bpháp lệnh\b", 4),
        (r"\bhợp đồng\b", 4), (r"\bhiệp định\b", 4), (r"\btòa án\b|\bviện kiểm sát\b", 4),
        (r"\bđiều\s+\d+[\.:]?\b", 2), (r"\bkhoản\s+\d+\b", 2), (r"\bnghị quyết\b", 3),
        (r"\bluật\b|\bpháp luật\b", 2), (r"\bxử phạt\b|\bvi phạm\b|\btranh chấp\b", 3),
        (r"\bquyền và nghĩa vụ\b|\btrách nhiệm pháp lý\b|\bthi hành án\b", 3),
        (r"\bđiều lệ\b|\bcông chứng\b|\bchứng thực\b|\bhiến pháp\b", 3),
    ],
    "policy": [
        (r"\bubnd\b|\bủy ban nhân dân\b|\bhđnd\b|\bhội đồng nhân dân\b", 4),
        (r"\bcông văn\b|\bchỉ thị\b|\bthủ tướng\b|\bchính phủ\b", 3),
        (r"\bquyết định\b", 2), (r"\bquy chế\b|\bchính sách\b|\bkế hoạch\b", 2),
        (r"\bhành chính\b|\bquản lý nhà nước\b|\bthủ tục\b", 2),
        (r"\bđảng ủy\b|\bban chấp hành\b|\btỉnh ủy\b|\bhuyện ủy\b", 3),
        (r"\bsở\s+[a-zà-ỹ]+\b|\bphòng\s+[a-zà-ỹ]+\b", 1),
        (r"\bsử dụng đất\b|\bquy hoạch\b|\bdân số\b|\bphát hành\b", 2),
    ],
    "technical": [
        (r"\btcvn\b|\bqcvn\b|\btiêu chuẩn kỹ thuật\b", 4),
        (r"\bkỹ thuật\b|\bthi công\b|\bcông trình\b|\bhạ tầng\b", 3),
        (r"\bổ bi\b|\bđộng cơ\b|\bmáy móc\b|\bthiết bị\b|\bcảm biến\b|\bđiện áp\b|\bcông suất\b", 3),
        (r"\bphần mềm\b|\bthuật toán\b|\bhệ thống thông tin\b|\bcơ sở dữ liệu\b", 3),
        (r"\bkhám bệnh\b|\bchữa bệnh\b|\bbác s[ĩỹ]\b|\bbệnh viện\b|\bchẩn đoán\b|\bđiều trị\b", 4),
        (r"\blâm sàng\b|\bdược\b|\bthuốc\b|\by tế\b|\bbyt\b", 3),
        (r"\bthông số\b|\bnhiệt độ\b|\báp suất\b|\bvật liệu\b|\bthí nghiệm\b|\bkm\d+", 2),
    ],
    "academic": [
        (r"\bchuẩn đầu ra\b|\bmục tiêu đào tạo\b|\bchương trình đào tạo\b|\bcử nhân\b", 5),
        (r"\bđại học\b|\bsinh viên\b|\bhọc sinh\b|\bgiảng viên\b|\bgiáo viên\b", 3),
        (r"\bhọc phần\b|\btín chỉ\b|\bkhóa luận\b|\bluận văn\b|\bgiáo trình\b", 4),
        (r"\bđề thi\b|\bbài tập\b|\bcâu\s+\d+[\.:]|\btrắc nghiệm\b", 3),
        (r"\bnghiên cứu\b|\bphương pháp\b|\bđào tạo\b|\btrường\b", 1),
        (r"\bđại tạng kinh\b|\bphật\b|\bthiền\b|\bbồ tát\b|\bnhư lai\b", 4),
        (r"\btoán học\b|\bvật lý\b|\bhóa học\b|\blịch sử\b|\bvăn học\b", 2),
    ],
    "business": [
        (r"\bcông ty cổ phần\b|\bcông ty tnhh\b|\bdoanh nghiệp\b", 3),
        (r"\bthị trường\b|\bkhách hàng\b|\bsản phẩm\b|\bdịch vụ\b", 2),
        (r"\bkinh doanh\b|\bbán hàng\b|\bmarketing\b|\bthương hiệu\b|\bthương mại\b", 3),
        (r"\bchiến lược\b|\bquản trị\b|\bnhân sự\b|\bđối tác\b|\bnhà cung cấp\b", 2),
        (r"\bxuất khẩu\b|\bnhập khẩu\b|\bđơn hàng\b|\bgiá bán\b", 2),
    ],
}
COMPILED_RULES = {
    dom: [(re.compile(pat, re.IGNORECASE), weight) for pat, weight in rules]
    for dom, rules in MEDDIES_DOMAIN_RULES.items()
}

MDPVI_DOMAIN_MAP = {
    "financialreport": ("finance", "mdpvi_bctc"),
    "report": ("policy", "mdpvi_report"),
    "slide": ("business", "mdpvi_slide"),
    "magazine": ("business", "mdpvi_magazine"),
    "academicpaper": ("academic", "mdpvi_academic_paper"),
    "textbook": ("academic", "mdpvi_textbook"),
    "exampaper": ("academic", "mdpvi_exam_paper"),
    "book": ("academic", "mdpvi_book"),
    "comicbook": ("academic", "mdpvi_comicbook"),
}

VIDOCPARSE_DOMAIN_MAP = {
    "financial_report": ("finance", "vidocparse_bctc"),
    "ppt_slide": ("business", "vidocparse_slide"),
    "newspaper": ("business", "vidocparse_newspaper"),
    "academic_paper": ("academic", "vidocparse_academic_paper"),
    "textbook": ("academic", "vidocparse_textbook"),
    "exam_paper": ("academic", "vidocparse_exam_paper"),
}


def classify_meddies(gt_html: str) -> str:
    text = " ".join(re.sub(r"<[^>]+>", " ", gt_html or "").split())
    scores = {
        dom: sum(len(rx.findall(text)) * weight for rx, weight in rxs)
        for dom, rxs in COMPILED_RULES.items()
    }
    best_dom, best_score = max(scores.items(), key=lambda x: x[1])
    return best_dom if best_score > 0 else "business"


def load_selected_items() -> list[dict]:
    manifest_rows = [
        json.loads(line)
        for line in (RAW_ROOT / "manifest.jsonl").open(encoding="utf-8")
    ]
    vp_sel = json.loads((RAW_ROOT / "vidocparse_120_selection.json").read_text(encoding="utf-8"))
    vp_ids = {item["sample_id"] for item in vp_sel["samples"]}

    meddies_by_key: dict[str, dict] = {}
    for line in (RAW_ROOT / "meddies/data.jsonl").open(encoding="utf-8"):
        obj = json.loads(line)
        meddies_by_key[obj["sample_id"]] = obj

    items: list[dict] = []
    for row in manifest_rows:
        subset = row["subset"]
        if subset == "meddies":
            gt_key = row["gt"]["key"]
            meta = meddies_by_key[gt_key]
            domain = classify_meddies(meta.get("gt_html", ""))
            stratum = row["attrs"]["stratum"].replace("-", "_")
            sub_group = f"meddies_{stratum}"
            tags = list(meta.get("tags") or [])
            items.append({
                "sample_id": row["sample_id"],
                "subset": subset,
                "domain": domain,
                "sub_group": sub_group,
                "image": row["image"],
                "gt": row["gt"],
                "task": row["task"],
                "attrs": row["attrs"],
                "tags": tags,
                "sort_key": (domain, sub_group, row["sample_id"]),
            })
        elif subset == "mdpvi":
            doc_type = row["attrs"]["doc_type"]
            domain, sub_group = MDPVI_DOMAIN_MAP[doc_type]
            # Keep same logical document group together (digital + its 3 camera photos)
            cond_rank = 0 if row["attrs"]["condition"] == "digital" else 1
            items.append({
                "sample_id": row["sample_id"],
                "subset": subset,
                "domain": domain,
                "sub_group": sub_group,
                "image": row["image"],
                "gt": row["gt"],
                "task": row["task"],
                "attrs": row["attrs"],
                "tags": list(row["attrs"].get("capture") or []),
                "sort_key": (domain, sub_group, row["attrs"].get("group", ""), cond_rank, row["sample_id"]),
            })
        elif subset == "vidocparse" and row["sample_id"] in vp_ids:
            cat = row["attrs"]["category"]
            domain, sub_group = VIDOCPARSE_DOMAIN_MAP[cat]
            tags = [k for k in ("fuzzy_scan", "watermark", "colorful_background") if row["attrs"].get(k)]
            items.append({
                "sample_id": row["sample_id"],
                "subset": subset,
                "domain": domain,
                "sub_group": sub_group,
                "image": row["image"],
                "gt": row["gt"],
                "task": row["task"],
                "attrs": row["attrs"],
                "tags": tags,
                "sort_key": (domain, sub_group, row["sample_id"]),
            })

    items.sort(key=lambda x: x["sort_key"])
    return items


def save_pdf_batch(batch: list[dict], out_path: Path) -> tuple[int, str]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    images: list[Image.Image] = []
    try:
        for item in batch:
            img_path = RAW_ROOT / item["image"]
            with Image.open(img_path) as raw_im:
                im = ImageOps.exif_transpose(raw_im).convert("RGB")
                images.append(im)
        images[0].save(
            out_path,
            "PDF",
            save_all=True,
            append_images=images[1:],
            resolution=PDF_RESOLUTION,
            quality=PDF_JPEG_QUALITY,
        )
    finally:
        for im in images:
            im.close()
    data = out_path.read_bytes()
    return len(data), hashlib.sha256(data).hexdigest()


def split_into_sized_pdfs(group_items: list[dict], domain: str, sub_group: str) -> list[tuple[Path, list[dict], int, str]]:
    """Build PDFs respecting MAX_PAGES_PER_PDF and MAX_BYTES_PER_PDF."""
    # First chunk by MAX_PAGES_PER_PDF, then recursively halve if a PDF exceeds MAX_BYTES_PER_PDF.
    queue: list[list[dict]] = [
        group_items[i : i + MAX_PAGES_PER_PDF]
        for i in range(0, len(group_items), MAX_PAGES_PER_PDF)
    ]
    final_batches: list[tuple[list[dict], Path, int, str]] = []
    part_idx = 1
    while queue:
        batch = queue.pop(0)
        tmp_path = DOCS_ROOT / domain / f"{domain}_{sub_group}_{part_idx:02d}.pdf"
        size_bytes, sha = save_pdf_batch(batch, tmp_path)
        if size_bytes > MAX_BYTES_PER_PDF and len(batch) > 1:
            tmp_path.unlink(missing_ok=True)
            mid = len(batch) // 2
            queue.insert(0, batch[mid:])
            queue.insert(0, batch[:mid])
            continue
        final_batches.append((batch, tmp_path, size_bytes, sha))
        part_idx += 1

    # If only 1 part in this sub_group, keep clean _01 suffix for consistency
    return [(path, batch, size_bytes, sha) for batch, path, size_bytes, sha in final_batches]


def main():
    if DOCS_ROOT.exists():
        for old_pdf in DOCS_ROOT.rglob("*.pdf"):
            old_pdf.unlink()

    items = load_selected_items()
    print(f"Loaded total pages: {len(items)}")
    print("By subset:", Counter(x["subset"] for x in items))
    print("By domain:", Counter(x["domain"] for x in items))

    grouped: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for item in items:
        grouped[(item["domain"], item["sub_group"])].append(item)

    documents_manifest: list[dict] = []
    page_map: list[dict] = []
    domain_counters: Counter[str] = Counter()

    for (domain, sub_group) in sorted(grouped.keys()):
        group_items = grouped[(domain, sub_group)]
        built = split_into_sized_pdfs(group_items, domain, sub_group)
        for pdf_path, batch, size_bytes, sha in built:
            domain_counters[domain] += 1
            doc_id = f"vn_{domain}_{domain_counters[domain]:03d}"
            rel_path = pdf_path.relative_to(OUT_ROOT).as_posix()
            subsets = sorted({x["subset"] for x in batch})
            tag_counts = Counter(t for x in batch for t in x["tags"])
            documents_manifest.append({
                "id": doc_id,
                "domain": domain,
                "format": "pdf",
                "is_scanned_pdf": True,
                "source": "GreenNode/VieDocOCR-Benchmark",
                "subsets": subsets,
                "sub_group": sub_group,
                "filename": pdf_path.name,
                "path": rel_path,
                "pages": len(batch),
                "bytes": size_bytes,
                "sha256": sha,
                "top_tags": dict(tag_counts.most_common(8)),
            })
            for page_no, item in enumerate(batch, 1):
                page_map.append({
                    "doc_id": doc_id,
                    "domain": domain,
                    "pdf_path": rel_path,
                    "page_no": page_no,
                    "sample_id": item["sample_id"],
                    "subset": item["subset"],
                    "sub_group": item["sub_group"],
                    "raw_image": f"raw/{item['image']}",
                    "gt": item["gt"],
                    "task": item["task"],
                    "attrs": item["attrs"],
                    "tags": item["tags"],
                })
            print(f"  Created {doc_id:18} | {rel_path:62} | {len(batch):2} pages | {size_bytes/1e6:5.2f} MB")

    (OUT_ROOT / "documents.json").write_text(
        json.dumps(documents_manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    (OUT_ROOT / "page_map.json").write_text(
        json.dumps(page_map, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # Generate README.md summary
    total_pages = sum(d["pages"] for d in documents_manifest)
    total_bytes = sum(d["bytes"] for d in documents_manifest)
    by_dom_docs: dict[str, list[dict]] = defaultdict(list)
    for d in documents_manifest:
        by_dom_docs[d["domain"]].append(d)

    lines = [
        "# VieDocBench (Vietnamese Scanned PDF Benchmark)",
        "",
        "Tập tài liệu PDF scan tiếng Việt được tổ chức theo cấu trúc 6 lĩnh vực giống **BizDocBench**, tổng hợp từ `GreenNode/VieDocOCR-Benchmark`:",
        "",
        f"- **Tổng số tệp PDF scan (100% ảnh, không text layer):** `{len(documents_manifest)}` tệp",
        f"- **Tổng số trang:** `{total_pages}` trang (`973` `meddies` + `160` `mdpvi` + `120` `vidocparse` `source_split=test`, `seed=42`)",
        f"- **Tổng dung lượng PDF:** `{total_bytes / (1024 * 1024):.1f} MB` (mọi tệp đều `<= 16 MB` và `<= 25 trang` để upload trực tiếp vào Ragent)",
        "- **Metadata đối chiếu Ground Truth:**",
        "  - `documents.json`: danh sách toàn bộ tệp PDF theo định dạng manifest của BizDocBench.",
        "  - `page_map.json`: ánh xạ từng trang `(doc_id, pdf_path, page_no)` về đúng `sample_id` và nhãn gốc trong `raw/`.",
        "",
        "## Thống kê theo lĩnh vực",
        "",
        "| Lĩnh vực (`domain`) | Số tệp PDF | Số trang | Dung lượng (MB) | Nguồn thành phần |",
        "| :--- | :---: | :---: | :---: | :--- |",
    ]
    for dom in ("finance", "legal", "policy", "business", "academic", "technical"):
        dlist = by_dom_docs.get(dom, [])
        pcount = sum(d["pages"] for d in dlist)
        bmb = sum(d["bytes"] for d in dlist) / (1024 * 1024)
        subgroups = ", ".join(sorted({d["sub_group"] for d in dlist}))
        lines.append(f"| `{dom}` | {len(dlist)} | {pcount} | {bmb:.1f} | `{subgroups}` |")

    lines.extend(["", "## Danh sách chi tiết tệp PDF", "", "| ID | Lĩnh vực | Tệp PDF | Trang | Dung lượng | Nhóm nguồn |", "| :--- | :--- | :--- | :---: | :---: | :--- |"])
    for d in documents_manifest:
        lines.append(
            f"| `{d['id']}` | `{d['domain']}` | `{d['path']}` | {d['pages']} | {d['bytes']/(1024*1024):.2f} MB | `{d['sub_group']}` |"
        )

    (OUT_ROOT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nDONE: {len(documents_manifest)} PDFs, {total_pages} pages, {total_bytes/(1024*1024):.1f} MB total.")


if __name__ == "__main__":
    main()
