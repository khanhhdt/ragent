import argparse
import html as html_lib
import json
import os
import re
import resource
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

# Append isolated bench packages AFTER container site-packages so numpy/pillow/opencv ABI stays intact.
BENCH_PKGS = "/work/artifacts/viedocbench/.ocr-bench-pkgs"
if Path(BENCH_PKGS).is_dir() and BENCH_PKGS not in sys.path:
    sys.path.append(BENCH_PKGS)

from rapidfuzz.distance import Levenshtein  # noqa: E402

ROOT = Path("artifacts/viedocbench")
RAW_ROOT = ROOT / "raw"

ENGINES = ("tesseract", "ppocrv6-tiny", "ppocrv6-small", "ppocrv6-medium")

# Ground-truth categories in OmniDocBench / MDPBench that represent readable page content.
OMNI_SKIP_CATEGORIES = {"abandon", "figure"}

_TAG_RE = re.compile(r"<[^>]+>")
_TABLE_RE = re.compile(r"<table\b.*?</table>", re.IGNORECASE | re.DOTALL)
_SKELETON_TAG_RE = re.compile(r"</?(?:table|thead|tbody|tr|th|td)\b[^>]*>", re.IGNORECASE)
_WORD_RE = re.compile(r"\w+", re.UNICODE)


def strip_html(raw: str) -> str:
    text = html_lib.unescape(raw or "")
    text = _TAG_RE.sub(" ", text)
    return normalize_text(text)


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "")
    # Remove markdown table borders/separators and formatting symbols that aren't prose characters
    text = re.sub(r"-{3,}", " ", text)
    text = re.sub(r"[|*`#_~]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def strip_vietnamese_diacritics(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped)


def table_skeleton(html_str: str) -> list[str]:
    tokens = []
    for match in _SKELETON_TAG_RE.findall(html_str or ""):
        low = match.lower()
        # Keep tag name + rowspan/colspan presence
        tag = re.match(r"</?([a-z]+)", low).group(1)
        closing = "/" if low.startswith("</") else ""
        span_sig = ""
        if not closing and tag in {"td", "th"}:
            rs = re.search(r'rowspan=["\']?(\d+)', low)
            cs = re.search(r'colspan=["\']?(\d+)', low)
            if rs and int(rs.group(1)) > 1:
                span_sig += f":r{rs.group(1)}"
            if cs and int(cs.group(1)) > 1:
                span_sig += f":c{cs.group(1)}"
        tokens.append(f"{closing}{tag}{span_sig}")
    return tokens


def compute_text_metrics(pred_raw: str, gt_raw: str) -> dict:
    pred = normalize_text(pred_raw)
    gt = normalize_text(gt_raw)
    gt_chars = len(gt)
    if gt_chars == 0:
        return {
            "gt_chars": 0,
            "pred_chars": len(pred),
            "cer": 0.0 if not pred else 1.0,
            "cer_nodiac": 0.0 if not pred else 1.0,
            "wer": 0.0 if not pred else 1.0,
            "token_f1": 1.0 if not pred else 0.0,
            "diacritic_acc": None,
        }

    pred_l = pred.casefold()
    gt_l = gt.casefold()
    char_dist = Levenshtein.distance(pred_l, gt_l)
    cer = min(1.0, char_dist / gt_chars)

    pred_nd = strip_vietnamese_diacritics(pred_l)
    gt_nd = strip_vietnamese_diacritics(gt_l)
    cer_nodiac = min(1.0, Levenshtein.distance(pred_nd, gt_nd) / max(1, len(gt_nd)))

    pred_words = _WORD_RE.findall(pred_l)
    gt_words = _WORD_RE.findall(gt_l)
    wer = min(1.0, Levenshtein.distance(pred_words, gt_words) / max(1, len(gt_words)))

    # Multiset token F1 (insensitive to column reading order flips)
    c_pred = Counter(pred_words)
    c_gt = Counter(gt_words)
    overlap = sum((c_pred & c_gt).values())
    prec = overlap / len(pred_words) if pred_words else 0.0
    rec = overlap / len(gt_words) if gt_words else 0.0
    token_f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0

    # Diacritic accuracy on words whose stripped-diacritic base matches a GT Vietnamese word with diacritics
    gt_diac_words = Counter(w for w in gt_words if strip_vietnamese_diacritics(w) != w)
    if gt_diac_words:
        pred_by_base: dict[str, Counter[str]] = defaultdict(Counter)
        for w in pred_words:
            pred_by_base[strip_vietnamese_diacritics(w)][w] += 1
        matched_base = 0
        exact_diac = 0
        for w, count in gt_diac_words.items():
            base = strip_vietnamese_diacritics(w)
            avail_base = sum(pred_by_base[base].values())
            used_base = min(count, avail_base)
            matched_base += used_base
            used_exact = min(count, pred_by_base[base][w])
            exact_diac += used_exact
        diacritic_acc = exact_diac / matched_base if matched_base > 0 else 0.0
    else:
        diacritic_acc = None

    return {
        "gt_chars": gt_chars,
        "pred_chars": len(pred),
        "cer": round(cer, 4),
        "cer_nodiac": round(cer_nodiac, 4),
        "wer": round(wer, 4),
        "token_f1": round(token_f1, 4),
        "diacritic_acc": round(diacritic_acc, 4) if diacritic_acc is not None else None,
    }


def compute_table_metrics(pred_tables_html: list[str], gt_tables_html: list[str]) -> dict | None:
    if not gt_tables_html:
        return None
    detected = len(pred_tables_html) > 0
    gt_text = normalize_text(" ".join(strip_html(t) for t in gt_tables_html)).casefold()
    pred_text = normalize_text(" ".join(strip_html(t) for t in pred_tables_html)).casefold()
    if not gt_text:
        text_sim = 1.0 if not pred_text else 0.0
    else:
        text_sim = max(0.0, 1.0 - Levenshtein.distance(pred_text, gt_text) / len(gt_text))

    gt_skel = [tok for t in gt_tables_html for tok in table_skeleton(t)]
    pred_skel = [tok for t in pred_tables_html for tok in table_skeleton(t)]
    if not gt_skel:
        struct_sim = 1.0 if not pred_skel else 0.0
    else:
        struct_sim = max(0.0, 1.0 - Levenshtein.distance(pred_skel, gt_skel) / max(len(gt_skel), len(pred_skel)))

    return {
        "gt_tables": len(gt_tables_html),
        "pred_tables": len(pred_tables_html),
        "detected": detected,
        "table_text_sim": round(text_sim, 4),
        "table_struct_sim": round(struct_sim, 4),
    }


def load_ground_truth_index() -> dict[str, tuple[str, list[str]]]:
    """Return sample_id -> (plain_text, list_of_table_htmls)."""
    gt_index: dict[str, tuple[str, list[str]]] = {}

    # 1. meddies
    for line in (RAW_ROOT / "meddies/data.jsonl").open(encoding="utf-8"):
        obj = json.loads(line)
        sid = f"meddies/{obj['sample_id']}"
        raw_html = obj.get("gt_html") or ""
        tables = _TABLE_RE.findall(raw_html)
        gt_index[sid] = (strip_html(raw_html), tables)

    # 2. mdpvi (keyed by image filename in gt.json)
    mdp_gt_by_img: dict[str, dict] = {}
    for entry in json.loads((RAW_ROOT / "mdpvi/gt.json").read_text(encoding="utf-8")):
        img_name = Path(entry["page_info"]["image_path"]).name
        mdp_gt_by_img[img_name] = entry

    def extract_omni(entry: dict) -> tuple[str, list[str]]:
        dets = list(entry.get("layout_dets") or [])
        dets.sort(key=lambda d: (d.get("order") is None, d.get("order") or 0, d.get("anno_id") or 0))
        parts: list[str] = []
        tables: list[str] = []
        for d in dets:
            cat = d.get("category_type")
            if cat in OMNI_SKIP_CATEGORIES:
                continue
            if d.get("html"):
                tables.append(d["html"])
                parts.append(strip_html(d["html"]))
            elif d.get("text"):
                parts.append(d["text"])
            elif d.get("latex"):
                parts.append(d["latex"])
        return normalize_text(" ".join(parts)), tables

    page_map = json.loads((ROOT / "page_map.json").read_text(encoding="utf-8"))
    for pm in page_map:
        sid = pm["sample_id"]
        if sid in gt_index:
            continue
        if pm["subset"] == "mdpvi":
            key = pm["gt"]["key"]
            entry = mdp_gt_by_img.get(key)
            if entry:
                gt_index[sid] = extract_omni(entry)
        elif pm["subset"] == "vidocparse":
            gt_file = RAW_ROOT / pm["gt"]["file"]
            data = json.loads(gt_file.read_text(encoding="utf-8"))
            entry = data[0] if isinstance(data, list) else data
            gt_index[sid] = extract_omni(entry)

    return gt_index


# Per-worker cached converter + chunker
_WORKER_CONVERTER = None
_WORKER_CHUNKER = None
_WORKER_ENGINE = None


def _init_worker(engine_name: str, table_mode: str):
    global _WORKER_CONVERTER, _WORKER_CHUNKER, _WORKER_ENGINE
    _WORKER_ENGINE = engine_name

    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.backend_options import ThreadedDoclingParseBackendOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        PdfPipelineOptions,
        RapidOcrOptions,
        TableFormerMode,
        TableStructureOptions,
        TesseractCliOcrOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from ragent.ingestion.documents import docling_chunker

    if engine_name == "tesseract":
        ocr_options = TesseractCliOcrOptions(lang=["vie", "eng"])
    elif engine_name.startswith("ppocrv6-"):
        size = engine_name.split("-", 1)[1]
        ocr_options = RapidOcrOptions(
            lang=["vi"],
            backend="openvino",
            model_size=size,
        )
    else:
        raise ValueError(f"Unknown engine: {engine_name}")

    resolved_table_mode = TableFormerMode.ACCURATE if table_mode == "accurate" else TableFormerMode.FAST
    _WORKER_CONVERTER = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={
            InputFormat.PDF: PdfFormatOption(
                backend_options=ThreadedDoclingParseBackendOptions(parser_threads=2, max_concurrent_results=2),
                pipeline_options=PdfPipelineOptions(
                    accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU),
                    do_ocr=True,
                    ocr_options=ocr_options,
                    table_structure_options=TableStructureOptions(mode=resolved_table_mode),
                    ocr_batch_size=1,
                    layout_batch_size=1,
                    table_batch_size=1,
                    queue_max_size=3,
                    document_timeout=900,
                ),
            )
        },
    )
    _WORKER_CHUNKER = docling_chunker(None, 256)


def _process_one_pdf(task: dict) -> dict:
    from docling.datamodel.base_models import ConversionStatus
    from docling_core.types.doc import DocItemLabel

    pdf_path = ROOT / task["path"]
    t0 = time.perf_counter()
    res = _WORKER_CONVERTER.convert(str(pdf_path), raises_on_error=False)
    convert_ms = (time.perf_counter() - t0) * 1000.0

    if res.status != ConversionStatus.SUCCESS or res.document is None:
        errors = [str(e) for e in (getattr(res, "errors", None) or [])]
        return {
            "doc_id": task["id"],
            "status": "failed",
            "error": "; ".join(errors)[:400],
            "convert_ms": round(convert_ms, 2),
            "pages": [],
        }

    ocr_timing = res.timings.get("ocr")
    ocr_ms = sum(ocr_timing.times) * 1000.0 if ocr_timing else 0.0
    layout_timing = res.timings.get("layout")
    layout_ms = sum(layout_timing.times) * 1000.0 if layout_timing else 0.0
    table_timing = res.timings.get("table_structure")
    table_ms = sum(table_timing.times) * 1000.0 if table_timing else 0.0

    doc = res.document
    # Run Ragent's HybridChunker to measure full ingestion parse+chunk pipeline
    tc0 = time.perf_counter()
    chunks = list(_WORKER_CHUNKER.chunk(dl_doc=doc))
    chunk_ms = (time.perf_counter() - tc0) * 1000.0

    chunks_per_page: Counter[int] = Counter()
    for ch in chunks:
        pnos = {prov.page_no for item in ch.meta.doc_items for prov in item.prov if prov.page_no is not None}
        for p in pnos:
            chunks_per_page[p] += 1

    # Extract per-page Markdown text & HTML tables from DoclingDocument
    page_texts: dict[int, str] = {}
    page_tables: dict[int, list[str]] = defaultdict(list)

    for tbl in getattr(doc, "tables", []):
        pno = tbl.prov[0].page_no if getattr(tbl, "prov", None) else None
        if pno is not None:
            try:
                page_tables[pno].append(tbl.export_to_html(doc=doc))
            except Exception:
                try:
                    page_tables[pno].append(tbl.export_to_html())
                except Exception:
                    pass

    for pno in range(1, task["pages"] + 1):
        try:
            md = doc.export_to_markdown(page_no=pno)
        except TypeError:
            # Fallback: collect items belonging to pno in reading order
            parts = []
            for item, _level in doc.iterate_items():
                prov = getattr(item, "prov", None) or []
                if any(pr.page_no == pno for pr in prov):
                    if getattr(item, "label", None) == DocItemLabel.TABLE:
                        try:
                            parts.append(item.export_to_markdown(doc=doc))
                        except Exception:
                            pass
                    elif getattr(item, "text", None):
                        parts.append(item.text)
            md = "\n".join(parts)
        page_texts[pno] = md

    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    return {
        "doc_id": task["id"],
        "domain": task["domain"],
        "sub_group": task["sub_group"],
        "status": "ok",
        "num_pages": task["pages"],
        "convert_ms": round(convert_ms, 2),
        "ocr_ms": round(ocr_ms, 2),
        "layout_ms": round(layout_ms, 2),
        "table_ms": round(table_ms, 2),
        "chunk_ms": round(chunk_ms, 2),
        "chunks_total": len(chunks),
        "worker_peak_rss_mb": round(rss_mb, 1),
        "pages": [
            {
                "page_no": pno,
                "pred_text": page_texts.get(pno, ""),
                "pred_tables_html": page_tables.get(pno, []),
                "chunks": chunks_per_page.get(pno, 0),
            }
            for pno in range(1, task["pages"] + 1)
        ],
    }


def select_documents(all_docs: list[dict], args) -> list[dict]:
    if args.doc_ids:
        wanted = set(args.doc_ids.split(","))
        return [d for d in all_docs if d["id"] in wanted]
    if args.max_pdfs_per_subgroup > 0:
        by_sg: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for d in all_docs:
            by_sg[(d["domain"], d["sub_group"])].append(d)
        selected = []
        for key in sorted(by_sg):
            selected.extend(by_sg[key][: args.max_pdfs_per_subgroup])
        return selected
    return all_docs


def aggregate_metrics(page_records: list[dict]) -> dict:
    if not page_records:
        return {}
    n = len(page_records)
    mean = lambda vals: round(sum(vals) / len(vals), 4) if vals else None
    diac_vals = [r["diacritic_acc"] for r in page_records if r["diacritic_acc"] is not None]
    tbl_recs = [r["table"] for r in page_records if r["table"] is not None]
    out = {
        "pages": n,
        "cer": mean([r["cer"] for r in page_records]),
        "cer_nodiac": mean([r["cer_nodiac"] for r in page_records]),
        "wer": mean([r["wer"] for r in page_records]),
        "token_f1": mean([r["token_f1"] for r in page_records]),
        "diacritic_acc": mean(diac_vals),
        "non_empty_rate": round(sum(1 for r in page_records if r["pred_chars"] > 0) / n, 4),
    }
    if tbl_recs:
        out["table_pages"] = len(tbl_recs)
        out["table_detect_recall"] = round(sum(1 for t in tbl_recs if t["detected"]) / len(tbl_recs), 4)
        out["table_text_sim"] = mean([t["table_text_sim"] for t in tbl_recs])
        out["table_struct_sim"] = mean([t["table_struct_sim"] for t in tbl_recs])
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engines", default=",".join(ENGINES))
    parser.add_argument("--doc-ids", default="")
    parser.add_argument("--max-pdfs-per-subgroup", type=int, default=0)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--table-mode", default="fast", choices=("fast", "accurate"))
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--output", default="artifacts/viedocbench/ocr_benchmark_report.json")
    args = parser.parse_args()

    all_docs = json.loads((ROOT / "documents.json").read_text(encoding="utf-8"))
    page_map = json.loads((ROOT / "page_map.json").read_text(encoding="utf-8"))
    pm_lookup = {(p["doc_id"], p["page_no"]): p for p in page_map}
    gt_index = load_ground_truth_index()

    docs = select_documents(all_docs, args)
    total_pages = sum(d["pages"] for d in docs)
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]
    print(f"Benchmarking {len(engines)} engines on {len(docs)} PDFs ({total_pages} pages), workers={args.workers}")

    out_path = Path(args.output)
    if args.resume and out_path.is_file():
        report = json.loads(out_path.read_text(encoding="utf-8"))
    else:
        report = {
            "config": {
                "engines": engines,
                "num_pdfs": len(docs),
                "num_pages": total_pages,
                "workers": args.workers,
                "table_mode": args.table_mode,
                "doc_ids": [d["id"] for d in docs],
            },
            "results": {},
        }

    for engine in engines:
        if args.resume and engine in report["results"]:
            print(f"\nSkipping already completed engine: {engine}", flush=True)
            continue
        print(f"\n================ ENGINE: {engine} ================", flush=True)

        t_engine_start = time.perf_counter()
        doc_results = []
        failed_docs = []
        with ProcessPoolExecutor(
            max_workers=args.workers,
            initializer=_init_worker,
            initargs=(engine, args.table_mode),
        ) as pool:
            futures = {pool.submit(_process_one_pdf, d): d for d in docs}
            done_pages = 0
            for fut in as_completed(futures):
                d = futures[fut]
                r = fut.result()
                doc_results.append(r)
                if r["status"] != "ok":
                    failed_docs.append({"doc_id": d["id"], "error": r.get("error")})
                    print(f"  [FAIL] {d['id']} ({d['pages']}p): {r.get('error')}", flush=True)
                else:
                    done_pages += r["num_pages"]
                    print(
                        f"  [{done_pages:4}/{total_pages}] {d['id']:18} ({r['num_pages']:2}p) "
                        f"conv={r['convert_ms']/1000:5.1f}s ocr={r['ocr_ms']/1000:5.1f}s "
                        f"chunks={r['chunks_total']:3} rss={r['worker_peak_rss_mb']:.0f}MB",
                        flush=True,
                    )

        wall_s = time.perf_counter() - t_engine_start
        ok_docs = [r for r in doc_results if r["status"] == "ok"]
        page_records = []
        for dr in ok_docs:
            for pr in dr["pages"]:
                pm = pm_lookup[(dr["doc_id"], pr["page_no"])]
                gt_text, gt_tables = gt_index.get(pm["sample_id"], ("", []))
                tm = compute_text_metrics(pr["pred_text"], gt_text)
                tblm = compute_table_metrics(pr["pred_tables_html"], gt_tables)
                page_records.append({
                    "doc_id": dr["doc_id"],
                    "page_no": pr["page_no"],
                    "sample_id": pm["sample_id"],
                    "domain": pm["domain"],
                    "subset": pm["subset"],
                    "sub_group": pm["sub_group"],
                    "attrs": pm["attrs"],
                    "tags": pm["tags"],
                    "chunks": pr["chunks"],
                    **tm,
                    "table": tblm,
                })

        ok_pages = sum(r["num_pages"] for r in ok_docs)
        sum_convert_ms = sum(r["convert_ms"] for r in ok_docs)
        sum_ocr_ms = sum(r["ocr_ms"] for r in ok_docs)
        sum_layout_ms = sum(r["layout_ms"] for r in ok_docs)
        sum_table_ms = sum(r["table_ms"] for r in ok_docs)
        sum_chunk_ms = sum(r["chunk_ms"] for r in ok_docs)
        total_chunks = sum(r["chunks_total"] for r in ok_docs)
        peak_rss = max((r["worker_peak_rss_mb"] for r in ok_docs), default=0.0)

        # Group breakdowns
        by_subset = {}
        for s in sorted({r["subset"] for r in page_records}):
            by_subset[s] = aggregate_metrics([r for r in page_records if r["subset"] == s])

        by_stratum = {}
        for key, pred in [
            ("meddies:text-only", lambda r: r["subset"] == "meddies" and r["attrs"].get("stratum") == "text-only"),
            ("meddies:table", lambda r: r["subset"] == "meddies" and r["attrs"].get("stratum") == "table"),
            ("meddies:table-span", lambda r: r["subset"] == "meddies" and r["attrs"].get("stratum") == "table-span"),
            ("meddies:tag_scan", lambda r: r["subset"] == "meddies" and "scan" in (r["tags"] or [])),
            ("meddies:tag_stamp_or_rot", lambda r: r["subset"] == "meddies" and any(t.startswith("stamp") or t.startswith("rotated") for t in (r["tags"] or []))),
            ("mdpvi:digital", lambda r: r["subset"] == "mdpvi" and r["attrs"].get("condition") == "digital"),
            ("mdpvi:camera_photo", lambda r: r["subset"] == "mdpvi" and r["attrs"].get("condition") == "photo"),
            ("vidocparse:financial_report", lambda r: r["subset"] == "vidocparse" and r["attrs"].get("category") == "financial_report"),
            ("vidocparse:other", lambda r: r["subset"] == "vidocparse" and r["attrs"].get("category") != "financial_report"),
        ]:
            sub = [r for r in page_records if pred(r)]
            if sub:
                by_stratum[key] = aggregate_metrics(sub)

        by_domain = {}
        for dom in sorted({r["domain"] for r in page_records}):
            by_domain[dom] = aggregate_metrics([r for r in page_records if r["domain"] == dom])

        report["results"][engine] = {
            "summary": {
                **aggregate_metrics(page_records),
                "ok_pdfs": len(ok_docs),
                "failed_pdfs": len(failed_docs),
                "wall_seconds": round(wall_s, 2),
                "wall_pages_per_sec": round(ok_pages / wall_s, 3) if wall_s > 0 else 0.0,
                "avg_convert_ms_per_page": round(sum_convert_ms / ok_pages, 1) if ok_pages else 0.0,
                "avg_ocr_ms_per_page": round(sum_ocr_ms / ok_pages, 1) if ok_pages else 0.0,
                "avg_layout_ms_per_page": round(sum_layout_ms / ok_pages, 1) if ok_pages else 0.0,
                "avg_table_ms_per_page": round(sum_table_ms / ok_pages, 1) if ok_pages else 0.0,
                "avg_chunk_ms_per_page": round(sum_chunk_ms / ok_pages, 1) if ok_pages else 0.0,
                "chunks_total": total_chunks,
                "chunks_per_page": round(total_chunks / ok_pages, 2) if ok_pages else 0.0,
                "worker_peak_rss_mb": peak_rss,
            },
            "failed_docs": failed_docs,
            "by_subset": by_subset,
            "by_stratum": by_stratum,
            "by_domain": by_domain,
        }
        print(f"SUMMARY [{engine}]:", json.dumps(report["results"][engine]["summary"], ensure_ascii=False), flush=True)
        # Incremental save after every engine so partial progress is never lost
        Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nSaved full benchmark report to {args.output}")


if __name__ == "__main__":
    main()
