import re
from ..base import BaseAgent
from ..schemas import RFPOut
from ...requirements import stable_requirement_key

CAT = [("Non-Functional", r"availab|performance|scal|secur|uptime|sla|latency|compliance|backup|encrypt"),
       ("Technical", r"cloud|azure|aws|api|integrat|database|platform|architecture|infrastructure|hl7|sso"),
       ("Constraint", r"deadline|budget|within \d+|must be delivered|constraint"),
       ("Functional", r".")]
REQ = re.compile(r"\b(shall|must|should|required|will be required|needs? to)\b", re.I)


class RFPAgent(BaseAgent):
    name, definition, state_key, Out = "rfp", "rfp_understanding.md", "rfp", RFPOut

    def validate_input(self, inp):
        if not inp["chunks"]:
            raise ValueError("No RFP text available. Upload and process an RFP first.")

    def build_input(self, state):
        return {"chunks": state.get("uploaded_documents", [])}

    def demo(self, inp):
        """Heuristic extraction (local demo mode only): sentences with shall/must/should become requirements."""
        reqs, n, text = [], 0, "\n".join(c["text"] for c in inp["chunks"])
        for c in inp["chunks"]:
            for s in re.split(r"(?<=[.;])\s+|\n+", c["text"]):
                s = s.strip(" -•\t")
                if len(s) > 25 and REQ.search(s):
                    n += 1
                    cat = next(k for k, p in CAT if re.search(p, s, re.I))
                    pri = "Mandatory" if re.search(r"\b(shall|must|required)\b", s, re.I) else "Desirable"
                    reqs.append({"id": f"REQ-{n:03d}", "description": s[:400], "category": cat, "priority": pri,
                                 "source_document": c["source"], "page": c.get("page"), "section": c.get("section")})
        def find(p):
            m = re.search(p, text, re.I)
            return m.group(1).strip() if m else None
        return {"customer_name": find(r"(?:customer|client|issued by|organization|organisation)\s*[:\-]\s*([^\n]{2,80})") or "Not stated",
                "project_name": find(r"(?:project(?: name)?|title|rfp)\s*[:\-]\s*([^\n]{2,100})") or "Not stated",
                "objectives": [s.strip() for s in re.findall(r"(?:objective|goal)s?\s*[:\-]\s*([^\n]{5,200})", text, re.I)],
                "requirements": reqs,
                "constraints": [r["description"] for r in reqs if r["category"] == "Constraint"],
                "timeline": find(r"(?:timeline|schedule|duration)\s*[:\-]\s*([^\n]{2,120})") or "",
                "budget": find(r"budget\s*[:\-]\s*([^\n]{2,120})") or ""}

    def post(self, out, inp):
        for i, r in enumerate(out["requirements"], 1):   # enforce ID scheme
            r["id"] = f"REQ-{i:03d}"
            r["stable_key"] = stable_requirement_key(r["description"], r["source_document"])
        return out
