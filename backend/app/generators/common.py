from pathlib import Path
from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


def docx_report(path: Path, title: str, sections: list[tuple[str, object]]) -> Path:
    d = Document()
    d.add_heading(title, 0)
    for head, body in sections:
        d.add_heading(head, 1)
        if isinstance(body, str):
            d.add_paragraph(body or "Not available.")
        elif isinstance(body, list) and body and isinstance(body[0], dict):
            cols = list(body[0].keys())
            t = d.add_table(rows=1, cols=len(cols))
            t.style = "Light Grid Accent 1"
            for i, c in enumerate(cols):
                t.rows[0].cells[i].text = str(c).replace("_", " ").title()
            for row in body:
                cells = t.add_row().cells
                for i, c in enumerate(cols):
                    v = row.get(c, "")
                    cells[i].text = ", ".join(map(str, v)) if isinstance(v, list) else str(v if v is not None else "")
        elif isinstance(body, list):
            for item in body or ["None identified."]:
                d.add_paragraph(str(item), style="List Bullet")
        else:
            d.add_paragraph(str(body))
    d.save(path)
    return path


def xlsx_sheets(path: Path, sheets: dict[str, tuple[list[str], list[list]]]) -> Path:
    wb = Workbook()
    wb.remove(wb.active)
    for name, (header, rows) in sheets.items():
        ws = wb.create_sheet(name[:31])
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="1F3A5F")
        for r in rows:
            ws.append(r)
        for i in range(1, len(header) + 1):
            width = max(len(str(ws.cell(row=j, column=i).value or "")) for j in range(1, ws.max_row + 1))
            ws.column_dimensions[get_column_letter(i)].width = min(max(12, width + 2), 60)
            for j in range(2, ws.max_row + 1):
                ws.cell(row=j, column=i).alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "A2"
    wb.save(path)
    return path
