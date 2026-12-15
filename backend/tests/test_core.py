"""Pure-Python tests (no pydantic / FastAPI needed): dependency resolution, routing, costing, generators."""
import tempfile
from pathlib import Path
import pytest
from app.deliverables import resolve_plan, DELIVERABLES
from app.orchestration.routing import next_step, END
from app.costing import compute_cost, labor_cost
from app.generators.registry import GENERATORS
from app.generators.architecture_generator import build_drawio

EST = {"resources": [{"role": "Developer", "person_weeks": 10, "hourly_rate": 65, "currency": "INR"},
                     {"role": "Ghost", "person_weeks": 2, "hourly_rate": None}],
       "vendor_cost": 1000, "infrastructure_cost": 500, "vendor_currency": "INR",
       "infrastructure_currency": "INR", "contingency_pct": 10, "assumptions": ["a"]}
RFP = {"customer_name": "Acme", "project_name": "Portal", "customer_background": "", "objectives": ["o"], "scope": ["s"], "constraints": ["c"],
       "deliverables": ["d"], "evaluation_criteria": ["e"], "timeline": "", "budget": "",
       "requirements": [{"id": "REQ-001", "description": "Must support SSO", "category": "Technical", "priority": "Mandatory", "source_document": "rfp.pdf", "page": 3, "section": "2.1"}]}
STATE = {"rfp": RFP, "estimation": EST,
         "requirement_mapping": {"items": [{"requirement_id": "REQ-001", "status": "MATCHED", "evidence_sources": ["X"], "notes": ""}]},
         "gap_analysis": {"gaps": [{"type": "Capability", "description": "g", "mitigation": "m"}], "clarification_questions": ["q"]},
         "solution_architecture": {"components": [{"name": "A", "technology": "t", "purpose": "p"}, {"name": "B", "technology": "t", "purpose": "p"}],
                                   "data_flows": [{"source": "A", "target": "B", "description": "x"}]},
         "wbs": {"phases": [{"id": "1", "name": "P", "tasks": [{"id": "1.1", "name": "t", "resource": "Developer", "effort_weeks": 2, "duration_weeks": 3, "depends_on": []}]}], "milestones": [{"name": "m", "after_phase": "1"}]},
         "responses": {"items": [{"requirement_id": "REQ-001", "response": "We meet this requirement.", "evidence": [{"source": "X", "page": 1, "section": None}],
                                  "mapping_status": "MATCHED", "needs_input": False}]},
         "proposal": {"sections": {"Executive Summary": "Hi\nthere", "Risks": "r"}}, "validation_results": {"passed": True, "checks": [{"name": "n", "passed": True, "detail": ""}]}}


def test_cost_only_plan_excludes_unrelated_agents():
    p = resolve_plan(["cost"])["agents"]
    assert p == ["rfp", "retrieval", "mapping", "solution", "estimation", "validation"]
    assert "proposal" not in p and "wbs" not in p


def test_architecture_only_plan():
    assert resolve_plan(["architecture"])["agents"] == ["rfp", "retrieval", "mapping", "solution", "validation"]


def test_wbs_and_cost_share_agents_once():
    p = resolve_plan(["wbs", "cost"])["agents"]
    assert len(p) == len(set(p)) and "wbs" in p and "estimation" in p and "proposal" not in p


def test_ppt_plan_includes_proposal_not_wbs():
    p = resolve_plan(["proposal_ppt"])["agents"]
    assert "proposal" in p and "gap" in p and "wbs" not in p


def test_invalid_selection():
    with pytest.raises(ValueError): resolve_plan([])
    with pytest.raises(ValueError): resolve_plan(["nope"])


def test_router_skips_completed_and_reuses():
    plan = resolve_plan(["cost"])["agents"]
    s = {"plan": plan, "completed": ["rfp", "retrieval", "mapping", "solution"]}
    assert next_step(s) == "estimation"
    s["completed"] += ["estimation", "validation"]
    assert next_step(s) == "generate"
    assert next_step({"plan": plan, "completed": [], "errors": [1], "fatal": True}) == END


def test_router_stops_after_preparing_responses_without_generating_files():
    state = {
        "plan": ["rfp", "retrieval", "mapping", "responses"],
        "completed": ["rfp", "retrieval", "mapping", "responses"],
        "prepare_responses_only": True,
    }

    assert next_step(state) == END


def test_cost_formulas():
    assert labor_cost(10, 65) == 26000
    c = compute_cost(EST)
    assert c["labor_cost"] == 26000 and c["direct_cost"] == 27500 and c["contingency"] == 2750 and c["final_cost"] == 30250
    assert c["missing_rates"] == ["Ghost"]


def test_missing_rate_approval_is_persisted_before_generation_pauses(monkeypatch):
    from app.orchestration import nodes

    saved = []
    monkeypatch.setattr(nodes.events, "emit", lambda *args, **kwargs: None)
    monkeypatch.setattr(nodes.checkpoints, "save", lambda _pid, state: saved.append(state))
    state = {
        "project_id": "project-1",
        "estimation": EST,
        "selected_deliverables": ["cost"],
    }

    result = nodes.generate_node(state)

    assert result["approval_status"] == "pending"
    assert saved[-1]["approval_status"] == "pending"
    assert saved[-1]["selected_deliverables"] == ["cost"]


@pytest.mark.parametrize("d", list(DELIVERABLES))
def test_each_generator_independent(d):
    with tempfile.TemporaryDirectory() as t:
        p = GENERATORS[d](STATE, Path(t))
        assert p.exists() and p.stat().st_size > 0
        if p.suffix == ".xlsx":
            from openpyxl import load_workbook; load_workbook(p)
        elif p.suffix == ".pptx":
            from pptx import Presentation; assert len(Presentation(p).slides) >= 2
        elif p.suffix == ".docx":
            from docx import Document; Document(p)
        elif p.suffix == ".drawio":
            import xml.dom.minidom as m; m.parseString(p.read_text()); assert "mxCell" in p.read_text()


def test_drawio_edges():
    x = build_drawio(STATE["solution_architecture"])
    assert 'edge="1"' in x
