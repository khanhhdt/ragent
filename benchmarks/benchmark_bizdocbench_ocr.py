import argparse
import json
import re
import resource
import sys
import time
import unicodedata
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

BENCH_PKGS = "/work/artifacts/viedocbench/.ocr-bench-pkgs"
if Path(BENCH_PKGS).is_dir() and BENCH_PKGS not in sys.path:
    sys.path.append(BENCH_PKGS)

from rapidfuzz.distance import Levenshtein  # noqa: E402

BIZ_ROOT = Path("artifacts/bizdocbench")
DEFAULT_DOC_IDS = [
    "academic_002",
    "academic_006",
    "finance_002",
    "finance_004",
    "legal_009",
    "technical_002",
]

_WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[.,'-][A-Za-z0-9]+)*")
_NUM_RE = re.compile(r"\d")


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"-{3,}", " ", text)
    text = re.sub(r"[|*`#_~]+", " ", text)
    # Join hyphenated line breaks common in multi-column English PDFs
    text = re.sub(r"([A-Za-z])-\s+([A-Za-z])", r"\1\2", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def normalize_cell(cell: str) -> str:
    text = unicodedata.normalize("NFKC", str(cell or ""))
    text = re.sub(r"\s+", " ", text).strip().casefold()
    return text


def compute_content_metrics(pred_raw: str, gt_raw: str) -> dict:
    pred = normalize_text(pred_raw).casefold()
    gt = normalize_text(gt_raw).casefold()
    if not gt:
        return {"gt_chars": 0, "cer": 0.0, "wer": 0.0, "token_f1": 1.0, "word_recall": 1.0}

    cer = min(1.0, Levenshtein.distance(pred, gt) / len(gt))
    pred_w = _WORD_RE.findall(pred)
    gt_w = _WORD_RE.findall(gt)
    wer = min(1.0, Levenshtein.distance(pred_w, gt_w) / max(1, len(gt_w)))

    cp = Counter(pred_w)
    cg = Counter(gt_w)
    overlap = sum((cp & cg).values())
    prec = overlap / len(pred_w) if pred_w else 0.0
    rec = overlap / len(gt_w) if gt_w else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    return {
        "gt_chars": len(gt),
        "pred_chars": len(pred),
        "cer": round(cer, 4),
        "wer": round(wer, 4),
        "token_f1": round(f1, 4),
        "word_recall": round(rec, 4),
    }


def compute_table_metrics(page_mds: dict[int, str], page_table_mds: dict[int, str], gt_tables: list[dict]) -> dict:
    total_cells = 0
    hit_cells_page = 0
    hit_cells_table = 0
    total_num_cells = 0
    hit_num_cells = 0

    for tbl in gt_tables:
        pno = tbl.get("page")
        page_norm = normalize_text(page_mds.get(pno, "")).casefold()
        tbl_norm = normalize_text(page_table_mds.get(pno, "")).casefold()
        # Also prepare whitespace/comma-stripped version for numeric checks (e.g. "$ 209,586" vs "$209,586")
        page_compact = re.sub(r"[\s,$€£¥%()]+", "", page_norm)
        for row in tbl.get("rows") or []:
            for cell in row.get("cells") or []:
                c = normalize_cell(cell)
                if not c or c in {"-", "—", "n/a"}:
                    continue
                total_cells += 1
                c_compact = re.sub(r"[\s,$€£¥%()]+", "", c)
                in_page = (c in page_norm) or (len(c_compact) >= 2 and c_compact in page_compact)
                in_tbl = (c in tbl_norm) or (len(c_compact) >= 2 and c_compact in re.sub(r"[\s,$€£¥%()]+", "", tbl_norm))
                if in_page:
                    hit_cells_page += 1
                if in_tbl:
                    hit_cells_table += 1
                if _NUM_RE.search(c):
                    total_num_cells += 1
                    if in_page:
                        hit_num_cells += 1

    return {
        "gt_tables": len(gt_tables),
        "total_cells": total_cells,
        "cell_recall_page": round(hit_cells_page / total_cells, 4) if total_cells else None,
        "cell_recall_in_table": round(hit_cells_table / total_cells, 4) if total_cells else None,
        "numeric_cells": total_num_cells,
        "numeric_cell_recall": round(hit_num_cells / total_num_cells, 4) if total_num_cells else None,
    }


def compute_qa_evidence_metrics(full_md: str, chunk_texts: list[str], qa_data: dict) -> dict:
    full_norm = normalize_text(full_md).casefold()
    chunks_norm = [normalize_text(c).casefold() for c in chunk_texts]
    total_spans = 0
    found_in_doc = 0
    found_in_one_chunk = 0

    for q in qa_data.get("questions") or []:
        for ev in q.get("evidence") or []:
            span = normalize_text(ev.get("text", "")).casefold()
            if len(span) < 5:
                continue
            total_spans += 1
            if span in full_norm:
                found_in_doc += 1
            if any(span in ch for ch in chunks_norm):
                found_in_one_chunk += 1

    return {
        "evidence_spans": total_spans,
        "found_in_doc": found_in_doc,
        "found_in_one_chunk": found_in_one_chunk,
        "doc_survival_rate": round(found_in_doc / total_spans, 4) if total_spans else None,
        "chunk_survival_rate": round(found_in_one_chunk / total_spans, 4) if total_spans else None,
    }


_WORKER_CONVERTER = None
_WORKER_CHUNKER = None


def _init_worker(engine_name: str, table_mode: str):
    global _WORKER_CONVERTER, _WORKER_CHUNKER

    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.backend_options import ThreadedDoclingParseBackendOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        OcrMode,
        PdfPipelineOptions,
        RapidOcrOptions,
        TableFormerMode,
        TableStructureOptions,
        TesseractCliOcrOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from ragent.ingestion.documents import docling_chunker

    if engine_name == "tesseract":
        ocr_options = TesseractCliOcrOptions(lang=["vie", "eng"], mode=OcrMode.FULL_PAGE)
    elif engine_name == "ppocrv6-small":
        ocr_options = RapidOcrOptions(
            lang=["en"],
            backend="openvino",
            model_size="small",
            mode=OcrMode.FULL_PAGE,
        )
    else:
        raise ValueError(f"Unsupported engine: {engine_name}")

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


def _process_doc(doc_meta: dict) -> dict:
    from docling.datamodel.base_models import ConversionStatus

    pdf_path = BIZ_ROOT / doc_meta["path"]
    t0 = time.perf_counter()
    res = _WORKER_CONVERTER.convert(str(pdf_path), raises_on_error=False)
    convert_ms = (time.perf_counter() - t0) * 1000.0

    if res.status != ConversionStatus.SUCCESS or res.document is None:
        return {"doc_id": doc_meta["id"], "status": "failed", "convert_ms": round(convert_ms, 1)}

    ocr_timing = res.timings.get("ocr")
    ocr_ms = sum(ocr_timing.times) * 1000.0 if ocr_timing else 0.0
    layout_timing = res.timings.get("layout")
    layout_ms = sum(layout_timing.times) * 1000.0 if layout_timing else 0.0
    table_timing = res.timings.get("table_structure")
    table_ms = sum(table_timing.times) * 1000.0 if table_timing else 0.0

    doc = res.document
    tc0 = time.perf_counter()
    raw_chunks = list(_WORKER_CHUNKER.chunk(dl_doc=doc))
    chunk_texts = [_WORKER_CHUNKER.contextualize(chunk=ch) for ch in raw_chunks]
    chunk_ms = (time.perf_counter() - tc0) * 1000.0

    full_md = doc.export_to_markdown()
    page_mds: dict[int, str] = {}
    for pno in range(1, doc_meta["pages"] + 1):
        try:
            page_mds[pno] = doc.export_to_markdown(page_no=pno)
        except Exception:
            page_mds[pno] = ""

    page_table_mds: dict[int, str] = {}
    for tbl in getattr(doc, "tables", []):
        pno = tbl.prov[0].page_no if getattr(tbl, "prov", None) else None
        if pno is not None:
            try:
                tmd = tbl.export_to_markdown(doc=doc)
            except Exception:
                tmd = ""
            page_table_mds[pno] = (page_table_mds.get(pno, "") + "\n" + tmd).strip()

    # Evaluate against BizDocBench annotations if available
    did = doc_meta["id"]
    content_file = BIZ_ROOT / f"annotations/content/{did}.content.md"
    table_file = BIZ_ROOT / f"annotations/tables/{did}.tables.json"
    qa_file = BIZ_ROOT / f"annotations/qa/{did}.qa.json"

    content_metrics = (
        compute_content_metrics(full_md, content_file.read_text(encoding="utf-8"))
        if content_file.is_file() else None
    )
    table_metrics = (
        compute_table_metrics(page_mds, page_table_mds, json.loads(table_file.read_text(encoding="utf-8")))
        if table_file.is_file() else None
    )
    qa_metrics = (
        compute_qa_evidence_metrics(full_md, chunk_texts, json.loads(qa_file.read_text(encoding="utf-8")))
        if qa_file.is_file() else None
    )

    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    return {
        "doc_id": did,
        "domain": doc_meta["domain"],
        "filename": Path(doc_meta["path"]).name,
        "pages": doc_meta["pages"],
        "status": "ok",
        "convert_ms": round(convert_ms, 1),
        "ocr_ms": round(ocr_ms, 1),
        "layout_ms": round(layout_ms, 1),
        "table_ms": round(table_ms, 1),
        "chunk_ms": round(chunk_ms, 1),
        "chunks_total": len(chunk_texts),
        "worker_peak_rss_mb": round(rss_mb, 1),
        "content": content_metrics,
        "tables": table_metrics,
        "qa": qa_metrics,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engines", default="tesseract,ppocrv6-small")
    parser.add_argument("--doc-ids", default=",".join(DEFAULT_DOC_IDS))
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--table-mode", default="fast")
    parser.add_argument("--output", default="artifacts/bizdocbench-docling/ocr_bizdocbench_comparison.json")
    args = parser.parse_args()

    all_meta = {d["id"]: d for d in json.loads((BIZ_ROOT / "documents.json").read_text(encoding="utf-8"))}
    doc_ids = [d.strip() for d in args.doc_ids.split(",") if d.strip()]
    docs = [all_meta[d] for d in doc_ids]
    total_pages = sum(d["pages"] for d in docs)
    engines = [e.strip() for e in args.engines.split(",") if e.strip()]

    print(f"BizDocBench Full-Page OCR benchmark: {len(engines)} engines on {len(docs)} PDFs ({total_pages} pages)")
    report = {
        "config": {
            "engines": engines,
            "doc_ids": doc_ids,
            "num_pdfs": len(docs),
            "num_pages": total_pages,
            "ocr_mode": "full_page",
            "workers": args.workers,
            "table_mode": args.table_mode,
        },
        "results": {},
    }

    for engine in engines:
        print(f"\n================ ENGINE: {engine} ================", flush=True)
        t0 = time.perf_counter()
        per_doc = []
        with ProcessPoolExecutor(
            max_workers=args.workers,
            initializer=_init_worker,
            initargs=(engine, args.table_mode),
        ) as pool:
            futs = {pool.submit(_process_doc, d): d for d in docs}
            done = 0
            for fut in as_completed(futs):
                r = fut.result()
                per_doc.append(r)
                done += r.get("pages", 0)
                c_str = f"CER={r['content']['cer']*100:.2f}% TokF1={r['content']['token_f1']*100:.2f}%" if r.get("content") else ""
                t_str = f"TblCell={r['tables']['cell_recall_page']*100:.1f}% Num={r['tables']['numeric_cell_recall']*100:.1f}%" if r.get("tables") else ""
                q_str = f"EvChunk={r['qa']['found_in_one_chunk']}/{r['qa']['evidence_spans']}" if r.get("qa") else ""
                print(
                    f"  [{done:3}/{total_pages}] {r['doc_id']:14} ({r['pages']:2}p) "
                    f"conv={r['convert_ms']/1000:5.1f}s ocr={r['ocr_ms']/1000:5.1f}s rss={r['worker_peak_rss_mb']:.0f}MB | {c_str} {t_str} {q_str}",
                    flush=True,
                )

        wall_s = time.perf_counter() - t0
        per_doc.sort(key=lambda x: x["doc_id"])
        ok = [r for r in per_doc if r["status"] == "ok"]
        ok_pages = sum(r["pages"] for r in ok)

        c_docs = [r["content"] for r in ok if r.get("content")]
        t_docs = [r["tables"] for r in ok if r.get("tables")]
        q_docs = [r["qa"] for r in ok if r.get("qa")]

        mean = lambda vals: round(sum(vals) / len(vals), 4) if vals else None
        tot_cells = sum(t["total_cells"] for t in t_docs)
        tot_num = sum(t["numeric_cells"] for t in t_docs)
        tot_spans = sum(q["evidence_spans"] for q in q_docs)

        summary = {
            "ok_pdfs": len(ok),
            "pages": ok_pages,
            "wall_seconds": round(wall_s, 2),
            "wall_pages_per_sec": round(ok_pages / wall_s, 3) if wall_s else 0.0,
            "avg_convert_ms_per_page": round(sum(r["convert_ms"] for r in ok) / ok_pages, 1),
            "avg_ocr_ms_per_page": round(sum(r["ocr_ms"] for r in ok) / ok_pages, 1),
            "avg_chunk_ms_per_page": round(sum(r["chunk_ms"] for r in ok) / ok_pages, 1),
            "chunks_total": sum(r["chunks_total"] for r in ok),
            "worker_peak_rss_mb": max(r["worker_peak_rss_mb"] for r in ok),
            "content_docs": len(c_docs),
            "cer_macro": mean([c["cer"] for c in c_docs]),
            "wer_macro": mean([c["wer"] for c in c_docs]),
            "token_f1_macro": mean([c["token_f1"] for c in c_docs]),
            "word_recall_macro": mean([c["word_recall"] for c in c_docs]),
            "table_docs": len(t_docs),
            "table_cells_total": tot_cells,
            "table_cell_recall_micro": round(sum(round(t["cell_recall_page"] * t["total_cells"]) for t in t_docs) / tot_cells, 4) if tot_cells else None,
            "table_cell_in_table_micro": round(sum(round(t["cell_recall_in_table"] * t["total_cells"]) for t in t_docs) / tot_cells, 4) if tot_cells else None,
            "table_numeric_recall_micro": round(sum(round(t["numeric_cell_recall"] * t["numeric_cells"]) for t in t_docs) / tot_num, 4) if tot_num else None,
            "qa_evidence_spans": tot_spans,
            "qa_found_in_doc": sum(q["found_in_doc"] for q in q_docs),
            "qa_found_in_one_chunk": sum(q["found_in_one_chunk"] for q in q_docs),
            "qa_doc_survival_rate": round(sum(q["found_in_doc"] for q in q_docs) / tot_spans, 4) if tot_spans else None,
            "qa_chunk_survival_rate": round(sum(q["found_in_one_chunk"] for q in q_docs) / tot_spans, 4) if tot_spans else None,
        }
        report["results"][engine] = {"summary": summary, "per_doc": per_doc}
        print(f"SUMMARY [{engine}]:", json.dumps(summary, ensure_ascii=False), flush=True)
        Path(args.output).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"\nSaved report to {args.output}")


if __name__ == "__main__":
    main()
