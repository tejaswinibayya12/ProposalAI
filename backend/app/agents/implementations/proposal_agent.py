from ..base import BaseAgent
from ..schemas import ProposalOut


class ProposalAgent(BaseAgent):
    name, definition, state_key, Out = "proposal", "proposal_generator.md", "proposal", ProposalOut

    def build_input(self, state):
        m = state["requirement_mapping"]["items"]
        return {"rfp": {k: state["rfp"][k] for k in ("customer_name", "project_name", "objectives", "scope", "constraints", "deliverables")},
                "mapping_counts": {s: sum(1 for i in m if i["status"] == s) for s in
                                   ("MATCHED", "PARTIALLY_MATCHED", "UNSUPPORTED", "CLARIFICATION_REQUIRED", "NOT_APPLICABLE")},
                "architecture": state["solution_architecture"], "estimation": {k: state["estimation"].get(k) for k in ("duration_weeks", "assumptions")},
                "resources": [r["role"] for r in state["estimation"]["resources"]], "gaps": state.get("gap_analysis", {}).get("gaps", []),
                "instructions": state.get("generation_instructions", ""),
                "approved_assumptions": state.get("approved_assumptions", [])}

    def demo(self, inp):
        c, r, a = inp["mapping_counts"], inp["rfp"], inp["architecture"]
        total = sum(c.values()) - c["NOT_APPLICABLE"]
        S = lambda n, lines: {"name": n, "text": "\n".join(lines)}
        return {"sections": [
            S("Executive Summary", [f"Proposal for {r['customer_name']} - {r['project_name']}.", f"{c['MATCHED']} of {total} requirements are fully supported by existing capabilities.",
                                    f"{c['PARTIALLY_MATCHED']} partially supported; {c['UNSUPPORTED']} need mitigation; {c['CLARIFICATION_REQUIRED']} need clarification.",
                                    f"{c['NOT_APPLICABLE']} customer obligations or scope boundaries are acknowledged as not applicable to capability coverage."]),
            S("Understanding of Requirements", r["objectives"] or ["Objectives are not stated in the RFP."]),
            S("Proposed Solution", [f"{x['name']}: {x['purpose']} ({x['technology']})" for x in a["components"]]),
            S("Scope and Methodology", r["scope"] or ["Scope per RFP requirements."]),
            S("Timeline", [f"Estimated duration: {inp['estimation']['duration_weeks']} weeks."]),
            S("Team and Resources", inp["resources"]),
            S("Assumptions", inp["estimation"]["assumptions"] or ["None."]),
            S("Risks", [g["description"] for g in inp["gaps"]] or ["No material gaps identified."]),
            S("Business Outcomes", r["objectives"] or ["To be agreed with the customer."])]}

    def post(self, out, inp):
        out["sections"] = {s["name"]: s["text"] for s in out["sections"]}   # generators expect {name: text}
        return out
