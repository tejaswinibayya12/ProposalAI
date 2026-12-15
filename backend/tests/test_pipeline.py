"""Needs pydantic/langgraph deps (pip install -r requirements.txt). Runs in local demo mode."""
import json, tempfile, pytest
pytest.importorskip("pydantic")
from pathlib import Path
from pydantic import BaseModel
from app import config
from app.agents.base import BaseAgent
from app.agents.registry import AGENTS
from app.agents.base import DEFS
from app.orchestration import nodes
from app.orchestration.graph import run

RFP_TEXT = """Customer: Acme Health
Project: Patient Portal
The system must support single sign-on with the hospital identity provider.
The platform shall integrate with HL7 FHIR services via secure APIs.
The solution should provide reporting dashboards for administrators.
Availability must be 99.9 percent with encrypted data at rest.
The vendor must provide quantum teleportation hardware support.
"""


class _PromptOutput(BaseModel):
    result: str


class _PromptCaptureAgent(BaseAgent):
    name, definition, state_key, Out = "prompt_capture", "rfp_understanding.md", "result", _PromptOutput

    def build_input(self, state):
        return {"source": "project"}

    def demo(self, inp):
        return {"result": "ok"}


def test_generation_context_reaches_agent_llm_input(monkeypatch):
    seen = {}

    def capture(_system, user, output_model):
        seen.update(json.loads(user))
        return output_model(result="ok")

    monkeypatch.setattr("app.llm.structured", capture)
    _PromptCaptureAgent().run({
        "generation_instructions": "Emphasize cloud scalability.",
        "selected_deliverables": ["proposal"],
        "selected_document_context": {"filename": "architecture.docx", "content": "Use a multi-region design."},
    })

    assert seen["generation_instructions"] == "Emphasize cloud scalability."
    assert seen["selected_deliverables"] == ["proposal"]
    assert seen["selected_document_context"]["filename"] == "architecture.docx"


def _state(selected, plan):
    chunks = [{"text": RFP_TEXT, "source": "rfp.txt", "page": 1, "section": "Requirements"}]
    s = {"project_id": "t1", "uploaded_documents": chunks, "completed": [], "execution_logs": [], "errors": [],
         "selected_deliverables": selected, "generation_instructions": "x", "plan": plan}
    out, _ = AGENTS["rfp"]().run(s)
    s.update(rfp=out, completed=["rfp"])
    return s


def test_markdown_definitions_exist_for_all_agents():
    for a in AGENTS.values():
        assert (DEFS / a.definition).exists() and len((DEFS / a.definition).read_text()) > 50


def test_rfp_extraction_keeps_sources():
    s = _state(["cost"], [])
    r = s["rfp"]["requirements"]
    assert len(r) >= 4 and all(x["source_document"] == "rfp.txt" and x["id"].startswith("REQ-") for x in r)


def test_cost_only_runs_only_required_agents_and_one_file():
    from app.deliverables import resolve_plan
    plan = resolve_plan(["cost"])["agents"]
    nodes.OUT_ROOT = tempfile.mkdtemp()
    final = run(_state(["cost"], plan))
    ran = [l["agent"] for l in final["execution_logs"]]
    assert "proposal" not in final.get("completed", []) and "wbs" not in final.get("completed", [])
    assert [a["deliverable"] for a in final["generated_artifacts"]] == ["cost"]
    assert Path(final["generated_artifacts"][0]["file_path"]).suffix == ".xlsx"
    assert not any(a["deliverable"] == "proposal_ppt" for a in final["generated_artifacts"])


def test_unsupported_requirement_is_not_invented():
    from app.deliverables import resolve_plan
    nodes.OUT_ROOT = tempfile.mkdtemp()
    final = run(_state(["mapping_report"], resolve_plan(["mapping_report"])["agents"]))
    q = [r for r in final["rfp"]["requirements"] if "quantum" in r["description"]][0]
    m = [i for i in final["requirement_mapping"]["items"] if i["requirement_id"] == q["id"]][0]
    assert m["status"] in ("UNSUPPORTED", "CLARIFICATION_REQUIRED") and not m["evidence_sources"]


def test_project_isolation_requires_project_id():
    from app import search
    with pytest.raises(PermissionError): search.search("x", "customer-rfp-index", None)
    with pytest.raises(PermissionError): search.search("x", "company-knowledge-index", None)
