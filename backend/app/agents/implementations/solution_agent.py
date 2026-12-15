import re
from ..base import BaseAgent
from ..schemas import SolutionOut
from ...evidence import is_capability_evidence

RULES = [("Identity & Access", r"sso|authenticat|login|identity|access control|rbac", "Identity and access management"),
         ("Integration Layer", r"integrat|interface|hl7|fhir|erp|crm|third.party", "External system integration"),
         ("Analytics & Reporting", r"report|analytic|dashboard|bi\b", "Reporting and analytics"),
         ("AI Assistant", r"\bai\b|assistant|chatbot|machine learning|llm", "AI/ML capabilities")]


class SolutionAgent(BaseAgent):
    name, definition, state_key, Out = "solution", "solution_architect.md", "solution_architecture", SolutionOut

    def build_input(self, state):
        rfp = state["rfp"]
        rfp_text = " ".join(
            [*rfp.get("objectives", []), *rfp.get("scope", []), *rfp.get("constraints", []),
             *rfp.get("exclusions", []), *(r["description"] for r in rfp.get("requirements", []))]
        )
        return {"requirements": rfp["requirements"], "rfp_text": rfp_text,
                "mapping": state["requirement_mapping"]["items"],
                "evidence": [e for e in state["retrieval"]["evidence"]
                             if e.get("doc_type") in ("pattern", "capability", "case_study")
                             and is_capability_evidence(e) and e.get("chunk_id")]}

    @staticmethod
    def _supported(technology, source_text):
        return bool(re.search(rf"(?<!\w){re.escape(technology)}(?!\w)", source_text, re.I))

    def post(self, out, inp):
        source_text = " ".join(
            [str(inp.get("rfp_text") or ""),
             *(str(r.get("description") or "") for r in inp.get("requirements", [])),
             *(str(e.get("text") or "") for e in inp.get("evidence", []))]
        )
        assumptions = list(out.get("assumptions") or [])
        components = out.get("components") or []
        for component in components:
            technology = str(component.get("technology") or "").strip()
            if technology and technology.lower() != "to be confirmed" and not self._supported(technology, source_text):
                assumptions.append(
                    f"Technology '{technology}' is unconfirmed because it is not named in the RFP or retrieved evidence."
                )
                component["technology"] = "To be confirmed"

        for index, infrastructure in enumerate(out.get("infrastructure") or []):
            if re.search(r"\b(?:aws|azure|gcp|google cloud|amazon web services)\b", infrastructure, re.I) \
                    and not self._supported("AWS", source_text) \
                    and not self._supported("Azure", source_text) \
                    and not self._supported("GCP", source_text) \
                    and not self._supported("Google Cloud", source_text) \
                    and not self._supported("Amazon Web Services", source_text):
                assumptions.append(
                    f"Infrastructure choice '{infrastructure}' is unconfirmed because the RFP and retrieved evidence "
                    "do not name a cloud platform."
                )
                out["infrastructure"][index] = "Cloud hosting platform to be confirmed"

        out["assumptions"] = list(dict.fromkeys(assumptions))
        out["technologies"] = sorted({
            str(component.get("technology"))
            for component in components
            if component.get("technology") and component["technology"] != "To be confirmed"
        })
        return out

    def demo(self, inp):
        text = " ".join(r["description"] for r in inp["requirements"])
        ev = " ".join(e["text"] for e in inp["evidence"])
        azure = "azure" in ev.lower()
        comps = [("Web Front End", "React" if "react" in ev.lower() else "To be confirmed", "User interface"),
                 ("API Gateway", "Azure API Management" if azure else "To be confirmed", "Single entry point and security"),
                 ("Application Services", "Kubernetes microservices" if "kubernetes" in ev.lower() else "To be confirmed", "Business logic"),
                 ("Database", "Azure SQL" if azure else "To be confirmed", "System of record")]
        comps += [(n, "To be confirmed", p) for n, rx, p in RULES if re.search(rx, text, re.I)]
        comps.append(("Monitoring", "To be confirmed", "Logging and observability"))
        names = [c[0] for c in comps]
        flows = [{"source": "Web Front End", "target": "API Gateway", "description": "HTTPS"},
                 {"source": "API Gateway", "target": "Application Services", "description": "REST"},
                 {"source": "Application Services", "target": "Database", "description": "SQL"}]
        flows += [{"source": "Application Services", "target": n, "description": "internal"} for n in names[4:-1]]
        return {"components": [{"name": a, "technology": b, "purpose": c} for a, b, c in comps],
                "integrations": [n for n in names if n == "Integration Layer"], "data_flows": flows,
                "infrastructure": ["Cloud hosting", "CI/CD pipeline", "Network and security controls"],
                "technologies": sorted({c[1] for c in comps if c[1] != "To be confirmed"})}
