from .common import docx_report


def generate(state, out_dir):
    r = state["rfp"]
    reqs = [{"id": q["id"], "requirement": q["description"], "category": q["category"], "priority": q["priority"],
             "source": q["source_document"], "page": q.get("page"), "section": q.get("section")} for q in r["requirements"]]
    return docx_report(out_dir / "RFP_Analysis_Report.docx", f"RFP Analysis: {r['project_name']}", [
        ("Customer", f"{r['customer_name']}\n{r.get('customer_background','')}"),
        ("Business Objectives", r["objectives"]), ("Scope", r["scope"]), ("Constraints", r["constraints"]),
        ("Expected Deliverables", r["deliverables"]), ("Evaluation Criteria", r["evaluation_criteria"]),
        ("Timeline", r.get("timeline") or "Not stated in RFP."), ("Budget", r.get("budget") or "Not stated in RFP."),
        ("Requirements", reqs)])
