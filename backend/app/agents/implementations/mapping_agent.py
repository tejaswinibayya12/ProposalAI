import re
from ..base import BaseAgent
from ..schemas import MappingOut
from ...evidence import display_evidence, is_capability_evidence

_CUSTOMER_OBLIGATION = re.compile(
    r"\b(?:customer|client|bank)\s+(?:will|shall|must)\s+(?:provide|supply|approve|confirm|own|retain|maintain)\b"
    r"|\bsystems?\s+remain(?:s)?\s+(?:the\s+)?systems?\s+of\s+record\b"
    r"|\b(?:remain|remains|will remain)\s+(?:the\s+)?systems?\s+of\s+record\b"
    r"|\b(?:is|are|will be|shall be)\s+excluded\b"
    r"|\b(?:out of scope|excluded from scope|not included)\b",
    re.I,
)


def _t(s): return set(re.findall(r"[a-z0-9]{4,}", s.lower()))


class MappingAgent(BaseAgent):
    name, definition, state_key, Out = "mapping", "requirement_mapping.md", "requirement_mapping", MappingOut

    def build_input(self, state):
        # past client RFP text ("the vendor must do X") is NOT proof that we can do X, so it is excluded from capability evidence
        by_requirement = state["retrieval"].get("by_requirement", {})
        requirements = []
        for requirement in state["rfp"]["requirements"]:
            evidence = [
                item for item in by_requirement.get(requirement["id"], [])
                if is_capability_evidence(item) and item.get("chunk_id")
            ]
            requirements.append({**requirement, "evidence": evidence})
        return {"requirements": requirements}

    def demo(self, inp):
        items = []
        for r in inp["requirements"]:
            evidence = r.get("evidence", [])
            rt = _t(r["description"])
            ranked = sorted(((len(rt & _t(e["text"])) / (len(rt) or 1), e) for e in evidence), key=lambda x: -x[0])
            best = [e for s, e in ranked if s >= 0.12][:3]
            top = ranked[0][0] if ranked else 0
            if len(rt) < 3:
                st, note = "CLARIFICATION_REQUIRED", "Requirement too short or ambiguous to map."
            elif top >= 0.3:
                st, note = "MATCHED", f"Keyword overlap {top:.0%} with company evidence."
            elif top >= 0.12:
                st, note = "PARTIALLY_MATCHED", f"Partial keyword overlap {top:.0%}."
            else:
                st, note = "UNSUPPORTED", "No supporting company evidence retrieved."
            items.append({"requirement_id": r["id"], "status": st,
                          "evidence_sources": sorted({e["chunk_id"] for e in best}), "notes": note})
        return {"items": items}

    def post(self, out, inp):
        """Guardrail: a claim of capability must cite evidence that really was retrieved."""
        requirements = {
            r["id"]: {
                **r,
                "known": {e["chunk_id"]: e for e in r.get("evidence", []) if e.get("chunk_id")},
            }
            for r in inp.get("requirements", [])
        }
        for it in out["items"]:
            requirement = requirements.get(it["requirement_id"], {})
            known = requirement.get("known", {})
            it["evidence_sources"] = [s for s in it["evidence_sources"] if s in known]
            it["evidence_labels"] = [display_evidence(known[source]) for source in it["evidence_sources"]]
            if requirement.get("category") == "Constraint" and _CUSTOMER_OBLIGATION.search(requirement.get("description", "")):
                it["status"] = "NOT_APPLICABLE"
                it["evidence_sources"] = []
                it["evidence_labels"] = []
                it["notes"] = "Customer obligation or scope constraint; not a company capability rating."
                continue
            if it["status"] in ("MATCHED", "PARTIALLY_MATCHED") and not it["evidence_sources"]:
                it["status"], it["notes"] = "UNSUPPORTED", "Downgraded: no valid cited evidence. " + it["notes"]
        return out
