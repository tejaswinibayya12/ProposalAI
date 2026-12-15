from app.agents.implementations.mapping_agent import MappingAgent
from app.agents.implementations.response_agent import ResponseAgent
from app.agents.implementations.solution_agent import SolutionAgent
from app.agents.implementations.wbs_agent import WBSAgent
from app.agents.implementations.estimation_agent import EstimationAgent
from app.responses import cite, enforce_guardrails


def test_mapping_sources_are_chunk_ids_not_ambiguous_filenames():
    evidence = [
        {"chunk_id": "chunk-project-a", "doc_id": "doc-a", "project_id": "project-a",
         "project_name": "Project A", "source": "same-name.docx", "text": "Verified SSO capability."},
        {"chunk_id": "chunk-project-b", "doc_id": "doc-b", "project_id": "project-b",
         "project_name": "Project B", "source": "same-name.docx", "text": "Unrelated content."},
    ]
    agent = MappingAgent()

    result = agent.post(
        {"items": [{"requirement_id": "REQ-1", "status": "MATCHED",
                    "evidence_sources": ["chunk-project-a", "same-name.docx"], "notes": ""}]},
        {"requirements": [{"id": "REQ-1", "evidence": evidence}]},
    )

    assert result["items"][0]["evidence_sources"] == ["chunk-project-a"]


def test_citation_keeps_chunk_provenance_and_displays_project_context():
    citation = cite({
        "chunk_id": "chunk-a", "doc_id": "doc-a", "project_id": "project-a",
        "project_name": "Project A", "source": "same-name.docx", "page": 2, "section": "Security",
    })

    assert citation["chunk_id"] == "chunk-a"
    assert citation["doc_id"] == "doc-a" and citation["project_id"] == "project-a"
    assert citation["display"] == "same-name.docx (Project A) p.2 / Security"


def test_response_guardrails_reject_citation_from_same_named_other_project():
    evidence = [
        {"chunk_id": "chunk-a", "doc_id": "doc-a", "project_id": "project-a",
         "project_name": "Project A", "source": "same-name.docx", "page": 2, "text": "Supported fact."},
        {"chunk_id": "chunk-b", "doc_id": "doc-b", "project_id": "project-b",
         "project_name": "Project B", "source": "same-name.docx", "page": 9, "text": "Other project."},
    ]
    requirements = [{
        "id": "REQ-1", "description": "Supported fact",
        "mapping": {"status": "MATCHED", "evidence_sources": ["chunk-a"]},
    }]
    result = enforce_guardrails(
        {"items": [{"requirement_id": "REQ-1", "response": "We support it.",
                    "evidence": [{"chunk_id": "chunk-b", "source": "same-name.docx", "page": 9}],
                    "needs_input": False}]},
        {"requirements": requirements, "evidence": evidence},
    )

    assert result["items"][0]["response"].startswith("[INPUT REQUIRED]")
    assert result["items"][0]["evidence"] == []


def test_client_requirement_chunks_are_excluded_from_all_capability_agent_inputs(monkeypatch):
    from app.agents.implementations import estimation_agent

    evidence = [
        {"chunk_id": "client", "doc_type": "client_requirement", "source": "old-rfp.docx", "text": "The vendor shall deploy it."},
        {"chunk_id": "capability", "doc_type": "capability", "source": "profile.docx", "text": "Verified delivery capability."},
        {"chunk_id": "risk", "doc_type": "capability", "source": "old-proposal.pptx", "section": "Risks", "text": "Assumption: prior delivery team is available."},
        {"chunk_id": "method", "doc_type": "methodology", "source": "method.docx", "text": "Two week sprints."},
    ]
    monkeypatch.setattr(
        estimation_agent.search,
        "search_by_doc_type",
        lambda doc_type, project_ids=None: [item for item in evidence if item["doc_type"] == doc_type],
    )
    state = {
        "project_id": "rfp-project",
        "knowledge_base_project_ids": ["reference-project"],
        "rfp": {"requirements": [
            {"id": "REQ-1", "description": "First", "category": "Technical", "priority": "Mandatory"},
            {"id": "REQ-2", "description": "Second", "category": "Technical", "priority": "Mandatory"},
        ], "customer_name": "ApexBank"},
        "retrieval": {"evidence": evidence, "by_requirement": {
            "REQ-1": [evidence[1], evidence[2]], "REQ-2": [evidence[3]],
        }},
        "requirement_mapping": {"items": []},
        "solution_architecture": {"components": []},
    }

    mapping_input = MappingAgent().build_input(state)
    response_input = ResponseAgent().build_input(state)
    assert [item["chunk_id"] for item in mapping_input["requirements"][0]["evidence"]] == ["capability"]
    assert [item["chunk_id"] for item in mapping_input["requirements"][1]["evidence"]] == ["method"]
    assert [item["chunk_id"] for item in response_input["requirements"][0]["evidence"]] == ["capability"]
    assert [item["chunk_id"] for item in response_input["requirements"][1]["evidence"]] == ["method"]
    assert [item["chunk_id"] for item in SolutionAgent().build_input(state)["evidence"]] == ["capability"]
    assert WBSAgent().build_input(state)["methodology"] == ["Two week sprints."]
    estimation = EstimationAgent().build_input(state)
    assert all(item.get("doc_type") != "client_requirement" for item in estimation["vendor_evidence"])
    assert all(row["source"] != "old-rfp.docx" for row in estimation["approved_rates"].values())


def test_customer_obligations_and_exclusions_are_not_applicable():
    requirements = [
        {"id": "REQ-016", "description": "Customer will provide approved synthetic transaction extracts.", "category": "Constraint"},
        {"id": "REQ-017", "description": "Real cardholder data and production connectivity are excluded.", "category": "Constraint"},
        {"id": "REQ-018", "description": "Core banking systems remain systems of record.", "category": "Constraint"},
    ]
    evidence = [{
        "chunk_id": "assumptions-slide", "doc_id": "proposal", "project_id": "reference",
        "project_name": "Old proposal", "source": "assumptions.pptx", "text": "Customer responsibilities and assumptions.",
    }]
    out = {"items": [
        {"requirement_id": r["id"], "status": "MATCHED", "evidence_sources": ["assumptions-slide"], "notes": ""}
        for r in requirements
    ]}

    mapped = MappingAgent().post(out, {"requirements": requirements, "evidence": evidence})

    assert all(item["status"] == "NOT_APPLICABLE" for item in mapped["items"])
    assert all(not item["evidence_sources"] for item in mapped["items"])


def test_not_applicable_response_is_neutral_without_citations_or_input_gate():
    requirement = {
        "id": "REQ-016", "description": "Customer will provide approved test data.",
        "mapping": {"status": "NOT_APPLICABLE", "evidence_sources": []},
    }

    demo = enforce_guardrails(
        {"items": [{"requirement_id": "REQ-016", "response": "We provide test data.", "evidence": [], "needs_input": False}]},
        {"requirements": [requirement], "evidence": []},
    )["items"][0]
    from app.responses import demo_drafts
    drafted = demo_drafts({"requirements": [requirement], "evidence": []})["items"][0]

    assert demo["mapping_status"] == "NOT_APPLICABLE"
    assert "acknowledged" in demo["response"].lower()
    assert "we provide" not in demo["response"].lower()
    assert demo["evidence"] == [] and demo["needs_input"] is False
    assert drafted["response"] == demo["response"] and drafted["needs_input"] is False


def test_not_applicable_is_ignored_by_gaps_and_included_in_validation_and_proposal_summary():
    from app.agents.implementations.gap_agent import GapAgent
    from app.agents.implementations.proposal_agent import ProposalAgent
    from app.agents.implementations.validation_agent import ValidationAgent
    from app.responses import NOT_APPLICABLE_ACK

    requirement = {"id": "REQ-016", "description": "Customer will provide test data.", "category": "Constraint",
                   "source_document": "ApexBank-RFP.docx"}
    mapping = {"requirement_id": "REQ-016", "status": "NOT_APPLICABLE", "evidence_sources": [], "notes": ""}
    gap = GapAgent().demo({"requirements": [requirement], "mapping": [mapping]})
    proposal_input = ProposalAgent().build_input({
        "rfp": {"customer_name": "ApexBank", "project_name": "RFP", "objectives": [], "scope": [],
                "constraints": [], "deliverables": []},
        "requirement_mapping": {"items": [mapping]},
        "solution_architecture": {}, "estimation": {"duration_weeks": 1, "assumptions": [], "resources": []},
    })
    validation = ValidationAgent().demo({"state": {
        "rfp": {"requirements": [requirement]},
        "requirement_mapping": {"items": [mapping]},
        "responses": {"items": [{"requirement_id": "REQ-016", "response": NOT_APPLICABLE_ACK,
                                 "mapping_status": "NOT_APPLICABLE", "needs_input": False, "evidence": []}]},
    }})

    assert gap == {"gaps": [], "clarification_questions": []}
    assert proposal_input["mapping_counts"]["NOT_APPLICABLE"] == 1
    assert all(check["passed"] for check in validation["checks"])
