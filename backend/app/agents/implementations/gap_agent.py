from ..base import BaseAgent
from ..schemas import GapOut

TYPE_BY_CAT = {"Non-Functional": "Compliance", "Technical": "Technology", "Functional": "Capability", "Constraint": "Delivery Risk"}


class GapAgent(BaseAgent):
    name, definition, state_key, Out = "gap", "gap_analysis.md", "gap_analysis", GapOut

    def build_input(self, state):
        return {"requirements": state["rfp"]["requirements"], "mapping": state["requirement_mapping"]["items"]}

    def demo(self, inp):
        reqs = {r["id"]: r for r in inp["requirements"]}
        gaps, qs = [], []
        for m in inp["mapping"]:
            r = reqs[m["requirement_id"]]
            if m["status"] == "NOT_APPLICABLE":
                continue
            if m["status"] in ("UNSUPPORTED", "PARTIALLY_MATCHED"):
                gaps.append({"type": TYPE_BY_CAT.get(r["category"], "Capability"), "related_requirements": [r["id"]],
                             "description": f"{m['status'].replace('_', ' ').title()}: {r['description'][:200]}",
                             "mitigation": "Confirm with delivery leads; consider partner, training or scope clarification." if m["status"] == "UNSUPPORTED" else "Validate partial coverage and fill remaining scope."})
            if m["status"] == "CLARIFICATION_REQUIRED":
                qs.append(f"{r['id']}: please clarify - {r['description'][:200]}")
        return {"gaps": gaps, "clarification_questions": qs}
