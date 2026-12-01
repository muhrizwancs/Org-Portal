"""Turn an uploaded file into searchable text chunks that remember their page number.

PDF  -> one page per PDF page (needs the `pypdf` package)
DOCX -> read directly from the file (no extra package); Word has no fixed pages, so no page number
TXT / MD / CSV -> plain text
Other types are stored for download but not searched.
"""
import io
import re
import xml.etree.ElementTree as ET
import zipfile

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_PDF_PAGES = 500
MAX_XML_BYTES = 30 * 1024 * 1024


def extract_pages(filename, data):
    """Return (pages, note). pages = [(page_number_or_None, text), ...]. note explains why a file isn't searchable."""
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    try:
        if ext == "pdf":
            pages, note = _pdf(data)
        elif ext == "docx":
            pages, note = _docx(data)
        elif ext in ("txt", "md", "csv"):
            pages, note = [(None, data.decode("utf-8", errors="replace"))], ""
        else:
            return [], "Stored for download only (this file type is not searchable by the assistant)."
    except Exception:  # noqa: BLE001  - a bad file must never break the upload
        return [], "Stored for download only (the text could not be read from this file)."
    if not any(t.strip() for _, t in pages):
        return [], note or "Stored for download only (no selectable text found; scanned file?)."
    return pages, ""


def _pdf(data):
    try:
        from pypdf import PdfReader
    except ImportError:
        return [], "Stored for download only. Run `pip install pypdf` to make PDFs searchable."
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:  # noqa: BLE001
            return [], "Stored for download only (the PDF is password protected)."
    pages = []
    for i, page in enumerate(reader.pages[:MAX_PDF_PAGES], start=1):
        pages.append((i, page.extract_text() or ""))
    return pages, ""


def _docx(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo("word/document.xml")
        if info.file_size > MAX_XML_BYTES:
            return [], "Stored for download only (the document is too large to index)."
        root = ET.fromstring(z.read("word/document.xml"))
    paras = []
    for p in root.iter(_W + "p"):
        text = "".join(t.text or "" for t in p.iter(_W + "t")).strip()
        if text:
            paras.append(text)
    return [(None, "\n".join(paras))], ""


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")


def _units(text):
    """Split page text into sentence-sized units: line breaks and sentence ends are natural boundaries."""
    units = []
    for line in re.split(r"\r?\n+", text):
        line = re.sub(r"\s+", " ", line).strip()
        if line:
            units.extend(u for u in _SENTENCE_END.split(line) if u.strip())
    return units


def chunk_pages_report(pages, size=80, step=60, max_chunks=600):
    """Split pages into chunks of about `size` words that start and end on sentence/line boundaries.

    The last unit of a chunk is repeated at the start of the next one (overlap), so an answer that sits on
    a boundary can still be found. A single unit longer than `size` words falls back to word windows
    (`size` words, moving `step`). Returns (chunks, truncated); truncated is True when `max_chunks` was
    reached and later text was NOT indexed, so callers can tell the admin instead of hiding it.
    """
    chunks = []
    for page, text in pages:
        buf, buf_words = [], 0

        def flush():
            nonlocal buf, buf_words
            if buf:
                chunks.append({"page": page, "text": " ".join(buf)})
            buf, buf_words = [], 0

        for unit in _units(text):
            words = unit.split(" ")
            if len(words) > size:                      # a very long unit: plain word windows
                flush()
                i = 0
                while i < len(words):
                    chunks.append({"page": page, "text": " ".join(words[i:i + size])})
                    if i + size >= len(words):
                        break
                    i += step
            else:
                if buf and buf_words + len(words) > size:
                    carry = buf[-1]
                    flush()
                    if len(carry.split(" ")) + len(words) <= size:
                        buf, buf_words = [carry], len(carry.split(" "))
                buf.append(unit)
                buf_words += len(words)
            if len(chunks) > max_chunks:
                return chunks[:max_chunks], True
        flush()
        if len(chunks) > max_chunks:
            return chunks[:max_chunks], True
    return chunks, False


def chunk_pages(pages, size=80, step=60, max_chunks=600):
    """Same as chunk_pages_report, returning only the chunks."""
    return chunk_pages_report(pages, size, step, max_chunks)[0]


def truncation_note(chunk_count, max_chunks=600):
    return (f"Only the first {chunk_count} text pieces were indexed (limit {max_chunks}); "
            "later content in this file is not searchable by the assistant. Split the file to index all of it.")
