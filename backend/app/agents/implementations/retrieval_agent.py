from ..base import BaseAgent
from ..schemas import RetrievalOut
from ... import search

FIXED = ["service rate card hourly rates", "delivery methodology phases", "reference architecture pattern",
         "case study delivered", "vendor infrastructure cost estimate", "company capabilities cloud security"]


class RetrievalAgent(BaseAgent):
    name, definition, state_key, Out = "retrieval", "knowledge_retrieval.md", "retrieval", RetrievalOut
    uses_llm = False            # tool-driven: deterministic query plan, no generation
    allowed_tools = ("search_many",)

    def __init__(self):
        super().__init__()
        self.register_tool("search_many", search.search_many)

    def build_input(self, state):
        return {
            "knowledge_base_project_ids": state.get("knowledge_base_project_ids", [state["project_id"]]),
            "knowledge_base_project_names": state.get("knowledge_base_project_names", {}),
            "requirements": state["rfp"]["requirements"],
        }

    def demo(self, inp):   # same code path for pgvector and local backends (backend chosen in search.py)
        requirements = inp["requirements"]
        requirement_queries = [r["description"][:200] for r in requirements]
        queries = FIXED + requirement_queries
        results = self.tools["search_many"](
            queries, "company-knowledge-index", top=4, project_ids=inp["knowledge_base_project_ids"],
        )
        seen, evidence, by_requirement = set(), [], {}
        for hits in results[:len(FIXED)]:
            for hit in hits:
                hit["project_name"] = inp.get("knowledge_base_project_names", {}).get(hit.get("project_id"), "")
                key = hit.get("chunk_id") or (hit["source"], hit["text"][:80])
                if key not in seen:
                    seen.add(key)
                    evidence.append(hit)
        for requirement, hits in zip(requirements, results[len(FIXED):]):
            requirement_evidence = []
            seen_for_requirement = set()
            for hit in hits:
                hit["project_name"] = inp.get("knowledge_base_project_names", {}).get(hit.get("project_id"), "")
                key = hit.get("chunk_id") or (hit.get("source"), hit.get("text", "")[:80])
                if key not in seen_for_requirement:
                    seen_for_requirement.add(key)
                    requirement_evidence.append(hit)
                if key not in seen:
                    seen.add(key)
                    evidence.append(hit)
            by_requirement[requirement["id"]] = requirement_evidence
        return {"evidence": evidence, "by_requirement": by_requirement, "queries": queries,
                "backend": evidence[0]["backend"] if evidence else ""}
