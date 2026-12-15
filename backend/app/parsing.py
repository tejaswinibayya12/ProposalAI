"""Text extraction with page + section preservation. Returns chunks: {text, source, page, section}."""
import logging, re
from pathlib import Path

log = logging.getLogger(__name__)


def _chunks(text: str, source: str, page, section, size=1200, overlap=150):
    """Cut text into ~1200-character pieces. The 150-character overlap keeps sentences that sit on a boundary findable."""
    text = text.strip()
    step = size - overlap
    return [{"text": text[i:i + size], "source": source, "page": page, "section": section}
            for i in range(0, max(len(text) - overlap, 1), step)] if text else []


def parse_pdf(path: Path):
    import fitz
    out = []
    with fitz.open(path) as doc:
        for i, pg in enumerate(doc, 1):
            t = pg.get_text()
            if len(t.strip()) < 20:  # scanned page -> OCR
                try:
                    import pytesseract
                    from PIL import Image
                    import io
                    pix = pg.get_pixmap(dpi=200)
                    t = pytesseract.image_to_string(Image.open(io.BytesIO(pix.tobytes("png"))))
                except Exception:
                    t = ""
            m = re.search(r"^\s*(\d+(\.\d+)*\s+[A-Z][^\n]{3,80})$", t, re.M)
            out += _chunks(t, path.name, i, m.group(1).strip() if m else None)
    return out


def parse_docx(path: Path):
    from docx import Document
    d, out, sec, buf = Document(path), [], None, []
    for p in d.paragraphs:
        if p.style.name.lower().startswith("heading"):
            out += _chunks("\n".join(buf), path.name, None, sec)
            sec, buf = p.text.strip(), []
        elif p.text.strip():
            buf.append(p.text)
    out += _chunks("\n".join(buf), path.name, None, sec)
    for ti, t in enumerate(d.tables, 1):
        rows = [" | ".join(c.text.strip() for c in r.cells) for r in t.rows]
        out += _chunks("\n".join(rows), path.name, None, f"Table {ti}")
    return out


def parse_xlsx(path: Path):
    from openpyxl import load_workbook
    out = []
    wb = load_workbook(path, data_only=True, read_only=True)
    for ws in wb.worksheets:
        rows = [" | ".join("" if v is None else str(v) for v in r) for r in ws.iter_rows(values_only=True)]
        out += _chunks("\n".join(rows), path.name, None, ws.title)
    return out


def parse_pptx(path: Path):
    """One chunk group per slide; the slide number is stored as `page` so answers can cite 'slide 7'."""
    from pptx import Presentation
    out = []
    for i, slide in enumerate(Presentation(path).slides, 1):
        parts = []
        for sh in slide.shapes:
            if sh.has_text_frame:
                parts.append(sh.text_frame.text)
            if getattr(sh, "has_table", False) and sh.has_table:
                parts += [" | ".join(c.text.strip() for c in r.cells) for r in sh.table.rows]
        title = slide.shapes.title.text.strip() if slide.shapes.title is not None else None
        out += _chunks("\n".join(parts), path.name, i, title)
    return out


def parse_txt(path: Path):
    return _chunks(path.read_text(errors="ignore"), path.name, None, None)


PARSERS = {".pdf": parse_pdf, ".docx": parse_docx, ".xlsx": parse_xlsx, ".pptx": parse_pptx, ".txt": parse_txt}


# ---------- Azure AI Document Intelligence ---------------------------------------------------
DI_EXT = (".pdf", ".docx", ".pptx", ".xlsx")      # formats the "prebuilt-layout" model reads (txt is always read locally)


def _flatten_tables(md: str) -> str:
    """Document Intelligence writes tables as HTML. Turn them into 'cell | cell' rows (same format the local parsers use),
    which keeps rate tables readable for the Estimation agent's rate parser."""
    def one(m):
        rows = re.findall(r"<tr>(.*?)</tr>", m.group(0), re.S)
        return "\n".join(" | ".join(re.sub(r"<[^>]+>", "", c).strip().replace("\n", " ") for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)) for r in rows)
    md = re.sub(r"<table>.*?</table>", one, md, flags=re.S)
    md = re.sub(r"<!--.*?-->", "", md, flags=re.S)                      # page-number / page-break comments
    return re.sub(r"</?fig(?:ure|caption)>", "", md)


def _di_chunks(content: str, page_spans: list, source: str):
    """content = markdown for the whole file; page_spans = [(page_number, offset, length)] telling where each page sits in it.
    Chunks keep the page (slide/sheet) number and the nearest markdown heading as `section`."""
    out, section = [], None
    for num, off, ln in page_spans or [(None, 0, len(content))]:
        text = _flatten_tables(content[off:off + ln])
        for part in re.split(r"(?m)^(?=#{1,3}\s)", text):                  # split just before each heading line
            m = re.match(r"#{1,3}\s+(.+)", part)
            if m:
                section = m.group(1).strip()
            out += _chunks(part, source, num, section)
    return out


def parse_with_doc_intelligence(path: Path):
    from azure.ai.documentintelligence import DocumentIntelligenceClient
    from azure.ai.documentintelligence.models import DocumentContentFormat
    from azure.core.credentials import AzureKeyCredential
    from . import config                                                   # imported here so this file stays importable without the SDK
    client = DocumentIntelligenceClient(config.DOCINTEL_ENDPOINT, AzureKeyCredential(config.DOCINTEL_KEY))
    with path.open("rb") as f:
        result = client.begin_analyze_document("prebuilt-layout", body=f, output_content_format=DocumentContentFormat.MARKDOWN,
                                               content_type="application/octet-stream").result()      # waits until Azure finishes
    spans = [(p.page_number, p.spans[0].offset, p.spans[0].length) for p in (result.pages or []) if p.spans]
    return _di_chunks(result.content or "", spans, path.name)


def parse_file(path: Path):
    """Document Intelligence first (when configured); on any error fall back to the local parser so an upload never dies on an Azure hiccup."""
    from . import config
    ext = path.suffix.lower()
    if ext not in PARSERS:
        raise ValueError(f"Unsupported file type: {ext}")
    if config.DOCINTEL_ENABLED and ext in DI_EXT:
        try:
            return parse_with_doc_intelligence(path)
        except Exception as e:
            log.warning("Document Intelligence failed for %s (%s); using local parser", path.name, e)
    return PARSERS[ext](path)
