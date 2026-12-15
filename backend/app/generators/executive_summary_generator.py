from .common import docx_report


def generate(state, out_dir):
    s = state["proposal"]["sections"]
    return docx_report(out_dir / "Executive_Summary.docx", "Executive Summary", [("Summary", s.get("Executive Summary", ""))])
