import re
from pathlib import Path


def suggest_names(filename, chunks):
    text = "\n".join(str(chunk.get("text") or "") for chunk in chunks)[:3000]

    def match(pattern):
        found = re.search(pattern, text, re.I | re.M)
        return found.group(1).strip(" \t\r\n-:") if found else ""

    project_name = match(r"^\s*(?:project(?:\s+name)?|title|rfp(?:\s+title)?)\s*[:\-]\s*(.{2,120})$")
    if not project_name:
        heading = re.search(
            r"^\s*#{1,6}\s*(?:project(?:\s+name)?|title|rfp(?:\s+title)?)\s*\n\s*(.{2,120})$",
            text,
            re.I | re.M,
        )
        project_name = heading.group(1).strip(" \t\r\n-:") if heading else ""
    client_name = match(r"^\s*(?:customer|client|issued by|organization|organisation)\s*[:\-]\s*(.{2,80})$")
    filename_name = re.sub(r"[_-]+", " ", Path(filename).stem).strip()
    filename_name = re.sub(r"\s+", " ", filename_name)
    suggested_name = project_name or (f"{client_name} Proposal" if client_name else filename_name)
    return {
        "suggested_name": suggested_name,
        "project_name": project_name or None,
        "client_name": client_name,
    }
