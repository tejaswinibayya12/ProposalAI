import html
import stat
import zipfile
from pathlib import Path, PurePosixPath
from typing import BinaryIO
from xml.etree import ElementTree


PROJECT_DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", ".txt"}
MAX_ZIP_ENTRIES = 100
MAX_ZIP_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
PREVIEW_MAX_ROWS = 300
PREVIEW_MAX_COLUMNS = 30


def read_project_zip(source: BinaryIO, include_skipped: bool = False):
    source.seek(0)
    try:
        archive = zipfile.ZipFile(source)
    except (OSError, zipfile.BadZipFile) as exc:
        raise ValueError("The uploaded ZIP file is invalid.") from exc

    with archive:
        entries = archive.infolist()
        if len(entries) > MAX_ZIP_ENTRIES:
            raise ValueError(f"ZIP files may contain at most {MAX_ZIP_ENTRIES} entries.")
        if sum(entry.file_size for entry in entries) > MAX_ZIP_UNCOMPRESSED_BYTES:
            raise ValueError("The uncompressed ZIP contents exceed the 200 MB limit.")

        documents, skipped = [], []
        for entry in entries:
            if entry.is_dir():
                continue
            mode = (entry.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ValueError("ZIP files containing symbolic links are not supported.")

            name = PurePosixPath(entry.filename.replace("\\", "/")).name
            if not name:
                continue
            if Path(name).suffix.lower() not in PROJECT_DOCUMENT_EXTENSIONS:
                skipped.append((name, "Unsupported file type"))
                continue
            if entry.flag_bits & 0x1:
                raise ValueError("Encrypted ZIP entries are not supported.")
            try:
                data = archive.read(entry)
            except (RuntimeError, NotImplementedError, zipfile.BadZipFile) as exc:
                raise ValueError(f"Could not read {name} from the ZIP file.") from exc
            documents.append((name, data))

    if not documents and not include_skipped:
        raise ValueError("The ZIP must contain at least one PDF, DOCX, PPTX, XLSX, or TXT file.")
    return (documents, skipped) if include_skipped else documents


def _table_html(rows: list[list[object]]) -> str:
    if not rows:
        return ""
    rendered = []
    for row_index, row in enumerate(rows):
        tag = "th" if row_index == 0 else "td"
        cells = "".join(f"<{tag}>{html.escape(str(value if value is not None else ''))}</{tag}>" for value in row)
        rendered.append(f"<tr>{cells}</tr>")
    return f"<div class='table-wrap'><table>{''.join(rendered)}</table></div>"


def _docx_html(path: Path) -> str:
    from docx import Document

    document = Document(path)
    parts = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = paragraph.style.name if paragraph.style else ""
        if style.startswith("Heading"):
            level = style.removeprefix("Heading").strip()
            level = int(level) if level.isdigit() else 2
            level = min(max(level, 1), 6)
            parts.append(f"<h{level}>{html.escape(text)}</h{level}>")
        else:
            parts.append(f"<p>{html.escape(text)}</p>")
    for table in document.tables:
        rows = [[cell.text for cell in row.cells] for row in table.rows[:PREVIEW_MAX_ROWS]]
        parts.append(_table_html(rows))
        if len(table.rows) > PREVIEW_MAX_ROWS:
            parts.append(f"<p class='notice'>Preview limited to the first {PREVIEW_MAX_ROWS} table rows.</p>")
    return "".join(parts) or "<p>No readable text was found in this document.</p>"


def _xlsx_html(path: Path) -> str:
    from openpyxl import load_workbook

    workbook = load_workbook(path, data_only=True, read_only=True)
    parts = []
    try:
        for sheet in workbook.worksheets:
            parts.append(f"<h2>{html.escape(sheet.title)}</h2>")
            rows = [
                list(row)
                for row in sheet.iter_rows(
                    max_row=PREVIEW_MAX_ROWS,
                    max_col=PREVIEW_MAX_COLUMNS,
                    values_only=True,
                )
            ]
            parts.append(_table_html(rows))
            if (sheet.max_row or 0) > PREVIEW_MAX_ROWS or (sheet.max_column or 0) > PREVIEW_MAX_COLUMNS:
                parts.append("<p class='notice'>Preview is limited to 300 rows and 30 columns per sheet.</p>")
    finally:
        workbook.close()
    return "".join(parts) or "<p>This workbook contains no sheets.</p>"


def _pptx_html(path: Path) -> str:
    from pptx import Presentation

    presentation = Presentation(path)
    parts = []
    for slide_number, slide in enumerate(presentation.slides, 1):
        parts.append(f"<section><h2>Slide {slide_number}</h2>")
        for shape in slide.shapes:
            if getattr(shape, "has_table", False):
                parts.append(_table_html([[cell.text for cell in row.cells] for row in shape.table.rows]))
            elif getattr(shape, "has_text_frame", False):
                for line in shape.text_frame.text.splitlines():
                    if line.strip():
                        parts.append(f"<p>{html.escape(line.strip())}</p>")
        parts.append("</section>")
    return "".join(parts) or "<p>This presentation contains no readable text.</p>"


def _drawio_svg(path: Path) -> str:
    try:
        root = ElementTree.parse(path).getroot()
    except ElementTree.ParseError as exc:
        raise ValueError("The diagram XML is invalid and cannot be previewed.") from exc

    nodes = {}
    edges = []
    for cell in root.iter():
        if cell.tag.rsplit("}", 1)[-1] != "mxCell":
            continue
        geometry = next((child for child in cell if child.tag.rsplit("}", 1)[-1] == "mxGeometry"), None)
        if cell.get("vertex") == "1" and geometry is not None:
            try:
                nodes[cell.get("id", "")] = {
                    "x": float(geometry.get("x", "0")),
                    "y": float(geometry.get("y", "0")),
                    "width": float(geometry.get("width", "160")),
                    "height": float(geometry.get("height", "60")),
                    "label": cell.get("value", ""),
                }
            except ValueError:
                continue
        elif cell.get("edge") == "1":
            edges.append((cell.get("source"), cell.get("target"), cell.get("value", "")))

    if not nodes:
        labels = [html.escape(cell.get("value", "")) for cell in root.iter()
                  if cell.tag.rsplit("}", 1)[-1] == "mxCell" and cell.get("value")]
        return "<p>No diagram shapes were found.</p>" + ("<ul>" + "".join(f"<li>{label}</li>" for label in labels) + "</ul>" if labels else "")

    min_x = min(node["x"] for node in nodes.values())
    min_y = min(node["y"] for node in nodes.values())
    max_x = max(node["x"] + node["width"] for node in nodes.values())
    max_y = max(node["y"] + node["height"] for node in nodes.values())
    padding = 30
    width, height = max_x - min_x + padding * 2, max_y - min_y + padding * 2
    offset_x, offset_y = padding - min_x, padding - min_y
    svg = [
        f"<svg class='diagram' role='img' aria-label='Solution architecture preview' viewBox='0 0 {width:g} {height:g}'>",
        "<defs><marker id='arrow' markerWidth='10' markerHeight='7' refX='9' refY='3.5' orient='auto'><polygon points='0 0, 10 3.5, 0 7' fill='#64748b'/></marker></defs>",
    ]
    for source, target, label in edges:
        if source not in nodes or target not in nodes:
            continue
        left, right = nodes[source], nodes[target]
        x1 = left["x"] + left["width"] / 2 + offset_x
        y1 = left["y"] + left["height"] / 2 + offset_y
        x2 = right["x"] + right["width"] / 2 + offset_x
        y2 = right["y"] + right["height"] / 2 + offset_y
        svg.append(f"<line x1='{x1:g}' y1='{y1:g}' x2='{x2:g}' y2='{y2:g}' stroke='#64748b' stroke-width='2' marker-end='url(#arrow)'/>")
        if label:
            svg.append(f"<text x='{(x1 + x2) / 2:g}' y='{(y1 + y2) / 2 - 5:g}' text-anchor='middle' font-size='12'>{html.escape(label)}</text>")
    for node in nodes.values():
        x, y = node["x"] + offset_x, node["y"] + offset_y
        svg.append(f"<rect x='{x:g}' y='{y:g}' width='{node['width']:g}' height='{node['height']:g}' rx='8' fill='#dae8fc' stroke='#6c8ebf'/>")
        lines = node["label"].splitlines() or [""]
        dy = -((len(lines) - 1) * 8)
        svg.append(f"<text x='{x + node['width'] / 2:g}' y='{y + node['height'] / 2:g}' text-anchor='middle' dominant-baseline='middle' font-size='14'>")
        for line in lines:
            svg.append(f"<tspan x='{x + node['width'] / 2:g}' dy='{dy:g}'>{html.escape(line)}</tspan>")
            dy = 16
        svg.append("</text>")
    svg.append("</svg>")
    return "".join(svg)


def render_document_preview(path: Path, filename: str) -> str:
    extension = path.suffix.lower()
    if extension == ".docx":
        body = _docx_html(path)
    elif extension == ".xlsx":
        body = _xlsx_html(path)
    elif extension == ".pptx":
        body = _pptx_html(path)
    elif extension == ".drawio":
        body = _drawio_svg(path)
    else:
        raise ValueError(f"Preview is not supported for {extension or 'this file type'}.")

    title = html.escape(filename)
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{title}</title><style>"
        "body{font:15px/1.55 system-ui,sans-serif;color:#172033;max-width:1000px;margin:2rem auto;padding:0 1rem}"
        "h1{font-size:1.5rem;border-bottom:1px solid #dbe2ea;padding-bottom:.6rem}"
        "h2{font-size:1.15rem;margin-top:1.5rem}p{white-space:pre-wrap}"
        ".table-wrap{overflow:auto;margin:1rem 0}table{border-collapse:collapse;min-width:60%;font-size:.9rem}"
        "th,td{border:1px solid #cbd5e1;padding:.4rem .6rem;text-align:left;vertical-align:top;white-space:pre-wrap}"
        "th{background:#e8eef5}.notice{color:#64748b;font-size:.85rem}"
        ".diagram{width:100%;height:auto;max-height:80vh;border:1px solid #cbd5e1;background:white}"
        "</style></head><body>"
        f"<h1>{title}</h1>{body}</body></html>"
    )
