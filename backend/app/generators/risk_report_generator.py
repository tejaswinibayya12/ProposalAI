from .common import docx_report


def generate(state, out_dir):
    return docx_report(out_dir / "Assumptions_and_Risk_Report.docx", "Assumptions and Risk Report", [
        ("Assumptions", state["estimation"].get("assumptions", [])),
        ("Risks and Mitigations", state["gap_analysis"]["gaps"]),
        ("Open Questions", state["gap_analysis"]["clarification_questions"])])
