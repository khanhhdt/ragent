import hashlib
import io
import os
import re
import zipfile
from functools import lru_cache
from pathlib import Path, PurePath
from uuid import NAMESPACE_URL, uuid5

from lxml import etree, html
from opentelemetry.trace import get_current_span
from pypdf import PdfReader
from pypdf.errors import LimitReachedError, PdfReadError

from ragent.config import Settings
from ragent.indexes import Chunk
from ragent.observability import operation

FORMATS = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".html": "text/html",
}
CHUNK_MAX_TOKENS = 256
BGE_TOKENIZER_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"


class InvalidDocument(ValueError):
    pass


def upload_metadata(filename: str, content: bytes, maximum: int) -> tuple[str, str, str]:
    filename = PurePath(filename.replace("\\", "/")).name
    extension = PurePath(filename).suffix.lower()
    if not filename or len(filename) > 255 or re.search(r"[\x00-\x1f\x7f]", filename):
        raise InvalidDocument("invalid_filename")
    if extension not in FORMATS:
        raise InvalidDocument("unsupported_format")
    if not content or len(content) > maximum:
        raise InvalidDocument("invalid_size")
    if extension == ".pdf" and not content[:1024].lstrip().startswith(b"%PDF-"):
        raise InvalidDocument("invalid_pdf")
    if extension == ".docx" and not content.startswith(b"PK\x03\x04"):
        raise InvalidDocument("invalid_docx")
    return filename, FORMATS[extension], hashlib.sha256(content).hexdigest()


def extract_chunks(
    content: bytes, filename: str, tenant_id: str, version_id: str, settings: Settings,
) -> list[Chunk]:
    try:
        document = document_for_chunking(content, filename, settings)
    except InvalidDocument:
        raise
    except LimitReachedError as error:
        raise InvalidDocument("pdf_parse_limit_exceeded") from error
    except (ValueError, KeyError, EOFError, PdfReadError, zipfile.BadZipFile) as error:
        raise InvalidDocument("invalid_document") from error

    if document is None:
        raise InvalidDocument("empty_document")
    is_pdf = PurePath(filename).suffix.lower() == ".pdf"
    with operation("docling_chunk"):
        chunker = docling_chunker(settings.embedding_model_path)
        chunks = []
        for chunk in chunker.chunk(dl_doc=document):
            if not (text := " ".join(chunker.contextualize(chunk=chunk).split())):
                continue
            # The index stores one page number, so keep the first source page of a PDF chunk.
            page = next((prov.page_no for item in chunk.meta.doc_items for prov in item.prov), None) if is_pdf else None
            chunk_id = str(uuid5(NAMESPACE_URL, f"ragent:{version_id}:{len(chunks)}"))
            chunks.append(Chunk(chunk_id, tenant_id, version_id, text, page))
    if not chunks:
        raise InvalidDocument("empty_document")
    return chunks


def document_for_chunking(content: bytes, filename: str, settings: Settings):
    extension = PurePath(filename).suffix.lower()
    if extension == ".pdf":
        validate_pdf(content, settings.max_pages)
    elif extension == ".docx":
        validate_docx(content, settings.max_upload_bytes)
    elif extension in {".html", ".htm"}:
        # Preserve parsing for .htm versions accepted before upload support was removed.
        content = prepare_html(content)
        filename = PurePath(filename).with_suffix(".html").name
    elif extension == ".txt":
        from docling_core.types.doc import DocItemLabel, DoclingDocument

        document = DoclingDocument(name=filename)
        for paragraph in re.split(r"\n\s*\n", content.decode("utf-8-sig")):
            if paragraph.strip():
                document.add_text(label=DocItemLabel.PARAGRAPH, text=paragraph.strip())
        return document
    return convert_document(content, filename, settings) if content else None


@lru_cache(maxsize=2)
def docling_chunker(embedding_model_path: str | None):
    from docling.chunking import HybridChunker
    from docling_core.transforms.chunker.tokenizer.huggingface import HuggingFaceTokenizer

    if embedding_model_path:
        tokenizer = HuggingFaceTokenizer.from_pretrained(
            Path(embedding_model_path), max_tokens=CHUNK_MAX_TOKENS, local_files_only=True,
        )
    else:
        tokenizer = HuggingFaceTokenizer.from_pretrained(
            "BAAI/bge-m3", max_tokens=CHUNK_MAX_TOKENS, revision=BGE_TOKENIZER_REVISION,
            artifacts_path=os.environ.get("DOCLING_ARTIFACTS_PATH"),
        )
    return HybridChunker(tokenizer=tokenizer, always_emit_headings=True)


def validate_pdf(content: bytes, maximum_pages: int):
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted:
        raise InvalidDocument("encrypted_pdf")
    page_count = len(reader.pages)
    if page_count > maximum_pages:
        raise InvalidDocument("too_many_pages")
    if not page_count:
        raise InvalidDocument("empty_document")
    get_current_span().set_attribute("document.pdf_pages", page_count)


def validate_docx(content: bytes, maximum: int):
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(member.file_size for member in archive.infolist()) > maximum * 4:
            raise InvalidDocument("expanded_document_too_large")


@lru_cache(maxsize=2)
def docling_converter(ocr_enabled: bool):
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.backend_options import ThreadedDoclingParseBackendOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import (
        PdfPipelineOptions, TableFormerMode, TableStructureOptions, TesseractCliOcrOptions,
    )
    from docling.document_converter import DocumentConverter, PdfFormatOption

    return DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.HTML],
        format_options={InputFormat.PDF: PdfFormatOption(
            backend_options=ThreadedDoclingParseBackendOptions(parser_threads=2, max_concurrent_results=2),
            pipeline_options=PdfPipelineOptions(
                accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU),
                do_ocr=ocr_enabled,
                ocr_options=TesseractCliOcrOptions(lang=["vie", "eng"]),
                table_structure_options=TableStructureOptions(mode=TableFormerMode.FAST),
                ocr_batch_size=1,
                layout_batch_size=1,
                table_batch_size=1,
                queue_max_size=3,
                document_timeout=600,
            ),
        )},
    )


def convert_document(content: bytes, filename: str, settings: Settings):
    from docling.datamodel.base_models import ConversionStatus, FailureCategory
    from docling_core.types.io import DocumentStream

    with operation("docling_convert") as span:
        result = docling_converter(settings.ocr_enabled).convert(
            DocumentStream(name=filename, stream=io.BytesIO(content)),
            max_file_size=settings.max_upload_bytes, max_num_pages=settings.max_pages,
            raises_on_error=False,
        )
        if result.status != ConversionStatus.SUCCESS:
            if any(error.category == FailureCategory.TIMEOUT for error in result.errors):
                raise InvalidDocument("docling_timeout")
            if any(error.category == FailureCategory.INFERENCE_FAILURE for error in result.errors):
                raise RuntimeError("Docling model inference failed")
            raise InvalidDocument("invalid_document")
        if timing := result.timings.get("ocr"):
            span.set_attribute("document.docling_ocr_ms", sum(timing.times) * 1000)

    return result.document


def clean_html_body(content: bytes):
    try:
        content.decode("utf-8-sig")
    except UnicodeDecodeError:
        encoding = None
    else:
        encoding = "utf-8"
    parser = html.HTMLParser(encoding=encoding, no_network=True, remove_comments=True, remove_pis=True)
    try:
        document = html.document_fromstring(content, parser=parser)
    except (etree.ParserError, etree.XMLSyntaxError) as error:
        raise InvalidDocument("invalid_html") from error

    body = document.body
    if body is None or body.get("hidden") is not None:
        return None
    main_sections = body.xpath(".//main[not(@hidden)]")
    if len(main_sections) == 1:
        body = main_sections[0]
        # A saved page can retain a loading boundary and its streamed main content separately.
        boundaries = body.xpath(".//template[starts-with(@id, 'B:')]/@id")
        if len(boundaries) == 1 and not body.xpath(".//h1"):
            segment_id = "S:" + boundaries[0][2:]
            segments = document.xpath(".//div[@hidden and @id=$segment_id]", segment_id=segment_id)
            if len(segments) == 1 and segments[0].xpath(".//h1"):
                body = segments[0]
    for element in body.xpath(".//script | .//style | .//template | .//noscript | .//svg | .//*[@hidden]"):
        element.drop_tree()
    return body


def prepare_html(content: bytes) -> bytes:
    body = clean_html_body(content)
    if body is None or not body.text_content().strip():
        return b""
    # Keep words and identifiers contiguous when HTML applies inline formatting to only part of them.
    etree.strip_tags(body, "b", "em", "i", "small", "span", "strong", "u")
    body.tag = "div"
    body.attrib.pop("hidden", None)
    return b'<html><head><meta charset="utf-8"></head><body>' + html.tostring(
        body, encoding="utf-8", with_tail=False,
    ) + b"</body></html>"
