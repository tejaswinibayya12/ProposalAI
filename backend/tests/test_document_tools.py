from io import BytesIO
from pathlib import Path
import zipfile

import pytest
from docx import Document
from openpyxl import Workbook
from pptx import Presentation

from app.document_tools import read_project_zip, render_document_preview
from app.generators.architecture_generator import build_drawio


def test_project_zip_flattens_paths_and_skips_unrelated_files():
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("Acme/RFP.txt", "requirements")
        zf.writestr("../outside/appendix.pdf", b"pdf bytes")
        zf.writestr("notes.json", "{}")

    documents = read_project_zip(archive)

    assert documents == [("RFP.txt", b"requirements"), ("appendix.pdf", b"pdf bytes")]


def test_project_zip_rejects_invalid_or_empty_archives():
    with pytest.raises(ValueError, match="invalid"):
        read_project_zip(BytesIO(b"not a zip"))

    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("notes.json", "{}")
    with pytest.raises(ValueError, match="at least one"):
        read_project_zip(archive)


def test_project_zip_accepts_pptx_documents():
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("proposal/architecture.pptx", b"pptx bytes")

    assert read_project_zip(archive) == [("architecture.pptx", b"pptx bytes")]


def test_project_zip_reports_unsupported_entries():
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("proposal/RFP.txt", "requirements")
        zf.writestr("proposal/notes.json", "{}")

    documents, skipped = read_project_zip(archive, include_skipped=True)

    assert documents == [("RFP.txt", b"requirements")]
    assert skipped == [("notes.json", "Unsupported file type")]


def test_docx_preview_escapes_document_html(tmp_path: Path):
    path = tmp_path / "report.docx"
    document = Document()
    document.add_heading("Executive Summary", level=1)
    document.add_paragraph("<script>alert('unsafe')</script>")
    document.save(path)

    preview = render_document_preview(path, path.name)

    assert "<h1>Executive Summary</h1>" in preview
    assert "&lt;script&gt;alert(&#x27;unsafe&#x27;)&lt;/script&gt;" in preview
    assert "<script>alert" not in preview


def test_xlsx_preview_includes_sheets_and_cells(tmp_path: Path):
    path = tmp_path / "rates.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Rates & Roles"
    sheet.append(["Role", "Rate"])
    sheet.append(["Engineer", 125])
    workbook.save(path)

    preview = render_document_preview(path, path.name)

    assert "Rates &amp; Roles" in preview
    assert "<th>Role</th>" in preview
    assert "<td>Engineer</td>" in preview


def test_pptx_preview_includes_slide_text(tmp_path: Path):
    path = tmp_path / "proposal.pptx"
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = "Delivery Plan"
    presentation.save(path)

    preview = render_document_preview(path, path.name)

    assert "Slide 1" in preview
    assert "Delivery Plan" in preview


def test_drawio_preview_renders_generated_components(tmp_path: Path):
    path = tmp_path / "architecture.drawio"
    path.write_text(build_drawio({
        "components": [{"name": "API Gateway", "technology": "FastAPI"}],
        "data_flows": [],
    }), encoding="utf-8")

    preview = render_document_preview(path, path.name)

    assert "<svg" in preview
    assert "API Gateway" in preview
    assert "FastAPI" in preview
