"""RFP Response Draft (.docx): one evidence-backed answer per requirement, with the human review status of each.
Human edits / approvals (state["review_overrides"], loaded from the database by the service) win over the AI draft."""
from .common import docx_report
from .. import responses


def generate(state, out_dir):
    reqs = {q["id"]: q for q in state["rfp"]["requirements"]}
    rows = responses.apply_overrides(state["responses"]["items"], state.get("review_overrides") or {})
    sm = responses.review_summary(rows)
    body = [{"id": r["requirement_id"], "requirement": reqs.get(r["requirement_id"], {}).get("description", ""),
             "status": r["mapping_status"], "response": r["final"],
             "evidence": [c.get("display") or (f"{c['source']}" + (f" p.{c['page']}" if c.get("page") else "") + (f" / {c['section']}" if c.get("section") else ""))
                          for c in r["evidence"]] or ["None - input required"],
             "review": ("APPROVED" if r["review_status"] == "approved" else "REJECTED" if r["review_status"] == "rejected"
                        else "DRAFT - input required" if r["needs_input"] else "DRAFT - needs review")} for r in rows]
    status = (f"{sm['approved']} of {sm['total']} responses have been approved by a human reviewer. "
              f"{sm['total'] - sm['approved']} remain DRAFT or REJECTED and must not be submitted until reviewed.")
    return docx_report(out_dir / "RFP_Response_Draft.docx", "RFP Response Draft", [
        ("Review Status", status), ("Responses", body)])
