from ..base import BaseAgent
from ..schemas import WBSOut
from ...evidence import is_capability_evidence


class WBSAgent(BaseAgent):
    name, definition, state_key, Out = "wbs", "wbs_generator.md", "wbs", WBSOut

    def build_input(self, state):
        return {"components": state["solution_architecture"]["components"], "requirement_count": len(state["rfp"]["requirements"]),
                "methodology": [e["text"] for e in state["retrieval"]["evidence"]
                                if e.get("doc_type") == "methodology" and e.get("chunk_id") and is_capability_evidence(e)]}

    def demo(self, inp):
        comps = [c["name"] for c in inp["components"]]
        n = len(comps)
        P = lambda i, name, tasks: {"id": str(i), "name": name, "tasks": tasks}
        T = lambda pid, i, name, res, eff, dur, dep=(): {"id": f"{pid}.{i}", "name": name, "resource": res, "effort_weeks": eff, "duration_weeks": dur, "depends_on": list(dep)}
        build = [T(3, i + 1, f"Build: {c}", "Developer", 2.0, 3.0, ["2.2"]) for i, c in enumerate(comps)]
        phases = [
            P(1, "Discovery", [T(1, 1, "Kick-off and requirement validation", "Business Analyst", 2, 2), T(1, 2, "Current-state assessment", "Solution Architect", 1, 2, ["1.1"])]),
            P(2, "Design", [T(2, 1, "UX design", "UX Designer", 2, 3, ["1.2"]), T(2, 2, "Solution and architecture design", "Solution Architect", 3, 3, ["1.2"])]),
            P(3, "Build", build),
            P(4, "Test", [T(4, 1, "System and integration testing", "QA Engineer", round(0.5 * n + 1, 1), 4, [f"3.{n}"]), T(4, 2, "Security and performance testing", "QA Engineer", 2, 2, ["4.1"])]),
            P(5, "Deploy", [T(5, 1, "Environment setup and release", "DevOps Engineer", 2, 2, ["4.2"])]),
            P(6, "Hypercare", [T(6, 1, "Post go-live support", "Senior Developer", 3, 4, ["5.1"])])]
        return {"phases": phases, "milestones": [{"name": "Design sign-off", "after_phase": "2"}, {"name": "Go-live", "after_phase": "5"}]}
