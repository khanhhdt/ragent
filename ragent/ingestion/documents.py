import hashlib
import io
import re
import subprocess
import time
import zipfile
from pathlib import PurePath
from uuid import NAMESPACE_URL, uuid5

from docx import Document as WordDocument
from docx.table import Table
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from ragent.config import Settings
from ragent.indexes import Chunk

FORMATS = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
}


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
    if extension == ".pdf" and not content.startswith(b"%PDF-"):
        raise InvalidDocument("invalid_pdf")
    if extension == ".docx" and not content.startswith(b"PK\x03\x04"):
        raise InvalidDocument("invalid_docx")
    return filename, FORMATS[extension], hashlib.sha256(content).hexdigest()


def extract_chunks(
    content: bytes, filename: str, tenant_id: str, version_id: str, settings: Settings
) -> list[Chunk]:
    extension = PurePath(filename).suffix.lower()
    try:
        if extension == ".pdf":
            pages = pdf_pages(content, settings)
        elif extension == ".docx":
            pages = [(None, docx_text(content, settings.max_upload_bytes))]
        else:
            pages = [(None, content.decode("utf-8-sig"))]
    except InvalidDocument:
        raise
    except (OSError, ValueError, KeyError, RuntimeError, EOFError, PdfReadError, zipfile.BadZipFile) as error:
        raise InvalidDocument("invalid_document") from error

    chunks = []
    for page, text in pages:
        for part in split_text(text):
            chunk_id = str(uuid5(NAMESPACE_URL, f"ragent:{version_id}:{len(chunks)}"))
            chunks.append(Chunk(chunk_id, tenant_id, version_id, part, page))
    if not chunks:
        raise InvalidDocument("empty_document")
    return chunks


def split_text(text: str):
    words = text.split()
    start = 0
    while start < len(words):
        end = min(start + 210, len(words))
        # Bound unusually long OCR tokens as well as the number of words.
        sentence = " ".join(word[:300] for word in words[start:end])
        for offset in range(0, len(sentence), 1100):
            yield sentence[offset:offset + 1100]
        if end == len(words):
            break
        start = end - 30


def pdf_pages(content: bytes, settings: Settings):
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted:
        raise InvalidDocument("encrypted_pdf")
    if len(reader.pages) > settings.max_pages:
        raise InvalidDocument("too_many_pages")
    pages = [(index, page.extract_text() or "") for index, page in enumerate(reader.pages, 1)]
    missing = [index for index, text in pages if not text.strip()]
    if not missing or not settings.ocr_enabled:
        return pages

    from pypdfium2 import PdfDocument

    pdf = PdfDocument(content)
    try:
        deadline = time.monotonic() + 120
        scanned = {}
        for index in missing:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise InvalidDocument("ocr_budget_exceeded")
            scanned[index] = ocr_page(pdf, index - 1, timeout=min(15, remaining))
    finally:
        pdf.close()
    return [(index, scanned.get(index, text)) for index, text in pages]


def ocr_page(pdf, index: int, timeout: float) -> str:
    page = pdf[index]
    bitmap = None
    try:
        scale = min(2.5, 3500 / max(page.get_size()))
        bitmap = page.render(scale=scale)
        image = io.BytesIO()
        bitmap.to_pil().save(image, format="PNG")
        try:
            result = subprocess.run(
                ["tesseract", "stdin", "stdout", "-l", "vie+eng"],
                input=image.getvalue(), capture_output=True, timeout=timeout, check=True,
            )
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError, FileNotFoundError) as error:
            raise InvalidDocument("ocr_failed") from error
        return result.stdout.decode("utf-8")
    finally:
        if bitmap:
            bitmap.close()
        page.close()


def docx_text(content: bytes, maximum: int) -> str:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(member.file_size for member in archive.infolist()) > maximum * 4:
            raise InvalidDocument("expanded_document_too_large")
    document = WordDocument(io.BytesIO(content))
    blocks = (
        "\n".join(" | ".join(cell.text for cell in row.cells) for row in block.rows)
        if isinstance(block, Table) else block.text
        for block in document.iter_inner_content()
    )
    return "\n".join(blocks)
