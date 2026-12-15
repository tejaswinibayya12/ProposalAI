from collections import Counter
from .common import docx_report

STATUS_ORDER = ["MATCHED", "PARTIALLY_MATCHED", "UNSUPPORTED", "CLARIFICATION_REQUIRED", "NOT_APPLICABLE"]


def coverage(state) -> tuple[list[dict], list[dict]]:
    """(summary rows by status, per-requirement rows) - the consolidated RFP coverage view."""
    reqs = {q["id"]: q for q in state["rfp"]["requirements"]}
    items = state["requirement_mapping"]["items"]
    total, cnt = len(items) or 1, Counter(i["status"] for i in items)
    summary = [{"status": s.replace("_", " ").title(), "requirements": cnt.get(s, 0), "share": f"{cnt.get(s, 0) / total:.0%}"} for s in STATUS_ORDER]
    detail = [{"id": i["requirement_id"], "requirement": reqs.get(i["requirement_id"], {}).get("description", ""),
               "category": reqs.get(i["requirement_id"], {}).get("category", ""), "priority": reqs.get(i["requirement_id"], {}).get("priority", ""),
               "status": i["status"].replace("_", " ").title(), "evidence": i.get("evidence_labels") or i.get("evidence_sources", []), "notes": i.get("notes", "")}
              for i in sorted(items, key=lambda x: STATUS_ORDER.index(x["status"]) if x["status"] in STATUS_ORDER else 9)]
    return summary, detail


def generate(state, out_dir):
    g = state["gap_analysis"]
    summary, detail = coverage(state)
    mandatory = [d for d in detail if d["priority"] == "Mandatory" and d["status"] in ("Unsupported", "Clarification Required")]
    headline = (f"{len(detail)} requirements analysed. {summary[0]['requirements']} fully covered, {summary[1]['requirements']} partially covered, "
                f"{summary[2]['requirements']} unsupported, {summary[3]['requirements']} need clarification. "
                f"{len(mandatory)} MANDATORY requirement(s) are not yet covered.")
    return docx_report(out_dir / "Coverage_and_Gap_Analysis_Report.docx", "Coverage and Gap Analysis Report", [
        ("Coverage Summary", headline), ("Coverage by Status", summary), ("Requirement Coverage Detail", detail),
        ("Gaps and Mitigations", g["gaps"]), ("Clarification Questions", g["clarification_questions"])])
