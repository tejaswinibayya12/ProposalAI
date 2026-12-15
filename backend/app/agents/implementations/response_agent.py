from ..base import BaseAgent
from ..schemas import ResponsesOut
from ... import responses
from ...evidence import is_capability_evidence


class ResponseAgent(BaseAgent):
    """Drafts one evidence-backed answer per requirement. A human reviews, edits and approves each one afterwards."""
    name, definition, state_key, Out = "responses", "response_drafting.md", "responses", ResponsesOut

    def build_input(self, state):
        mapping = {m["requirement_id"]: m for m in state["requirement_mapping"]["items"]}
        by_requirement = state["retrieval"].get("by_requirement", {})
        requirements = []
        for requirement in state["rfp"]["requirements"]:
            evidence = [
                item for item in by_requirement.get(requirement["id"], [])
                if is_capability_evidence(item) and item.get("chunk_id")
            ]
            requirements.append({
                "id": requirement["id"], "description": requirement["description"],
                "category": requirement["category"], "priority": requirement["priority"],
                "mapping": mapping.get(requirement["id"]), "evidence": evidence,
            })
        return {"customer": state["rfp"]["customer_name"], "requirements": requirements}

    def demo(self, inp):
        return responses.demo_drafts(inp)

    def post(self, out, inp):
        return responses.enforce_guardrails(out, inp)
