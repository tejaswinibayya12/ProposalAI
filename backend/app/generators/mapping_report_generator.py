from .common import xlsx_sheets


def generate(state, out_dir):
    reqs = {q["id"]: q for q in state["rfp"]["requirements"]}
    rows = []
    for m in state["requirement_mapping"]["items"]:
        q = reqs.get(m["requirement_id"], {})
        rows.append([m["requirement_id"], q.get("description", ""), q.get("category", ""), m["status"],
                     "; ".join(m.get("evidence_labels") or m.get("evidence_sources", [])), m.get("notes", "")])
    return xlsx_sheets(out_dir / "Requirement_Capability_Mapping.xlsx", {"Mapping": (
        ["ID", "Requirement", "Category", "Status", "Evidence", "Notes"], rows)})
